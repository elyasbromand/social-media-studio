# AI build log

Keep a dated entry for each step, including mistakes and how they were found. Record only work that happened. Keep test transcripts in [EVIDENCE.md](EVIDENCE.md).

## 2026-12-23 · Planning and design draft

**AI assistance.** Codex read all nine pages of the FlyRank brief, checked learning resources and drafted the plan, architecture, agent router, README, evidence tracker and configuration templates. It mapped the five phases to twelve steps and the nine requirements to six acceptance probes.

**What changed.** The owner selected Telegram and then specified MTProto with a persistent `random_id`. The earlier HTTP design would have paused for a human after losing the reply. Codex checked [Telegram’s MTProto update rules](https://core.telegram.org/api/updates#updatemessageid-updates) and revised the plan to recover the original message by replaying the same ID, bot, peer and approved payload. An in-flight duplicate requires a delay and the same ID.

**AI mistake and fix.** Codex changed the provider in the plan but left an outdated Step 09 link in the phase table. Reviewing the Markdown exposed the stale target. Codex corrected the link to the Telegram step.

**Checks and limits.** Codex verified the internal links, checked the one-page layout, inspected the proposed Python client’s raw request definition and tested the ignore rules in a disposable repository. See [preparation checks](EVIDENCE.md#preparation-checks). The design and future commands still need human review. No application was built or tested, no message was sent and no public repository, commit or PR was created in this session.

## For the next entry

Use a date, step number and commit or PR link. Answer these questions briefly.

- What did you ask AI to implement, and which suggestions did you keep?
- What was wrong or incomplete? Which observation or test exposed it?
- What changed, who changed it and how was the fix verified?
- What can you now explain yourself? Link the demo and evidence. If a mistake has not surfaced, say what was checked and what remains unverified.
