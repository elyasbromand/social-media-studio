import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from studio import delivery
from studio.db import open_database
from studio.delivery import Attempt, DeliveryPause, DuplicateInFlight, process_due, process_slot
from studio.posts import Post, Variant
from studio.publishers.base import Delivery, Receipt
from studio.publishers.local import MockPost
from studio.publishers.mock_x import MockXPublisher
from studio.slots import Slot

DUE = 1_893_456_000  # 2030-01-01T00:00:00Z
KEY = -(2**63)


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(delivery, "time", lambda: DUE)
    db = open_database(tmp_path / "delivery.sqlite3")
    with Session(db) as session, session.begin():
        session.add(Post(id=1, markdown="Smaller images"))
        for i, platform in enumerate(("x", "linkedin"), 1):
            copy = "Smaller images" if i == 1 else "Takeaway — Smaller images"
            session.add(Variant(
                id=i, post_id=1, platform=platform, status="approved", revision=2, text=copy,
            ))
            session.add(Slot(
                id=i, variant_id=i, due_at_utc="2030-01-01T00:00:00Z", revision=2,
                platform=platform, text=copy, publisher=f"mock_{platform}",
                destination=f"local:mock_{platform}", send_options={}, random_id=KEY + i - 1,
            ))
    try:
        yield db
    finally:
        db.dispose()


def check_slot(engine, slot_id, expected, posts, status="approved"):
    with Session(engine) as session:
        slot = session.get(Slot, slot_id)
        variant = session.get(Variant, slot.variant_id)
        assert variant.status == status
        assert slot.active == (status != "published")
        attempts = session.scalars(
            select(Attempt).where(Attempt.slot_id == slot_id).order_by(Attempt.id)
        ).all()
        assert [row.outcome for row in attempts] == expected
        previews = session.scalars(select(MockPost).where(MockPost.slot_id == slot_id)).all()
        assert len(previews) == posts
        payload = Delivery.model_validate(slot).payload()
        assert all(row.payload == payload for row in attempts + previews)
        assert all(row.random_id == slot.random_id for row in previews)
        for preview in previews:
            assert Delivery.model_validate_json(preview.payload).payload() == payload
        print(f"slot={slot_id} key={slot.random_id} attempts={expected} "
              f"previews={len(previews)} status={variant.status}")


def test_race_and_replay(engine, monkeypatch):
    start = Barrier(2)
    calls = []
    publish = MockXPublisher.publish

    async def observe(self, item):
        # A second writer can see the committed attempt before any publisher I/O.
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            assert connection.scalar(select(Attempt.outcome)) == "sending"
        calls.append(item)
        return await publish(self, item)

    def run():
        start.wait(timeout=10)
        return asyncio.run(process_slot(engine, 1))

    monkeypatch.setattr(MockXPublisher, "publish", observe)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = [workers.submit(run) for _ in range(2)]
    receipt = asyncio.run(process_slot(engine, 1))
    assert receipt == Receipt(1, "/previews/1")
    assert receipt in [result.result() for result in results]
    assert len(calls) == 1
    check_slot(engine, 1, ["success"], 1, "published")
    with pytest.raises(IntegrityError, match="UNIQUE"), engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO attempts (slot_id,number,payload,outcome,started_at,claim_until) "
            "VALUES (1,2,'{}','success',0,0)"
        )


def test_crash_after_insert(engine, monkeypatch):
    publish = MockXPublisher.publish
    receipts = []

    async def crash(self, item):
        receipts.append(await publish(self, item))
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(MockXPublisher, "publish", crash)
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(process_slot(engine, 1))
    check_slot(engine, 1, ["sending"], 1)
    assert asyncio.run(process_slot(engine, 1)) is None
    engine.dispose()
    monkeypatch.setattr(delivery, "time", lambda: DUE + delivery.LEASE_SECONDS)
    results = asyncio.run(process_due(engine))
    assert results == {1: receipts[0], 2: Receipt(2, "/previews/2")}
    assert asyncio.run(process_slot(engine, 1)) == receipts[0]
    assert asyncio.run(process_due(engine)) == {}
    check_slot(engine, 1, ["interrupted", "success"], 1, "published")
    check_slot(engine, 2, ["success"], 1, "published")


def test_saved_receipt_survives_atomic_rollback(engine, monkeypatch):
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER stop BEFORE UPDATE OF status ON variants "
            "BEGIN SELECT RAISE(ABORT, 'interrupted'); END"
        )
    with pytest.raises(IntegrityError, match="interrupted"):
        asyncio.run(process_slot(engine, 1))
    check_slot(engine, 1, ["received"], 1)
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TRIGGER stop")
    monkeypatch.setattr(delivery, "get_publisher", lambda *_: pytest.fail("second send"))
    assert asyncio.run(process_slot(engine, 1)) == Receipt(1, "/previews/1")
    check_slot(engine, 1, ["success"], 1, "published")
    with Session(engine) as session, session.begin():
        variant = session.get(Variant, 1)
        variant.status = "draft"
        variant.revision += 1
    assert asyncio.run(process_slot(engine, 1)) == Receipt(1, "/previews/1")
    with Session(engine) as session:
        assert session.get(Variant, 1).status == "draft"


@pytest.mark.parametrize(("field", "value"), [
    ("status", "draft"), ("status", "rejected"), ("text", "edited"),
    ("revision", 3), ("platform", "telegram"),
])
def test_approval_gate(engine, field, value):
    with Session(engine) as session, session.begin():
        setattr(session.get(Variant, 1), field, value)
    assert asyncio.run(process_due(engine)) == {1: None, 2: Receipt(1, "/previews/1")}
    check_slot(engine, 1, [], 0, value if field == "status" else "approved")
    with Session(engine) as session:
        assert "revision" in session.get(DeliveryPause, 1).reason


def test_future_and_inactive(engine, monkeypatch):
    monkeypatch.setattr(delivery, "time", lambda: DUE - 0.01)
    assert asyncio.run(process_slot(engine, 1)) is None
    assert asyncio.run(process_due(engine)) == {}
    check_slot(engine, 1, [], 0)
    with Session(engine) as session, session.begin():
        session.get(Slot, 1).active = False
    monkeypatch.setattr(delivery, "time", lambda: DUE)
    assert asyncio.run(process_slot(engine, 1)) is None
    assert asyncio.run(process_due(engine)) == {2: Receipt(1, "/previews/1")}


@pytest.mark.parametrize("options", [
    pytest.param("{", id="syntax"),
    pytest.param(b"\xff", id="encoding"),
    pytest.param(r'{"tag":"\ud800"}', id="unpaired-surrogate"),
    pytest.param('{"id":' + "9" * 5000 + "}", id="oversized-integer"),
    pytest.param("[" * 20000, id="excessive-nesting"),
])
def test_invalid_stored_options_do_not_block_batch(engine, options):
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE slots SET send_options = ? WHERE id = 1", (options,))
    assert asyncio.run(process_due(engine)) == {1: None, 2: Receipt(1, "/previews/1")}
    assert asyncio.run(process_due(engine)) == {}
    with Session(engine) as session:
        assert session.get(DeliveryPause, 1).reason in (
            "Invalid stored send options", "Invalid or changed delivery identity or payload",
        )
        assert session.scalars(select(Attempt.slot_id)).all() == [2]
        assert session.scalars(select(MockPost.slot_id)).all() == [2]


@pytest.mark.parametrize("corrupt", [
    "UPDATE slots SET send_options = CAST(X'FF' AS TEXT) WHERE id = 1",
    "UPDATE slots SET text = CAST(X'FF' AS TEXT) WHERE id = 1",
    "UPDATE slots SET publisher = CAST(X'FF' AS TEXT) WHERE id = 1",
    "UPDATE slots SET destination = CAST(X'FF' AS TEXT) WHERE id = 1",
    "UPDATE variants SET text = CAST(X'FF' AS TEXT) WHERE id = 1",
])
def test_unreadable_booking_is_isolated(engine, corrupt):
    with engine.begin() as connection:
        connection.exec_driver_sql(corrupt)
    assert asyncio.run(process_due(engine)) == {1: None, 2: Receipt(1, "/previews/1")}
    assert asyncio.run(process_due(engine)) == {}
    with Session(engine) as session:
        assert session.get(DeliveryPause, 1).reason == "Invalid UTF-8 in stored delivery data"
        assert session.scalars(select(Attempt.slot_id)).all() == [2]


@pytest.mark.parametrize("stage", ["insert", "receipt"])
def test_unreadable_preview_is_isolated(engine, stage):
    trigger = "INSERT ON mock_posts" if stage == "insert" else "UPDATE OF receipt_id ON attempts"
    with engine.begin() as connection:
        connection.exec_driver_sql(
            f"CREATE TRIGGER corrupt AFTER {trigger} WHEN NEW.slot_id = 1 "
            "BEGIN UPDATE mock_posts SET payload = CAST(X'FF' AS TEXT) WHERE slot_id = 1; END"
        )
    # An unreadable insert rolls back, while a stored receipt keeps its preview ID.
    preview_id = 1 if stage == "insert" else 2
    assert asyncio.run(process_due(engine)) == {1: None, 2: Receipt(preview_id, f"/previews/{preview_id}")}
    assert asyncio.run(process_due(engine)) == {}
    with Session(engine) as session:
        assert session.get(DeliveryPause, 1).reason == "Invalid UTF-8 in stored delivery data"
        assert session.get(Variant, 1).status == "approved"
        assert session.get(Attempt, 1).outcome == ("failed" if stage == "insert" else "received")


@pytest.mark.parametrize("options", ["CAST(X'FF' AS TEXT)", "'{'", "'[" + "9" * 5000 + "]'"],
                         ids=["invalid-text", "syntax", "oversized-integer"])
def test_unreadable_options_preserve_live_lease_then_close_expired_claim(engine, monkeypatch, options):
    claim = delivery._claim_or_replay(engine, 1)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"UPDATE slots SET send_options = {options} WHERE id = 1")
    assert asyncio.run(process_slot(engine, 1)) is None
    with Session(engine) as session:
        assert session.get(Attempt, claim.attempt_id).outcome == "sending"
        assert session.get(DeliveryPause, 1) is None

    expiry = DUE + delivery.LEASE_SECONDS
    monkeypatch.setattr(delivery, "time", lambda: expiry)
    assert asyncio.run(process_due(engine)) == {1: None, 2: Receipt(1, "/previews/1")}
    assert asyncio.run(process_due(engine)) == {}
    with Session(engine) as session:
        attempt = session.get(Attempt, claim.attempt_id)
        assert (attempt.outcome, attempt.finished_at, attempt.error) == (
            "interrupted", expiry, "Claim expired",
        )
        assert not session.get(DeliveryPause, 1).awaiting_receipt
        assert session.scalars(select(MockPost.slot_id)).all() == [2]


def test_decoding_fallback_does_not_pause_a_replacement(engine, monkeypatch):
    original_claim = delivery._claim_or_replay
    original_claim(engine, 1)
    monkeypatch.setattr(delivery, "time", lambda: DUE + delivery.LEASE_SECONDS)

    def replace_during_rollback(db, slot_id):
        try:
            with db.connect() as connection:
                connection.exec_driver_sql("SELECT CAST(X'FF' AS TEXT)").one()
        except OperationalError:
            original_claim(db, slot_id)
            raise

    monkeypatch.setattr(delivery, "_claim_or_replay", replace_during_rollback)
    assert asyncio.run(process_slot(engine, 1)) is None
    check_slot(engine, 1, ["interrupted", "sending"], 0)
    with Session(engine) as session:
        assert session.get(DeliveryPause, 1) is None


def test_unrelated_database_errors_propagate(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE attempts")
    with pytest.raises(OperationalError, match="no such table"):
        asyncio.run(process_slot(engine, 1))


def test_duplicate_backoff_then_success(engine, monkeypatch):
    publish = MockXPublisher.publish
    seen = []

    async def duplicate(self, item):
        seen.append(item)
        if len(seen) == 1:
            raise DuplicateInFlight("private")
        return await publish(self, item)

    monkeypatch.setattr(MockXPublisher, "publish", duplicate)
    assert asyncio.run(process_slot(engine, 1)) is None
    assert asyncio.run(process_slot(engine, 1)) is None
    check_slot(engine, 1, ["failed"], 0)
    with Session(engine) as session:
        assert session.scalar(select(Attempt.error)) == "RANDOM_ID_DUPLICATE"
    monkeypatch.setattr(delivery, "time", lambda: DUE + 1)
    assert asyncio.run(process_slot(engine, 1)) == Receipt(1, "/previews/1")
    assert seen[0] == seen[1] and seen[0].random_id == KEY
    check_slot(engine, 1, ["failed", "success"], 1, "published")


def test_timeout_limit_and_safe_errors(engine, monkeypatch):
    async def timeout(self, item):
        raise TimeoutError("secret")

    monkeypatch.setattr(MockXPublisher, "publish", timeout)
    for elapsed in (0, 1, 3, 99):
        monkeypatch.setattr(delivery, "time", lambda: DUE + elapsed)
        assert asyncio.run(process_slot(engine, 1)) is None
    check_slot(engine, 1, ["failed"] * 3, 0)
    with Session(engine) as session:
        assert set(session.scalars(select(Attempt.error))) == {"Delivery timed out"}
        assert session.get(DeliveryPause, 1).reason == "Delivery timed out"
    assert asyncio.run(process_due(engine)) == {2: Receipt(1, "/previews/1")}


@pytest.mark.parametrize("recovery", ["scan", "replay", "revoked", "changed_key"])
def test_insert_committed_after_final_timeout(engine, monkeypatch, recovery):
    release = Event()
    inserts = []
    calls = []

    def delayed_insert(publisher, item):
        assert release.wait(timeout=10)
        return publisher._store(item.slot_id, item.random_id, item.payload())

    async def timeout(self, item):
        calls.append(item)
        if len(calls) == 3:
            inserts.append(pool.submit(delayed_insert, self, item))
        raise TimeoutError

    monkeypatch.setattr(MockXPublisher, "publish", timeout)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            for elapsed in (0, 1, 3):
                monkeypatch.setattr(delivery, "time", lambda: DUE + elapsed)
                assert asyncio.run(process_slot(engine, 1)) is None
            with Session(engine) as session:
                assert session.get(DeliveryPause, 1).awaiting_receipt
                assert not session.scalar(select(MockPost))
        finally:
            release.set()
    receipt = inserts[0].result()
    engine.dispose()
    if recovery in ("revoked", "changed_key"):
        with Session(engine) as session, session.begin():
            if recovery == "revoked":
                session.get(Variant, 1).status = "rejected"
            else:
                session.get(Slot, 1).random_id = 42
        assert asyncio.run(process_slot(engine, 1)) is None
        with Session(engine) as session:
            assert not session.get(DeliveryPause, 1).awaiting_receipt
            assert session.get(Attempt, 3).outcome == "failed"
    else:
        if recovery == "scan":
            assert asyncio.run(process_due(engine))[1] == receipt
        assert asyncio.run(process_slot(engine, 1)) == receipt
        check_slot(engine, 1, ["failed", "failed", "success"], 1, "published")
        with Session(engine) as session:
            assert not session.get(DeliveryPause, 1)
    assert len(calls) == 3


@pytest.mark.parametrize("failure", ["timeout", "crash", "changed_key", "missing_preview"])
def test_last_attempt_reconciles_before_pausing(engine, monkeypatch, failure):
    publish = MockXPublisher.publish
    calls = []

    async def lose_reply(self, item):
        calls.append(item)
        if len(calls) < 3:
            raise TimeoutError
        if failure != "missing_preview":
            await publish(self, item)
        if failure == "timeout":
            raise TimeoutError
        raise asyncio.CancelledError

    monkeypatch.setattr(MockXPublisher, "publish", lose_reply)
    for elapsed in (0, 1):
        monkeypatch.setattr(delivery, "time", lambda: DUE + elapsed)
        assert asyncio.run(process_slot(engine, 1)) is None
    monkeypatch.setattr(delivery, "time", lambda: DUE + 3)
    if failure == "timeout":
        receipt = asyncio.run(process_slot(engine, 1))
    else:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(process_slot(engine, 1))
        if failure == "changed_key":
            with Session(engine) as session, session.begin():
                session.get(Slot, 1).random_id = 42
        engine.dispose()
        monkeypatch.setattr(delivery, "time", lambda: DUE + 3 + delivery.LEASE_SECONDS)
        receipt = asyncio.run(process_slot(engine, 1))

    assert asyncio.run(process_slot(engine, 1)) == receipt
    assert calls == [calls[0]] * 3
    with Session(engine) as session:
        if failure in ("changed_key", "missing_preview"):
            assert receipt is None and session.get(DeliveryPause, 1)
            assert session.get(Variant, 1).status == "approved"
            assert session.get(Attempt, 3).outcome == "interrupted"
        else:
            assert receipt == Receipt(1, "/previews/1")
            assert session.get(DeliveryPause, 1) is None
            check_slot(engine, 1, ["failed", "failed", "success"], 1, "published")


@pytest.mark.parametrize(("field", "value"), [
    ("random_id", 123), ("send_options", {"silent": True}), ("bot_id", 1), ("peer_id", 2),
    ("publisher", "mock_linkedin"), ("destination", "local:mock_linkedin"),
])
def test_changed_delivery_is_paused_on_reclaim(engine, monkeypatch, field, value):
    assert delivery._claim_or_replay(engine, 1)
    with Session(engine) as session, session.begin():
        setattr(session.get(Slot, 1), field, value)
    monkeypatch.setattr(delivery, "time", lambda: DUE + delivery.LEASE_SECONDS)
    assert asyncio.run(process_slot(engine, 1)) is None
    with Session(engine) as session:
        assert session.scalars(select(Attempt.outcome)).all() == ["interrupted"]
        assert session.get(DeliveryPause, 1)
        assert not session.scalar(select(MockPost))


def test_late_error_cannot_pause_new_owner(engine, monkeypatch):
    first = delivery._claim_or_replay(engine, 1)
    monkeypatch.setattr(delivery, "time", lambda: DUE + delivery.LEASE_SECONDS)
    assert asyncio.run(process_slot(engine, 1)) == Receipt(1, "/previews/1")
    assert not delivery._record(engine, first.attempt_id, ValueError("late"))
    with Session(engine) as session:
        assert not session.get(DeliveryPause, 1)
    check_slot(engine, 1, ["interrupted", "success"], 1, "published")


def test_unrelated_receipt_cannot_publish(engine, monkeypatch):
    other = asyncio.run(process_slot(engine, 2))

    async def wrong_receipt(self, item):
        return other

    monkeypatch.setattr(MockXPublisher, "publish", wrong_receipt)
    assert asyncio.run(process_slot(engine, 1)) is None
    check_slot(engine, 1, ["failed"], 0)
    with Session(engine) as session:
        assert session.get(DeliveryPause, 1).reason == "Unconfirmed preview receipt"
