"""Durable track review state and bounded AI scan selection."""

from __future__ import annotations

from typing import Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import MetadataProposal, QuarantineEntry, ScanRun, Track, TrackReviewState

ReviewScope = Literal["not_approved", "new", "never_changed", "previously_approved", "all", "force_all"]


def _state(db: Session, track_id: int) -> TrackReviewState:
    state = db.get(TrackReviewState, track_id)
    if state is None:
        state = TrackReviewState(track_id=track_id)
        db.add(state)
        db.flush()
    return state


def record_first_seen(db: Session, track: Track, scan_id: int) -> None:
    state = _state(db, track.id)
    if state.first_seen_scan_id is None:
        state.first_seen_scan_id = scan_id


def record_approval(db: Session, track: Track) -> None:
    state = _state(db, track.id)
    state.ever_approved = True
    state.approved_checksum = track.checksum


def record_apply(db: Session, track: Track) -> None:
    state = _state(db, track.id)
    state.ever_approved = True
    state.ever_applied = True
    state.approved_checksum = track.checksum


def record_rollback(db: Session, track: Track) -> None:
    state = _state(db, track.id)
    state.ever_approved = True
    state.ever_applied = True
    state.approved_checksum = None


def latest_scan_id(db: Session) -> int | None:
    return db.scalar(select(ScanRun.id).where(ScanRun.status == "completed")
                     .order_by(ScanRun.id.desc()).limit(1))


def review_flags(track: Track, state: TrackReviewState | None, scan_id: int | None) -> dict[str, bool]:
    approved_current = bool(state and state.approved_checksum and state.approved_checksum == track.checksum)
    return {
        "new_file": bool(state and scan_id is not None and state.first_seen_scan_id == scan_id),
        "not_approved": not approved_current,
        "never_changed": not bool(state and state.ever_applied),
        "previously_approved": bool(state and state.ever_approved),
    }


def eligible_track_ids(db: Session, scope: ReviewScope) -> list[int]:
    state = TrackReviewState
    statement = select(Track.id).outerjoin(state, state.track_id == Track.id).where(Track.extension == ".mp3", ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())
    not_approved = or_(state.approved_checksum.is_(None), state.approved_checksum.is_distinct_from(Track.checksum))
    if scope == "new":
        scan_id = latest_scan_id(db)
        if scan_id is None:
            return []
        statement = statement.where(state.first_seen_scan_id == scan_id, not_approved)
    elif scope == "not_approved":
        statement = statement.where(not_approved)
    elif scope == "never_changed":
        statement = statement.where(or_(state.track_id.is_(None), state.ever_applied.is_(False)), not_approved)
    elif scope == "previously_approved":
        statement = statement.where(state.ever_approved.is_(True))
    elif scope == "force_all":
        pass  # every MP3, including already-approved versions (explicit re-analysis)
    elif scope != "all":
        raise ValueError("Unknown review scope")
    return list(db.scalars(statement.order_by(Track.id)).all())


def backfill_review_history(db: Session) -> None:
    """Recover approval state from retained proposal history on upgrade."""
    rows = db.execute(select(MetadataProposal, Track).join(Track, Track.id == MetadataProposal.track_id)
                      .where(MetadataProposal.status.in_(("approved", "applied", "rolled_back")))
                      .order_by(MetadataProposal.id)).all()
    latest: dict[int, tuple[MetadataProposal, Track, bool]] = {}
    for proposal, track in rows:
        prior = latest.get(track.id)
        ever_applied = proposal.status in ("applied", "rolled_back") or (prior[2] if prior else False)
        latest[track.id] = (proposal, track, ever_applied)
    for proposal, track, ever_applied in latest.values():
        state = _state(db, track.id)
        if state.ever_approved:
            continue
        state.ever_approved = True
        state.ever_applied = ever_applied
        if proposal.status == "applied" or (
            proposal.status == "approved" and proposal.original_checksum == track.checksum
        ):
            state.approved_checksum = track.checksum
