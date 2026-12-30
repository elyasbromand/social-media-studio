import os

from dotenv import dotenv_values
from sqlalchemy.engine import Engine

from studio.db import PROJECT_ROOT
from studio.publishers.base import SocialPublisher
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


def get_publisher(name: str, engine: Engine) -> SocialPublisher:
    """Use the frozen publisher name, never a new profile lookup."""
    if name not in _PUBLISHERS:
        raise ValueError("Unsupported publisher")
    return _PUBLISHERS[name](engine)
