"""Acoustic fingerprinting via Chromaprint + AcoustID (plan §9 stage 4, §18).

Optional and gated: fingerprinting needs the `fpcalc` binary and AcoustID needs
an API key. Both degrade gracefully when absent. No LLM involved (plan §9).
AcoustID queries transmit the fingerprint + duration (documented, plan §18).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass

import httpx

from app.providers.base import Candidate

ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"


def fpcalc_path() -> str | None:
    return shutil.which("fpcalc")


def fingerprint_available() -> bool:
    return fpcalc_path() is not None


@dataclass
class Fingerprint:
    duration: float
    fingerprint: str


def compute_fingerprint(path: str, timeout: int = 60) -> Fingerprint | None:
    """Run fpcalc on a file. Returns None if fpcalc is unavailable or fails."""
    fpcalc = fpcalc_path()
    if fpcalc is None:
        return None
    try:
        out = subprocess.run(
            [fpcalc, "-json", path], check=True, capture_output=True, text=True, timeout=timeout
        )
        data = json.loads(out.stdout)
        return Fingerprint(duration=float(data["duration"]), fingerprint=data["fingerprint"])
    except (subprocess.SubprocessError, json.JSONDecodeError, KeyError, ValueError):
        return None


def normalize_acoustid(payload: dict) -> list[Candidate]:
    """Normalise an AcoustID lookup response into candidates."""
    out: list[Candidate] = []
    for result in payload.get("results", []):
        for rec in result.get("recordings", []) or []:
            artists = rec.get("artists") or []
            releasegroups = rec.get("releasegroups") or []
            out.append(
                Candidate(
                    source="acoustid",
                    title=rec.get("title"),
                    artist=artists[0]["name"] if artists else None,
                    artist_id=artists[0]["id"] if artists else None,
                    duration=rec.get("duration"),
                    recording_id=rec.get("id"),
                    release_group_id=releasegroups[0]["id"] if releasegroups else None,
                    extra={"acoustid_score": result.get("score")},
                )
            )
    return out


async def acoustid_lookup(
    fp: Fingerprint, api_key: str, client: httpx.AsyncClient | None = None
) -> list[Candidate]:
    """Look up a fingerprint. Caller must have an AcoustID key (plan §18 authorization)."""
    params = {
        "client": api_key,
        "duration": str(int(fp.duration)),
        "fingerprint": fp.fingerprint,
        "meta": "recordings releasegroups",
        "format": "json",
    }
    owned = client is None
    client = client or httpx.AsyncClient(timeout=15)
    try:
        resp = await client.get(ACOUSTID_URL, params=params)
        resp.raise_for_status()
        return normalize_acoustid(resp.json())
    finally:
        if owned:
            await client.aclose()
