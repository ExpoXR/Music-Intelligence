"""Folder links stay within the mounted library and require admin actions."""

from __future__ import annotations

from pathlib import Path


def test_linked_folder_requires_mount_and_admin(client, music_dir: Path, tmp_path: Path) -> None:  # noqa: ANN001
    folder = music_dir / "Linked test folder"
    folder.mkdir(exist_ok=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    escape = music_dir / "Linked test escape"
    escape.symlink_to(outside, target_is_directory=True)
    token = client.post("/api/v1/auth/login", json={"username": "admin", "password": "test-pass-123"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    try:
        assert client.get("/api/v1/library/folders").status_code == 401
        assert client.post("/api/v1/library/folders", json={"path": folder.name}).status_code == 401
        for invalid in ("../outside", str(outside), escape.name, "missing", "Linked test folder/../outside"):
            assert client.post("/api/v1/library/folders", json={"path": invalid}, headers=headers).status_code in (400, 404)
        added = client.post("/api/v1/library/folders", json={"path": folder.name}, headers=headers)
        assert added.status_code == 200
        assert added.json() == {"items": [{"path": folder.name, "available": True}]}
        assert client.post("/api/v1/library/folders", json={"path": folder.name}, headers=headers).json() == added.json()
        assert client.get("/api/v1/library/folders", headers=headers).json() == added.json()
        removed = client.request("DELETE", "/api/v1/library/folders", json={"path": folder.name}, headers=headers)
        assert removed.json() == {"items": []}
        assert folder.is_dir()
    finally:
        escape.unlink(missing_ok=True)
        folder.rmdir()
