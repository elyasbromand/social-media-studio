from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, model_validator
from sqlalchemy import ForeignKey, Text, UniqueConstraint, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, Session, mapped_column
from starlette.concurrency import run_in_threadpool

from studio.db import Base
from studio import ingest
from studio.generate import draft_text
from studio.profiles import ProfileViolation, validate_candidate

router = APIRouter()
PostId = Annotated[int, Path(ge=-(2**63), lt=2**63)]


class Post(Base):
    __tablename__ = "posts"

    id: Mapped[int] = mapped_column(primary_key=True)
    markdown: Mapped[str] = mapped_column(Text)
    seed_key: Mapped[str | None] = mapped_column(unique=True)
    source_url: Mapped[str | None] = mapped_column(Text)


class Variant(Base):
    __tablename__ = "variants"
    __table_args__ = (UniqueConstraint("post_id", "platform"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"))
    platform: Mapped[str]
    text: Mapped[str] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(default="draft")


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


class StoredVariant(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    platform: str
    text: str
    revision: int
    status: str


class CreateVariant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform: str
    text: str


class StoredPost(BaseModel):
    id: int
    markdown: str
    source_url: str | None = None
    variants: list[StoredVariant] | None = None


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
def read_post(id: PostId, request: Request) -> StoredPost:
    with Session(request.app.state.engine) as session:
        post = _get_post(session, id)
        variants = _variants_for_post(session, id)
        return StoredPost(
            id=post.id, markdown=post.markdown, source_url=post.source_url,
            variants=[StoredVariant.model_validate(variant) for variant in variants] or None,
        )


@router.post("/posts/{id}/generate")
def generate_variants(id: PostId, request: Request) -> list[StoredVariant]:
    platforms = request.app.state.profiles
    with Session(request.app.state.engine) as session:
        post = _get_post(session, id)
        existing = {variant.platform for variant in _variants_for_post(session, id)}
        for platform in platforms:
            if platform not in existing:
                text = _validate_text(platform, draft_text(platform, post.markdown))
                session.execute(_insert_variant(id, platform, text))
        variants = {variant.platform: variant for variant in _variants_for_post(session, id)}
        result = [StoredVariant.model_validate(variants[platform]) for platform in platforms]
        session.commit()
        return result


@router.post("/posts/{id}/variants", status_code=status.HTTP_201_CREATED)
def create_variant(id: PostId, body: CreateVariant, request: Request) -> StoredVariant:
    with Session(request.app.state.engine) as session:
        _get_post(session, id)
        text = _validate_text(body.platform, body.text)
        variant = session.scalars(_insert_variant(id, body.platform, text).returning(Variant)).one_or_none()
        if variant is None:
            raise HTTPException(status_code=409, detail="Variant already exists for this platform")
        result = StoredVariant.model_validate(variant)
        session.commit()
        return result


def _get_post(session: Session, id: int) -> Post:
    post = session.get(Post, id)
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


def _variants_for_post(session: Session, id: int) -> list[Variant]:
    return list(session.scalars(select(Variant).where(Variant.post_id == id).order_by(Variant.id)))


def _insert_variant(id: int, platform: str, text: str):
    return (
        insert(Variant)
        .values(post_id=id, platform=platform, text=text)
        .on_conflict_do_nothing(index_elements=["post_id", "platform"])
    )


def _validate_text(platform: str, text: str) -> str:
    try:
        return validate_candidate(platform, text)
    except ProfileViolation as exc:
        raise HTTPException(status_code=422, detail=exc.detail) from exc
