# Evaluation evidence

FlyRank Social Media Studio, sections 5 and 10. **Planning stage.** Only the two preparation checks below have run. No application, live post or recovery result has been verified. Keep a requirement open until its proof is reproducible.

## Requirements

Use the step number to find the implementation task in [PLAN.md](PLAN.md). R1–R9 follow the nine boxes in the brief. P1–P6 refer to the [reviewer walkthrough](README.md#reviewer-walkthrough).

| ID | Requirement | Step | Proof to capture | Status |
| --- | --- | --- | --- | --- |
| R1 | Ingestion and stored source | 02–04 | Save Markdown and a URL, restart, retrieve both and generate with the network disabled. Show source IDs and different drafts. | Pending |
| R2 | Enforced profiles | 04 | Test length, tone and hashtag boundaries for every profile. Include one named failure before review and unchanged draft count. | Pending |
| R3 | Approval gate | 05–06 | Capture draft and rejected `409` responses with messages, approved `201`, edit invalidation and the final published status. | Pending |
| R4 | Adapter layer | 07, 09, 11 | Show both local previews, one live Telegram MTProto bot link and a configuration-only swap on the same campaign. | Pending |
| R5 | Idempotent publish | 08–09, 11 | Race and replay a slot. Show the committed signed 64-bit `random_id`, unchanged bot, peer and payload, duplicate-in-flight handling and one resulting message. | Pending |
| R6 | Durable scheduling | 10–11 | Stop after Telegram accepts but before local success, restart on the same volume and recover the original ID and link. Show remaining batch results. | Pending |
| R7 | Visible history | 10–11 | Include history with times, failures, interrupted attempts, a retry and a final preview or working message link. | Pending |
| R8 | Secrets | 01, 12 | Verify ignore rules, example settings, worker-only session volume, tracked files, Git history, image contents and redacted logs. | [Partial](#r8-local-ignore-check) |
| R9 | Reproducible README | 12 | Record the tested commit, clean clone, startup, seed, accessible docs, diagram and limitations. | Pending |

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

On 2026-12-23, the project folder had no Git repository. In a temporary repository containing copies of the project ignore file and example settings, Git returned the following output.

```text
$ git check-ignore -v --no-index .env .env.local data/studio.sqlite3 telegram.session telegram.session-wal sessions/demo
.gitignore:2:.env	.env
.gitignore:3:.env.*	.env.local
.gitignore:17:data/	data/studio.sqlite3
.gitignore:31:*.session	telegram.session
.gitignore:32:*.session-*	telegram.session-wal
.gitignore:33:sessions/	sessions/demo
$ git ls-files --others --exclude-standard -- .env.example
.env.example
```

Git ignored the local settings and session artifacts while leaving the example available for tracking. Repeat in the public repository. After committing, `git ls-files -- .env .env.example` should list only `.env.example`. Keep app credentials, bot tokens, access hashes, sessions and the contents of `.env` out of all evidence.

## Recording each result

Append one entry per check below. Link the corresponding table rows to it. Reuse an entry when it proves more than one requirement.

- **Context** — R/P IDs, date, tested code commit or PR, local mock or owned Telegram channel.
- **Reproduce** — exact command or HTTP request, sample IDs, relevant timing and non-secret settings.
- **Observed** — actual stdout, status and response, test name with output, log extract or working link. Redact credentials.
- **Verdict** — pass or fail, what the observation proves and what remains uncertain.

For P5, separately show an in-flight `RANDOM_ID_DUPLICATE` followed by a successful same-ID replay, and a crash after acceptance with no saved local receipt. Include the message link seen before the crash and the matching recovered link. Count messages in the channel independently. Label simulated results as simulated.
