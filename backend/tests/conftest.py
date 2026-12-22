"""Isolated test app: temp DB dir via env, fixed admin password, no prod library."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("APP_DATA_PATH", tempfile.mkdtemp(prefix="mi-test-"))
os.environ.setdefault("MUSIC_LIBRARY_PATH", tempfile.mkdtemp(prefix="mi-music-"))
os.environ.setdefault("ADMIN_USERNAME", "admin")
os.environ.setdefault("ADMIN_PASSWORD", "test-pass-123")


@pytest.fixture()
def music_dir() -> Path:
    return Path(os.environ["MUSIC_LIBRARY_PATH"])


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:  # triggers lifespan (init_db + bootstrap)
        yield c
