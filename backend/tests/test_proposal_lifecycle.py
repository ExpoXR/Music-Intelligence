"""Stale proposal invalidation and nonblocking bulk metadata writes."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import delete

from app.config import get_settings
from app.db import SessionLocal
from app.metadata import apply_tags, file_checksum
from app.models import MetadataProposal, ScanRun, Track


def _mp3(path: Path) -> None:
    subprocess.run(
        [shutil.which("ffmpeg"), "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
         "-t", "1", str(path)],
        check=True, capture_output=True,
    )


def _track(path: Path, music_dir: Path) -> int:
    with SessionLocal() as db:
        track = Track(relative_path=str(path.relative_to(music_dir)), filename=path.name,
                      parent_dir=".", extension=".mp3", size=path.stat().st_size,
                      mtime=path.stat().st_mtime, checksum=file_checksum(path), issues=[])
        db.add(track)
        db.commit()
        return track.id


def _proposal(track_id: int, state: str, path: Path) -> int:
    with SessionLocal() as db:
        row = MetadataProposal(track_id=track_id, source="musicbrainz", confidence=95,
                               proposed={"title": "New"}, evidence=[], original_size=path.stat().st_size,
                               original_checksum=file_checksum(path), status=state)
        db.add(row)
        db.commit()
        return row.id


def _clear_approved() -> None:
    with SessionLocal() as db:
        db.execute(delete(MetadataProposal).where(MetadataProposal.status == "approved"))
        db.commit()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_reanalysis_refreshes_file_and_discards_old_unapplied_proposals(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.api import tracks

    path = music_dir / "reanalyse.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    old_id = _proposal(track_id, "approved", path)
    history_id = _proposal(track_id, "applied", path)
    rejected_id = _proposal(track_id, "rejected", path)
    apply_tags(path, {"title": "Changed externally"})

    async def no_match(*_args: object, **_kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(best=None, resolved=False, to_dict=lambda: {})

    monkeypatch.setattr(tracks, "identify_track", no_match)
    settings = get_settings()
    prior_mode = settings.ai_mode
    settings.ai_mode = "no_ai"
    try:
        with SessionLocal() as db:
            track = db.get(Track, track_id)
            result = asyncio.run(tracks.analyse_one(track, db))
            assert result["proposal"] is None
            assert db.get(MetadataProposal, old_id) is None
            assert db.get(MetadataProposal, history_id) is not None
            assert db.get(MetadataProposal, rejected_id) is not None
            assert track.title == "Changed externally"
            assert track.checksum == file_checksum(path)
    finally:
        settings.ai_mode = prior_mode
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_reanalysis_rejects_file_change_during_provider_call(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.api import tracks

    path = music_dir / "race.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)

    async def change_during_search(*_args: object, **_kwargs: object) -> SimpleNamespace:
        apply_tags(path, {"title": "Changed mid-analysis"})
        return SimpleNamespace(best=None, resolved=False, to_dict=lambda: {})

    monkeypatch.setattr(tracks, "identify_track", change_during_search)
    settings = get_settings()
    prior_mode = settings.ai_mode
    settings.ai_mode = "no_ai"
    try:
        with SessionLocal() as db:
            track = db.get(Track, track_id)
            with pytest.raises(HTTPException, match="Track changed during analysis"):
                asyncio.run(tracks.analyse_one(track, db))
            assert track.title == "Changed mid-analysis"
            assert track.checksum == file_checksum(path)
    finally:
        settings.ai_mode = prior_mode
        path.unlink(missing_ok=True)


def test_analysis_does_not_create_unwritable_flac_proposal(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.api import tracks
    from app.providers.base import Candidate

    path = music_dir / "unsupported.flac"
    path.write_bytes(b"not parsed by current scanner")
    with SessionLocal() as db:
        track = Track(relative_path=path.name, filename=path.name, parent_dir=".", extension=".flac",
                      size=path.stat().st_size, mtime=path.stat().st_mtime,
                      checksum=file_checksum(path), issues=["unsupported_format"])
        db.add(track)
        db.commit()
        track_id = track.id

    async def resolved(*_args: object, **_kwargs: object) -> SimpleNamespace:
        best = SimpleNamespace(candidate=Candidate(source="musicbrainz", title="Found"),
                               score=SimpleNamespace(score=95, evidence=[]))
        return SimpleNamespace(best=best, resolved=True, to_dict=lambda: {})

    monkeypatch.setattr(tracks, "identify_track", resolved)
    settings = get_settings()
    prior_mode = settings.ai_mode
    settings.ai_mode = "no_ai"
    try:
        with SessionLocal() as db:
            result = asyncio.run(tracks.analyse_one(db.get(Track, track_id), db))
            assert result["proposal"] is None
            assert db.query(MetadataProposal).filter_by(track_id=track_id).count() == 0
    finally:
        settings.ai_mode = prior_mode
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_successful_write_discards_other_unapplied_proposals(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app import metadata

    path = music_dir / "siblings.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    applied_id = _proposal(track_id, "approved", path)
    stale_id = _proposal(track_id, "approved", path)
    settings = get_settings()
    previous = settings.metadata_write_enabled
    settings.metadata_write_enabled = True
    monkeypatch.setattr(metadata, "_writer_write", lambda *_args: apply_tags(path, {"title": "New"}))
    try:
        with SessionLocal() as db:
            metadata.apply_proposal(db, db.get(MetadataProposal, applied_id), db.get(Track, track_id))
            assert db.get(MetadataProposal, applied_id).status == "applied"
            assert db.get(MetadataProposal, stale_id) is None
    finally:
        settings.metadata_write_enabled = previous
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_rollback_discards_proposals_for_changed_file(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app import metadata

    path = music_dir / "rollback.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    applied_id = _proposal(track_id, "approved", path)
    monkeypatch.setattr(metadata, "_writer_write", lambda _path, values, *_args: apply_tags(path, values))
    settings = get_settings()
    previous = settings.metadata_write_enabled
    settings.metadata_write_enabled = True
    try:
        with SessionLocal() as db:
            metadata.apply_proposal(db, db.get(MetadataProposal, applied_id), db.get(Track, track_id))
            stale_id = _proposal(track_id, "approved", path)
            metadata.rollback_proposal(db, db.get(MetadataProposal, applied_id), db.get(Track, track_id))
            assert db.get(MetadataProposal, stale_id) is None
    finally:
        settings.metadata_write_enabled = previous
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_scan_discards_proposals_when_file_changes(client, music_dir: Path) -> None:  # noqa: ANN001
    from app.scanner import run_scan

    path = music_dir / "rescan.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    old_id = _proposal(track_id, "approved", path)
    history_id = _proposal(track_id, "applied", path)
    apply_tags(path, {"title": "Updated"})
    os.utime(path, None)
    with SessionLocal() as db:
        run = ScanRun()
        db.add(run)
        db.commit()
        scan_id = run.id
    try:
        run_scan(scan_id)
        with SessionLocal() as db:
            assert db.get(ScanRun, scan_id).status == "completed"
            assert db.get(Track, track_id).title == "Updated"
            assert db.get(MetadataProposal, old_id) is None
            assert db.get(MetadataProposal, history_id) is not None
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_manual_correction_replaces_other_unapplied_proposals(client, music_dir: Path) -> None:  # noqa: ANN001
    path = music_dir / "correct.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    edit_id = _proposal(track_id, "approved", path)
    old_id = _proposal(track_id, "proposed", path)
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.patch(f"/api/v1/changes/{edit_id}",
                                json={"title": "Correct", "artist": None, "album": None},
                                headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        with SessionLocal() as db:
            assert db.get(MetadataProposal, edit_id).status == "proposed"
            assert db.get(MetadataProposal, old_id) is None
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_manual_proposal_for_changed_track_preserves_history(client, music_dir: Path) -> None:  # noqa: ANN001
    path = music_dir / "changed.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    history_id = _proposal(track_id, "applied", path)
    _proposal(track_id, "approved", path)
    apply_tags(path, {"title": "Current title"})
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post(f"/api/v1/changes/manual/{track_id}",
                               json={"title": "Correct title", "artist": "Correct artist", "album": None},
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 201
        assert response.json()["status"] == "proposed"
        with SessionLocal() as db:
            proposal = db.get(MetadataProposal, response.json()["id"])
            track = db.get(Track, track_id)
            assert track.title == "Current title"
            assert proposal.proposed == {"title": "Correct title", "artist": "Correct artist", "album": None}
            assert proposal.original_checksum == track.checksum == file_checksum(path)
            assert db.get(MetadataProposal, history_id) is not None
            assert db.query(MetadataProposal).filter_by(track_id=track_id, status="approved").count() == 0
    finally:
        path.unlink(missing_ok=True)


def test_manual_proposal_requires_auth_and_mp3(client, music_dir: Path) -> None:  # noqa: ANN001
    path = music_dir / "manual-unsupported.flac"
    path.write_bytes(b"not an mp3")
    track_id = _track(path, music_dir)
    with SessionLocal() as db:
        db.get(Track, track_id).extension = ".flac"
        db.commit()
    values = {"title": "Manual", "artist": None, "album": None}
    try:
        assert client.post(f"/api/v1/changes/manual/{track_id}", json=values).status_code == 401
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post(f"/api/v1/changes/manual/{track_id}", json=values,
                               headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 409
        with SessionLocal() as db:
            assert db.query(MetadataProposal).filter_by(track_id=track_id).count() == 0
    finally:
        path.unlink(missing_ok=True)


def test_cleanup_discards_stale_indexed_proposals_but_keeps_history(client, music_dir: Path) -> None:  # noqa: ANN001
    from app.proposals import prune_outdated

    path = music_dir / "indexed.mp3"
    path.write_bytes(b"indexed fixture")
    track_id = _track(path, music_dir)
    old_id = _proposal(track_id, "approved", path)
    history_id = _proposal(track_id, "applied", path)
    try:
        with SessionLocal() as db:
            db.get(Track, track_id).checksum = "changed"
            db.commit()
            assert prune_outdated(db) == 1
            db.commit()
            assert db.get(MetadataProposal, old_id) is None
            assert db.get(MetadataProposal, history_id) is not None
    finally:
        path.unlink(missing_ok=True)


def test_cleanup_discards_old_unwritable_proposal(client, music_dir: Path) -> None:  # noqa: ANN001
    from app.proposals import prune_outdated

    path = music_dir / "old.flac"
    path.write_bytes(b"unsupported")
    with SessionLocal() as db:
        track = Track(relative_path=path.name, filename=path.name, parent_dir=".", extension=".flac",
                      size=path.stat().st_size, mtime=path.stat().st_mtime,
                      checksum=file_checksum(path), issues=["unsupported_format"])
        db.add(track)
        db.commit()
        track_id = track.id
    proposal_id = _proposal(track_id, "approved", path)
    try:
        with SessionLocal() as db:
            assert prune_outdated(db) == 1
            db.commit()
            assert db.get(MetadataProposal, proposal_id) is None
    finally:
        path.unlink(missing_ok=True)


def test_bulk_apply_returns_job_before_writes_finish(client, music_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: ANN001
    from app.api import changes

    _clear_approved()
    path = music_dir / "job.mp3"
    path.write_bytes(b"job fixture")
    track_id = _track(path, music_dir)
    proposal_id = _proposal(track_id, "approved", path)
    release = threading.Event()
    started = threading.Event()

    def slow_apply(db, proposal, _track) -> None:  # noqa: ANN001
        started.set()
        assert release.wait(5)
        proposal.status = "applied"
        db.commit()

    monkeypatch.setattr(changes, "apply_proposal", slow_apply)
    settings = get_settings()
    previous = settings.metadata_write_enabled
    settings.metadata_write_enabled = True
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        response = client.post("/api/v1/changes/apply-approved", headers=headers)
        assert response.status_code == 202
        job_id = response.json()["id"]
        assert started.wait(2)
        assert client.get(f"/api/v1/changes/apply-runs/{job_id}").json()["status"] == "running"
        assert client.post("/api/v1/changes/apply-approved", headers=headers).status_code == 409
        release.set()
        for _ in range(50):
            run = client.get(f"/api/v1/changes/apply-runs/{job_id}").json()
            if run["status"] == "completed":
                break
            time.sleep(0.02)
        assert run["status"] == "completed"
        assert run["applied"] == 1 and run["processed"] == 1
        with SessionLocal() as db:
            assert db.get(MetadataProposal, proposal_id).status == "applied"
    finally:
        release.set()
        settings.metadata_write_enabled = previous
        path.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_bulk_apply_skips_stale_proposal_without_writing(client, music_dir: Path) -> None:  # noqa: ANN001
    _clear_approved()
    path = music_dir / "stale-job.mp3"
    _mp3(path)
    track_id = _track(path, music_dir)
    proposal_id = _proposal(track_id, "approved", path)
    apply_tags(path, {"title": "Changed externally"})
    settings = get_settings()
    previous = settings.metadata_write_enabled
    settings.metadata_write_enabled = True
    try:
        token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
        response = client.post("/api/v1/changes/apply-approved", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 202
        for _ in range(50):
            run = client.get(f"/api/v1/changes/apply-runs/{response.json()['id']}").json()
            if run["status"] == "completed":
                break
            time.sleep(0.02)
        assert run["status"] == "completed"
        assert run["applied"] == 0 and run["skipped"] == 1 and run["failed"] == 0
        with SessionLocal() as db:
            assert db.get(MetadataProposal, proposal_id) is None
    finally:
        settings.metadata_write_enabled = previous
        path.unlink(missing_ok=True)
