"""Identification pipeline (plan §9): local analysis -> DB search -> candidate eval.

Stage 2 (AI filename interpretation) is Phase 4; Stage 4 (acoustic fingerprinting)
is wired separately in `app.fingerprinting` and gated on the fpcalc binary.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from app.identification.confidence import Score, band, score_candidate, string_similarity
from app.models import Track
from app.providers.base import Candidate, MusicProvider, SearchQuery


def _file_parts(track: Track) -> tuple[str | None, str]:
    """Treat a filename as a search hint, never as verified metadata."""
    stem = re.sub(r"^\s*\d+\s*[-_.]\s*", "", Path(track.filename).stem).strip()
    if " - " in stem:
        artist, title = stem.split(" - ", 1)
        return artist.strip() or None, title.strip()
    return None, stem


def _folder(track: Track) -> str:
    return Path(track.parent_dir or "").name if track.parent_dir not in (None, ".") else ""


def query_from_track(track: Track) -> SearchQuery:
    """Stage 1: tags first, then filename; folder is an ambiguous search hint."""
    if track.artist and track.title:
        return SearchQuery(artist=track.artist, title=track.title, album=track.album, duration=track.duration)

    artist, title = _file_parts(track)
    folder = _folder(track)
    return SearchQuery(
        artist=track.artist or artist,
        title=track.title or title,
        album=track.album,
        duration=track.duration,
        free_text=" ".join(part for part in (folder, artist, title) if part) or None,
    )


@dataclass
class ScoredCandidate:
    candidate: Candidate
    score: Score


@dataclass
class IdentificationResult:
    query: SearchQuery
    candidates: list[ScoredCandidate]
    resolved: bool
    best: ScoredCandidate | None

    def to_dict(self) -> dict:
        return {
            "query": asdict(self.query),
            "resolved": self.resolved,
            "best": _sc_dict(self.best) if self.best else None,
            "candidates": [_sc_dict(sc) for sc in self.candidates],
        }


def _sc_dict(sc: ScoredCandidate) -> dict:
    return {
        "source": sc.candidate.source,
        "title": sc.candidate.title,
        "artist": sc.candidate.artist,
        "album": sc.candidate.album,
        "year": sc.candidate.year,
        "duration": sc.candidate.duration,
        "recording_id": sc.candidate.recording_id,
        "release_id": sc.candidate.release_id,
        "confidence": sc.score.score,
        "band": sc.score.band,
        "evidence": [vars(e) for e in sc.score.evidence],
    }


def rank_candidates(track: Track, candidates: list[Candidate]) -> list[ScoredCandidate]:
    artist_hint, title_hint = _file_parts(track)
    folder = _folder(track)
    tagged = {
        "title": track.title,
        "artist": track.artist,
        "album": track.album,
        "duration": track.duration,
    }
    scored: list[ScoredCandidate] = []
    for candidate in candidates:
        existing = tagged.copy()
        if not existing["title"]:
            existing["title"] = title_hint
        if not existing["artist"] and artist_hint:
            existing["artist"] = artist_hint
        if folder and not existing["artist"] and string_similarity(folder, candidate.artist) >= 0.85:
            existing["artist"] = folder
        elif folder and not existing["album"] and string_similarity(folder, candidate.album) >= 0.85:
            existing["album"] = folder
        score = score_candidate(existing, candidate)
        # Matching length and title cannot identify an artist or release.
        if not any(e.field in ("artist", "album") and e.value >= 0.85 for e in score.evidence):
            score.score = min(score.score, 79)
            score.band = band(score.score)
        scored.append(ScoredCandidate(candidate, score))
    scored.sort(key=lambda sc: sc.score.score, reverse=True)
    return scored


async def identify_track(
    track: Track,
    provider: MusicProvider,
    resolve_threshold: int = 80,
    query: SearchQuery | None = None,
) -> IdentificationResult:
    query = query or query_from_track(track)
    candidates = await provider.search(query) if provider.available() else []
    scored = rank_candidates(track, candidates)
    best = scored[0] if scored else None
    if provider.available() and query.free_text and (query.artist or query.title or query.album) and (not best or best.score.score < resolve_threshold):
        # MusicBrainz permits roughly one request per second.
        await asyncio.sleep(1)
        candidates += await provider.search(SearchQuery(free_text=query.free_text, duration=track.duration))
        scored = rank_candidates(track, candidates)
        best = scored[0] if scored else None
    resolved = bool(best and best.score.score >= resolve_threshold)
    return IdentificationResult(query=query, candidates=scored, resolved=resolved, best=best)
