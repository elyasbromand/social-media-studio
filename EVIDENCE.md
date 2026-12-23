# Evaluation evidence

FlyRank Social Media Studio, sections 5 and 10. **Planning stage.** Only the preparation checks below have run. No application, live post or recovery result has been verified. Keep a requirement open until its proof is reproducible.

## Requirements

Use the step number to find the implementation task in [PLAN.md](PLAN.md). R1–R9 follow the nine boxes in the brief. P1–P6 refer to the [reviewer walkthrough](README.md#reviewer-walkthrough).

| ID | Requirement | Step | Proof to capture | Status |
| --- | --- | --- | --- | --- |
| R1 | Ingestion and stored source | 02–04 | Save Markdown and a URL, restart, retrieve both and generate with the network disabled. Show source IDs and different drafts. | Pending |
| R2 | Enforced profiles | 04 | Test length, tone and hashtag boundaries for every profile. Include one named failure before review and unchanged draft count. | Pending |
| R3 | Approval gate | 05–06 | Capture draft and rejected `409` responses with messages, approved `201`, edit invalidation and the final published status. | Pending |
| R4 | Adapter layer | 07, 09, 11 | Show both local previews, one live Telegram MTProto bot link and a configuration-only swap on the same campaign. | Pending |
| R5 | Idempotent publish | 08–09, 11 | Race and replay a slot. Show the committed signed 64-bit `random_id`, unchanged bot, peer and payload, duplicate-in-flight handling and one resulting message. | Pending |
| R6 | Durable scheduling | 10–11 | Stop after Telegram accepts but before local success, restart with the same SQLite and session files and recover the original ID and link. Show remaining batch results. | Pending |
| R7 | Visible history | 10–11 | Include history with times, failures, interrupted attempts, a retry and a final preview or working message link. | Pending |
| R8 | Secrets | 01, 12 | Verify ignore rules, example settings, private worker session file, tracked files, Git history and redacted logs. | [Partial](#r8-local-ignore-check) |
| R9 | Reproducible README | 12 | Record the tested commit, clean clone, `uv --version`, `uv lock --check`, [startup and seed](README.md#planned-local-run), accessible docs, diagram and limitations. | Pending |

## Acceptance probes

| Probe | Evidence to attach from the actual run | Covers | Result |
| --- | --- | --- | --- |
| P1 | Sample post ID, configured profiles and passing validation results per draft | R1, R2 | Pending |
| P2 | Request with three X hashtags, named validation error and no new review row | R2 | Pending |
| P3 | Unapproved request, HTTP status and explanation, then successful approved booking | R3 | Pending |
| P4 | Approval, UTC time two minutes ahead, actual publish time, Telegram chat and message IDs and clickable public link | R3, R4, R7 | Pending |
| P5 | [Post-acceptance crash](docs/telegram.md#crash-drill), same ID across restart, each attempt, one recorded success and one independent destination record per slot | R5, R6, R7 | Pending |
| P6 | Only `TELEGRAM_PUBLISHER` changes from `telegram` to `mock_x`. Show same campaign, same text, new approved slot, local preview and unchanged live count. | R4 | Pending |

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
