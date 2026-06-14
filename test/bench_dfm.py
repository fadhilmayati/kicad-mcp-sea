"""Benchmark tests for the DFMEngine.

Measures execution time of run_dfm() across different violations counts.
Uses pytest-benchmark for precise timing.
"""

from __future__ import annotations

from typing import Any

import pytest

from kicad_mcp_sea.dfm_engine import DFMEngine


def _make_violation(vtype: str, measured: float | None = None) -> dict[str, Any]:
    return {
        "type": vtype,
        "severity": "error",
        "position": {"x_mm": 10.0, "y_mm": 20.0},
        "layer": "F.Cu",
        "message": f"{vtype} violation",
        "measured_value": measured,
    }


def _make_board_data(violations: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "file_name": "bench_board.kicad_pcb",
        "file_path": "/tmp/bench_board.kicad_pcb",
        "copper_layer_count": 4,
        "component_count": 50,
        "track_count": 200,
        "via_count": 30,
        "board_bbox": {
            "min_x_mm": 0.0,
            "min_y_mm": 0.0,
            "max_x_mm": 100.0,
            "max_y_mm": 80.0,
            "width_mm": 100.0,
            "height_mm": 80.0,
        },
        "drc_violations": violations,
    }


@pytest.fixture(scope="module")
def engine() -> DFMEngine:
    return DFMEngine()


BENCH_SIZES = [10, 50, 100, 200]


@pytest.mark.parametrize("n", BENCH_SIZES)
def test_bench_dfm(benchmark, engine: DFMEngine, n: int):
    """Benchmark run_dfm with *n* violations."""
    violations = [
        _make_violation("track_width", 0.30),
        _make_violation("clearance", 0.35),
        _make_violation("drill_size", 0.50),
        _make_violation("annular_width", 0.25),
        _make_violation("copper_weight", 2.0),
    ] * (n // 5)

    board = _make_board_data(violations)

    result = benchmark(engine.run_dfm, board, "guh")
    assert result["summary"]["total_checks"] == n


def test_bench_good_board(benchmark, engine: DFMEngine):
    """Benchmark with a known-good 5-violation board."""
    violations = [
        _make_violation("track_width", 0.30),
        _make_violation("clearance", 0.35),
        _make_violation("drill_size", 0.50),
        _make_violation("annular_width", 0.25),
        _make_violation("copper_weight", 2.0),
    ]
    board = _make_board_data(violations)
    result = benchmark(engine.run_dfm, board, "guh")
    assert result["summary"]["passed"] == 5


def test_bench_mixed_violations(benchmark, engine: DFMEngine):
    """Benchmark with mixed pass/warn/fail/info violations."""
    violations = [
        # 5 DFM-mapped violations
        _make_violation("track_width", 0.30),
        _make_violation("clearance", 0.10),  # fail
        _make_violation("drill_size", 0.50),
        _make_violation("annular_width", 0.14),  # fail
        _make_violation("copper_weight", 2.0),
        # 3 unmapped (info)
        {"type": "overlap", "severity": "error", "message": "Overlap"},
        {"type": "silkscreen", "severity": "warning", "message": "Silk over pad"},
        {"type": "unconnected", "severity": "error", "message": "Unconnected pin"},
    ]
    board = _make_board_data(violations)
    result = benchmark(engine.run_dfm, board, "guh")
    assert result["summary"]["total_checks"] == 8
