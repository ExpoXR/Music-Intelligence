"""One background batch at a time; per-track progress is persisted."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.tracks import analyse_one
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.deps import CurrentUser
from app.metadata import apply_proposal
from app.models import AnalysisRun, MetadataProposal, QuarantineEntry, Track, TrackReviewState
from app.review_state import ReviewScope, eligible_track_ids, record_approval

router = APIRouter(prefix="/api/v1/analyses", tags=["analyses"])
log = logging.getLogger("music_intelligence.analyses")
_lock = threading.Lock()


class BatchRequest(BaseModel):
    model_config = {"extra": "forbid"}

    auto_apply: bool = False
    scope: ReviewScope = "not_approved"


class BatchOut(BaseModel):
    id: int
    status: str
    auto_apply: bool
    total: int
    processed: int
    proposed: int
    applied: int
    errors: int
    message: str | None

    model_config = {"from_attributes": True}


async def _run_batch(run_id: int, ids: list[int], scope: ReviewScope) -> None:
    with SessionLocal() as db:
        run = db.get(AnalysisRun, run_id)
        if run is None:
            return
        try:
            for track_id in ids:
                track = db.get(Track, track_id)
                if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)):
                    continue
                # Scoped unapproved batches recheck approval in case it changed after queueing.
                if scope in ("not_approved", "new", "never_changed"):
                    state = db.get(TrackReviewState, track_id)
                    if state and state.approved_checksum and state.approved_checksum == track.checksum:
                        run.processed += 1
                        db.commit()
                        continue
                try:
                    result = await analyse_one(track, db)
                    if result.get("ai_error"):
                        run.errors += 1
                        run.message = f"Last AI error: {result['ai_error']}"
                    proposal_data = result.get("proposal")
                    if proposal_data:
                        run.proposed += 1
                        if run.auto_apply:
                            proposal = db.get(MetadataProposal, proposal_data["id"])
                            evidence = proposal.evidence if proposal else []
                            # Only high-confidence, independently identifiable MP3s qualify.
                            if (proposal and track.extension == ".mp3" and proposal.confidence >= 95
                                    and (track.title or track.artist)
                                    and any(item["field"] == "duration" for item in evidence)
                                    and proposal.source == "musicbrainz"):
                                proposal.status = "approved"
                                proposal.reviewed_at = datetime.now(timezone.utc)
                                record_approval(db, track)
                                db.commit()
                                try:
                                    apply_proposal(db, proposal, track)
                                    run.applied += 1
                                except (OSError, ValueError) as exc:
                                    db.rollback()
                                    run.errors += 1
                                    run.message = f"Last write error: {exc}"
                    run.processed += 1
                except Exception as exc:  # noqa: BLE001 - continue after one bad track
                    db.rollback()
                    run.errors += 1
                    run.processed += 1
                    run.message = f"Last analysis error: {type(exc).__name__}"
                    log.warning("Batch analysis failed for track %s: %s", track_id, exc)
                db.commit()
                # MusicBrainz public API limit: at most one lookup per second.
                await asyncio.sleep(1)
            run.status = "completed"
        except Exception:
            log.exception("Batch analysis stopped")
            db.rollback()
            run.status = "failed"
        finally:
            run.finished_at = datetime.now(timezone.utc)
            db.commit()


def _worker(run_id: int, ids: list[int], scope: ReviewScope) -> None:
    try:
        asyncio.run(_run_batch(run_id, ids, scope))
    finally:
        _lock.release()


@router.post("", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def start_batch(body: BatchRequest, _user: CurrentUser, db: Session = Depends(get_db)) -> AnalysisRun:
    settings = get_settings()
    root = settings.music_library_path
    if root is None or not Path(root).is_dir() or not any(
        (Path(root) / relative).is_file()
        for relative in db.scalars(select(Track.relative_path).where(Track.extension == ".mp3"))
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Scanned MP3 files are not present in the configured music mount")
    if body.auto_apply and not (settings.auto_apply_enabled and settings.metadata_write_enabled):
        raise HTTPException(status.HTTP_409_CONFLICT, "Automatic metadata writes are disabled")
    if db.scalar(select(AnalysisRun.id).where(AnalysisRun.status == "running").limit(1)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch already running")
    if not _lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch already running")
    try:
        ids = eligible_track_ids(db, body.scope)
        if not ids:
            raise HTTPException(status.HTTP_409_CONFLICT, "No files match selected AI scan filter")
        run = AnalysisRun(auto_apply=body.auto_apply, total=len(ids))
        db.add(run)
        db.commit()
        db.refresh(run)
        threading.Thread(target=_worker, args=(run.id, ids, body.scope), daemon=True).start()
        return run
    except Exception:
        _lock.release()
        raise


@router.get("/eligibility")
def scan_eligibility(db: Session = Depends(get_db)) -> dict[ReviewScope, int]:
    scopes: tuple[ReviewScope, ...] = (
        "not_approved", "new", "never_changed", "previously_approved", "all", "force_all",
    )
    return {scope: len(eligible_track_ids(db, scope)) for scope in scopes}


@router.get("/latest", response_model=BatchOut | None)
def latest_batch(db: Session = Depends(get_db)) -> AnalysisRun | None:
    return db.scalar(select(AnalysisRun).order_by(AnalysisRun.id.desc()).limit(1))


@router.get("/{run_id}", response_model=BatchOut)
def get_batch(run_id: int, db: Session = Depends(get_db)) -> AnalysisRun:
    run = db.get(AnalysisRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Batch not found")
    return run
