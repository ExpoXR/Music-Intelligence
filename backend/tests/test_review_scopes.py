"""Track approval history, AI scan scopes, and scoped review actions."""

from __future__ import annotations

import time
import threading
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, SessionLocal
from app.models import MetadataProposal, ScanRun, Track


def _track(db: Session, name: str, checksum: str) -> Track:
    track = Track(relative_path=name, filename=name, parent_dir=".", extension=".mp3",
                  size=10, mtime=1.0, checksum=checksum, issues=[])
    db.add(track)
    db.flush()
    return track


def test_default_scan_skips_approved_version_and_includes_changed_version() -> None:
    from app.review_state import eligible_track_ids, record_approval

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        unapproved = _track(db, "unapproved.mp3", "a")
        approved = _track(db, "approved.mp3", "b")
        changed = _track(db, "changed.mp3", "c")
        record_approval(db, approved)
        record_approval(db, changed)
        db.flush()
        changed.checksum = "new-version"
        db.flush()
        assert eligible_track_ids(db, "not_approved") == [unapproved.id, changed.id]
        assert eligible_track_ids(db, "previously_approved") == [approved.id, changed.id]
    engine.dispose()


def test_new_files_scope_uses_latest_completed_library_scan() -> None:
    from app.review_state import eligible_track_ids, record_first_seen, record_approval

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        first = ScanRun(status="completed")
        latest = ScanRun(status="completed")
        db.add_all((first, latest))
        db.flush()
        older = _track(db, "older.mp3", "a")
        new = _track(db, "new.mp3", "b")
        approved_new = _track(db, "approved-new.mp3", "c")
        record_first_seen(db, older, first.id)
        record_first_seen(db, new, latest.id)
        record_first_seen(db, approved_new, latest.id)
        record_approval(db, approved_new)
        db.flush()
        assert eligible_track_ids(db, "new") == [new.id]
    engine.dispose()


def test_never_changed_scope_excludes_written_tracks_and_current_approvals() -> None:
    from app.review_state import eligible_track_ids, record_approval, record_apply

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        untouched = _track(db, "untouched.mp3", "a")
        approved = _track(db, "approved-only.mp3", "b")
        written = _track(db, "written.mp3", "c")
        record_approval(db, approved)
        record_apply(db, written)
        db.flush()
        assert eligible_track_ids(db, "never_changed") == [untouched.id]
    engine.dispose()


def test_applied_history_backfills_approval_state() -> None:
    from app.review_state import backfill_review_history, eligible_track_ids

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        track = _track(db, "historic.mp3", "current")
        db.add(MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                proposed={"title": "Known"}, evidence=[], original_size=9,
                                original_checksum="old", status="applied"))
        db.flush()
        backfill_review_history(db)
        db.flush()
        assert track.id not in eligible_track_ids(db, "not_approved")
        assert track.id in eligible_track_ids(db, "previously_approved")
    engine.dispose()


def test_approval_state_survives_proposal_cleanup(client) -> None:  # noqa: ANN001
    from app.proposals import discard_unapplied
    from app.review_state import eligible_track_ids

    with SessionLocal() as db:
        track = _track(db, "state-survives.mp3", "current")
        proposal = MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                    proposed={"title": "Known"}, evidence=[], original_size=10,
                                    original_checksum="current")
        db.add(proposal)
        db.commit()
        track_id, proposal_id = track.id, proposal.id
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post(f"/api/v1/changes/{proposal_id}/approve", headers=headers).status_code == 200
    with SessionLocal() as db:
        discard_unapplied(db, track_id)
        db.commit()
        assert db.get(MetadataProposal, proposal_id) is None
        assert track_id not in eligible_track_ids(db, "not_approved")


def test_review_queue_exposes_filter_flags_after_approval(client) -> None:  # noqa: ANN001
    from app.review_state import record_first_seen

    with SessionLocal() as db:
        scan = ScanRun(status="completed")
        db.add(scan)
        db.flush()
        track = _track(db, "review-flags.mp3", "current")
        record_first_seen(db, track, scan.id)
        proposal = MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                    proposed={"title": "Found"}, evidence=[], original_size=10,
                                    original_checksum="current")
        db.add(proposal)
        db.commit()
        proposal_id = proposal.id

    before = next(item for item in client.get("/api/v1/changes").json() if item["id"] == proposal_id)
    assert before["review"] == {"new_file": True, "not_approved": True,
                                "never_changed": True, "previously_approved": False}
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    assert client.post(f"/api/v1/changes/{proposal_id}/approve",
                       headers={"Authorization": f"Bearer {token}"}).status_code == 200
    after = next(item for item in client.get("/api/v1/changes").json() if item["id"] == proposal_id)
    assert after["review"] == {"new_file": True, "not_approved": False,
                               "never_changed": True, "previously_approved": True}
    edited = client.patch(f"/api/v1/changes/{proposal_id}",
                          json={"title": "Corrected", "artist": None, "album": None},
                          headers={"Authorization": f"Bearer {token}"})
    assert edited.status_code == 200
    pending = next(item for item in client.get("/api/v1/changes").json() if item["id"] == proposal_id)
    assert pending["status"] == "proposed" and pending["review"]["not_approved"] is True


def test_bulk_approval_respects_selected_proposal_ids(client) -> None:  # noqa: ANN001
    with SessionLocal() as db:
        one = _track(db, "selected.mp3", "a")
        two = _track(db, "unselected.mp3", "b")
        proposals = [MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                      proposed={"title": "New"}, evidence=[], original_size=10,
                                      original_checksum=track.checksum)
                     for track in (one, two)]
        db.add_all(proposals)
        db.commit()
        one_id, two_id = (proposal.id for proposal in proposals)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    response = client.post("/api/v1/changes/approve-all", json={"ids": [one_id]},
                           headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200 and response.json() == {"updated": 1}
    with SessionLocal() as db:
        assert db.get(MetadataProposal, one_id).status == "approved"
        assert db.get(MetadataProposal, two_id).status == "proposed"


def test_bulk_apply_respects_selected_proposal_ids(client, monkeypatch) -> None:  # noqa: ANN001
    from app.api import changes
    from app.config import get_settings

    with SessionLocal() as db:
        one = _track(db, "apply-selected.mp3", "a")
        two = _track(db, "apply-unselected.mp3", "b")
        proposals = [MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                      proposed={"title": "New"}, evidence=[], original_size=10,
                                      original_checksum=track.checksum, status="approved")
                     for track in (one, two)]
        db.add_all(proposals)
        db.commit()
        one_id, two_id = (proposal.id for proposal in proposals)

    def fake_apply(db: Session, proposal: MetadataProposal, _track: Track) -> None:
        proposal.status = "applied"
        db.commit()

    monkeypatch.setattr(changes, "apply_proposal", fake_apply)
    settings = get_settings()
    previous = settings.metadata_write_enabled
    settings.metadata_write_enabled = True
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post("/api/v1/changes/apply-approved", json={"ids": [one_id]},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 202
        for _ in range(50):
            run = client.get(f"/api/v1/changes/apply-runs/{response.json()['id']}").json()
            if run["status"] == "completed":
                break
            time.sleep(0.02)
        assert run["status"] == "completed" and run["total"] == 1
        with SessionLocal() as db:
            assert db.get(MetadataProposal, one_id).status == "applied"
            assert db.get(MetadataProposal, two_id).status == "approved"
    finally:
        settings.metadata_write_enabled = previous


def test_ai_batch_defaults_to_unapproved_file_versions(client, music_dir: Path, monkeypatch) -> None:  # noqa: ANN001
    from app.api import analyses
    from app.review_state import record_approval

    unapproved_path = music_dir / "batch-unapproved.mp3"
    approved_path = music_dir / "batch-approved.mp3"
    unapproved_path.write_bytes(b"new audio")
    approved_path.write_bytes(b"approved audio")
    with SessionLocal() as db:
        unapproved = _track(db, unapproved_path.name, "new")
        approved = _track(db, approved_path.name, "known")
        record_approval(db, approved)
        db.commit()
        unapproved_id, approved_id = unapproved.id, approved.id

    selected: list[int] = []
    finished = threading.Event()

    def capture_worker(run_id: int, ids: list[int], scope: str) -> None:
        selected.extend(ids)
        with SessionLocal() as db:
            run = db.get(analyses.AnalysisRun, run_id)
            run.status = "completed"
            db.commit()
        analyses._lock.release()
        finished.set()

    monkeypatch.setattr(analyses, "_worker", capture_worker)
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post("/api/v1/analyses", json={"auto_apply": False},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 201
        assert finished.wait(2)
        assert unapproved_id in selected
        assert approved_id not in selected
    finally:
        unapproved_path.unlink(missing_ok=True)
        approved_path.unlink(missing_ok=True)
