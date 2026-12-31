# Agent guide

Work on one requested step. Read its linked section and the matching test first. Open only the relevant files below and direct dependencies. Paths under `studio/` and `tests/` are planned until implemented. Update this router when paths change.

| Step or feature | Read first | Code and tests |
| --- | --- | --- |
| [01](PLAN.md#step-01-design-review) · Contracts | [One-page design](docs/system-design.md#one-page-design) | `docs/system-design.md` |
| [02](PLAN.md#step-02-store-markdown) · API, DB, seed | [Local run](README.md#planned-local-run) | `pyproject.toml`, `uv.lock`, `studio/{__main__,main,db,posts,seed}.py`, `tests/test_posts.py` |
| [03](PLAN.md#step-03-import-a-blog-url) · URL import | [Inputs](README.md#try-a-campaign-locally) | `studio/{ingest,posts,db}.py`, `tests/{test_ingest,test_posts}.py` |
| [04](PLAN.md#step-04-generate-and-validate) · Templates and rules | [Profiles](docs/system-design.md#profiles) | `studio/{generate,profiles,posts,main}.py`, `tests/test_profiles.py` |
| [05](PLAN.md#step-05-review-a-variant) · Approval and edits | [States](docs/system-design.md#approval-and-edits) | `studio/{review,main,posts}.py`, `tests/test_review.py` |
| [06](PLAN.md#step-06-book-a-slot) · Calendar | [Slots](docs/system-design.md#state-and-storage) | `studio/{slots,main,review}.py`, `tests/test_slots.py` |
| [07](PLAN.md#step-07-preview-two-publishers) · Mocks and routing | [Interface](docs/system-design.md#api-and-delivery), [adapters](docs/system-design.md#publisher-adapters) | `studio/publishers/{base,registry,local,mock_x,mock_linkedin,preview}.py`, `studio/{main,slots}.py`, `tests/test_publishers.py` |
| [08](PLAN.md#step-08-make-retries-safe) · Delivery | [Recovery](PLAN.md#recovery-cases) | `studio/{delivery,db}.py`, `studio/publishers/{base,local,registry}.py`, `tests/test_delivery.py` |
| [09](PLAN.md#step-09-publish-to-telegram) · Telegram MTProto | [Protocol](docs/telegram.md), [setup](README.md#telegram-setup), `.env.example` | `studio/publishers/{telegram,telegram_session,registry,base}.py`, `studio/{telegram_once,slots,delivery}.py`, `tests/{test_telegram,test_slots,test_publishers}.py` |
| [10](PLAN.md#step-10-run-the-worker) · Scheduling and history | [API](docs/system-design.md#api-and-delivery) | `studio/{__main__,main,worker,history,delivery}.py`, `tests/{test_worker,test_telegram}.py`, `pyproject.toml`, `uv.lock` |
| [11](PLAN.md#step-11-break-and-recover) · Restart and swap | [Crash drill](docs/telegram.md#crash-drill) | `tests/{test_recovery,test_publishers}.py`, `tests/live/test_telegram_recovery.py` |
| [12](PLAN.md#step-12-rehearse-submission) · Submission | [Probes](README.md#reviewer-walkthrough) | `README.md`, `EVIDENCE.md`, `BUILDLOG.md` |

- Use isolated branches for parallel work. Agree on file ownership. One integrator edits shared contracts and logs.
- From Step 02, use `uv run python -m pytest -q <test_path>` for offline checks. Commit `uv.lock` with dependency changes. Keep `.venv/`, `data/` and `sessions/` local.
- X and LinkedIn stay local. Protect credentials and session files. Live sends require authorization.
- On every MTProto retry, including `RANDOM_ID_DUPLICATE`, reuse the committed signed 64-bit `random_id`, bot, peer and approved payload.
- Show the demo, actual test output and limitations. Update evidence and AI usage honestly. Keep commits focused and leave the PR for human review.
