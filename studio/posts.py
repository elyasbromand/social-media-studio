from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import Text
from sqlalchemy.orm import Mapped, Session, mapped_column
from starlette.concurrency import run_in_threadpool

from studio.db import Base
from studio import ingest

router = APIRouter()


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    markdown: Mapped[str] = mapped_column(Text)
    seed_key: Mapped[str | None] = mapped_column(unique=True)
    source_url: Mapped[str | None] = mapped_column(Text)


class CreatePost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    markdown: str | None = None
    url: str | None = None

    @model_validator(mode="after")
    def validate_input(self) -> "CreatePost":
        provided = self.model_fields_set
        if len(provided) != 1 or not (self.markdown or self.url or "").strip():
            raise ValueError("Provide exactly one nonblank markdown or url field")
        return self


class StoredPost(BaseModel):
    id: int
    markdown: str
    source_url: str | None = None


@router.post("/posts", status_code=status.HTTP_201_CREATED, response_model_exclude_none=True)
async def create_post(body: CreatePost, request: Request) -> StoredPost:
    if body.url is None:
        return await run_in_threadpool(_store_post, request, body.markdown, None)
    source_url = body.url.strip()
    try:
        markdown = await ingest.import_article(source_url)
    except ingest.ImportFailure as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return await run_in_threadpool(_store_post, request, markdown, source_url)


def _store_post(request: Request, markdown: str, source_url: str | None) -> StoredPost:
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        post = Post(markdown=markdown, source_url=source_url)
        session.add(post)
        session.commit()
        return StoredPost(id=post.id, markdown=post.markdown, source_url=post.source_url)


@router.get("/posts/{id}", response_model_exclude_none=True)
def read_post(
    id: Annotated[int, Path(ge=-(2**63), lt=2**63)], request: Request
) -> StoredPost:
    with Session(request.app.state.engine) as session:
        post = session.get(Post, id)
        if post is None:
            raise HTTPException(status_code=404, detail="Post not found")
        return StoredPost(id=post.id, markdown=post.markdown, source_url=post.source_url)
