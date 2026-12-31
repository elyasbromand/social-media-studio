import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from studio import slots
from studio.main import create_app


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin,telegram")
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    path = tmp_path / "calendar.db"
    with TestClient(create_app(path)) as client:
        post = client.post("/posts", json={"markdown": "Compress images."}).json()
        variants = client.post(f"/posts/{post['id']}/generate").json()
        routes = [f"/variants/{v['id']}" for v in variants]
        due = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
        yield client, routes, due, path


def book(client, route, due):
    return client.post(route + "/slots", json={"due_at": due.isoformat()})


def test_gate_snapshot_and_replay(campaign):
    client, (x, linkedin, _), due, path = campaign
    client.post(linkedin + "/reject")
    for route, state in [(x, "draft"), (linkedin, "rejected")]:
        result = book(client, route, due)
        assert result.status_code == 409
        assert state in result.json()["detail"]
        assert "approval" in result.json()["detail"].lower()
    assert client.get("/slots").json() == []
    client.patch(x, json={"text": "New copy"})
    approved = client.post(x + "/approve").json()
    result = book(client, x, due.replace(microsecond=999999))
    assert result.status_code == 201
    slot = result.json()
    assert slot["variant_id"] == approved["id"]
    assert slot["revision"] == 2 and slot["text"] == "New copy"
    assert slot["publisher"] == "mock_x" and slot["destination"] == "local:mock_x"
    assert slot["active"] and slot["send_options"] == {}
    assert slot["due_at_utc"] == due.isoformat().replace("+00:00", "Z")
    assert isinstance(slot["random_id"], str)
    assert -(2**63) <= int(slot["random_id"]) < 2**63
    assert client.patch(x, json={"text": "Changed"}).status_code == 409
    assert book(client, x, due + timedelta(seconds=1)).status_code == 409
    with TestClient(create_app(path)) as reopened:
        replay = book(reopened, x, due.astimezone(timezone(timedelta(hours=4, minutes=30))))
        assert replay.status_code == 200 and replay.json() == slot
        assert reopened.get("/slots").json() == [slot]
        assert reopened.get("/posts/1").json()["variants"][0] == approved


@pytest.mark.parametrize("invalid", [
    "2099-01-01T12:00:00", "2099-01-01", "2000-01-01T00:00:00Z", 4102444800,
    "9999-12-31T23:00:00-05:00", "2099-02-30T12:00:00Z", "2099-01-01T12:00:00+01:60",
])
def test_invalid_times(campaign, invalid):
    client, (x, *_), _, _ = campaign
    client.post(x + "/approve")
    assert client.post(x + "/slots", json={"due_at": invalid}).status_code == 422
    assert client.get("/slots").json() == []


def test_server_owns_snapshot(campaign, monkeypatch):
    client, (_, _, telegram), due, _ = campaign
    assert book(client, "/variants/0", due).status_code == 404
    client.post(telegram + "/approve")
    for field in ("random_id", "publisher", "destination", "text", "revision", "send_options"):
        body = {"due_at": due.isoformat(), field: "override"}
        assert client.post(telegram + "/slots", json=body).status_code == 422
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "telegram")
    assert book(client, telegram, due).status_code == 409
    assert client.get("/slots").json() == []
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    saved = book(client, telegram, due).json()
    assert saved["publisher"] == "mock_x"
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "telegram")
    assert book(client, telegram, due).json() == saved


def test_collision_and_calendar_order(campaign, monkeypatch):
    client, (x, linkedin, telegram), due, _ = campaign
    for route in (x, linkedin, telegram):
        client.post(route + "/approve")
    ids = iter([-(2**63), -(2**63), 2**63 - 1] + [2**63 - 1] * 5)
    monkeypatch.setattr(slots.secrets, "token_bytes", lambda n: next(ids).to_bytes(n, "little", signed=True))
    later = book(client, x, due + timedelta(hours=1)).json()
    earlier = book(client, linkedin, due).json()
    assert later["random_id"] == str(-(2**63))
    assert earlier["random_id"] == str(2**63 - 1)
    assert earlier["publisher"] == "mock_linkedin"
    assert book(client, telegram, due).status_code == 503
    assert client.get("/slots").json() == [earlier, later]


def test_concurrent_replay(campaign):
    client, (x, *_), due, _ = campaign
    client.post(x + "/approve")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: book(client, x, due), range(4)))
    assert sorted(r.status_code for r in results) == [200, 200, 200, 201]
    assert all(r.json() == results[0].json() for r in results)
    assert client.get("/slots").json() == [results[0].json()]


def test_completed_slot_replays_after_due_time(campaign):
    client, (x, *_), due, path = campaign
    client.post(x + "/approve")
    saved = book(client, x, due).json()
    past = "2000-01-01T00:00:00Z"
    # Simulate delivery and elapsed time before a replay.
    with sqlite3.connect(path) as db:
        db.execute("UPDATE slots SET active=0, due_at_utc=?", (past,))
        db.execute("UPDATE variants SET status='published' WHERE id=?", (saved["variant_id"],))
    replay = client.post(x + "/slots", json={"due_at": past})
    assert replay.status_code == 200
    assert replay.json() == {**saved, "active": False, "due_at_utc": past}
    client.post(x + "/reopen")
    client.post(x + "/approve")
    fresh = book(client, x, due).json()
    assert fresh["revision"] == 2 and fresh["random_id"] != saved["random_id"]
