import asyncio
from unittest.mock import AsyncMock, patch

from daily_digest import generate_digest, run_digest


class TestGenerateDigest:
    def test_only_includes_enabled_topics(self):
        services = [
            type("Service", (), {"name": "hestia", "status": "up"})(),
            type("Service", (), {"name": "pythia", "status": "down"})(),
        ]
        mock_generate = AsyncMock(return_value="## health\n## alerts")

        with (
            patch("daily_digest.check_all_services", new=AsyncMock(return_value=services)),
            patch(
                "daily_digest.get_alerts",
                new=AsyncMock(return_value=[{"severity": "warning", "name": "DiskFull"}]),
            ),
            patch("daily_digest.generate_text", new=mock_generate),
        ):
            asyncio.run(generate_digest(["health", "alerts"]))

        prompt = mock_generate.call_args.args[0]
        assert "## health" in prompt
        assert "## alerts" in prompt
        assert "## backlog" not in prompt
        assert "## releases" not in prompt


class TestRunDigest:
    def test_returns_digest_and_stores_and_sends(self):
        store_digest = AsyncMock()
        send_digest = AsyncMock()

        with (
            patch("daily_digest.get_config", new=AsyncMock(return_value=["health"])),
            patch("daily_digest.generate_digest", new=AsyncMock(return_value="daily digest")),
            patch("daily_digest.store_digest", new=store_digest),
            patch("daily_digest.send_digest", new=send_digest),
        ):
            result = asyncio.run(run_digest())

        assert result == {"digest": "daily digest", "topics": ["health"]}
        store_digest.assert_awaited_once_with("daily digest")
        send_digest.assert_awaited_once_with("daily digest")


class TestFocusCollection:
    def test_collects_focus_when_enabled(self):
        mock_generate = AsyncMock(return_value="## focus\nBackup hardening")
        with (
            patch("daily_digest.get_focus", new=AsyncMock(return_value="Backup hardening")),
            patch("daily_digest.generate_text", new=mock_generate),
        ):
            asyncio.run(generate_digest(["focus"]))

        prompt = mock_generate.call_args.args[0]
        assert "Backup hardening" in prompt

    def test_collects_focus_none(self):
        mock_generate = AsyncMock(return_value="x")
        with (
            patch("daily_digest.get_focus", new=AsyncMock(return_value=None)),
            patch("daily_digest.generate_text", new=mock_generate),
        ):
            asyncio.run(generate_digest(["focus"]))

        prompt = mock_generate.call_args.args[0]
        assert "none" in prompt
