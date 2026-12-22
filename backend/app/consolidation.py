"""Merge similar artist/album names into canonical spellings.

Deterministic clustering (exact normalized match, then fuzzy pairs) produces the
*full* list of variant groups; the user picks the canonical name. Merging only
creates metadata proposals — files are never written directly (plan §19).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from difflib import SequenceMatcher
from itertools import combinations

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.models import DismissedMergeGroup, MetadataProposal, NameMergeDecision, Track

log = logging.getLogger("music_intelligence.consolidation")

FIELD_FOR_COLUMN = {"artist": Track.artist, "album": Track.album}
FUZZY_THRESHOLD = 0.85
_MAX_NAMES = 20_000

_LEADING_ARTICLE = re.compile(r"^(the|a|an|el|al|la|le|les|das|der|die)\s+", re.IGNORECASE)
_PUNCT = re.compile(r"[\s\-\_/\(\)\[\]\.,:!']+")
_FEATURING = re.compile(r"\s*(?:feat\.?|featuring|ft\.?|vs\.?|with)\s+.+$", re.IGNORECASE)
_SUFFIX_NOISE = re.compile(
    r"\b(?:official|remastered(?:\s+\d{4})?|remaster|explicit|mono| stereo|deluxe edition|"
    r"special edition|edition|version|vol(?:ume)?\.?\s*\d+|part\s*\d+)\b"
)


def normalize_name(text: str | None) -> str:
    """Stable comparison key: NFKC + casefold + strip punctuation/articles/noise."""
    if not text:
        return ""
    out = unicodedata.normalize("NFKC", str(text)).casefold().strip()
    out = _FEATURING.sub("", out)
    out = _SUFFIX_NOISE.sub("", out)
    out = _LEADING_ARTICLE.sub("", out)
    without_the = re.sub(r"\bthe\b", "", out)
    if without_the.strip():
        out = without_the
    out = _PUNCT.sub(" ", out)
    return " ".join(out.split())


def _token_prefix_match(a: str, b: str) -> bool:
    """True when one normalized name is a clean token-prefix of the other."""
    ta, tb = a.split(), b.split()
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) < 2 or len(long_) - len(short) > 3:
        return False
    return long_[: len(short)] == short


def _similar(a: str, b: str) -> bool:
    if a == b:
        return True
    if not a or not b:
        return False
    if _token_prefix_match(a, b):
        return True
    return SequenceMatcher(None, a, b).ratio() >= FUZZY_THRESHOLD


def suggest_canonical(names: list[tuple[str, int]]) -> str:
    """Most-used raw spelling; ties prefer mixed case, then shorter."""
    def key(item: tuple[str, int]) -> tuple:
        name, count = item
        mixed = name != name.upper() and name != name.lower()
        return (-count, not mixed, len(name), name)

    return sorted(names, key=key)[0][0]


def build_groups(
    counts: list[tuple[str, int]], field: str, dismissed_keys: set[str] | None = None
) -> list[dict]:
    """Cluster raw name variants into merge groups (2+ members, not dismissed)."""
    if field not in FIELD_FOR_COLUMN:
        raise ValueError("Unknown consolidation field")
    dismissed_keys = dismissed_keys or set()

    norm_counts: dict[str, dict[str, int]] = {}
    for raw, count in counts:
        if not raw or not raw.strip():
            continue
        norm = normalize_name(raw)
        if not norm:
            continue
        entry = norm_counts.setdefault(norm, {"names": {}, "total": 0})
        entry["names"][raw] = entry["names"].get(raw, 0) + count
        entry["total"] += count

    norms = list(norm_counts)
    parent = {n: n for n in norms}

    def find(n: str) -> str:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    # Exact normalized match already groups by dict key; now fuzzy-merge clusters.
    for a, b in combinations(norms, 2):
        if find(a) == find(b):
            continue
        if _similar(a, b):
            parent[find(b)] = find(a)

    clusters: dict[str, dict[str, int]] = {}
    for norm, entry in norm_counts.items():
        root = find(norm)
        cluster = clusters.setdefault(root, {"names": {}, "total": 0})
        cluster["names"].update(entry["names"])
        cluster["total"] += entry["total"]

    groups: list[dict] = []
    for cluster in clusters.values():
        names = cluster["names"]
        if len(names) < 2:
            continue
        members_key = ",".join(sorted(name.casefold() for name in names))
        if members_key in dismissed_keys:
            continue
        groups.append({
            "field": field,
            "members_key": members_key,
            "track_count": cluster["total"],
            "suggested": suggest_canonical(list(names.items())),
            "variants": [
                {"name": name, "count": count}
                for name, count in sorted(names.items(), key=lambda kv: -kv[1])
            ],
        })
    groups.sort(key=lambda g: -g["track_count"])
    return groups


def count_names(db: Session, field: str) -> list[tuple[str, int]]:
    column = FIELD_FOR_COLUMN[field]
    rows = db.execute(
        select(column, func.count()).where(column.isnot(None), func.trim(column) != "")
        .group_by(column).order_by(func.count().desc()).limit(_MAX_NAMES)
    ).all()
    return [(name, count) for name, count in rows]


def _dismissed(db: Session, field: str) -> set[str]:
    return set(db.scalars(
        select(DismissedMergeGroup.members_key).where(DismissedMergeGroup.field == field)
    ).all())


def covered_by_merges(db: Session, field: str) -> set[str]:
    """Raw names already folded by an existing merge decision (shown as done)."""
    covered: set[str] = set()
    for decision in db.scalars(
        select(NameMergeDecision).where(NameMergeDecision.field == field)
    ).all():
        covered.add(decision.canonical.strip().casefold())
        for variant in decision.variants or []:
            covered.add(str(variant).strip().casefold())
    return covered


def artist_groups(db: Session) -> list[dict]:
    covered = covered_by_merges(db, "artist")
    return [g for g in build_groups(count_names(db, "artist"), "artist", _dismissed(db, "artist"))
            if not all(v["name"].strip().casefold() in covered for v in g["variants"])]


def album_groups(db: Session) -> list[dict]:
    artist = func.coalesce(Track.album_artist, Track.artist)
    rows = db.execute(select(artist, Track.album, func.count()).where(
        artist.isnot(None), func.trim(artist) != "", Track.album.isnot(None), func.trim(Track.album) != ""
    ).group_by(artist, Track.album).limit(_MAX_NAMES)).all()
    by_artist: dict[str, list[tuple[str, int]]] = {}
    for artist_name, album, count in rows:
        by_artist.setdefault(artist_name, []).append((album, count))
    covered = {(m.artist_scope, name.strip().casefold()) for m in db.scalars(
        select(NameMergeDecision).where(NameMergeDecision.field == "album")
    ).all() for name in [m.canonical, *(m.variants or [])]}
    dismissed = _dismissed(db, "album")
    groups: list[dict] = []
    for artist_name, counts in by_artist.items():
        for group in build_groups(counts, "album"):
            group["artist_name"] = artist_name
            group["members_key"] = f"{artist_name.casefold()}\x1f{group['members_key']}"
            if group["members_key"] in dismissed:
                continue
            if all((artist_name, v["name"].strip().casefold()) in covered for v in group["variants"]):
                continue
            groups.append(group)
    return sorted(groups, key=lambda group: -group["track_count"])


def merge_status(db: Session, field: str) -> dict:
    """How many current raw names are already covered by merge decisions."""
    if field == "album":
        artist = func.coalesce(Track.album_artist, Track.artist)
        rows = db.execute(select(artist, Track.album).where(
            artist.isnot(None), Track.album.isnot(None)
        ).distinct()).all()
        covered = {(m.artist_scope, name.strip().casefold()) for m in db.scalars(
            select(NameMergeDecision).where(NameMergeDecision.field == "album")
        ).all() for name in [m.canonical, *(m.variants or [])]}
        return {"total": len(rows), "covered": sum((scope, album.strip().casefold()) in covered
                                                   for scope, album in rows)}
    covered = covered_by_merges(db, field)
    if not covered:
        return {"total": 0, "covered": 0}
    total = covered_total = 0
    for raw, count in count_names(db, field):
        total += 1
        if raw.strip().casefold() in covered:
            covered_total += 1
    return {"total": total, "covered": covered_total}


def create_merge(db: Session, field: str, canonical: str, variants: list[str],
                 artist_scope: str | None = None) -> NameMergeDecision:
    if field not in FIELD_FOR_COLUMN:
        raise ValueError("Unknown consolidation field")
    canonical = (canonical or "").strip()
    variants = [str(v).strip() for v in variants if str(v).strip()]
    if not canonical:
        raise ValueError("Canonical name is required")
    variants = [v for v in variants if v != canonical]
    if not variants:
        raise ValueError("Pick at least one variant to merge into the canonical name")
    if field == "album" and not (artist_scope or "").strip():
        raise ValueError("Album merges require an artist scope")
    decision = NameMergeDecision(field=field, canonical=canonical, variants=variants,
                                 artist_scope=artist_scope.strip() if field == "album" else None)
    db.add(decision)
    db.flush()
    return decision


def remove_merge(db: Session, decision_id: int, field: str) -> None:
    decision = db.get(NameMergeDecision, decision_id)
    if decision is None or decision.field != field:
        raise ValueError("Merge decision not found")
    proposals = db.scalars(select(MetadataProposal).where(
        MetadataProposal.source == f"merge:{field}",
    )).all()
    linked = [p for p in proposals if any(
        isinstance(e, dict) and e.get("merge_decision_id") == decision_id for e in p.evidence or []
    )]
    if any(p.status == "applied" for p in linked):
        raise ValueError("Applied merge cannot be undone here; roll back the file change first")
    for proposal in linked:
        if proposal.status in ("proposed", "approved"):
            db.delete(proposal)
    db.delete(decision)
    db.commit()


def dismiss_group(db: Session, field: str, members_key: str) -> None:
    if field not in FIELD_FOR_COLUMN:
        raise ValueError("Unknown consolidation field")
    members_key = members_key.strip()
    if not members_key:
        raise ValueError("members_key is required")
    if not db.scalar(select(DismissedMergeGroup.id).where(DismissedMergeGroup.members_key == members_key)):
        db.add(DismissedMergeGroup(field=field, members_key=members_key))
        db.commit()


def affected_track_ids(db: Session, field: str, canonical: str, variants: list[str]) -> list[int]:
    column = FIELD_FOR_COLUMN[field]
    lowered = [v.casefold() for v in variants]
    return list(db.scalars(
        select(Track.id).where(
            column.isnot(None),
            or_(*[func.lower(column) == name for name in lowered]),
        ).order_by(Track.id)
    ).all())


def merge_into_proposals(db: Session, decision: NameMergeDecision) -> int:
    """Create one proposed change per affected MP3 track (approval still required)."""
    field, canonical = decision.field, decision.canonical
    proposed = {field: canonical}
    lowered = {v.casefold() for v in decision.variants}
    count = 0
    for track in db.scalars(select(Track).where(Track.extension == ".mp3")).all():
        if field == "album" and (track.album_artist or track.artist) != decision.artist_scope:
            continue
        current = getattr(track, field)
        if not current or current.strip().casefold() not in lowered:
            continue
        db.execute(delete(MetadataProposal).where(
            MetadataProposal.track_id == track.id,
            MetadataProposal.source == f"merge:{field}",
            MetadataProposal.status.in_(("proposed", "approved")),
        ))
        db.add(MetadataProposal(
            track_id=track.id,
            source=f"merge:{field}",
            confidence=0,
            proposed=proposed,
            evidence=[{"field": field, "detail": f"merge {current!r} -> {canonical!r}",
                       "weight": 0.0, "value": 1.0, "merge_decision_id": decision.id}],
            original_size=track.size,
            original_checksum=track.checksum or "",
        ))
        count += 1
    db.commit()
    return count
