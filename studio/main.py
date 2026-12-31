from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from studio.db import open_database
from studio.history import router as history_router
from studio.posts import router
from studio.profiles import configured_profiles
from studio.publishers.local import router as previews_router
from studio.review import router as review_router
from studio.slots import router as slots_router


def create_app(db_path: str | Path | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.profiles = configured_profiles()
        engine = open_database(db_path)
        app.state.engine = engine
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Social Media Studio", lifespan=lifespan)
    app.include_router(router)
    app.include_router(review_router)
    app.include_router(slots_router)
    app.include_router(previews_router)
    app.include_router(history_router)
    return app
