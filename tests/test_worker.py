"""Offline scheduling, restart and history checks using temporary SQLite files."""

import asyncio
import multiprocessing
import os
import socket
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from threading import Thread
from unittest.mock import Mock

import pytest
from apscheduler.events import EVENT_SCHEDULER_STARTED
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from studio import __main__ as launcher
from studio import delivery, worker
from studio.delivery import Attempt, process_due
from studio.main import create_app
from studio.posts import Variant
from studio.publishers.local import LocalPublisher, MockPost
from studio.slots import Slot


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin,telegram")
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        client.post("/posts", json={"markdown": "# Faster pages\nCompress images."})
        drafts = client.post("/posts/1/generate").json()
        due = (datetime.now(UTC) + timedelta(minutes=2)).replace(microsecond=0)
        for draft in drafts:
            route = f"/variants/{draft['id']}"
            assert client.post(route + "/approve").status_code == 200
            assert client.post(route + "/slots", json={"due_at": due.isoformat()}).status_code == 201
        yield client, path, due


def make_due(client, slot_id):
    with Session(client.app.state.engine) as session, session.begin():
        session.get(Slot, slot_id).due_at_utc = "2020-01-01T00:00:00Z"


def wait_for_success(client, slot_id):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        rows = client.get("/history", params={"slot_id": slot_id}).json()
        if rows and rows[-1]["outcome"] == "success":
            return rows[-1]
        time.sleep(0.1)
    pytest.fail(f"Slot {slot_id} did not complete")


@contextmanager
def running_worker(path, *, already_stopped=False):
    context = multiprocessing.get_context("spawn")
    reader, writer = context.Pipe(duplex=False)
    if already_stopped:
        writer.close()
    child = context.Process(target=worker.run_worker, args=(str(path), reader))
    child.start()
    reader.close()
    try:
        assert child.pid != os.getpid()
        yield child
    finally:
        writer.close()
        child.join(timeout=15)
        if child.is_alive():
            child.terminate()
            child.join(timeout=5)
        assert child.exitcode == 0
        child.close()


def test_worker_startup_recurring_scan_and_restart(campaign):
    client, path, _ = campaign
    engine = client.app.state.engine
    with engine.connect() as conn:
        # API startup on its own does not create a scheduler.
        assert not conn.scalar(text("SELECT 1 FROM sqlite_master WHERE name='apscheduler_jobs'"))
    make_due(client, 1)
    with running_worker(path) as first:
        row = wait_for_success(client, 1)
        assert client.get(row["receipt_url"]).status_code == 200
        assert len(client.get("/history").json()) == 1
        make_due(client, 2)
        assert wait_for_success(client, 2)["number"] == 1
        assert first.is_alive()
    make_due(client, 3)
    assert client.get("/history?slot_id=3").json() == []
    with running_worker(path):
        telegram = wait_for_success(client, 3)
        assert telegram["platform"] == "telegram" and telegram["publisher"] == "mock_x"
    with Session(engine) as session:
        jobs = session.scalars(text("SELECT id FROM apscheduler_jobs")).all()
        assert jobs == [worker.SCAN_ID]
        assert len(session.scalars(select(MockPost)).all()) == 3
    assert [r["number"] for r in client.get("/history").json()] == [1, 1, 1]
    print(f"startup=1 interval=2 overdue_on_restart=3 jobs={jobs} previews=3")


def test_persisted_job_configuration(campaign):
    client, _, _ = campaign
    for _ in range(2):
        scheduler = worker.create_scheduler(client.app.state.engine)
        jobs = []

        def inspect_and_stop(event):
            try:
                jobs.extend(scheduler.get_jobs())
            finally:
                scheduler.shutdown()

        scheduler.add_listener(inspect_and_stop, EVENT_SCHEDULER_STARTED)
        scheduler.start(paused=True)
        job, = jobs
        assert job.id == worker.SCAN_ID and job.func is worker.scan
        assert job.coalesce and job.max_instances == 1 and job.misfire_grace_time is None
        assert job.next_run_time <= datetime.now(UTC)
        assert job.trigger.interval.total_seconds() == worker.SCAN_SECONDS
        assert not job.args and not job.kwargs


def test_scheduler_recovers_after_job_store_write_timeout(campaign):
    client, path, _ = campaign
    make_due(client, 1)
    with running_worker(path) as child:
        wait_for_success(client, 1)
        with closing(sqlite3.connect(path)) as writer, writer:
            writer.execute("BEGIN IMMEDIATE")
            # Cover the next scan and the SQLite driver's five-second busy
            # timeout. Slot 2 becomes visible only after the writer commits.
            writer.execute("UPDATE slots SET due_at_utc='2020-01-01T00:00:00Z' WHERE id=2")
            time.sleep(worker.SCAN_SECONDS + 6)
        assert wait_for_success(client, 2)["number"] == 1
        assert child.is_alive()
    with Session(client.app.state.engine) as session:
        assert session.scalars(text("SELECT id FROM apscheduler_jobs")).all() == [worker.SCAN_ID]
        assert session.scalars(select(Attempt.slot_id).order_by(Attempt.id)).all() == [1, 2]


def test_scan_logs_only_known_lock_errors_concisely(campaign, monkeypatch, caplog):
    client, _, _ = campaign
    worker.create_scheduler(client.app.state.engine)
    error = sqlite3.OperationalError("sensitive details")
    error.sqlite_errorcode = sqlite3.SQLITE_BUSY

    async def unavailable(*args, **kwargs):
        raise OperationalError("private query", {}, error)

    monkeypatch.setattr(worker, "process_due", unavailable)
    worker.scan()
    assert "next scan" in caplog.text
    assert "sensitive" not in caplog.text and "private" not in caplog.text
    error.sqlite_errorcode = sqlite3.SQLITE_IOERR
    with pytest.raises(OperationalError):
        worker.scan()


def test_worker_exits_when_launcher_closes_before_boot(campaign):
    client, path, _ = campaign
    make_due(client, 1)
    with running_worker(path, already_stopped=True):
        pass
    assert client.get("/history").json() == []


@pytest.mark.parametrize("phase", ["startup", "watcher"])
def test_lost_launcher_pipe_stops_scheduler(campaign, monkeypatch, phase):
    client, _, _ = campaign
    engine = client.app.state.engine
    scheduler = worker.create_scheduler(engine)
    monkeypatch.setattr(worker, "create_scheduler", lambda db: scheduler)
    reader, writer = multiprocessing.Pipe(duplex=False)
    writer.close()
    if phase == "startup":
        make_due(client, 1)
        shutdown = reader
    else:
        shutdown = Mock()
        shutdown.poll.side_effect = [False, BrokenPipeError(109, "pipe closed")]
    with reader:
        thread = Thread(target=worker._serve, args=(engine, shutdown))
        thread.start()
        try:
            thread.join(timeout=5)
            assert not thread.is_alive() and not scheduler.running
        finally:
            if scheduler.running:
                scheduler.shutdown()
                thread.join(timeout=5)
    assert client.get("/history").json() == []


@pytest.mark.parametrize("error", [BrokenPipeError(), EOFError()])
def test_retry_delay_ends_on_launcher_loss(error):
    shutdown = Mock()
    shutdown.poll.side_effect = error
    assert worker._launcher_stopped(shutdown, 1)


def test_utc_history_retry_filters_and_safe_fields(campaign, monkeypatch):
    client, _, due = campaign
    engine = client.app.state.engine
    scheduled = client.get("/slots").json()[2]
    now = due.timestamp() - 1
    monkeypatch.setattr(delivery, "time", lambda: now)
    assert asyncio.run(process_due(engine)) == {}
    assert client.get("/history").json() == []
    publish = LocalPublisher.publish

    async def fail_once(self, item):
        if item.platform == "telegram":
            raise TimeoutError("secret-token-must-not-escape")
        return await publish(self, item)

    now += 1
    with monkeypatch.context() as patch:
        patch.setattr(LocalPublisher, "publish", fail_once)
        asyncio.run(process_due(engine))
    failed, = client.get("/history?platform=telegram&outcome=failed").json()
    assert failed["number"] == 1 and failed["error"] == "Delivery timed out"
    assert failed["retry_at"] == datetime.fromtimestamp(now + 1, UTC).isoformat().replace("+00:00", "Z")
    assert failed["due_at_utc"] == failed["started_at"] == scheduled["due_at_utc"]
    assert failed["receipt_url"] is None
    now += 1
    asyncio.run(process_due(engine))
    history = client.get("/history?slot_id=3")
    assert "payload" not in history.text and "secret-token" not in history.text
    assert history.json() == client.get("/history?variant_id=3").json()
    before, success = history.json()
    assert before == failed
    assert success["outcome"] == "success" and success["number"] == 2
    assert success["finished_at"] == failed["retry_at"]
    assert success["random_id"] == failed["random_id"] == scheduled["random_id"]
    assert not success["local_recovery"]
    preview = client.get(success["receipt_url"]).json()
    assert preview["delivery"]["text"] == scheduled["text"]
    assert len(client.get("/history?outcome=success").json()) == 3
    assert client.get("/history?slot_id=3&platform=x").json() == []
    for query in ("slot_id=0", "variant_id=9223372036854775808", "outcome=oops", "platform=any"):
        assert client.get("/history?" + query).status_code == 422
    for row in history.json():
        print(row["due_at_utc"], row["started_at"], row["outcome"], row["error"], row["receipt_url"])


def test_pauses_without_claims_and_interrupted_history(campaign, monkeypatch):
    client, _, due = campaign
    engine = client.app.state.engine
    now = due.timestamp()
    monkeypatch.setattr(delivery, "time", lambda: now)
    with Session(engine) as session, session.begin():
        session.get(Variant, 1).revision += 1
    assert delivery._claim_or_replay(engine, 2)
    assert client.get("/history?outcome=sending").json()[0]["number"] == 1
    now += delivery.LEASE_SECONDS
    asyncio.run(process_due(engine))
    pause, = client.get("/history?outcome=paused").json()
    assert pause["slot_id"] == 1 and "revision" in pause["pause_reason"]
    assert pause["attempt_id"] is None and pause["started_at"] is None
    expired, completed = client.get("/history?slot_id=2").json()
    assert expired["outcome"] == "interrupted" and expired["error"] == "Claim expired"
    assert expired["claim_until"] == expired["finished_at"] == completed["started_at"]
    assert completed["outcome"] == "success"


def test_shutdown_does_not_claim_next_slot(campaign, monkeypatch):
    client, _, due = campaign
    monkeypatch.setattr(delivery, "time", lambda: due.timestamp())
    engine = client.app.state.engine
    states = iter([False, True])
    assert list(asyncio.run(process_due(engine, stopping=lambda: next(states)))) == [1]
    with Session(engine) as session:
        assert session.scalars(select(Attempt.slot_id)).all() == [1]


def test_history_survives_damaged_route_and_reports_paused_attempt(campaign, monkeypatch):
    client, _, due = campaign
    engine = client.app.state.engine
    monkeypatch.setattr(delivery, "time", lambda: due.timestamp())
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE slots SET destination=CAST(X'FF' AS TEXT) WHERE id=1")

    async def reject(self, item):
        raise ValueError("private transport details")

    monkeypatch.setattr(LocalPublisher, "publish", reject)
    asyncio.run(process_due(engine))
    response = client.get("/history?paused=true")
    assert "private transport details" not in response.text
    damaged, *failed = response.json()
    assert damaged["outcome"] == "paused" and "UTF-8" in damaged["pause_reason"]
    assert len(failed) == 2 and all(row["pause_reason"] for row in failed)
    assert client.get("/history?outcome=failed&paused=true").json() == failed
    assert client.get("/history?paused=false").json() == []


def test_launcher_stops_child_on_exit(campaign, monkeypatch):
    client, path, _ = campaign
    make_due(client, 1)
    monkeypatch.setenv("STUDIO_DB_PATH", str(path))
    for name in ("API_ID", "API_HASH", "BOT_TOKEN", "SESSION_PATH"):
        monkeypatch.setenv(f"TELEGRAM_{name}", "fake")
    server = launcher.StudioServer(port=0)

    async def run():
        task = asyncio.create_task(server.serve())
        try:
            await asyncio.to_thread(wait_for_success, client, 1)
            assert server.started and server.worker.is_alive()
            assert "TELEGRAM_BOT_TOKEN" not in os.environ
            worker_pid = server.worker.pid
        finally:
            server.should_exit = True
            await task
        assert not server.worker_failed
        assert worker_pid not in {p.pid for p in multiprocessing.active_children()}

    asyncio.run(run())


def test_busy_port_never_starts_worker(campaign, monkeypatch):
    client, path, _ = campaign
    make_due(client, 1)
    monkeypatch.setenv("STUDIO_DB_PATH", str(path))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = launcher.StudioServer(port=listener.getsockname()[1])
        with pytest.raises(SystemExit):
            server.run()
        assert not hasattr(server, "worker")
    assert client.get("/history").json() == []


def exit_before_scan(database, shutdown):
    shutdown.close()
    raise SystemExit(2)


def test_launcher_stops_api_when_worker_exits(campaign, monkeypatch):
    client, path, _ = campaign
    monkeypatch.setenv("STUDIO_DB_PATH", str(path))
    for name in ("API_ID", "API_HASH", "BOT_TOKEN", "SESSION_PATH"):
        monkeypatch.delenv(f"TELEGRAM_{name}", raising=False)
    monkeypatch.setattr(launcher, "run_worker", exit_before_scan)
    server = launcher.StudioServer(port=0)
    asyncio.run(asyncio.wait_for(server.serve(), timeout=25))
    assert server.worker_failed and all(not s.is_serving() for s in server.servers)
    assert client.get("/history").json() == []
