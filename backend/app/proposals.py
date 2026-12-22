"""Remove actionable proposals when their source track or analysis changes."""

from __future__ import annotations

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.orm import Session

from app.models import MetadataProposal, Track


def discard_unapplied(db: Session, track_id: int, *, except_id: int | None = None) -> None:
    statement = delete(MetadataProposal).where(
        MetadataProposal.track_id == track_id,
        MetadataProposal.status.in_(("proposed", "approved")),
    )
    if except_id is not None:
        statement = statement.where(MetadataProposal.id != except_id)
    db.execute(statement)


def prune_outdated(db: Session) -> int:
    """Remove old actionable proposals whose indexed file version changed."""
    outdated = exists(
        select(1).select_from(Track).where(
            Track.id == MetadataProposal.track_id,
            or_(Track.extension != ".mp3",
                Track.size != MetadataProposal.original_size,
                Track.checksum.is_distinct_from(MetadataProposal.original_checksum)),
        )
    )
    result = db.execute(delete(MetadataProposal).where(
        MetadataProposal.status.in_(("proposed", "approved")), outdated,
    ))
    return result.rowcount
