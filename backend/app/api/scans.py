"""Scan endpoints (plan §22). Writes require auth; a scan runs in a background thread."""

from __future__ import annotations

import threading

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import CurrentUser
from app.models import ScanRun
from app.scanner import run_scan

router = APIRouter(prefix="/api/v1/scans", tags=["scans"])
_scan_lock = threading.Lock()


class ScanOut(BaseModel):
    id: int
    status: str
    files_seen: int
    files_new: int
    files_updated: int
    files_skipped: int
    errors: int
    message: str | None

    model_config = {"from_attributes": True}


@router.post("", response_model=ScanOut, status_code=status.HTTP_201_CREATED)
def start_scan(_user: CurrentUser, db: Session = Depends(get_db)) -> ScanRun:
    try:
        return start_scan_job(db)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


def _worker(run_id: int) -> None:
    try:
        run_scan(run_id)
    finally:
        _scan_lock.release()


def start_scan_job(db: Session) -> ScanRun:
    """One scan at a time for manual and scheduled starts."""
    if not _scan_lock.acquire(blocking=False):
        raise ValueError("A scan is already running")
    try:
        if db.scalar(select(ScanRun.id).where(ScanRun.status == "running").limit(1)):
            raise ValueError("A scan is already running")
        run = ScanRun(status="running")
        db.add(run)
        db.commit()
        db.refresh(run)
        threading.Thread(target=_worker, args=(run.id,), daemon=True).start()
        return run
    except Exception:
        _scan_lock.release()
        raise


@router.get("", response_model=list[ScanOut])
def list_scans(db: Session = Depends(get_db)) -> list[ScanRun]:
    return list(db.scalars(select(ScanRun).order_by(ScanRun.id.desc()).limit(50)).all())


@router.get("/{scan_id}", response_model=ScanOut)
def get_scan(scan_id: int, db: Session = Depends(get_db)) -> ScanRun:
    run = db.get(ScanRun, scan_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Scan not found")
    return run
