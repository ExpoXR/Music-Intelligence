"""Phase 1 checks: health, status, auth round-trip, protection."""

from __future__ import annotations


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_system_status(client):
    body = client.get("/api/v1/system/status").json()
    assert body["status"] == "ok"
    assert body["metadata_write_enabled"] is False  # safe default (plan §19, §25)


def test_me_requires_auth(client):
    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_and_me(client):
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"})
    assert r.status_code == 200
    token = r.json()["token"]
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "admin"


def test_bad_password_rejected(client):
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    assert r.status_code == 401
