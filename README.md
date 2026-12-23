# Social Media Studio

Turn a blog post into a small social campaign. Paste Markdown or supply a public blog URL, review a draft for each platform, then schedule only the text you approve. Follow each attempt from the calendar to a local preview or the message in your own Telegram channel.

> **Planning stage.** The repository is ready for [Step 01 — design review](PLAN.md#step-01-design-review). You can clone it now. The API, worker, seed command and tests are still planned.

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

Use [Docker Compose](https://docs.docker.com/compose/gettingstarted/) from the repository root. The default demo uses two local adapters, no external accounts and no `.env`. One command will start the API and worker.

```sh
docker compose up --build
```

In a second terminal, seed one sample article. The seed should print its post ID and leave every variant unapproved.

```sh
docker compose exec api python -m studio.seed
```

Open [FastAPI’s interactive docs](http://127.0.0.1:8000/docs). Use **Try it out**, enter the IDs returned by the previous request, then select **Execute**. To run the planned offline tests or stop the services, use the following commands separately.

```sh
docker compose exec api python -m pytest -q
docker compose down
```

### Try a campaign locally

1. **Store.** Use the seeded ID or call `POST /posts` with `{"markdown":"# Faster pages\nWe cut load time by compressing images."}`. An alternative request takes just `{"url":"https://your-public-blog.example/article"}` with a real public HTTPS article URL substituted.
2. **Generate.** Call `POST /posts/{id}/generate`. `GET /posts/{id}` should show two different drafts and their variant IDs. The [profile table](docs/system-design.md#profiles) explains the differences.
3. **Review.** Use `PATCH /variants/{id}` with `{"text":"Smaller images made our pages faster. #Web"}` on the X draft. Call `POST /variants/{id}/approve` for X and `POST /variants/{id}/reject` for LinkedIn.
4. **Schedule.** Call `POST /variants/{id}/slots` for X with `{"due_at":"<future UTC timestamp>"}`. Generate the value in PowerShell with `[DateTime]::UtcNow.AddMinutes(2).ToString("yyyy-MM-ddTHH:mm:ssZ")`. Copy the output into the JSON string.
5. **Inspect.** Find the slot in `GET /slots`. After it runs, open `GET /history?slot_id={slot_id}` and follow the preview link. Repeating the same booking should resolve to the existing slot.

## Telegram setup

Live publishing is opt-in. Use a dedicated **public test channel you own** where bots are allowed. Use only sample text suitable for public viewing. X and LinkedIn always write local previews.

1. [Register a Telegram application](https://core.telegram.org/api/obtaining_api_id) for your API ID and hash. Create a bot with [BotFather](https://core.telegram.org/bots/tutorial) using `/newbot`. Give your own test channel a public username. Add the bot as an administrator with [Post Messages permission](https://core.telegram.org/constructor/chatAdminRights).
2. For a fresh setup, use `Copy-Item .env.example .env` in PowerShell. Edit an existing `.env` in place. Set `STUDIO_PROFILES=x,linkedin,telegram`, `TELEGRAM_PUBLISHER=telegram` and `TELEGRAM_CHANNEL=@your_actual_channel`. Fill in `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` and `TELEGRAM_BOT_TOKEN` locally.
3. Recreate services with `docker compose up --build --force-recreate`. The worker uses [Telethon bot sign-in](https://docs.telethon.dev/en/stable/basic/signing-in.html) for MTProto and checks the bot, destination and permission without posting. Keep `TELEGRAM_SESSION_PATH` on a private persistent volume mounted only by the worker. Protect the session like a password. Never include credentials or session data in Git, a container image, logs, screenshots or PRs.
4. Use a fresh article. Generate, check and approve the **Telegram** draft. Schedule two minutes ahead. Open the [message link](https://core.telegram.org/api/links#message-links) returned in history. Its form is `https://t.me/<channel_username>/<message_id>` with no `@` in the path. Compare the text to the approved draft.
5. After the live checks, set `TELEGRAM_PUBLISHER=mock_x` and recreate the services. This affects new bookings. A pending live slot must pause when live mode is disabled.

## Reviewer walkthrough

| Probe | Action after implementation | Expected observation |
| --- | --- | --- |
| 1 · Generate | Run the store and generate steps with all configured profiles. | One valid draft per profile, derived from stored content. |
| 2 · Block | On another fresh post, before generation, call `POST /posts/{id}/variants` with `{"platform":"x","text":"Try this #one #two #three"}`. | `422` names `hashtag_count` and the limit of two. No draft is saved. |
| 3 · Refuse | Try booking a draft, then a rejected variant, using a future UTC time. | `409` explains approval is required. The calendar stays unchanged. |
| 4 · Live | Follow Telegram setup through step 4. | One scheduled message appears. History opens that exact message. |
| 5 · Restart | Run `docker compose exec api python -m pytest -v -s tests/test_recovery.py`. Follow the [worker drill](#worker-restart-drill) on the same volume. | Same ID after restart, recovered link, all attempts, one success and one actual post per slot. |
| 6 · Swap | Complete Telegram setup step 5. `POST /variants/{id}/reopen` on the published Telegram variant, approve unchanged text and book a new time. | Same campaign and text, local preview, no additional Telegram message or code change. |

### Worker restart drill

The planned recovery test will start a worker subprocess and stop it at precise checkpoints. For a manual run, queue several approved mock variants for the same minute. During the batch run `docker compose kill worker` followed by `docker compose up -d worker`. Compare history and actual preview counts by slot. Use the automated test to prove exactly where a stop occurred.

For the [live crash drill](docs/telegram.md#crash-drill), use a dedicated test database and only your own channel. Book a fresh approved Telegram slot and two approved mock slots for the same future minute. Stop the normal worker before they are due. The planned opt-in test below will send a **real public message**. Replace `123` with the Telegram slot ID. Only run it when you intend to publish that text.

```sh
docker compose stop worker
docker compose run --rm --no-deps worker python -m pytest -v -s tests/live/test_telegram_recovery.py --live-telegram --slot-id=123
docker compose up -d worker
```

The test kills a worker subprocess after Telegram accepts the send and before the local success commit. It restarts with the same bot, peer, approved payload and committed ID. [Telegram’s duplicate handling](https://core.telegram.org/api/updates#updatemessageid-updates) lets the worker recover the original message. If it receives `RANDOM_ID_DUPLICATE` while the send is in flight, it records the attempt and retries the same ID after a delay.

## Known limitations

- The design targets one local operator and one scheduler. Keep the API on localhost.
- Recovery depends on preserving the slot database and original sending identity. A mismatched destination or unresolved reply after bounded retries pauses the slot for investigation. See [recovery cases](PLAN.md#recovery-cases).
- Templates and explicit text rules make the demo repeatable. There is no AI subscription, image generation, analytics, engagement tracking or live X, LinkedIn or Instagram integration.
