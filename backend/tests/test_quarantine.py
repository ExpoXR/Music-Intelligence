"""Admin-approved quarantine keeps music recoverable and outside library."""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.config import get_settings
from app.db import SessionLocal
from app.models import Track, User
from app.security import hash_password


def _configured_writer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> TestClient:
    from app.writer import app as writer_app

    quarantine = tmp_path / "quarantine"
    quarantine.mkdir()
    monkeypatch.setenv("QUARANTINE_PATH", str(quarantine))
    monkeypatch.setenv("WRITER_TOKEN", "test-writer-token")
    get_settings.cache_clear()
    return TestClient(writer_app)


def test_writer_moves_and_restores_only_verified_library_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, music_dir: Path) -> None:
    writer = _configured_writer(monkeypatch, tmp_path)
    name = f"restore-{uuid4().hex}.mp3"
    source = music_dir / name
    payload = b"ID3" + bytes(range(30))
    source.write_bytes(payload)
    body = {"key": uuid4().hex, "relative_path": name, "original_size": len(payload),
            "original_checksum": hashlib.sha256(payload).hexdigest()}
    headers = {"Authorization": "Bearer test-writer-token"}
    try:
        assert writer.post("/quarantine", json=body).status_code == 403
        stale = writer.post("/quarantine", json={**body, "original_checksum": "0" * 64}, headers=headers)
        assert stale.status_code == 409 and source.is_file()
        moved = writer.post("/quarantine", json=body, headers=headers)
        assert moved.status_code == 200 and not source.exists()
        parked = tmp_path / "quarantine" / body["key"] / name
        assert parked.read_bytes() == payload
        assert writer.post("/restore", json=body).status_code == 403
        source.write_bytes(b"new file at original path")
        assert writer.post("/restore", json=body, headers=headers).status_code == 409
        source.unlink()
        restored = writer.post("/restore", json=body, headers=headers)
        assert restored.status_code == 200 and source.read_bytes() == payload
        assert not parked.exists()
    finally:
        get_settings.cache_clear()


def test_admin_settings_and_per_file_duplicate_approval(client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, music_dir: Path) -> None:
    writer = _configured_writer(monkeypatch, tmp_path)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    with SessionLocal() as db:
        db.add(User(username=f"viewer-{uuid4().hex[:8]}", password_hash=hash_password("viewer-pass"), role="viewer"))
        db.commit()
        viewer_name = db.query(User).filter(User.role == "viewer").order_by(User.id.desc()).first().username
    viewer_token = client.post("/api/v1/auth/login", json={"username": viewer_name, "password": "viewer-pass"}).json()["token"]
    viewer_headers = {"Authorization": f"Bearer {viewer_token}"}
    marker = uuid4().hex
    payload = b"ID3" + bytes(range(20))
    checksum = hashlib.sha256(payload).hexdigest()
    ids: list[int] = []
    with SessionLocal() as db:
        for index in (1, 2):
            name = f"{marker}-{index}.mp3"
            (music_dir / name).write_bytes(payload)
            row = Track(relative_path=name, filename=name, parent_dir=".", extension=".mp3",
                        size=len(payload), mtime=1, checksum=checksum, issues=[])
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()

    from app.api import quarantine as quarantine_api
    monkeypatch.setattr(quarantine_api, "_writer_call", lambda route, body: writer.post(route, json=body, headers={"Authorization": "Bearer test-writer-token"}))
    try:
        settings = client.get("/api/v1/quarantine/settings", headers=headers)
        assert settings.status_code == 200 and settings.json()["song_deletion_enabled"] is False
        assert client.put("/api/v1/quarantine/settings", json={"song_deletion_enabled": True, "ai_duplicate_suggestions_enabled": True}, headers=viewer_headers).status_code == 403
        assert client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[1]}, headers=headers).status_code == 409
        enabled = client.put("/api/v1/quarantine/settings", json={"song_deletion_enabled": True, "ai_duplicate_suggestions_enabled": True}, headers=headers)
        assert enabled.status_code == 200
        assert client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[0]}, headers=headers).status_code == 409
        assert client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[1]}, headers=viewer_headers).status_code == 403
        (music_dir / f"{marker}-2.mp3").write_bytes(b"changed keeper")
        assert client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[1]}, headers=headers).status_code == 409
        (music_dir / f"{marker}-2.mp3").write_bytes(payload)
        moved = client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[1]}, headers=headers)
        assert moved.status_code == 200
        assert not (music_dir / f"{marker}-1.mp3").exists()
        assert (music_dir / f"{marker}-2.mp3").exists()
        assert client.get("/api/v1/tracks", params={"q": marker}).json()["total"] == 1
        assert all(ids[0] not in [track["id"] for track in group["tracks"]]
                   for group in client.get("/api/v1/duplicates").json()["groups"])
        restored = client.post(f"/api/v1/quarantine/{moved.json()['key']}/restore", headers=headers)
        assert restored.status_code == 200
        assert (music_dir / f"{marker}-1.mp3").read_bytes() == payload
        assert client.get("/api/v1/tracks", params={"q": marker}).json()["total"] == 2
        def timed_out_after_move(route: str, body: dict[str, str | int]):
            writer.post(route, json=body, headers={"Authorization": "Bearer test-writer-token"})
            raise HTTPException(503, "Writer timed out")
        monkeypatch.setattr(quarantine_api, "_writer_call", timed_out_after_move)
        assert client.post(f"/api/v1/quarantine/tracks/{ids[0]}", json={"reason": "duplicate", "keep_track_id": ids[1]}, headers=headers).status_code == 503
        pending = client.get("/api/v1/quarantine", headers=headers).json()["items"]
        key = next(item["key"] for item in pending if item["track_id"] == ids[0] and item["status"] == "pending")
        monkeypatch.setattr(quarantine_api, "_writer_call", lambda route, body: writer.post(route, json=body, headers={"Authorization": "Bearer test-writer-token"}))
        assert client.post(f"/api/v1/quarantine/{key}/retry", headers=headers).status_code == 200
        assert client.post(f"/api/v1/quarantine/{key}/restore", headers=headers).status_code == 200
    finally:
        client.put("/api/v1/quarantine/settings", json={"song_deletion_enabled": False, "ai_duplicate_suggestions_enabled": False}, headers=headers)
        get_settings.cache_clear()
