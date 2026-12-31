import os

from dotenv import dotenv_values
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from studio.db import PROJECT_ROOT
from studio.publishers import telegram
from studio.publishers.base import Delivery, PublisherRejected, Receipt, SocialPublisher
from studio.publishers.mock_linkedin import MockLinkedInPublisher
from studio.publishers.mock_x import MockXPublisher

_PUBLISHERS = {
    MockXPublisher.name: MockXPublisher,
    MockLinkedInPublisher.name: MockLinkedInPublisher,
    telegram.TelegramPublisher.name: telegram.TelegramPublisher,
}


def _setting(name: str, default: str) -> str:
    if name in os.environ:
        return os.environ[name]
    return dotenv_values(PROJECT_ROOT / ".env").get(name, default) or ""


def booking_route(session: Session, platform: str) -> dict:
    """Resolve settings only when creating a new booking."""
    if platform in ("x", "linkedin"):
        publisher = f"mock_{platform}"
    elif platform == "telegram":
        publisher = _setting("TELEGRAM_PUBLISHER", "mock_x")
        if publisher == "telegram":
            return telegram.booking_route(session, _setting("TELEGRAM_CHANNEL", ""))
        if publisher != "mock_x":
            raise ValueError("Unsupported Telegram publisher")
    else:
        raise ValueError("Unsupported platform")
    return dict(publisher=publisher, destination=f"local:{publisher}", send_options={})


def freeze_booking(session: Session, slot) -> None:
    if slot.publisher == "telegram":
        session.add(telegram.TelegramSend(
            slot_id=slot.id, payload=Delivery.model_validate(slot).payload(),
            peer_id=slot.peer_id, random_id=slot.random_id,
        ))


def valid_route(session: Session, delivery: Delivery) -> bool:
    """Check a frozen booking without consulting today's settings."""
    if delivery.publisher == "telegram":
        return telegram.valid_route(session, delivery)
    return (
        delivery.platform in ("x", "linkedin", "telegram")
        and delivery.publisher == ("mock_linkedin" if delivery.platform == "linkedin" else "mock_x")
        and delivery.destination == f"local:{delivery.publisher}"
        and delivery.bot_id is None and delivery.peer_id is None
        and session.get(telegram.TelegramSend, delivery.slot_id) is None
    )


def lookup_receipt(session: Session, delivery: Delivery) -> Receipt | None:
    """Reconcile durable evidence locally, without invoking publish or network I/O."""
    return _PUBLISHERS[delivery.publisher].lookup_receipt(session, delivery)


def get_publisher(name: str, engine: Engine) -> SocialPublisher:
    """Use the frozen publisher name, never redirect an existing booking."""
    if name == "telegram" and _setting("TELEGRAM_PUBLISHER", "mock_x") != "telegram":
        raise PublisherRejected("Live Telegram publishing is disabled")
    if name not in _PUBLISHERS:
        raise ValueError("Unsupported publisher")
    return _PUBLISHERS[name](engine)
