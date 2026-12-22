"""Provider-independent AI abstraction (plan §4).

Unsupported capabilities are explicit: a provider that can't embed raises
`CapabilityNotSupported` rather than pretending. No provider-specific shapes leak out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


class CapabilityNotSupported(Exception):
    """Raised when a provider is asked for a capability it does not implement."""


@dataclass
class Capabilities:
    structured_output: bool = False
    embeddings: bool = False
    vision: bool = False
    audio: bool = False
    # Whether the above were detected from the endpoint or just assumed (plan §5).
    detected: bool = False


@dataclass
class ModelInfo:
    id: str
    context_window: int | None = None
    size: str | None = None
    quantization: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class ChatMessage:
    role: str  # system | user | assistant
    content: str


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass
class GenerateRequest:
    messages: list[ChatMessage]
    model: str | None = None
    temperature: float | None = None
    max_tokens: int | None = None


@dataclass
class GenerateResult:
    text: str
    model: str | None = None
    usage: Usage = field(default_factory=Usage)
    raw: dict = field(default_factory=dict)


@runtime_checkable
class AIProvider(Protocol):
    name: str
    is_cloud: bool

    async def health_check(self) -> bool: ...
    async def list_models(self) -> list[ModelInfo]: ...
    def capabilities(self) -> Capabilities: ...
    async def generate(self, request: GenerateRequest) -> GenerateResult: ...
    async def generate_structured(self, request: GenerateRequest, schema: type) -> object: ...
    async def embed(self, text: str) -> list[float]: ...
