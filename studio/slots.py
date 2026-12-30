import os
import re
import secrets
from datetime import UTC, datetime
from typing import Annotated

from dotenv import dotenv_values
from fastapi import APIRouter, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import JSON, ForeignKey, Index, UniqueConstraint, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from studio.db import PROJECT_ROOT, Base
from studio.posts import Variant

router = APIRouter(tags=["Calendar"])
VariantId = Annotated[int, Path(ge=-(2**63), lt=2**63)]


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (
        UniqueConstraint("variant_id", "due_at_utc"),
        Index("one_active_slot", "variant_id", unique=True, sqlite_where=text("active = 1")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    variant_id: Mapped[int] = mapped_column(ForeignKey("variants.id"))
    # Fixed-width UTC strings sort chronologically and retain their zone in SQLite.
    due_at_utc: Mapped[str] = mapped_column(index=True)
    active: Mapped[bool] = mapped_column(default=True)
    revision: Mapped[int]
    platform: Mapped[str]
    text: Mapped[str]
    publisher: Mapped[str]
    destination: Mapped[str]
    bot_id: Mapped[int | None]
    peer_id: Mapped[int | None]
    send_options: Mapped[dict] = mapped_column(JSON)
    random_id: Mapped[int] = mapped_column(unique=True)


class Booking(BaseModel):
    model_config = ConfigDict(extra="forbid")
    due_at: str

    @field_validator("due_at")
    @classmethod
    def utc_second(cls, value: str) -> str:
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])", value
        ):
            raise ValueError("Use an ISO timestamp with seconds and Z or a UTC offset")
        try:
            instant = datetime.fromisoformat(value).astimezone(UTC)
        except (ValueError, OverflowError) as exc:
            raise ValueError("Invalid UTC instant") from exc
        return instant.isoformat(timespec="seconds").replace("+00:00", "Z")


class StoredSlot(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    variant_id: int
    due_at_utc: str
    active: bool
    revision: int
    platform: str
    text: str
    publisher: str
    destination: str
    send_options: dict
    random_id: int


def has_active_slot(session: Session, variant_id: int) -> bool:
    return session.scalar(select(Slot.id).where(Slot.variant_id == variant_id, Slot.active)) is not None


def _publisher(platform: str) -> str:
    if platform in ("x", "linkedin"):
        return f"mock_{platform}"
    if platform == "telegram":
        publisher = os.environ.get("TELEGRAM_PUBLISHER")
        if publisher is None:
            publisher = dotenv_values(PROJECT_ROOT / ".env").get("TELEGRAM_PUBLISHER", "mock_x")
        if publisher == "mock_x":
            return publisher
        # Only a future worker can supply verified numeric bot and peer IDs.
        if publisher == "telegram":
            raise HTTPException(409, "Telegram booking requires a verified bot and channel")
    raise HTTPException(409, "No supported publisher configured for this platform")


@router.post("/variants/{id}/slots", status_code=201, responses={200: {"model": StoredSlot}})
def book_slot(id: VariantId, body: Booking, request: Request, response: Response) -> StoredSlot:
    with Session(request.app.state.engine) as session, session.begin():
        # Serialize with edits and decisions before reading the approved snapshot.
        session.execute(text("BEGIN IMMEDIATE"))
        existing = session.scalar(
            select(Slot).where(Slot.variant_id == id, Slot.due_at_utc == body.due_at)
        )
        if existing is not None:
            response.status_code = 200
            return StoredSlot.model_validate(existing)

        variant = session.get(Variant, id)
        if variant is None:
            raise HTTPException(404, "Variant not found")
        if variant.status != "approved":
            raise HTTPException(409, f"Approval required before booking a {variant.status} variant")
        if datetime.fromisoformat(body.due_at) <= datetime.now(UTC):
            raise HTTPException(422, "The scheduled UTC second must be in the future")
        if has_active_slot(session, id):
            raise HTTPException(409, "This variant already has an active slot")

        publisher = _publisher(variant.platform)
        booking = (
            insert(Slot)
            .values(
                variant_id=id, due_at_utc=body.due_at, revision=variant.revision,
                platform=variant.platform, text=variant.text, publisher=publisher,
                destination=f"local:{publisher}", send_options={},
            )
            .on_conflict_do_nothing(index_elements=["random_id"])
            .returning(Slot)
        )
        for _ in range(5):
            random_id = int.from_bytes(secrets.token_bytes(8), "little", signed=True)
            slot = session.scalars(booking.values(random_id=random_id)).one_or_none()
            if slot is not None:
                return StoredSlot.model_validate(slot)
        raise HTTPException(503, "Unable to allocate a unique delivery ID")


@router.get("/slots")
def calendar(request: Request) -> list[StoredSlot]:
    with Session(request.app.state.engine) as session:
        rows = session.scalars(select(Slot).order_by(Slot.due_at_utc, Slot.id))
        return [StoredSlot.model_validate(row) for row in rows]
