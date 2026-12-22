"""Local fingerprint duplicate detection never edits music files."""

import hashlib

from sqlalchemy import delete


def test_audio_scan_requires_login_and_duplicates_are_readable(client):  # noqa: ANN001
    assert client.post("/api/v1/audio/scans").status_code == 401
    response = client.get("/api/v1/audio/duplicates")
    assert response.status_code == 200
    assert response.json() == {"count": 0, "groups": []}


def test_audio_duplicates_group_tag_variants_and_reuse_cache(client, music_dir, monkeypatch):  # noqa: ANN001
    from app.audio_intelligence import run_audio_scan
    from app.db import SessionLocal
    from app.fingerprinting import Fingerprint
    from app.models import AudioFingerprintRun, Track

    paths = [music_dir / "audio-candidate-outlier.mp3", music_dir / "audio-candidate-a.mp3",
             music_dir / "audio-candidate-b.mp3"]
    for path, content in zip(paths, (b"other audio", b"tag a + audio", b"tag b + audio"), strict=True):
        path.write_bytes(content)
    with SessionLocal() as db:
        tracks = [Track(relative_path=path.name, filename=path.name, parent_dir=".",
                        extension=".mp3", size=path.stat().st_size, mtime=path.stat().st_mtime,
                        checksum=hashlib.sha256(path.read_bytes()).hexdigest(), issues=[])
                  for path in paths]
        db.add_all(tracks)
        db.add(AudioFingerprintRun())
        db.commit()
        ids = [track.id for track in tracks]
        run_id = db.query(AudioFingerprintRun.id).order_by(AudioFingerprintRun.id.desc()).first()[0]
    monkeypatch.setattr("app.audio_intelligence.compute_fingerprint",
                        lambda path: Fingerprint(duration=180 if "outlier" in path else 120,
                                                 fingerprint="same recording"))
    second_id = 0
    try:
        run_audio_scan(run_id)
        groups = client.get("/api/v1/audio/duplicates").json()["groups"]
        assert any({track["id"] for track in group["tracks"]} == set(ids[1:]) for group in groups)
        with SessionLocal() as db:
            second = AudioFingerprintRun()
            db.add(second)
            db.commit()
            second_id = second.id
        run_audio_scan(second_id)
        with SessionLocal() as db:
            assert db.get(AudioFingerprintRun, second_id).skipped == 3
    finally:
        with SessionLocal() as db:
            db.execute(delete(Track).where(Track.id.in_(ids)))
            db.execute(delete(AudioFingerprintRun).where(AudioFingerprintRun.id.in_((run_id, second_id))))
            db.commit()
        for path in paths:
            path.unlink(missing_ok=True)
