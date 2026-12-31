# Telegram publishing with MTProto

Implementation notes for [Step 09](../PLAN.md#step-09-publish-to-telegram) and the planned [Step 11](../PLAN.md#step-11-break-and-recover) crash drill. The sender is a **bot account** in the owner’s test channel. Start with [setup](../README.md#telegram-setup). X and LinkedIn always use database-backed local adapters.

## Two different IDs

| Value | Who assigns it | What it proves |
| --- | --- | --- |
| `random_id` | Studio, once when booking the slot | Identifies one intended send across attempts, including a restart. |
| `message_id` | Telegram | Identifies the resulting post inside the channel. Use it to build the [message link](https://core.telegram.org/api/links#message-links). |

[Telegram’s update rules](https://core.telegram.org/api/updates#updatemessageid-updates) specify deduplication for a given account, peer and random ID across sessions. A replay can return the original message. While the first send is still processing, a replay can raise `RANDOM_ID_DUPLICATE`. Neither outcome calls for a new ID.

## Before sending

1. The worker alone opens [Telethon’s session](https://docs.telethon.dev/en/stable/concepts/sessions.html). Set `TELEGRAM_SESSION_PATH` to a private local file, defaulting to `sessions/telegram.session`. Keep it separate from the shared Studio database. Use [bot authorization](https://core.telegram.org/method/auth.importBotAuthorization) with the app ID, app hash and BotFather token. Verify the authenticated identity is the intended bot, including when reopening an existing session. Resolve the owned public channel, check post permission and expose only the verified numeric bot and peer IDs and channel username to the booking service.
2. In a short SQLite transaction, look up `(variant_id, due_at_utc)`. Return an existing booking on replay. For a new approved slot, freeze the publisher, numeric bot and channel IDs, approved revision, text and send options. Generate `int.from_bytes(secrets.token_bytes(8), "little", signed=True)`. Store it as `INTEGER NOT NULL UNIQUE`. Resolve a random collision only before the new booking commits. A concurrent booking loser loads the winning row. Never send before commit.
3. Commit a claim and attempt before calling Telegram. Verify the frozen identity, approval and payload. Pause on mismatch, including a username that now resolves to another channel. A config change must never redirect queued work. Expose the 64-bit value as a decimal string in JSON to preserve precision.

## Python request

The [adapter](../studio/publishers/telegram.py) uses [Telethon 1.46.0](https://pypi.org/project/Telethon/1.46.0/) and its [raw request interface](https://docs.telethon.dev/en/stable/concepts/full-api.html). The constructor exposes `random_id` explicitly. Omitting it lets the library pick another value.

```python
from telethon import functions

result = await client(functions.messages.SendMessageRequest(
    peer=verified_channel,
    message=delivery.text,
    random_id=delivery.random_id,
    no_webpage=True,
))
```

Keep [client retries](https://docs.telethon.dev/en/stable/modules/client.html) under application control. Test `request_retries=0`, `raise_last_call_error=True` and `flood_sleep_threshold=0` on the pinned version so the worker can record each RPC attempt. Disable paid features. A mock transport test must capture the signed integer passed on two attempts, including a negative value.

## Recover a receipt

- For [messages.sendMessage](https://core.telegram.org/method/messages.sendMessage), inspect returned updates. Match [updateMessageID](https://core.telegram.org/constructor/updateMessageID) by the **exact** stored random ID. Use its `id` and cross-check the channel against the returned message when present. A direct [updateShortSentMessage](https://core.telegram.org/constructor/updateShortSentMessage) carries the ID for that call. Persist any matching mapping received asynchronously, too.
- If Telegram accepted the send but the worker lost the response, check for a saved mapping first. Otherwise replay with the same ID, bot, peer and approved payload. Record `RANDOM_ID_DUPLICATE` as an in-flight attempt, back off and repeat the same request. Respect [flood waits](https://docs.telethon.dev/en/stable/concepts/errors.html). After bounded retries, keep the slot unresolved and visible. Resume with its original ID. Never guess from the newest channel message.
- Store the unique channel and message ID pair and `https://t.me/<username>/<message_id>`. Commit exactly one successful attempt, completed slot and published variant together. If a receipt already exists, finish locally. Preserve prior failed or interrupted attempts.

## Scheduled delivery and verification

With Studio stopped, run the [one-shot command](../studio/telegram_once.py) with `--verify` to replace the public row in `telegram_target`. For live booking the API needs only that row, `TELEGRAM_PUBLISHER` and `TELEGRAM_CHANNEL`. Each live booking freezes a copy of the request in `telegram_sends` in the same transaction as the slot.

The [scheduled worker](../studio/worker.py) processes overdue slots at startup and scans every five seconds. Follow [Telegram setup](../README.md#telegram-setup) before starting Studio with live delivery enabled. Never run the one-shot command alongside it. Before sending, the worker checks the authenticated account, resolves the username afresh, verifies posting permission and rechecks the claim. A mapping binds a unique channel and message ID to that frozen request.

During a send the worker also listens for raw mappings for previously started sends with the same bot and peer. It disconnects after each operation. If it misses an update, the next attempt checks SQLite and replays the committed key if needed. A flood wait defers other sends for that bot. After three unsuccessful attempts only local receipt recovery runs. A late mapping creates a separate success row with a zero-length claim (`claim_until == started_at`). Earlier errors, outcomes and finish times stay intact. [History](../README.md#inspect-delivery-history) marks these successes with `local_recovery=true`.

## Crash drill

1. Run `uv run python -m pytest -v -s tests/test_recovery.py` offline. The test uses a worker subprocess, a temporary SQLite file and a separate fake Telegram service that remembers accepted requests across worker deaths. Also simulate an in-flight duplicate followed by the original result. Assert the request ID and payload do not change.
2. For the authorized live check, follow the [README commands](../README.md#worker-restart-drill). Require one approved, uniquely recognizable test message in the owned channel and two due mock slots. The test runner should refuse extra live work and wait until the slot is due. Pause the worker subprocess immediately after Telegram accepts the request and **before any local receipt or success commit**. Verify the post in Telegram, copy its link independently and let the test kill the worker. Never put this switch on a public endpoint.
3. Have the test restart the worker using the same `STUDIO_DB_PATH`, `TELEGRAM_SESSION_PATH` and bot configuration. Keep the normal Studio launcher stopped until the test exits. Recover the interrupted slot after its claim expires. Compare the original link to the recovered link. Check that the remaining batch finishes, each destination has one post per slot and history has one success per slot with every earlier attempt visible.
4. Save the transcript, UTC times, attempt sequence, stable ID, message link and independent destination count in [EVIDENCE.md](../EVIDENCE.md). Label mock and live runs separately. Exclude credentials, access hashes and session contents.
