"""Read delivery history without loading private payloads or decoded send options."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import LargeBinary, cast, or_, select
from sqlalchemy.orm import Session

from studio.delivery import Attempt, DeliveryPause
from studio.slots import Slot

router = APIRouter(tags=["History"])
Identifier = Annotated[int, Query(ge=1, lt=2**63)]
Outcome = Literal["sending", "received", "failed", "interrupted", "success", "paused"]


class HistoryEntry(BaseModel):
    slot_id: int
    variant_id: int
    revision: int
    platform: str
    publisher: str
    destination: str
    bot_id: int | None
    peer_id: int | None
    random_id: str
    due_at_utc: datetime
    pause_reason: str | None
    attempt_id: int | None
    number: int | None
    outcome: Outcome
    started_at: datetime | None
    claim_until: datetime | None
    finished_at: datetime | None
    retry_at: datetime | None
    local_recovery: bool
    error: str | None
    receipt_id: int | None
    receipt_url: str | None


def _utc(seconds: float | None) -> datetime | None:
    return datetime.fromtimestamp(seconds, UTC) if seconds is not None else None


@router.get("/history")
def history(
    request: Request,
    slot_id: Identifier | None = None,
    variant_id: Identifier | None = None,
    platform: Literal["x", "linkedin", "telegram"] | None = None,
    outcome: Outcome | None = None,
    paused: bool | None = None,
) -> list[HistoryEntry]:
    # A rejected snapshot can pause before the first claim. Include that slot
    # without inventing an attempt number or timestamp.
    query = (
        select(
            Slot.id.label("slot_id"), Slot.variant_id, Slot.revision,
            # A damaged routing string can itself be the reason for a pause.
            # Decode these separately so it can't hide all the other slots.
            cast(Slot.platform, LargeBinary).label("platform"),
            cast(Slot.publisher, LargeBinary).label("publisher"),
            cast(Slot.destination, LargeBinary).label("destination"),
            Slot.bot_id, Slot.peer_id, Slot.random_id,
            Slot.due_at_utc, DeliveryPause.reason.label("pause_reason"),
            Attempt.id.label("attempt_id"), Attempt.number, Attempt.outcome,
            Attempt.started_at, Attempt.claim_until, Attempt.finished_at, Attempt.retry_at,
            Attempt.error, Attempt.receipt_id, Attempt.receipt_url,
        )
        .select_from(Slot).outerjoin(Attempt).outerjoin(DeliveryPause, DeliveryPause.slot_id == Slot.id)
        .where(or_(Attempt.id.is_not(None), DeliveryPause.slot_id.is_not(None)))
        .order_by(Slot.due_at_utc, Slot.id, Attempt.id)
    )
    if slot_id is not None:
        query = query.where(Slot.id == slot_id)
    if variant_id is not None:
        query = query.where(Slot.variant_id == variant_id)
    if platform is not None:
        query = query.where(Slot.platform == platform)
    if outcome == "paused":
        query = query.where(Attempt.id.is_(None))
    elif outcome is not None:
        query = query.where(Attempt.outcome == outcome)
    if paused is not None:
        query = query.where(DeliveryPause.slot_id.is_not(None) if paused else DeliveryPause.slot_id.is_(None))

    entries = []
    with Session(request.app.state.engine) as session:
        for row in session.execute(query).mappings():
            entry = dict(row)
            for field in ("platform", "publisher", "destination"):
                entry[field] = row[field].decode("utf-8", errors="replace")
            entry["random_id"] = str(row.random_id)
            entry["outcome"] = row.outcome or "paused"
            entry["local_recovery"] = (
                row.started_at is not None and row.started_at == row.claim_until
            )
            for field in ("started_at", "claim_until", "finished_at", "retry_at"):
                entry[field] = _utc(row[field])
            entries.append(HistoryEntry(**entry))
    return entries
