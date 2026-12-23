from pathlib import Path

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from studio.db import open_database
from studio.posts import Post

SAMPLE_KEY = "page-load-time"
SAMPLE_MARKDOWN = """# Reduce page load time

Start by measuring the slowest page. Resize oversized images, then load
resources below the fold only when readers scroll toward them.

Measure again on a slow connection to check whether the changes helped.
"""


def seed_sample(db_path: str | Path | None = None) -> int:
    engine = open_database(db_path)
    try:
        with Session(engine) as session, session.begin():
            session.execute(
                insert(Post)
                .values(seed_key=SAMPLE_KEY, markdown=SAMPLE_MARKDOWN)
                .on_conflict_do_nothing(index_elements=[Post.seed_key])
            )
            return session.execute(
                select(Post.id).where(Post.seed_key == SAMPLE_KEY)
            ).scalar_one()
    finally:
        engine.dispose()


if __name__ == "__main__":
    print(seed_sample())
