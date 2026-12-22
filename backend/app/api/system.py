"""System status (plan §22: GET /api/v1/system/status)."""

from __future__ import annotations

import httpx
from fastapi import APIRouter
from sqlalchemy import text

from app import __version__
from app.config import get_settings
from app.db import SessionLocal

router = APIRouter(prefix="/api/v1/system", tags=["system"])


@router.get("/status")
def status() -> dict:
    s = get_settings()
    checks: list[dict[str, str]] = []
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks.append({"name": "Database", "status": "ok", "detail": "Connected"})
    except Exception:  # noqa: BLE001 - report the failure through status
        checks.append({"name": "Database", "status": "error", "detail": "Unavailable"})
    library_ok = s.music_library_path is not None and s.music_library_path.is_dir()
    checks.append({"name": "Music folder", "status": "ok" if library_ok else "error",
                   "detail": "Available" if library_ok else "Unavailable"})
    if s.writer_url and s.writer_token:
        try:
            response = httpx.get(f"{s.writer_url.rstrip('/')}/health",
                                 headers={"Authorization": f"Bearer {s.writer_token}"}, timeout=2)
            writer_ok = response.status_code == 200
        except httpx.HTTPError:
            writer_ok = False
        checks.append({"name": "File writer", "status": "ok" if writer_ok else "warning",
                       "detail": "Available" if writer_ok else "Unavailable; file changes paused"})
    elif s.writer_url or s.metadata_write_enabled:
        checks.append({"name": "File writer", "status": "warning", "detail": "Not configured"})
    overall = "error" if any(check["status"] == "error" for check in checks) else (
        "warning" if any(check["status"] == "warning" for check in checks) else "ok")
    return {
        "name": "music-intelligence",
        "version": __version__,
        "status": overall,
        "checks": checks,
        "ai_mode": s.ai_mode,
        "ai_cloud_enabled": s.ai_cloud_enabled,
        "metadata_write_enabled": s.metadata_write_enabled,
        "music_library_configured": s.music_library_path is not None,
    }
