"""Library search, name review, alphabet navigation, and private playback."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.models import Track


def test_search_reviews_names_and_pages_all_letter_groups(client: TestClient) -> None:
    marker = uuid4().hex
    names = [
        ("Alpha", "good.mp3", "Artist"),
        ("Unknown", "other.mp3", "Artist"),
        ("M�j", "bad.mp3", "Artist"),
        ("xqzvbnmrtp", "gibberish.mp3", "Artist"),
        ("7 Ways", "number.mp3", "Artist"),
        ("#Start", "symbol.mp3", "Artist"),
        ("كان عنا", "arabic.mp3", "Artist"),
    ]
    with SessionLocal() as db:
        for title, filename, artist in names:
            db.add(Track(relative_path=f"{marker}/{filename}", filename=filename,
                         parent_dir=marker, extension=".mp3", size=1, mtime=1,
                         title=title, artist=artist, genre=marker, issues=[]))
        db.commit()

    base = {"q": marker}
    first = client.get("/api/v1/tracks", params={**base, "limit": 2}).json()
    assert first["total"] == 7
    assert len(first["items"]) == 2
    assert set(first["letters"]) == {"A", "M", "U", "X", "7", "#", "ك"}

    suspect = client.get("/api/v1/tracks", params={**base, "names": "suspect"}).json()
    assert {item["title"] for item in suspect["items"]} == {"Unknown", "M�j", "xqzvbnmrtp"}

    letter = client.get("/api/v1/tracks", params={**base, "letter": "7"}).json()
    assert letter["total"] == 1
    assert letter["items"][0]["title"] == "7 Ways"
    other = client.get("/api/v1/tracks", params={**base, "letter": "ك"}).json()
    assert other["items"][0]["title"] == "كان عنا"


def test_playback_requires_auth_and_stays_inside_library(client: TestClient, music_dir: Path) -> None:
    name = f"play-{uuid4().hex}.mp3"
    payload = b"ID3" + bytes(range(32))
    (music_dir / name).write_bytes(payload)
    with SessionLocal() as db:
        track = Track(relative_path=name, filename=name, parent_dir=".", extension=".mp3",
                      size=len(payload), mtime=1, issues=[])
        db.add(track)
        db.commit()
        track_id = track.id
        escape = Track(relative_path="../outside.mp3", filename="outside.mp3", parent_dir="..",
                       extension=".mp3", size=1, mtime=1, issues=[])
        db.add(escape)
        db.commit()
        escape_id = escape.id

    path = f"/api/v1/tracks/{track_id}/audio"
    assert client.get(path).status_code == 401
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    response = client.get(path, headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.content == payload
    assert client.get(f"/api/v1/tracks/{escape_id}/audio", headers=headers).status_code in (403, 404)


def test_suspect_filter_sees_missing_artist_and_nullable_sort(client: TestClient) -> None:
    marker = uuid4().hex
    with SessionLocal() as db:
        for title, artist, filename in (("", "Artist", "blank.mp3"), ("A title", None, "artist.mp3")):
            db.add(Track(relative_path=f"{marker}/{filename}", filename=filename,
                         parent_dir=marker, extension=".mp3", size=1, mtime=1,
                         title=title, artist=artist, genre=marker, issues=[]))
        db.commit()
    response = client.get("/api/v1/tracks", params={"q": marker, "names": "suspect", "sort": "title"})
    assert response.status_code == 200
    assert {item["filename"] for item in response.json()["items"]} == {"blank.mp3", "artist.mp3"}


def test_letter_index_keeps_cyrillic_arabic_and_romanian(client: TestClient) -> None:
    marker = uuid4().hex
    titles = ("Москва", "أغنية", "Ștefan", "Ángel")
    with SessionLocal() as db:
        for index, title in enumerate(titles):
            db.add(Track(relative_path=f"{marker}/{index}.mp3", filename=f"{index}.mp3",
                         parent_dir=marker, extension=".mp3", size=1, mtime=1,
                         title=title, artist="Artist", genre=marker, issues=[]))
        db.commit()
    response = client.get("/api/v1/tracks", params={"q": marker}).json()
    assert set(response["letters"]) == {"М", "أ", "Ș", "Á"}
    for letter, title in (("М", "Москва"), ("أ", "أغنية"), ("Ș", "Ștefan"), ("Á", "Ángel")):
        page = client.get("/api/v1/tracks", params={"q": marker, "letter": letter}).json()
        assert page["total"] == 1
        assert page["items"][0]["title"] == title
    assert client.get("/api/v1/tracks", params={"q": "МОСКВА"}).json()["items"][0]["title"] == "Москва"
    assert client.get("/api/v1/tracks", params={"q": "șTEFAN"}).json()["items"][0]["title"] == "Ștefan"


def test_browser_follows_real_folders_but_not_escaping_symlinks(client: TestClient, music_dir: Path) -> None:
    marker = uuid4().hex
    folder = music_dir / marker
    nested = folder / "Albums" / "Live"
    nested.mkdir(parents=True)
    (nested / "song.mp3").write_bytes(b"ID3")
    cover = b"\xff\xd8\xff" + bytes(range(30))
    (nested / "cover.jpg").write_bytes(cover)
    (folder / "escape").symlink_to(music_dir.parent, target_is_directory=True)
    with SessionLocal() as db:
        track = Track(relative_path=f"{marker}/Albums/Live/song.mp3", filename="song.mp3",
                      parent_dir=f"{marker}/Albums/Live", extension=".mp3", size=3, mtime=1, issues=[])
        db.add(track)
        db.commit()
        track_id = track.id
    path = f"/api/v1/browser?path={marker}"
    assert client.get(path).status_code == 401
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    root = client.get(path, headers=headers)
    assert root.status_code == 200
    assert [(entry["name"], entry["kind"]) for entry in root.json()["entries"]] == [("Albums", "folder")]
    inside = client.get("/api/v1/browser", params={"path": f"{marker}/Albums/Live"}, headers=headers)
    assert inside.status_code == 200
    assert [(entry["name"], entry["kind"]) for entry in inside.json()["entries"]] == [("cover.jpg", "image"), ("song.mp3", "file")]
    assert next(entry["track_id"] for entry in inside.json()["entries"] if entry["name"] == "song.mp3") == track_id
    image_path = f"/api/v1/browser/image?path={marker}/Albums/Live/cover.jpg"
    assert client.get(image_path).status_code == 401
    image = client.get(image_path, headers=headers)
    assert image.status_code == 200 and image.content == cover
    assert image.headers["content-type"] == "image/jpeg"
    assert client.get("/api/v1/browser/image?path=../cover.jpg", headers=headers).status_code == 400
    assert client.get(f"/api/v1/browser/image?path={marker}/Albums/Live/song.mp3", headers=headers).status_code == 404
    (nested / "fake.jpg").write_bytes(b"<svg onload='alert(1)'></svg>")
    assert client.get(f"/api/v1/browser/image?path={marker}/Albums/Live/fake.jpg", headers=headers).status_code == 415
    assert client.get(f"/api/v1/browser/image?path={marker}/escape/cover.jpg", headers=headers).status_code == 400
    assert client.get("/api/v1/browser", params={"path": "../"}, headers=headers).status_code in (400, 404, 422)
