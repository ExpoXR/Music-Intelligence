"""Cover art endpoints: view, upload, fetch from Cover Art Archive, remove."""

from __future__ import annotations

import logging
import base64
import threading

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import artwork
from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.metadata import file_checksum, safe_path
from app.models import ArtworkBackup, Track, TrackArtwork
from app.proposals import discard_unapplied
from app.scanner import refresh_track

router = APIRouter(prefix="/api/v1/tracks", tags=["artwork"])
log = logging.getLogger("music_intelligence.artwork")
_write_lock = threading.Lock()

_MEDIA_TYPES = {"image/jpeg": "image/jpeg", "image/png": "image/png", "image/gif": "image/gif"}


def _track(db: Session, track_id: int) -> Track:
    track = db.get(Track, track_id)
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    return track


def _guard_file(track: Track) -> None:
    """File-level guards shared by artwork writes (plan §19: MP3-only, contained)."""
    if track.extension != ".mp3":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only MP3 artwork writing is supported")
    try:
        path = safe_path(track.relative_path)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    if not path.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Track file not found")


def _payload(row: TrackArtwork | None, can_rollback: bool = False) -> dict:
    if row is None:
        return {"has_artwork": False, "source": None, "mime_type": None,
                "can_rollback": can_rollback}
    return {"has_artwork": True, "source": row.source, "mime_type": row.mime_type,
            "updated_at": row.updated_at, "can_rollback": can_rollback}


def _rollback_available(db: Session, track: Track) -> bool:
    backup = db.get(ArtworkBackup, track.id)
    return bool(backup and backup.applied_checksum and backup.applied_checksum == track.checksum)


@router.get("/{track_id}/artwork/status")
def get_artwork_status(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    track = _track(db, track_id)
    return _payload(artwork.get_artwork(db, track.id), _rollback_available(db, track))


@router.get("/{track_id}/artwork")
def get_track_artwork(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> Response:
    track = _track(db, track_id)
    row = artwork.get_artwork(db, track.id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No artwork for this track")
    media = _MEDIA_TYPES.get(row.mime_type, "application/octet-stream")
    try:
        data = artwork.artwork_bytes(row)
    except ValueError as exc:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, str(exc)) from exc
    return Response(content=data, media_type=media,
                    headers={"Cache-Control": "private, max-age=60"})


@router.post("/{track_id}/artwork/upload")
async def upload_artwork(track_id: int, _user: CurrentUser, db: Session = Depends(get_db),
                         file: UploadFile = File(...)) -> dict:
    """Upload a cover image: cached for display; embedded in the file when writes are enabled."""
    track = _track(db, track_id)
    data = await file.read(artwork.MAX_UPLOAD_BYTES + 1)
    try:
        mime = artwork.validate_upload(data)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    embedded = _embed_if_enabled(db, track, data, mime)
    artwork.set_artwork(db, track, data, mime, "upload")
    return {**_payload(db.get(TrackArtwork, track.id), _rollback_available(db, track)),
            "embedded_in_file": embedded}


@router.get("/{track_id}/artwork/covers")
async def cover_candidates(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """MusicBrainz release search turned into Cover Art Archive candidates."""
    track = _track(db, track_id)
    try:
        candidates = await artwork.search_cover_candidates(track)
    except Exception as exc:  # noqa: BLE001 - provider degrade like other searches
        log.warning("Cover search failed for track %s: %s", track_id, type(exc).__name__)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "MusicBrainz search unavailable") from exc
    return {"track_id": track_id, "candidates": [
        {"release_group_id": c.release_group_id, "title": c.title, "artist": c.artist,
         "thumb_url": c.thumb_url, "front_url": c.front_url} for c in candidates
    ]}


@router.post("/{track_id}/artwork/fetch")
async def fetch_cover(track_id: int, _user: CurrentUser, db: Session = Depends(get_db),
                      front_url: str = "") -> dict:
    """Download a CAA cover and cache it (embedded when writes are enabled)."""
    track = _track(db, track_id)
    if not artwork.valid_caa_url(front_url):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Only Cover Art Archive URLs are allowed")
    try:
        data = await artwork.fetch_caa_image(front_url)
        mime = artwork.sniff_mime(data) or "image/jpeg"
    except ValueError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    embedded = _embed_if_enabled(db, track, data, mime)
    artwork.set_artwork(db, track, data, mime, "caa")
    return {**_payload(db.get(TrackArtwork, track.id), _rollback_available(db, track)),
            "embedded_in_file": embedded}


@router.delete("/{track_id}/artwork", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
def remove_artwork(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> Response:
    """Drop the cached cover and remove embedded artwork when writes are enabled."""
    track = _track(db, track_id)
    settings = get_settings()
    if settings.metadata_write_enabled:
        _guarded_artwork_write(db, track, {"remove_artwork": True})
    elif track.has_artwork:
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable metadata writes to remove embedded artwork")
    artwork.clear_artwork(db, track)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{track_id}/artwork/rollback")
def rollback_artwork(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """Restore the previous embedded APIC frames after a guarded cover edit."""
    track = _track(db, track_id)
    if not get_settings().metadata_write_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Enable metadata writes to restore embedded artwork")
    with _write_lock:
        backup = db.get(ArtworkBackup, track.id)
        if backup is None or not _rollback_available(db, track):
            raise HTTPException(status.HTTP_409_CONFLICT, "No current artwork backup")
        _guard_file(track)
        path = safe_path(track.relative_path)
        if file_checksum(path) != backup.applied_checksum:
            raise HTTPException(status.HTTP_409_CONFLICT, "Track changed since artwork write")
        try:
            _writer_write(track, {"restore_artwork": backup.frames}, path.stat().st_size,
                          backup.applied_checksum)
        except ValueError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        refresh_track(track, path)
        discard_unapplied(db, track.id)
        db.delete(backup)
        db.commit()
        artwork.clear_artwork(db, track)
        return _payload(artwork.get_artwork(db, track.id))


def _embed_if_enabled(db: Session, track: Track, data: bytes, mime: str) -> bool:
    """Embed if enabled; a writer failure must leave the display cache unchanged."""
    settings = get_settings()
    if not settings.metadata_write_enabled:
        return False
    _guarded_artwork_write(db, track, {"artwork_base64": base64.b64encode(data).decode("ascii"),
                                       "artwork_mime": mime})
    return True


def _guarded_artwork_write(db: Session, track: Track, values: dict) -> None:
    settings = get_settings()
    if not (settings.writer_url and settings.writer_token):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Artwork writer is unavailable")
    with _write_lock:
        _guard_file(track)
        path = safe_path(track.relative_path)
        if refresh_track(track, path):
            discard_unapplied(db, track.id)
            db.commit()
        size, checksum = path.stat().st_size, file_checksum(path)
        try:
            frames = artwork.capture_embedded_frames(path)
        except (OSError, ValueError) as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        backup = db.get(ArtworkBackup, track.id)
        prior = (backup.frames, backup.original_checksum, backup.applied_checksum) if backup else None
        if backup is None:
            backup = ArtworkBackup(track_id=track.id, frames=frames, original_checksum=checksum)
            db.add(backup)
        else:
            backup.frames = frames
            backup.original_checksum = checksum
            backup.applied_checksum = None
        db.commit()  # Persist recovery material before the writer touches the file.
        try:
            _writer_write(track, values, size, checksum)
        except ValueError as exc:
            if prior is None:
                db.delete(backup)
            else:
                backup.frames, backup.original_checksum, backup.applied_checksum = prior
            db.commit()
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        refresh_track(track, path)
        discard_unapplied(db, track.id)
        backup.applied_checksum = track.checksum
        db.commit()


def _writer_write(track: Track, values: dict, size: int, checksum: str) -> None:
    import httpx

    settings = get_settings()
    try:
        with httpx.Client(timeout=120) as client:
            resp = client.post(
                f"{settings.writer_url.rstrip('/')}/write",
                headers={"Authorization": f"Bearer {settings.writer_token}"},
                json={"relative_path": track.relative_path, "values": values,
                      "original_size": size, "original_checksum": checksum},
            )
            resp.raise_for_status()
    except httpx.HTTPError as exc:
        raise ValueError(f"Writer request failed: {exc}") from exc
