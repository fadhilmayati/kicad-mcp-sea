"""Unit tests for the DFMEngine class.

Tests cover:
- Known-good board (all DFM checks pass)
- Known-bad board (some DFM checks fail / warn)
- Missing fab profile → FileNotFoundError
- fab_list() inventory
- All 5 rule type mappings
- Edge cases: empty violations, no matching rule, no measured value
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from kicad_mcp_sea.dfm_engine import DFMEngine

# ---------------------------------------------------------------------------
# Helpers — build board_data fixtures
# ---------------------------------------------------------------------------

GUH_LIMITS = {
    "track_width": 0.2032,  # min_trace_mm
    "clearance": 0.2032,  # min_space_mm
    "drill_size": 0.3,  # min_drill_mm
    "annular_width": 0.15,  # min_annular_ring_mm
    "copper_weight_min": 1,  # min copper weight
    "copper_weight_max": 3,  # max copper weight
}


def _make_violation(
    vtype: str,
    measured: float | None = None,
    severity: str = "error",
    message: str = "",
) -> dict[str, Any]:
    """Create a minimal DRC violation dict for testing."""
    v: dict[str, Any] = {
        "type": vtype,
        "severity": severity,
        "position": {"x_mm": 10.0, "y_mm": 20.0},
        "layer": "F.Cu",
        "message": message or f"{vtype} violation",
    }
    if measured is not None:
        v["measured_value"] = measured
    return v


def _make_board_data(
    violations: list[dict[str, Any]],
    **overrides: Any,
) -> dict[str, Any]:
    """Create board_data dict mimicking BoardReader output."""
    data: dict[str, Any] = {
        "file_name": "test_board.kicad_pcb",
        "file_path": "/tmp/test_board.kicad_pcb",
        "copper_layer_count": 2,
        "component_count": 10,
        "track_count": 20,
        "via_count": 5,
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
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def engine() -> DFMEngine:
    return DFMEngine()


@pytest.fixture
def good_board_data() -> dict[str, Any]:
    """Board with all violations within GUH limits → all pass."""
    return _make_board_data(
        [
            _make_violation("track_width", 0.30, message="Track width 0.30mm"),
            _make_violation("clearance", 0.35, message="Clearance 0.35mm"),
            _make_violation("drill_size", 0.50, message="Drill size 0.50mm"),
            _make_violation("annular_width", 0.25, message="Annular ring 0.25mm"),
            _make_violation("copper_weight", 2.0, message="Copper weight 2oz"),
        ]
    )


@pytest.fixture
def bad_board_data() -> dict[str, Any]:
    """Board with violations that exceed GUH limits → some fail."""
    return _make_board_data(
        [
            # track_width: 0.15 < 0.2032 → fail
            _make_violation("track_width", 0.15, message="Track too narrow: 0.15mm"),
            # clearance: 0.05 < 0.2032 → fail
            _make_violation("clearance", 0.05, message="Clearance violation: 0.05mm"),
            # drill_size: 0.25 < 0.3 → fail
            _make_violation("drill_size", 0.25, message="Drill too small: 0.25mm"),
            # annular_width: 0.16 >= 0.15 → pass (but close, within 10% → warning)
            _make_violation("annular_width", 0.16, message="Annular ring 0.16mm"),
            # copper_weight: 4.0 > 3.0 → fail
            _make_violation("copper_weight", 4.0, message="Copper weight 4oz"),
        ]
    )


@pytest.fixture
def board_with_unknown_types() -> dict[str, Any]:
    """Board with DRC violation types that have no DFM rule mapping."""
    return _make_board_data(
        [
            _make_violation("overlap", message="Overlapping footprints"),
            _make_violation("silkscreen", message="Silkscreen over pads"),
            _make_violation("unconnected", message="Unconnected pad"),
        ]
    )


@pytest.fixture
def board_no_measured_value() -> dict[str, Any]:
    """Board with violations that map to rules but have no measured_value."""
    return _make_board_data(
        [
            _make_violation(
                "track_width", message="Track width violation at (10, 20)"
            ),
            _make_violation(
                "clearance",
                message="Clearance violation: 0.15mm < 0.20mm",
            ),
        ]
    )


# ---------------------------------------------------------------------------
# Tests — load_fab_profile
# ---------------------------------------------------------------------------


class TestLoadFabProfile:
    def test_load_guh(self, engine: DFMEngine):
        """Can load the GUH fab profile and read its rules."""
        profile = engine.load_fab_profile("guh")
        assert profile["fab_name"] == "GUH PCB Sdn Bhd"
        assert profile["slug"] == "guh"
        assert len(profile["dfm_rules"]) == 5

        rule_names = {r["rule_name"] for r in profile["dfm_rules"]}
        assert rule_names == {
            "track_width",
            "clearance",
            "drill_size",
            "annular_width",
            "copper_weight",
        }

    def test_missing_fab_raises(self, engine: DFMEngine):
        """Loading a non-existent fab profile raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError, match="nonexistent"):
            engine.load_fab_profile("nonexistent")

    def test_fab_list(self, engine: DFMEngine):
        """fab_list() returns available fabs (at least 'guh')."""
        fabs = engine.fab_list()
        slugs = [f["slug"] for f in fabs]
        assert "guh" in slugs
        for entry in fabs:
            assert "fab_name" in entry
            assert "capabilities" in entry


# ---------------------------------------------------------------------------
# Tests — run_dfm
# ---------------------------------------------------------------------------


class TestRunDFM:
    def test_good_board_all_pass(self, engine: DFMEngine, good_board_data: dict):
        """Board with all values within GUH limits → all pass."""
        report = engine.run_dfm(good_board_data, "guh")
        assert report["summary"]["total_checks"] == 5
        assert report["summary"]["passed"] == 5
        assert report["summary"]["warnings"] == 0
        assert report["summary"]["failures"] == 0

        for check in report["checks"]:
            assert check["status"] == "pass"
            assert check["rule_name"] in _DFM_RULES

    def test_bad_board_some_fail(self, engine: DFMEngine, bad_board_data: dict):
        """Board with values exceeding GUH limits → some fail/warn."""
        report = engine.run_dfm(bad_board_data, "guh")
        assert report["summary"]["total_checks"] == 5

        # Expected: 3 fail (track 0.15, clearance 0.05, drill 0.25, copper 4.0)
        # annular_width 0.16 >= 0.15 with 10% margin → 0.16 >= 0.15 but
        # 0.16 < 0.15*1.1=0.165 → warning
        assert report["summary"]["failures"] == 4  # track, clearance, drill, copper
        assert report["summary"]["warnings"] == 1  # annular_width
        assert report["summary"]["passed"] == 0

        # Verify each check individually
        status_by_rule = {c["rule_name"]: c["status"] for c in report["checks"]}
        assert status_by_rule["track_width"] == "fail"
        assert status_by_rule["clearance"] == "fail"
        assert status_by_rule["drill_size"] == "fail"
        assert status_by_rule["annular_width"] == "warning"
        assert status_by_rule["copper_weight"] == "fail"

    def test_board_info_pass_through(self, engine: DFMEngine, good_board_data: dict):
        """board_info and fabrication_house are populated correctly."""
        report = engine.run_dfm(good_board_data, "guh")
        assert report["board_info"]["file_name"] == "test_board.kicad_pcb"
        assert report["board_info"]["copper_layer_count"] == 2
        assert report["board_info"]["component_count"] == 10
        assert report["fabrication_house"]["name"] == "GUH PCB Sdn Bhd"
        assert report["fabrication_house"]["slug"] == "guh"

    def test_unknown_violation_types_skipped(
        self, engine: DFMEngine, board_with_unknown_types: dict
    ):
        """Violation types without a DFM rule mapping → status='info'."""
        report = engine.run_dfm(board_with_unknown_types, "guh")
        assert report["summary"]["total_checks"] == 3
        assert report["summary"]["passed"] == 0
        assert report["summary"]["failures"] == 0
        for check in report["checks"]:
            assert check["status"] == "info"
            assert check["rule_name"] is None

    def test_no_measured_value_fallback(
        self, engine: DFMEngine, board_no_measured_value: dict
    ):
        """Violations that map to rules but have no measured_value → 'info'."""
        report = engine.run_dfm(board_no_measured_value, "guh")
        # track_width has no measured_value → info
        # clearance has "0.15mm" in message → should be parsed
        assert report["summary"]["total_checks"] == 2
        # clearance can be parsed from message: 0.15 < 0.2032 → fail
        for check in report["checks"]:
            if check["violation_type"] == "track_width":
                assert check["status"] == "info"
                assert check["measured_value"] is None
            elif check["violation_type"] == "clearance":
                # Measured from message parsing
                assert check["measured_value"] == 0.15
                assert check["status"] == "fail"

    def test_empty_violations(self, engine: DFMEngine):
        """Board with no DRC violations → empty checks list."""
        board = _make_board_data([])
        report = engine.run_dfm(board, "guh")
        assert report["summary"]["total_checks"] == 0
        assert report["summary"]["passed"] == 0
        assert report["checks"] == []

    def test_missing_fab_in_run_dfm(self, engine: DFMEngine, good_board_data: dict):
        """run_dfm with unknown fab slug raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError, match="unknown_fab"):
            engine.run_dfm(good_board_data, "unknown_fab")

    def test_check_detail_contains_measured_and_limit(
        self, engine: DFMEngine, good_board_data: dict
    ):
        """Check detail messages include measured value and fab limit info."""
        report = engine.run_dfm(good_board_data, "guh")
        for check in report["checks"]:
            assert isinstance(check["detail"], str)
            assert len(check["detail"]) > 0
            assert check["fab_limit"] is not None

    def test_copper_weight_edge_cases(self, engine: DFMEngine):
        """Copper weight checks correctly identify pass/warning/fail."""
        # At minimum edge (1.0) — exactly at min, within 10% of edge? Span=2,
        # margin=0.2, low_bound_warn=1.2, so 1.0 < 1.2 → warning
        board = _make_board_data(
            [
                _make_violation("copper_weight", 1.0),
            ]
        )
        report = engine.run_dfm(board, "guh")
        assert report["checks"][0]["status"] == "warning"

        # In the middle of range (2.0)
        board2 = _make_board_data(
            [
                _make_violation("copper_weight", 2.0),
            ]
        )
        report2 = engine.run_dfm(board2, "guh")
        assert report2["checks"][0]["status"] == "pass"

        # Above max (4.0)
        board3 = _make_board_data(
            [
                _make_violation("copper_weight", 4.0),
            ]
        )
        report3 = engine.run_dfm(board3, "guh")
        assert report3["checks"][0]["status"] == "fail"


# ---------------------------------------------------------------------------
# Tests — rule mapping correctness
# ---------------------------------------------------------------------------


# All 5 rule names from schema dfm_rules enum
_DFM_RULES = {"track_width", "clearance", "drill_size", "annular_width", "copper_weight"}


class TestRuleMapping:
    def test_all_five_rules_mapped(self):
        """All 5 DFM rule types are covered by DRC type → rule mapping."""
        from kicad_mcp_sea.dfm_engine import _DRC_TYPE_TO_RULE

        mapped_rules = set(_DRC_TYPE_TO_RULE.values())
        assert mapped_rules == _DFM_RULES, (
            f"Missing rule mappings: {_DFM_RULES - mapped_rules}"
        )

    def test_track_width_maps(self, engine: DFMEngine):
        """track_width DRC violation maps to min_trace_mm fab limit."""
        board = _make_board_data([_make_violation("track_width", 0.15)])
        report = engine.run_dfm(board, "guh")
        c = report["checks"][0]
        assert c["rule_name"] == "track_width"
        assert c["fab_limit"] == ">= 0.2032 mm"

    def test_clearance_maps(self, engine: DFMEngine):
        """clearance DRC violation maps to min_space_mm fab limit."""
        board = _make_board_data([_make_violation("clearance", 0.15)])
        report = engine.run_dfm(board, "guh")
        c = report["checks"][0]
        assert c["rule_name"] == "clearance"
        assert "0.2032" in c["fab_limit"]

    def test_drill_size_maps(self, engine: DFMEngine):
        """drill_size DRC violation maps to min_drill_mm fab limit."""
        board = _make_board_data([_make_violation("drill_size", 0.25)])
        report = engine.run_dfm(board, "guh")
        c = report["checks"][0]
        assert c["rule_name"] == "drill_size"
        assert "0.3" in c["fab_limit"]

    def test_annular_width_maps(self, engine: DFMEngine):
        """annular_width DRC violation maps to min_annular_ring_mm fab limit."""
        board = _make_board_data([_make_violation("annular_width", 0.12)])
        report = engine.run_dfm(board, "guh")
        c = report["checks"][0]
        assert c["rule_name"] == "annular_width"
        assert "0.15" in c["fab_limit"]

    def test_copper_weight_maps(self, engine: DFMEngine):
        """copper_weight DRC violation maps to copper_weight_oz fab limit."""
        board = _make_board_data([_make_violation("copper_weight", 2.0)])
        report = engine.run_dfm(board, "guh")
        c = report["checks"][0]
        assert c["rule_name"] == "copper_weight"
        assert "1" in c["fab_limit"] and "3" in c["fab_limit"]


# ---------------------------------------------------------------------------
# Tests — measured_value extraction
# ---------------------------------------------------------------------------


class TestMeasuredValueExtraction:
    def test_direct_field(self, engine: DFMEngine):
        """measured_value is extracted from the top-level field."""
        v = _make_violation("clearance", 0.15)
        assert engine._extract_measured_value(v) == 0.15

    def test_omitted_field(self, engine: DFMEngine):
        """None returned when no measured_value present."""
        v = _make_violation("clearance", message="clearance violation")
        assert engine._extract_measured_value(v) is None

    def test_message_parsing_mm(self, engine: DFMEngine):
        """Extract measured_value from message with mm units."""
        v = _make_violation("clearance", message="Clearance: 0.15mm < 0.20mm")
        assert engine._extract_measured_value(v) == 0.15

    def test_message_parsing_oz(self, engine: DFMEngine):
        """Extract measured_value from message with oz units."""
        v = _make_violation(
            "copper_weight", message="Copper weight: 2.0 oz exceeds 1.0 oz"
        )
        assert engine._extract_measured_value(v) == 2.0

    def test_details_dict(self, engine: DFMEngine):
        """Extract measured_value from nested details dict."""
        v = _make_violation("clearance", message="clearance violation")
        v["details"] = {"measured_value": 0.12}
        assert engine._extract_measured_value(v) == 0.12


# ---------------------------------------------------------------------------
# Tests — benchmark
# ---------------------------------------------------------------------------


class TestBenchmark:
    """Performance checks — < 50ms for 100 violations."""

    def test_benchmark_100_violations(self, engine: DFMEngine):
        """100 violations processed in under 50 ms."""
        violations = [
            _make_violation("track_width", 0.30),
            _make_violation("clearance", 0.35),
            _make_violation("drill_size", 0.50),
            _make_violation("annular_width", 0.25),
            _make_violation("copper_weight", 2.0),
        ] * 20  # 100 violations total

        board = _make_board_data(violations)
        start = time.perf_counter()
        report = engine.run_dfm(board, "guh")
        elapsed_ms = (time.perf_counter() - start) * 1000

        assert report["summary"]["total_checks"] == 100
        assert elapsed_ms < 50, f"Took {elapsed_ms:.2f}ms (limit: 50ms)"


# ---------------------------------------------------------------------------
# Tests — error handling
# ---------------------------------------------------------------------------


class TestErrorHandling:
    def test_custom_fabs_dir(self, tmp_path: Path):
        """Engine uses a custom fabs directory."""
        custom_fab = tmp_path / "custom.json"
        custom_fab.write_text(
            json.dumps(
                {
                    "fab_name": "Custom Fab",
                    "slug": "custom",
                    "location": "Test",
                    "country": "Test",
                    "capabilities": {
                        "max_layers": 4,
                        "min_trace_mm": 0.2,
                        "min_space_mm": 0.2,
                        "min_drill_mm": 0.3,
                        "min_annular_ring_mm": 0.15,
                        "max_board_size_mm": [100, 100],
                        "copper_weight_oz": [1, 2],
                    },
                    "dfm_rules": [
                        {
                            "rule_name": "track_width",
                            "severity": "error",
                            "description": "Min trace 0.2mm",
                            "min": 0.2,
                            "unit": "mm",
                        }
                    ],
                    "pricing": {
                        "setup_cost": 50,
                        "per_cm2_cost": 0.1,
                        "min_order_qty": 1,
                        "lead_time_days": 5,
                    },
                    "contact": {
                        "phone": "+6000000",
                        "email": "test@test.com",
                        "website": "https://test.com",
                    },
                }
            )
        )

        eng = DFMEngine(fabs_dir=tmp_path)
        profile = eng.load_fab_profile("custom")
        assert profile["fab_name"] == "Custom Fab"
        assert len(eng.fab_list()) == 1

    def test_malformed_fab_json_skipped(self, engine: DFMEngine, tmp_path: Path):
        """Malformed JSON in fabs/ does not crash fab_list()."""
        bad = tmp_path / "bad.json"
        bad.write_text("not valid json")
        eng = DFMEngine(fabs_dir=tmp_path)
        # Should not raise, just warn and return empty
        assert eng.fab_list() == []

    def test_run_dfm_with_extra_board_fields(self, engine: DFMEngine):
        """Extra fields in board_data are ignored without error."""
        board = _make_board_data(
            [_make_violation("clearance", 0.30)],
            extra_field="should not cause issues",
        )
        report = engine.run_dfm(board, "guh")
        assert report["summary"]["total_checks"] == 1
