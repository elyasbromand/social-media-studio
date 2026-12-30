"""Preview a local booking without claiming or completing it."""

import argparse
import asyncio

from sqlalchemy.orm import Session

from studio.db import open_database
from studio.publishers.base import Delivery
from studio.publishers.registry import get_publisher
from studio.slots import Slot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("slot_id", type=int)
    args = parser.parse_args()
    if not 1 <= args.slot_id < 2**63:
        parser.error("Expected a positive SQLite slot ID")
    engine = open_database()
    try:
        with Session(engine) as session:
            slot = session.get(Slot, args.slot_id)
            if slot is None:
                parser.error("Slot not found")
            if slot.publisher not in ("mock_x", "mock_linkedin"):
                parser.error("Only local mock bookings can be previewed")
            delivery = Delivery.model_validate(slot)
        publisher = get_publisher(delivery.publisher, engine)
        receipt = asyncio.run(publisher.publish(delivery))
        print(receipt.url)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
