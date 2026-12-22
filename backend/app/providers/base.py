"""Common internal candidate format + music-provider protocol (plan §9 stage 3).

Every external music database normalises its results into `Candidate`, so the
rest of the pipeline never sees provider-specific shapes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class Candidate:
    source: str                      # provider name, e.g. "musicbrainz"
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    year: int | None = None
    duration: float | None = None    # seconds
    track_number: int | None = None

    # Stable identifiers, where the provider supplies them.
    recording_id: str | None = None
    artist_id: str | None = None
    release_id: str | None = None
    release_group_id: str | None = None

    extra: dict = field(default_factory=dict)


@dataclass
class SearchQuery:
    artist: str | None = None
    title: str | None = None
    album: str | None = None
    duration: float | None = None
    free_text: str | None = None


@runtime_checkable
class MusicProvider(Protocol):
    name: str

    def available(self) -> bool:
        """True if the provider is configured and usable (keys present, etc.)."""

    async def search(self, query: SearchQuery, limit: int = 5) -> list[Candidate]:
        ...
