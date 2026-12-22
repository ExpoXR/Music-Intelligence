"""Metadata review, application and rollback endpoints."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.deps import CurrentUser
from app.config import get_settings
from app.metadata import StaleProposalError, apply_proposal, proposal_payload, rollback_proposal, safe_path
from app.models import ApplyRun, MetadataProposal, Track, TrackReviewState
from app.proposals import discard_unapplied
from app.review_state import latest_scan_id, record_approval, review_flags
from app.scanner import refresh_track

router = APIRouter(prefix="/api/v1/changes", tags=["changes"])
log = logging.getLogger("music_intelligence.changes")
_apply_lock = threading.Lock()


class ApplyRunOut(BaseModel):
    id: int
    status: str
    total: int
    processed: int
    applied: int
    skipped: int
    failed: int
    message: str | None

    model_config = ConfigDict(from_attributes=True)


class BulkSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[int] | None = Field(default=None, max_length=5000)


class ManualMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=512)
    artist: str | None = Field(max_length=512)
    album: str | None = Field(max_length=512)

    @field_validator("title", "artist", "album", mode="before")
    @classmethod
    def trim_text(cls, value: str | None) -> str | None:
        if not isinstance(value, str):
            return value
        return value.strip() or None


def _proposal(db: Session, change_id: int) -> tuple[MetadataProposal, Track]:
    row = db.get(MetadataProposal, change_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Change not found")
    track = db.get(Track, row.track_id)
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    return row, track


@router.get("")
def list_changes(
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> list[dict]:
    stmt = (select(MetadataProposal, Track, TrackReviewState)
            .join(Track, Track.id == MetadataProposal.track_id)
            .outerjoin(TrackReviewState, TrackReviewState.track_id == Track.id))
    if status_filter:
        stmt = stmt.where(MetadataProposal.status == status_filter)
    stmt = stmt.order_by(MetadataProposal.id.desc())
    scan_id = latest_scan_id(db)
    items: list[dict] = []
    for proposal, track, state in db.execute(stmt).all():
        flags = review_flags(track, state, scan_id)
        if proposal.status == "proposed":
            flags["not_approved"] = True
        items.append({**proposal_payload(proposal, track), "review": flags})
    return items


@router.post("/manual/{track_id}", status_code=status.HTTP_201_CREATED)
def create_manual_change(track_id: int, values: ManualMetadata, _user: CurrentUser,
                         db: Session = Depends(get_db)) -> dict:
    track = db.get(Track, track_id)
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    if track.extension != ".mp3":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only MP3 metadata writing is supported")
    try:
        path = safe_path(track.relative_path)
        if not path.is_file() or path.suffix.lower() != ".mp3":
            raise ValueError("Track file not found or unsupported")
        refresh_track(track, path)
    except (OSError, ValueError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    discard_unapplied(db, track_id)
    proposal = MetadataProposal(
        track_id=track_id, source="manual", confidence=0, proposed=values.model_dump(),
        evidence=[], original_size=track.size, original_checksum=track.checksum or "",
    )
    db.add(proposal)
    db.commit()
    db.refresh(proposal)
    return proposal_payload(proposal, track)


def _apply_worker(run_id: int) -> None:
    try:
        with SessionLocal() as db:
            run = db.get(ApplyRun, run_id)
            if run is None:
                return
            try:
                for proposal_id in run.proposal_ids:
                    proposal = db.get(MetadataProposal, proposal_id)
                    if proposal is None or proposal.status != "approved":
                        run.skipped += 1
                    else:
                        track = db.get(Track, proposal.track_id)
                        if track is None:
                            run.failed += 1
                            run.message = "Track not found"
                        else:
                            try:
                                apply_proposal(db, proposal, track)
                                run.applied += 1
                            except StaleProposalError:
                                db.rollback()
                                run = db.get(ApplyRun, run_id)
                                db.execute(delete(MetadataProposal).where(MetadataProposal.id == proposal_id))
                                run.skipped += 1
                                run.message = "Stale proposals removed; reanalyse affected tracks"
                            except (OSError, ValueError) as exc:
                                db.rollback()
                                run = db.get(ApplyRun, run_id)
                                proposal = db.get(MetadataProposal, proposal_id)
                                if proposal is not None:
                                    proposal.error = str(exc)
                                run.failed += 1
                                run.message = f"Last write error: {exc}"
                    run.processed += 1
                    db.commit()
                run.status = "completed"
            except Exception:
                log.exception("Bulk apply stopped")
                db.rollback()
                run = db.get(ApplyRun, run_id)
                run.status = "failed"
                run.message = "Bulk apply stopped unexpectedly"
            finally:
                run.finished_at = datetime.now(timezone.utc)
                db.commit()
    finally:
        _apply_lock.release()


@router.post("/apply-approved", response_model=ApplyRunOut, status_code=status.HTTP_202_ACCEPTED)
def apply_approved_changes(_user: CurrentUser, body: BulkSelection | None = None,
                           db: Session = Depends(get_db)) -> ApplyRun:
    """Start guarded application of approved proposals in a background job."""
    if not get_settings().metadata_write_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Metadata writes are disabled")
    if not _apply_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "Bulk apply already running")
    try:
        if db.scalar(select(ApplyRun.id).where(ApplyRun.status == "running").limit(1)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Bulk apply already running")
        statement = select(MetadataProposal.id).where(MetadataProposal.status == "approved")
        if body is not None and body.ids is not None:
            statement = statement.where(MetadataProposal.id.in_(set(body.ids)))
        ids = list(db.scalars(statement.order_by(MetadataProposal.id)).all())
        if not ids:
            raise HTTPException(status.HTTP_409_CONFLICT, "No approved changes")
        run = ApplyRun(proposal_ids=ids, total=len(ids))
        db.add(run)
        db.commit()
        db.refresh(run)
        threading.Thread(target=_apply_worker, args=(run.id,), daemon=True).start()
        return run
    except Exception:
        _apply_lock.release()
        raise


@router.get("/apply-runs/latest", response_model=ApplyRunOut | None)
def latest_apply_run(db: Session = Depends(get_db)) -> ApplyRun | None:
    return db.scalar(select(ApplyRun).order_by(ApplyRun.id.desc()).limit(1))


@router.get("/apply-runs/{run_id}", response_model=ApplyRunOut)
def get_apply_run(run_id: int, db: Session = Depends(get_db)) -> ApplyRun:
    run = db.get(ApplyRun, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Apply run not found")
    return run


@router.post("/approve-all")
def approve_all_changes(_user: CurrentUser, body: BulkSelection | None = None,
                        db: Session = Depends(get_db)) -> dict[str, int]:
    statement = select(MetadataProposal).where(MetadataProposal.status == "proposed")
    if body is not None and body.ids is not None:
        statement = statement.where(MetadataProposal.id.in_(set(body.ids)))
    rows = list(db.scalars(statement).all())
    now = datetime.now(timezone.utc)
    for proposal in rows:
        track = db.get(Track, proposal.track_id)
        if track is None:
            continue
        proposal.status = "approved"
        proposal.reviewed_at = now
        record_approval(db, track)
    db.commit()
    return {"updated": sum(proposal.status == "approved" for proposal in rows)}


@router.post("/reject-all")
def reject_all_changes(_user: CurrentUser, body: BulkSelection | None = None,
                       db: Session = Depends(get_db)) -> dict[str, int]:
    statement = select(MetadataProposal).where(MetadataProposal.status == "proposed")
    if body is not None and body.ids is not None:
        statement = statement.where(MetadataProposal.id.in_(set(body.ids)))
    rows = list(db.scalars(statement).all())
    now = datetime.now(timezone.utc)
    for proposal in rows:
        proposal.status = "rejected"
        proposal.reviewed_at = now
    db.commit()
    return {"updated": len(rows)}


@router.post("/{change_id}/approve")
def approve_change(change_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    proposal, track = _proposal(db, change_id)
    if proposal.status != "proposed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Change is not awaiting review")
    proposal.status = "approved"
    proposal.reviewed_at = datetime.now(timezone.utc)
    record_approval(db, track)
    db.commit()
    return proposal_payload(proposal, track)


@router.patch("/{change_id}")
def edit_change(change_id: int, values: ManualMetadata, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    proposal, track = _proposal(db, change_id)
    if proposal.status not in ("proposed", "approved", "rejected"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Applied changes cannot be edited")
    edits = values.model_dump()
    if any(proposal.proposed.get(field) != value for field, value in edits.items()):
        proposal.proposed = {
            **proposal.proposed,
            **{field: value for field, value in edits.items() if value is not None or field in proposal.proposed},
        }
        proposal.source = "manual"
        proposal.confidence = 0
        proposal.evidence = []
        proposal.status = "proposed"
        proposal.reviewed_at = None
        proposal.error = None
        discard_unapplied(db, track.id, except_id=proposal.id)
        db.commit()
    return proposal_payload(proposal, track)


@router.post("/{change_id}/reject")
def reject_change(change_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    proposal, track = _proposal(db, change_id)
    if proposal.status != "proposed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Change is not awaiting review")
    proposal.status = "rejected"
    proposal.reviewed_at = datetime.now(timezone.utc)
    db.commit()
    return proposal_payload(proposal, track)


@router.post("/{change_id}/apply")
def apply_change(change_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    proposal, track = _proposal(db, change_id)
    if proposal.status != "approved":
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve change before applying")
    try:
        apply_proposal(db, proposal, track)
    except (OSError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return proposal_payload(proposal, track)


@router.post("/{change_id}/rollback")
def rollback_change(change_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    proposal, track = _proposal(db, change_id)
    if proposal.status != "applied":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only applied changes can be rolled back")
    try:
        rollback_proposal(db, proposal, track)
    except (OSError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return proposal_payload(proposal, track)
