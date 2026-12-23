from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import Text
from sqlalchemy.orm import Mapped, Session, mapped_column

from studio.db import Base

router = APIRouter()


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    markdown: Mapped[str] = mapped_column(Text)
    seed_key: Mapped[str | None] = mapped_column(unique=True)


class CreatePost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    markdown: str

    @field_validator("markdown")
    @classmethod
    def validate_markdown(cls, markdown: str) -> str:
        if not markdown.strip():
            raise ValueError("Markdown must not be blank")
        return markdown


class StoredPost(BaseModel):
    id: int
    markdown: str


@router.post("/posts", status_code=status.HTTP_201_CREATED)
def create_post(body: CreatePost, request: Request) -> StoredPost:
    with Session(request.app.state.engine, expire_on_commit=False) as session:
        post = Post(markdown=body.markdown)
        session.add(post)
        session.commit()
        return StoredPost(id=post.id, markdown=post.markdown)


@router.get("/posts/{id}")
def read_post(
    id: Annotated[int, Path(ge=-(2**63), lt=2**63)], request: Request
) -> StoredPost:
    with Session(request.app.state.engine) as session:
        post = session.get(Post, id)
        if post is None:
            raise HTTPException(status_code=404, detail="Post not found")
        return StoredPost(id=post.id, markdown=post.markdown)
