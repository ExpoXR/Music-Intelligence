"""Recursive library scanner (plan §8).

MP3 is the only fully parsed format for now; the extension sets below are the
extension point for the other formats. Pure helpers (`detect_issues`,
`extract_mp3`) are unit-testable without a database.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from mutagen import File as MutagenFile
from mutagen.id3 import ID3
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import ScanRun, Track
from app.proposals import discard_unapplied
from app.review_state import record_first_seen

log = logging.getLogger("music_intelligence.scanner")

SUPPORTED_EXTENSIONS = {".mp3"}
# Known audio we recognise but don't parse yet — recorded with an issue so the
# user can see what's pending (plan §8: extensible architecture).
KNOWN_AUDIO_EXTENSIONS = {
    ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wav", ".aiff", ".wma", ".alac",
}

_GENERIC_NAME = re.compile(r"^(track[\s_-]*\d+|audio[\s_-]*\d+|unknown|\d+|untitled)$", re.IGNORECASE)


def generic_filename(filename: str) -> bool:
    return bool(_GENERIC_NAME.match(Path(filename).stem.strip()))


@dataclass
class TrackMeta:
    duration: float | None = None
    bitrate: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    codec: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    genre: str | None = None
    track_number: int | None = None
    year: int | None = None
    has_artwork: bool = False
    issues: list[str] = field(default_factory=list)


def _first(value) -> str | None:  # noqa: ANN001
    if not value:
        return None
    v = value[0] if isinstance(value, list) else value
    v = str(v).strip()
    return v or None


def _to_int(value: str | None) -> int | None:
    if not value:
        return None
    m = re.search(r"\d+", value)
    return int(m.group()) if m else None


def extract_mp3(path: Path) -> TrackMeta:
    """Read audio properties and ID3 tags from an MP3. Never raises on bad tags."""
    m = TrackMeta(codec="mp3")
    audio = MutagenFile(str(path), easy=True)
    if audio is not None and audio.info is not None:
        info = audio.info
        m.duration = getattr(info, "length", None)
        m.bitrate = getattr(info, "bitrate", None)
        m.sample_rate = getattr(info, "sample_rate", None)
        m.channels = getattr(info, "channels", None)
    tags = dict(audio.tags) if (audio is not None and audio.tags) else {}
    m.title = _first(tags.get("title"))
    m.artist = _first(tags.get("artist"))
    m.album = _first(tags.get("album"))
    m.album_artist = _first(tags.get("albumartist"))
    m.genre = _first(tags.get("genre"))
    m.track_number = _to_int(_first(tags.get("tracknumber")))
    m.year = _to_int(_first(tags.get("date")) or _first(tags.get("originaldate")))
    # Artwork lives in APIC frames, hidden by easy mode.
    try:
        m.has_artwork = bool(ID3(str(path)).getall("APIC"))
    except Exception:  # noqa: BLE001 - never fail a scan on an artwork read (incl. ID3NoHeaderError)
        m.has_artwork = False
    return m


def detect_issues(filename: str, meta: TrackMeta) -> list[str]:
    """Flag the obvious metadata problems (plan §8, lazy subset)."""
    issues: list[str] = []
    if not meta.title:
        issues.append("missing_title")
    if not meta.artist:
        issues.append("missing_artist")
    if not meta.album:
        issues.append("missing_album")
    if not meta.has_artwork:
        issues.append("missing_artwork")
    if generic_filename(filename):
        issues.append("generic_filename")
    return issues


def _iter_audio_files(root: Path):
    """Yield (path, relative_path) for audio files under root, no symlink escapes."""
    root = root.resolve()
    # ponytail: full os.walk every scan; incremental skip (below) keeps the cost
    # in parsing, not walking. Switch to a watch/index if walks get expensive.
    for dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
        for name in filenames:
            ext = os.path.splitext(name)[1].lower()
            if ext not in SUPPORTED_EXTENSIONS and ext not in KNOWN_AUDIO_EXTENSIONS:
                continue
            p = Path(dirpath) / name
            try:
                real = p.resolve()
                real.relative_to(root)  # raises if symlink points outside the library
            except (ValueError, OSError):
                log.warning("Skipping path outside library root: %s", p)
                continue
            yield p, p.relative_to(root)


def _checksum(path: Path) -> str:
    h = hashlib.sha256()
    # ponytail: hashes the whole file; switch to sampled/partial hashing if this
    # dominates scan time on large libraries.
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def refresh_track(track: Track, path: Path) -> bool:
    """Refresh indexed tags and checksum; return whether file content changed."""
    stat = path.stat()
    checksum = _checksum(path)
    changed = track.size != stat.st_size or track.checksum != checksum
    if changed:
        meta = extract_mp3(path) if path.suffix.lower() in SUPPORTED_EXTENSIONS else TrackMeta(issues=["unsupported_format"])
        if path.suffix.lower() in SUPPORTED_EXTENSIONS:
            meta.issues = detect_issues(path.name, meta)
        for attr in (
            "duration", "bitrate", "sample_rate", "channels", "codec", "title", "artist",
            "album", "album_artist", "genre", "track_number", "year", "has_artwork", "issues",
        ):
            setattr(track, attr, getattr(meta, attr))
        track.scanned_at = datetime.now(timezone.utc)
    track.size = stat.st_size
    track.mtime = stat.st_mtime
    track.checksum = checksum
    return changed


def run_scan(scan_id: int) -> None:
    """Execute a scan. Owns its own DB session (runs in a background thread)."""
    settings = get_settings()
    db = SessionLocal()
    try:
        run = db.get(ScanRun, scan_id)
        if run is None:
            return
        root = settings.music_library_path
        if root is None or not Path(root).is_dir():
            run.status = "failed"
            run.message = "MUSIC_LIBRARY_PATH is not set or not a directory"
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
            return

        root = Path(root)
        existing = {t.relative_path: t for t in db.scalars(select(Track)).all()}

        for path, rel in _iter_audio_files(root):
            rel_str = str(rel)
            try:
                st = path.stat()
                prior = existing.get(rel_str)
                if prior and prior.size == st.st_size and prior.mtime == st.st_mtime:
                    run.files_skipped += 1
                else:
                    ext = path.suffix.lower()
                    track = prior or Track(relative_path=rel_str)
                    track.filename = path.name
                    track.parent_dir = str(rel.parent)
                    track.extension = ext
                    changed = refresh_track(track, path)
                    if prior:
                        if changed:
                            discard_unapplied(db, track.id)
                        run.files_updated += 1
                    else:
                        db.add(track)
                        db.flush()
                        record_first_seen(db, track, scan_id)
                        existing[rel_str] = track
                        run.files_new += 1
                run.files_seen += 1
                db.commit()
            except Exception as exc:  # noqa: BLE001 - one bad file must not kill the scan
                db.rollback()
                run.errors += 1
                run.files_seen += 1
                db.commit()
                log.exception("Failed to scan %s: %s", path, exc)

        run.status = "completed"
        run.finished_at = datetime.now(timezone.utc)
        db.commit()
    except Exception as exc:  # noqa: BLE001 - a failed worker must release the running state
        db.rollback()
        run = db.get(ScanRun, scan_id)
        if run is not None:
            run.status = "failed"
            run.message = type(exc).__name__
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
        log.exception("Library scan failed")
    finally:
        db.close()
