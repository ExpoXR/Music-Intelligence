"""AI routing modes and provider selection (plan §6).

Hard rule enforced here: a cloud provider is NEVER selected unless cloud
processing has been explicitly authorized. No silent cloud fallback.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class AIMode(str, Enum):
    LOCAL_ONLY = "local_only"
    CLOUD_ONLY = "cloud_only"
    HYBRID = "hybrid"
    AUTOMATIC = "automatic"
    MANUAL = "manual"
    NO_AI = "no_ai"


@dataclass
class ProviderHandle:
    """What the router needs to know about a provider, without instantiating it."""

    id: int
    name: str
    is_cloud: bool
    enabled: bool = True
    priority: int = 0  # higher first


def _eligible(providers: list[ProviderHandle], mode: AIMode, cloud_authorized: bool) -> list[ProviderHandle]:
    out = []
    for p in providers:
        if not p.enabled:
            continue
        if p.is_cloud and not cloud_authorized:
            continue  # never use cloud without explicit authorization
        if mode == AIMode.LOCAL_ONLY and p.is_cloud:
            continue
        if mode == AIMode.CLOUD_ONLY and not p.is_cloud:
            continue
        out.append(p)
    return out


def build_fallback_chain(
    providers: list[ProviderHandle],
    mode: AIMode,
    cloud_authorized: bool,
    preferred_id: int | None = None,
) -> list[ProviderHandle]:
    """Ordered providers to try. Empty for NO_AI or when nothing is eligible."""
    if mode == AIMode.NO_AI:
        return []

    eligible = _eligible(providers, mode, cloud_authorized)

    if mode == AIMode.MANUAL:
        return [p for p in eligible if p.id == preferred_id]

    # Local first, then (if authorized) cloud; higher priority first within each tier.
    def key(p: ProviderHandle) -> tuple[int, int]:
        return (1 if p.is_cloud else 0, -p.priority)

    return sorted(eligible, key=key)


def select_provider(
    providers: list[ProviderHandle],
    mode: AIMode,
    cloud_authorized: bool,
    preferred_id: int | None = None,
) -> ProviderHandle | None:
    chain = build_fallback_chain(providers, mode, cloud_authorized, preferred_id)
    return chain[0] if chain else None
