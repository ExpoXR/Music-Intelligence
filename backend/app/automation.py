"""Opt-in recurring library scans; no metadata analysis or writes are scheduled."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from threading import Event, RLock

from app.db import SessionLocal
from sqlalchemy.orm import Session

from app.models import Setting

_INTERVAL_KEY = "automation_scan_interval_hours"
_NEXT_KEY = "automation_next_scan_at"
log = logging.getLogger("music_intelligence.automation")
_schedule_lock = RLock()


def schedule(db: Session) -> dict:
    interval_row = db.get(Setting, _INTERVAL_KEY)
    next_row = db.get(Setting, _NEXT_KEY)
    try:
        hours = int(interval_row.value) if interval_row else 0
    except ValueError:
        hours = 0
    return {"scan_interval_hours": hours,
            "next_scan_at": next_row.value if hours and next_row and next_row.value else None}


def set_schedule(db: Session, hours: int) -> dict:
    with _schedule_lock:
        next_at = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat() if hours else ""
        for key, value in ((_INTERVAL_KEY, str(hours)), (_NEXT_KEY, next_at)):
            row = db.get(Setting, key)
            if row is None:
                db.add(Setting(key=key, value=value))
            else:
                row.value = value
        db.commit()
        return schedule(db)


def tick(now: datetime | None = None) -> None:
    """Start one due scan; advance schedule only after job starts."""
    from app.api.scans import start_scan_job

    now = now or datetime.now(timezone.utc)
    with _schedule_lock, SessionLocal() as db:
        state = schedule(db)
        next_at = state["next_scan_at"]
        if not state["scan_interval_hours"] or not next_at:
            return
        try:
            due = datetime.fromisoformat(next_at)
        except ValueError:
            log.warning("Invalid next scan time; disable and re-enable scan schedule")
            return
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if now < due:
            return
        try:
            start_scan_job(db)
        except ValueError:
            return  # existing manual/automated scan: try again next tick
        next_row = db.get(Setting, _NEXT_KEY)
        next_row.value = (now + timedelta(hours=state["scan_interval_hours"])).isoformat()
        db.commit()


def run_scheduler(stop: Event) -> None:
    # ponytail: one in-process scheduler; move to an elected worker if API replicas are added.
    while not stop.is_set():
        try:
            tick()
        except Exception:  # noqa: BLE001 - scheduler stays alive after one failed check
            log.exception("Scheduled scan check failed")
        stop.wait(30)
