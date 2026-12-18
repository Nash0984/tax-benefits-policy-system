# Project rules for coding agents

Tax and Benefits Policy Navigator. Python 3.12, FastAPI, PostgreSQL. See `README.md` for layout, run and test steps.

Checks before a commit: `ruff check src tests`, `mypy --strict src`, `pytest`.

Standing rules from the owner, each explained in `docs/agent-memory/` (index: `docs/agent-memory/MEMORY.md`):

- Keep the app runnable on any host. No host-specific runtime dependencies.
- Persist policy, partner and staff case data in PostgreSQL. No in-process state.
- Keep every document-intelligence path. OCR and extraction inform the deterministic rule engine and never replace it.
- Make UI changes in the real app, with USWDS 3. No mockups unless asked.
- Create production resources only. No preview leftovers.
- Refactor oversized files when you meet them.
- Never commit secrets, real household data or forged auth fixtures.
