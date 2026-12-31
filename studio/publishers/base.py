import json
from dataclasses import dataclass
from typing import Protocol

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue


class Delivery(BaseModel):
    """Payload copied from a committed slot, independent of current settings."""

    model_config = ConfigDict(from_attributes=True, frozen=True, extra="forbid", strict=True)

    slot_id: int = Field(validation_alias=AliasChoices("slot_id", "id"), ge=1, lt=2**63)
    variant_id: int
    revision: int
    platform: str
    publisher: str
    destination: str
    text: str
    send_options: dict[str, JsonValue]
    random_id: int = Field(ge=-(2**63), lt=2**63)
    bot_id: int | None = None
    peer_id: int | None = None

    def payload(self) -> str:
        # Canonical JSON distinguishes true from 1 while ignoring object key order.
        return json.dumps(self.model_dump(), sort_keys=True, allow_nan=False)


@dataclass(frozen=True)
class Receipt:
    id: int
    url: str


class SocialPublisher(Protocol):
    async def publish(self, delivery: Delivery) -> Receipt: ...
