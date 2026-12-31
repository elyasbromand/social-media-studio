"""Process due bookings once. All timestamps on attempts are UTC Unix seconds."""

import asyncio
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from time import time

from sqlalchemy import ForeignKey, Index, select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Mapped, Session, mapped_column

from studio.db import Base
from studio.posts import Variant
from studio.publishers.base import Delivery, Receipt
from studio.publishers.registry import get_publisher, lookup_receipt, valid_route
from studio.slots import Slot

LEASE_SECONDS = 60
MAX_ATTEMPTS = 3


class DuplicateInFlight(Exception):
    """A publisher reported RANDOM_ID_DUPLICATE without a confirmed receipt."""


class Attempt(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        Index("one_success", "slot_id", unique=True, sqlite_where=text("outcome = 'success'")),
        Index(
            "one_claim", "slot_id", unique=True,
            sqlite_where=text("outcome IN ('sending', 'received')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"), index=True)
    number: Mapped[int]
    payload: Mapped[str]
    outcome: Mapped[str]
    started_at: Mapped[float]
    claim_until: Mapped[float]
    finished_at: Mapped[float | None]
    retry_at: Mapped[float | None]
    error: Mapped[str | None]
    receipt_id: Mapped[int | None]
    receipt_url: Mapped[str | None]


class DeliveryPause(Base):
    """Keep the active booking locked even when no send was safe to attempt."""

    __tablename__ = "delivery_pauses"

    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"), primary_key=True)
    reason: Mapped[str]
    awaiting_receipt: Mapped[bool] = mapped_column(default=False)


@dataclass(frozen=True)
class _Claim:
    attempt_id: int
    delivery: Delivery | None  # None when the receipt was recovered locally.


def _utc_second(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _pause(session: Session, slot_id: int, reason: str, *, awaiting_receipt: bool = False) -> None:
    values = {"reason": reason, "awaiting_receipt": awaiting_receipt}
    session.execute(
        insert(DeliveryPause).values(slot_id=slot_id, **values)
        .on_conflict_do_update(index_elements=["slot_id"], set_=values)
    )


def _load_slot(session: Session, slot_id: int) -> Slot | None:
    try:
        return session.get(Slot, slot_id)
    except (ValueError, RecursionError):
        # SQLite's JSON decoder can reject syntax, encoding, integer size or nesting.
        _pause(session, slot_id, "Invalid stored send options")
        return None


def _approved(session: Session, slot: Slot, previous: Attempt | None) -> Delivery | None:
    variant = session.get(Variant, slot.variant_id)
    if (
        variant is None or variant.status != "approved" or variant.revision != slot.revision
        or variant.platform != slot.platform or variant.text != slot.text
    ):
        _pause(session, slot.id, "Approved revision no longer matches")
        return None
    try:
        delivery = Delivery.model_validate(slot)
        payload = delivery.payload()
        # The preview reader must be able to decode the exact bytes we commit.
        if (
            valid_route(delivery)
            and (previous is None or previous.payload == payload)
            and Delivery.model_validate_json(payload).payload() == payload
        ):
            return delivery
    except (ValueError, RecursionError):
        pass
    _pause(session, slot.id, "Invalid or changed delivery identity or payload")
    return None


def _save_receipt(attempt: Attempt, receipt: Receipt) -> None:
    # History keeps the original timeout or expiry as a diagnostic after recovery.
    # The outcome and confirmed receipt determine whether delivery succeeded.
    attempt.receipt_id = receipt.id
    attempt.receipt_url = receipt.url
    attempt.outcome = "received"
    attempt.finished_at = None


def _recover_or_pause(session: Session, attempt: Attempt, reason: str) -> bool:
    # The send budget limits publisher calls, not reconciliation of committed posts.
    slot = _load_slot(session, attempt.slot_id)
    if slot is None or not slot.active:
        return False
    delivery = _approved(session, slot, attempt)
    if delivery is None:
        return False
    receipt = lookup_receipt(session, delivery)
    if receipt is None:
        # A timed-out publisher thread may still commit after this transaction.
        _pause(session, slot.id, reason, awaiting_receipt=True)
        return False
    pause = session.get(DeliveryPause, slot.id)
    if pause:
        session.delete(pause)
    _save_receipt(attempt, receipt)
    return True


def _has_live_claim(session: Session, slot_id: int, now: float) -> bool:
    """Resolve the lease under the write lock without decoding any payload."""
    claim = session.execute(
        select(Attempt.id, Attempt.claim_until)
        .where(Attempt.slot_id == slot_id, Attempt.outcome == "sending")
    ).one_or_none()
    if claim is None:
        return False
    if claim.claim_until > now:
        return True
    session.execute(
        update(Attempt).where(Attempt.id == claim.id)
        .values(outcome="interrupted", finished_at=now, error="Claim expired")
    )
    return False


def _claim_or_replay(engine: Engine, slot_id: int) -> _Claim | Receipt | None:
    with Session(engine) as session, session.begin():
        # Serialize the eligibility check and conditional claim with bookings and edits.
        session.execute(text("BEGIN IMMEDIATE"))
        now = time()
        if _has_live_claim(session, slot_id, now):
            return None
        previous = session.scalar(
            select(Attempt).where(Attempt.slot_id == slot_id).order_by(Attempt.id.desc()).limit(1)
        )
        if previous and previous.outcome == "success":
            return Receipt(previous.receipt_id, previous.receipt_url)
        slot = _load_slot(session, slot_id)
        if slot is None or not slot.active or slot.due_at_utc > _utc_second(now):
            return None
        pause = session.get(DeliveryPause, slot_id)
        if pause:
            # Exhaustion allows only local reconciliation, never another send.
            if not pause.awaiting_receipt or previous is None:
                return None
            if _recover_or_pause(session, previous, pause.reason):
                return _Claim(previous.id, None)
            return None
        if previous:
            if previous.outcome == "received":
                return _finalize(session, previous, slot)
            if previous.retry_at is not None and previous.retry_at > now:
                return None
            if previous.number >= MAX_ATTEMPTS:
                if _recover_or_pause(session, previous, "Attempt limit reached"):
                    return _Claim(previous.id, None)
                return None

        delivery = _approved(session, slot, previous)
        if delivery is None:
            return None
        attempt = Attempt(
            slot_id=slot_id, number=previous.number + 1 if previous else 1,
            payload=delivery.payload(), outcome="sending", started_at=now,
            claim_until=now + LEASE_SECONDS,
        )
        session.add(attempt)
        session.flush()
        return _Claim(attempt.id, delivery)


def _fail(session: Session, attempt: Attempt, reason: str, *, permanent: bool = False) -> None:
    attempt.finished_at = time()
    attempt.error = reason
    attempt.outcome = "failed"
    if permanent:
        _pause(session, attempt.slot_id, reason)
    elif attempt.number >= MAX_ATTEMPTS:
        _recover_or_pause(session, attempt, reason)
    else:
        attempt.retry_at = attempt.finished_at + 2 ** (attempt.number - 1)


def _record(engine: Engine, attempt_id: int, result: Receipt | Exception) -> bool:
    with Session(engine) as session, session.begin():
        session.execute(text("BEGIN IMMEDIATE"))
        attempt = session.get(Attempt, attempt_id)
        # A late reply must never complete or pause a replacement claim.
        if attempt.outcome != "sending":
            return False
        if isinstance(result, DuplicateInFlight):
            _fail(session, attempt, "RANDOM_ID_DUPLICATE")
        elif isinstance(result, ValueError):
            _fail(session, attempt, "Publisher rejected the frozen delivery", permanent=True)
        elif isinstance(result, Exception):
            # Never persist arbitrary exception text, which may contain credentials.
            reason = "Delivery timed out" if isinstance(result, TimeoutError) else "Publisher failed"
            _fail(session, attempt, reason)
        else:
            delivery = Delivery.model_validate_json(attempt.payload)
            if (
                isinstance(result, Receipt) and type(result.id) is int
                and result == lookup_receipt(session, delivery)
            ):
                _save_receipt(attempt, result)
            else:
                _fail(session, attempt, "Unconfirmed preview receipt", permanent=True)
        return attempt.outcome == "received"


def _finalize(session: Session, attempt: Attempt, slot: Slot | None) -> Receipt | None:
    receipt = Receipt(attempt.receipt_id, attempt.receipt_url)
    if attempt.outcome == "success":
        return receipt
    if slot is None or not slot.active or attempt.outcome != "received":
        return None
    if session.get(DeliveryPause, slot.id):
        return None
    delivery = _approved(session, slot, attempt)
    if delivery is None:
        return None
    if lookup_receipt(session, delivery) != receipt:
        _pause(session, slot.id, "Saved receipt no longer matches")
        return None
    attempt.outcome = "success"
    attempt.finished_at = time()
    session.get(Variant, slot.variant_id).status = "published"
    slot.active = False
    return receipt


async def _deliver(engine: Engine, claim: _Claim) -> Receipt | None:
    # The claim and attempt are committed. No connection is held during delivery.
    if claim.delivery is not None:
        try:
            publisher = get_publisher(claim.delivery.publisher, engine)
            async with asyncio.timeout(LEASE_SECONDS / 2):
                result = await publisher.publish(claim.delivery)
        except OperationalError:
            raise
        except Exception as exc:
            result = exc
        if not _record(engine, claim.attempt_id, result):
            return None

    # A crash here leaves a durable receipt for the next caller to finalize locally.
    with Session(engine) as session, session.begin():
        session.execute(text("BEGIN IMMEDIATE"))
        attempt = session.get(Attempt, claim.attempt_id)
        return _finalize(session, attempt, _load_slot(session, attempt.slot_id))


async def process_slot(engine: Engine, slot_id: int) -> Receipt | None:
    """Return a confirmed receipt, or None if no delivery completed on this call."""
    claim = None
    try:
        claim = _claim_or_replay(engine, slot_id)
        if not isinstance(claim, _Claim):
            return claim
        return await _deliver(engine, claim)
    except OperationalError as exc:
        # sqlite3 has no distinct error code for undecodable TEXT. Check the
        # driver's prefix so unrelated errors propagate. Retest on upgrades.
        if not (
            isinstance(exc.orig, sqlite3.OperationalError)
            and str(exc.orig).startswith("Could not decode to UTF-8 column '")
        ):
            raise

    # The failing transaction has rolled back. Use only IDs to avoid rereading
    # unreadable data, and never pause a replacement claim or a completed slot.
    reason = "Invalid UTF-8 in stored delivery data"
    with Session(engine) as session, session.begin():
        session.execute(text("BEGIN IMMEDIATE"))
        if not session.scalar(select(Slot.active).where(Slot.id == slot_id)):
            return None
        if isinstance(claim, _Claim):
            outcome = session.scalar(select(Attempt.outcome).where(Attempt.id == claim.attempt_id))
            if outcome not in ("sending", "received"):
                return None
            if outcome == "sending":
                session.execute(
                    update(Attempt).where(Attempt.id == claim.attempt_id)
                    .values(outcome="failed", error=reason, finished_at=time())
                )
        elif _has_live_claim(session, slot_id, time()):
            # The first transaction rolled back any expiry update. Check again
            # under this lock in case someone else has since taken the lease.
            return None
        _pause(session, slot_id, reason)
    return None


async def process_due(engine: Engine) -> dict[int, Receipt | None]:
    """Scan once in booking order. Recheck eligibility inside each claim."""
    with Session(engine) as session:
        due = session.execute(
            select(Slot.id, DeliveryPause.awaiting_receipt)
            .outerjoin(DeliveryPause)
            .where(
                Slot.active, Slot.due_at_utc <= _utc_second(time()),
                DeliveryPause.awaiting_receipt.is_not(False),
            )
            .order_by(Slot.due_at_utc, Slot.id)
        ).all()
    results = {}
    for slot_id, awaiting_receipt in due:
        receipt = await process_slot(engine, slot_id)
        if not awaiting_receipt or receipt is not None:
            results[slot_id] = receipt
    return results
