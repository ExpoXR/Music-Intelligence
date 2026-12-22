"""Admin-controlled, recoverable file quarantine."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.duplicate import suggest_keeper
from app.ai.registry import build_provider, handles
from app.ai.routing import AIMode, build_fallback_chain
from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.metadata import file_checksum, safe_path
from app.models import AIProvider, QuarantineEntry, Setting, Track

router = APIRouter(prefix="/api/v1/quarantine", tags=["quarantine"])
SONG_DELETION = "song_deletion_enabled"
AI_DUPLICATES = "ai_duplicate_suggestions_enabled"


class QuarantineSettings(BaseModel):
    song_deletion_enabled: bool = False
    ai_duplicate_suggestions_enabled: bool = False


class QuarantineRequest(BaseModel):
    reason: str
    keep_track_id: int | None = None


def _admin(user: CurrentUser) -> None:
    if user.role != "admin":
        raise HTTPException(403, "Admin approval required")


def _enabled(db: Session, key: str) -> bool:
    row = db.get(Setting, key)
    return row is not None and row.value == "true"


def _settings(db: Session) -> QuarantineSettings:
    return QuarantineSettings(song_deletion_enabled=_enabled(db, SONG_DELETION),
                              ai_duplicate_suggestions_enabled=_enabled(db, AI_DUPLICATES))


def _writer_call(route: str, body: dict[str, str | int]) -> httpx.Response:
    settings = get_settings()
    if not settings.writer_url or not settings.writer_token:
        raise HTTPException(503, "Writer is unavailable")
    try:
        return httpx.post(f"{settings.writer_url.rstrip('/')}{route}", json=body,
                          headers={"Authorization": f"Bearer {settings.writer_token}"}, timeout=120)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Writer is unavailable") from exc


def _body(entry: QuarantineEntry) -> dict[str, str | int]:
    return {"key": entry.key, "relative_path": entry.relative_path,
            "original_size": entry.original_size, "original_checksum": entry.original_checksum}


@router.post("/duplicates/{checksum}/suggestion")
async def suggest_duplicate_keeper(checksum: str, user: CurrentUser,
                                   db: Session = Depends(get_db)) -> dict:
    _admin(user)
    if not _enabled(db, AI_DUPLICATES):
        raise HTTPException(409, "AI duplicate suggestions are disabled")
    if len(checksum) != 64 or any(character not in "0123456789abcdef" for character in checksum):
        raise HTTPException(422, "Invalid checksum")
    tracks = list(db.scalars(select(Track).where(Track.checksum == checksum,
                         ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())).all())
    if len(tracks) < 2:
        raise HTTPException(404, "Exact duplicate group not found")
    rows = db.scalars(select(AIProvider).where(AIProvider.enabled.is_(True))).all()
    chain = build_fallback_chain(handles(rows), AIMode.LOCAL_ONLY, False)
    by_id = {row.id: row for row in rows}
    for selected in chain:
        try:
            suggestion = await suggest_keeper(tracks, build_provider(by_id[selected.id]))
            return {"keep_track_id": suggestion.keep_track_id, "reason": suggestion.reason,
                    "provider": selected.name}
        except Exception:  # noqa: BLE001 - attempt next configured provider
            continue
    raise HTTPException(503, "No AI provider could suggest a copy")


@router.get("/settings", response_model=QuarantineSettings)
def get_quarantine_settings(user: CurrentUser, db: Session = Depends(get_db)) -> QuarantineSettings:
    _admin(user)
    return _settings(db)


@router.put("/settings", response_model=QuarantineSettings)
def put_quarantine_settings(body: QuarantineSettings, user: CurrentUser,
                            db: Session = Depends(get_db)) -> QuarantineSettings:
    _admin(user)
    for key, value in ((SONG_DELETION, body.song_deletion_enabled),
                       (AI_DUPLICATES, body.ai_duplicate_suggestions_enabled)):
        db.merge(Setting(key=key, value="true" if value else "false"))
    db.commit()
    return _settings(db)


@router.get("")
def list_quarantine(user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _admin(user)
    rows = db.scalars(select(QuarantineEntry).where(QuarantineEntry.active_track_id.isnot(None))
                      .order_by(QuarantineEntry.created_at.desc())).all()
    return {"items": [{"key": row.key, "track_id": row.track_id, "relative_path": row.relative_path,
                       "reason": row.reason, "status": row.status} for row in rows]}


@router.post("/{key}/retry")
def retry_quarantine(key: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _admin(user)
    entry = db.get(QuarantineEntry, key)
    if entry is None or entry.active_track_id is None or entry.status != "pending":
        raise HTTPException(404, "Pending quarantine not found")
    result = _writer_call("/quarantine", _body(entry))
    if result.status_code != 200:
        raise HTTPException(409, "File could not be quarantined")
    entry.status = "quarantined"
    db.commit()
    return {"key": key, "status": entry.status}


@router.post("/tracks/{track_id}")
def quarantine_track(track_id: int, body: QuarantineRequest, user: CurrentUser,
                     db: Session = Depends(get_db)) -> dict:
    _admin(user)
    if not _enabled(db, SONG_DELETION):
        raise HTTPException(409, "Song deletion is disabled")
    if body.reason not in {"duplicate", "manual"}:
        raise HTTPException(422, "Invalid reason")
    track = db.get(Track, track_id)
    if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)):
        raise HTTPException(404, "Track not found")
    if body.reason == "duplicate":
        keeper = db.get(Track, body.keep_track_id) if body.keep_track_id is not None else None
        if (keeper is None or keeper.id == track.id or not track.checksum or keeper.checksum != track.checksum
                or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == keeper.id))):
            raise HTTPException(409, "An active exact copy must be kept")
        try:
            keeper_path = safe_path(keeper.relative_path)
            if not keeper_path.is_file() or file_checksum(keeper_path) != keeper.checksum:
                raise ValueError("Kept copy is missing or changed")
        except (OSError, ValueError) as exc:
            raise HTTPException(409, str(exc)) from exc
    try:
        path = safe_path(track.relative_path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("Track file not found")
        size = path.stat().st_size
        checksum = file_checksum(path)
        if body.reason == "duplicate" and checksum != track.checksum:
            raise ValueError("Track changed since scan")
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    entry = QuarantineEntry(key=uuid4().hex, track_id=track.id, active_track_id=track.id,
                            relative_path=track.relative_path, original_size=size, original_checksum=checksum,
                            reason=body.reason, approved_by=user.id, status="pending")
    db.add(entry)
    db.commit()
    try:
        result = _writer_call("/quarantine", _body(entry))
    except HTTPException:
        # A timeout can occur after the writer moved the file. Keep the durable
        # pending entry so an admin can retry and restore the verified copy.
        raise
    if result.status_code != 200:
        raise HTTPException(409, "File could not be quarantined")
    entry.status = "quarantined"
    db.commit()
    return {"key": entry.key, "status": entry.status}


@router.post("/{key}/restore")
def restore_track(key: str, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    _admin(user)
    entry = db.get(QuarantineEntry, key)
    if entry is None or entry.active_track_id is None or entry.status != "quarantined":
        raise HTTPException(404, "Quarantined file not found")
    result = _writer_call("/restore", _body(entry))
    if result.status_code != 200:
        raise HTTPException(409, "File could not be restored")
    entry.active_track_id = None
    entry.status = "restored"
    entry.restored_at = datetime.now(timezone.utc)
    db.commit()
    return {"key": key, "status": entry.status}
