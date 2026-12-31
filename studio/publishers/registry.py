import os

from dotenv import dotenv_values
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from studio.db import PROJECT_ROOT
from studio.publishers.base import Delivery, Receipt, SocialPublisher
from studio.publishers.mock_linkedin import MockLinkedInPublisher
from studio.publishers.mock_x import MockXPublisher

_PUBLISHERS = {
    MockXPublisher.name: MockXPublisher,
    MockLinkedInPublisher.name: MockLinkedInPublisher,
}


def booking_publisher(platform: str) -> str:
    """Resolve settings only when creating a new booking."""
    if platform in ("x", "linkedin"):
        return f"mock_{platform}"
    if platform == "telegram":
        publisher = os.environ.get("TELEGRAM_PUBLISHER")
        if publisher is None:
            publisher = dotenv_values(PROJECT_ROOT / ".env").get("TELEGRAM_PUBLISHER", "mock_x")
        if publisher == "mock_x":
            return publisher
        if publisher == "telegram":
            raise ValueError("Telegram booking requires a verified bot and channel")
    raise ValueError("No supported publisher configured for this platform")


def valid_route(delivery: Delivery) -> bool:
    """Check a frozen local booking without consulting today's settings."""
    return (
        delivery.platform in ("x", "linkedin", "telegram")
        and delivery.publisher == ("mock_linkedin" if delivery.platform == "linkedin" else "mock_x")
        and delivery.destination == f"local:{delivery.publisher}"
        and delivery.bot_id is None and delivery.peer_id is None
    )


def lookup_receipt(session: Session, delivery: Delivery) -> Receipt | None:
    """Reconcile durable evidence locally, without invoking publish or network I/O."""
    return _PUBLISHERS[delivery.publisher].lookup_receipt(session, delivery)


def get_publisher(name: str, engine: Engine) -> SocialPublisher:
    """Use the frozen publisher name, never a new profile lookup."""
    if name not in _PUBLISHERS:
        raise ValueError("Unsupported publisher")
    return _PUBLISHERS[name](engine)
