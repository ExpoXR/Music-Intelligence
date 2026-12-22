"""Phase 4 checks: provider, routing, privacy, fallback, interpretation, API.
All offline — HTTP mocked via httpx.MockTransport (plan §27)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.ai.base import GenerateRequest
from app.ai.interpret import FilenameInterpretation, interpret_filename
from app.ai.openai_compatible import OpenAICompatibleProvider, StructuredOutputError, message
from app.ai.privacy import PrivacyPolicy, minimize
from app.ai.routing import AIMode, ProviderHandle, build_fallback_chain, select_provider
from app.ai.service import AllProvidersFailed, generate_with_fallback


def _provider(handler, **kw) -> OpenAICompatibleProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://test/v1")
    return OpenAICompatibleProvider(name="t", base_url="http://test/v1", model="m1", client=client, **kw)


# --- OpenAI-compatible provider ---

def test_list_models():
    def h(_req):
        return httpx.Response(200, json={"data": [{"id": "m1"}, {"id": "m2"}]})
    models = asyncio.run(_provider(h).list_models())
    assert [m.id for m in models] == ["m1", "m2"]


def test_generate_parses_text_and_usage():
    def h(_req):
        return httpx.Response(200, json={
            "model": "m1",
            "choices": [{"message": {"content": "hello"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 7, "total_tokens": 12},
        })
    res = asyncio.run(_provider(h).generate(GenerateRequest(messages=[message("user", "hi")])))
    assert res.text == "hello" and res.usage.total_tokens == 12


def test_generate_structured_validates():
    payload = {"artist": "Fairuz", "title": "Kan Ana Tahoun", "search_queries": ["Fairuz Kan Ana"]}

    def h(_req):
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}]})
    out = asyncio.run(_provider(h).generate_structured(
        GenerateRequest(messages=[message("user", "x")]), FilenameInterpretation))
    assert isinstance(out, FilenameInterpretation) and out.artist == "Fairuz"


def test_generate_structured_rejects_garbage():
    def h(_req):
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})
    with pytest.raises(StructuredOutputError):
        asyncio.run(_provider(h).generate_structured(
            GenerateRequest(messages=[message("user", "x")]), FilenameInterpretation))


def test_health_check_false_on_error():
    def h(_req):
        raise httpx.ConnectError("down")
    assert asyncio.run(_provider(h).health_check()) is False


# --- routing (plan §6) ---

LOCAL = ProviderHandle(id=1, name="ollama", is_cloud=False, priority=1)
LOCAL2 = ProviderHandle(id=2, name="lmstudio", is_cloud=False, priority=0)
CLOUD = ProviderHandle(id=3, name="openai", is_cloud=True, priority=5)
ALL = [LOCAL, LOCAL2, CLOUD]


def test_local_only_never_picks_cloud():
    assert select_provider(ALL, AIMode.LOCAL_ONLY, cloud_authorized=True).is_cloud is False


def test_cloud_never_used_without_authorization():
    chain = build_fallback_chain(ALL, AIMode.HYBRID, cloud_authorized=False)
    assert all(not p.is_cloud for p in chain)
    # cloud_only with no authorization -> nothing eligible
    assert select_provider(ALL, AIMode.CLOUD_ONLY, cloud_authorized=False) is None


def test_hybrid_orders_local_before_cloud():
    chain = build_fallback_chain(ALL, AIMode.HYBRID, cloud_authorized=True)
    assert chain[0].is_cloud is False and chain[-1].is_cloud is True


def test_no_ai_and_manual():
    assert build_fallback_chain(ALL, AIMode.NO_AI, cloud_authorized=True) == []
    assert select_provider(ALL, AIMode.MANUAL, cloud_authorized=True, preferred_id=2).id == 2


# --- privacy (plan §18) ---

def test_privacy_cloud_is_minimal_and_blocks_paths():
    payload = {"filename": "x.mp3", "artist": "A", "relative_path": "secret/x.mp3", "parent_dir": "secret"}
    out = minimize(payload, PrivacyPolicy(), is_cloud=True)
    assert "relative_path" not in out and "parent_dir" not in out
    assert out == {"filename": "x.mp3", "artist": "A"}


def test_privacy_local_more_permissive_still_blocks_path():
    payload = {"filename": "x.mp3", "parent_dir": "d", "relative_path": "d/x.mp3"}
    out = minimize(payload, PrivacyPolicy(), is_cloud=False)
    assert "parent_dir" in out and "relative_path" not in out


# --- fallback execution ---

class _Flaky:
    name = "flaky"

    def __init__(self, fail):
        self.fail = fail

    async def generate(self, _req):
        if self.fail:
            raise RuntimeError("boom")
        from app.ai.base import GenerateResult
        return GenerateResult(text="ok")


def test_fallback_uses_next_on_failure():
    prov, res = asyncio.run(generate_with_fallback(
        [_Flaky(True), _Flaky(False)], GenerateRequest(messages=[message("user", "x")])))
    assert res.text == "ok"


def test_fallback_all_fail_raises():
    with pytest.raises(AllProvidersFailed):
        asyncio.run(generate_with_fallback([_Flaky(True)], GenerateRequest(messages=[message("user", "x")])))


# --- interpretation with a fake provider ---

class _FakeAI:
    name = "fake"
    is_cloud = False

    async def generate_structured(self, _req, schema):
        assert "Parent folder (may be artist or album): Album" in _req.messages[-1].content
        return schema(artist="فيروز", title="كان عنا طاحون", transliterations=["Fairuz"])


def test_interpret_filename():
    out = asyncio.run(interpret_filename("فيروز - كان عنا طاحون.mp3", _FakeAI(), parent_folder="Album"))
    assert out.artist == "فيروز" and "Fairuz" in out.transliterations


# --- API ---

def test_providers_crud_and_secret_masking(client):
    assert client.post("/api/v1/ai/providers", json={"name": "x", "base_url": "http://x"}).status_code == 401

    tok = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}
    created = client.post("/api/v1/ai/providers", headers=hdr, json={
        "name": "ollama-local", "base_url": "http://ollama:11434/v1", "api_key": "secret-key", "model": "llama3",
    })
    assert created.status_code == 201
    body = created.json()
    assert body["has_api_key"] is True and "api_key" not in body

    listed = client.get("/api/v1/ai/providers").json()
    assert any(p["name"] == "ollama-local" and "api_key" not in p for p in listed)


def test_usage_empty(client):
    u = client.get("/api/v1/ai/usage").json()
    assert u["total_tokens"] == 0 and u["estimated_cost_cents"] == 0.0


def test_discover_requires_auth(client):
    assert client.post("/api/v1/ai/providers/discover").status_code == 401


def test_model_choice_is_admin_only_and_must_be_discovered(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import uuid4

    from app.ai.base import ModelInfo
    from app.api import ai as ai_api
    from app.db import SessionLocal
    from app.models import AIProvider, User
    from app.security import hash_password

    class LocalModels:
        async def list_models(self) -> list[ModelInfo]:
            return [ModelInfo(id="model-a", extra={"id": "model-a"}),
                    ModelInfo(id="model-b", extra={"id": "model-b"})]

    monkeypatch.setattr(ai_api, "build_provider", lambda _row: LocalModels())
    with SessionLocal() as db:
        provider = AIProvider(name=f"test-{uuid4().hex}", base_url="http://local.invalid/v1", model="model-a")
        viewer = User(username=f"viewer-{uuid4().hex}", password_hash=hash_password("viewer-pass"), role="viewer")
        db.add_all([provider, viewer])
        db.commit()
        provider_id = provider.id
        viewer_name = viewer.username
    admin = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    viewer_token = client.post("/api/v1/auth/login", json={"username": viewer_name, "password": "viewer-pass"}).json()["token"]
    route = f"/api/v1/ai/providers/{provider_id}/model"
    assert client.put(route, json={"model": "model-b"}, headers={"Authorization": f"Bearer {viewer_token}"}).status_code == 403
    assert client.put(route, json={"model": "unlisted"}, headers={"Authorization": f"Bearer {admin}"}).status_code == 422
    changed = client.put(route, json={"model": "model-b"}, headers={"Authorization": f"Bearer {admin}"})
    assert changed.status_code == 200 and changed.json()["model"] == "model-b"
    assert "api_key" not in changed.json()


def test_automatic_discovery_stays_local(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from uuid import uuid4

    from app.ai.base import ModelInfo
    from app.api import ai as ai_api
    from app.db import SessionLocal
    from app.models import AIProvider

    with SessionLocal() as db:
        db.add(AIProvider(name=f"cloud-{uuid4().hex}", base_url="https://cloud.invalid/v1", is_cloud=True))
        db.commit()
    checked: list[bool] = []

    class LocalModels:
        async def list_models(self) -> list[ModelInfo]:
            return [ModelInfo(id="local-choice", extra={"id": "local-choice"})]

    def provider(row: AIProvider) -> LocalModels:
        checked.append(row.is_cloud)
        return LocalModels()

    monkeypatch.setattr(ai_api, "build_provider", provider)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    result = client.post("/api/v1/ai/providers/discover?local_only=true", headers={"Authorization": f"Bearer {token}"})
    assert result.status_code == 200 and checked and not any(checked)
    assert all(not item["name"].startswith("cloud-") for item in result.json()["providers"])


def test_system_status_reports_writer_warning(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from app.api import system
    from app.config import get_settings

    current = get_settings()
    monkeypatch.setattr(system, "get_settings", lambda: SimpleNamespace(
        ai_mode=current.ai_mode, ai_cloud_enabled=current.ai_cloud_enabled,
        metadata_write_enabled=current.metadata_write_enabled,
        music_library_path=current.music_library_path,
        writer_url="http://writer.invalid", writer_token="private"))
    monkeypatch.setattr(system.httpx, "get", lambda *_args, **_kwargs: httpx.Response(503))
    result = client.get("/api/v1/system/status")
    assert result.status_code == 200 and result.json()["status"] == "warning"
    assert any(check["name"] == "File writer" and check["status"] == "warning" for check in result.json()["checks"])
