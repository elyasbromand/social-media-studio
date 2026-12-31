# AI build log

Keep a dated entry for each step, including mistakes and how they were found. Record only work that happened. Keep test transcripts in [EVIDENCE.md](EVIDENCE.md).

## 2026-12-23 · Planning and design draft

**AI assistance.** Codex read all nine pages of the FlyRank brief, checked learning resources and drafted the plan, architecture, agent router, README, evidence tracker and configuration templates. It mapped the five phases to twelve steps and the nine requirements to six acceptance probes.

**What changed.** The owner selected Telegram and then specified MTProto with a persistent `random_id`. The earlier HTTP design would have paused for a human after losing the reply. Codex checked [Telegram’s MTProto update rules](https://core.telegram.org/api/updates#updatemessageid-updates) and revised the plan to recover the original message by replaying the same ID, bot, peer and approved payload. An in-flight duplicate requires a delay and the same ID.

**AI mistake and fix.** Codex changed the provider in the plan but left an outdated Step 09 link in the phase table. Reviewing the Markdown exposed the stale target. Codex corrected the link to the Telegram step.

**Checks and limits.** Codex verified the internal links, checked the one-page layout, inspected the proposed Python client’s raw request definition and tested the ignore rules in a disposable repository. The design and future commands still need human review. No application was built or tested during planning.

## 2026-12-23 · Step 01 repository setup

The owner created [social-media-studio](https://github.com/elyasbromand/social-media-studio) and committed the [initial documentation and environment files](https://github.com/elyasbromand/social-media-studio/commit/5e338140136afccbd188115df088c61336f000c3). A [follow-up commit](https://github.com/elyasbromand/social-media-studio/commit/640b738ef3f5848725b4e7a54c07544f2c08e4af) updated `.gitignore`.

Codex had treated the suggested repository name as mandatory. The owner clarified the naming choice. Codex verified that GitHub and local `main` matched, updated the clone and submission instructions and repeated the [ignore checks](EVIDENCE.md#r8-local-ignore-check) in the actual repository. Design review remains open.

## 2026-12-23 · Step 01 local development workflow

The owner chose uv for local development. Codex combined the [design and learning guide](docs/system-design.md) in [commit 424352d](https://github.com/elyasbromand/social-media-studio/commit/424352d), then updated the startup, seed, testing and recovery instructions. SQLite can store the campaign in a local file. The Python launcher will manage the API and worker processes.

The previous setup assumed a fixed Linux path for the Telegram session. The revised example uses a private project-relative path and a separate SQLite database. Codex checked [uv, SQLite and the ignore rules](EVIDENCE.md#local-development-checks). The application commands still need to be implemented and tested in their planned steps.

## 2026-12-23 · Step 02 Markdown storage

**AI assistance.** Codex implemented the uv project, localhost FastAPI launcher, SQLAlchemy storage and repeatable seed in commit `b5a8455`. The API preserves the submitted Markdown, rejects blank bodies and returns a post ID for later retrieval. The seed uses a unique key and SQLite conflict handling so repeated runs reuse the sample ID. User-created articles with identical Markdown receive separate IDs.

**Corrections.** The initial TestClient run reported Starlette's deprecation warning for the `httpx` fallback. Codex switched the test dependency to `httpx2` and regenerated the lockfile. The change overlapped with the HTTP demo and caused an offline dependency resolution failure. The demo resumed after the environment synced to the final lockfile. The integration review also caught a misleading full-suite count caused by pytest discovering dependency tests in a workspace-local uv cache. Codex confirmed the paths with `--collect-only`, restricted discovery to `tests/` in `ba1d258` and reran both test commands.

**Checks and limits.** The localhost demo confirmed the same post ID and Markdown after restarting. The ten application tests cover persistence after reopening SQLite, validation, missing posts, seed reuse and database path precedence. Commit `4335d96` exercises the default, `.env` and process environment paths through both the seed and API. R1 still needs proof of URL ingestion and draft generation. [Markdown storage evidence](EVIDENCE.md#r1-markdown-storage)

## 2026-12-23 · Step 03 URL import

**AI assistance.** Codex implemented public HTTPS imports on the existing post endpoint in `d7e27e2`. It pinned the validated IP for the connection, used the original site name for HTTP and TLS, bounded the response and saved the extracted text and source URL together. SQLite adds the nullable source column on startup for existing files. Markdown responses keep their original fields.

**Corrections.** Review found that a declared non-text encoding could raise a server error and an omitted HTML head end tag could hide the article. Codex restricted decoding to supported text encodings, handled omitted head end tags by suppressing individual metadata elements and added regression coverage. A draft public HTTPS check returned `201`, but its title assertion expected metadata in the article text and stopped before reopening. The offline demo exercised the full reopen.

**Follow-up review.** A separate review found that oversized numeric HTML entities and malformed charset declarations could cause server errors, that wrapped inline text became separate paragraphs, and that partial HTTP responses could be saved. Codex fixed these cases and verified them offline in `245c21e`. A second review found that the whitespace fix collapsed preformatted blocks. Codex preserved their line breaks and indentation and added a regression test in `5fefbfc`.

**Checks and limits.** The 24 importer tests and all 34 application tests passed offline. The demo saved one post and retrieved it after an upstream outage and app reopen. Invalid requests left the row count at one. Extraction uses the supplied HTML and supports common text encodings. Client-rendered content, redirects and compressed responses are unsupported. Draft generation is still required for R1. [URL import evidence](EVIDENCE.md#r1-url-import)

## 2026-12-31 · Step 04 generation and validation

**AI assistance.** Codex recovered the application files, tests and router changes from a local checkpoint on top of `a5a6ca1` and completed [Step 04 in 75a5f7e](https://github.com/elyasbromand/social-media-studio/commit/75a5f7e4bd38f893e6dc97b8eb35959029f3f896). The templates read saved text, and generated and manual candidates share one validator. A unique post/platform pair and conflict-safe inserts preserve existing revisions.

**Corrections.** The recovered template treated soft line breaks as paragraph breaks and could discard the beginning of a wrapped sentence on X. It also supplied placeholder text for an empty image. Codex joined wrapped lines, kept headings separate and routed empty excerpts through the nonblank check. Regression tests cover both cases. Windows denied access to pytest's default temporary directory, so the successful runs used worktree-local temporary databases.

**Checks and limits.** [Offline demo and test output](EVIDENCE.md#step-04-generation-and-validation) cover reopening SQLite, blocking network access, simultaneous generation, profile boundaries and rollback. The approval preservation test sets the reviewed state directly in SQLite. Step 05 will add editing and review endpoints.

**Independent review.** The evaluator passed quality and security but reproduced a Telegram validation error. A decomposed accent split a five-letter uppercase word and allowed it to be saved. Codex made generation and validation share a word scanner that keeps combining marks with their letters while preserving code-point length checks. Review also found that hashtag cleanup corrupted URL fragments. Templates now omit bare HTTP and HTTPS links before processing text. [Regression checks](EVIDENCE.md#step-04-generation-and-validation) cover both findings.

**Recheck.** A second evaluator reran all 29 profile tests and passed code quality, defensive security and functionality. One optional cleanup remains. Removing an angle-bracketed Markdown autolink can leave `<>` in the draft.

## 2026-12-31 · Step 05 variant review ([45090d1](https://github.com/elyasbromand/social-media-studio/commit/45090d136dc64e6c06a8f5acc8ada562f3db2a02))

Codex implemented edit, approve, reject and reopen operations and shared the existing profile validation and HTTP errors with edits. SQLite takes a write lock before reading the variant so competing approve and reject requests produce one decision and one conflict. The optional revision check lets clients reject stale decisions while keeping the planned bodyless calls available.

The [demo and offline tests](EVIDENCE.md#step-05-review) cover invalid edits, persisted decisions, concurrent requests and a simulated published variant. Reopening only updates the variant. No receipt or slot tables exist yet.

**Independent review.** Two evaluators passed code quality, defensive security and functionality with no blockers. Both reran the eight review tests. The second also reran the full suite and checked 32 edit and approval races. The race check was a separate probe, not a permanent test.

## 2026-12-31 · Step 06 booking and calendar ([b5d557c](https://github.com/elyasbromand/social-media-studio/commit/b5d557ceba40b95b8fd0c687972f6f43556f40f9))

Codex added booking and calendar routes, SQLite uniqueness constraints and an edit lock for active slots. A booking transaction checks for an existing variant and UTC second before checking approval and time. It freezes the approved revision, text, destination and send options with one signed 64-bit delivery ID. Live Telegram bookings remain disabled until the worker can verify the bot and peer.

Two evaluators independently assessed security, functionality and code style. Both accepted the implementation without blockers. They designed their own offline checks without consulting the implementation tests or prior results. The [demo and verification record](EVIDENCE.md#step-06-booking) covers approval, replay, conflicts and concurrent edits.

Two optional improvements remain. The review and booking routes duplicate the variant ID type, and JavaScript clients can lose precision when parsing large numeric delivery IDs. SQLite stores the full signed value.

## 2026-12-31 · Step 07 local publishers ([cbd7618](https://github.com/elyasbromand/social-media-studio/commit/cbd761882db0e5331abb799f11c91cb7ce74f145))

Codex implemented the asynchronous publisher contract, registry, two local adapters, read-only preview API and preview command. The registry resolves configuration when booking. Previewing uses the saved route and checks the payload against the slot before recording it. [Demo and offline results](EVIDENCE.md#step-07-local-previews)

Two reviewers independently passed security, functionality and code style using their own offline checks. Neither consulted the implementation tests or prior results. One reviewer found that importing only the registry before opening SQLite can raise `NoReferencedTableError` because the slot model has not loaded. The API and preview command load it correctly. Check model registration when introducing the worker. Other optional improvements include centralizing the CLI's local publisher list and showing concise validation errors.

## 2026-12-31 · Step 08 safe retries ([8955fa5](https://github.com/elyasbromand/social-media-studio/commit/8955fa5ec6bbfc1f9d058b3fa146bbe6e2776861))

Codex implemented the [one-shot processor](studio/delivery.py), database registration, publisher receipt lookup and [offline tests](tests/test_delivery.py) on `t3/step-08-safe-retries`. The local branch was fast-forwarded to the [Step 07 dependency](https://github.com/elyasbromand/social-media-studio/commit/f3dceefcd669f2834294ef91afff62dc94a0f537) because main still ended at Step 06. [Demo and verification](EVIDENCE.md#step-08-safe-retries)

Two independent GPT-6.3 Astra reviews at high effort used their own offline checks. The reviewers found that a preview committed before or after the final timeout could remain unrecorded, malformed data could stop a scan, and an expired lease could remain open during a decoding failure. Codex added local receipt reconciliation through the registry, separated exhaustion from permanent pauses, validated the payload against the preview decoder and resolved leases before decoding and after rollback. Both evaluators passed security, functionality and code style on the same final implementation.

Each slot allows three sends with a 60-second lease and a 30-second publisher timeout. A longer lease gives an in-flight send time to finish but delays recovery after a crash. An exhausted slot can still reconcile a matching preview without another send. A recovered success retains its original timeout or expiry for diagnostics. History should use the outcome and receipt to identify publication.

SQLite reports some invalid text through a driver-specific error prefix. The regression tests cover that prefix on this runtime. Recheck it on upgrades. One optional fix was deferred because it requires manual database repair during live recovery. If a second worker saves a receipt between a decoding rollback and the pause write during such a repair, the stale pause can block finalization. Stop processors before repairing SQLite manually.

## 2026-12-31 · Step 09 Telegram MTProto ([227aa6f](https://github.com/elyasbromand/social-media-studio/commit/227aa6f53e892b502fae293e12e00ef72967a1b9))

The owner requested Step 09 using the evaluator-optimizer workflow. Codex added Telethon 1.46.0, a one-shot verification and send command, verified booking, signed ID replay and durable receipt recovery on top of `307f10f`. The one-shot command keeps scheduling and the history endpoint in Step 10. [Offline demo and limitations](EVIDENCE.md#step-09-telegram-offline)

Two independent GPT-6.3 Astra reviewers used medium effort. Evaluator 1 found that the API required private worker configuration. Codex changed booking to use only public settings and the verified routing row. It also adopted the suggestions to handle an initial sign-in migration separately from sends and to recommend worker-only credentials. Evaluator 1 accepted the revised implementation and setup.

Evaluator 2 reproduced an earlier failed attempt being overwritten when a delayed mapping arrived. Codex centralized receipt reconciliation and gave Telegram recovery its own success row. The original failed or interrupted row keeps its timestamp and error. Evaluator 2 rechecked the fix first, including recovery after three failures, and accepted it. Evaluator 1 then refreshed its approval for the same revision. Both passed security, functionality and code style offline. Live authentication, posting and destination counts still need an authorized test.

## 2026-12-31 · Step 10 scheduling and history

Reviewed implementation [23c73a0](https://github.com/elyasbromand/social-media-studio/commit/23c73a0d57ab8e36b660f506c0a680353175d156)

The owner asked to start the next step after PR #8. Codex implemented a separate APScheduler 3.x worker and filterable history on top of [the Step 9 merge](https://github.com/elyasbromand/social-media-studio/commit/9713803f63930eb7eb845debcd53f6fda36832d1). The five-second interval is a local default. One persisted job runs immediately on startup, so a single scan can find all slots due during downtime.

The original launcher only started the API. Starting a worker before binding the API port could let a second launch deliver slots even when its API startup failed. Codex placed the child startup after the bind and tested an occupied port. The launcher also shuts down if the worker exits. Examining Step 8’s damaged-data cases exposed a history risk. Reading an invalid SQLite text field could hide the other rows. History now decodes routing fields separately, and a regression test checks that a damaged slot and two failed attempts remain visible together.

Codex initially stopped after the [offline demo and tests](EVIDENCE.md#step-10-scheduling-and-history). The owner requested the missing independent evaluations and selected two GPT-6.3 Astra reviewers at medium effort.

**2027-01-01 · Review and fixes.** Evaluator 1 reproduced a SQLite write lock that killed the scheduler thread while its worker process appeared healthy. Codex moved the scheduler loop to the child’s main thread. The worker now waits for any active scan to finish before retrying startup on SQLite contention. Codex also adopted the suggestion to log a brief warning for known lock errors, keeping query details out of the warning. Evaluator 1 verified recovery and accepted the changes.

Evaluator 2 reproduced a Windows broken pipe that could stop the shutdown watcher and leave the scheduler running. Codex made loss of launcher communication a stop request and adopted the suggestion to check again before dispatching the first scan. Evaluator 2 verified its fix first. Evaluator 1 then repeated the lock and shutdown checks. Both passed security, functionality and code style on the same revision. The [final offline suite](EVIDENCE.md#independent-review-and-final-checks) passed 189 tests. A real Telegram receipt and the live restart drill remain unverified.

## For the next entry

Use a date, step number and commit or PR link. Answer these questions briefly.

- What did you ask AI to implement, and which suggestions did you keep?
- What was wrong or incomplete? Which observation or test exposed it?
- What changed, who changed it and how was the fix verified?
- What can you now explain yourself? Link the demo and evidence. If a mistake has not surfaced, say what was checked and what remains unverified.
