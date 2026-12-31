"""The sole scheduler runs in a child process of the Studio launcher."""

import asyncio
import logging
import signal
import sqlite3
from datetime import UTC, datetime
from multiprocessing.connection import Connection
from threading import Event, Thread
from typing import TYPE_CHECKING

from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from studio.db import open_database
from studio.delivery import process_due

if TYPE_CHECKING:
    from apscheduler.schedulers.blocking import BlockingScheduler

SCAN_ID = "studio.scan-due"
SCAN_SECONDS = 5

# APScheduler persists the module-level callable. The engine and stop event
# belong to this worker process and must never be pickled into the job store.
_engine: Engine
_stopping = Event()


def _sqlite_busy(exc: OperationalError) -> bool:
    # Extended SQLite result codes keep their primary code in the low byte.
    code = getattr(exc.orig, "sqlite_errorcode", 0) & 0xFF
    return code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def scan() -> None:
    if _stopping.is_set():
        return
    try:
        asyncio.run(process_due(_engine, stopping=_stopping.is_set))
    except OperationalError as exc:
        if not _sqlite_busy(exc):
            raise
        logging.warning("Studio database busy. Remaining slots will be checked on the next scan.")


def create_scheduler(engine: Engine) -> "BlockingScheduler":
    from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
    from apscheduler.schedulers.blocking import BlockingScheduler

    global _engine
    _engine = engine
    _stopping.clear()
    scheduler = BlockingScheduler(
        timezone=UTC, jobstores={"default": SQLAlchemyJobStore(engine=engine)},
    )
    # The immediate first run also picks up slots due while Studio was stopped.
    scheduler.add_job(
        scan, "interval", seconds=SCAN_SECONDS, id=SCAN_ID, replace_existing=True,
        next_run_time=datetime.now(UTC), coalesce=True, max_instances=1, misfire_grace_time=None,
    )
    return scheduler


def _launcher_stopped(shutdown: Connection, timeout: float = 0) -> bool:
    # Windows can raise BrokenPipeError instead of reporting a readable EOF.
    # Never continue unattended if communication with the launcher is lost.
    try:
        return shutdown.poll(timeout)
    except (EOFError, OSError):
        return True


def _serve(engine: Engine, shutdown: Connection) -> None:
    from apscheduler.events import EVENT_SCHEDULER_STARTED

    scheduler = create_scheduler(engine)

    def watch_launcher() -> None:
        while not _stopping.is_set():
            if _launcher_stopped(shutdown, 0.25):
                _stopping.set()
                scheduler.shutdown(wait=True)
                return

    # Run the scheduler loop on the worker's main thread so a fatal job-store
    # error cannot leave a healthy-looking child with no scheduler.
    watcher = Thread(target=watch_launcher, name="studio-shutdown")

    def on_start(event) -> None:
        # Initialization may have waited for SQLite. Check again synchronously
        # before APScheduler dispatches the immediate scan.
        if _launcher_stopped(shutdown):
            _stopping.set()
            scheduler.shutdown(wait=True)
        else:
            watcher.start()

    scheduler.add_listener(on_start, EVENT_SCHEDULER_STARTED)
    try:
        scheduler.start()
    finally:
        _stopping.set()
        if watcher.ident is not None:
            watcher.join()
        if scheduler.running:
            scheduler.shutdown(wait=True)


def run_worker(database: str, shutdown: Connection) -> None:
    # The launcher owns console signals. Closing the pipe also covers parent death.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    with shutdown:
        while not _launcher_stopped(shutdown):
            try:
                engine = open_database(database)
                try:
                    _serve(engine, shutdown)
                finally:
                    engine.dispose()
                return
            except OperationalError as exc:
                # A SQLite writer can outlast the busy timeout while APScheduler
                # advances its persisted wake-up. Drain the old scan before retry.
                if not _sqlite_busy(exc):
                    raise
                logging.warning("Studio database busy. Retrying scheduler startup.")
                if _launcher_stopped(shutdown, 1):
                    return
