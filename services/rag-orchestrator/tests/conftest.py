import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))
sys.path.insert(1, str(Path(__file__).parents[2].parent))

from main import app


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
