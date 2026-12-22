"""Admin-managed shortcuts to folders already mounted inside the music root."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.models import Setting

router = APIRouter(prefix="/api/v1/library/folders", tags=["library"])
KEY = "linked_music_folders"


class FolderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1024)


def _paths(db: Session) -> list[str]:
    row = db.get(Setting, KEY)
    return json.loads(row.value) if row else []


def _folder(path: str) -> Path:
    root = get_settings().music_library_path
    if root is None or not root.is_dir():
        raise HTTPException(409, "Music library is unavailable")
    relative = Path(path)
    if (relative.is_absolute() or path in (".", "..") or ".." in relative.parts
            or "\\" in path or "\x00" in path or relative.as_posix() != path):
        raise HTTPException(400, "Use a folder path relative to the mounted music library")
    base = root.resolve()
    candidate = base / relative
    if candidate.resolve() != candidate or not candidate.is_relative_to(base):
        raise HTTPException(400, "Folder must stay inside the mounted music library")
    if not candidate.is_dir():
        raise HTTPException(404, "Folder is not mounted or is not a directory")
    return candidate


def _admin(user: CurrentUser) -> None:
    if user.role != "admin":
        raise HTTPException(403, "Admin approval required")


@router.get("")
def list_folders(_user: CurrentUser, db: Session = Depends(get_db)) -> dict[str, list[dict[str, str | bool]]]:
    paths = _paths(db)
    items: list[dict[str, str | bool]] = []
    for path in paths:
        try:
            _folder(path)
            available = True
        except HTTPException:
            available = False
        items.append({"path": path, "available": available})
    return {"items": items}


@router.post("")
def add_folder(body: FolderIn, user: CurrentUser, db: Session = Depends(get_db)) -> dict[str, list[dict[str, str | bool]]]:
    _admin(user)
    _folder(body.path)
    paths = _paths(db)
    if body.path not in paths:
        paths.append(body.path)
        paths.sort(key=str.casefold)
        row = db.get(Setting, KEY)
        if row is None:
            db.add(Setting(key=KEY, value=json.dumps(paths)))
        else:
            row.value = json.dumps(paths)
        db.commit()
    return list_folders(user, db)


@router.delete("")
def remove_folder(body: FolderIn, user: CurrentUser, db: Session = Depends(get_db)) -> dict[str, list[dict[str, str | bool]]]:
    _admin(user)
    paths = _paths(db)
    if body.path not in paths:
        raise HTTPException(404, "Folder link not found")
    paths.remove(body.path)
    row = db.get(Setting, KEY)
    assert row is not None
    row.value = json.dumps(paths)
    db.commit()
    return list_folders(user, db)
