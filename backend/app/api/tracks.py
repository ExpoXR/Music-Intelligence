"""Track listing & detail (plan §17 music library, §22)."""

from __future__ import annotations

from datetime import datetime
import logging
import mimetypes
from pathlib import Path
import re
import threading
from typing import Literal
import unicodedata

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.ai.interpret import interpret_filename
from app.ai.registry import build_provider, handles
from app.ai.routing import AIMode, build_fallback_chain
from app.identification.engine import identify_track, query_from_track
from app.metadata import candidate_values, file_checksum, proposal_payload, safe_path, validate_filename
from app.models import AIProvider, AnalysisRun, ApplyRun, AudioFingerprintRun, MetadataProposal, QuarantineEntry, ScanRun, Track, TrackReviewState
from app.proposals import discard_unapplied
from app.providers.base import SearchQuery
from app.providers.musicbrainz import MusicBrainzProvider
from app.scanner import KNOWN_AUDIO_EXTENSIONS, SUPPORTED_EXTENSIONS, generic_filename, refresh_track

router = APIRouter(prefix="/api/v1/tracks", tags=["tracks"])
log = logging.getLogger("music_intelligence.tracks")
_rename_lock = threading.Lock()

SORTABLE = {"filename", "title", "artist", "album", "year", "duration", "scanned_at"}
_PLACEHOLDER = re.compile(r"^(?:unknown(?:\s+(?:artist|album|title))?|untitled|no\s+(?:artist|album|title)|track[\s_-]*\d+|audio[\s_-]*\d+|\d+|[^\w]+)$", re.IGNORECASE)
_HASHLIKE = re.compile(r"^(?=[a-z0-9]{12,}$)(?=.*[a-z])(?=.*\d)[a-z0-9]+$", re.IGNORECASE)
_NO_VOWELS = re.compile(r"[bcdfghjklmnpqrstvwxz]{10,}", re.IGNORECASE)


def _display_name(track: Track) -> str:
    return (track.title or "").strip() or Path(track.filename).stem


def _letter(track: Track) -> str:
    first = _display_name(track)[:1]
    return unicodedata.normalize("NFC", first).upper() if first.isalnum() else "#"


def _bad_name(value: str | None) -> bool:
    if not value:
        return False
    value = value.strip()
    return bool("\ufffd" in value or _PLACEHOLDER.fullmatch(value)
                or _HASHLIKE.fullmatch(value) or _NO_VOWELS.search(value))


def _suspect(track: Track) -> bool:
    return bool(
        not (track.title or "").strip()
        or not (track.artist or "").strip()
        or {"missing_title", "missing_artist", "generic_filename"}.intersection(track.issues or [])
        or _bad_name(track.title) or _bad_name(track.artist) or _bad_name(track.album)
        or _bad_name(Path(track.filename).stem)
    )


def _matches(track: Track, query: str) -> bool:
    needle = unicodedata.normalize("NFKC", query).casefold()
    return any(needle in unicodedata.normalize("NFKC", value or "").casefold() for value in (
        track.title, track.artist, track.album, track.album_artist, track.genre,
        track.filename, track.relative_path,
    ))


class TrackOut(BaseModel):
    id: int
    relative_path: str
    filename: str
    extension: str
    size: int
    duration: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    codec: str | None
    title: str | None
    artist: str | None
    album: str | None
    album_artist: str | None
    genre: str | None
    track_number: int | None
    year: int | None
    has_artwork: bool
    issues: list[str]
    scanned_at: datetime

    model_config = {"from_attributes": True}


class TrackPage(BaseModel):
    total: int
    items: list[TrackOut]
    letters: list[str]


class RenameFileIn(BaseModel):
    filename: str


def _writer_rename(body: dict[str, str | int]) -> httpx.Response:
    settings = get_settings()
    if not settings.writer_url or not settings.writer_token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File writer is unavailable")
    try:
        return httpx.post(f"{settings.writer_url.rstrip('/')}/rename", json=body,
                          headers={"Authorization": f"Bearer {settings.writer_token}"}, timeout=120)
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File writer is unavailable") from exc


@router.patch("/{track_id}/filename", response_model=TrackOut)
def rename_track_file(track_id: int, body: RenameFileIn, user: CurrentUser,
                      db: Session = Depends(get_db)) -> Track:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin approval required")
    if not _rename_lock.acquire(blocking=False):
        raise HTTPException(status.HTTP_409_CONFLICT, "Another file rename is running")
    try:
        track = db.get(Track, track_id)
        if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
        try:
            validate_filename(body.filename, track.extension)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
        if body.filename == track.filename:
            raise HTTPException(status.HTTP_409_CONFLICT, "Filename is unchanged")
        new_relative = (Path(track.relative_path).parent / body.filename).as_posix()
        if db.scalar(select(Track.id).where(Track.relative_path == new_relative)):
            raise HTTPException(status.HTTP_409_CONFLICT, "Filename is already indexed")
        for run in (ScanRun, AnalysisRun, AudioFingerprintRun, ApplyRun):
            if db.scalar(select(run.id).where(run.status == "running").limit(1)):
                raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the running library job")
        root = get_settings().music_library_path
        if root is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Music library is unavailable")
        try:
            relative = Path(track.relative_path)
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Invalid source path")
            original = safe_path(track.relative_path)
            target = safe_path(new_relative)
            if original != Path(root).resolve() / track.relative_path or target != original.with_name(body.filename):
                raise ValueError("Symlinked file or folder is not allowed")
            if not track.checksum:
                raise ValueError("Scan this track before renaming")
            source_ok = original.is_file() and original.stat().st_size == track.size and file_checksum(original) == track.checksum
            finished_before = not original.exists() and target.is_file() and target.stat().st_size == track.size and file_checksum(target) == track.checksum
            if not source_ok and not finished_before:
                raise ValueError("Track changed or is missing")
            if source_ok and (target.exists() or target.is_symlink()):
                raise ValueError("Destination already exists")
        except (OSError, ValueError) as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
        result = _writer_rename({"relative_path": track.relative_path, "new_filename": body.filename,
                                 "original_size": track.size, "original_checksum": track.checksum})
        if result.status_code != 200:
            raise HTTPException(status.HTTP_409_CONFLICT, "File could not be renamed")
        track.relative_path = new_relative
        track.filename = body.filename
        issues = [issue for issue in track.issues or [] if issue != "generic_filename"]
        if generic_filename(body.filename):
            issues.append("generic_filename")
        track.issues = issues
        state = db.get(TrackReviewState, track.id)
        if state is not None:
            state.approved_checksum = None
        discard_unapplied(db, track.id)
        db.commit()
        db.refresh(track)
        return track
    finally:
        _rename_lock.release()


@router.get("", response_model=TrackPage)
def list_tracks(
    db: Session = Depends(get_db),
    q: str | None = Query(default=None, description="search in filename/path and indexed metadata"),
    names: Literal["all", "suspect"] = "all",
    letter: str | None = Query(default=None, min_length=1, max_length=2),
    sort: str = Query(default="name"),
    order: str = Query(default="asc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> TrackPage:
    if letter is not None and letter != "#" and not letter.isalnum():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid letter")
    stmt = select(Track).where(~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())
    # ponytail: materialize matches for review and Unicode letters; add indexed normalized
    # columns if libraries grow beyond comfortable in-memory paging.
    if sort in SORTABLE:
        col = getattr(Track, sort)
        stmt = stmt.order_by(col.desc() if order == "desc" else col.asc(), Track.id.asc())
    rows = list(db.scalars(stmt).all())
    if q:
        rows = [track for track in rows if _matches(track, q)]
    if names == "suspect":
        rows = [track for track in rows if _suspect(track)]
    letters = sorted({_letter(track) for track in rows})
    if letter:
        rows = [track for track in rows if _letter(track) == letter]
    if sort not in SORTABLE:
        rows.sort(key=lambda track: (_display_name(track).casefold(), track.id), reverse=order == "desc")
    return TrackPage(total=len(rows), items=rows[offset:offset + limit], letters=letters)


@router.get("/{track_id}", response_model=TrackOut)
def get_track(track_id: int, db: Session = Depends(get_db)) -> Track:
    track = db.get(Track, track_id)
    if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    return track


@router.get("/{track_id}/audio")
def play_track(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> FileResponse:
    track = db.get(Track, track_id)
    if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)) or track.extension not in SUPPORTED_EXTENSIONS | KNOWN_AUDIO_EXTENSIONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio not found")
    try:
        path = safe_path(track.relative_path)
    except (ValueError, OSError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio not found") from None
    if not path.is_file() or path.suffix.lower() != track.extension:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Audio not found")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.post("/{track_id}/analyse")
async def analyse_track(track_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """Use optional AI to improve the search, then persist verified proposals."""
    track = db.get(Track, track_id)
    if track is None or db.scalar(select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == track_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")

    return await analyse_one(track, db)


async def analyse_one(track: Track, db: Session) -> dict:
    track_id = track.id

    path = safe_path(track.relative_path)
    if not path.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Track file not found")
    refresh_track(track, path)
    discard_unapplied(db, track_id)
    db.commit()

    settings = get_settings()
    query = query_from_track(track)
    ai_provider_name: str | None = None
    ai_error: str | None = None
    rows = list(db.scalars(select(AIProvider).where(AIProvider.enabled.is_(True))).all())
    try:
        mode = AIMode(settings.ai_mode)
    except ValueError:
        mode = AIMode.LOCAL_ONLY
    chain = build_fallback_chain(handles(rows), mode, settings.ai_cloud_enabled)
    by_id = {row.id: row for row in rows}
    for selected in chain:
        try:
            interpreted = await interpret_filename(
                track.filename,
                build_provider(by_id[selected.id]),
                {"title": track.title, "artist": track.artist, "album": track.album},
                Path(track.parent_dir).name if not selected.is_cloud and track.parent_dir not in ("", ".") else None,
            )
            if interpreted.artist or interpreted.title or interpreted.album:
                query = SearchQuery(
                    artist=interpreted.artist,
                    title=interpreted.title,
                    album=interpreted.album,
                    duration=track.duration,
                    free_text=query.free_text,
                )
            elif interpreted.search_queries:
                query = SearchQuery(free_text=interpreted.search_queries[0], duration=track.duration)
            ai_provider_name = selected.name
            break
        except Exception as exc:  # noqa: BLE001 - deterministic identification remains available
            ai_error = type(exc).__name__
            log.warning("AI provider %s failed: %s", selected.name, ai_error)
            continue

    provider = MusicBrainzProvider(user_agent=get_settings().musicbrainz_user_agent)
    result = await identify_track(track, provider, query=query)
    if not path.is_file():
        raise HTTPException(status.HTTP_409_CONFLICT, "Track file not found")
    if refresh_track(track, path):
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "Track changed during analysis; rerun analysis")
    body = {"track_id": track_id, "ai_provider": ai_provider_name, "ai_error": ai_error, **result.to_dict()}
    if result.best and result.resolved and track.extension == ".mp3":
        candidate = result.best.candidate
        proposal = MetadataProposal(
            track_id=track.id,
            source=candidate.source,
            confidence=result.best.score.score,
            proposed=candidate_values({
                "title": candidate.title,
                "artist": candidate.artist,
                "album": candidate.album,
                "year": candidate.year,
                "track_number": candidate.track_number,
            }),
            evidence=[vars(e) for e in result.best.score.evidence],
            original_size=track.size,
            original_checksum=track.checksum or "",
        )
        db.add(proposal)
        db.commit()
        db.refresh(proposal)
        body["proposal"] = proposal_payload(proposal, track)
    else:
        body["proposal"] = None
    return body


@router.get("/{track_id}/proposals")
def track_proposals(track_id: int, db: Session = Depends(get_db)) -> list[dict]:
    track = db.get(Track, track_id)
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    rows = db.scalars(
        select(MetadataProposal)
        .where(MetadataProposal.track_id == track_id)
        .order_by(MetadataProposal.id.desc())
    ).all()
    return [proposal_payload(row, track) for row in rows]
