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

## For the next entry

Use a date, step number and commit or PR link. Answer these questions briefly.

- What did you ask AI to implement, and which suggestions did you keep?
- What was wrong or incomplete? Which observation or test exposed it?
- What changed, who changed it and how was the fix verified?
- What can you now explain yourself? Link the demo and evidence. If a mistake has not surfaced, say what was checked and what remains unverified.
