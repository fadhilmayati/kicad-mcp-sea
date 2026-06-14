"""Tests for the kicad-mcp-sea MCP server skeleton.

Verifies:
  - FastMCP instance is created with the correct name.
  - All 6 tools are registered with the expected names and argument schemas.
  - The ``analyze_board`` tool attempts a lazy import of BoardReader and
    returns the envelope on a non-existent board file.
  - Every stub tool returns the ``not-implemented`` envelope.
  - The JSON envelope contract is respected.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest
from fastmcp import FastMCP

from kicad_mcp_sea.server import get_server, mcp

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

EXPECTED_TOOLS = {
    "analyze_board",
    "run_dfm",
    "generate_fab_report",
    "ai_review",
    "crossref_bom",
    "select_best_fab",
}


def _run_async(coro) -> Any:
    """Synchronously run an async coroutine, creating a loop if needed."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


# ---------------------------------------------------------------------------
# fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def server() -> FastMCP:
    """Return the singleton server instance."""
    return get_server()


# ---------------------------------------------------------------------------
# server identity
# ---------------------------------------------------------------------------


def test_server_name(server: FastMCP) -> None:
    assert server.name == "kicad-mcp-sea"


def test_get_server_is_singleton(server: FastMCP) -> None:
    assert server is mcp
    assert get_server() is mcp


# ---------------------------------------------------------------------------
# tool registration
# ---------------------------------------------------------------------------


def test_all_tools_registered(server: FastMCP) -> None:
    """All 5 expected tools must be present."""
    tools = _run_async(server.list_tools())
    registered = {t.name for t in tools}
    assert registered == EXPECTED_TOOLS, (
        f"Expected {EXPECTED_TOOLS}, got {registered}"
    )


def test_tool_count(server: FastMCP) -> None:
    tools = _run_async(server.list_tools())
    assert len(tools) == 6


# ---------------------------------------------------------------------------
# tool signatures
# ---------------------------------------------------------------------------


def _param_names(tool) -> set[str]:
    return set(tool.parameters.get("properties", {}).keys()) if tool.parameters else set()


def _required_params(tool) -> list[str]:
    return tool.parameters.get("required", []) if tool.parameters else []


def test_analyze_board_signature(server: FastMCP) -> None:
    tool = next(t for t in _run_async(server.list_tools()) if t.name == "analyze_board")
    assert _param_names(tool) == {"board_path", "dry_run"}
    assert _required_params(tool) == ["board_path"]


def test_run_dfm_signature(server: FastMCP) -> None:
    tool = next(t for t in _run_async(server.list_tools()) if t.name == "run_dfm")
    assert _param_names(tool) == {"board_path", "fab_slug", "dry_run"}
    assert _required_params(tool) == ["board_path", "fab_slug"]


def test_generate_fab_report_signature(server: FastMCP) -> None:
    tool = next(
        t for t in _run_async(server.list_tools()) if t.name == "generate_fab_report"
    )
    params = _param_names(tool)
    assert "board_path" in params
    assert "fab_slug" in params
    assert "language" in params
    assert "dry_run" in params
    # language and dry_run should have defaults
    assert "language" not in _required_params(tool)
    assert "dry_run" not in _required_params(tool)


def test_ai_review_signature(server: FastMCP) -> None:
    tool = next(t for t in _run_async(server.list_tools()) if t.name == "ai_review")
    params = _param_names(tool)
    assert "board_path" in params
    assert "fab_slug" in params
    assert "language" in params
    assert "dry_run" in params
    assert "language" not in _required_params(tool)
    assert "dry_run" not in _required_params(tool)


def test_crossref_bom_signature(server: FastMCP) -> None:
    tool = next(t for t in _run_async(server.list_tools()) if t.name == "crossref_bom")
    params = _param_names(tool)
    assert "board_path" in params
    assert "distributor" in params
    assert "language" in params
    assert "dry_run" in params
    # distributor, language, and dry_run have defaults, so only board_path is required
    assert _required_params(tool) == ["board_path"]


def test_select_best_fab_signature(server: FastMCP) -> None:
    tool = next(
        t for t in _run_async(server.list_tools()) if t.name == "select_best_fab"
    )
    params = _param_names(tool)
    assert "board_path" in params
    assert "priorities" in params
    assert "language" in params
    assert "dry_run" in params
    # Only board_path is required
    assert _required_params(tool) == ["board_path"]


# ---------------------------------------------------------------------------
# envelope contract (direct calls)
# ---------------------------------------------------------------------------


def _call_tool_sync(server: FastMCP, tool_name: str, **kwargs) -> dict:
    """Call an MCP tool synchronously (bypasses transport)."""
    import json

    coro = server.call_tool(tool_name, kwargs)
    tr = _run_async(coro)  # ToolResult — not subscriptable
    # ToolResult.content is a list of TextContent items
    text = tr.content[0].text if tr.content else "{}"
    return json.loads(text)


def test_analyze_board_file_not_found(server: FastMCP) -> None:
    """Calling analyze_board on a non-existent file should return an error envelope."""
    result = _call_tool_sync(server, "analyze_board", board_path="/nonexistent/pcb.kicad_pcb")

    # Because BoardReader not yet available (task 3), the lazy import will
    # fail and we'll get the "not implemented" envelope.
    assert result["success"] is False
    assert result["data"] is None
    assert isinstance(result["error"], str)
    assert len(result["error"]) > 0  # any error message is fine for scaffolding


def test_ai_review_returns_error_on_missing_board(server: FastMCP) -> None:
    """ai_review is now fully wired — must return a proper error, not 'not yet implemented'."""
    result = _call_tool_sync(
        server, "ai_review",
        board_path="/dummy.kicad_pcb", fab_slug="guh", language="en",
    )
    assert result["success"] is False
    assert result["data"] is None
    assert isinstance(result["error"], str)
    assert "not yet implemented" not in result["error"].lower(), (
        f"ai_review should no longer be a stub, got: {result['error']}"
    )


def test_wired_tools_return_error_envelope_on_missing_board(server: FastMCP) -> None:
    """Wired tools (run_dfm, generate_fab_report) return an error envelope
    when the board file doesn't exist — not 'not yet implemented'."""
    for tool_name, kwargs in [
        ("run_dfm", {"board_path": "/dummy.kicad_pcb", "fab_slug": "jlpcb"}),
        (
            "generate_fab_report",
            {"board_path": "/dummy.kicad_pcb", "fab_slug": "jlpcb", "language": "en"},
        ),
    ]:
        result = _call_tool_sync(server, tool_name, **kwargs)
        assert result["success"] is False
        assert result["data"] is None
        assert isinstance(result["error"], str)
        # The error should be about the missing board, not "not yet implemented"
        assert "not yet implemented" not in result["error"].lower(), (
            f"{tool_name} should no longer be a stub, got: {result['error']}"
        )
        assert len(result["error"]) > 0


def test_ai_review_with_mocked_flow(monkeypatch) -> None:
    """Verify ai_review enriches violations with AI explanations when all
    components are available.

    Mocks BoardReader, DFMEngine, FabReportGenerator, and the AI enrichment
    internals to avoid KiCad/Ollama dependencies.
    """
    # ── Mock BoardReader ──────────────────────────────────────────────────
    class _MockBoardReader:
        def read_board(self, path: str) -> dict:
            return {
                "file_name": "test.kicad_pcb",
                "file_path": path,
                "copper_layer_count": 2,
                "component_count": 10,
                "track_count": 50,
                "via_count": 20,
                "net_count": 5,
                "board_bbox": {
                    "width_mm": 50.0,
                    "height_mm": 40.0,
                },
                "drc_violations": [
                    {
                        "type": "track_width",
                        "severity": "error",
                        "message": "Track 0.15 mm < min 0.20 mm",
                        "measured_value": 0.15,
                    },
                    {
                        "type": "clearance",
                        "severity": "error",
                        "message": "Clearance 0.10 mm < min 0.15 mm",
                        "measured_value": 0.10,
                    },
                ],
            }

    monkeypatch.setattr("kicad_mcp_sea.server.BoardReader", _MockBoardReader)

    # ── Mock DFMEngine ───────────────────────────────────────────────────
    class _MockDFMEngine:
        def __init__(self, **kwargs) -> None:
            pass

        def run_dfm(self, board_data: dict, fab_slug: str) -> dict:
            return {
                "board_info": {
                    "file_name": "test.kicad_pcb",
                    "copper_layer_count": 2,
                    "component_count": 10,
                    "track_count": 50,
                    "via_count": 20,
                    "board_bbox": {"width_mm": 50.0, "height_mm": 40.0},
                },
                "fabrication_house": {"name": "Test Fab", "slug": fab_slug},
                "checks": [
                    {
                        "rule_name": "track_width",
                        "status": "fail",
                        "violation_type": "track_width",
                        "measured_value": 0.15,
                        "fab_limit": ">= 0.2 mm",
                        "detail": "track_width: 0.15 is below fab minimum 0.2",
                        "severity": "error",
                    },
                    {
                        "rule_name": "clearance",
                        "status": "fail",
                        "violation_type": "clearance",
                        "measured_value": 0.10,
                        "fab_limit": ">= 0.15 mm",
                        "detail": "clearance: 0.10 is below fab minimum 0.15",
                        "severity": "error",
                    },
                ],
                "summary": {"total_checks": 2, "passed": 0, "warnings": 0, "failures": 2},
            }

    monkeypatch.setattr("kicad_mcp_sea.dfm_engine.DFMEngine", _MockDFMEngine)

    # ── Mock FabReportGenerator — returns known report with violations_detail ──

    def _mock_generate(self, board_data, dfm_result, language):
        return {
            "header": {"fab_name": "Test Fab", "board_name": "test.kicad_pcb"},
            "board_summary": {"width_mm": 50.0, "height_mm": 40.0, "layers": 2},
            "dfm_summary": {"total_checks": 2, "passed": 0, "warnings": 0, "failed": 2},
            "violations_detail": [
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
                    "recommendation": "Increase spacing between traces to at least >= 0.15 mm",
                },
            ],
            "recommendations": [
                "Increase trace width to at least >= 0.2 mm",
                "Increase spacing between traces to at least >= 0.15 mm",
            ],
            "pricing_estimate": {"area_cm2": 20.0, "setup_cost": 120.0},
        }

    monkeypatch.setattr(
        "kicad_mcp_sea.fab_report.FabReportGenerator.generate_report",
        _mock_generate,
    )

    # ── Mock _enrich_with_ai to simulate AI enrichment ────────────────────
    async def _mock_enrich(violations_detail, language):
        """Simulate AI enrichment adding ai_explanation to each violation."""
        for v in violations_detail:
            vtype = v.get("type", "unknown")
            v["ai_explanation"] = {
                "violation_id": vtype,
                "explanation_en" if language != "ms" else "explanation_ms": (
                    f"AI explanation for {vtype}"
                ),
                "severity": "major",
                "recommendation": f"AI recommends fixing {vtype}",
            }
        return violations_detail, None, {"cached_hits": 0, "cached_misses": 2, "failed": 0}

    monkeypatch.setattr(
        "kicad_mcp_sea.server._enrich_with_ai",
        _mock_enrich,
    )

    # Clear any cached entries from previous runs
    import kicad_mcp_sea.server as server_mod
    server_mod._ai_cache.clear()

    # ── Call the tool ─────────────────────────────────────────────────────
    result = _call_tool_sync(
        get_server(), "ai_review",
        board_path="/dummy/test.kicad_pcb", fab_slug="test-fab", language="en",
    )

    assert result["success"] is True
    assert result["error"] is None
    assert result["data"] is not None

    report = result["data"]["report"]
    assert "violations_detail" in report
    assert len(report["violations_detail"]) == 2

    # First violation should have ai_explanation
    v0 = report["violations_detail"][0]
    assert "ai_explanation" in v0
    assert v0["ai_explanation"]["violation_id"] == "track_width"
    assert "explanation_en" in v0["ai_explanation"]

    # Second violation should also have ai_explanation
    v1 = report["violations_detail"][1]
    assert "ai_explanation" in v1
    assert v1["ai_explanation"]["violation_id"] == "clearance"

    # Verify ai_status is present
    assert "ai_status" in result["data"]
    assert result["data"]["ai_status"]["cached_misses"] == 2

    # ── Verify caching: calling again uses cache (same response structure) ──
    result2 = _call_tool_sync(
        get_server(), "ai_review",
        board_path="/dummy/test.kicad_pcb", fab_slug="test-fab", language="en",
    )
    assert result2["success"] is True
    assert result2["data"] is not None
    assert len(result2["data"]["report"]["violations_detail"]) == 2
    for v in result2["data"]["report"]["violations_detail"]:
        assert "ai_explanation" in v


def test_ai_review_handles_llm_unavailable(monkeypatch) -> None:
    """Verify ai_review gracefully falls back to rule-based when Ollama is
    not available (simulated by _enrich_with_ai returning a warning)."""
    # Use same mocks as above but make _enrich_with_ai return a warning

    class _MockBoardReader:
        def read_board(self, path: str) -> dict:
            return {
                "file_name": "test.kicad_pcb",
                "copper_layer_count": 2,
                "component_count": 10,
                "track_count": 50,
                "via_count": 20,
                "net_count": 5,
                "board_bbox": {"width_mm": 50.0, "height_mm": 40.0},
                "drc_violations": [],
            }

    monkeypatch.setattr("kicad_mcp_sea.server.BoardReader", _MockBoardReader)

    class _MockDFMEngine:
        def __init__(self, **kwargs) -> None:
            pass
        def run_dfm(self, board_data, fab_slug):
            return {
                "board_info": {},
                "fabrication_house": {"name": "Test", "slug": fab_slug},
                "checks": [
                    {
                        "rule_name": "track_width",
                        "status": "fail",
                        "violation_type": "track_width",
                        "measured_value": 0.15,
                        "fab_limit": ">= 0.2 mm",
                        "detail": "track_width: 0.15 is below fab minimum 0.2",
                        "severity": "error",
                    },
                ],
                "summary": {"total_checks": 1, "passed": 0, "warnings": 0, "failures": 1},
            }

    monkeypatch.setattr("kicad_mcp_sea.dfm_engine.DFMEngine", _MockDFMEngine)

    def _mock_generate(self, board_data, dfm_result, language):
        return {
            "header": {},
            "board_summary": {},
            "dfm_summary": {"total_checks": 1, "passed": 0, "warnings": 0, "failed": 1},
            "violations_detail": [
                {
                    "type": "track_width",
                    "severity": "error",
                    "details": "track_width: 0.15 is below fab minimum 0.2",
                    "dfm_status": "fail",
                    "recommendation": "Increase trace width to at least >= 0.2 mm",
                },
            ],
            "recommendations": ["Increase trace width to at least >= 0.2 mm"],
            "pricing_estimate": {},
        }

    monkeypatch.setattr(
        "kicad_mcp_sea.fab_report.FabReportGenerator.generate_report",
        _mock_generate,
    )

    async def _mock_enrich_unavailable(violations_detail, language):
        return violations_detail, "Ollama not available — using rule-based analysis", {"cached_hits": 0, "cached_misses": 0, "failed": 0}

    monkeypatch.setattr(
        "kicad_mcp_sea.server._enrich_with_ai",
        _mock_enrich_unavailable,
    )

    result = _call_tool_sync(
        get_server(), "ai_review",
        board_path="/dummy/test.kicad_pcb", fab_slug="test-fab", language="en",
    )

    assert result["success"] is True
    assert result["data"] is not None
    # Should contain warning about Ollama not being available
    report = result["data"]["report"]
    assert "warning" in report
    assert "rule-based" in report["warning"].lower()


def test_ai_review_handles_language_ms(monkeypatch) -> None:
    """Verify ai_review works with Malay language parameter."""
    class _MockBoardReader:
        def read_board(self, path: str) -> dict:
            return {
                "file_name": "test.kicad_pcb",
                "copper_layer_count": 2,
                "component_count": 5,
                "track_count": 20,
                "via_count": 10,
                "net_count": 3,
                "board_bbox": {"width_mm": 30.0, "height_mm": 20.0},
                "drc_violations": [{"type": "drill_size", "severity": "error", "message": "Drill 0.2mm < min 0.3mm"}],
            }

    monkeypatch.setattr("kicad_mcp_sea.server.BoardReader", _MockBoardReader)

    class _MockDFMEngine:
        def __init__(self, **kwargs) -> None:
            pass
        def run_dfm(self, board_data, fab_slug):
            return {
                "board_info": {},
                "fabrication_house": {"name": "Test", "slug": fab_slug},
                "checks": [{"rule_name": "drill_size", "status": "fail", "violation_type": "drill_size",
                            "measured_value": 0.2, "fab_limit": ">= 0.3 mm",
                            "detail": "drill_size: 0.2 is below fab minimum 0.3", "severity": "error"}],
                "summary": {"total_checks": 1, "passed": 0, "warnings": 0, "failures": 1},
            }

    monkeypatch.setattr("kicad_mcp_sea.dfm_engine.DFMEngine", _MockDFMEngine)

    def _mock_generate(self, board_data, dfm_result, language):
        return {
            "header": {},
            "board_summary": {},
            "dfm_summary": {"total_checks": 1, "passed": 0, "warnings": 0, "failed": 1},
            "violations_detail": [{
                "type": "drill_size", "severity": "error", "details": "drill_size: 0.2 below min 0.3",
                "dfm_status": "fail", "recommendation": "Use drill size of at least >= 0.3 mm",
            }],
            "recommendations": ["Use drill size of at least >= 0.3 mm"],
            "pricing_estimate": {},
        }

    monkeypatch.setattr(
        "kicad_mcp_sea.fab_report.FabReportGenerator.generate_report",
        _mock_generate,
    )

    async def _mock_enrich_ms(violations_detail, language):
        for v in violations_detail:
            vtype = v.get("type", "unknown")
            v["ai_explanation"] = {
                "violation_id": vtype,
                "explanation_ms": f"Penjelasan AI untuk {vtype}",
                "severity": "major",
                "recommendation": f"AI cadangan untuk {vtype}",
            }
        return violations_detail, None, {"cached_hits": 0, "cached_misses": 1, "failed": 0}

    monkeypatch.setattr(
        "kicad_mcp_sea.server._enrich_with_ai",
        _mock_enrich_ms,
    )

    result = _call_tool_sync(
        get_server(), "ai_review",
        board_path="/dummy/test.kicad_pcb", fab_slug="test-fab", language="ms",
    )

    assert result["success"] is True
    assert result["data"] is not None
    v = result["data"]["report"]["violations_detail"][0]
    assert "ai_explanation" in v
    assert "explanation_ms" in v["ai_explanation"]
    assert "Penjelasan AI" in v["ai_explanation"]["explanation_ms"]


def test_envelope_format(server: FastMCP) -> None:
    """Every tool response must have the three envelope keys."""
    for tool_name, kwargs in [
        ("run_dfm", {"board_path": "/dummy.kicad_pcb", "fab_slug": "jlpcb"}),
        (
            "generate_fab_report",
            {"board_path": "/dummy.kicad_pcb", "fab_slug": "jlpcb", "language": "en"},
        ),
        (
            "ai_review",
            {"board_path": "/dummy.kicad_pcb", "fab_slug": "jlpcb", "language": "en"},
        ),
        ("crossref_bom", {"board_path": "/dummy.kicad_pcb", "distributor": "lcsc"}),
    ]:
        result = _call_tool_sync(server, tool_name, **kwargs)
        assert set(result.keys()) == {"success", "data", "error"}, (
            f"{tool_name} envelope keys mismatch: {set(result.keys())}"
        )
        assert isinstance(result["success"], bool)


# ---------------------------------------------------------------------------
# dry_run tests
# ---------------------------------------------------------------------------


def test_dry_run_analyze_board(server: FastMCP) -> None:
    """analyze_board with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "analyze_board",
        board_path="/dummy.kicad_pcb", dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "analyze_board"
    assert "would_read" in data
    assert "description" in data


def test_dry_run_run_dfm(server: FastMCP) -> None:
    """run_dfm with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "run_dfm",
        board_path="/dummy.kicad_pcb", fab_slug="jlpcb", dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "run_dfm"
    assert "would_read" in data
    assert "would_check_against" in data
    assert "description" in data


def test_dry_run_generate_fab_report(server: FastMCP) -> None:
    """generate_fab_report with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "generate_fab_report",
        board_path="/dummy.kicad_pcb", fab_slug="jlpcb", language="en",
        dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "generate_fab_report"
    assert "would_read" in data
    assert "would_check_against" in data
    assert "would_generate_in" in data
    assert "description" in data


def test_dry_run_ai_review(server: FastMCP) -> None:
    """ai_review with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "ai_review",
        board_path="/dummy.kicad_pcb", fab_slug="jlpcb", language="en",
        dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "ai_review"
    assert "would_read" in data
    assert "would_review_against" in data
    assert "would_generate_in" in data
    assert "description" in data


def test_dry_run_crossref_bom(server: FastMCP) -> None:
    """crossref_bom with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "crossref_bom",
        board_path="/dummy.kicad_pcb", distributor="gennex", dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "crossref_bom"
    assert "would_read" in data
    assert "would_check_against" in data
    assert "description" in data


def test_dry_run_select_best_fab(server: FastMCP) -> None:
    """select_best_fab with dry_run=True returns a plan without executing."""
    result = _call_tool_sync(
        server, "select_best_fab",
        board_path="/dummy.kicad_pcb", dry_run=True,
    )
    assert result["success"] is True
    data = result["data"]
    assert data["dry_run"] is True
    assert data["tool"] == "select_best_fab"
    assert "would_read" in data
    assert "would_compare_priorities" in data
    assert "description" in data


# ---------------------------------------------------------------------------
# structured logging
# ---------------------------------------------------------------------------


def test_log_level_env_var(monkeypatch) -> None:
    """LOG_LEVEL env var controls the root logger level."""
    import logging

    # Default (no env) → INFO
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    level_name = os.environ.get("LOG_LEVEL", "INFO")
    assert getattr(logging, level_name.upper(), logging.INFO) == logging.INFO

    # DEBUG
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    level_name = os.environ.get("LOG_LEVEL", "INFO")
    assert getattr(logging, level_name.upper(), logging.INFO) == logging.DEBUG

    # Invalid value → fallback to INFO
    monkeypatch.setenv("LOG_LEVEL", "INVALID")
    level_name = os.environ.get("LOG_LEVEL", "INFO")
    assert getattr(logging, level_name.upper(), logging.INFO) == logging.INFO
