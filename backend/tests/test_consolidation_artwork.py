"""Phase 6 checks: name consolidation, re-analysis scope, artwork endpoints.
Offline — external HTTP is mocked (plan §27)."""

from __future__ import annotations

import base64
import shutil
import subprocess

import pytest
from sqlalchemy import delete, func, select

from app import consolidation
from app import artwork
from app.models import DismissedMergeGroup, MetadataProposal, NameMergeDecision, Track

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(autouse=True)
def isolate_phase6_rows():
    from app.db import SessionLocal, init_db

    init_db()
    tables = (Track, NameMergeDecision, DismissedMergeGroup)
    with SessionLocal() as db:
        before = {table: db.scalar(select(func.coalesce(func.max(table.id), 0))) for table in tables}
    yield
    with SessionLocal() as db:
        for table in tables:
            db.execute(delete(table).where(table.id > before[table]))
        db.commit()


def _add_track(db, path: str, *, artist: str | None = None, album: str | None = None,
               ext: str = ".mp3", title: str = "Song") -> Track:
    track = Track(relative_path=path, filename=path.rsplit("/", 1)[-1], parent_dir=path.rsplit("/", 1)[0],
                  extension=ext, size=10, mtime=1.0, checksum="0" * 64,
                  title=title, artist=artist, album=album, issues=[])
    db.add(track)
    db.commit()
    db.refresh(track)
    return track


def _login(client) -> dict:
    resp = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


# --- normalization & clustering (pure) ---

def test_normalize_strips_case_articles_and_noise():
    assert consolidation.normalize_name("THE Beatles") == "beatles"
    assert consolidation.normalize_name("AC/DC") == "ac dc"
    assert consolidation.normalize_name("Dark Side of the Moon (Remastered 2011)") == "dark side of moon"
    assert consolidation.normalize_name("Artist feat. Guest") == "artist"
    assert consolidation.normalize_name("The The") == "the"


def test_build_groups_clusters_case_variants():
    counts = [("The Beatles", 10), ("the beatles", 4), ("BEATLES", 2), ("Queen", 7)]
    groups = consolidation.build_groups(counts, "artist")
    assert len(groups) == 1
    group = groups[0]
    assert group["track_count"] == 16
    assert group["suggested"] == "The Beatles"
    assert {v["name"] for v in group["variants"]} == {"The Beatles", "the beatles", "BEATLES"}


def test_build_groups_fuzzy_and_prefix():
    counts = [("Deep Purple", 5), ("Deep Purple Band", 2), ("Radiohead", 9), ("Radioheads", 1)]
    groups = consolidation.build_groups(counts, "artist")
    names = {frozenset(v["name"] for v in g["variants"]) for g in groups}
    assert frozenset({"Deep Purple", "Deep Purple Band"}) in names
    assert frozenset({"Radiohead", "Radioheads"}) in names


def test_build_groups_keeps_distinct_names_separate():
    counts = [("Queen", 5), ("Queen Bey", 3), ("Pink Floyd", 2)]
    groups = consolidation.build_groups(counts, "artist")
    assert groups == []


def test_build_groups_respects_dismissed():
    counts = [("Metallica", 5), ("METALLICA", 3)]
    groups = consolidation.build_groups(counts, "artist", dismissed_keys={"metallica,metallica"})
    assert groups == []


def test_suggest_canonical_prefers_mixed_case_on_tie():
    assert consolidation.suggest_canonical([("metallica", 3), ("Metallica", 3)]) == "Metallica"


# --- API: groups, merge -> proposals, dismiss, remove ---

def test_consolidation_requires_auth(client):
    assert client.get("/api/v1/consolidation/artists").status_code == 200
    assert client.post("/api/v1/consolidation/artist/merge",
                       json={"canonical": "X", "variants": ["x"]}).status_code == 401


def test_artist_merge_creates_proposals_per_track(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        _add_track(db, "a/one.mp3", artist="The Beatles", album="Abbey Road")
        _add_track(db, "a/two.mp3", artist="the beatles", album="Abbey Road")
        _add_track(db, "a/three.flac", artist="BEATLES", album="Abbey Road", ext=".flac")

    auth = _login(client)
    body = client.get("/api/v1/consolidation/artists").json()
    assert body["groups"], "expected at least one artist group"

    resp = client.post("/api/v1/consolidation/artist/merge",
                       json={"canonical": "The Beatles", "variants": ["the beatles", "BEATLES"]},
                       headers=auth)
    assert resp.status_code == 201
    assert resp.json()["proposals_created"] == 2  # MP3s only; FLAC excluded

    with SessionLocal() as db:
        proposals = db.query(MetadataProposal).filter(
            MetadataProposal.source == "merge:artist").all()
        assert len(proposals) == 2
        assert all(p.proposed == {"artist": "The Beatles"} for p in proposals)
        assert db.query(NameMergeDecision).count() == 1

    # The group disappears from the suggestions after merging.
    body2 = client.get("/api/v1/consolidation/artists").json()
    assert body2["merge_status"]["covered"] >= 2


def test_merge_decision_can_be_removed(client):
    from app.db import SessionLocal

    auth = _login(client)
    resp = client.post("/api/v1/consolidation/album/merge",
                       json={"canonical": "Ok Computer", "variants": ["ok computer"],
                             "artist_scope": "Radiohead"}, headers=auth)
    assert resp.status_code == 201
    decision_id = resp.json()["id"]
    assert client.delete(f"/api/v1/consolidation/album/merges/{decision_id}",
                         headers=auth).status_code == 204


def test_album_merge_is_scoped_to_album_artist(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        wanted = _add_track(db, "a/a.mp3", artist="Singer", album="Greatest Hit", title="A")
        _add_track(db, "b/b.mp3", artist="Other", album="Greatest Hit", title="B")
        _add_track(db, "a/c.mp3", artist="Singer", album="Greatest Hits", title="C")
    groups = client.get("/api/v1/consolidation/albums").json()["groups"]
    assert any(g["artist_name"] == "Singer" for g in groups)
    auth = _login(client)
    response = client.post("/api/v1/consolidation/album/merge", headers=auth,
                           json={"canonical": "Greatest Hits", "variants": ["Greatest Hit"],
                                 "artist_scope": "Singer"})
    assert response.status_code == 201 and response.json()["proposals_created"] == 1
    with SessionLocal() as db:
        proposals = db.scalars(select(MetadataProposal).where(
            MetadataProposal.source == "merge:album")).all()
        assert {p.track_id for p in proposals} == {wanted.id}


def test_dismiss_group(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        _add_track(db, "d/one.mp3", artist="Faith No Mor", album="x")
        _add_track(db, "d/two.mp3", artist="Faith No More", album="x")

    auth = _login(client)
    groups = client.get("/api/v1/consolidation/artists").json()["groups"]
    group = next(g for g in groups if "Faith No More" in [v["name"] for v in g["variants"]])
    resp = client.post("/api/v1/consolidation/artist/dismiss",
                       json={"members_key": group["members_key"]}, headers=auth)
    assert resp.status_code == 201
    groups2 = client.get("/api/v1/consolidation/artists").json()["groups"]
    assert group["members_key"] not in {g["members_key"] for g in groups2}


def test_unknown_field_404(client):
    assert client.get("/api/v1/consolidation/songwriter").status_code == 404


# --- re-analysis scope (Step B) ---

def test_force_all_scope_includes_every_mp3(client):
    from app.db import SessionLocal
    from app.review_state import eligible_track_ids

    with SessionLocal() as db:
        before = set(eligible_track_ids(db, "force_all"))
        added = set()
        for i in range(3):
            added.add(_add_track(db, f"f/{i}.mp3", artist="A", album="B").id)
        _add_track(db, "f/skip.flac", artist="A", album="B", ext=".flac")
        ids = set(eligible_track_ids(db, "force_all"))
        assert ids == before | added

    body = client.get("/api/v1/analyses/eligibility").json()
    assert "force_all" in body and body["force_all"] == len(ids)


# --- artwork (Step D) ---

def test_artwork_missing_returns_404(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        track = _add_track(db, "art/missing.mp3")
    assert client.get(f"/api/v1/tracks/{track.id}/artwork").status_code == 401
    auth = _login(client)
    assert client.get(f"/api/v1/tracks/{track.id}/artwork", headers=auth).status_code == 404


def test_artwork_upload_validates_and_caches(client, music_dir):
    from app.db import SessionLocal

    music_dir.mkdir(parents=True, exist_ok=True)
    (music_dir / "art").mkdir(exist_ok=True)
    (music_dir / "art" / "one.mp3").write_bytes(b"not really an mp3 but indexed")
    with SessionLocal() as db:
        track = _add_track(db, "art/one.mp3")

    auth = _login(client)
    bad = client.post(f"/api/v1/tracks/{track.id}/artwork/upload", headers=auth,
                      files={"file": ("x.txt", b"hello", "text/plain")})
    assert bad.status_code == 422

    ok = client.post(f"/api/v1/tracks/{track.id}/artwork/upload", headers=auth,
                     files={"file": ("cover.png", PNG_1PX, "image/png")})
    assert ok.status_code == 200
    assert ok.json()["has_artwork"] and ok.json()["source"] == "upload"
    assert ok.json()["embedded_in_file"] is False  # writes disabled by default
    assert client.get(f"/api/v1/tracks/{track.id}/artwork/status").status_code == 401
    assert client.get(f"/api/v1/tracks/{track.id}/artwork/status", headers=auth).json()["has_artwork"]

    got = client.get(f"/api/v1/tracks/{track.id}/artwork", headers=auth)
    assert got.status_code == 200 and got.content == PNG_1PX
    assert got.headers["content-type"] == "image/png"

    removed = client.delete(f"/api/v1/tracks/{track.id}/artwork", headers=auth)
    assert removed.status_code == 204
    assert not client.get(f"/api/v1/tracks/{track.id}/artwork/status", headers=auth).json()["has_artwork"]
    assert client.get(f"/api/v1/tracks/{track.id}/artwork", headers=auth).status_code == 404


def test_artwork_fetch_rejects_non_caa_urls(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        track = _add_track(db, "art/two.mp3", artist="A", album="B")
    auth = _login(client)
    resp = client.post(f"/api/v1/tracks/{track.id}/artwork/fetch?front_url=https://evil.example/x.jpg",
                       headers=auth)
    assert resp.status_code == 422


def test_caa_url_rejects_host_confusion():
    release = "12345678-1234-1234-1234-123456789abc"
    valid = f"https://coverartarchive.org/release-group/{release}/front-500"
    assert artwork.valid_caa_url(valid)
    assert not artwork.valid_caa_url(valid.replace(".org/", ".org.evil.example/"))
    assert not artwork.valid_caa_url(valid.replace("https:", "http:"))
    assert not artwork.valid_caa_url(valid + "?url=http://localhost/")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_artwork_edit_preserves_audio(tmp_path):
    from app.metadata import audio_checksum

    path = tmp_path / "cover.mp3"
    subprocess.run([shutil.which("ffmpeg"), "-y", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "1", str(path)],
                   check=True, capture_output=True)
    before = audio_checksum(path)
    artwork.write_embedded_artwork(path, PNG_1PX, "image/png")
    assert artwork.extract_embedded(path) == (PNG_1PX, "image/png")
    assert audio_checksum(path) == before
    artwork.remove_embedded_artwork(path)
    assert artwork.extract_embedded(path) is None
    assert audio_checksum(path) == before


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg unavailable")
def test_artwork_writer_failure_keeps_cache_and_success_can_rollback(client, music_dir, monkeypatch):
    from app.config import get_settings
    from app.db import SessionLocal
    from app.metadata import file_checksum
    from app.models import ArtworkBackup

    path = music_dir / "art" / "rollback.mp3"
    path.parent.mkdir(exist_ok=True)
    subprocess.run([shutil.which("ffmpeg"), "-y", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono", "-t", "1", str(path)],
                   check=True, capture_output=True)
    old, new = PNG_1PX, PNG_1PX + b"second image"
    artwork.write_embedded_artwork(path, old, "image/png")
    with SessionLocal() as db:
        track = _add_track(db, "art/rollback.mp3")
    auth = _login(client)
    url = f"/api/v1/tracks/{track.id}/artwork"
    assert client.get(url, headers=auth).content == old
    settings = get_settings()
    before = (settings.metadata_write_enabled, settings.writer_url, settings.writer_token)
    settings.metadata_write_enabled = True
    settings.writer_url = "http://writer.test"
    settings.writer_token = "test-token"

    def failed_writer(_track, _values, _size, _checksum):  # noqa: ANN001
        raise ValueError("writer refused")

    try:
        monkeypatch.setattr("app.api.artwork._writer_write", failed_writer)
        response = client.post(f"{url}/upload", headers=auth,
                               files={"file": ("new.png", new, "image/png")})
        assert response.status_code == 409
        assert response.json()["detail"] == "writer refused"
        assert client.get(url, headers=auth).content == old
        with SessionLocal() as db:
            assert db.get(ArtworkBackup, track.id) is None

        def working_writer(_track, values, size, checksum):  # noqa: ANN001
            assert path.stat().st_size == size and file_checksum(path) == checksum
            if "restore_artwork" in values:
                artwork.restore_embedded_frames(path, values["restore_artwork"])
            else:
                artwork.write_embedded_artwork(path, new, "image/png")

        monkeypatch.setattr("app.api.artwork._writer_write", working_writer)
        response = client.post(f"{url}/upload", headers=auth,
                               files={"file": ("new.png", new, "image/png")})
        assert response.status_code == 200 and response.json()["can_rollback"], response.text
        assert artwork.extract_embedded(path) == (new, "image/png")
        rolled = client.post(f"{url}/rollback", headers=auth)
        assert rolled.status_code == 200 and not rolled.json()["can_rollback"]
        assert artwork.extract_embedded(path) == (old, "image/png")
        assert client.get(url, headers=auth).content == old
    finally:
        settings.metadata_write_enabled, settings.writer_url, settings.writer_token = before


def test_writer_rejects_unknown_and_accepts_artwork_fields():
    from fastapi.testclient import TestClient

    from app import writer as writer_module
    from app.config import get_settings

    settings = get_settings()
    settings.writer_token = "test-writer-token"
    client = TestClient(writer_module.app)

    bad = client.post("/write", headers={"Authorization": "Bearer test-writer-token"},
                      json={"relative_path": "x.mp3", "values": {"evil": 1},
                            "original_size": 0, "original_checksum": "0" * 64})
    assert bad.status_code == 422

    # No file on disk -> guarded path fails with 409, but field validation passed.
    missing = client.post("/write", headers={"Authorization": "Bearer test-writer-token"},
                          json={"relative_path": "nope/missing.mp3",
                                "values": {"remove_artwork": True},
                                "original_size": 0, "original_checksum": "0" * 64})
    assert missing.status_code == 409
