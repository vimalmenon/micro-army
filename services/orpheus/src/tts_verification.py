"""Completeness verification for dual-provider TTS comparison renders."""

from collections.abc import Awaitable, Callable, Mapping

from models import TTSResult

EXPECTED_HTTP_STATUS = 200
EXPECTED_DURATION_SECONDS = 60.0
DURATION_TOLERANCE_SECONDS = 5.0
MIN_DURATION_SECONDS = EXPECTED_DURATION_SECONDS - DURATION_TOLERANCE_SECONDS
MAX_DURATION_SECONDS = EXPECTED_DURATION_SECONDS + DURATION_TOLERANCE_SECONDS
_OK_STATUSES = {"ok", str(EXPECTED_HTTP_STATUS)}

ProviderClient = Callable[[str], Awaitable[TTSResult]]


def completeness_problems(provider: str, result: TTSResult) -> list[str]:
    """Return the reasons a provider's ``TTSResult`` is incomplete.

    A result is complete only when the synthesis succeeded (HTTP 200 / status
    ``ok``), carries a non-empty audio payload, and its duration is within the
    expected 55-65 second tolerance of the 60-second comparison script.
    """
    problems: list[str] = []
    if str(result.status).strip().lower() not in _OK_STATUSES:
        problems.append(
            f"{provider}: expected HTTP {EXPECTED_HTTP_STATUS} success, "
            f"got status {result.status!r}"
        )
    if result.byte_length <= 0 or not result.audio:
        problems.append(
            f"{provider}: empty payload (byte_length={result.byte_length}, "
            f"audio_bytes={len(result.audio)})"
        )
    if not MIN_DURATION_SECONDS <= result.duration_seconds <= MAX_DURATION_SECONDS:
        problems.append(
            f"{provider}: duration_seconds={result.duration_seconds} outside "
            f"{MIN_DURATION_SECONDS:.1f}-{MAX_DURATION_SECONDS:.1f}s"
        )
    return problems


def verify_completeness(
    results: Mapping[str, TTSResult],
) -> dict[str, list[str]]:
    """Return ``{provider: problems}`` for each result (empty list = complete)."""
    return {
        provider: completeness_problems(provider, result)
        for provider, result in results.items()
    }


def assert_results_complete(results: Mapping[str, TTSResult]) -> None:
    """Assert every provider result is complete, listing any incomplete ones."""
    problems = {
        provider: issues
        for provider, issues in verify_completeness(results).items()
        if issues
    }
    assert not problems, f"incomplete TTS results: {problems}"


async def render_identical_script(
    script: str,
    *,
    elevenlabs_client: ProviderClient,
    azure_client: ProviderClient,
) -> dict[str, TTSResult]:
    """Render the same script through both provider clients and verify results.

    Both clients receive the identical ``script`` string unchanged, and the
    returned results are checked with :func:`assert_results_complete`.
    """
    results = {
        "elevenlabs": await elevenlabs_client(script),
        "azure": await azure_client(script),
    }
    assert_results_complete(results)
    return results
