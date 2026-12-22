"""Private metadata writer. Only this process has a writable library mount."""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import shutil
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.artwork import (MAX_UPLOAD_BYTES, parse_embedded_frames, remove_embedded_artwork,
                         restore_embedded_frames, sniff_mime, write_embedded_artwork)
from app.config import get_settings
from app.metadata import FIELDS, apply_tags, file_checksum, safe_path, validate_filename

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class WriteRequest(BaseModel):
    relative_path: str
    values: dict[str, object]
    original_size: int = Field(ge=0)
    original_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")


# Artwork keys ride alongside tag fields; exactly one artwork action per request.
ARTWORK_KEYS = {"artwork_base64", "artwork_mime", "remove_artwork", "restore_artwork"}


class QuarantineRequest(BaseModel):
    key: str = Field(pattern=r"^[0-9a-f]{32}$")
    relative_path: str
    original_size: int = Field(ge=0)
    original_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")


class RenameRequest(BaseModel):
    relative_path: str
    new_filename: str
    original_size: int = Field(ge=0)
    original_checksum: str = Field(pattern=r"^[0-9a-f]{64}$")


def _authorize(authorization: str) -> None:
    token = get_settings().writer_token
    if not token or not hmac.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(403, "Forbidden")


@app.get("/health")
def writer_health(authorization: str = Header(default="")) -> dict[str, str]:
    _authorize(authorization)
    return {"status": "ok"}


@app.post("/rename")
def rename_file(body: RenameRequest, authorization: str = Header(default="")) -> dict[str, bool]:
    _authorize(authorization)
    try:
        root = get_settings().music_library_path
        if root is None:
            raise ValueError("Music library is unavailable")
        relative = Path(body.relative_path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid source path")
        source = safe_path(body.relative_path)
        if source != Path(root).resolve() / body.relative_path:
            raise ValueError("Symlinked file or folder is not allowed")
        validate_filename(body.new_filename, source.suffix)
        target = source.with_name(body.new_filename)
        if target == source:
            raise ValueError("Filename is unchanged")
        if not source.exists() and target.is_file() and not target.is_symlink() and target.stat().st_size == body.original_size and file_checksum(target) == body.original_checksum:
            return {"renamed": True}  # retry after writer succeeded but API commit failed
        if not source.is_file() or source.is_symlink() or source.stat().st_size != body.original_size or file_checksum(source) != body.original_checksum:
            raise ValueError("Track changed or is missing")
        if target.exists() or target.is_symlink():
            raise ValueError("Destination already exists")
        os.link(source, target, follow_symlinks=False)
        if file_checksum(source) != body.original_checksum:
            target.unlink()
            raise ValueError("Track changed during rename")
        try:
            source.unlink()
        except OSError:
            target.unlink()
            raise
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"renamed": True}


def _quarantine_target(body: QuarantineRequest) -> Path:
    root = get_settings().quarantine_path
    if root is None or not root.is_dir() or root.is_symlink():
        raise HTTPException(503, "Quarantine is unavailable")
    return root / body.key / Path(body.relative_path).name


def _verified(path: Path, body: QuarantineRequest) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_size == body.original_size and file_checksum(path) == body.original_checksum


def _copy_verified(source: Path, target: Path, body: QuarantineRequest) -> None:
    target.parent.mkdir(mode=0o700, exist_ok=True)
    if target.parent.is_symlink() or target.exists():
        raise ValueError("Destination already exists")
    temporary = target.parent / f".{body.key}.tmp"
    try:
        with source.open("rb") as reader, temporary.open("xb") as output:
            shutil.copyfileobj(reader, output)
            output.flush()
            os.fsync(output.fileno())
        if not _verified(temporary, body):
            raise ValueError("File changed during copy")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


@app.post("/quarantine")
def quarantine_file(body: QuarantineRequest, authorization: str = Header(default="")) -> dict[str, bool]:
    _authorize(authorization)
    try:
        source = safe_path(body.relative_path)
        target = _quarantine_target(body)
        if target.is_file() and not source.exists() and _verified(target, body):
            return {"quarantined": True}
        if not _verified(source, body):
            raise ValueError("Track changed or is missing")
        _copy_verified(source, target, body)
        if not _verified(source, body):
            raise ValueError("Track changed during quarantine")
        source.unlink()
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"quarantined": True}


@app.post("/restore")
def restore_file(body: QuarantineRequest, authorization: str = Header(default="")) -> dict[str, bool]:
    _authorize(authorization)
    try:
        target = safe_path(body.relative_path)
        source = _quarantine_target(body)
        if not source.exists() and _verified(target, body):
            return {"restored": True}
        if target.exists() or not _verified(source, body):
            raise ValueError("Restore target exists or quarantined file changed")
        _copy_verified(source, target, body)
        source.unlink()
        source.parent.rmdir()
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"restored": True}


@app.post("/write")
def write_tags(body: WriteRequest, authorization: str = Header(default="")) -> dict[str, bool]:
    token = get_settings().writer_token
    if not token or not hmac.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(403, "Forbidden")
    if not body.values or any(key not in FIELDS and key not in ARTWORK_KEYS for key in body.values):
        raise HTTPException(422, "Invalid metadata fields")
    tag_values = {k: v for k, v in body.values.items() if k in FIELDS}
    if any(v is not None and (isinstance(v, bool) or not isinstance(v, (str, int)))
           for v in tag_values.values()):
        raise HTTPException(422, "Invalid metadata values")
    has_image = "artwork_base64" in body.values
    remove_image = "remove_artwork" in body.values
    restore_image = "restore_artwork" in body.values
    if sum((has_image, remove_image, restore_image)) > 1 or (tag_values and (has_image or remove_image or restore_image)) or (
        "artwork_mime" in body.values and not has_image
    ) or (remove_image and body.values["remove_artwork"] is not True):
        raise HTTPException(422, "Invalid artwork action")
    data: bytes | None = None
    mime: str | None = None
    if has_image:
        encoded = body.values["artwork_base64"]
        if not isinstance(encoded, str) or len(encoded) > ((MAX_UPLOAD_BYTES + 2) // 3) * 4:
            raise HTTPException(422, "Artwork is too large or invalid")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError, TypeError) as exc:
            raise HTTPException(422, "Artwork payload is not valid base64") from exc
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(422, "Artwork is empty or too large")
        mime = sniff_mime(data)
        if mime is None or body.values.get("artwork_mime", mime) != mime:
            raise HTTPException(422, "Unsupported or mismatched image type")
    if restore_image:
        try:
            parse_embedded_frames(body.values["restore_artwork"])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    try:
        path: Path = safe_path(body.relative_path)
        if path.suffix.lower() != ".mp3" or not path.is_file():
            raise ValueError("MP3 file not found")
        if path.stat().st_size != body.original_size or file_checksum(path) != body.original_checksum:
            raise ValueError("Track changed since analysis")
        if tag_values:
            apply_tags(path, tag_values)
        elif remove_image:
            remove_embedded_artwork(path)
        elif restore_image:
            restore_embedded_frames(path, body.values["restore_artwork"])
        elif data is not None and mime is not None:
            write_embedded_artwork(path, data, mime)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"written": True}
