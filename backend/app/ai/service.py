"""Execute a generation across a fallback chain (plan §6 fallback strategies)."""

from __future__ import annotations

import logging

from app.ai.base import AIProvider, GenerateRequest, GenerateResult

log = logging.getLogger("music_intelligence.ai")


class AllProvidersFailed(Exception):
    pass


async def generate_with_fallback(
    providers: list[AIProvider], request: GenerateRequest
) -> tuple[AIProvider, GenerateResult]:
    """Try each provider in order; return the first success. Caller builds the chain
    (already filtered for mode + cloud authorization by the router)."""
    last_error: Exception | None = None
    for provider in providers:
        try:
            result = await provider.generate(request)
            return provider, result
        except Exception as exc:  # noqa: BLE001 - try the next provider on any failure
            last_error = exc
            log.warning("AI provider %s failed, trying next: %s", getattr(provider, "name", "?"), exc)
    raise AllProvidersFailed(str(last_error) if last_error else "no providers available")
