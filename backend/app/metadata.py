"""Safe, deterministic MP3 metadata proposal and write helpers."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import httpx
from datetime import datetime, timezone
from pathlib import Path

from mutagen.easyid3 import EasyID3
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import MetadataBackup, MetadataProposal, Track
from app.proposals import discard_unapplied
from app.review_state import record_apply, record_rollback
from app.scanner import detect_issues, extract_mp3

FIELDS = ("title", "artist", "album", "album_artist", "genre", "track_number", "year")


class StaleProposalError(ValueError):
    """Proposal no longer describes current file bytes."""
EASY_ID3_FIELDS = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "album_artist": "albumartist",
    "genre": "genre",
    "track_number": "tracknumber",
    "year": "date",
}


def file_checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def audio_checksum(path: Path) -> str:
    """Hash MP3 payload while excluding ID3 headers, preserving audio integrity check."""
    data = path.read_bytes()
    start = 0
    if data.startswith(b"ID3") and len(data) >= 10:
        size = 0
        for byte in data[6:10]:
            size = (size << 7) | (byte & 0x7F)
        start = 10 + size + (10 if data[5] & 0x10 else 0)
    end = len(data) - 128 if data[-128:-125] == b"TAG" else len(data)
    return hashlib.sha256(data[start:end]).hexdigest()


def safe_path(relative_path: str) -> Path:
    root = get_settings().music_library_path
    if root is None:
        raise ValueError("Music library is not configured")
    root_path = Path(root).resolve()
    target = (root_path / relative_path).resolve()
    target.relative_to(root_path)
    return target


def validate_filename(filename: str, extension: str) -> None:
    """Keep a rename inside its current folder and preserve the audio format."""
    if (not filename or filename != filename.strip() or filename.startswith(".")
            or any(char in filename for char in ("/", "\\", "\x00"))
            or any(ord(char) < 32 for char in filename)
            or len(filename.encode("utf-8")) > 255
            or Path(filename).suffix.lower() != extension.lower()
            or not Path(filename).stem.strip()):
        raise ValueError("Invalid filename or audio extension")


def original_values(track: Track) -> dict:
    return {field: getattr(track, field) for field in FIELDS}


def apply_tags(path: Path, values: dict) -> None:
    if path.suffix.lower() != ".mp3":
        raise ValueError("Only MP3 metadata writing is supported")
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copy2(path, temporary)
        try:
            tags = EasyID3(str(temporary))
        except Exception:  # noqa: BLE001 - an untagged MP3 needs a new ID3 container
            tags = EasyID3()
        for field, tag in EASY_ID3_FIELDS.items():
            if field not in values:
                continue
            value = values.get(field)
            if value is None or value == "":
                if value is None and tag in tags:
                    del tags[tag]
            else:
                tags[tag] = [str(value)]
        tags.save(str(temporary))
        extract_mp3(temporary)
        if audio_checksum(path) != audio_checksum(temporary):
            raise ValueError("Audio integrity check failed")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def apply_proposal(db: Session, proposal: MetadataProposal, track: Track) -> None:
    if not get_settings().metadata_write_enabled:
        raise ValueError("Metadata writes are disabled")
    path = safe_path(track.relative_path)
    if not path.is_file():
        raise ValueError("Track file not found")
    if path.suffix.lower() != ".mp3" or track.extension != ".mp3":
        raise ValueError("Only MP3 metadata writing is supported")
    if path.stat().st_size != proposal.original_size or file_checksum(path) != proposal.original_checksum:
        raise StaleProposalError("Track changed since analysis")
    if proposal.status != "approved":
        raise ValueError("Proposal must be approved")

    backup = db.query(MetadataBackup).filter(MetadataBackup.proposal_id == proposal.id).one_or_none()
    if backup is None:
        backup = MetadataBackup(proposal_id=proposal.id, values=original_values(track))
        db.add(backup)
        db.commit()
    _writer_write(track.relative_path, proposal.proposed, proposal.original_size, proposal.original_checksum)
    meta = extract_mp3(path)
    for field in FIELDS:
        setattr(track, field, getattr(meta, field))
    track.has_artwork = meta.has_artwork
    track.issues = detect_issues(track.filename, meta)
    track.size = path.stat().st_size
    track.mtime = path.stat().st_mtime
    track.checksum = file_checksum(path)
    proposal.status = "applied"
    proposal.applied_at = metadata_now()
    proposal.error = None
    record_apply(db, track)
    discard_unapplied(db, track.id, except_id=proposal.id)
    db.commit()


def _writer_write(relative_path: str, values: dict, original_size: int, original_checksum: str) -> None:
    settings = get_settings()
    if not settings.writer_url or not settings.writer_token:
        raise ValueError("Metadata writer is not configured")
    try:
        with httpx.Client(timeout=120) as client:
            response = client.post(
                f"{settings.writer_url.rstrip('/')}/write",
                headers={"Authorization": f"Bearer {settings.writer_token}"},
                json={"relative_path": relative_path, "values": values,
                      "original_size": original_size,
                      "original_checksum": original_checksum},
            )
            response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(f"Writer request failed: {exc}") from exc


def rollback_proposal(db: Session, proposal: MetadataProposal, track: Track) -> None:
    if not get_settings().metadata_write_enabled:
        raise ValueError("Metadata writes are disabled")
    backup = db.query(MetadataBackup).filter(MetadataBackup.proposal_id == proposal.id).one_or_none()
    if backup is None:
        raise ValueError("Metadata backup not found")
    path = safe_path(track.relative_path)
    if not path.is_file():
        raise ValueError("Track file not found")
    _writer_write(track.relative_path, backup.values, path.stat().st_size, file_checksum(path))
    meta = extract_mp3(path)
    for field in FIELDS:
        setattr(track, field, getattr(meta, field))
    track.issues = detect_issues(track.filename, meta)
    track.size = path.stat().st_size
    track.mtime = path.stat().st_mtime
    track.checksum = file_checksum(path)
    proposal.status = "rolled_back"
    record_rollback(db, track)
    discard_unapplied(db, track.id)
    db.commit()


def metadata_now() -> datetime:
    return datetime.now(timezone.utc)


def proposal_payload(proposal: MetadataProposal, track: Track) -> dict:
    return {
        "id": proposal.id,
        "track_id": track.id,
        "status": proposal.status,
        "source": proposal.source,
        "confidence": proposal.confidence,
        "proposed": proposal.proposed,
        "evidence": proposal.evidence,
        "error": proposal.error,
        "created_at": proposal.created_at,
        "applied_at": proposal.applied_at,
        "track": {
            "filename": track.filename,
            "title": track.title,
            "artist": track.artist,
            "album": track.album,
            "relative_path": track.relative_path,
        },
    }


def candidate_values(candidate: dict) -> dict:
    return {field: candidate[field] for field in ("title", "artist", "album", "year", "track_number") if candidate.get(field) is not None}
