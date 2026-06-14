"""Tests for the ai_review MCP tool — bulk AI enrichment pipeline.

Tests the full BoardReader → DFMEngine → FabReportGenerator → LLMClient
chain with caching, bulk batching, and timeout/fallback behaviour.
"""

from __future__ import annotations

import asyncio
import copy
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastmcp import FastMCP

from kicad_mcp_sea.server import _ai_cache, get_server

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

BOARD_DATA: dict = {
    "file_name": "test.kicad_pcb",
    "board_bbox": {"width_mm": 50.0, "height_mm": 40.0},
    "copper_layer_count": 2,
    "layer_count": 2,
    "component_count": 10,
    "net_count": 5,
}

DFM_RESULT: dict = {
    "fabrication_house": {"slug": "jlpcb-1-6", "name": "JLCPCB 1-6 Layer"},
    "board_info": BOARD_DATA,
    "summary": {"total_checks": 3, "passed": 1, "warnings": 1, "failures": 1},
    "checks": [
        {
            "violation_type": "track_width",
            "severity": "warning",
            "status": "warning",
            "detail": "Track width 0.15 mm below minimum 0.2032 mm",
            "fab_limit": ">= 0.2032 mm",
        },
        {
            "violation_type": "clearance",
            "severity": "fail",
            "status": "fail",
            "detail": "Clearance 0.1 mm below minimum 0.2 mm",
            "fab_limit": ">= 0.2 mm",
        },
        {
            "violation_type": "drill_size",
            "severity": "fail",
            "status": "fail",
            "detail": "Drill size 0.2 mm below minimum 0.3 mm",
            "fab_limit": ">= 0.3 mm",
        },
    ],
}

REPORT_GENERATED: dict = {
    "header": {
        "fab_name": "JLCPCB 1-6 Layer",
        "board_name": "test.kicad_pcb",
        "generated_at": "2025-01-01T00:00:00+00:00",
        "language": "en",
    },
    "board_summary": {
        "width_mm": 50.0,
        "height_mm": 40.0,
        "layers": 2,
        "component_count": 10,
        "net_count": 5,
    },
    "dfm_summary": {
        "total_checks": 3,
        "passed": 1,
        "warnings": 1,
        "failed": 1,
    },
    "violations_detail": [
        {
            "type": "track_width",
            "severity": "warning",
            "details": "Track width 0.15 mm below minimum 0.2032 mm",
            "dfm_status": "warning",
            "dfm_detail": "Track width 0.15 mm below minimum 0.2032 mm",
            "recommendation": "Increase trace width to at least >= 0.2032 mm",
        },
        {
            "type": "clearance",
            "severity": "fail",
            "details": "Clearance 0.1 mm below minimum 0.2 mm",
            "dfm_status": "fail",
            "dfm_detail": "Clearance 0.1 mm below minimum 0.2 mm",
            "recommendation": "Increase spacing between traces to at least >= 0.2 mm",
        },
        {
            "type": "drill_size",
            "severity": "fail",
            "details": "Drill size 0.2 mm below minimum 0.3 mm",
            "dfm_status": "fail",
            "dfm_detail": "Drill size 0.2 mm below minimum 0.3 mm",
            "recommendation": "Use drill size of at least >= 0.3 mm",
        },
    ],
    "recommendations": [
        "Increase trace width to at least >= 0.2032 mm",
        "Increase spacing between traces to at least >= 0.2 mm",
        "Use drill size of at least >= 0.3 mm",
    ],
    "pricing_estimate": {
        "area_cm2": 20.0,
        "setup_cost": 120.0,
        "per_cm2_cost": 0.035,
        "total_pcb_cost": 120.7,
        "estimated_lead_time_days": 10,
    },
}

AI_RESPONSE_TRACK_WIDTH: dict = {
    "violation_id": "track_width",
    "explanation_en": "The track width is too narrow for the fab's minimum capability.",
    "severity": "major",
    "recommendation": "Increase trace width to at least 0.2032 mm.",
}

AI_RESPONSE_CLEARANCE: dict = {
    "violation_id": "clearance",
    "explanation_en": "The clearance between conductors is below the minimum.",
    "severity": "critical",
    "recommendation": "Increase spacing to at least 0.2 mm.",
}

AI_RESPONSE_DRILL_SIZE: dict = {
    "violation_id": "drill_size",
    "explanation_en": "The drill size is below the fab's minimum capability.",
    "severity": "major",
    "recommendation": "Use a drill size of at least 0.3 mm.",
}

BULK_RESPONSE_EN: list[dict] = [
    AI_RESPONSE_TRACK_WIDTH,
    AI_RESPONSE_CLEARANCE,
    AI_RESPONSE_DRILL_SIZE,
]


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


def _call_tool_sync(server: FastMCP, tool_name: str, **kwargs) -> dict:
    """Call an MCP tool synchronously (bypasses transport)."""
    coro = server.call_tool(tool_name, kwargs)
    tr = _run_async(coro)
    text = tr.content[0].text if tr.content else "{}"
    return json.loads(text)


# ---------------------------------------------------------------------------
# fixture
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Clear the AI cache before each test."""
    _ai_cache.clear()


@pytest.fixture
def server() -> FastMCP:
    """Return the singleton server instance."""
    return get_server()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestAiReview:
    """ai_review tool — full pipeline."""

    def _patch_deps(
        self,
        llm_available: bool = True,
        bulk_response: list[dict] | None = None,
        bulk_sleep: float = 0.0,
    ) -> dict:
        """Patch BoardReader, DFMEngine, FabReportGenerator, and LLMClient.

        Returns a dict of patchers for cleanup.
        """
        # BoardReader
        mock_reader = MagicMock()
        mock_reader.read_board.return_value = BOARD_DATA

        # DFMEngine
        mock_engine = MagicMock()
        mock_engine.run_dfm.return_value = DFM_RESULT

        # FabReportGenerator — use side_effect so language param is respected
        mock_report_gen = MagicMock()

        def _make_report(board_data: dict, dfm_result: dict, language: str = "en") -> dict:
            rpt = copy.deepcopy(REPORT_GENERATED)
            rpt["header"]["language"] = language
            return rpt

        mock_report_gen.generate_report.side_effect = _make_report

        # LLMClient
        mock_llm = MagicMock()
        mock_llm.check_connection = AsyncMock(return_value=llm_available)

        if bulk_response is not None:
            if bulk_sleep > 0:

                async def _slow_bulk(*args: any, **kwargs: any) -> list[dict]:  # noqa: ANN401
                    await asyncio.sleep(bulk_sleep)
                    return bulk_response

                mock_llm.explain_violations_bulk = _slow_bulk
            else:
                mock_llm.explain_violations_bulk = AsyncMock(return_value=bulk_response)
        else:
            mock_llm.explain_violations_bulk = AsyncMock(return_value=[])

        mock_llm.close = AsyncMock()

        # BoardReader is imported at module level in server.py, so patch
        # at the server module.  DFMEngine, FabReportGenerator, and LLMClient
        # are imported lazily inside the function body, so we patch at their
        # definition modules.
        patchers = {
            "board_reader": patch(
                "kicad_mcp_sea.server.BoardReader", return_value=mock_reader
            ),
            "dfm_engine": patch(
                "kicad_mcp_sea.dfm_engine.DFMEngine", return_value=mock_engine
            ),
            "fab_report": patch(
                "kicad_mcp_sea.fab_report.FabReportGenerator",
                return_value=mock_report_gen,
            ),
            "llm_client": patch(
                "kicad_mcp_sea.llm_client.LLMClient", return_value=mock_llm
            ),
        }

        for p in patchers.values():
            p.start()

        return patchers

    def _unpatch_deps(self, patchers: dict) -> None:
        for p in patchers.values():
            p.stop()

    # ── 1. enriched report ───────────────────────────────────────────

    def test_ai_review_enriched_report(self, server: FastMCP) -> None:
        """AI explanations added to each violation_detail entry."""
        patchers = self._patch_deps(
            llm_available=True, bulk_response=BULK_RESPONSE_EN
        )
        try:
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result["success"] is True
            data = result["data"]
            assert "report" in data
            assert "ai_status" in data
            report = data["report"]
            violations = report["violations_detail"]
            assert len(violations) == 3
            for v in violations:
                assert "ai_explanation" in v
                assert "explanation_en" in v["ai_explanation"]
            # Verify ai_status
            assert data["ai_status"]["cached_hits"] == 0
            assert data["ai_status"]["cached_misses"] == 3
            assert data["ai_status"]["failed"] == 0
        finally:
            self._unpatch_deps(patchers)

    # ── 2. cache hit ─────────────────────────────────────────────────

    def test_ai_review_cache_hit(self, server: FastMCP) -> None:
        """Second call with same violation type uses cache."""
        patchers = self._patch_deps(
            llm_available=True, bulk_response=BULK_RESPONSE_EN
        )
        try:
            # First call — populate cache
            result1 = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result1["success"] is True
            assert result1["data"]["ai_status"]["cached_hits"] == 0

            # Second call — should see cache hits
            result2 = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result2["success"] is True
            assert result2["data"]["ai_status"]["cached_hits"] == 3
            # No new misses
            assert result2["data"]["ai_status"]["cached_misses"] == 0
        finally:
            self._unpatch_deps(patchers)

    # ── 3. ollama fallback ───────────────────────────────────────────

    def test_ai_review_ollama_fallback(self, server: FastMCP) -> None:
        """When Ollama is down, use rule-based fallback (no ai_explanation)."""
        patchers = self._patch_deps(llm_available=False)
        try:
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result["success"] is True
            data = result["data"]
            report = data["report"]
            assert "warning" in report
            assert "Ollama not available" in report["warning"]
            violations = report["violations_detail"]
            # No ai_explanation should be set
            for v in violations:
                assert "ai_explanation" not in v
            # Rule-based recommendations still present
            for v in violations:
                assert v.get("recommendation", "") != ""
        finally:
            self._unpatch_deps(patchers)

    # ── 4. timeout fallback ──────────────────────────────────────────

    def test_ai_review_timeout(self, server: FastMCP) -> None:
        """When LLM call times out (>30s), use rule-based fallback."""
        patchers = self._patch_deps(
            llm_available=True,
            bulk_response=BULK_RESPONSE_EN,
            bulk_sleep=60.0,  # exceeds 30s timeout
        )
        try:
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result["success"] is True
            data = result["data"]
            # All violations in the batch failed due to timeout
            assert data["ai_status"]["failed"] == 3
            report = data["report"]
            warnings = report.get("warning", "")
            assert "fallback" in warnings.lower()
            # ai_explanation not set (timeout — rule-based kept)
            for v in report["violations_detail"]:
                assert "ai_explanation" not in v
        finally:
            self._unpatch_deps(patchers)

    # ── 5. empty violations ──────────────────────────────────────────

    def test_ai_review_empty_violations(self, server: FastMCP) -> None:
        """No DRC violations → no AI calls, clean report."""
        empty_report = copy.deepcopy(REPORT_GENERATED)
        empty_report["violations_detail"] = []
        empty_report["recommendations"] = []

        mock_report_gen = MagicMock()
        mock_report_gen.generate_report.return_value = empty_report

        mock_reader = MagicMock()
        mock_reader.read_board.return_value = BOARD_DATA

        mock_engine = MagicMock()
        mock_engine.run_dfm.return_value = DFM_RESULT

        with (
            patch("kicad_mcp_sea.server.BoardReader", return_value=mock_reader),
            patch("kicad_mcp_sea.dfm_engine.DFMEngine", return_value=mock_engine),
            patch(
                "kicad_mcp_sea.fab_report.FabReportGenerator",
                return_value=mock_report_gen,
            ),
        ):
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result["success"] is True
            data = result["data"]
            assert len(data["report"]["violations_detail"]) == 0
            # No warning — no violations to enrich
            assert "warning" not in data["report"]

    # ── 6. bulk batching ─────────────────────────────────────────────

    def test_ai_review_bulk(self, server: FastMCP) -> None:
        """Verify violations are batched (up to 5 per call)."""
        # Create 7 violations to test batching across multiple calls
        many_checks = []
        for i in range(7):
            many_checks.append(
                {
                    "violation_type": f"violation_{i}",
                    "severity": "fail",
                    "status": "fail",
                    "detail": f"Test violation {i}",
                    "fab_limit": ">= 0.2 mm",
                }
            )

        many_dfm = dict(DFM_RESULT)
        many_dfm["checks"] = many_checks
        many_dfm["summary"] = {
            "total_checks": 7,
            "passed": 0,
            "warnings": 0,
            "failures": 7,
        }

        mock_reader = MagicMock()
        mock_reader.read_board.return_value = BOARD_DATA

        mock_engine = MagicMock()
        mock_engine.run_dfm.return_value = many_dfm

        # FabReportGenerator needs to produce violations from the checks
        from kicad_mcp_sea.fab_report import FabReportGenerator

        real_gen = FabReportGenerator()
        real_report = real_gen.generate_report(BOARD_DATA, many_dfm, "en")

        mock_report_gen = MagicMock()
        mock_report_gen.generate_report.return_value = real_report

        # Mock LLM to return appropriate responses
        call_count = 0

        async def mock_bulk(violations: list[dict], language: str = "en") -> list[dict]:  # noqa: ANN401
            nonlocal call_count
            call_count += 1
            return [
                {
                    "violation_id": v["violation_id"],
                    "explanation_en": f"AI explanation for {v['violation_id']}",
                    "severity": "major",
                    "recommendation": "Fix it.",
                }
                for v in violations
            ]

        mock_llm = MagicMock()
        mock_llm.check_connection = AsyncMock(return_value=True)
        mock_llm.explain_violations_bulk = mock_bulk
        mock_llm.close = AsyncMock()

        with (
            patch("kicad_mcp_sea.server.BoardReader", return_value=mock_reader),
            patch("kicad_mcp_sea.dfm_engine.DFMEngine", return_value=mock_engine),
            patch(
                "kicad_mcp_sea.fab_report.FabReportGenerator",
                return_value=mock_report_gen,
            ),
            patch("kicad_mcp_sea.llm_client.LLMClient", return_value=mock_llm),
        ):
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="en",
            )
            assert result["success"] is True
            # 7 violations → 2 batches (5 + 2)
            assert call_count == 2
            data = result["data"]
            violations = data["report"]["violations_detail"]
            assert len(violations) == 7
            for v in violations:
                assert "ai_explanation" in v

    # ── 7. Malay language ────────────────────────────────────────────

    def test_ai_review_malay(self, server: FastMCP) -> None:
        """language='ms' produces explanation_ms instead of explanation_en."""
        bulk_response_ms = [
            {
                "violation_id": "track_width",
                "explanation_ms": "Lebar trek terlalu sempit.",
                "severity": "major",
                "recommendation": "Tingkatkan lebar trek kepada sekurang-kurangnya 0.2032 mm.",
            },
            {
                "violation_id": "clearance",
                "explanation_ms": "Jarak antara konduktor di bawah minimum.",
                "severity": "critical",
                "recommendation": "Tingkatkan jarak kepada sekurang-kurangnya 0.2 mm.",
            },
            {
                "violation_id": "drill_size",
                "explanation_ms": "Saiz gerudi di bawah kemampuan minimum fab.",
                "severity": "major",
                "recommendation": "Gunakan saiz gerudi sekurang-kurangnya 0.3 mm.",
            },
        ]

        patchers = self._patch_deps(
            llm_available=True, bulk_response=bulk_response_ms
        )
        try:
            result = _call_tool_sync(
                server,
                "ai_review",
                board_path="/dummy.kicad_pcb",
                fab_slug="jlpcb-1-6",
                language="ms",
            )
            assert result["success"] is True
            data = result["data"]
            report = data["report"]
            assert report["header"]["language"] == "ms"
            violations = report["violations_detail"]
            for v in violations:
                ai = v.get("ai_explanation", {})
                assert "explanation_ms" in ai
                assert ai["explanation_ms"] != ""
        finally:
            self._unpatch_deps(patchers)
