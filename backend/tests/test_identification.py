"""Phase 3 checks: confidence scoring, provider normalization, pipeline, duplicates.
All offline — external HTTP is mocked / faked (plan §27)."""

from __future__ import annotations

import asyncio

import httpx

from app.fingerprinting import compute_fingerprint, fingerprint_available, normalize_acoustid
from app.identification.confidence import band, duration_similarity, score_candidate, string_similarity
from app.identification.engine import identify_track, query_from_track, rank_candidates
from app.models import Track
from app.providers.base import Candidate, SearchQuery
from app.providers.musicbrainz import build_query, normalize
from app.providers.musicbrainz import MusicBrainzProvider


# --- confidence (pure, deterministic) ---

def test_exact_match_scores_high():
    existing = {"title": "Kan Ana Tahoun", "artist": "Fairuz", "album": "Legends", "duration": 200.0}
    cand = Candidate(source="mb", title="Kan Ana Tahoun", artist="Fairuz", album="Legends", duration=201.0)
    s = score_candidate(existing, cand)
    assert s.score >= 95 and s.band == "high"


def test_wrong_candidate_scores_low():
    existing = {"title": "Kan Ana Tahoun", "artist": "Fairuz", "album": "Legends", "duration": 200.0}
    cand = Candidate(source="mb", title="Bohemian Rhapsody", artist="Queen", album="A Night", duration=355.0)
    assert score_candidate(existing, cand).score < 50


def test_missing_signals_are_ignored_not_penalised():
    # Only title known on both sides and it matches -> should score high on that alone.
    existing = {"title": "Same Title", "artist": None, "album": None, "duration": None}
    cand = Candidate(source="mb", title="Same Title")
    assert score_candidate(existing, cand).score >= 95


def test_duration_and_band_helpers():
    assert duration_similarity(200, 203) == 1.0
    assert duration_similarity(200, 260) == 0.0
    assert band(96) == "high" and band(85) == "review" and band(10) == "unknown"


def test_string_similarity_unicode():
    assert string_similarity("فيروز", "فيروز") == 1.0
    assert string_similarity("Fairuz", "fairuz") == 1.0  # casefold


# --- MusicBrainz normalization (mocked payload) ---

def test_build_query_escapes_and_joins():
    q = build_query(SearchQuery(artist="AC/DC", title="T.N.T"))
    assert 'artist:"AC\\/DC"' in q and " AND " in q


def test_normalize_musicbrainz_payload():
    payload = {
        "recordings": [{
            "id": "rec-1",
            "title": "Song",
            "length": 201000,
            "artist-credit": [{"name": "Artist", "artist": {"id": "art-1"}}],
            "releases": [{"id": "rel-1", "title": "Album", "date": "1999-05",
                          "release-group": {"id": "rg-1"}}],
        }]
    }
    cands = normalize(payload)
    assert len(cands) == 1
    c = cands[0]
    assert (c.title, c.artist, c.album, c.year, c.duration) == ("Song", "Artist", "Album", 1999, 201.0)
    assert c.recording_id == "rec-1" and c.release_group_id == "rg-1"


def test_musicbrainz_unavailable_degrades_without_raising():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: httpx.Response(503)))
    provider = MusicBrainzProvider(user_agent="test", client=client)
    result = asyncio.run(provider.search(SearchQuery(title="Song")))
    asyncio.run(client.aclose())
    assert result == []


# --- pipeline ---

def test_query_from_track_uses_tags_then_filename():
    tagged = Track(filename="x.mp3", title="T", artist="A", album="Al", duration=100.0)
    assert query_from_track(tagged).artist == "A"

    named = Track(filename="Fairuz - Kan Ana Tahoun.mp3")
    q = query_from_track(named)
    assert q.artist == "Fairuz" and q.title == "Kan Ana Tahoun"

    numbered = Track(filename="01 - Title.mp3")
    assert query_from_track(numbered).title == "Title"


def test_folder_and_filename_help_rank_without_verifying_one_hint():
    track = Track(filename="01 - Song.mp3", parent_dir="Artist/Album")
    query = query_from_track(track)
    assert query.free_text == "Album Song"
    candidates = [
        Candidate(source="mb", title="Song", artist="Wrong", album="Wrong"),
        Candidate(source="mb", title="Song", artist="Artist", album="Album"),
    ]
    ranked = rank_candidates(track, candidates)
    assert ranked[0].candidate.artist == "Artist"
    assert ranked[0].score.score >= 80
    assert ranked[1].score.score < 80

    lone = rank_candidates(Track(filename="Song.mp3", parent_dir="."), candidates)
    assert lone[0].score.score < 80


def test_duration_without_artist_match_cannot_verify_recording():
    track = Track(filename="Unknown.mp3", parent_dir="Others", duration=200.0)
    candidate = Candidate(source="mb", title=None, artist="Wrong", duration=200.0)
    assert rank_candidates(track, [candidate])[0].score.score < 80


def test_title_and_duration_without_artist_match_cannot_verify_recording():
    track = Track(filename="Shake It Off.mp3", parent_dir="Taylor Swift", duration=200.0)
    candidate = Candidate(source="mb", title="Shake It Off", artist="Edgar Winter", duration=200.0)
    assert rank_candidates(track, [candidate])[0].score.score < 80


class _FakeProvider:
    name = "fake"

    def __init__(self, candidates):
        self._c = candidates

    def available(self):
        return True

    async def search(self, query, limit=5):
        return self._c


def test_identify_track_ranks_and_resolves():
    track = Track(filename="x.mp3", title="Song", artist="Artist", album="Album", duration=200.0)
    provider = _FakeProvider([
        Candidate(source="mb", title="Wrong", artist="Nobody", duration=10.0),
        Candidate(source="mb", title="Song", artist="Artist", album="Album", duration=200.0),
    ])
    result = asyncio.run(identify_track(track, provider))
    assert result.resolved is True
    assert result.best.candidate.title == "Song"
    assert result.candidates[0].score.score >= result.candidates[1].score.score


def test_identify_track_retries_with_folder_when_title_search_is_weak(monkeypatch):  # noqa: ANN001
    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr("app.identification.engine.asyncio.sleep", no_wait)

    class Provider(_FakeProvider):
        async def search(self, query: SearchQuery, limit: int = 5) -> list[Candidate]:
            if query.free_text:
                return [Candidate(source="mb", title="Song", artist="Artist", duration=200.0)]
            return [Candidate(source="mb", title="Song", artist="Wrong", duration=100.0)]

    track = Track(filename="Song.mp3", parent_dir="Artist", duration=200.0)
    result = asyncio.run(identify_track(track, Provider([])))
    assert result.resolved and result.best.candidate.artist == "Artist"


def test_rank_candidates_sorted_desc():
    track = Track(filename="x.mp3", title="A", artist="B", duration=100.0)
    scored = rank_candidates(track, [
        Candidate(source="s", title="A", artist="B", duration=100.0),
        Candidate(source="s", title="Z", artist="Y", duration=999.0),
    ])
    assert scored[0].score.score >= scored[1].score.score


# --- fingerprinting (gated / offline) ---

def test_fingerprint_gracefully_unavailable():
    # fpcalc isn't installed in CI/sandbox -> must not raise.
    assert compute_fingerprint("/no/such/file.mp3") is None or fingerprint_available()


def test_normalize_acoustid_payload():
    payload = {"results": [{
        "score": 0.98,
        "recordings": [{"id": "r1", "title": "Song", "duration": 200,
                        "artists": [{"id": "a1", "name": "Artist"}],
                        "releasegroups": [{"id": "rg1"}]}],
    }]}
    cands = normalize_acoustid(payload)
    assert cands[0].source == "acoustid" and cands[0].recording_id == "r1"


# --- duplicates (DB) ---

def test_exact_duplicates_endpoint(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        for i in range(2):
            db.add(Track(
                relative_path=f"dup/copy{i}.mp3", filename=f"copy{i}.mp3", parent_dir="dup",
                extension=".mp3", size=123, mtime=1.0, checksum="DUPCHECKSUM", issues=[],
            ))
        db.commit()

    body = client.get("/api/v1/duplicates").json()
    checksums = {g["checksum"] for g in body["groups"]}
    assert "DUPCHECKSUM" in checksums


def test_analyse_requires_auth(client):
    assert client.post("/api/v1/tracks/1/analyse").status_code == 401
