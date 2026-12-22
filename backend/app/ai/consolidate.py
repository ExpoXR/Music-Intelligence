"""AI assist for name-variant merging (plan §6 privacy rules).

The model only *proposes* groupings — output is schema-validated and always
user-reviewed. Only the raw names are sent; never paths, checksums or file data.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.ai.base import AIProvider, ChatMessage, GenerateRequest

_SYSTEM = (
    "You group name variants that refer to the SAME music artist or the SAME album. "
    "Consider case differences, punctuation, transliterations (including non-Latin "
    "scripts), 'The' prefixes, and minor spelling variations. Names that are merely "
    "similar but denote different artists or albums must stay separate. "
    "Only use names from the input; never invent names. "
    "Return groups of 2 or more names that belong together. "
    "Respond strictly in the requested JSON schema."
)

_MAX_NAMES_PER_REQUEST = 60


class NameGroups(BaseModel):
    groups: list[list[str]] = Field(default_factory=list)

    @field_validator("groups")
    @classmethod
    def clean_groups(cls, value: list[list[str]]) -> list[list[str]]:
        # Drop singletons and duplicates; the model must not invent names, the
        # caller filters against the input list as well.
        return [sorted({name.strip() for name in group if name.strip()}) for group in value]


async def suggest_name_groups(
    names: list[str], field: str, provider: AIProvider
) -> NameGroups:
    """Ask the AI to cluster the given raw names; deterministic code stays the fallback."""
    if field not in ("artist", "album"):
        raise ValueError("Unknown consolidation field")
    names = names[:_MAX_NAMES_PER_REQUEST]
    listing = "\n".join(f"- {name}" for name in names)
    request = GenerateRequest(messages=[
        ChatMessage("system", _SYSTEM),
        ChatMessage("user", f"Group these {field} name variants that refer to the same {field}:\n{listing}"),
    ])
    result = await provider.generate_structured(request, NameGroups)
    allowed = set(names)
    groups = NameGroups(groups=[
        [name for name in group if name in allowed] for group in result.groups
    ])
    return NameGroups(groups=[g for g in groups.groups if len(g) >= 2])
