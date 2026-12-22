"""User-started local fingerprint scan and review-only duplicate results."""

from __future__ import annotations

import threading
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audio_intelligence import duplicate_groups, run_audio_scan
from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.fingerprinting import fingerprint_available
from app.models import AudioFingerprintRun, Track

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])
_lock = threading.Lock()


class AudioRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    total: int
    processed: int
    skipped: int
    failed: int


def _worker(run_id: int) -> None:
    try:
        run_audio_scan(run_id)
    finally:
        _lock.release()


@router.post("/scans", response_model=AudioRunOut, status_code=status.HTTP_201_CREATED)
def start_audio_scan(_user: CurrentUser, db: Session = Depends(get_db)) -> AudioFingerprintRun:
    if not fingerprint_available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "fpcalc is unavailable")
    root = get_settings().music_library_path
    if root is None or not Path(root).is_dir():
        raise HTTPException(status.HTTP_409_CONFLICT, "Music library is unavailable")
    if not db.scalar(select(Track.id).where(Track.extension == ".mp3").limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Scan the library first")
    if db.scalar(select(AudioFingerprintRun.id).where(AudioFingerprintRun.status == "running").limit(1)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Audio scan already running")
    if not _lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "Audio scan already running")
    try:
        run = AudioFingerprintRun()
        db.add(run)
        db.commit()
        db.refresh(run)
        threading.Thread(target=_worker, args=(run.id,), daemon=True).start()
        return run
    except Exception:
        _lock.release()
        raise


@router.get("/scans/latest", response_model=AudioRunOut | None)
def latest_audio_scan(db: Session = Depends(get_db)) -> AudioFingerprintRun | None:
    return db.scalar(select(AudioFingerprintRun).order_by(AudioFingerprintRun.id.desc()).limit(1))


@router.get("/duplicates")
def audio_duplicates(db: Session = Depends(get_db)) -> dict:
    groups = duplicate_groups(db)
    return {"count": len(groups), "groups": groups}
