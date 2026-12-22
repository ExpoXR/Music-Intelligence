"""One provider for every OpenAI-compatible endpoint (plan §4).

Covers Ollama, LM Studio, llama.cpp, LocalAI, vLLM, LiteLLM and most cloud APIs
(OpenAI, Groq, Together, OpenRouter, DeepSeek, Mistral). Native Anthropic/Gemini
clients are deferred — both also expose OpenAI-compatible endpoints.

Responses are untrusted. `generate_structured` validates against a pydantic model.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx
from pydantic import BaseModel, ValidationError

from app.ai.base import (
    Capabilities,
    ChatMessage,
    GenerateRequest,
    GenerateResult,
    ModelInfo,
    Usage,
)


class StructuredOutputError(Exception):
    """The model's reply was not valid JSON for the requested schema."""


@dataclass
class OpenAICompatibleProvider:
    name: str
    base_url: str  # includes the API root, e.g. http://ollama:11434/v1
    api_key: str | None = None
    model: str | None = None
    headers: dict = field(default_factory=dict)
    is_cloud: bool = False
    timeout: int = 30
    temperature: float | None = None
    supports_structured: bool = True
    client: httpx.AsyncClient | None = None  # injectable for tests

    def capabilities(self) -> Capabilities:
        return Capabilities(structured_output=self.supports_structured, embeddings=True, detected=False)

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json", **self.headers}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _client(self) -> tuple[httpx.AsyncClient, bool]:
        if self.client is not None:
            return self.client, False
        return httpx.AsyncClient(timeout=self.timeout, base_url=self.base_url), True

    async def _get(self, path: str) -> httpx.Response:
        client, owned = self._client()
        try:
            return await client.get(path, headers=self._headers())
        finally:
            if owned:
                await client.aclose()

    async def _post(self, path: str, body: dict) -> httpx.Response:
        client, owned = self._client()
        try:
            return await client.post(path, json=body, headers=self._headers())
        finally:
            if owned:
                await client.aclose()

    async def health_check(self) -> bool:
        try:
            resp = await self._get("/models")
            return resp.status_code < 400
        except httpx.HTTPError:
            return False

    async def list_models(self) -> list[ModelInfo]:
        resp = await self._get("/models")
        resp.raise_for_status()
        data = resp.json().get("data", [])
        return [ModelInfo(id=m["id"], extra=m) for m in data if isinstance(m, dict) and isinstance(m.get("id"), str) and m["id"]]

    def _chat_body(self, request: GenerateRequest) -> dict:
        body: dict = {
            "model": request.model or self.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        temp = request.temperature if request.temperature is not None else self.temperature
        if temp is not None:
            body["temperature"] = temp
        if request.max_tokens is not None:
            body["max_tokens"] = request.max_tokens
        return body

    @staticmethod
    def _parse_chat(payload: dict) -> GenerateResult:
        choice = (payload.get("choices") or [{}])[0]
        text = (choice.get("message") or {}).get("content", "") or ""
        u = payload.get("usage") or {}
        return GenerateResult(
            text=text,
            model=payload.get("model"),
            usage=Usage(
                prompt_tokens=u.get("prompt_tokens", 0),
                completion_tokens=u.get("completion_tokens", 0),
                total_tokens=u.get("total_tokens", 0),
            ),
            raw=payload,
        )

    async def generate(self, request: GenerateRequest) -> GenerateResult:
        resp = await self._post("/chat/completions", self._chat_body(request))
        resp.raise_for_status()
        return self._parse_chat(resp.json())

    async def generate_structured(self, request: GenerateRequest, schema: type[BaseModel]) -> BaseModel:
        body = self._chat_body(request)
        if self.supports_structured:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
            }
        resp = await self._post("/chat/completions", body)
        resp.raise_for_status()
        text = self._parse_chat(resp.json()).text
        try:
            return schema.model_validate_json(text)
        except (ValidationError, json.JSONDecodeError) as exc:
            raise StructuredOutputError(f"Invalid structured output: {exc}") from exc

    async def embed(self, text: str) -> list[float]:
        resp = await self._post("/embeddings", {"model": self.model, "input": text})
        resp.raise_for_status()
        return resp.json()["data"][0]["embedding"]


def message(role: str, content: str) -> ChatMessage:
    return ChatMessage(role=role, content=content)
