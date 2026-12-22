# AGENTS.md

Working rules for anyone building on this repo. Implementation history is in `CHANGELOG.md`.

## Build order
Work incrementally. Don't start a later phase before the current one's tests are green. Record notable changes in `CHANGELOG.md`.

## Hard rules
- No hardcoded paths, credentials, or model names — everything via env / config.
- Python: type hints everywhere. TypeScript: strict mode.
- Pin compatible dependency versions.
- Validate every AI response against a schema; never trust AI-generated factual metadata without verification.
- Treat filenames, file metadata, AI responses and external DB responses as untrusted.
- The LLM never gets shell/filesystem access or the ability to modify music files. Only deterministic code writes files.
- Non-destructive by default: `METADATA_WRITE_ENABLED` and `AUTO_APPLY_ENABLED` default false; library mounted read-only.
- Don't simulate functionality or claim tests pass without running them.

## Dev commands
Backend:  `cd backend && uv run pytest`   •   run: `uv run uvicorn app.main:app --reload`
Frontend: `cd frontend && npm install && npm run dev`  (proxies /api to :8000)
Stack:    `cp .env.example .env && docker compose up --build`

## Laziness policy (ponytail)
Smallest change that works, in the right place. Deferred work is marked with `ponytail:` comments naming the ceiling and upgrade path, and documented with the related change in `CHANGELOG.md`.
