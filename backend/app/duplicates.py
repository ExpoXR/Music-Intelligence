"""Duplicate detection (plan §14).

Exact duplicates (identical file checksum) are done here. Audio-content and
recording duplicates need acoustic fingerprints (Phase 3 fingerprinting / later).
Never deletes anything.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import QuarantineEntry, Track


def exact_duplicate_groups(db: Session) -> list[dict]:
    """Groups of tracks that share a byte-identical checksum."""
    dup_checksums = (
        select(Track.checksum)
        .where(Track.checksum.isnot(None), ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())
        .group_by(Track.checksum)
        .having(func.count() > 1)
    )
    groups: list[dict] = []
    for checksum in db.scalars(dup_checksums).all():
        tracks = db.scalars(select(Track).where(Track.checksum == checksum, ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())).all()
        groups.append({
            "type": "exact",
            "checksum": checksum,
            "count": len(tracks),
            "tracks": [
                {
                    "id": t.id,
                    "relative_path": t.relative_path,
                    "size": t.size,
                    "duration": t.duration,
                    "bitrate": t.bitrate,
                    "has_artwork": t.has_artwork,
                }
                for t in tracks
            ],
        })
    return groups
