"""Phase 5 checks: proposal review and safe MP3 tag writes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from app.metadata import apply_tags, audio_checksum, file_checksum


FFMPEG = shutil.which("ffmpeg")


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg unavailable")
def test_mp3_tag_write_preserves_audio_payload(tmp_path: Path) -> None:
    path = tmp_path / "track.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", str(path)],
        check=True,
        capture_output=True,
    )
    from mutagen.easyid3 import EasyID3

    existing = EasyID3(str(path))
    existing["genre"] = ["Jazz"]
    existing.save(str(path))
    before = audio_checksum(path)
    apply_tags(path, {"title": "New title", "artist": "Artist"})

    assert audio_checksum(path) == before
    assert EasyID3(str(path))["title"] == ["New title"]
    assert EasyID3(str(path))["genre"] == ["Jazz"]
    assert file_checksum(path) != ""
    apply_tags(path, {"artist": None})
    assert "artist" not in EasyID3(str(path))
    assert audio_checksum(path) == before


def test_proposal_review_endpoints(client) -> None:  # noqa: ANN001
    from app.db import SessionLocal
    from app.models import MetadataProposal, Track

    with SessionLocal() as db:
        track = Track(
            relative_path="review/song.mp3",
            filename="song.mp3",
            parent_dir="review",
            extension=".mp3",
            size=1,
            mtime=1.0,
            checksum="checksum",
            title="Old",
            artist="Artist",
            issues=["missing_album"],
        )
        db.add(track)
        db.flush()
        proposal = MetadataProposal(
            track_id=track.id,
            source="musicbrainz",
            confidence=95,
            proposed={"title": "New"},
            evidence=[],
            original_size=1,
            original_checksum="checksum",
        )
        db.add(proposal)
        db.commit()
        proposal_id = proposal.id

    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    listed = client.get("/api/v1/changes", params={"status": "proposed"})
    assert listed.status_code == 200 and listed.json()[0]["id"] == proposal_id
    assert client.post(f"/api/v1/changes/{proposal_id}/approve", headers=headers).status_code == 200
    assert client.post(f"/api/v1/changes/{proposal_id}/approve", headers=headers).status_code == 409
    assert client.post("/api/v1/changes/apply-approved", headers=headers).status_code == 409
    assert client.post("/api/v1/analyses", json={"auto_apply": True}, headers=headers).status_code == 409
    assert client.get("/api/v1/analyses/latest").json() is None


def test_bulk_review_only_changes_proposed(client) -> None:  # noqa: ANN001
    from app.db import SessionLocal
    from app.models import MetadataProposal, Track

    with SessionLocal() as db:
        track = Track(relative_path="bulk/song.mp3", filename="song.mp3", parent_dir="bulk",
                      extension=".mp3", size=1, mtime=1.0, issues=[])
        db.add(track)
        db.flush()
        for state in ("proposed", "proposed", "approved", "applied"):
            db.add(MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                    proposed={"title": "Song"}, evidence=[], original_size=1,
                                    original_checksum="checksum", status=state))
        db.commit()
        ids = [row.id for row in db.query(MetadataProposal).filter_by(track_id=track.id).order_by(MetadataProposal.id)]

    assert client.post("/api/v1/changes/approve-all").status_code == 401
    assert client.post("/api/v1/changes/reject-all").status_code == 401
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/v1/changes/approve-all", headers=headers).json() == {"updated": 2}
    with SessionLocal() as db:
        assert [db.get(MetadataProposal, id).status for id in ids] == ["approved", "approved", "approved", "applied"]
        assert all(db.get(MetadataProposal, id).reviewed_at for id in ids[:2])
        db.get(MetadataProposal, ids[0]).status = "proposed"
        db.commit()
    assert client.post("/api/v1/changes/reject-all", headers=headers).json() == {"updated": 1}
    with SessionLocal() as db:
        assert [db.get(MetadataProposal, id).status for id in ids] == ["rejected", "approved", "approved", "applied"]


def test_manual_metadata_edit_requires_new_approval(client) -> None:  # noqa: ANN001
    from app.db import SessionLocal
    from app.models import MetadataProposal, Track

    with SessionLocal() as db:
        track = Track(relative_path="manual/song.mp3", filename="song.mp3", parent_dir="manual",
                      extension=".mp3", size=1, mtime=1.0, issues=[])
        db.add(track)
        db.flush()
        proposal = MetadataProposal(track_id=track.id, source="musicbrainz", confidence=95,
                                    proposed={"title": "Wrong", "artist": "Wrong", "album": "Wrong", "year": 2000},
                                    evidence=[{"field": "title", "detail": "verified"}],
                                    original_size=1, original_checksum="checksum", status="approved")
        db.add(proposal)
        db.commit()
        proposal_id = proposal.id

    path = f"/api/v1/changes/{proposal_id}"
    values = {"title": " Correct title ", "artist": " Correct artist ", "album": ""}
    assert client.patch(path, json=values).status_code == 401
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assert client.patch(path, json={**values, "title": "   "}, headers=headers).status_code == 422
    assert client.patch(path, json={**values, "genre": "Jazz"}, headers=headers).status_code == 422
    edited = client.patch(path, json=values, headers=headers)
    assert edited.status_code == 200
    body = edited.json()
    assert body["status"] == "proposed" and body["source"] == "manual"
    assert body["confidence"] == 0 and body["evidence"] == []
    assert body["proposed"] == {"title": "Correct title", "artist": "Correct artist", "album": None, "year": 2000}
    assert client.post(f"{path}/apply", headers=headers).status_code == 409
    with SessionLocal() as db:
        assert db.get(MetadataProposal, proposal_id).reviewed_at is None
        db.get(MetadataProposal, proposal_id).status = "applied"
        db.commit()
    assert client.patch(path, json=values, headers=headers).status_code == 409


@pytest.mark.skipif(FFMPEG is None, reason="ffmpeg unavailable")
def test_private_writer_auth_integrity_and_path(music_dir: Path) -> None:
    from fastapi.testclient import TestClient
    from mutagen.easyid3 import EasyID3

    from app.config import get_settings
    from app.writer import app

    path = music_dir / "writer-check.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", str(path)],
        check=True, capture_output=True,
    )
    settings = get_settings()
    previous = settings.writer_token
    settings.writer_token = "test-writer-token"
    try:
        body = {"relative_path": path.name, "values": {"title": "Verified"},
                "original_size": path.stat().st_size, "original_checksum": file_checksum(path)}
        with TestClient(app) as client:
            assert client.post("/write", json=body).status_code == 403
            headers = {"Authorization": "Bearer test-writer-token"}
            assert client.post("/write", json={**body, "relative_path": "../other.mp3"}, headers=headers).status_code == 409
            assert client.post("/write", json={**body, "original_checksum": "0" * 64}, headers=headers).status_code == 409
            assert client.post("/write", json=body, headers=headers).status_code == 200
            assert EasyID3(str(path))["title"] == ["Verified"]
            assert client.post("/write", json=body, headers=headers).status_code == 409
    finally:
        settings.writer_token = previous
        path.unlink(missing_ok=True)


def test_auto_apply_requires_separate_enablement(client, music_dir: Path) -> None:  # noqa: ANN001
    from app.config import get_settings
    from app.db import SessionLocal
    from app.models import Track

    path = music_dir / "auto-gate.mp3"
    path.write_bytes(b"not played or modified")
    with SessionLocal() as db:
        db.add(Track(relative_path=path.name, filename=path.name, parent_dir="", extension=".mp3",
                     size=path.stat().st_size, mtime=path.stat().st_mtime, issues=[]))
        db.commit()
    settings = get_settings()
    previous_write, previous_auto = settings.metadata_write_enabled, settings.auto_apply_enabled
    settings.metadata_write_enabled = True
    settings.auto_apply_enabled = False
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post("/api/v1/analyses", json={"auto_apply": True},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 409
    finally:
        settings.metadata_write_enabled, settings.auto_apply_enabled = previous_write, previous_auto
        path.unlink(missing_ok=True)
