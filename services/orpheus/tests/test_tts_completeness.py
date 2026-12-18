import asyncio
from unittest.mock import AsyncMock

import pytest
from models import SCRIPT_60S, TTSResult
from tts_verification import (
    DURATION_TOLERANCE_SECONDS,
    EXPECTED_DURATION_SECONDS,
    MAX_DURATION_SECONDS,
    MIN_DURATION_SECONDS,
    assert_results_complete,
    completeness_problems,
    render_identical_script,
    verify_completeness,
)


def _complete_result(seconds: float = 60.0, size: int = 1024) -> TTSResult:
    return TTSResult(
        audio=b"a" * size,
        duration_seconds=seconds,
        byte_length=size,
        status="ok",
    )


def test_verification_helper_accepts_complete_results_within_tolerance():
    assert DURATION_TOLERANCE_SECONDS == 5.0
    assert MIN_DURATION_SECONDS == 55.0
    assert MAX_DURATION_SECONDS == 65.0
    results = {
        "elevenlabs": _complete_result(seconds=MIN_DURATION_SECONDS),
        "azure": _complete_result(seconds=EXPECTED_DURATION_SECONDS),
    }

    assert verify_completeness(results) == {"elevenlabs": [], "azure": []}
    assert_results_complete(results)


@pytest.mark.parametrize(
    "result",
    [
        TTSResult(audio=b"", duration_seconds=60.0, byte_length=0),
        TTSResult(audio=b"a" * 256, duration_seconds=12.5, byte_length=256),
        TTSResult(audio=b"a" * 256, duration_seconds=80.0, byte_length=256),
        TTSResult(
            audio=b"a" * 256, duration_seconds=60.0, byte_length=256, status="error"
        ),
    ],
)
@pytest.mark.parametrize("provider", ["elevenlabs", "azure"])
def test_verification_flags_empty_truncated_or_failed_payloads_as_incomplete(
    provider, result
):
    problems = completeness_problems(provider, result)

    assert problems
    assert all(problem.startswith(f"{provider}:") for problem in problems)
    assert verify_completeness({provider: result}) == {provider: problems}
    with pytest.raises(AssertionError):
        assert_results_complete({provider: result})


def test_assert_results_complete_reports_only_the_incomplete_provider():
    results = {
        "elevenlabs": _complete_result(),
        "azure": TTSResult(audio=b"", duration_seconds=60.0, byte_length=0),
    }

    with pytest.raises(AssertionError) as excinfo:
        assert_results_complete(results)

    message = str(excinfo.value)
    assert "azure" in message
    assert "elevenlabs" not in message


def test_identical_script_is_passed_byte_identical_to_both_provider_clients():
    elevenlabs_client = AsyncMock(return_value=_complete_result())
    azure_client = AsyncMock(return_value=_complete_result())

    results = asyncio.run(
        render_identical_script(
            SCRIPT_60S,
            elevenlabs_client=elevenlabs_client,
            azure_client=azure_client,
        )
    )

    elevenlabs_client.assert_awaited_once_with(SCRIPT_60S)
    azure_client.assert_awaited_once_with(SCRIPT_60S)
    elevenlabs_script = elevenlabs_client.await_args.args[0]
    azure_script = azure_client.await_args.args[0]
    assert elevenlabs_script == azure_script == SCRIPT_60S
    assert elevenlabs_script.encode("utf-8") == azure_script.encode("utf-8")
    assert_results_complete(results)


def test_identical_script_render_flags_empty_payload_from_either_provider():
    empty_result = TTSResult(audio=b"", duration_seconds=60.0, byte_length=0)

    for empty_provider in ("elevenlabs_client", "azure_client"):
        clients = {
            "elevenlabs_client": AsyncMock(return_value=_complete_result()),
            "azure_client": AsyncMock(return_value=_complete_result()),
        }
        clients[empty_provider] = AsyncMock(return_value=empty_result)

        with pytest.raises(AssertionError) as excinfo:
            asyncio.run(render_identical_script(SCRIPT_60S, **clients))

        assert empty_provider.replace("_client", "") in str(excinfo.value)
