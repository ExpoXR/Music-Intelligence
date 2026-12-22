"""Real filename changes stay inside the writer and keep indexed identity."""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal
from app.models import MetadataProposal, ScanRun, Track, TrackReviewState, User
from app.security import hash_password


def test_writer_rename_rejects_stale_paths_and_collisions(monkeypatch: pytest.MonkeyPatch,
                                                          music_dir: Path) -> None:
    from app.writer import app as writer_app

    monkeypatch.setenv("WRITER_TOKEN", "rename-test-token")
    get_settings.cache_clear()
    writer = TestClient(writer_app)
    marker = uuid4().hex
    old = music_dir / f"{marker}.mp3"
    destination = music_dir / f"{marker}-new.mp3"
    payload = b"ID3" + bytes(range(30))
    old.write_bytes(payload)
    body = {"relative_path": old.name, "new_filename": destination.name,
            "original_size": len(payload), "original_checksum": hashlib.sha256(payload).hexdigest()}
    headers = {"Authorization": "Bearer rename-test-token"}
    try:
        assert writer.post("/rename", json=body).status_code == 403
        assert writer.post("/rename", json={**body, "new_filename": "../escape.mp3"}, headers=headers).status_code == 409
        assert writer.post("/rename", json={**body, "original_checksum": "0" * 64}, headers=headers).status_code == 409
        destination.write_bytes(b"existing")
        assert writer.post("/rename", json=body, headers=headers).status_code == 409
        assert old.read_bytes() == payload and destination.read_bytes() == b"existing"
        destination.unlink()
        assert writer.post("/rename", json=body, headers=headers).status_code == 200
        assert not old.exists() and destination.read_bytes() == payload
        assert writer.post("/rename", json=body, headers=headers).status_code == 200
    finally:
        get_settings.cache_clear()


def test_admin_rename_updates_path_and_invalidates_proposal(client: TestClient,
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             music_dir: Path) -> None:
    from app.api import tracks as tracks_api
    from app.writer import app as writer_app

    monkeypatch.setenv("WRITER_TOKEN", "rename-test-token")
    get_settings.cache_clear()
    writer = TestClient(writer_app)
    monkeypatch.setattr(tracks_api, "_writer_rename", lambda body: writer.post(
        "/rename", json=body, headers={"Authorization": "Bearer rename-test-token"}))
    marker = uuid4().hex
    folder = music_dir / marker
    folder.mkdir()
    old = folder / "track1.mp3"
    payload = b"ID3" + bytes(range(40))
    old.write_bytes(payload)
    checksum = hashlib.sha256(payload).hexdigest()
    with SessionLocal() as db:
        track = Track(relative_path=f"{marker}/track1.mp3", filename="track1.mp3", parent_dir=marker,
                      extension=".mp3", size=len(payload), mtime=old.stat().st_mtime,
                      checksum=checksum, issues=["generic_filename"])
        viewer = User(username=f"viewer-{marker}", password_hash=hash_password("viewer-pass"), role="viewer")
        db.add_all([track, viewer])
        db.flush()
        db.add(TrackReviewState(track_id=track.id, ever_approved=True, approved_checksum=checksum))
        db.add(MetadataProposal(track_id=track.id, status="approved", source="manual",
                                confidence=100, proposed={"title": "Old"}, evidence=[],
                                original_size=len(payload), original_checksum=checksum))
        db.commit()
        track_id = track.id
        viewer_name = viewer.username
    admin = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    viewer_token = client.post("/api/v1/auth/login", json={"username": viewer_name, "password": "viewer-pass"}).json()["token"]
    route = f"/api/v1/tracks/{track_id}/filename"
    headers = {"Authorization": f"Bearer {admin}"}
    try:
        assert client.patch(route, json={"filename": "New Name.mp3"}).status_code == 401
        assert client.patch(route, json={"filename": "New Name.mp3"}, headers={"Authorization": f"Bearer {viewer_token}"}).status_code == 403
        assert client.patch(route, json={"filename": "../escape.mp3"}, headers=headers).status_code == 422
        with SessionLocal() as db:
            run = ScanRun(status="running")
            db.add(run)
            db.commit()
            run_id = run.id
        assert client.patch(route, json={"filename": "New Name.mp3"}, headers=headers).status_code == 409
        with SessionLocal() as db:
            db.get(ScanRun, run_id).status = "completed"
            db.commit()
        result = client.patch(route, json={"filename": "New Name.mp3"}, headers=headers)
        assert result.status_code == 200
        assert result.json()["id"] == track_id and result.json()["relative_path"] == f"{marker}/New Name.mp3"
        assert "generic_filename" not in result.json()["issues"]
        assert not old.exists() and (folder / "New Name.mp3").read_bytes() == payload
        with SessionLocal() as db:
            assert db.get(TrackReviewState, track_id).approved_checksum is None
            assert db.query(MetadataProposal).filter_by(track_id=track_id).count() == 0
        listed = client.get("/api/v1/tracks", params={"q": "New Name"}).json()
        assert any(item["id"] == track_id for item in listed["items"])
        browser = client.get("/api/v1/browser", params={"path": marker}, headers=headers).json()
        assert any(item["track_id"] == track_id and item["name"] == "New Name.mp3" for item in browser["entries"])
        renamed_again = writer.post("/rename", json={"relative_path": f"{marker}/New Name.mp3",
            "new_filename": "Again.mp3", "original_size": len(payload), "original_checksum": checksum},
            headers={"Authorization": "Bearer rename-test-token"})
        assert renamed_again.status_code == 200
        recovered = client.patch(route, json={"filename": "Again.mp3"}, headers=headers)
        assert recovered.status_code == 200 and recovered.json()["relative_path"] == f"{marker}/Again.mp3"
    finally:
        get_settings.cache_clear()
