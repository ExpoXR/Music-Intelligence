# Music Intelligence

Self-hosted music library search, playback, duplicate review, and careful metadata editing. The FastAPI backend and React frontend run with Docker Compose on Linux or TrueNAS SCALE. Music files remain read-only to the API; the isolated writer handles explicitly approved changes.

## What it does

- Scans folders recursively and indexes MP3 tags, filenames, and paths. Other audio formats are visible but MP3 is the supported metadata-write format.
- Searches Unicode names and metadata, flags suspicious names, plays indexed songs, and shows available cover art and folder images.
- Browses the real folder structure, with saved shortcuts for linked folders.
- Proposes metadata corrections for review using MusicBrainz and optional configured AI providers. AI does not write files.
- Finds matching recordings and byte-identical duplicates. An admin approves each exact duplicate removal, and one copy stays.
- Offers guarded MP3 tag edits, filename rename, cover updates, and recoverable quarantine when the administrator enables the relevant write controls.

See [CHANGELOG.md](CHANGELOG.md) for the implementation history.

## Current limitations

- MP3 is the supported format for reading and writing full metadata; other recognized audio formats are indexed with limited information.
- Playback downloads the full audio file before it starts, which can be slow for large files.
- Interrupted scans can be restarted, but jobs do not yet resume from the exact point of interruption.
- Removing a mounted folder does not automatically purge its previously indexed tracks. Check the mount before editing a stale record.
- File changes and database updates are separate operations. An interrupted write may need manual review before retrying.

## Requirements

- Docker Engine with Compose v2, or a TrueNAS SCALE Custom App that accepts a Compose file.
- A host folder containing your music and a separate writable app-data folder.
- Access to the configured external Docker network `ai-stack` used by this Compose stack. Create it with `docker network create ai-stack` if it does not exist. AI providers are optional.

## Install with Docker Compose

1. Clone the repository and copy `.env.example` to `.env`.
2. Set `APP_DATA_PATH` to an app-data directory, `MUSIC_LIBRARY_PATH` to your music folder, and `APP_PORT` to a free port. Use absolute host paths for production. Set `PUID`/`PGID` to an account that can read the music and write app-data. Keep `.env` private; it is git-ignored.
3. Set `ADMIN_PASSWORD` to a strong password. If left blank, the generated first-start password appears in the API log.
4. Start the app:

```bash
cp .env.example .env
# Edit .env before starting.
docker compose up --build -d
```

Open `http://<server>:<APP_PORT>`, log in, then start a scan from Music Library. A scan indexes files; it does not analyse songs or write tags. The default library mount is read-only in the API. Metadata writing and song removal remain disabled by default.

For TrueNAS, use the same host paths and user/group IDs in the Custom App configuration. The writer profile is optional for browsing and scanning. File edits, rename, and quarantine require the writer service, a shared `WRITER_TOKEN`, and the corresponding admin setting or deployment flag. Keep the quarantine folder in app-data, outside all scanned music mounts.

## Add music folders and other local drives

**Folders already inside `MUSIC_LIBRARY_PATH`:** Open **Settings → Linked music folders**, browse to a folder, and choose **Link this folder**. It appears as a shortcut in Browser. Run a library scan to index new songs. The scanner already includes every mounted subfolder of the music root, even before you save a shortcut.

**A separate host drive or directory:** Docker must mount it into both containers before it appears in Settings. First, create an empty `Drive2` directory inside the host folder set as `MUSIC_LIBRARY_PATH`. Docker needs that existing mount target because the API's main music mount is read-only. Put `SECOND_MUSIC_PATH=/absolute/host/path` in your private `.env`. Create `compose.music.yml` locally with one entry per additional host folder. Replace `Drive2` with your empty target folder name:

```yaml
services:
  api:
    volumes:
      - type: bind
        source: ${SECOND_MUSIC_PATH}
        target: /music/Drive2
        read_only: true
        bind:
          create_host_path: false
  writer:
    volumes:
      - type: bind
        source: ${SECOND_MUSIC_PATH}
        target: /music/Drive2
        bind:
          create_host_path: false
```

The target directory must exist and be empty inside the main music folder; a nonempty directory would be hidden while the second drive is mounted. The source must already exist and be readable by the API user. If using the writer, its user must have the intended write permission on that source. Review the rendered configuration before starting:

```bash
docker compose --profile writer -f docker-compose.yml -f compose.music.yml config
docker compose --profile writer -f docker-compose.yml -f compose.music.yml up --build -d
```

Omit `--profile writer` if you only browse and scan; editing files on the additional drive requires that profile, a configured writer token, and the relevant write controls. After restart, select **Drive2** in Settings and run a scan. Repeat the two bind entries with a different target for each additional drive. Settings can save and remove folder shortcuts, but a web browser cannot grant a container access to an arbitrary host path. Removing a shortcut does not unmount a drive or delete songs; remove the bind entries and restart to detach a drive. Previously indexed records may remain until library cleanup is implemented; check the mount before editing a stale record.

## Local development

```bash
cd backend
uv run uvicorn app.main:app --reload
uv run pytest
```

```bash
cd frontend
npm install
VITE_API_TARGET=http://localhost:8000 npm run dev
npm run build
```

The API's interactive documentation is at `http://localhost:8000/docs` in local development.

## Safety and privacy

The API has a read-only music mount. The writer has a separate network and performs guarded, deterministic file changes after admin actions. Removed files go to a recoverable quarantine under app-data. AI providers never receive shell or filesystem access. Cloud AI requires separate configuration; review provider settings before enabling it. MusicBrainz and optional AcoustID lookups contact their respective services when used. See [SECURITY.md](SECURITY.md) for security guidance.

Do not commit `.env`, app-data, databases, music, API keys, or backup files. The repository's `.gitignore` excludes the default locations, but review `git status` before publishing.

## License

The application source is licensed under the [MIT License](LICENSE). Bundled fonts retain their separate [SIL Open Font License 1.1 terms](frontend/public/fonts/LICENSE.md).

## Project layout

- `backend/` — FastAPI, SQLAlchemy, SQLite, scanner, metadata review, and isolated writer.
- `frontend/` — React, TypeScript, Vite, and Tailwind.
- `docker/` and `docker-compose.yml` — container builds and deployment.
- `CHANGELOG.md` — implementation history and notable changes.
