"""Library statistics (plan §17 overview) and JSON/CSV reports (plan §28)."""

from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.duplicates import exact_duplicate_groups
from app.models import QuarantineEntry, Track

router = APIRouter(prefix="/api/v1", tags=["library"])

_REPORT_COLUMNS = [
    "relative_path", "filename", "title", "artist", "album", "album_artist",
    "genre", "track_number", "year", "duration", "bitrate", "sample_rate",
    "channels", "codec", "size", "has_artwork", "issues",
]


@router.get("/library/statistics")
def statistics(db: Session = Depends(get_db)) -> dict:
    active = ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists()
    total = db.scalar(select(func.count()).select_from(Track).where(active)) or 0
    artists = db.scalar(select(func.count(func.distinct(Track.artist))).where(Track.artist.isnot(None), active)) or 0
    albums = db.scalar(select(func.count(func.distinct(Track.album))).where(Track.album.isnot(None), active)) or 0
    duration = db.scalar(select(func.coalesce(func.sum(Track.duration), 0.0)).where(active)) or 0.0
    size = db.scalar(select(func.coalesce(func.sum(Track.size), 0)).where(active)) or 0
    missing_meta = db.scalar(
        select(func.count()).select_from(Track).where(
            Track.title.is_(None) | Track.artist.is_(None) | Track.album.is_(None), active
        )
    ) or 0
    missing_art = db.scalar(select(func.count()).select_from(Track).where(Track.has_artwork.is_(False), active)) or 0
    return {
        "total_tracks": total,
        "total_artists": artists,
        "total_albums": albums,
        "total_duration_seconds": round(float(duration), 1),
        "total_size_bytes": int(size),
        "missing_metadata": missing_meta,
        "missing_artwork": missing_art,
    }


@router.get("/duplicates")
def duplicates(db: Session = Depends(get_db)) -> dict:
    groups = exact_duplicate_groups(db)
    return {"count": len(groups), "groups": groups}


@router.get("/reports")
def report(db: Session = Depends(get_db), format: str = Query(default="json", pattern="^(json|csv)$")):
    tracks = db.scalars(select(Track).where(~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists()).order_by(Track.relative_path)).all()
    rows = [{c: getattr(t, c) for c in _REPORT_COLUMNS} for t in tracks]
    if format == "json":
        return {"count": len(rows), "tracks": rows}

    # ponytail: builds the CSV in memory; stream row-by-row if libraries get huge.
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=_REPORT_COLUMNS)
    writer.writeheader()
    for r in rows:
        r = dict(r)
        r["issues"] = ";".join(r["issues"] or [])
        writer.writerow(r)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=library-report.csv"},
    )
