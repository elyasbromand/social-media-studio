"""One verified MTProto send per committed worker claim."""

from sqlalchemy import ForeignKey, UniqueConstraint, delete, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, Session, mapped_column
from telethon import events, functions, types

from studio.db import Base
from studio.publishers.base import Delivery, PublisherRejected, Receipt
from studio.publishers.telegram_session import USERNAME, Settings, verified_channel


class VerifiedTarget(Base):
    """Worker preflight exposes only public routing information to the API."""

    __tablename__ = "telegram_target"

    id: Mapped[int] = mapped_column(primary_key=True)
    bot_id: Mapped[int]
    peer_id: Mapped[int]
    username: Mapped[str]


class TelegramSend(Base):
    """Freeze the request at booking, then bind at most one channel message to it."""

    __tablename__ = "telegram_sends"
    __table_args__ = (UniqueConstraint("peer_id", "message_id"),)

    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"), primary_key=True)
    payload: Mapped[str]
    random_id: Mapped[int] = mapped_column(unique=True)
    peer_id: Mapped[int]
    started: Mapped[bool] = mapped_column(default=False)
    message_id: Mapped[int | None]


async def verify_target(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(VerifiedTarget))
    settings = Settings.load(engine)
    async with verified_channel(settings) as (_, peer):
        with Session(engine) as session, session.begin():
            session.add(VerifiedTarget(
                id=1, bot_id=settings.bot_id, peer_id=peer.channel_id, username=settings.username,
            ))


def booking_route(session: Session, username: str) -> dict:
    target = session.get(VerifiedTarget, 1)
    if (
        target is None or target.bot_id <= 0 or target.peer_id <= 0
        or not USERNAME.fullmatch(username) or target.username != username.lower()
    ):
        raise ValueError("Verify the Telegram bot and channel before booking")
    return dict(
        publisher="telegram", destination=target.username, bot_id=target.bot_id,
        peer_id=target.peer_id, send_options={"no_webpage": True},
    )


def valid_route(session: Session, delivery: Delivery) -> bool:
    saved = session.get(TelegramSend, delivery.slot_id)
    return (
        delivery.platform == delivery.publisher == "telegram"
        and delivery.bot_id is not None and delivery.bot_id > 0
        and delivery.peer_id is not None and delivery.peer_id > 0
        and USERNAME.fullmatch(delivery.destination) is not None
        and len(delivery.send_options) == 1 and delivery.send_options.get("no_webpage") is True
        and saved is not None and saved.payload == delivery.payload()
        and saved.peer_id == delivery.peer_id and saved.random_id == delivery.random_id
    )


def _receipt(delivery: Delivery, message_id: int) -> Receipt:
    if type(message_id) is not int or not 0 < message_id < 2**31:
        raise PublisherRejected("Invalid Telegram message ID")
    return Receipt(message_id, f"https://t.me/{delivery.destination[1:]}/{message_id}")


def _message_id(result, delivery: Delivery) -> int | None:
    if isinstance(result, types.UpdateShortSentMessage):
        return result.id
    if isinstance(result, types.UpdateShort):
        updates = [result.update]
    elif isinstance(result, (types.Updates, types.UpdatesCombined)):
        updates = result.updates
    else:
        return None
    ids = {
        item.id for item in updates if isinstance(item, types.UpdateMessageID)
        and item.random_id == delivery.random_id
    }
    if not ids:
        return None
    if len(ids) != 1:
        raise PublisherRejected("Conflicting Telegram mappings")
    message_id = ids.pop()
    for item in updates:
        if isinstance(item, (types.UpdateNewChannelMessage, types.UpdateNewMessage)):
            message = item.message
            if message.id == message_id and (
                message.peer_id != types.PeerChannel(delivery.peer_id)
                or getattr(message, "message", None) != delivery.text
            ):
                raise PublisherRejected("Telegram returned a different channel or message")
    return message_id


def _save_mapping(session: Session, delivery: Delivery, message_id: int) -> Receipt:
    receipt = _receipt(delivery, message_id)
    # A delayed update and the RPC reply may race. Never replace a different mapping.
    session.execute(
        update(TelegramSend).prefix_with("OR IGNORE").where(
            TelegramSend.slot_id == delivery.slot_id, TelegramSend.started,
            TelegramSend.payload == delivery.payload(), TelegramSend.message_id.is_(None),
        ).values(message_id=message_id).execution_options(synchronize_session=False)
    )
    session.expire_all()
    if TelegramPublisher.lookup_receipt(session, delivery) != receipt:
        raise PublisherRejected("Conflicting Telegram receipt")
    return receipt


class TelegramPublisher:
    name = "telegram"

    def __init__(self, engine: Engine):
        self.engine = engine

    @staticmethod
    def lookup_receipt(session: Session, delivery: Delivery) -> Receipt | None:
        saved = session.get(TelegramSend, delivery.slot_id)
        if saved and saved.started and saved.message_id is not None and valid_route(session, delivery):
            return _receipt(delivery, saved.message_id)
        return None

    async def publish(self, delivery: Delivery) -> Receipt:
        from studio.delivery import require_active_claim

        with Session(self.engine) as session:
            require_active_claim(session, delivery)
            if not valid_route(session, delivery):
                raise ValueError("Invalid Telegram booking")
            saved = self.lookup_receipt(session, delivery)
            if saved:
                return saved

        settings = Settings.load(self.engine)
        if settings.bot_id != delivery.bot_id or settings.username != delivery.destination:
            raise PublisherRejected("Telegram configuration changed")
        async with verified_channel(settings) as (client, peer):
            if peer.channel_id != delivery.peer_id:
                raise PublisherRejected("Telegram channel changed")

            async def receive(mapping: types.UpdateMessageID) -> None:
                # A raw mapping has no peer. Only accept keys already sent by this bot.
                with Session(self.engine) as session, session.begin():
                    row = session.scalar(select(TelegramSend).where(
                        TelegramSend.started, TelegramSend.random_id == mapping.random_id,
                        TelegramSend.peer_id == peer.channel_id,
                    ))
                    if row is not None:
                        original = Delivery.model_validate_json(row.payload)
                        if original.bot_id == settings.bot_id and valid_route(session, original):
                            _save_mapping(session, original, mapping.id)

            client.add_event_handler(receive, events.Raw(types.UpdateMessageID))
            # Recheck the claim after network I/O, before handing over the request.
            with Session(self.engine) as session, session.begin():
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
                require_active_claim(session, delivery)
                saved = self.lookup_receipt(session, delivery)
                if saved:
                    return saved
                session.get(TelegramSend, delivery.slot_id).started = True

            result = await client(functions.messages.SendMessageRequest(
                peer=peer, message=delivery.text, random_id=delivery.random_id, no_webpage=True,
            ))
            message_id = _message_id(result, delivery)
            with Session(self.engine) as session, session.begin():
                if message_id is not None:
                    return _save_mapping(session, delivery, message_id)
                saved = self.lookup_receipt(session, delivery)
                if saved:
                    return saved
            raise RuntimeError("Waiting for a matching Telegram mapping")
