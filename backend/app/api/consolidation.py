"""Reviewable artist and album name consolidation."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import consolidation
from app.ai.consolidate import suggest_name_groups
from app.ai.registry import build_provider, handles
from app.ai.routing import AIMode, build_fallback_chain
from app.config import get_settings
from app.db import get_db
from app.deps import CurrentUser
from app.models import AIProvider, NameMergeDecision

router = APIRouter(prefix="/api/v1/consolidation", tags=["consolidation"])
log = logging.getLogger("music_intelligence.consolidation")


class MergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    canonical: str = Field(min_length=1, max_length=512)
    variants: list[str] = Field(min_length=1, max_length=100)
    artist_scope: str | None = Field(default=None, max_length=512)


class DismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    members_key: str = Field(min_length=1, max_length=4096)


def _field(field: str) -> str:
    if field not in ("artist", "album"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown consolidation field")
    return field


@router.get("/{field}s")
def groups(field: str, db: Session = Depends(get_db)) -> dict:
    field = _field(field)
    found = consolidation.artist_groups(db) if field == "artist" else consolidation.album_groups(db)
    merges = db.scalars(select(NameMergeDecision).where(NameMergeDecision.field == field)
                        .order_by(NameMergeDecision.id.desc())).all()
    return {
        "groups": found,
        "merges": [{"id": m.id, "canonical": m.canonical, "variants": m.variants,
                    "artist_scope": m.artist_scope,
                    "created_at": m.created_at} for m in merges],
        "merge_status": consolidation.merge_status(db, field),
    }


@router.post("/{field}/merge", status_code=status.HTTP_201_CREATED)
def merge(field: str, body: MergeIn, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    field = _field(field)
    try:
        decision = consolidation.create_merge(db, field, body.canonical, body.variants, body.artist_scope)
        count = consolidation.merge_into_proposals(db, decision)
        return {"id": decision.id, "field": field, "canonical": decision.canonical,
                "variants": decision.variants, "artist_scope": decision.artist_scope,
                "proposals_created": count}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc


@router.delete("/{field}/merges/{decision_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_merge(field: str, decision_id: int, _user: CurrentUser,
                 db: Session = Depends(get_db)) -> Response:
    field = _field(field)
    try:
        consolidation.remove_merge(db, decision_id, field)
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{field}/dismiss", status_code=status.HTTP_201_CREATED)
def dismiss(field: str, body: DismissIn, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    field = _field(field)
    consolidation.dismiss_group(db, field, body.members_key)
    return {"dismissed": body.members_key}


@router.get("/{field}/ai-suggestions")
async def ai_suggestions(field: str, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    field = _field(field)
    if field == "album":
        return {"field": field, "groups": [], "note": "Album AI assist requires artist-scoped prompts"}
    counts = consolidation.count_names(db, field)
    clustered = {v["name"] for group in consolidation.build_groups(counts, field)
                 for v in group["variants"]}
    covered = consolidation.covered_by_merges(db, field)
    names = [name for name, _count in counts
             if name not in clustered and name.strip().casefold() not in covered][:60]
    if len(names) < 2:
        return {"field": field, "groups": [], "note": "No ungrouped names"}
    settings = get_settings()
    try:
        mode = AIMode(settings.ai_mode)
    except ValueError:
        mode = AIMode.LOCAL_ONLY
    rows = db.scalars(select(AIProvider).where(AIProvider.enabled.is_(True))).all()
    chain = build_fallback_chain(handles(rows), mode, settings.ai_cloud_enabled)
    by_id = {row.id: row for row in rows}
    for selected in chain:
        try:
            result = await suggest_name_groups(names, field, build_provider(by_id[selected.id]))
            return {"field": field, "ai_provider": selected.name,
                    "groups": [{"variants": g, "suggested": g[0], "similar_to_existing": False}
                               for g in result.groups]}
        except Exception as exc:  # noqa: BLE001 - try next authorized provider
            log.warning("AI name grouping failed for provider %s: %s", selected.name, type(exc).__name__)
    return {"field": field, "groups": [], "note": "No AI provider available"}
