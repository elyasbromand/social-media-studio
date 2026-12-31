"""Private, noninteractive Telethon access for the delivery worker."""

import os
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import Engine
from telethon import TelegramClient, errors, functions, types

from studio.db import PROJECT_ROOT
from studio.publishers.base import DuplicateInFlight, FloodWait, PublisherRejected

USERNAME = re.compile(r"@[a-zA-Z][a-zA-Z0-9_]{3,30}[a-zA-Z0-9]")


@dataclass(frozen=True, repr=False)
class Settings:
    api_id: int
    api_hash: str
    token: str
    bot_id: int
    username: str
    path: Path

    @classmethod
    def load(cls, engine: Engine) -> "Settings":
        config = {**dotenv_values(PROJECT_ROOT / ".env"), **os.environ}
        api_id = config.get("TELEGRAM_API_ID") or ""
        api_hash = config.get("TELEGRAM_API_HASH") or ""
        token = config.get("TELEGRAM_BOT_TOKEN") or ""
        username = config.get("TELEGRAM_CHANNEL") or ""
        if (
            config.get("TELEGRAM_PUBLISHER") != "telegram"
            or not re.fullmatch(r"[1-9][0-9]{0,9}", api_id) or int(api_id) >= 2**31
            or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash)
            or not re.fullmatch(r"[1-9][0-9]{0,18}:[\w-]+", token, re.ASCII)
            or not USERNAME.fullmatch(username)
        ):
            raise PublisherRejected("Check live Telegram configuration")
        bot_id = int(token.split(":", 1)[0])
        filename = config.get("TELEGRAM_SESSION_PATH") or "sessions/telegram.session"
        path = (PROJECT_ROOT / Path(filename).expanduser()).resolve()
        database = Path(engine.url.database).resolve()
        if (
            bot_id >= 2**63 or path.suffix != ".session"
            or path == database or (path.exists() and path.samefile(database))
        ):
            raise PublisherRejected("Check bot ID and use a separate private .session file")
        return cls(int(api_id), api_hash, token, bot_id, username.lower(), path)


@asynccontextmanager
async def verified_channel(
    settings: Settings,
) -> AsyncIterator[tuple[TelegramClient, types.InputPeerChannel]]:
    settings.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = TelegramClient(
        str(settings.path), settings.api_id, settings.api_hash,
        request_retries=0, connection_retries=0, auto_reconnect=False,
        raise_last_call_error=True, flood_sleep_threshold=0,
    )
    try:
        await client.connect()
        me = await client.get_me()
        if me is None:
            try:
                me = await client.sign_in(bot_token=settings.token)
            except (errors.UserMigrateError, errors.PhoneMigrateError, errors.NetworkMigrateError):
                # Telethon switched data centers but request_retries=0 stopped sign-in.
                # Retry only authentication, never the send RPC.
                me = await client.sign_in(bot_token=settings.token)
        if not me or not me.bot or me.id != settings.bot_id:
            raise PublisherRejected("Unexpected Telegram account")

        # Bypass Telethon's username cache. A public handle can change owners.
        result = await client(functions.contacts.ResolveUsernameRequest(settings.username[1:]))
        if not isinstance(result.peer, types.PeerChannel):
            raise PublisherRejected("Expected a Telegram channel")
        channel = next((c for c in result.chats if c.id == result.peer.channel_id), None)
        if (
            not isinstance(channel, types.Channel) or not channel.broadcast
            or channel.left or channel.min or channel.access_hash is None
            or (channel.username or "").lower() != settings.username[1:]
            or not channel.admin_rights or not channel.admin_rights.post_messages
        ):
            raise PublisherRejected("Expected a public channel with permission to post")
        yield client, types.InputPeerChannel(channel.id, channel.access_hash)
    except errors.RandomIdDuplicateError:
        raise DuplicateInFlight from None
    except (errors.FloodWaitError, errors.FloodPremiumWaitError, errors.SlowModeWaitError) as exc:
        raise FloodWait(exc.seconds) from None
    except (errors.BadRequestError, errors.UnauthorizedError, errors.ForbiddenError):
        raise PublisherRejected("Telegram rejected authorization, destination or message") from None
    finally:
        await client.disconnect()
