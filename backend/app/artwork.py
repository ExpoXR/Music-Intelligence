"""Cover art: extract from MP3s, fetch from MusicBrainz/Cover Art Archive, cache.

Writes into music files only go through the guarded writer (checksum-checked,
atomic replacement, `METADATA_WRITE_ENABLED`); the DB cache is display-only.
"""

from __future__ import annotations

import base64
import binascii
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlsplit
from uuid import UUID

from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Track, TrackArtwork

log = logging.getLogger("music_intelligence.artwork")

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ArtworkSource = Literal["embedded", "caa", "upload"]


def extract_embedded(path: Path) -> tuple[bytes, str] | None:
    """Return the first APIC frame's (bytes, mime), or None. Never raises."""
    try:
        tags = ID3(str(path))
    except (ID3NoHeaderError, OSError, ValueError):
        return None
    frames = tags.getall("APIC")
    if not frames:
        return None
    frame = frames[0]
    mime = sniff_mime(bytes(frame.data)) or frame.mime or "image/jpeg"
    return bytes(frame.data), mime


def sniff_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def validate_upload(data: bytes) -> str:
    mime = sniff_mime(data)
    if mime is None:
        raise ValueError("Unsupported image type; upload JPEG, PNG or GIF")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"Image too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)")
    return mime


def set_artwork(db: Session, track: Track, data: bytes, mime: str, source: ArtworkSource) -> TrackArtwork:
    row = db.get(TrackArtwork, track.id)
    if row is None:
        row = TrackArtwork(track_id=track.id)
        db.add(row)
    row.source = source
    row.mime_type = mime
    row.data = base64.b64encode(data).decode("ascii")
    db.commit()
    db.refresh(row)
    return row


def get_artwork(db: Session, track_id: int) -> TrackArtwork | None:
    row = db.get(TrackArtwork, track_id)
    if row is not None:
        return row
    # Lazy extraction from the file on first view (ponytail: no scan-time bulk
    # extract; upgrade path is a background artwork refresh job).
    track = db.get(Track, track_id)
    if track is None or track.extension != ".mp3":
        return None
    from app.metadata import safe_path

    try:
        path = safe_path(track.relative_path)
        if not path.is_file():
            return None
        embedded = extract_embedded(path)
    except (OSError, ValueError):
        return None
    if embedded is None:
        return None
    data, mime = embedded
    if not data or len(data) > MAX_UPLOAD_BYTES or sniff_mime(data) is None:
        return None
    return set_artwork(db, track, data, mime, "embedded")


def artwork_bytes(row: TrackArtwork) -> bytes:
    try:
        return base64.b64decode(row.data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Stored artwork is corrupted") from exc


def clear_artwork(db: Session, track: Track) -> None:
    row = db.get(TrackArtwork, track.id)
    if row is not None:
        db.delete(row)
        db.commit()


def capture_embedded_frames(path: Path) -> list[dict]:
    """Capture every APIC frame so a later artwork write can be undone."""
    try:
        frames = ID3(str(path)).getall("APIC")
    except ID3NoHeaderError:
        return []
    encoded = [{"encoding": int(frame.encoding), "mime": frame.mime, "type": int(frame.type),
                "desc": frame.desc, "data": base64.b64encode(bytes(frame.data)).decode("ascii")}
               for frame in frames]
    parse_embedded_frames(encoded)
    return encoded


def parse_embedded_frames(value: object) -> list[APIC]:
    """Bound and validate an APIC backup before passing it to Mutagen."""
    if not isinstance(value, list) or len(value) > 16:
        raise ValueError("Invalid artwork backup")
    frames: list[APIC] = []
    total = 0
    for row in value:
        if not isinstance(row, dict) or set(row) != {"encoding", "mime", "type", "desc", "data"}:
            raise ValueError("Invalid artwork backup frame")
        encoding, mime, picture_type, desc, data = (
            row["encoding"], row["mime"], row["type"], row["desc"], row["data"])
        if (type(encoding) is not int or encoding not in range(4)
                or type(picture_type) is not int or picture_type not in range(21)
                or not isinstance(mime, str) or len(mime) > 128
                or not isinstance(desc, str) or len(desc) > 512
                or not isinstance(data, str)):
            raise ValueError("Invalid artwork backup frame")
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid artwork backup image") from exc
        total += len(raw)
        if not raw or total > 20 * 1024 * 1024:
            raise ValueError("Artwork backup exceeds 20 MB")
        frames.append(APIC(encoding=encoding, mime=mime, type=picture_type, desc=desc, data=raw))
    return frames


def restore_embedded_frames(path: Path, value: object) -> None:
    _replace_frames(path, parse_embedded_frames(value))


def remove_embedded_artwork(path: Path) -> None:
    _replace_embedded(path, None, None)


def write_embedded_artwork(path: Path, data: bytes, mime: str) -> None:
    _replace_embedded(path, data, mime)


def _replace_embedded(path: Path, data: bytes | None, mime: str | None) -> None:
    """Write artwork to a temp copy; replace original only after audio check."""
    frames = [APIC(encoding=3, mime=mime, type=3, desc="Cover (front)", data=data)] if data is not None and mime is not None else []
    _replace_frames(path, frames)


def _replace_frames(path: Path, frames: list[APIC]) -> None:
    """Replace APIC frames without changing encoded audio."""
    from app.metadata import audio_checksum

    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        shutil.copy2(path, temporary)
        try:
            tags = ID3(str(temporary))
        except ID3NoHeaderError:
            if not frames:
                return
            tags = ID3()
        if not frames and not tags.getall("APIC"):
            return
        for key in list(tags.keys()):
            if key.startswith("APIC"):
                del tags[key]
        for frame in frames:
            tags.add(frame)
        tags.save(str(temporary), v2_version=3)
        if audio_checksum(path) != audio_checksum(temporary):
            raise ValueError("Audio integrity check failed")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


# --- Cover Art Archive (CAA) via MusicBrainz release-group ids ---

CAA_BASE = "https://coverartarchive.org"


@dataclass
class CoverCandidate:
    release_group_id: str
    title: str | None
    artist: str | None
    thumb_url: str | None
    front_url: str


async def search_cover_candidates(track: Track) -> list[CoverCandidate]:
    """Async variant used by the API: MusicBrainz release search -> CAA candidates."""
    from app.providers.base import SearchQuery
    from app.providers.musicbrainz import MusicBrainzProvider

    provider = MusicBrainzProvider(user_agent=get_settings().musicbrainz_user_agent)
    album = (track.album or "").strip()
    artist = (track.artist or track.album_artist or "").strip()
    if not album and not artist:
        return []
    results = await provider.search(SearchQuery(artist=artist or None, album=album or None,
                                                title=track.title), limit=10)
    out: list[CoverCandidate] = []
    seen: set[str] = set()
    for cand in results:
        rg = cand.release_group_id
        if not rg or rg in seen:
            continue
        try:
            rg = str(UUID(rg))
        except (TypeError, ValueError):
            continue
        seen.add(rg)
        out.append(CoverCandidate(
            release_group_id=rg,
            title=cand.album,
            artist=cand.artist,
            thumb_url=f"{CAA_BASE}/release-group/{rg}/front-250",
            front_url=f"{CAA_BASE}/release-group/{rg}/front-500",
        ))
    return out


async def fetch_caa_image(url: str) -> bytes:
    """Download one CAA image; degrades to ValueError like other providers."""
    import httpx

    if not valid_caa_url(url):
        raise ValueError("Only Cover Art Archive release-group image URLs are allowed")
    headers = {"User-Agent": get_settings().musicbrainz_user_agent}
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            for _ in range(5):
                async with client.stream("GET", url, headers=headers) as resp:
                    if resp.is_redirect:
                        url = urljoin(url, resp.headers.get("location", ""))
                        host = urlsplit(url)
                        if host.scheme != "https" or not host.hostname or not (
                            host.hostname == "coverartarchive.org" or host.hostname == "archive.org"
                            or host.hostname.endswith(".archive.org")
                        ):
                            raise ValueError("Cover redirect left allowed hosts")
                        continue
                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise ValueError("Downloaded cover is too large")
                        chunks.append(chunk)
                    data = b"".join(chunks)
                    break
            else:
                raise ValueError("Too many cover redirects")
    except httpx.HTTPError as exc:
        raise ValueError(f"Cover Art Archive request failed: {exc}") from exc
    mime = sniff_mime(data)
    if mime is None:
        raise ValueError("Downloaded cover is not a supported image")
    return data


def valid_caa_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    path = parts.path.split("/")
    if (parts.scheme != "https" or parts.netloc != "coverartarchive.org" or parts.query
            or parts.fragment or len(path) != 4 or path[1] != "release-group"
            or path[3] not in ("front-250", "front-500")):
        return False
    try:
        UUID(path[2])
    except ValueError:
        return False
    return True
