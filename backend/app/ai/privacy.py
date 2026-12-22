"""Privacy minimization before data leaves for an AI provider (plan §18).

Cloud providers receive only explicitly-allowed fields. Full filesystem paths are
never sent. Local providers are more permissive but still go through the filter.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Never sent to any provider.
_ALWAYS_BLOCKED = {"absolute_path", "relative_path", "checksum"}


@dataclass
class PrivacyPolicy:
    # Fields a provider is allowed to receive. Defaults are the safe minimum for
    # filename/metadata interpretation; the user widens these per provider (plan §18).
    allowed_cloud: set[str] = field(default_factory=lambda: {"filename", "title", "artist", "album", "duration"})
    allowed_local: set[str] = field(
        default_factory=lambda: {
            "filename", "parent_dir", "title", "artist", "album", "album_artist",
            "genre", "track_number", "year", "duration",
        }
    )


def minimize(payload: dict, policy: PrivacyPolicy, is_cloud: bool) -> dict:
    """Return only the fields this provider is permitted to see."""
    allowed = policy.allowed_cloud if is_cloud else policy.allowed_local
    return {k: v for k, v in payload.items() if k in allowed and k not in _ALWAYS_BLOCKED and v is not None}
