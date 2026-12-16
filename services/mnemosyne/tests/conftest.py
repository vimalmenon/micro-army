from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def db_path(tmp_path) -> str:
    return str(tmp_path / "mnemosyne_test.db")


@pytest.fixture
def client(monkeypatch, db_path: str) -> Generator[TestClient, None, None]:
    import config

    monkeypatch.setattr(config.settings, "db_path", db_path)

    from main import app

    with TestClient(app) as c:
        yield c
