"""Stage 2: AI interpretation of ambiguous filenames into search candidates (plan §9).

The model proposes possibilities only — it must not invent verified facts. Output
is schema-validated; it is never written to files.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.ai.base import AIProvider, GenerateRequest
from app.ai.openai_compatible import message

_SYSTEM = (
    "You interpret ambiguous music file names and tags into possible search terms. "
    "Propose possibilities only. Do NOT invent facts you are not given. "
    "Understand original scripts and diacritics, including Cyrillic, Arabic, and Romanian. "
    "Keep original-script names; put transliterations only in alternatives. "
    "Do not treat unfamiliar scripts as gibberish. Respond strictly in the requested JSON schema."
)


class FilenameInterpretation(BaseModel):
    artist: str | None = None
    title: str | None = None
    album: str | None = None
    alternative_spellings: list[str] = Field(default_factory=list)
    transliterations: list[str] = Field(default_factory=list)
    search_queries: list[str] = Field(default_factory=list)
    observations: list[str] = Field(default_factory=list)


async def interpret_filename(
    filename: str, provider: AIProvider, existing_tags: dict | None = None, parent_folder: str | None = None,
) -> FilenameInterpretation:
    context = f"Filename: {filename}"
    if parent_folder:
        context += f"\nParent folder (may be artist or album): {parent_folder}"
    if existing_tags:
        context += f"\nExisting tags: {existing_tags}"
    request = GenerateRequest(messages=[message("system", _SYSTEM), message("user", context)])
    result = await provider.generate_structured(request, FilenameInterpretation)
    return result  # already validated as FilenameInterpretation
