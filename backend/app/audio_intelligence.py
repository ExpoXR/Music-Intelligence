"""Local Chromaprint cache and review-only audio duplicate groups."""

from __future__ import annotations

import hashlib
import logging
import math
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.fingerprinting import compute_fingerprint
from app.metadata import file_checksum, safe_path
from app.models import AudioFingerprint, AudioFingerprintRun, QuarantineEntry, Track

log = logging.getLogger("music_intelligence.audio")


def duplicate_groups(db: Session) -> list[dict]:
    """Return exact fingerprint matches for current indexed file versions."""
    # ponytail: exact fingerprints only; add a verified similarity metric for near-matches.
    rows = db.execute(
        select(AudioFingerprint, Track).join(Track, Track.id == AudioFingerprint.track_id)
        .where(AudioFingerprint.checksum == Track.checksum, ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())
    ).all()
    by_hash: dict[tuple[str, str], list[tuple[AudioFingerprint, Track]]] = {}
    for fingerprint, track in rows:
        by_hash.setdefault((fingerprint.fingerprint_hash, fingerprint.fingerprint), []).append((fingerprint, track))
    groups: list[dict] = []
    for matching in by_hash.values():
        matching.sort(key=lambda pair: pair[0].duration)
        batches: list[list[tuple[AudioFingerprint, Track]]] = []
        for item in matching:
            if not batches or item[0].duration - batches[-1][0][0].duration > 2:
                batches.append([])
            batches[-1].append(item)
        for batch in batches:
            if len(batch) < 2:
                continue
            groups.append({"type": "audio", "count": len(batch), "tracks": [
                {"id": track.id, "relative_path": track.relative_path, "title": track.title,
                 "artist": track.artist, "duration": track.duration}
                for _fp, track in batch
            ]})
    return sorted(groups, key=lambda group: -group["count"])


def run_audio_scan(run_id: int) -> None:
    """Compute missing/stale fingerprints in one background thread."""
    with SessionLocal() as db:
        run = db.get(AudioFingerprintRun, run_id)
        if run is None:
            return
        try:
            ids = db.scalars(select(Track.id).where(Track.extension == ".mp3", ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists()).order_by(Track.id)).all()
            run.total = len(ids)
            db.commit()
            for track_id in ids:
                try:
                    track = db.get(Track, track_id)
                    if track is None or not track.checksum:
                        raise ValueError("Track is not indexed")
                    path = safe_path(track.relative_path)
                    if not path.is_file() or file_checksum(path) != track.checksum:
                        raise ValueError("Track changed since scan")
                    cached = db.get(AudioFingerprint, track_id)
                    if cached is not None and cached.checksum == track.checksum:
                        run.skipped += 1
                    else:
                        result = compute_fingerprint(str(path))
                        if (result is None or not result.fingerprint or not math.isfinite(result.duration)
                                or result.duration <= 0 or file_checksum(path) != track.checksum):
                            raise ValueError("Fingerprint unavailable or track changed")
                        if cached is None:
                            cached = AudioFingerprint(track_id=track_id)
                            db.add(cached)
                        cached.checksum = track.checksum
                        cached.duration = result.duration
                        cached.fingerprint = result.fingerprint
                        cached.fingerprint_hash = hashlib.sha256(result.fingerprint.encode("utf-8")).hexdigest()
                        cached.updated_at = datetime.now(timezone.utc)
                except (OSError, ValueError) as exc:
                    db.rollback()
                    run = db.get(AudioFingerprintRun, run_id)
                    run.failed += 1
                    log.warning("Fingerprint skipped for track %s: %s", track_id, type(exc).__name__)
                run.processed += 1
                db.commit()
            run.status = "completed"
        except Exception:  # noqa: BLE001 - mark persisted run failed
            db.rollback()
            run = db.get(AudioFingerprintRun, run_id)
            run.status = "failed"
            log.exception("Audio fingerprint run failed")
        finally:
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
