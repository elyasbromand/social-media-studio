"""Run one Telegram worker operation. Verification never sends a message."""

import argparse
import asyncio

from sqlalchemy import select
from sqlalchemy.orm import Session

from studio.db import open_database
from studio.delivery import Attempt, DeliveryPause, process_slot
from studio.publishers.telegram import VerifiedTarget, verify_target
from studio.slots import Slot


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--verify", action="store_true", help="Check the bot and public channel")
    action.add_argument("--send", type=int, metavar="SLOT_ID", help="Publish one due Telegram booking")
    args = parser.parse_args()
    engine = open_database()
    try:
        if args.verify:
            asyncio.run(verify_target(engine))
            with Session(engine) as session:
                target = session.get(VerifiedTarget, 1)
                print(f"Verified bot={target.bot_id} peer={target.peer_id} {target.username}")
            return

        with Session(engine) as session:
            slot = session.get(Slot, args.send) if 0 < args.send < 2**63 else None
            if not slot or slot.publisher != "telegram":
                parser.error("Expected a live Telegram slot ID")
        receipt = asyncio.run(process_slot(engine, args.send))
        if receipt:
            print(receipt.url)
            return
        with Session(engine) as session:
            pause = session.get(DeliveryPause, args.send)
            attempt = session.scalar(
                select(Attempt).where(Attempt.slot_id == args.send).order_by(Attempt.id.desc()).limit(1)
            )
            if pause:
                parser.error(f"Paused: {pause.reason}")
            if attempt and attempt.retry_at:
                parser.error(f"{attempt.error}. Retry after Unix time {attempt.retry_at:.0f}")
            parser.error("No receipt. Check the due time or an outstanding claim.")
    except Exception:
        # Never render client exceptions, request objects or session details.
        parser.error("Telegram operation failed. Check settings, session and channel permissions.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
