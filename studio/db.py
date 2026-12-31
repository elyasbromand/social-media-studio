import os
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy import URL, create_engine, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = "data/studio.sqlite3"


class Base(DeclarativeBase):
    pass


def resolve_db_path(path: str | Path | None = None) -> Path:
    if path is None:
        path = os.environ.get("STUDIO_DB_PATH")
    if path is None:
        path = dotenv_values(PROJECT_ROOT / ".env").get("STUDIO_DB_PATH")
    return (PROJECT_ROOT / Path(path or DEFAULT_DB_PATH).expanduser()).resolve()


def open_database(path: str | Path | None = None) -> Engine:
    # Register all mapped tables before create_all, even when the worker opens SQLite first.
    from studio import delivery  # noqa: F401

    database_path = resolve_db_path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite+pysqlite", database=str(database_path)))
    try:
        with engine.begin() as connection:
            # Serialize schema initialization if the API and seed start together.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(connection)
            if "posts" in Base.metadata.tables:
                columns = inspect(connection).get_columns("posts")
                if not any(column["name"] == "source_url" for column in columns):
                    connection.exec_driver_sql("ALTER TABLE posts ADD COLUMN source_url TEXT")
    except Exception:
        engine.dispose()
        raise
    return engine
