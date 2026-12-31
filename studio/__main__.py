"""Run the local API and one independently scheduled delivery worker."""

import asyncio
import logging
import multiprocessing
import os

import uvicorn

from studio.db import resolve_db_path
from studio.main import create_app
from studio.worker import run_worker


class StudioServer(uvicorn.Server):
    def __init__(self, *, port: int = 8000):
        database = resolve_db_path()
        super().__init__(uvicorn.Config(create_app(database), host="127.0.0.1", port=port))
        self.database = str(database)
        self.worker_failed = False

    async def main_loop(self) -> None:
        # Uvicorn has completed the API lifespan startup (including SQLite
        # initialization) and bound localhost. Failed starts never send a post.
        context = multiprocessing.get_context("spawn")
        reader, writer = context.Pipe(duplex=False)
        self.worker = context.Process(
            name="studio-worker", target=run_worker, args=(self.database, reader),
        )
        with reader, writer:
            self.worker.start()
            reader.close()
            try:
                # The spawned child inherited its private environment. Remove
                # these values before the API starts processing requests.
                for name in ("API_ID", "API_HASH", "BOT_TOKEN", "SESSION_PATH"):
                    os.environ.pop(f"TELEGRAM_{name}", None)
                logging.getLogger("uvicorn.error").info("Started delivery worker [%d]", self.worker.pid)
                await super().main_loop()
            finally:
                writer.close()
                await self._stop_worker()

    async def _stop_worker(self) -> None:
        # Allow an in-flight publish (30s timeout) to record its result.
        try:
            await asyncio.to_thread(self.worker.join, 40)
        finally:
            if self.worker.is_alive():
                self.worker.terminate()
                self.worker.join()
            self.worker.close()

    async def on_tick(self, counter: int) -> bool:
        if not self.worker.is_alive():
            logging.getLogger("uvicorn.error").error("Delivery worker exited unexpectedly")
            self.worker_failed = True
            return True
        return await super().on_tick(counter)


def main() -> None:
    server = StudioServer()
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    if server.worker_failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
