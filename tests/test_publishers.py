import asyncio
import socket
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from studio.main import create_app
from studio.publishers.base import Delivery, SocialPublisher
from studio.publishers.local import MockPost
from studio.publishers.mock_linkedin import MockLinkedInPublisher
from studio.publishers.mock_x import MockXPublisher
from studio.publishers.registry import get_publisher
from studio.slots import Slot


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "mock_x")
    monkeypatch.setenv("STUDIO_PROFILES", "x,linkedin,telegram")
    path = tmp_path / "studio.sqlite3"
    with TestClient(create_app(path)) as client:
        post = client.post("/posts", json={"markdown": "# Pages\nSmaller images."}).json()
        yield client, post["id"], path


def book(client, post_id, platform, text):
    candidate = client.post(
        f"/posts/{post_id}/variants", json={"platform": platform, "text": text}
    )
    route = f"/variants/{candidate.json()['id']}"
    assert client.post(route + "/approve").status_code == 200
    due = datetime.now(UTC) + timedelta(days=1)
    result = client.post(route + "/slots", json={"due_at": due.isoformat()})
    assert result.status_code == 201
    with Session(client.app.state.engine) as session:
        return Delivery.model_validate(session.get(Slot, result.json()["id"]))


async def race(publisher: SocialPublisher, delivery: Delivery, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected network access")

    with monkeypatch.context() as blocked:
        blocked.setattr(socket, "getaddrinfo", offline)
        blocked.setattr(socket.socket, "connect", offline)
        return await asyncio.gather(*(publisher.publish(delivery) for _ in range(6)))


@pytest.mark.parametrize(("platform", "adapter", "text"), [
    ("x", MockXPublisher, "Exact  spacing — café 🙂 #web"),
    ("linkedin", MockLinkedInPublisher, "Takeaway — café\n\nKeep <tags> & quotes 'exact'."),
    ("telegram", MockXPublisher, "From the blog — café\n\nKeep the Telegram layout."),
])
def test_offline_publisher_contract(campaign, monkeypatch, platform, adapter, text):
    client, post_id, path = campaign
    delivery = book(client, post_id, platform, text)
    monkeypatch.setenv("TELEGRAM_PUBLISHER", "telegram")
    engine = client.app.state.engine
    publisher = get_publisher(delivery.publisher, engine)
    assert isinstance(publisher, adapter)
    receipts = asyncio.run(race(publisher, delivery, monkeypatch))
    receipt = receipts[0]
    assert receipts == [receipt] * 6
    assert receipt.url == f"/previews/{receipt.id}"
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(MockPost)) == 1
    with TestClient(create_app(path)) as restarted:
        replay = get_publisher(delivery.publisher, restarted.app.state.engine)
        assert asyncio.run(replay.publish(delivery)) == receipt
        response = restarted.get(receipt.url)
        assert response.status_code == 200
        assert response.json() == {"id": receipt.id, "delivery": delivery.model_dump(mode="json")}
        assert response.json()["delivery"]["random_id"] == str(delivery.random_id)
        assert response.json()["delivery"]["text"] == text
        assert restarted.get("/slots").json()[0]["active"] is True


def test_reject_misrouting_and_changed_payload(campaign):
    client, post_id, _ = campaign
    delivery = book(client, post_id, "x", "Approved copy")
    engine = client.app.state.engine
    publisher = get_publisher("mock_x", engine)
    with pytest.raises(ValueError):
        get_publisher("telegram", engine)
    with pytest.raises(ValueError):
        asyncio.run(get_publisher("mock_linkedin", engine).publish(delivery))
    for change in (
        {"text": "Edited"}, {"revision": 2}, {"slot_id": 999},
        {"destination": "external"}, {"random_id": ~delivery.random_id},
        {"send_options": {"silent": True}}, {"platform": "telegram"},
    ):
        with pytest.raises(ValueError):
            asyncio.run(publisher.publish(delivery.model_copy(update=change)))
    assert client.get("/previews/1").status_code == 404
    assert client.get(f"/previews/{2**63}").status_code == 422
    receipt = asyncio.run(publisher.publish(delivery))
    with pytest.raises(ValueError):
        asyncio.run(publisher.publish(delivery.model_copy(update={"text": "Changed"})))
    assert client.get(receipt.url).json()["delivery"]["text"] == "Approved copy"


def test_distinct_slots_with_identical_copy(campaign):
    client, post_id, _ = campaign
    other = client.post("/posts", json={"markdown": "Another article"}).json()["id"]
    publisher = get_publisher("mock_x", client.app.state.engine)
    first = book(client, post_id, "x", "Same copy")
    second = book(client, other, "x", "Same copy")
    assert asyncio.run(publisher.publish(first)) != asyncio.run(publisher.publish(second))
