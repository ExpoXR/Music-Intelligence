"""Build providers from stored configs and record usage (plan §4, §18)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.ai.base import Usage
from app.ai.openai_compatible import OpenAICompatibleProvider
from app.ai.routing import ProviderHandle
from app.models import AIProvider, AIUsage


def build_provider(row: AIProvider) -> OpenAICompatibleProvider:
    """Instantiate a usable provider from its DB row.

    ponytail: every kind maps to the OpenAI-compatible client for now; add a
    dispatch here when a native (non-compatible) client is implemented.
    """
    return OpenAICompatibleProvider(
        name=row.name,
        base_url=row.base_url,
        api_key=row.api_key,
        model=row.model,
        headers=row.headers or {},
        is_cloud=row.is_cloud,
        timeout=row.timeout,
        temperature=row.temperature,
        supports_structured=row.supports_structured,
    )


def handles(rows: list[AIProvider]) -> list[ProviderHandle]:
    return [ProviderHandle(id=r.id, name=r.name, is_cloud=r.is_cloud, enabled=r.enabled) for r in rows]


def mask(row: AIProvider) -> dict:
    """Public view of a provider — secrets never returned (plan §18)."""
    return {
        "id": row.id,
        "name": row.name,
        "kind": row.kind,
        "base_url": row.base_url,
        "model": row.model,
        "is_cloud": row.is_cloud,
        "enabled": row.enabled,
        "supports_structured": row.supports_structured,
        "has_api_key": bool(row.api_key),
    }


def record_usage(
    db: Session,
    provider_id: int | None,
    model: str | None,
    task: str | None,
    usage: Usage,
    estimated_cost_cents: float = 0.0,
) -> None:
    db.add(AIUsage(
        provider_id=provider_id,
        model=model,
        task=task,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        estimated_cost_cents=estimated_cost_cents,
    ))
    db.commit()
