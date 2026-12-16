import os
from unittest.mock import patch

from config import Settings


class TestSettings:
    def test_default_db_path(self):
        with patch.dict(os.environ, {}, clear=True):
            assert Settings().db_path == "/data/mnemosyne.db"

    def test_default_service_port(self):
        with patch.dict(os.environ, {}, clear=True):
            assert Settings().service_port == 8000

    def test_environment_overrides(self):
        with patch.dict(
            os.environ,
            {
                "MNEMOSYNE_DB_PATH": "/tmp/x.db",
                "SERVICE_PORT": "9000",
            },
            clear=True,
        ):
            settings = Settings()

        assert settings.db_path == "/tmp/x.db"
        assert settings.service_port == 9000
