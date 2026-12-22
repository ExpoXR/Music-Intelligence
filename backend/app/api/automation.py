"""Scan schedule settings, disabled by default."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.automation import schedule, set_schedule
from app.db import get_db
from app.deps import CurrentUser

router = APIRouter(prefix="/api/v1/automation", tags=["automation"])


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scan_interval_hours: int = Field(ge=0, le=168)


@router.get("")
def get_schedule(db: Session = Depends(get_db)) -> dict:
    return schedule(db)


@router.put("")
def update_schedule(body: ScheduleIn, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    return set_schedule(db, body.scan_interval_hours)
