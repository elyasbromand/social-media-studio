# Social Media Studio learning and build plan

One article becomes one campaign. The service saves the article, drafts a version for each selected platform, checks the rules and waits for human review. A worker publishes the approved text at the selected time. The central engineering question is **what happens if the platform accepts a post and our worker dies before recording the reply?**

This follows FlyRank’s Social Media Studio brief, sections 2–10. The five phases total **36–52 hours** of estimated project work, self-paced. The step breakdown, tools, API paths and profile limits below are proposals. Start with [the system design](docs/system-design.md) and the [architecture diagram](README.md#how-it-works).

| Phase from the brief | Steps | Estimate | Move on when you can show |
| --- | --- | ---: | --- |
| 1 · Design | [01](#step-01-design-review) | 4–6 h | One page explains the problem, model, API, constraints, interface and non-goal. |
| 2 · Ingestion and generation | [02](#step-02-store-markdown)–[04](#step-04-generate-and-validate) | 8–12 h | One saved source produces two different drafts. An invalid candidate names the failed rule. |
| 3 · Review | [05](#step-05-review-a-variant)–[06](#step-06-book-a-slot) | 6–8 h | Scheduling fails before approval and succeeds afterward. |
| 4 · Adapters and idempotency | [07](#step-07-preview-two-publishers)–[09](#step-09-publish-to-telegram) | 10–14 h | One real message lands in your Telegram channel. Replaying delivery returns that message. |
| 5 · Scheduling and hardening | [10](#step-10-run-the-worker)–[12](#step-12-rehearse-submission) | 8–12 h | A killed worker resumes safely. All nine proofs and six probes are reproducible. |

## Working agreement

1. **You read** the linked sections for one step. Predict the demo result before looking at the code. The first link is the starting point. Use the others while reviewing.
2. **AI implements** only that step and its tests on a short branch such as `p2/04-profiles`. Agree on inputs, outputs and files from [AGENTS.md](AGENTS.md) before splitting work.
3. **You see the result** in a live demo or a reproducible command with actual output, including the failure case. The agent explains the changed files and one trade-off. Record AI help and corrections in [BUILDLOG.md](BUILDLOG.md) and proof in [EVIDENCE.md](EVIDENCE.md).
4. **Commit and review** in small, coherent changes such as `feat(review): refuse slots for drafts`. Open one focused PR per step with the phase, demo, tests, evidence IDs and limitations. Read the diff, rerun the demo and explain it in your own words. Merge after your review. Keep the phases visible in Git history.

**Parallel work.** After the previous step passes, assign separate branches and [Git worktrees](https://git-scm.com/docs/git-worktree) to independent tasks in the current step. For example, in 07 one agent writes the X adapter and another writes LinkedIn against the agreed interface. Each owns its tests. One integrator owns shared models, configuration, lockfile and logs, combines changes and reruns the checks. One agent can do all of this sequentially.

## Phase 1 · Design

### Step 01. Design review

**Repository setup is complete.** The public repository is [elyasbromand/social-media-studio](https://github.com/elyasbromand/social-media-studio). The [initial commit](https://github.com/elyasbromand/social-media-studio/commit/5e338140136afccbd188115df088c61336f000c3) includes the design, documentation, `.gitignore` and `.env.example`.

**Read** the [example campaign](docs/system-design.md#follow-one-campaign) and follow the [reading list](docs/system-design.md#reading-before-coding). Explain how a publisher can satisfy a Python interface without inheriting from it.

**Build** on the [one-page proposal](docs/system-design.md#one-page-design). Review the platform rules, state transitions and publisher interface together. Record any agreed changes in a design PR.

**Demo** by walking one approved draft through the diagram, then try a rejected one. Point to the database rule that prevents a duplicate slot. The design is ready when you can explain both paths.

## Phase 2 · Ingestion and generation

### Step 02. Store Markdown

**Read** [Working on projects with uv](https://docs.astral.sh/uv/guides/projects/) for environments and dependencies, [FastAPI request bodies](https://fastapi.tiangolo.com/tutorial/body/) for the boundary between JSON and Python, and [SQLAlchemy ORM quick start](https://docs.sqlalchemy.org/en/20/orm/quickstart.html) for a session and commit.

**Build** a uv project. Commit `pyproject.toml` and the generated `uv.lock`, keep `.venv/` local and add pytest as a development dependency. Implement `studio/__main__.py` so `uv run python -m studio` starts FastAPI on localhost with `/docs`. Step 10 will add the worker to this launcher.

Use SQLAlchemy with a local SQLite file at `data/studio.sqlite3`. Create the data directory on first use. Load optional `.env` settings in Studio and resolve `STUDIO_DB_PATH` consistently for the API, seed and worker. Add `POST /posts`, `GET /posts/{id}` and a repeatable sample seed. Validate nonblank Markdown.

**Demo** the [local run](README.md#planned-local-run). Run `uv run python -m studio.seed` twice without duplicating the article. Stop with Ctrl+C, restart, retrieve the same ID and compare the text. Reject blank input. Run `uv run python -m pytest -q` and save the storage transcript for R1.

### Step 03. Import a blog URL

**Read** [HTTPX streaming and timeouts](https://www.python-httpx.org/quickstart/) and [OWASP’s guidance on server-side URL fetching](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html). Why is a syntactically valid URL insufficient?

**Build** a second input to the same endpoint. Accept exactly one of `url` or `markdown`. Fetch public HTTPS pages with size and time limits, allow only supported text formats, disable redirects and connect only to verified public addresses. Extract article text and save it with the source URL. Use [HTTPX mock transports](https://www.python-httpx.org/advanced/transports/) in tests.

**Demo** a saved article with the upstream page now unavailable. Show that a private destination, oversized body or two inputs leave no partial post. Complete the input half of R1.

### Step 04. Generate and validate

**Read** [Pydantic validators](https://pydantic.dev/docs/validation/latest/concepts/validators/) for field versus model checks and [pytest parametrization](https://docs.pytest.org/en/stable/how-to/parametrize.html) for testing the same boundary across platforms.

**Build** deterministic templates from the saved post ID only. Start with X and LinkedIn, then cover Telegram for the live checks. Run one shared validator for generation, manual candidates and edits. Send platform, rule, limit and actual value in validation errors. Repeating generation must preserve reviewed text.

**Demo** two distinct drafts from one post with networking disabled. Try every profile at its length limit and one character over, then break tone and hashtag rules separately. Show a named `422` error and no invalid draft in review. Capture R1–R2 and probes 1–2.

## Phase 3 · Review workflow

### Step 05. Review a variant

**Read** [FastAPI partial updates](https://fastapi.tiangolo.com/tutorial/body-updates/) and [testing with TestClient](https://fastapi.tiangolo.com/tutorial/testing/). Follow the difference between changing text and granting approval.

**Build** the edit, approve, reject and reopen operations. Keep the four review statuses in the [state diagram](docs/system-design.md#approval-and-edits). Clients cannot set a status in a text update. Revalidate edits, return changed text to draft and preserve prior receipts.

**Demo** approve, edit, then show why the earlier approval no longer applies. Reject a second draft. A failed edit leaves the previous text and status intact. Save the transition tests for R3.

### Step 06. Book a slot

**Read** [FastAPI HTTP errors](https://fastapi.tiangolo.com/tutorial/handling-errors/), [timezone-aware datetimes](https://docs.python.org/3/library/datetime.html#aware-and-naive-objects) and [SQLite uniqueness constraints](https://www.sqlite.org/lang_createtable.html). Decide which failure the client can fix by approving a draft.

**Build** slot creation and a time-ordered calendar. Normalize to UTC seconds and return the existing slot on identical replay. For a new future slot, check approval, freeze the revision and destination, then commit one unique signed 64-bit `random_id` in the same transaction. Block conflicting edits while it is active.

**Demo** get `409` with a reason for draft and rejected variants, then `201` for an approved one. Submit the same instant with a different offset. Show one calendar row. Save R3 and probe 3.

## Phase 4 · Adapters and idempotent publishing

### Step 07. Preview two publishers

**Read** [the Adapter pattern](https://refactoring.guru/design-patterns/adapter) and [Twelve-Factor configuration](https://12factor.net/config). Locate the only place where the application should choose a concrete class.

**Build** `SocialPublisher` and a configuration registry. Write `MockXPublisher` and `MockLinkedInPublisher` yourself. Each records the exact payload in SQLite under the slot key and returns a preview URL. Separate profile selection from routing.

**Demo** run one contract test against both implementations with networking blocked. Route the Telegram profile to `mock_x` and verify the unchanged text in the preview. Save the local part of R4.

### Step 08. Make retries safe

**Read** [MDN on idempotence](https://developer.mozilla.org/en-US/docs/Glossary/Idempotent), [Making retries safe](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/) on caller-supplied IDs and late arrivals, and [SQLite transactions](https://www.sqlite.org/lang_transaction.html). Why can two attempts be correct when two posts are a bug?

**Build** a one-shot processor for due slots. Use a conditional database claim so two callers cannot both send. Check approval and the frozen revision again. Record each attempt before delivery. Keep network calls outside write transactions. Store a receipt durably, then finalize one success and the published status atomically. Use [unique partial indexes](https://www.sqlite.org/partialindex.html) for one success per slot.

**Demo** race two claims, repeat the same call and interrupt a mock after its insert. Query actual posts as well as attempts. Require a single preview and a single success for the key. A different approved slot must still work. Save R5.

### Step 09. Publish to Telegram

**Read** [MTProto messages.sendMessage](https://core.telegram.org/method/messages.sendMessage), [Telegram’s rules for duplicate IDs](https://core.telegram.org/api/updates#updatemessageid-updates) and [updateMessageID](https://core.telegram.org/constructor/updateMessageID). Explain the difference between a client-generated ID and Telegram’s final message ID.

**Build** `TelegramPublisher` with Telethon’s raw `messages.SendMessageRequest`. Follow the [owned-channel setup](README.md#telegram-setup) and [MTProto implementation notes](docs/telegram.md). Pass the stored `random_id` explicitly. Pin the bot identity, peer and approved payload. Verify the returned message ID and link. Test fake responses before a live run.

**Demo** with explicit authorization for your own bot-permitted channel. Run one due slot twice and show that both calls resolve to the same Telegram link. Count channel messages and check one success. Record R4–R5. A simulated success alone cannot close phase 4.

#### Recovery cases

[Telegram deduplicates MTProto sends](https://core.telegram.org/api/updates#updatemessageid-updates) for the same account, peer and `random_id`. Keep the same approved payload, too. A retry gets a new attempt row and always reuses the slot’s original ID.

| Last durable fact | What the worker does after restart |
| --- | --- |
| Claimed, no receipt | After claim expiry, mark the previous try interrupted, reclaim and check approval and identity before retrying. |
| Mock insert committed | Retrieve the preview by key. A repeated insert cannot create a second preview. |
| Timeout or crash after Telegram accepted | Replay the same request. Recover the original message ID from the result and persist the public link. |
| `RANDOM_ID_DUPLICATE` while the first request is in flight | Record the error, back off and retry the same ID. Wait for a matching receipt before declaring success. |
| Wrong bot, peer or payload, or unresolved after bounded retries | Pause the slot, surface the reason and continue the batch. Retain the same ID for recovery. |
| Valid receipt saved, finalization interrupted | Finish locally from that receipt. Replaying an already successful slot returns the saved result. |

Never generate a replacement ID to get past an error. Verify the original message at the destination as well as the number of successful database rows.

## Phase 5 · Scheduling, history and hardening

### Step 10. Run the worker

**Read** the [APScheduler 3.x user guide](https://apscheduler.readthedocs.io/en/3.x/userguide.html) on persistent jobs, misfires and coalescing, then the [FAQ on multiple processes](https://apscheduler.readthedocs.io/en/3.x/faq.html). What should happen to slots due during downtime?

**Build** a separate worker with one APScheduler 3.x instance and a persistent [SQLAlchemyJobStore](https://apscheduler.readthedocs.io/en/3.x/modules/jobstores/sqlalchemy.html). Extend the existing launcher so `uv run python -m studio` initializes SQLite, starts the API and one worker, and stops both on Ctrl+C. Keep the scheduler out of the API process.

Register one recurring scan with a stable job ID, `replace_existing=True`, coalescing and one instance at a time. Scan on startup too. SQLite slots remain authoritative. Show every attempt, safe error, timestamp and receipt in filterable history.

**Demo** approve a fresh Telegram draft for two minutes from now. Show that nothing posts early. Compare scheduled and actual UTC times and open the link from history. Show a failed attempt too. Capture R6–R7 and probe 4.

### Step 11. Break and recover

**Read** [pytest’s temporary directories](https://docs.pytest.org/en/stable/how-to/tmp_path.html) for a file-backed test database and [Python’s subprocess controls](https://docs.python.org/3/library/subprocess.html#subprocess.Popen.kill) for stopping a child process abruptly. Predict the result of each [recovery case](#recovery-cases) first.

**Build** deterministic test checkpoints before sending, after Telegram accepts but before any local receipt or success commit, and after saving a receipt but before finalizing. Use a persistent fake receiver for offline runs and an opt-in [live crash drill](docs/telegram.md#crash-drill). Include a real worker process and a batch of at least three due slots. Skip live tests by default, even with credentials present. Keep crash controls out of the public API.

**Demo** the [worker restart drill](README.md#worker-restart-drill) using the same SQLite file across restarts. Show the same signed ID on each try, recovery of the original link, one message and one success per delivered slot. Then switch `TELEGRAM_PUBLISHER` from `telegram` to `mock_x`, restart Studio, reopen the same campaign’s Telegram variant, approve unchanged text and book a new slot. Show the local preview, unchanged live count and no code diff. Save R4–R7 and probes 5–6.

### Step 12. Rehearse submission

**Read** [GitHub ignore rules](https://docs.github.com/en/get-started/git-basics/ignoring-files), [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/) and [GitHub diagrams](https://docs.github.com/en/get-started/writing-on-github/working-with-advanced-formatting/creating-diagrams). Approach the README like a first-time reviewer.

**Build** the final README from verified commands. On a fresh clone, run `uv lock --check` to verify the committed dependencies. Start and seed Studio using only the README and no token. Confirm the lockfile stays unchanged. Run the suite and all six probes, including the authorized live check. Confirm all environment variables have safe examples, inspect tracked files and history for secrets, and rotate any leaked credential immediately.

**Demo** have the reviewer follow only the README. Require [nine real proofs](EVIDENCE.md#requirements) plus an honest [AI log](BUILDLOG.md). Check that each phase is visible in public history. Submit only the [social-media-studio repository URL](https://github.com/elyasbromand/social-media-studio) through the portal. Leave out archives and source uploads.

## Scope

Use free tools without a credit card. Start with templates so validation is repeatable. X and LinkedIn remain local. Exclude real Instagram, image generation, analytics and engagement tracking. Defer A/B variants, claim grounding, AI cost reporting and multi-tenancy until the core passes. The brief lists edge-case tests as a stretch goal. We include them from the start because they also supply the required proofs.
