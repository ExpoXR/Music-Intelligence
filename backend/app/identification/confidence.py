"""Deterministic, evidence-based confidence scoring (plan §15).

Not an LLM output and not a calibrated probability — a transparent heuristic
score in 0..100 built from independent signals, each recorded as evidence.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.providers.base import Candidate

# Bands (plan §15). User-configurable later; defaults here.
BANDS = [(95, "high"), (80, "review"), (50, "ambiguous"), (0, "unknown")]


def band(score: float) -> str:
    for threshold, name in BANDS:
        if score >= threshold:
            return name
    return "unknown"


def _norm(text: str | None) -> str:
    if not text:
        return ""
    # NFKC + casefold so Arabic/Latin comparisons are stable (plan §12).
    return unicodedata.normalize("NFKC", text).casefold().strip()


def string_similarity(a: str | None, b: str | None) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def duration_similarity(a: float | None, b: float | None, tolerance: float = 7.0) -> float:
    """1.0 when within `tolerance` seconds, decaying linearly to 0 by 3x tolerance."""
    if not a or not b:
        return 0.0
    diff = abs(a - b)
    if diff <= tolerance:
        return 1.0
    span = tolerance * 3
    return max(0.0, 1.0 - (diff - tolerance) / (span - tolerance))


@dataclass
class Evidence:
    field: str
    detail: str
    weight: float
    value: float  # 0..1


@dataclass
class Score:
    score: int
    band: str
    evidence: list[Evidence] = field(default_factory=list)


# (field, weight) — weights are relative; the score is their weighted mean.
_SIGNALS = [("title", 0.30), ("artist", 0.30), ("album", 0.15), ("duration", 0.25)]


def score_candidate(existing: dict, candidate: Candidate, sources_agreeing: int = 1) -> Score:
    """Score one candidate against the track's existing (untrusted) metadata.

    `existing` keys: title, artist, album, duration. `sources_agreeing` lets
    independent-source agreement raise confidence (plan §9 stage 5).
    """
    ev: list[Evidence] = []
    sims = {
        "title": string_similarity(existing.get("title"), candidate.title),
        "artist": string_similarity(existing.get("artist"), candidate.artist),
        "album": string_similarity(existing.get("album"), candidate.album),
        "duration": duration_similarity(existing.get("duration"), candidate.duration),
    }
    total_w = 0.0
    acc = 0.0
    for name, weight in _SIGNALS:
        v = sims[name]
        # Signals with no data on either side don't count for or against.
        if name == "duration":
            have = existing.get("duration") and candidate.duration
        else:
            have = existing.get(name) and getattr(candidate, name)
        if not have:
            continue
        acc += v * weight
        total_w += weight
        ev.append(Evidence(field=name, detail=f"similarity={v:.2f}", weight=weight, value=v))

    base = (acc / total_w) if total_w else 0.0

    # Agreement bonus: capped, never lets a single weak match look verified.
    bonus = min(0.10, 0.05 * max(0, sources_agreeing - 1))
    if bonus:
        ev.append(Evidence(field="sources", detail=f"{sources_agreeing} agree", weight=0.0, value=bonus))

    score = round(min(1.0, base + bonus) * 100)
    return Score(score=score, band=band(score), evidence=ev)
