"""Phase 2 scanner checks. Pure issue-detection always runs; the scan integration
test generates real MP3s with ffmpeg and skips if ffmpeg/libmp3lame is unavailable."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from app.scanner import TrackMeta, detect_issues

FFMPEG = shutil.which("ffmpeg")


# --- pure logic (no audio, no DB) ---

def test_detect_issues_flags_everything_missing():
    issues = detect_issues("Track001.mp3", TrackMeta())
    assert set(issues) == {"missing_title", "missing_artist", "missing_album", "missing_artwork", "generic_filename"}


def test_detect_issues_clean_track():
    meta = TrackMeta(title="Kan Ana Tahoun", artist="Fairuz", album="Legends", has_artwork=True)
    assert detect_issues("Fairuz - Kan Ana Tahoun.mp3", meta) == []


def test_generic_filename_patterns():
    for name in ("audio_20200101.mp3", "unknown.mp3", "42.mp3", "untitled.mp3"):
        assert "generic_filename" in detect_issues(name, TrackMeta(title="x", artist="y", album="z", has_artwork=True))


# --- integration: real scan over generated files ---

def _make_mp3(path, **tags):
    subprocess.run(
        [FFMPEG, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "1", str(path)],
        check=True, capture_output=True,
    )
    if tags:
        from mutagen.easyid3 import EasyID3
        from mutagen.mp3 import MP3
        try:
            audio = EasyID3(str(path))
        except Exception:  # noqa: BLE001
            m = MP3(str(path))
            m.add_tags()
            m.save()
            audio = EasyID3(str(path))
        for k, v in tags.items():
            audio[k] = v
        audio.save()


@pytest.fixture()
def _library(music_dir):
    if FFMPEG is None:
        pytest.skip("ffmpeg not available")
    for p in music_dir.glob("**/*"):
        if p.is_file() or p.is_symlink():
            p.unlink()
    (music_dir / "Fairuz").mkdir(exist_ok=True)
    try:
        _make_mp3(music_dir / "Fairuz" / "01 - كان عنا طاحون.mp3",
                  title="كان عنا طاحون", artist="فيروز", album="Legends")
        _make_mp3(music_dir / "Track001.mp3")  # no tags -> several issues
    except subprocess.CalledProcessError:
        pytest.skip("ffmpeg cannot encode mp3 (no libmp3lame)")
    # Unsupported-format placeholder + an escaping symlink that must be ignored.
    (music_dir / "song.flac").write_bytes(b"not really flac")
    outside = music_dir.parent / "outside-secret.mp3"
    outside.write_bytes(b"x")
    link = music_dir / "escape.mp3"
    if not link.exists():
        link.symlink_to(outside)
    return music_dir


def test_scan_populates_library(client, _library):
    from app.db import SessionLocal
    from app.models import ScanRun
    from app.scanner import run_scan

    with SessionLocal() as db:
        run = ScanRun(status="running")
        db.add(run)
        db.commit()
        rid = run.id
    run_scan(rid)  # synchronous for a deterministic assertion

    with SessionLocal() as db:
        done = db.get(ScanRun, rid)
        assert done.status == "completed"
        assert done.files_new >= 3  # 2 mp3 + 1 flac placeholder
        assert done.errors == 0

    # Arabic metadata round-tripped through the API.
    page = client.get("/api/v1/tracks", params={"q": "فيروز"}).json()
    assert page["total"] == 1
    assert page["items"][0]["artist"] == "فيروز"

    # The untagged generic file is flagged.
    generic = client.get("/api/v1/tracks", params={"q": "Track001"}).json()["items"][0]
    assert "missing_title" in generic["issues"] and "generic_filename" in generic["issues"]

    # Unsupported format recorded, not parsed.
    flac = client.get("/api/v1/tracks", params={"q": "song.flac"}).json()["items"][0]
    assert flac["issues"] == ["unsupported_format"]

    # Escaping symlink never scanned.
    assert client.get("/api/v1/tracks", params={"q": "escape"}).json()["total"] == 0

    stats = client.get("/api/v1/library/statistics").json()
    assert stats["total_tracks"] >= 3
    assert stats["total_artists"] >= 1

    csv_resp = client.get("/api/v1/reports", params={"format": "csv"})
    assert csv_resp.status_code == 200
    assert "relative_path" in csv_resp.text


def test_scan_requires_auth(client):
    assert client.post("/api/v1/scans").status_code == 401
