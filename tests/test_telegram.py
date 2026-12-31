"""Offline Step 09 checks. Only Telethon's transport and the clock are replaced."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from telethon import TelegramClient, errors, functions, types

from studio import delivery, slots, telegram_once
from studio.delivery import Attempt, DeliveryPause, process_slot
from studio.main import create_app
from studio.posts import Variant
from studio.publishers import telegram_session
from studio.publishers.base import Delivery, Receipt
from studio.publishers.telegram import TelegramPublisher, TelegramSend, VerifiedTarget, verify_target
from studio.slots import Slot

KEY = -(2**63)
TEXT = "From the blog — Smaller images. **Plain** 🙂"
LINK = "https://t.me/example_channel/87"
TOKEN = "12345:fake_secret"


def updates(*items):
    return types.Updates(list(items), [], [], None, 1)


def message(peer=77, text=TEXT):
    return types.UpdateNewChannelMessage(
        types.Message(id=87, peer_id=types.PeerChannel(peer), message=text), 1, 1,
    )


class Transport:
    def __init__(self):
        self.me = types.User(id=12345, bot=True)
        self.channel = types.Channel(
            id=77, title="Demo", photo=types.ChatPhotoEmpty(), date=None, broadcast=True,
            username="Example_Channel", access_hash=987654321,
            admin_rights=types.ChatAdminRights(post_messages=True),
        )
        self.requests = []
        self.clients = []
        self.sign_ins = []
        self.disconnects = 0
        self.responses = []
        self.posts = {}

    def client(self, session, api_id, api_hash, **kwargs):
        self.clients.append((session, api_id, api_hash, kwargs))
        return self

    async def connect(self):
        pass

    async def disconnect(self):
        self.disconnects += 1

    async def get_me(self):
        return self.me

    async def sign_in(self, *, bot_token):
        self.sign_ins.append(bot_token)
        self.me = types.User(id=12345, bot=True)
        return self.me

    def add_event_handler(self, handler, event):
        assert event.types is types.UpdateMessageID
        self.receive = handler

    async def __call__(self, request):
        if isinstance(request, functions.contacts.ResolveUsernameRequest):
            assert request.username == "example_channel"
            return types.contacts.ResolvedPeer(types.PeerChannel(self.channel.id), [self.channel], [])
        assert isinstance(request, functions.messages.SendMessageRequest)
        with self.engine.begin() as db:
            db.exec_driver_sql("BEGIN IMMEDIATE")
            assert db.scalar(select(Attempt.id).where(Attempt.outcome == "sending"))
        self.requests.append(request)
        if self.responses:
            reply = self.responses.pop(0)
            if isinstance(reply, Exception):
                raise reply
            if callable(reply):
                return await reply(request)
            return reply
        key = self.me.id, request.peer.channel_id, request.random_id
        self.posts.setdefault(key, request.message)
        return updates(types.UpdateMessageID(87, request.random_id), message())


@pytest.fixture
def demo(tmp_path, monkeypatch):
    fake = Transport()
    for key, value in {
        "STUDIO_PROFILES": "x,linkedin,telegram", "TELEGRAM_PUBLISHER": "telegram",
        "TELEGRAM_API_ID": "123", "TELEGRAM_API_HASH": "a" * 32, "TELEGRAM_BOT_TOKEN": TOKEN,
        "TELEGRAM_CHANNEL": "@Example_Channel", "TELEGRAM_SESSION_PATH": str(tmp_path / "bot.session"),
        "STUDIO_DB_PATH": str(tmp_path / "studio.sqlite3"),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(telegram_session, "TelegramClient", fake.client)
    with TestClient(create_app()) as client:
        fake.api = client
        fake.engine = client.app.state.engine
        fake.now = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0).timestamp()
        monkeypatch.setattr(delivery, "time", lambda: fake.now)
        client.post("/posts", json={"markdown": "Images"})
        yield fake


def book(fake, monkeypatch, key=KEY, post_id=1):
    post = fake.api.post(f"/posts/{post_id}/variants", json={"platform": "telegram", "text": TEXT})
    route = f"/variants/{post.json()['id']}"
    assert fake.api.post(route + "/approve").status_code == 200
    due = datetime.fromtimestamp(fake.now, UTC).isoformat()
    with monkeypatch.context() as patch:
        patch.setattr(slots.secrets, "token_bytes", lambda n: key.to_bytes(n, "little", signed=True))
        return fake.api.post(route + "/slots", json={"due_at": due})


@pytest.fixture
def booked(demo, monkeypatch):
    asyncio.run(verify_target(demo.engine))
    response = book(demo, monkeypatch)
    assert response.status_code == 201
    assert response.json()["random_id"] == str(KEY)
    return demo


def run(fake):
    return asyncio.run(process_slot(fake.engine, 1))


def test_preflight_and_booking(demo, monkeypatch):
    demo.me = None
    asyncio.run(verify_target(demo.engine))
    assert demo.sign_ins == [TOKEN] and not demo.requests
    assert demo.clients[0][3] == dict(
        request_retries=0, connection_retries=0, auto_reconnect=False,
        raise_last_call_error=True, flood_sleep_threshold=0,
    )
    row = book(demo, monkeypatch).json()
    assert (row["bot_id"], row["peer_id"], row["destination"]) == (12345, 77, "@example_channel")
    assert row["send_options"] == {"no_webpage": True}
    assert len(demo.clients) == demo.disconnects == 1
    assert TOKEN not in str(row) and "987654321" not in str(row)
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    assert demo.api.post("/variants/1/slots", json={"due_at": row["due_at_utc"]}).json() == row


@pytest.mark.parametrize("problem", ["account", "bot", "permission", "group", "name"])
def test_failed_preflight_clears_target(demo, monkeypatch, problem):
    asyncio.run(verify_target(demo.engine))
    if problem == "account":
        demo.me.bot = False
    elif problem == "bot":
        demo.me.id += 1
    elif problem == "permission":
        demo.channel.admin_rights.post_messages = False
    elif problem == "group":
        demo.channel.broadcast = False
    else:
        demo.channel.username = "other_channel"
    with pytest.raises(ValueError):
        asyncio.run(verify_target(demo.engine))
    with Session(demo.engine) as session:
        assert not session.get(VerifiedTarget, 1)
    assert book(demo, monkeypatch).status_code == 409
    assert not demo.requests and demo.disconnects == 2


def test_api_needs_only_public_settings_after_verification(demo, monkeypatch):
    asyncio.run(verify_target(demo.engine))
    for name in ("API_HASH", "API_ID", "BOT_TOKEN", "SESSION_PATH"):
        monkeypatch.delenv("TELEGRAM_" + name)
    monkeypatch.setattr(telegram_session.Settings, "load", lambda *_: pytest.fail("private config"))
    assert book(demo, monkeypatch).status_code == 201
    assert len(demo.clients) == 1


def test_migration_retries_only_bot_sign_in(demo, monkeypatch):
    demo.me = None
    sign_in = demo.sign_in

    async def migrate(*, bot_token):
        monkeypatch.setattr(demo, "sign_in", sign_in)
        raise errors.UserMigrateError(None, capture=2)

    monkeypatch.setattr(demo, "sign_in", migrate)
    asyncio.run(verify_target(demo.engine))
    assert demo.sign_ins == [TOKEN] and not demo.requests


@pytest.mark.parametrize(("name", "value"), [
    ("API_HASH", ""), ("BOT_TOKEN", ""), ("SESSION_PATH", "data/studio.sqlite3"),
])
def test_invalid_worker_config_refuses_preflight(demo, monkeypatch, name, value):
    monkeypatch.setenv("TELEGRAM_" + name, value)
    with pytest.raises(ValueError):
        asyncio.run(verify_target(demo.engine))
    assert not demo.clients


@pytest.mark.parametrize("value", ["@other_channel", "@example_channel/path"])
def test_changed_channel_refuses_booking(demo, monkeypatch, value):
    asyncio.run(verify_target(demo.engine))
    monkeypatch.setenv("TELEGRAM_CHANNEL", value)
    assert book(demo, monkeypatch).status_code == 409
    assert not demo.requests


def test_replay_one_message(booked):
    first = run(booked)
    replay = run(booked)
    assert first == replay == Receipt(87, LINK)
    assert len(booked.requests) == len(booked.posts) == 1
    with Session(booked.engine) as session:
        assert session.get(Variant, 1).status == "published"
        assert not session.get(Slot, 1).active
        assert session.scalars(select(Attempt.outcome)).all() == ["success"]
        print(f"fake bot=12345 peer=77 random_id={KEY} links={first.url} {replay.url} "
              f"messages={len(booked.posts)} successes=1")


def test_duplicate_timeout_and_recovery(booked):
    async def lost(request):
        booked.posts[12345, 77, request.random_id] = request.message
        raise TimeoutError(TOKEN)

    booked.responses = [lost, errors.RandomIdDuplicateError(request=None)]
    assert run(booked) is None and run(booked) is None
    booked.now += 1
    assert run(booked) is None and run(booked) is None
    booked.now += 2
    assert run(booked) == run(booked) == Receipt(87, LINK)
    assert len(booked.posts) == 1 and len(booked.requests) == 3
    for request in booked.requests:
        assert request.random_id == KEY and request.message == TEXT
        assert request.peer == types.InputPeerChannel(77, 987654321)
        assert request.no_webpage and not request.allow_paid_floodskip and not request.allow_paid_stars
        assert bytes(request) == bytes(booked.requests[0])
    with Session(booked.engine) as session:
        attempts = session.scalars(select(Attempt).order_by(Attempt.id)).all()
        assert [a.error for a in attempts] == ["Delivery timed out", "RANDOM_ID_DUPLICATE", None]
        assert len({a.payload for a in attempts}) == 1
        print(f"fake attempts={[a.outcome for a in attempts]} errors={[a.error for a in attempts]} "
              f"keys={[r.random_id for r in booked.requests]} messages={len(booked.posts)}")


def test_direct_short_result_and_flood_wait(booked):
    booked.responses = [
        errors.FloodWaitError(request=None, capture=65), types.UpdateShortSentMessage(87, 1, 1, None),
    ]
    assert run(booked) is None
    booked.now += 64
    assert run(booked) is None and len(booked.requests) == 1
    booked.now += 1
    assert run(booked) == Receipt(87, LINK)


def test_two_slots_observe_bot_wait_and_cannot_share_a_receipt(booked, monkeypatch):
    other = booked.api.post("/posts", json={"markdown": "Another article"}).json()
    assert book(booked, monkeypatch, KEY + 1, other["id"]).status_code == 201
    booked.responses = [errors.FloodWaitError(request=None, capture=65)]
    assert asyncio.run(delivery.process_due(booked.engine)) == {1: None, 2: None}
    assert len(booked.requests) == 1
    booked.now += 65
    assert asyncio.run(delivery.process_due(booked.engine)) == {1: Receipt(87, LINK), 2: None}
    with Session(booked.engine) as session:
        assert session.get(DeliveryPause, 2).reason == "Conflicting Telegram receipt"
        assert session.get(TelegramSend, 2).message_id is None


@pytest.mark.parametrize("error", [
    errors.FloodWaitError(None, capture=60), errors.RandomIdDuplicateError(None),
])
def test_telethon_surfaces_rpc_error_once_without_network(error, monkeypatch):
    # Exercise the pinned client's real request loop against an in-memory sender.
    client = TelegramClient(
        None, 123, "a" * 32, request_retries=0, raise_last_call_error=True,
        flood_sleep_threshold=0, auto_reconnect=False, connection_retries=0,
    )
    request = functions.messages.SendMessageRequest(
        types.InputPeerChannel(77, 123), TEXT, random_id=KEY, no_webpage=True,
    )
    calls = []

    async def send(item, ordered):
        calls.append(item)
        raise error

    monkeypatch.setattr(client._sender, "send", send)
    with pytest.raises(type(error)):
        asyncio.run(client(request))
    assert calls == [request]


def test_async_mapping_survives_timeout_and_disabled_config(booked, monkeypatch):
    async def delayed(request):
        await booked.receive(types.UpdateMessageID(86, KEY + 1))
        await booked.receive(types.UpdateMessageID(87, KEY))
        raise TimeoutError

    booked.responses = [delayed]
    assert run(booked) is None
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    assert run(booked) == Receipt(87, LINK)
    assert len(booked.requests) == 1
    history = booked.api.get("/history?slot_id=1")
    assert TOKEN not in history.text and "987654321" not in history.text
    failed, recovered = history.json()
    assert failed["error"] == "Delivery timed out" and not failed["local_recovery"]
    assert recovered["local_recovery"] and recovered["outcome"] == "success"
    assert recovered["random_id"] == failed["random_id"] == str(KEY)
    assert (recovered["bot_id"], recovered["peer_id"]) == (12345, 77)
    assert (recovered["receipt_id"], recovered["receipt_url"]) == (87, LINK)


@pytest.mark.parametrize("failures,late", [(1, True), (3, True), (3, False)])
def test_late_mapping_preserves_every_duplicate(booked, failures, late):
    async def duplicate(request):
        if not late and len(booked.requests) == failures:
            await booked.receive(types.UpdateMessageID(87, KEY))
        raise errors.RandomIdDuplicateError(request)

    booked.responses = [duplicate] * failures
    finished = []
    for _ in range(failures):
        finished.append(booked.now)
        result = run(booked)
        booked.now += 10
    if late:
        assert result is None
        asyncio.run(booked.receive(types.UpdateMessageID(87, KEY)))
    else:
        assert result == Receipt(87, LINK)
    assert run(booked) == run(booked) == Receipt(87, LINK)
    assert len(booked.requests) == failures
    with Session(booked.engine) as session:
        rows = session.scalars(select(Attempt).order_by(Attempt.id)).all()
        assert [a.outcome for a in rows] == ["failed"] * failures + ["success"]
        assert [a.finished_at for a in rows[:-1]] == finished
        assert [a.error for a in rows] == ["RANDOM_ID_DUPLICATE"] * failures + [None]
        assert rows[-1].started_at == rows[-1].claim_until
        assert session.get(DeliveryPause, 1) is None
        print(f"fake late={late} attempts={[a.outcome for a in rows]} sends={len(booked.requests)}")


def test_expired_claim_with_mapping_retains_interruption(booked):
    async def interrupted(request):
        await booked.receive(types.UpdateMessageID(87, KEY))
        raise asyncio.CancelledError

    booked.responses = [interrupted]
    with pytest.raises(asyncio.CancelledError):
        run(booked)
    booked.now += delivery.LEASE_SECONDS
    assert run(booked) == run(booked) == Receipt(87, LINK)
    assert len(booked.requests) == 1
    with Session(booked.engine) as session:
        rows = session.scalars(select(Attempt).order_by(Attempt.id)).all()
        assert [a.outcome for a in rows] == ["interrupted", "success"]
        assert rows[0].finished_at == booked.now and rows[0].error == "Claim expired"
        assert rows[1].error is None


@pytest.mark.parametrize("reply", [
    updates(types.UpdateMessageID(87, KEY + 1), message()), updates(message()),
    updates(types.UpdateMessageID(87, KEY), message(peer=78)),
    updates(types.UpdateMessageID(87, KEY), message(text="Other post")),
    updates(types.UpdateMessageID(87, KEY), types.UpdateMessageID(88, KEY)),
    types.UpdateShortSentMessage(0, 1, 1, None),
])
def test_unconfirmed_receipts_never_succeed(booked, reply):
    booked.responses = [reply] * 3
    for _ in range(4):
        assert run(booked) is None
        booked.now += 60
    with Session(booked.engine) as session:
        assert session.get(DeliveryPause, 1)
        assert session.get(TelegramSend, 1).message_id is None
        assert session.get(Variant, 1).status == "approved"
        assert session.get(Slot, 1).random_id == KEY
        assert 1 <= len(booked.requests) <= 3


@pytest.mark.parametrize("change", [
    "disabled", "bot", "peer", "rights", "token", "username", "options", "random_id", "revision",
])
def test_changed_identity_or_payload_pauses(booked, monkeypatch, change):
    if change == "disabled":
        monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    elif change == "bot":
        booked.me.id += 1
    elif change == "peer":
        booked.channel.id += 1
    elif change == "rights":
        booked.channel.admin_rights.post_messages = False
    elif change == "token":
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "88888:other")
    elif change == "username":
        monkeypatch.setenv("TELEGRAM_CHANNEL", "@other_channel")
    else:
        with Session(booked.engine) as session, session.begin():
            slot = session.get(Slot, 1)
            if change == "options":
                # ORM dirty checking considers 1 == True. Force the actual JSON change.
                session.execute(update(Slot).values(send_options={"no_webpage": 1}))
                session.refresh(slot)
                assert type(slot.send_options["no_webpage"]) is int
            elif change == "random_id":
                slot.random_id += 1
            else:
                session.get(Variant, 1).revision += 1
    assert run(booked) is None and not booked.requests
    with Session(booked.engine) as session:
        assert session.get(DeliveryPause, 1) and session.get(Slot, 1).active


def test_no_direct_send_without_claim(booked):
    with Session(booked.engine) as session:
        item = Delivery.model_validate(session.get(Slot, 1))
    with pytest.raises(ValueError):
        asyncio.run(TelegramPublisher(booked.engine).publish(item))
    assert len(booked.clients) == 1


def test_worker_command(demo, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["studio.telegram_once", "--verify"])
    telegram_once.main()
    assert book(demo, monkeypatch).status_code == 201
    monkeypatch.setattr("sys.argv", ["studio.telegram_once", "--send", "1"])
    telegram_once.main()
    telegram_once.main()
    assert capsys.readouterr().out.splitlines() == [
        "Verified bot=12345 peer=77 @example_channel", LINK, LINK,
    ]
    assert len(demo.posts) == 1
