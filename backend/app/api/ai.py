"""AI provider management (plan §17, §22). Secrets are never returned."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.registry import build_provider, mask
from app.db import get_db
from app.deps import CurrentUser
from app.models import AIProvider, AIUsage

router = APIRouter(prefix="/api/v1/ai", tags=["ai"])


class ProviderIn(BaseModel):
    name: str
    base_url: str
    kind: str = "openai_compatible"
    api_key: str | None = None
    model: str | None = None
    headers: dict = {}
    is_cloud: bool = False
    enabled: bool = True
    timeout: int = 30
    temperature: float | None = None
    supports_structured: bool = True


class ModelChoice(BaseModel):
    model: str = Field(min_length=1, max_length=256)


@router.get("/providers")
def list_providers(db: Session = Depends(get_db)) -> list[dict]:
    return [mask(r) for r in db.scalars(select(AIProvider).order_by(AIProvider.id)).all()]


@router.post("/providers", status_code=status.HTTP_201_CREATED)
def add_provider(body: ProviderIn, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    if db.scalar(select(AIProvider).where(AIProvider.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Provider name already exists")
    row = AIProvider(**body.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return mask(row)


def _get_provider(db: Session, provider_id: int) -> AIProvider:
    row = db.get(AIProvider, provider_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Provider not found")
    return row


@router.post("/providers/{provider_id}/test")
async def test_provider(provider_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    row = _get_provider(db, provider_id)
    ok = await build_provider(row).health_check()
    return {"id": provider_id, "reachable": ok}


@router.get("/providers/{provider_id}/models")
async def provider_models(provider_id: int, _user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    row = _get_provider(db, provider_id)
    try:
        models = await build_provider(row).list_models()
    except Exception as exc:  # noqa: BLE001 - endpoint may be unreachable
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not list models: {exc}") from exc
    return {"id": provider_id, "models": [{"id": m.id, **m.extra} for m in models]}


@router.put("/providers/{provider_id}/model")
async def choose_model(provider_id: int, body: ModelChoice, user: CurrentUser,
                       db: Session = Depends(get_db)) -> dict:
    if user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin approval required")
    row = _get_provider(db, provider_id)
    try:
        available = {model.id for model in await build_provider(row).list_models()}
    except Exception as exc:  # noqa: BLE001 - configured endpoint may be unavailable
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Could not verify available models") from exc
    if body.model not in available:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Model is not offered by this provider")
    row.model = body.model
    db.commit()
    return mask(row)


@router.post("/providers/discover")
async def discover(_user: CurrentUser, local_only: bool = Query(default=False), db: Session = Depends(get_db)) -> dict:
    """Health-check configured providers and list their models. No network scanning (plan §5)."""
    results = []
    for row in db.scalars(select(AIProvider).where(AIProvider.enabled.is_(True))).all():
        if local_only and row.is_cloud:
            continue
        provider = build_provider(row)
        entry = {"id": row.id, "name": row.name, "reachable": False, "models": []}
        try:
            models = await asyncio.wait_for(provider.list_models(), timeout=5)
            entry["reachable"] = True
            entry["models"] = [m.id for m in models]
            entry["recommended"] = row.model if row.model in entry["models"] else (entry["models"][0] if entry["models"] else None)
        except Exception:  # noqa: BLE001 - one bad endpoint must not fail discovery
            pass
        results.append(entry)
    return {"providers": results}


@router.get("/usage")
def usage(db: Session = Depends(get_db)) -> dict:
    total_tokens = db.scalar(select(func.coalesce(func.sum(AIUsage.total_tokens), 0))) or 0
    total_cost = db.scalar(select(func.coalesce(func.sum(AIUsage.estimated_cost_cents), 0.0))) or 0.0
    by_provider = db.execute(
        select(AIUsage.provider_id, func.sum(AIUsage.total_tokens))
        .group_by(AIUsage.provider_id)
    ).all()
    return {
        "total_tokens": int(total_tokens),
        "estimated_cost_cents": round(float(total_cost), 4),
        "by_provider": [{"provider_id": pid, "tokens": int(tok)} for pid, tok in by_provider],
    }
