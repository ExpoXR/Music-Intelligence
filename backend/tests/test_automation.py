"""Opt-in library scan schedule; metadata writes remain separate."""

from datetime import datetime, timedelta, timezone
import time

from sqlalchemy import delete, select


def test_scan_schedule_is_off_until_authenticated_user_enables_it(client):  # noqa: ANN001
    current = client.get("/api/v1/automation")
    assert current.status_code == 200
    assert current.json()["scan_interval_hours"] == 0
    assert client.put("/api/v1/automation", json={"scan_interval_hours": 24}).status_code == 401
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = client.put("/api/v1/automation", json={"scan_interval_hours": 24}, headers=headers)
        assert response.status_code == 200
        assert response.json()["scan_interval_hours"] == 24
        assert response.json()["next_scan_at"]
        assert client.put("/api/v1/automation", json={"scan_interval_hours": -1}, headers=headers).status_code == 422
    finally:
        client.put("/api/v1/automation", json={"scan_interval_hours": 0}, headers=headers)


def test_due_schedule_starts_one_scan_and_advances_next_time(client, music_dir):  # noqa: ANN001
    from app import automation
    from app.db import SessionLocal
    from app.models import ScanRun, Setting

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        before = db.scalar(select(ScanRun.id).order_by(ScanRun.id.desc()).limit(1)) or 0
        automation.set_schedule(db, 1)
        db.get(Setting, "automation_next_scan_at").value = (now - timedelta(minutes=1)).isoformat()
        db.commit()
    try:
        automation.tick(now)
        for _ in range(20):
            with SessionLocal() as db:
                run = db.scalar(select(ScanRun).where(ScanRun.id > before).order_by(ScanRun.id.desc()).limit(1))
                if run and run.status != "running":
                    break
            time.sleep(0.1)
        assert run is not None and run.status == "completed"
        with SessionLocal() as db:
            next_at = datetime.fromisoformat(db.get(Setting, "automation_next_scan_at").value)
            assert next_at > now
            db.execute(delete(ScanRun).where(ScanRun.id > before))
            db.commit()
    finally:
        with SessionLocal() as db:
            automation.set_schedule(db, 0)


def test_scan_failure_marks_run_failed_instead_of_blocking_next_scan(client, monkeypatch):  # noqa: ANN001
    from app.db import SessionLocal
    from app.models import ScanRun
    from app.scanner import run_scan

    with SessionLocal() as db:
        run = ScanRun()
        db.add(run)
        db.commit()
        run_id = run.id
    def broken_iterator(_root):  # noqa: ANN001
        raise RuntimeError("scanner stopped")
        yield  # pragma: no cover
    monkeypatch.setattr("app.scanner._iter_audio_files", broken_iterator)
    try:
        run_scan(run_id)
        with SessionLocal() as db:
            assert db.get(ScanRun, run_id).status == "failed"
    finally:
        with SessionLocal() as db:
            db.execute(delete(ScanRun).where(ScanRun.id == run_id))
            db.commit()
