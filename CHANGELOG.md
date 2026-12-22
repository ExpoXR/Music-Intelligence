# Changelog

## [Unreleased]

- Added admin-managed links to mounted music subfolders, Browser shortcuts, and folder setup instructions for additional host drives.
- Added authenticated image previews in Browser, Player cover art and direct metadata editing, and admin-controlled real filename renaming through the guarded writer.
- Added direct MP3 metadata editing from Browser and a collapsible Same recording section.
- Added sidebar UI/API versions and monitored status dot with hover details.
- Added local model detection on AI page open, recommended default labeling, and admin model selection from provider-reported models.
- Updated in-app guide and README for current navigation, AI choices, quarantine, and status.
- Added folder Browser, a dedicated Duplicates tab, Unicode letter wheel, and local AI duplicate suggestions.
- Added admin-controlled recoverable song quarantine and restore with a writer-only storage mount.

- Added Library name-review filter, A–Z/number/symbol navigation, broader search,
  and authenticated in-app audio playback.

### Added — Phase 1: Application foundation
- Backend scaffold: FastAPI, env-driven config, SQLite (WAL) via SQLAlchemy.
- Authentication: bcrypt hashing, first-run admin bootstrap, bearer API tokens.
- Endpoints: `/health`, `/api/v1/system/status`, `/api/v1/auth/login`, `/api/v1/auth/me`.
- Frontend scaffold: Vite + React + TypeScript (strict) + Tailwind v4, live status view.
- Docker Compose deployment (api + frontend) with read-only music mount and healthcheck.
- Backend test suite (5 tests).

### Added — Phase 2: Music scanner
- Recursive MP3 scanner (Mutagen): audio properties, ID3 tags, artwork presence, SHA-256 checksum.
- Incremental scanning (size+mtime skip) and issue detection; symlink/traversal guard.
- Endpoints: scans (background thread), tracks (search/sort/paginate), library statistics, JSON/CSV reports.
- Frontend: Overview statistics and a searchable Library table with scan + login.
- Scanner test suite incl. a real ffmpeg-generated scan (10 tests total).

### Added — Phase 3: Identification engine (core)
- Music provider abstraction (common candidate format) and MusicBrainz client with normalization.
- Deterministic, evidence-based confidence scoring (plan §15); no LLM dependency.
- Identification pipeline (local analysis → database search → ranked candidates).
- Exact-duplicate detection by checksum; `GET /api/v1/duplicates`.
- `POST /api/v1/tracks/{id}/analyse` returning ranked candidates with evidence.
- Chromaprint/AcoustID fingerprinting wired and gated on `fpcalc` (added to the backend image).
- Identification test suite, offline/mocked (24 tests total).

### Added — Phase 4: AI integration (core)
- Provider-independent AI abstraction and an OpenAI-compatible provider (covers local + most cloud LLMs).
- Schema-validated structured output; routing modes with a strict no-silent-cloud-fallback guard.
- Privacy minimization before data leaves for a provider; token/cost usage recording.
- AI filename-interpretation helper (Stage 2) that proposes rather than invents.
- AI provider management endpoints and a frontend AI Providers tab; API keys never exposed.
- AI test suite, offline/mocked (41 tests total).

### Added — Phase 5: Metadata management (core)
- Persisted verified metadata proposals and review queue endpoints.
- Optional AI filename interpretation feeds verified MusicBrainz candidate search.
- Track detail, AI review and proposal review interfaces.
- Guarded MP3 writes with explicit enablement, stale-file protection, metadata backup, rollback and audio-payload integrity checks.
- Added guarded bulk application for all approved changes; MusicBrainz upstream failures no longer become API 500 errors.
- Added batch AI review with progress and optional high-confidence automatic application; connected API to existing local AI network and corrected nginx upstream resolution.
- Added paginated library browsing and a separate authenticated writer with an isolated writable music mount.
- Backend test suite now passes 45 tests; frontend strict production build passes.

### Added — Phase 6 (first slice): name consolidation & cover art
- Deterministic artist/album variant clustering (case/punctuation/article/feat-normalization,
  fuzzy similarity, token-prefix match) with full variant lists and canonical-name suggestions.
- Merge decisions create review proposals per affected MP3 — never direct file writes;
  dismiss and undo supported. Endpoints under `/api/v1/consolidation/{artist|album}`.
- Optional AI assist (`/ai-suggestions`) clusters only the names the deterministic pass
  could not resolve; schema-validated, names-only payload, user-reviewed.
- New analysis scope `force_all`: re-analyse every MP3 including already-approved versions.
- Cover art: per-track cache (extracted from MP3s on first view), Cover Art Archive fetch
  via MusicBrainz release search, image upload, and removal. Embedding into MP3s goes
  through the guarded writer (checksum-checked, audio-integrity verified) when writes are enabled.
- Frontend: "Merge names" tab (variant groups, canonical picker, AI assist, merge history),
  cover-art panel on track details (fetch/upload/remove), full candidate list after analysis,
  and a "Re-analyse everything" scope option.
- Test suite extended (`tests/test_consolidation_artwork.py`); 92 backend tests and the frontend build pass locally.

### Added — Phase 7/8 minimal slices
- Local Chromaprint duplicate scan with progress, checksum cache, and review-only results in Library.
- Opt-in recurring library scans controlled from Settings; startup and worker failures release stuck scan state.
- Scheduled scans do not analyse music or write metadata.
- Album merges now require artist context; cover endpoints require login, and guarded
  cover writes keep a persistent previous-art backup with rollback.
