# Social Media Studio

Turn a blog post into a small social campaign. Paste Markdown or supply a public blog URL, review a draft for each platform, then schedule only the text you approve. Follow each attempt from the calendar to a local preview or the message in your own Telegram channel.

> **Current implementation.** [Step 10](PLAN.md#step-10-run-the-worker) starts the API and a separate delivery worker. The worker processes overdue slots on startup and scans every five seconds. [Delivery history](#inspect-delivery-history) shows the attempts and receipts. Telegram defaults to a local preview.

[Learning plan](PLAN.md) · [System design](docs/system-design.md) · [Evidence](EVIDENCE.md) · [AI build log](BUILDLOG.md) · [Agent guide](AGENTS.md)

## How it works

```mermaid
flowchart TD
    A["Blog URL or Markdown"] --> B["FastAPI stores the article in SQLite"]
    B --> C["Templates read the stored article"]
    C --> D{"Length, tone and hashtags pass?"}
    D -->|No| E["Name the failed rule and block the draft"]
    D -->|Yes| F["Human reviews each draft"]
    F -->|Edit| D
    F -->|Reject| G["Rejected"]
    F -->|Approve| H["Save a UTC slot and random_id in SQLite"]
    H --> I["APScheduler worker claims due slots"]
    I --> J["Record attempt and check approval"]
    J -->|Approved revision| K["SocialPublisher"]
    K --> L["Telegram bot via MTProto"]
    K --> M["Mock X and Mock LinkedIn"]
    L --> N["Match random_id to a Telegram message link"]
    L -->|Timeout or duplicate in flight| I
    M --> O["Stored local preview"]
    N --> P["Publish history"]
    O --> P
    J -->|Blocked or failed| P
```

**Example.** A short article about reducing page load time produces a one-line X draft and a LinkedIn takeaway. Rejecting X leaves LinkedIn available for approval. With Telegram enabled, a third draft can go to an owned test channel. Each delivery keeps a snapshot of exactly what the person approved.

The API and a single worker share durable SQLite storage. The worker checks due slots on startup and on a timer. Each variant and UTC slot has one signed 64-bit `random_id`, saved before sending. On retry the same bot sends the same approved text to the same channel with that ID. History can show several attempts, but only one success for that slot.

## Clone the repository

```sh
git clone https://github.com/elyasbromand/social-media-studio.git
cd social-media-studio
```

## Planned local run

[Install uv](https://docs.astral.sh/uv/getting-started/installation/) and confirm it is available with `uv --version`. Run the following commands from the repository root. The Markdown demo needs no accounts or `.env` file.

**Start Studio** in the first terminal.

```sh
uv run python -m studio
```

[uv manages the project environment](https://docs.astral.sh/uv/guides/projects/) in `.venv` using `pyproject.toml` and `uv.lock`. The first run may download Python and dependencies. The launcher initializes SQLite, starts the API on `127.0.0.1:8000` and starts one worker after the port is bound. The API, worker and seed use `data/studio.sqlite3` by default. Use a trusted local database and run only one launcher per database.

**Seed one article** in a second terminal. The command prints the same sample post ID on repeated runs.

```sh
uv run python -m studio.seed
```

Open [FastAPI’s interactive docs](http://127.0.0.1:8000/docs). Use **Try it out** on `GET /posts/{id}` and enter the seed ID, or use `POST /posts` with JSON such as `{"markdown":"# My article"}`. A successful create returns `201` with the post ID and original Markdown. Blank Markdown returns `422`.

To import an article, send `{"url":"https://your-public-blog.example/article"}` with your public HTTPS URL. Send exactly one nonblank field. A successful import returns `201` with `id`, `markdown` (the extracted text) and `source_url`. `GET /posts/{id}` reads the stored text from SQLite after a restart or upstream outage.

Imports accept HTML, plain text and Markdown, up to 1 MiB of uncompressed data. DNS and the HTTP exchange share a 10-second deadline. HTML extraction prefers article text and then main content or the page body. Pages that need JavaScript, redirects or compressed responses are unsupported. Invalid input or a nonpublic destination returns `422`, a failed fetch or unsupported response returns `502`, and a timeout returns `504`.

**Run the offline tests** in the second terminal. They use temporary databases and skip live publishing.

```sh
uv run python -m pytest -q
```

**Stop Studio** with Ctrl+C in the first terminal. Wait for the worker to finish the current delivery and the API to exit. On restart the worker checks SQLite for overdue slots and honors active claims, pauses and retry times. Missed timer ticks collapse into one scan. If a SQLite write lock prevents the scheduler from saving its next run, the worker waits for the active scan to finish and retries startup. An unexpected worker exit stops the API too.

Set `STUDIO_DB_PATH` to select the SQLite file for both the API and the seed. Studio reads it from the process environment first and then the optional repository-root `.env` file. Relative paths resolve from the repository root. [Example settings](.env.example)

### Try a campaign locally

Studio generates X and LinkedIn drafts by default. To include Telegram, set `STUDIO_PROFILES=x,linkedin,telegram` in the environment or root `.env` and restart. Drafting needs no tokens. Templates use excerpts, keep simple Markdown link labels and omit bare HTTP and HTTPS links. A source with no remaining text returns `422`. Check the wording before review.

To supply your own draft, call `POST /posts/{id}/variants` with `{"platform":"x","text":"Smaller images helped our pages load faster."}` before generation. A valid submission returns `201`. A second valid draft for the same platform returns `409`. A profile violation returns `422` with the platform, rule, limit and actual value. Generation fills missing platforms and preserves existing drafts, revisions and statuses.

1. **Store.** Use the seeded ID or call `POST /posts` with `{"markdown":"# Faster pages\nWe cut load time by compressing images."}`. An alternative request takes just `{"url":"https://your-public-blog.example/article"}` with a real public HTTPS article URL substituted.
2. **Generate.** Call `POST /posts/{id}/generate`. `GET /posts/{id}` should show two different drafts and their variant IDs. The [profile table](docs/system-design.md#profiles) explains the differences.
3. **Review.** Use `PATCH /variants/{id}` with `{"text":"Smaller images made our pages faster. #Web"}` on the X draft. Use the returned revision number in `POST /variants/{id}/approve?revision=2` for X and the original revision in `POST /variants/{id}/reject?revision=1` for LinkedIn. Only drafts can receive a decision. Including the optional revision prevents a stale decision (`409`). Omitting it acts on the current draft. A changed edit increments the revision and resets approval or rejection. Unchanged trimmed text preserves the decision. A published variant must first use `POST /variants/{id}/reopen` to start a fresh draft revision.
4. **Schedule.** Call `POST /variants/{id}/slots` for X with `{"due_at":"<future UTC timestamp>"}`. Generate the value in PowerShell with `[DateTime]::UtcNow.AddMinutes(2).ToString("yyyy-MM-ddTHH:mm:ssZ")`. Copy the output into the JSON string.
5. **Inspect.** Find the slot in `GET /slots`, ordered by UTC time. The first booking returns `201`. Repeat it with the same instant in another offset to receive the saved slot and delivery ID with `200`. Studio discards fractional seconds. A new booking needs a future UTC second. Drafts, rejected variants, edits to booked variants and attempts to book a second active time return `409`.

X and LinkedIn use local destinations. Telegram bookings use `TELEGRAM_PUBLISHER=mock_x` by default and retain their Telegram text. Live bookings require [verification](#telegram-setup). Calendar and preview JSON return `random_id` as a decimal string so JavaScript clients preserve all 64 bits.

### Preview a booked slot

With Studio running, use a second terminal in the repository root with the same database settings. Replace `1` with a slot ID from `GET /slots`.

```sh
uv run python -m studio.publishers.preview 1
```

Open the printed path at `http://127.0.0.1:8000`, for example [the first preview](http://127.0.0.1:8000/previews/1). The JSON shows the exact booked text, profile, destination and delivery key. Previewing is available before the due time and leaves the slot active. The worker reuses that preview at delivery.

### Inspect delivery history

Open [all attempts](http://127.0.0.1:8000/history) or [one slot](http://127.0.0.1:8000/history?slot_id=1), replacing `1` with the ID from `GET /slots`. A future booking has no attempt yet. After delivery, compare `due_at_utc` with `started_at` and `finished_at`. Times are UTC. Open `receipt_url` on the local server for a preview, or directly for a Telegram link. Completion time records when Studio confirmed the result.

Combine `slot_id`, `variant_id`, `platform`, `outcome` and `paused` filters. For example, `GET /history?platform=telegram&outcome=failed` shows failed Telegram attempts, including earlier failures on a successful slot. Check `error` and `retry_at` for the retry schedule. A late Telegram receipt can add a `local_recovery` success without another send.

Use `GET /history?paused=true` for every paused slot and its reason. A slot paused before its first claim has outcome `paused` and no attempt number. Other rows keep their actual outcome of `sending`, `received`, `failed`, `interrupted` or `success`.

## Telegram setup

Live publishing is opt-in. Use a dedicated **public test channel you own** where bots are allowed. Use only sample text suitable for public viewing. X and LinkedIn always write local previews.

1. [Register a Telegram application](https://core.telegram.org/api/obtaining_api_id) for your API ID and hash. Create a bot with [BotFather](https://core.telegram.org/bots/tutorial) using `/newbot`. Give your own test channel a public username. Add the bot as an administrator with [Post Messages permission](https://core.telegram.org/constructor/chatAdminRights).
2. Stop Studio. For a fresh setup, use `Copy-Item .env.example .env` in PowerShell. Edit an existing `.env` in place. Set `STUDIO_PROFILES=x,linkedin,telegram`, `TELEGRAM_PUBLISHER=telegram` and `TELEGRAM_CHANNEL=@your_actual_channel`. Prefer supplying `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` and `TELEGRAM_BOT_TOKEN` in the launcher terminal’s environment. The worker inherits those values and the API removes them from its environment. A shared `.env` remains readable by both processes.
3. While Studio is stopped, run `uv run python -m studio.telegram_once --verify`. This worker uses [Telethon bot sign-in](https://docs.telethon.dev/en/stable/basic/signing-in.html) and verifies the account, public channel and posting rights without posting. Check the printed IDs and username. Repeat after configuration changes. Only the worker opens `TELEGRAM_SESSION_PATH`, a separate private file ending in `.session` (default `sessions/telegram.session`). Never include credentials or session data in Git, logs, screenshots or PRs.
4. **Start live mode only with authorization to post publicly.** Run `uv run python -m studio` in the same terminal. Overdue live slots can send immediately. Use a fresh article. Generate, check and approve the **Telegram** draft. Schedule two minutes ahead. Check the text, bot ID, peer ID and destination in `GET /slots`. Watch `GET /history?slot_id=123` with your actual slot ID. The worker sends automatically. Open the [message link](https://core.telegram.org/api/links#message-links) in the success row and check the channel independently for one copy of the approved text. Keep one-shot commands stopped while the launcher runs.
5. After the live checks, set `TELEGRAM_PUBLISHER=mock_x` in `.env` and restart Studio. New bookings go to a local preview. A pending live send pauses when processed with live mode disabled. Previously saved receipts remain available.

For an offline demonstration, run `uv run python -m pytest -q -s tests/test_telegram.py`. The transport is simulated. Its example links provide no evidence of a live post.

## Reviewer walkthrough

| Probe | Action after implementation | Expected observation |
| --- | --- | --- |
| 1 · Generate | Run the store and generate steps with all configured profiles. | One valid draft per profile, derived from stored content. |
| 2 · Block | On another fresh post, before generation, call `POST /posts/{id}/variants` with `{"platform":"x","text":"Try this #one #two #three"}`. | `422` names `hashtag_count` and the limit of two. No draft is saved. |
| 3 · Refuse | Try booking a draft, then a rejected variant, using a future UTC time. | `409` explains approval is required. The calendar stays unchanged. |
| 4 · Live | Follow Telegram setup through step 4. | One scheduled message appears. History opens that exact message. |
| 5 · Restart | Run the [worker restart drill](#worker-restart-drill) against the same SQLite file before and after the crash. | Same ID after restart, recovered link, all attempts, one success and one actual post per slot. |
| 6 · Swap | Complete Telegram setup step 5. `POST /variants/{id}/reopen` on the published Telegram variant, approve unchanged text and book a new time. | Same campaign and text, local preview, no additional Telegram message or code change. |

### Worker restart drill

The planned **offline drill** will launch a worker subprocess, kill it at specific checkpoints and restart it against the same temporary SQLite file. Compare the attempts in history with the actual preview count per slot. A normal Ctrl+C shutdown exercises a different path.

```sh
uv run python -m pytest -v -s tests/test_recovery.py
```

The opt-in [live crash drill](docs/telegram.md#crash-drill) will send a **real public message**. Use only your own test channel.

1. Stop Studio. Set `STUDIO_DB_PATH=data/recovery.sqlite3` in `.env` and enable Telegram as described above. Start Studio against this dedicated test database.
2. Book one approved Telegram variant and two approved mock variants for the same future minute. Note the Telegram slot ID.
3. Stop Studio with Ctrl+C before the slots are due. Wait for the worker to exit so only the test worker uses the session. Keep the same `.env` settings. Replace `123` with your slot ID.

```sh
uv run python -m pytest -v -s tests/live/test_telegram_recovery.py --live-telegram --slot-id=123
```

The test kills a worker subprocess after Telegram accepts the send and before the local success commit. It restarts with the same bot, peer, approved payload and committed ID. [Telegram’s duplicate handling](https://core.telegram.org/api/updates#updatemessageid-updates) lets the worker recover the original message. If it receives `RANDOM_ID_DUPLICATE` while the send is in flight, it records the attempt and retries the same ID after a delay.

Once the test exits, restart Studio with the drill database to inspect history. When finished, stop Studio, restore the original `STUDIO_DB_PATH`, set `TELEGRAM_PUBLISHER=mock_x` and start Studio again.

## Known limitations

- The design targets one local operator and one scheduler. Keep the API on localhost.
- Recovery depends on preserving the slot database and original sending identity. A mismatched destination or unresolved reply after bounded retries pauses the slot for investigation. See [recovery cases](PLAN.md#recovery-cases).
- Templates and explicit text rules make the demo repeatable. There is no AI subscription, image generation, analytics, engagement tracking or live X, LinkedIn or Instagram integration.
