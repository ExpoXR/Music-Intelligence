"""MusicBrainz recording search (plan §3, §9 stage 3).

No API key needed, but MusicBrainz requires a descriptive User-Agent and a
~1 req/s rate limit. Responses are untrusted and normalised to `Candidate`.
"""

from __future__ import annotations

import logging

import httpx

from app.providers.base import Candidate, SearchQuery

BASE_URL = "https://musicbrainz.org/ws/2"
log = logging.getLogger("music_intelligence.musicbrainz")


def _lucene_escape(text: str) -> str:
    for ch in '+-&|!(){}[]^"~*?:\\/':
        text = text.replace(ch, f"\\{ch}")
    return text


def build_query(q: SearchQuery) -> str:
    parts: list[str] = []
    if q.artist:
        parts.append(f'artist:"{_lucene_escape(q.artist)}"')
    if q.title:
        parts.append(f'recording:"{_lucene_escape(q.title)}"')
    if q.album:
        parts.append(f'release:"{_lucene_escape(q.album)}"')
    if not parts and q.free_text:
        parts.append(_lucene_escape(q.free_text))
    return " AND ".join(parts)


def _year(date: str | None) -> int | None:
    if date and len(date) >= 4 and date[:4].isdigit():
        return int(date[:4])
    return None


def normalize(payload: dict) -> list[Candidate]:
    """Turn a MusicBrainz recording-search response into candidates."""
    out: list[Candidate] = []
    for rec in payload.get("recordings", []):
        artist_credit = rec.get("artist-credit") or []
        artist = artist_credit[0]["name"] if artist_credit else None
        artist_id = (artist_credit[0].get("artist") or {}).get("id") if artist_credit else None
        releases = rec.get("releases") or []
        rel = releases[0] if releases else {}
        length_ms = rec.get("length")
        out.append(
            Candidate(
                source="musicbrainz",
                title=rec.get("title"),
                artist=artist,
                album=rel.get("title"),
                year=_year(rel.get("date")),
                duration=length_ms / 1000.0 if isinstance(length_ms, (int, float)) else None,
                recording_id=rec.get("id"),
                artist_id=artist_id,
                release_id=rel.get("id"),
                release_group_id=(rel.get("release-group") or {}).get("id"),
                extra={"score": rec.get("score")},
            )
        )
    return out


class MusicBrainzProvider:
    name = "musicbrainz"

    def __init__(self, user_agent: str, client: httpx.AsyncClient | None = None):
        self._user_agent = user_agent
        self._client = client  # injectable for tests

    def available(self) -> bool:
        return True  # public API, no key required

    async def search(self, query: SearchQuery, limit: int = 5) -> list[Candidate]:
        q = build_query(query)
        if not q:
            return []
        params = {"query": q, "fmt": "json", "limit": str(limit)}
        headers = {"User-Agent": self._user_agent}
        client = self._client or httpx.AsyncClient(timeout=15)
        try:
            resp = await client.get(f"{BASE_URL}/recording", params=params, headers=headers)
            resp.raise_for_status()
            return normalize(resp.json())
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            log.warning("MusicBrainz search unavailable: HTTP %s", code)
            return []
        except httpx.RequestError as exc:
            log.warning("MusicBrainz search unavailable: %s", exc)
            return []
        finally:
            if self._client is None:
                await client.aclose()
