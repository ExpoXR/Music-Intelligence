"""FastAPI app: lifespan bootstrap + routers."""

from __future__ import annotations

import logging
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.api import ai, analyses, artwork, audio, auth, automation, browser, changes, consolidation, folders, library, quarantine, scans, system, tracks
from app import automation as automation_service
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.models import AnalysisRun, ApplyRun, AudioFingerprintRun, ScanRun, User
from app.proposals import prune_outdated
from app.review_state import backfill_review_history
from app.security import hash_password

log = logging.getLogger("music_intelligence")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def _bootstrap_admin() -> None:
    settings = get_settings()
    with SessionLocal() as db:
        if db.scalar(select(User).limit(1)) is not None:
            return
        password = settings.admin_password or secrets.token_urlsafe(16)
        db.add(User(username=settings.admin_username, password_hash=hash_password(password), role="admin"))
        db.commit()
        if settings.admin_password is None:
            log.warning("Created admin user '%s' with generated password: %s", settings.admin_username, password)
        else:
            log.info("Created admin user '%s' from configured password.", settings.admin_username)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with SessionLocal() as db:
        removed = prune_outdated(db)
        if removed:
            log.info("Removed %s outdated un-applied metadata proposals", removed)
        backfill_review_history(db)
        for run in db.scalars(select(AnalysisRun).where(AnalysisRun.status == "running")):
            run.status = "interrupted"
        for run in db.scalars(select(ApplyRun).where(ApplyRun.status == "running")):
            run.status = "interrupted"
        for run in db.scalars(select(ScanRun).where(ScanRun.status == "running")):
            run.status = "interrupted"
        for run in db.scalars(select(AudioFingerprintRun).where(AudioFingerprintRun.status == "running")):
            run.status = "interrupted"
        db.commit()
    _bootstrap_admin()
    stop_scheduler = threading.Event()
    scheduler = threading.Thread(target=automation_service.run_scheduler, args=(stop_scheduler,), daemon=True)
    scheduler.start()
    try:
        yield
    finally:
        stop_scheduler.set()
        scheduler.join(timeout=1)


app = FastAPI(title="Music Intelligence", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(system.router)
app.include_router(auth.router)
app.include_router(scans.router)
app.include_router(tracks.router)
app.include_router(library.router)
app.include_router(ai.router)
app.include_router(changes.router)
app.include_router(analyses.router)
app.include_router(consolidation.router)
app.include_router(artwork.router)
app.include_router(audio.router)
app.include_router(automation.router)
app.include_router(browser.router)
app.include_router(folders.router)
app.include_router(quarantine.router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}
