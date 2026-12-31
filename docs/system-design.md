# Social Media Studio system design

[Step 01 · Design review](../PLAN.md#step-01-design-review) · [Architecture diagram](../README.md#how-it-works) · [Example campaign](#follow-one-campaign) · [Reading list](#reading-before-coding)

## One-page design

**Phase 1 proposal.** Turn one stored article into a campaign with a separate draft for each platform. You decide which drafts to approve and when to publish them. Studio must send only the exact text you approved, once per scheduled time, even after a crash.

**Non-goal.** Live publishing to X, LinkedIn or Instagram is outside scope. Telegram is the only live destination.

### Profiles

Each platform has a **constraint profile** that Studio checks before saving generated or edited text. Trim whitespace, reject empty text and count characters as Unicode code points. A hashtag starts with `#` followed by letters, digits or underscores.

| Profile | Max characters | Hashtags | Tone and formatting | Publisher |
| --- | ---: | ---: | --- | --- |
| `x` | 280 | 0–2 | One line, no repeated exclamation marks | `mock_x` |
| `linkedin` | 1,200 | 0–3 | Begin with “Takeaway” and avoid exclamation marks | `mock_linkedin` |
| `telegram` | 1,000 | 0–2 | Begin with “From the blog” and avoid all-caps words of five or more letters | `TELEGRAM_PUBLISHER` |

### State and storage

| SQLite table | What Studio keeps |
| --- | --- |
| `posts` | Original Markdown or extracted article text and its source URL, if supplied. One post is one campaign. |
| `variants` | One draft per post and profile, with text, revision and status. The four statuses are `draft`, `approved`, `rejected` and `published`. |
| `slots` | A booking with the approved revision, text, send options, publisher, bot, destination, UTC time and a unique signed 64-bit `random_id`. |
| `attempts` | Each try, its time, outcome, redacted error and receipt. Only one success is allowed per slot. |
| `delivery_pauses` | Reason a slot is blocked and whether a late receipt can resolve it. |
| `apscheduler_jobs` | One recurring scan named `studio.scan-due`. Slots hold the actual publishing schedule. |
| `mock_posts` | One local preview per delivery key. |

Only an approved revision can have an active slot. Allow one active slot per variant and enforce `UNIQUE(variant_id, due_at_utc)` at UTC second precision. Lock the text while the slot is active. Reopening a published variant creates a new draft revision and preserves earlier slots and attempts.

### API and delivery

| Action | FastAPI routes |
| --- | --- |
| Store and retrieve an article | `POST /posts`, `GET /posts/{id}` |
| Generate drafts or submit a manual candidate | `POST /posts/{id}/generate`, `POST /posts/{id}/variants` |
| Edit and review | `PATCH /variants/{id}`, `POST /variants/{id}/approve`, `POST /variants/{id}/reject`, `POST /variants/{id}/reopen` |
| Book a slot and view the calendar | `POST /variants/{id}/slots`, `GET /slots` |
| Inspect attempts and previews | `GET /history?slot_id={slot_id}`, `GET /previews/{id}` |

After the API initializes SQLite and binds to localhost, the launcher starts one [worker](../studio/worker.py). Only this process opens the [APScheduler job store](https://apscheduler.readthedocs.io/en/3.x/faq.html#how-do-i-share-a-single-job-store-among-one-or-more-worker-processes). It replaces the same scan job on startup and runs it immediately. Future scans run every five seconds, with at most one scan in progress. [Coalescing](https://apscheduler.readthedocs.io/en/3.x/userguide.html#missed-job-executions-and-coalescing) combines missed wake-ups. Each scan reads all eligible bookings in due-time order, including those due during downtime.

[Delivery history](../README.md#inspect-delivery-history) can filter by slot, variant, platform, outcome and pause status. It exposes the scheduled UTC time, attempt and claim times, retry eligibility, safe error, destination IDs and receipt. The raw request payload stays in SQLite.

Every publisher implements the asynchronous method `SocialPublisher.publish(delivery: Delivery) -> Receipt`. The worker claims a due slot, verifies approval and saves the attempt before sending. It passes the frozen text, destination, options and key to the publisher. The receipt contains an ID and a message link or preview path. The worker saves the receipt, then records success and marks the variant published in one transaction. [Retries](#safe-retries) reuse the stored key.

---

## Follow one campaign

Imagine you’ve written *How to Make Your Website Faster*. In the article, you explain how compressing images helped your pages load faster. You paste the article into Studio or give it the blog URL.

Studio saves the article once. We call that original article a **post**. Each platform-specific version is a **variant**. With three platforms enabled, the drafts might look like this.

| Platform | Example draft | Your decision |
| --- | --- | --- |
| X | Faster websites start with smaller images. #WebDev | Reject it. |
| LinkedIn | Takeaway — Compressing images improved our website’s loading speed. Here’s what we learned. | Edit it and review it again later. |
| Telegram | From the blog — Our pages load faster after we compressed the images. | Approve it for 10:00 UTC. |

Only Telegram gets a scheduled time. The other two decisions apply to their own variants. The original article stays unchanged.

## How the parts work together

| Component | What it does in this campaign |
| --- | --- |
| Ingestion | Accepts Markdown or fetches the article from a URL. Saves the text in SQLite. |
| Generator | Reads the saved article and uses a different writing template for each selected platform. |
| Validator | Checks length, tone and hashtags before a draft reaches you. It checks edits too. |
| Review workflow | Lets you approve, edit or reject each draft independently. |
| Scheduler | Saves the approved text, destination and time as a booking called a **slot**. A background process called a **worker** checks which slots are due. |
| Publisher | Sends the approved message or saves a local preview. The worker records the outcome in publishing history. |

The **API** is how you give Studio instructions. For example, `POST /posts` will save an article and `POST /posts/{id}/generate` will create drafts from that saved article. Initially, you’ll use FastAPI’s interactive documentation at `/docs` to try these actions in a browser.

## Four design ideas to understand

### Checking platform rules

Try adding `#Speed #Images` to the X example. It already contains `#WebDev`, so the total becomes three. The [X profile](#profiles) allows two. Studio should return HTTP `422`, name the `hashtag_count` rule and leave the previous draft unchanged.

### Approval and edits

A **state machine** defines which changes are allowed. Each variant has one of four review statuses.

```mermaid
stateDiagram-v2
    [*] --> Draft
    Draft --> Approved : Approve
    Draft --> Rejected : Reject
    Approved --> Draft : Edit before booking
    Rejected --> Draft : Revise
    Approved --> Published : Scheduled delivery succeeds
    Published --> Draft : Reopen for fresh approval
```

If you approve a sentence and someone changes it, you haven’t approved the new wording. A valid edit therefore returns the variant to draft. Once an active slot exists, Studio locks the text so the worker sends exactly what you reviewed.

Scheduling a draft or a rejected variant should return an HTTP `409` error explaining that approval is required. The calendar stays unchanged.

### Publisher adapters

A profile decides **what the text should look like**. A publisher decides **where that text goes**.

The worker calls `SocialPublisher.publish(delivery)` regardless of the destination. Each adapter handles the details of one publishing method.

```text
SocialPublisher
├── TelegramPublisher       → Message in your own Telegram test channel
├── MockXPublisher          → Local X preview
└── MockLinkedInPublisher   → Local LinkedIn preview
```

The local demo will use the two mock publishers. They write previews to the database without contacting X or LinkedIn. For a live Telegram test, we’ll use a bot account through MTProto.

Setting `TELEGRAM_PUBLISHER=mock_x` routes new Telegram bookings to a local preview. The draft keeps its Telegram wording. Existing bookings retain their original destination. The review and scheduling code stays the same.

### Safe retries

**Idempotency** means repeating an operation has the same intended effect as doing it once. Consider three possible outcomes for the Telegram draft.

| Scenario | What happens | Result |
| --- | --- | --- |
| Approved | The worker sends the message and saves the receipt. | One attempt, one message. |
| Rejected | Studio refuses the booking. The worker has nothing to send. | Zero attempts, zero messages. |
| Crash after sending | Telegram accepts the message, but the worker stops before saving the receipt. It retries after restarting. | Two attempts, one message. |

The third case is the hardest. Here’s a simulated timeline with short example IDs.

| Time in UTC | Event |
| --- | --- |
| 09:58 | You approve the Telegram draft. Studio saves the 10:00 slot and assigns send ID `7042`. |
| 10:00 | Telegram accepts send ID `7042` and creates message `87`. The worker crashes before saving the reply. |
| 10:01 | The worker restarts and finds the unfinished slot. It retries with the same bot, channel, text and send ID `7042`. |
| 10:01 | Telegram returns the original message `87`. Studio records the recovered link and marks the variant published. |

Two different protections work together.

- **SQLite prevents a duplicate booking.** The rule `UNIQUE(variant_id, due_at_utc)` lets a variant occupy a given time only once.
- **Telegram prevents a duplicate send.** Studio saves a unique signed 64-bit `random_id` before sending. Every retry uses that same ID. If the first request is still processing, Telegram can return `RANDOM_ID_DUPLICATE`. The worker records the attempt, waits and retries with the original ID. It needs a confirmed message ID before marking the slot successful.

See [Telegram’s rules for duplicate IDs](https://core.telegram.org/api/updates#updatemessageid-updates) and our [recovery design](telegram.md) for the technical details.

In the [database](#state-and-storage), this example leaves one slot for 10:00 UTC and two attempts. The slot answers *What did we intend to publish?* The attempts answer *What happened when we tried?* The first attempt was interrupted. The second recovered message `87`. Both belong to the same booking.

## Tools we’ll use

| Tool | Job |
| --- | --- |
| Python and FastAPI | Implement the service and expose its API. |
| Pydantic | Check incoming data and report invalid requests. |
| SQLAlchemy and SQLite | Store and retrieve articles, approvals, schedules and history. |
| APScheduler | Wake the worker regularly to look for due slots. |
| Telethon | Connect the Telegram bot through MTProto. |
| pytest | Test normal deliveries, rejected requests and crash recovery. |
| [uv](https://docs.astral.sh/uv/guides/projects/) | Manage Python dependencies, create the local environment and run Studio and its tests. |

### Running locally

From Step 02, `uv run python -m studio` will start the API. In Step 10, Studio’s launcher will also start one background worker. Both processes will use the same SQLite file, `data/studio.sqlite3`. The file survives a restart, so the worker can find unfinished slots even if the previous process stopped unexpectedly.

The project will track dependencies in `pyproject.toml` and exact versions in `uv.lock`. Each developer keeps their own `.venv/`, database and private Telegram session. See the [local run guide](../README.md#planned-local-run) for startup, seeding and tests.

## Reading before coding

Set aside **60–90 minutes**. Read in order and use the question in each row to guide your reading.

| Resource | What to look for | Estimate |
| --- | --- | ---: |
| [FastAPI first steps](https://fastapi.tiangolo.com/tutorial/first-steps/) | How does a browser request reach a Python function? Where can you try an endpoint? | 15 min |
| [Adapter pattern](https://refactoring.guru/design-patterns/adapter) | How can one worker use three different publishers? | 15 min |
| [Python protocols](https://typing.python.org/en/latest/reference/protocols.html) | How can a class satisfy an interface without inheriting from it? | 15 min |
| [MDN on idempotency](https://developer.mozilla.org/en-US/docs/Glossary/Idempotent) | What should stay the same when a request is repeated? | 5 min |
| [GitHub flow](https://docs.github.com/en/get-started/using-github/github-flow) | How will we use branches, small commits and pull requests to review each step? | 10 min |
| [One-page design](#one-page-design) | Can you trace the Telegram example through the API, database and worker? | 10 min |

For a deeper look at retries, read [Making retries safe with idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/). We’ll cover uv and SQLite in [Step 02](../PLAN.md#step-02-store-markdown), then scheduling and Telegram integration in later steps.

## Step 01 self-check

Try answering these questions in your own words.

1. What is the difference between a post and a variant?
2. Why should editing approved text require another approval?
3. What does the `SocialPublisher` interface let us change without rewriting the worker?
4. What happens if the worker crashes immediately after Telegram accepts a message? Which ID must stay the same?
5. Why do we store publishing attempts separately from scheduled slots?

You’re ready for [Step 02 — Store Markdown](../PLAN.md#step-02-store-markdown) when you can follow an approved draft through the [diagram](../README.md#how-it-works), explain where a rejected one stops and show how the system prevents a duplicate booking and a duplicate send.
