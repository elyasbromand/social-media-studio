# Social Media Studio design

**Phase 1 proposal for review.** Turn a stored article into distinct platform drafts. A person approves the exact text. A crash, timeout or repeated request must never create a second post for the same variant and time. **Non-goal** — running real X, LinkedIn or Instagram accounts.

## Profiles

These are Studio rules, chosen to be testable. Count Unicode code points after trimming. Count hashtag tokens that start with `#` followed by letters, digits or underscores. Reject empty content. Check generated and edited text before saving a draft.

| Profile | Max characters | Tone check | Hashtags | Publisher |
| --- | ---: | --- | --- | --- |
| `x` | 280 | One line, no repeated exclamation marks | 0–2 | `mock_x` |
| `linkedin` | 1,200 | Opens with “Takeaway” and contains no exclamation marks | 0–3 | `mock_linkedin` |
| `telegram` | 1,000 | Opens with “From the blog” and avoids all-caps words of 5+ letters | 0–2 | `TELEGRAM_PUBLISHER` |

A profile describes the text. The publisher controls delivery. Routing the Telegram draft to `mock_x` previews that exact text. It does not regenerate it under X rules.

## State and storage

- `posts` store Markdown or extracted text plus an optional source URL. One post is one campaign. `variants` are unique by post and profile and hold text, revision and review status.
- `draft → approved | rejected`. A valid edit creates a new draft revision. Only an approved revision can get a slot. Lock changes while a slot is active. Success sets `published`. Reopening a published variant copies its text into a new draft revision for fresh approval.
- `slots` freeze the approved revision, text, options, publisher, bot and destination. Enforce `UNIQUE(variant_id, due_at_utc)` at UTC second precision and one active slot per variant. Commit a unique signed 64-bit `random_id` once per slot before dispatch.
- `attempts` record each try, time, outcome, safe error and receipt. Allow one success per slot. `mock_posts` store one preview per key. Keep old slots and attempts when a variant is reopened.

## API and delivery

| Purpose | FastAPI routes |
| --- | --- |
| Store and generate | `POST /posts`, `GET /posts/{id}`, `POST /posts/{id}/generate`, `POST /posts/{id}/variants` for a manual candidate |
| Review | `PATCH /variants/{id}`, `POST /variants/{id}/approve`, `/reject` or `/reopen` under the same prefix |
| Calendar and receipts | `POST /variants/{id}/slots`, `GET /slots`, `GET /history?slot_id=…`, `GET /previews/{id}` |

`async SocialPublisher.publish(delivery: Delivery) -> Receipt` takes the frozen payload and key and returns an ID with a link or preview path. Commit a claim and attempt before I/O. Save the receipt, then finalize success and `published` together. [Telegram MTProto](telegram.md) replays the same ID, bot, channel and payload after a crash. Back off on `RANDOM_ID_DUPLICATE` and recover the original message ID. Only a verified receipt counts as success.
