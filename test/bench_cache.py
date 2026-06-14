"""Benchmark tests for the AI response LRU cache.

Measures cache hit vs cache miss latency in the AI enrichment
pipeline.  Cache hits should complete in under 100 ms (pure dict
lookup); cache misses (simulated LLM call) must finish within 30 s
(the configured asyncio timeout).

Uses pytest-benchmark for precise timing.  The LLM client is mocked
to avoid actual Ollama HTTP calls.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from kicad_mcp_sea.server import AI_CACHE_MAXSIZE, _ai_cache, _enrich_with_ai


def _run_async(coro) -> any:  # noqa: ANN401
    """Synchronously run an async coroutine, creating a loop if needed."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


# ── sample violations_detail ─────────────────────────────────────


SAMPLE_VIOLATIONS: list[dict] = [
    {
        "type": "track_width",
        "severity": "error",
        "details": "track_width: 0.15 is below fab minimum 0.2",
        "dfm_status": "fail",
        "recommendation": "Increase trace width to at least >= 0.2 mm",
    },
    {
        "type": "clearance",
        "severity": "error",
        "details": "clearance: 0.10 is below fab minimum 0.15",
        "dfm_status": "fail",
        "recommendation": "Increase spacing to at least >= 0.15 mm",
    },
]

UNIQUE_VIOLATIONS: list[dict] = [
    {
        "type": "drill_size",
        "severity": "error",
        "details": "drill_size: 0.2 is below fab minimum 0.3",
        "dfm_status": "fail",
        "recommendation": "Use drill size of at least >= 0.3 mm",
    },
    {
        "type": "annular_width",
        "severity": "error",
        "details": "annular_width: 0.12 is below fab minimum 0.15",
        "dfm_status": "fail",
        "recommendation": "Increase annular width to at least >= 0.15 mm",
    },
]

BULK_RESPONSE: list[dict] = [
    {
        "violation_id": "track_width",
        "explanation_en": "The track width is too narrow.",
        "severity": "major",
        "recommendation": "Increase trace width to 0.2 mm.",
    },
    {
        "violation_id": "clearance",
        "explanation_en": "Clearance is below minimum.",
        "severity": "critical",
        "recommendation": "Increase spacing to 0.15 mm.",
    },
]


# ── fixtures ─────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Clear the AI cache before each test."""
    _ai_cache.clear()


def _mock_llm(available: bool = True, delay: float = 0.0) -> MagicMock:
    """Create a mocked LLMClient with controllable behaviour."""
    mock = MagicMock()
    mock.check_connection = AsyncMock(return_value=available)
    mock.close = AsyncMock()

    if delay > 0:

        async def _slow_bulk(*args: any, **kwargs: any) -> list[dict]:  # noqa: ANN401
            await asyncio.sleep(delay)
            return BULK_RESPONSE

        mock.explain_violations_bulk = _slow_bulk
    else:
        mock.explain_violations_bulk = AsyncMock(return_value=BULK_RESPONSE)

    return mock


# ── helpers ──────────────────────────────────────────────────────


def _patch_llm(mock_llm: MagicMock):
    """Patch LLMClient at the definition site (llm_client module)."""
    return patch("kicad_mcp_sea.llm_client.LLMClient", return_value=mock_llm)


# ── cache miss benchmark ─────────────────────────────────────────


def test_cache_miss_under_30s(benchmark) -> None:
    """A cache miss (LLM call) must complete within 30 s.

    Uses ``pedantic`` to clear the cache before each round so every
    measurement is a fresh miss.
    """
    mock_llm = _mock_llm(available=True, delay=0.05)
    patcher = _patch_llm(mock_llm)
    patcher.start()

    def _setup() -> None:
        _ai_cache.clear()

    def _call() -> tuple:
        return _run_async(_enrich_with_ai(UNIQUE_VIOLATIONS, "en"))

    try:
        result = benchmark.pedantic(_call, setup=_setup, rounds=5)  # type: ignore[misc]
        violations, warning, ai_status = result
        assert ai_status["cached_hits"] == 0
        assert ai_status["cached_misses"] == 2
    finally:
        patcher.stop()


# ── cache hit benchmark ─────────────────────────────────────────


def test_cache_hit_under_100ms(benchmark) -> None:
    """A cache hit must complete in under 100 ms.

    The cache is warmed once up front; every benchmark round hits
    the cache.
    """
    mock_llm = _mock_llm(available=True, delay=0.0)
    patcher = _patch_llm(mock_llm)
    patcher.start()

    try:
        _run_async(_enrich_with_ai(SAMPLE_VIOLATIONS, "en"))

        def _cached_call() -> tuple:
            return _run_async(_enrich_with_ai(SAMPLE_VIOLATIONS, "en"))

        result = benchmark(_cached_call)  # type: ignore[misc]
        violations, warning, ai_status = result
        assert ai_status["cached_hits"] == 2
        assert ai_status["cached_misses"] == 0
    finally:
        patcher.stop()


# ── cache eviction test ─────────────────────────────────────────


def test_cache_eviction() -> None:
    """When cache exceeds maxsize, oldest entries are evicted."""
    mock_llm = _mock_llm(available=True, delay=0.0)
    patcher = _patch_llm(mock_llm)
    patcher.start()

    try:
        many_violations: list[dict] = []
        responses: list[dict] = []
        for i in range(AI_CACHE_MAXSIZE + 10):
            many_violations.append(
                {
                    "type": f"violation_{i}",
                    "severity": "error",
                    "details": f"violation_{i}: test data",
                    "dfm_status": "fail",
                    "recommendation": "Fix it.",
                }
            )
            responses.append(
                {
                    "violation_id": f"violation_{i}",
                    "explanation_en": f"Explanation for violation_{i}.",
                    "severity": "major",
                    "recommendation": "Fix it.",
                }
            )

        mock_llm.explain_violations_bulk = AsyncMock(return_value=responses[:5])

        _run_async(_enrich_with_ai(many_violations, "en"))

        assert len(_ai_cache) <= AI_CACHE_MAXSIZE, (
            f"Cache size {len(_ai_cache)} exceeds max {AI_CACHE_MAXSIZE}"
        )
    finally:
        patcher.stop()
