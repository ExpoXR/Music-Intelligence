"""Authenticated read-only navigation of the configured music folder."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.models import QuarantineEntry, Track

router = APIRouter(prefix="/api/v1/browser", tags=["browser"])
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


def _resolve(path: str) -> tuple[Path, Path, Path]:
    root = get_settings().music_library_path
    if root is None or not Path(root).is_dir():
        raise HTTPException(status.HTTP_409_CONFLICT, "Music library is unavailable")
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts or "\x00" in path:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid folder path")
    base = Path(root).resolve()
    candidate = base / relative
    resolved = candidate.resolve()
    if resolved != candidate or not resolved.is_relative_to(base):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid folder path")
    return relative, base, resolved


def _image_mime(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.get("/image")
def browser_image(_user: CurrentUser, path: str = Query(min_length=1)) -> Response:
    relative, _base, image = _resolve(path)
    if relative.suffix.lower() not in IMAGE_EXTENSIONS or not image.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image not found")
    try:
        fd = os.open(image, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Image not found") from exc
    mime = _image_mime(data)
    if len(data) > MAX_IMAGE_BYTES or mime is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Unsupported or oversized image")
    return Response(content=data, media_type=mime,
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.get("")
def browse(_user: CurrentUser, path: str = Query(default=""), db: Session = Depends(get_db)) -> dict:
    relative, _base, directory = _resolve(path)
    if not directory.is_dir():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Folder not found")
    try:
        children = sorted((entry for entry in directory.iterdir() if not entry.is_symlink() and (entry.is_dir() or entry.is_file())),
                          key=lambda entry: (not entry.is_dir(), entry.name.casefold()))
    except OSError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Folder cannot be read") from exc
    files = [str((relative / entry.name).as_posix()) for entry in children if entry.is_file()]
    ids = {track.relative_path: track.id for track in db.scalars(select(Track).where(Track.relative_path.in_(files), ~select(QuarantineEntry.key).where(QuarantineEntry.active_track_id == Track.id).exists())).all()} if files else {}
    return {"path": "" if relative == Path(".") else relative.as_posix(),
            "entries": [{"name": entry.name, "path": (relative / entry.name).as_posix(),
                         "kind": "folder" if entry.is_dir() else "image" if entry.suffix.lower() in IMAGE_EXTENSIONS else "file",
                         "track_id": ids.get((relative / entry.name).as_posix())}
                        for entry in children]}
