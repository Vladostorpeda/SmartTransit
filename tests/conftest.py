"""Общие фикстуры: отдельная временная база данных для тестов."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmp, 'test.db').as_posix()}"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from backend.app.main import app  # noqa: E402


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


def _login(client, user):
    r = client.post("/api/auth/login", json={"username": user, "password": user})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="session")
def passenger(client):
    return _login(client, "passenger")


@pytest.fixture(scope="session")
def dispatcher(client):
    return _login(client, "dispatcher")


@pytest.fixture(scope="session")
def admin(client):
    return _login(client, "admin")
