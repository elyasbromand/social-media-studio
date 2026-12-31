# Evaluation evidence

FlyRank Social Media Studio, sections 5 and 10. The ingestion and planning checks appear below. Keep a requirement open until its proof is reproducible.

## Requirements

Use the step number to find the implementation task in [PLAN.md](PLAN.md). R1–R9 follow the nine boxes in the brief. P1–P6 refer to the [reviewer walkthrough](README.md#reviewer-walkthrough).

| ID | Requirement | Step | Proof to capture | Status |
| --- | --- | --- | --- | --- |
| R1 | Ingestion and stored source | 02–04 | Save Markdown and a URL, restart, retrieve both and generate with the network disabled. Show source IDs and different drafts. | Passed offline ([Markdown](#r1-markdown-storage), [URL](#r1-url-import), [drafts](#step-04-generation-and-validation)) |
| R2 | Enforced profiles | 04 | Test length, tone and hashtag boundaries for every profile. Include one named failure before review and unchanged draft count. | [Passed offline](#step-04-generation-and-validation) |
| R3 | Approval gate | 05–06, 08 | Capture draft and rejected `409` responses with messages, approved `201`, edit invalidation and the final published status. | Passed offline · [Review](#step-05-review), [booking](#step-06-booking) and [publication](#step-08-safe-retries) |
| R4 | Adapter layer | 07, 09, 11 | Show both local previews, one live Telegram MTProto bot link and a configuration-only swap on the same campaign. | [Local previews](#step-07-local-previews) · [Simulated Telegram](#step-09-telegram-offline) · Live pending |
| R5 | Idempotent publish | 08–09, 11 | Race and replay a slot. Show the committed signed 64-bit `random_id`, unchanged bot, peer and payload, duplicate-in-flight handling and one resulting message. | [Local recovery](#step-08-safe-retries) · [Simulated Telegram](#step-09-telegram-offline) · Live pending |
| R6 | Durable scheduling | 10–11 | Stop after Telegram accepts but before local success, restart with the same SQLite and session files and recover the original ID and link. Show remaining batch results. | [Offline restart](#step-10-scheduling-and-history) · Live crash drill pending |
| R7 | Visible history | 10–11 | Include history with times, failures, interrupted attempts, a retry and a final preview or working message link. | [Offline history](#step-10-scheduling-and-history) |
| R8 | Secrets | 01, 12 | Verify ignore rules, example settings, private worker session file, tracked files, Git history and redacted logs. | [Partial](#r8-local-ignore-check) |
| R9 | Reproducible README | 12 | Record the tested commit, clean clone, `uv --version`, `uv lock --check`, [startup and seed](README.md#planned-local-run), accessible docs, diagram and limitations. | Pending |

## Acceptance probes

| Probe | Evidence to attach from the actual run | Covers | Result |
| --- | --- | --- | --- |
| P1 | Sample post ID, configured profiles and passing validation results per draft | R1, R2 | [Passed](#step-04-generation-and-validation) |
| P2 | Request with three X hashtags, named validation error and no new review row | R2 | [Passed](#step-04-generation-and-validation) |
| P3 | Unapproved request, HTTP status and explanation, then successful approved booking | R3 | [Passed offline](#step-06-booking) |
| P4 | Approval, UTC time two minutes ahead, actual publish time, Telegram chat and message IDs and clickable public link | R3, R4, R7 | [Local timing](#step-10-scheduling-and-history) · Live pending |
| P5 | [Post-acceptance crash](docs/telegram.md#crash-drill), same ID across restart, each attempt, one recorded success and one independent destination record per slot | R5, R6, R7 | [Local simulation](#step-08-safe-retries) · Live drill pending |
| P6 | Only `TELEGRAM_PUBLISHER` changes from `telegram` to `mock_x`. Show same campaign, same text, new approved slot, local preview and unchanged live count. | R4 | Pending |

## R1 Markdown storage

On 2026-12-23, Codex started the localhost demo before committing the application in `b5a8455` and verified the final restart on `ba1d258`. The worktree had no `.env`, no database path override and no data directory before startup. The HTTP output below is condensed.

```text
> uv run python -m studio
Uvicorn running on http://127.0.0.1:8000
data/studio.sqlite3 created: True
GET /docs -> 200
> uv run python -m studio.seed
1
POST /posts {"markdown":"# Faster pages\nWe cut load time by compressing images."}
-> 201 {"id":2,"markdown":"# Faster pages\nWe cut load time by compressing images."}
POST /posts {"markdown":" \t\n"} -> 422, Value error, Markdown must not be blank
GET /posts/3 -> 404 {"detail":"Post not found"}
> uv run python -m studio.seed
1
> uv run python -m studio.seed
1
SELECT count(*), count(seed_key) FROM posts -> (2, 1)

> uv run python -m studio
GET /posts/1 -> 200
GET /posts/2 -> 200 {"id":2,"markdown":"# Faster pages\nWe cut load time by compressing images."}
Same ID and exact Markdown: True
```

The first server was stopped with Ctrl+Break because its Windows shell ignored Ctrl+C. Later Ctrl+C runs reported `Application shutdown complete`. A second restart again returned post 2 with the exact Markdown.

The final offline checks ran on `4335d96`. The application tests used temporary SQLite files.

```text
> uv lock --check
Resolved 27 packages in 6ms
> uv run python -m pytest -q tests/test_posts.py
..........                                                               [100%]
10 passed in 4.33s
> uv run python -m pytest -q
..........                                                               [100%]
10 passed in 5.38s
```

## R1 URL import

On 2026-12-23, Codex ran an offline demo on `d7e27e2` and reproduced it on `245c21e` and `5fefbfc` with FastAPI TestClient, a temporary SQLite file, mock DNS resolving `blog.example` to `93.184.216.34` and HTTPX MockTransport. The simulated upstream HTML contained a navigation element and an article. The output below is condensed.

```text
POST /posts {"url":"https://blog.example/article"}
-> 201 {"id":1,"markdown":"Faster pages\n\nCompress images.","source_url":"https://blog.example/article"}

App reopened on the same SQLite file, upstream switched to 503
POST /posts {"url":"https://blog.example/article"} -> 502 Could not fetch article text
POST /posts {"url":"https://127.0.0.1/"} -> 422 URL must resolve only to public addresses
POST /posts with /large returning text/plain (1 MiB + 1 byte) -> 502 Article exceeds the size limit
POST /posts with both url and markdown -> 422
GET /posts/1 -> 200 {"id":1,"markdown":"Faster pages\n\nCompress images.","source_url":"https://blog.example/article"}
Upstream requests during GET: 0
Total posts: 1
```

The [offline importer tests](tests/test_ingest.py) reproduce persistence after an upstream failure and app reopen, destination rejection, streamed body limits and validation. The checks below ran on `5fefbfc`. The full suite also checks the existing Markdown API.

```text
> uv lock --check
Resolved 27 packages in 4ms
> uv run python -m pytest -q tests/test_ingest.py
........................                                                 [100%]
24 passed in 4.10s
> uv run python -m pytest -q
..................................                                       [100%]
34 passed in 6.14s
```

Codex also verified the schema upgrade using a temporary copy of the Step 02 demo database. Both existing rows retained their IDs, exact text and seed keys after the upgrade and two seed runs.

A separate draft smoke check returned `201` for `https://example.com`. A live import attempt on `d7e27e2` for the HTTPX guide returned `504`. The live retry on `245c21e` returned `201`. The stored result contained 13,517 characters and the heading “Streaming Responses”. After reopening the temporary SQLite file, `GET /posts/1` returned identical JSON. [HTTPX QuickStart](https://www.python-httpx.org/quickstart/)

R1 still needs draft generation from stored articles with networking disabled.

## Step 04 generation and validation

2026-12-31 · R1, R2, P1, P2 · [Step 04 implementation](https://github.com/elyasbromand/social-media-studio/commit/75a5f7e4bd38f893e6dc97b8eb35959029f3f896) · FastAPI TestClient and temporary SQLite. Run with fresh temporary directories.

```text
uv run python -m pytest -q tests/test_profiles.py --basetemp=.pytest_cache/step04-profiles --tb=short
22 passed in 2.33s
uv run python -m pytest -q --basetemp=.pytest_cache/step04-suite --tb=short
56 passed in 6.82s
```

The demo used `STUDIO_PROFILES=x,linkedin,telegram`. Two requests to `POST /posts` saved Markdown (`# Faster pages\nWe cut load time by compressing images.`) as ID 1 and a simulated import from `https://blog.example/article` as ID 2. The mock returned `Faster pages\n\nCompressing images reduced load time.`. After reopening the app, DNS and outbound socket connections were blocked. The automated equivalent is `test_generation_reads_saved_content_offline`.

Before generation, `POST /posts/2/variants` with `{"platform":"x","text":"Try this #one #two #three"}` returned the following error. `GET /posts/2` still showed zero variants.

```text
422 {"detail":{"platform":"x","rule":"hashtag_count","limit":2,"actual":3}}
```

Calling `POST /posts/{id}/generate` twice for each ID returned identical results. Each row below passed the shared validator. Columns show post ID, variant ID, platform and text.

```text
1 1 x 'Quick read — We cut load time by compressing images.'
1 2 linkedin 'Takeaway — Faster pages\n\nWe cut load time by compressing images.'
1 3 telegram 'From the blog — Faster pages\n\nWe cut load time by compressing images.'
2 4 x 'Quick read — Compressing images reduced load time.'
2 5 linkedin 'Takeaway — Faster pages\n\nCompressing images reduced load time.'
2 6 telegram 'From the blog — Faster pages\n\nCompressing images reduced load time.'
```

The profile tests cover Unicode at each limit and one character over, hashtag boundaries, tone failures, and rollback when the second generated draft fails. No external publishing was attempted.

After independent review, the Telegram API rejected both `ÉCOLE` and `E\u0301COLE` with `422 all_caps_word` and no stored variant. Generation converted both to sentence case. The tests also cover a noncomposing accent, separate code-point and letter counts, and removal of bare URLs with fragments across all three templates.

```text
uv run python -m pytest -q tests/test_profiles.py --basetemp=.pytest_cache/review04-focus --tb=short
29 passed in 4.03s
uv run python -m pytest -q --basetemp=.pytest_cache/review04-full --tb=short
63 passed in 5.50s
```

## Step 05 review

2026-12-31 · R3 (partial) · [Step 05 implementation](https://github.com/elyasbromand/social-media-studio/commit/45090d136dc64e6c06a8f5acc8ada562f3db2a02). FastAPI TestClient, fresh SQLite file, `STUDIO_PROFILES=x,linkedin`. Create a post with `{"markdown":"# Speed\nCompress images."}` and call `POST /posts/1/generate`. These are the observed results with response fields abbreviated.

| Request | Result |
| --- | --- |
| POST /variants/1/approve?revision=1 | 200 approved, revision 1 |
| PATCH /variants/1 with `{"text":"Try #one #two #three"}` | 422 hashtag_count, limit 2, actual 3 |
| GET /posts/1 | 200 original X text still approved, revision 1 |
| PATCH /variants/1 with `{"text":"Smaller files."}` | 200 draft, revision 2 |
| POST /variants/1/approve?revision=1 | 409 Revision changed. Review the current text first |
| POST /variants/2/reject | 200 rejected, revision 1 |

```text
uv run python -m pytest -q tests/test_review.py --basetemp=.pytest_cache/step05-focused --tb=short
8 passed in 2.70s
uv run python -m pytest -q --basetemp=.pytest_cache/step05-suite --tb=short
71 passed in 6.48s
```

Two independent reviewers accepted Step 05. The first reported 8 passed in 2.95s. The second reported 8 passed in 3.81s with one pytest cache permission warning and 71 passed in 6.63s for the full suite. Both used the local virtual environment because the uv cache was inaccessible.

The second reviewer ran a separate concurrency probe. For each fresh revision 1 draft, send a text-changing PATCH and POST to its approve endpoint with `?revision=1`. Force each order once, then race the requests on 30 more drafts. In 20 edit-first runs, approval returned 409. In 12 approval-first runs, approval returned 200. Every edit returned 200. GET and SQLite both showed the changed text at revision 2 in draft status for all 32 variants.

The transition tests seed published state directly in SQLite. Slot locking, real receipts and final publication remain unverified until scheduling and delivery exist.

## Step 06 booking

2026-12-31 · R3 (partial), P3 · [Step 06 implementation](https://github.com/elyasbromand/social-media-studio/commit/b5d557ceba40b95b8fd0c687972f6f43556f40f9). FastAPI TestClient, fresh SQLite file and `STUDIO_PROFILES=x,linkedin`. Send `{"markdown":"Compress images."}` to `POST /posts`, then call `POST /posts/1/generate`. For each booking below, POST to `/variants/{id}/slots` with `{"due_at":"2099-06-01T08:00:00Z"}` unless otherwise specified.

| Action | Observed result |
| --- | --- |
| Book draft 1 | 409 Approval required before booking a draft variant |
| POST /variants/2/reject, then book 2 | 409 Approval required before booking a rejected variant |
| GET /slots | Empty list |
| POST /variants/1/approve, then book 1 | 201 slot 1, revision 1, destination `local:mock_x`, random_id `-2913803101451498799` |
| Book 1 at `2099-06-01T12:30:00+04:30` | 200 same slot and random_id |
| GET /slots, then PATCH /variants/1 with `{"text":"Changed"}` | One calendar row, edit blocked with 409 |

```text
uv run python -m pytest -q tests/test_slots.py --basetemp=.pytest_cache/step06-focus --tb=short
12 passed in 5.39s
uv run python -m pytest -q --basetemp=.pytest_cache/step06-suite --tb=short
83 passed in 8.72s
```

Both independent reviewers ran their own offline checks. Each observed one creation and eleven replays for twelve equivalent bookings, and one creation and eleven conflicts for twelve different times on one variant. Across 36 booking versus edit races, neither reviewer found an inconsistent snapshot. Forced ID collision exhaustion returned 503 without a partial booking. No worker ran or sent a message. Final publication remains unverified.

## Step 07 local previews

2026-12-31 · R4 (partial) · [Step 07 implementation](https://github.com/elyasbromand/social-media-studio/commit/cbd761882db0e5331abb799f11c91cb7ce74f145). The demo used a temporary SQLite database with `STUDIO_PROFILES=x,linkedin,telegram` and `TELEGRAM_PUBLISHER=mock_x`. Create a post with `{"markdown":"# Faster pages\nCompress images."}`, generate the variants, approve each and book each for `2099-06-01T08:00:00Z`.

Run `uv run python -m studio.publishers.preview 1` twice, then repeat for slot IDs 2 and 3. GET each returned path and compare the text and delivery ID with the booking. The demo ran the module in separate Python processes and observed these results.

```text
x mock_x /previews/1 'Quick read — Compress images.'
linkedin mock_linkedin /previews/2 'Takeaway — Faster pages\n\nCompress images.'
telegram mock_x /previews/3 'From the blog — Faster pages\n\nCompress images.'
active slots 3
```

Each replay returned the same preview path. The focused tests ran before adding the CLI. The full suite ran again with the CLI in place.

```text
uv run python -m pytest -q tests/test_publishers.py --basetemp=.pytest_cache/step07-focus --tb=short
5 passed in 5.05s
uv run python -m pytest -q --basetemp=.pytest_cache/step07-pr-final --tb=short
88 passed in 9.91s
```

Both independent reviewers observed one preview per booking under twelve concurrent calls and stable receipts after reopening SQLite. A 617-character Telegram draft retained its text through the X mock. No network sends occurred. Live Telegram delivery and the live-to-mock swap remain pending.

## Step 08 safe retries

2026-12-31 · R3, R5 (local), P5 (simulated) · [Step 08 implementation](https://github.com/elyasbromand/social-media-studio/commit/8955fa5ec6bbfc1f9d058b3fa146bbe6e2776861) · [Delivery processor](studio/delivery.py) and [offline tests](tests/test_delivery.py).

Each case starts with a fresh SQLite file and two approved revision 2 bookings due at simulated time `2030-01-01T00:00:00Z`. Slot 1 uses the X mock and slot 2 uses the LinkedIn mock. The assertions compare the frozen payload with both the attempt rows and the actual preview rows. Run in PowerShell from the repository root.

```powershell
uv run python -m pytest -q tests/test_delivery.py -s -k "race_and_replay or crash_after_insert or duplicate_backoff_then_success or saved_receipt_survives_atomic_rollback" --basetemp=".pytest_cache/step08-$([guid]::NewGuid())"
```

```text
slot=1 key=-9223372036854775808 attempts=['success'] previews=1 status=published
.slot=1 key=-9223372036854775808 attempts=['sending'] previews=1 status=approved
slot=1 key=-9223372036854775808 attempts=['interrupted', 'success'] previews=1 status=published
slot=2 key=-9223372036854775807 attempts=['success'] previews=1 status=published
.slot=1 key=-9223372036854775808 attempts=['received'] previews=1 status=approved
slot=1 key=-9223372036854775808 attempts=['success'] previews=1 status=published
.slot=1 key=-9223372036854775808 attempts=['failed'] previews=0 status=approved
slot=1 key=-9223372036854775808 attempts=['failed', 'success'] previews=1 status=published
.
4 passed, 40 deselected in 2.99s
```

Two callers raced for slot 1. Only one called the publisher, and replay returned `/previews/1`. In a separate run, cancellation immediately after insertion left one preview and no success. Reopening SQLite and advancing the clock by 60 seconds recovered the same receipt. Slot 2 independently returned `/previews/2`. A forced failure during finalization left the saved receipt intact and the variant approved. The next call finalized locally. A simulated `RANDOM_ID_DUPLICATE` recorded a failure, waited one simulated second and reused the original key.

```text
uv run python -m pytest -q tests --basetemp=".pytest_cache/step08-$([guid]::NewGuid())"
132 passed in 15.02s
```

Both independent reviewers also reported successful recovery after abrupt subprocess exits using temporary local databases. No live messages were sent. Local mocks use null bot and peer IDs. Real Telegram identity, message links, channel counts, scheduler restarts and the live crash drill remain unverified.

## Step 09 Telegram offline

2026-12-31 · R4 and R5 partial · Step 09 implementation [227aa6f](https://github.com/elyasbromand/social-media-studio/commit/227aa6f53e892b502fae293e12e00ef72967a1b9) · [Publisher](studio/publishers/telegram.py) · [Offline tests](tests/test_telegram.py)

The demo uses temporary SQLite databases, Telethon 1.46.0 request objects and a fake transport. The links below are synthetic. Studio committed the signed `random_id` at booking and reused it across retries. The simulated service assigned message ID `87` for the link. The tests checked the raw request bytes, frozen bot and peer, approved text, message count and saved success.

```text
$ uv run python -m pytest -q tests/test_telegram.py -s -k "replay_one_message or duplicate_timeout_and_recovery or late_mapping_preserves"
fake bot=12345 peer=77 random_id=-9223372036854775808 links=https://t.me/example_channel/87 https://t.me/example_channel/87 messages=1 successes=1
.fake attempts=['failed', 'failed', 'success'] errors=['Delivery timed out', 'RANDOM_ID_DUPLICATE', None] keys=[-9223372036854775808, -9223372036854775808, -9223372036854775808] messages=1
.fake late=True attempts=['failed', 'success'] sends=1
.fake late=True attempts=['failed', 'failed', 'failed', 'success'] sends=3
.fake late=False attempts=['failed', 'failed', 'failed', 'success'] sends=3
.
5 passed, 36 deselected in 3.40s

$ uv run python -m pytest -q tests --tb=short
........................................................................ [ 41%]
........................................................................ [ 83%]
.............................                                            [100%]
173 passed in 28.17s
```

The last three cases recover a matching mapping after a duplicate or during the final failed attempt. Local reconciliation adds one success without another send. The earlier failures keep their original timestamps. The suite also covers expired claims, disabled live publishing, channel changes, posting rights, flood waits and conflicting receipts.

The successful runs used a workspace-local uv cache after Windows denied access to the default cache and an initial pytest run encountered temporary-directory permissions. No live Telegram actions were authorized or performed. Phase 4 remains open for an owned-channel run with an independently checked message count and link. P4, the live restart drill and the live-to-mock swap remain pending.

## Step 10 scheduling and history

2026-12-31 · R6 partial, R7 offline, P4 local timing · Step 10 implementation [23c73a0](https://github.com/elyasbromand/social-media-studio/commit/23c73a0d57ab8e36b660f506c0a680353175d156) · [Worker](studio/worker.py) · [History](studio/history.py) · [Tests](tests/test_worker.py)

### Two-minute local run before independent review

The launcher used a temporary SQLite file, `STUDIO_PROFILES=x,linkedin,telegram` and `TELEGRAM_PUBLISHER=mock_x`. To repeat, follow [Try a campaign locally](README.md#try-a-campaign-locally) with the generated Telegram draft instead of X. Approve the draft and book it two minutes ahead. Check [history](README.md#inspect-delivery-history) before and after the due second, then retrieve the preview path from the success row.

An offline harness ran the launcher entry point, made localhost HTTP requests, and raised SIGINT after checking the preview. The API ran as process 14088 and the worker as 7280. The draft came from `# Smaller images\nCompress photos before upload.` Slot 1 stored variant 3, revision 1 and delivery key `7792828877563897692`.

| UTC on December 31 | Observation |
| --- | --- |
| 17:55:58.306851 | Booking confirmed after approval. |
| 17:57:57.000137 | `GET /history?slot_id=1` returned `[]`. |
| 17:57:58 | Scheduled second. |
| 17:57:59.618154 | First attempt started. |
| 17:57:59.667882 | One success. `GET /previews/1` returned `200` and the text matched the approved draft. |

The worker started 1.618 seconds after the due time. SIGINT stopped both processes. This measures a local preview. No Telegram message was sent. P4 still needs an authorized public channel, actual Telegram IDs and a working link. The post-acceptance crash drill belongs to Step 11.

### Restart and retry checks before independent review

The first test started a real child worker, observed an immediate scan and a recurring scan, stopped it, made another slot overdue, then restarted against the same SQLite file. The second test advanced a simulated clock and forced a timeout. The printed columns show scheduled time, attempt start, outcome, safe error and receipt. The suite also checks an interrupted claim, a pause before claiming, redaction, receipt recovery, port conflicts and unexpected worker exit.

```text
$ uv run python -m pytest -q tests/test_worker.py -s -k "startup_recurring_scan or utc_history"
startup=1 interval=2 overdue_on_restart=3 jobs=['studio.scan-due'] previews=3
.2026-12-31T17:59:46Z 2026-12-31T17:59:46Z failed Delivery timed out None
2026-12-31T17:59:46Z 2026-12-31T17:59:47Z success None /previews/3
.
2 passed, 7 deselected in 24.38s
```

### Independent review and final checks

2027-01-01 · Both independent GPT-6.3 Astra reviewers accepted the same final revision at medium effort. Each passed security, functionality and code style. The [build log](BUILDLOG.md#2026-12-31--step-10-scheduling-and-history) records the two fixes and rechecks.

Evaluator 1 held a SQLite write lock for 11 seconds across a scheduled scan. After the lock cleared, the revised worker delivered three eligible local slots once each, left a future slot untouched and retained one scan job. Evaluator 2 verified that a closed launcher pipe prevented the first scan, that closing it during operation stopped the worker and that two launcher runs left no child processes. Tests used local previews, simulated failures and programmatic signals. A physical console Ctrl+C and live Telegram delivery remain unverified.

```text
$ uv run python -m pytest -q tests --tb=short
........................................................................ [ 38%]
........................................................................ [ 76%]
.............................................                            [100%]
189 passed in 62.82s (0:01:02)

$ uv lock --check
Resolved 34 packages in 3ms
```

## Preparation checks

### MTProto client inspection

On 2026-12-23, Codex inspected the [Telethon 1.46.0 wheel](https://pypi.org/project/Telethon/1.46.0/) without installing it. A Python source check compared the package checksum to PyPI, inspected the raw constructor and serialization in `telethon/tl/functions/messages.py` and checked `telethon/errors/rpcerrorlist.py`. Actual output follows.

```text
telethon-1.46.0-py3-none-any.whl - PyPI checksum matched
SendMessageRequest accepts random_id: int and packs it as signed int64
RANDOM_ID_DUPLICATE maps to RandomIdDuplicateError
```

This verifies a library capability only. R5 still needs application-level proof of persistence, replay and actual delivery.

### R8 local ignore check

On 2026-12-23, the checks were repeated in [social-media-studio at `640b738`](https://github.com/elyasbromand/social-media-studio/tree/640b738ef3f5848725b4e7a54c07544f2c08e4af). GitHub’s public `main` matched the local commit.

```text
$ git check-ignore -v --no-index .env .env.local data/studio.sqlite3 telegram.session telegram.session-wal sessions/demo
.gitignore:2:.env	.env
.gitignore:3:.env.*	.env.local
.gitignore:17:data/	data/studio.sqlite3
.gitignore:29:*.session	telegram.session
.gitignore:30:*.session-*	telegram.session-wal
.gitignore:31:sessions/	sessions/demo
$ git ls-files -- .env .env.example
.env.example
```

Git tracked `.env.example` and ignored the tested local settings and session files. Neither of the first two commits tracked `.env` or Telegram session files. At submission, recheck `.venv/`, `data/studio.sqlite3`, `data/recovery.sqlite3` and `sessions/telegram.session`. R8 remains open until the final review of secrets, session storage and runtime logs.

### Local development checks

On 2026-12-23, uv ran Python’s SQLite module locally. Git ignored the proposed environment, database and session paths.

```text
$ uv --version
uv 0.11.28 (ebf0f43d7 2026-07-07 x86_64-pc-windows-msvc)
$ uv run --offline --no-cache --no-python-downloads python -m sqlite3 -v
SQLite version 3.47.1
$ git check-ignore -v --no-index .env .venv/pyvenv.cfg data/studio.sqlite3 data/recovery.sqlite3 sessions/telegram.session sessions/telegram.session-journal
.gitignore:2:.env	.env
.gitignore:7:.venv/	.venv/pyvenv.cfg
.gitignore:17:data/	data/studio.sqlite3
.gitignore:17:data/	data/recovery.sqlite3
.gitignore:31:sessions/	sessions/telegram.session
.gitignore:31:sessions/	sessions/telegram.session-journal
```

R9 still needs a clean-clone run of the actual Studio launcher and seed command after implementation.

## Recording each result

Append one entry per check below. Link the corresponding table rows to it. Reuse an entry when it proves more than one requirement.

- **Context** — R/P IDs, date, tested code commit or PR, local mock or owned Telegram channel.
- **Reproduce** — exact command or HTTP request, sample IDs, relevant timing and non-secret settings.
- **Observed** — actual stdout, status and response, test name with output, log extract or working link. Redact credentials.
- **Verdict** — pass or fail, what the observation proves and what remains uncertain.

For P5, separately show an in-flight `RANDOM_ID_DUPLICATE` followed by a successful same-ID replay, and a crash after acceptance with no saved local receipt. Include the message link seen before the crash and the matching recovered link. Count messages in the channel independently. Label simulated results as simulated.
