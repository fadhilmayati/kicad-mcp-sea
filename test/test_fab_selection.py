"""Unit tests for the Fab Selection Agent (``fab_selector.py``).

Tests cover every public function and compatibility check against the
real GUH profile (``fabs/guh.json``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kicad_mcp_sea.fab_selector import (
    _build_compatibility,
    _build_priority_weights,
    _compute_score,
    _estimate_cost,
    FULL_SCORE,
    CRITERION_PENALTY,
    load_fab_profiles,
    score_fab_for_board,
    select_best_fab,
)

# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------

_HERE = Path(__file__).resolve().parent
_FABS_DIR = _HERE.parent / "fabs"
_TEST_FABS_DIR = _HERE / "fixtures" / "fabs"


# ---------------------------------------------------------------------------
# fixture: real GUH profile
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def guh_profile() -> dict[str, Any]:
    with open(_FABS_DIR / "guh.json") as f:
        return json.load(f)


@pytest.fixture(scope="module")
def guh_board() -> dict[str, Any]:
    """Test fixture board: 100×80mm, 2 layers, default params."""
    return {
        "layer_count": 2,
        "copper_layer_count": 2,
        "board_bbox": {
            "width_mm": 100.0,
            "height_mm": 80.0,
        },
        "min_trace_mm": 0.2032,
        "min_space_mm": 0.2032,
        "copper_weight_oz": 1,
        "min_drill_mm": 0.3,
    }


# ===================================================================
# _build_priority_weights
# ===================================================================


class TestBuildPriorityWeights:
    def test_default_all_equal(self) -> None:
        w = _build_priority_weights([])
        assert w == {"cost": 1.0, "quality": 1.0, "speed": 1.0}

    def test_single_priority(self) -> None:
        w = _build_priority_weights(["cost"])
        assert w == {"cost": 2.0, "quality": 1.0, "speed": 1.0}

    def test_multiple_priorities(self) -> None:
        w = _build_priority_weights(["cost", "speed"])
        assert w == {"cost": 2.0, "quality": 1.0, "speed": 2.0}

    def test_all_priorities(self) -> None:
        w = _build_priority_weights(["cost", "quality", "speed"])
        assert w == {"cost": 2.0, "quality": 2.0, "speed": 2.0}

    def test_unknown_priority_ignored(self) -> None:
        w = _build_priority_weights(["cost", "foo", "quality"])
        assert w == {"cost": 2.0, "quality": 2.0, "speed": 1.0}


# ===================================================================
# _compute_score
# ===================================================================


class TestComputeScore:
    def test_all_pass(self) -> None:
        compat = {k: "pass" for k in ("layers", "trace_width", "trace_spacing",
                                      "board_size", "copper_weight", "min_drill")}
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        assert _compute_score(compat, weights) == float(FULL_SCORE)

    def test_all_pass_with_cost_priority(self) -> None:
        compat = {k: "pass" for k in ("layers", "trace_width", "trace_spacing",
                                      "board_size", "copper_weight", "min_drill")}
        weights = {"cost": 2.0, "quality": 1.0, "speed": 1.0}
        # 100 * ((2+1+1)/3) = 100 * 1.333... ≈ 133.33
        expected = FULL_SCORE * (4.0 / 3.0)
        assert _compute_score(compat, weights) == pytest.approx(expected, rel=1e-9)

    def test_one_fail(self) -> None:
        compat = {
            "layers": "pass",
            "trace_width": "fail",
            "trace_spacing": "pass",
            "board_size": "pass",
            "copper_weight": "pass",
            "min_drill": "pass",
        }
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        expected = float(FULL_SCORE - CRITERION_PENALTY)  # 80
        assert _compute_score(compat, weights) == expected

    def test_two_fails(self) -> None:
        compat = {
            "layers": "fail",
            "trace_width": "pass",
            "trace_spacing": "pass",
            "board_size": "pass",
            "copper_weight": "fail",
            "min_drill": "pass",
        }
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        expected = float(FULL_SCORE - 2 * CRITERION_PENALTY)  # 60
        assert _compute_score(compat, weights) == expected

    def test_all_fail_score_zero(self) -> None:
        compat = {k: "fail" for k in ("layers", "trace_width", "trace_spacing",
                                       "board_size", "copper_weight", "min_drill")}
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        # 100 - 6*20 = -20, clamped to 0
        assert _compute_score(compat, weights) == 0.0

    def test_fail_with_weighted_priority(self) -> None:
        compat = {
            "layers": "pass",
            "trace_width": "fail",
            "trace_spacing": "pass",
            "board_size": "pass",
            "copper_weight": "fail",
            "min_drill": "pass",
        }
        weights = {"cost": 2.0, "quality": 1.0, "speed": 1.0}
        # base = 100 - 2*20 = 60, avg_weight = (2+1+1)/3 = 1.333...
        expected = round(60.0 * (4.0 / 3.0), 1)
        assert _compute_score(compat, weights) == expected


# ===================================================================
# _build_compatibility  (against real GUH profile)
# ===================================================================


class TestBuildCompatibility:
    def test_guh_all_pass(self, guh_board: dict, guh_profile: dict) -> None:
        compat = _build_compatibility(guh_board, guh_profile)
        assert all(v == "pass" for v in compat.values()), compat

    def test_layers_too_many(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "layer_count": 8}
        compat = _build_compatibility(board, guh_profile)
        assert compat["layers"] == "fail"

    def test_trace_too_fine(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "min_trace_mm": 0.1}
        compat = _build_compatibility(board, guh_profile)
        assert compat["trace_width"] == "fail"

    def test_space_too_tight(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "min_space_mm": 0.1}
        compat = _build_compatibility(board, guh_profile)
        assert compat["trace_spacing"] == "fail"

    def test_board_too_large(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "board_bbox": {"width_mm": 700.0, "height_mm": 500.0}}
        compat = _build_compatibility(board, guh_profile)
        assert compat["board_size"] == "fail"

    def test_copper_not_available(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "copper_weight_oz": 4}
        compat = _build_compatibility(board, guh_profile)
        assert compat["copper_weight"] == "fail"

    def test_drill_too_small(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "min_drill_mm": 0.2}
        compat = _build_compatibility(board, guh_profile)
        assert compat["min_drill"] == "fail"


# ===================================================================
# _estimate_cost
# ===================================================================


class TestEstimateCost:
    def test_guh_cost(self, guh_board: dict, guh_profile: dict) -> None:
        """GUH: setup=120, per_cm2=0.035, board 100×80mm = 80 cm².
        Cost = 120 + (80 × 0.035) = 120 + 2.80 = 122.80
        """
        cost = _estimate_cost(guh_board, guh_profile)
        assert cost["setup"] == 120.0
        assert cost["per_cm2"] == 0.035
        assert cost["total"] == 122.80
        assert cost["currency"] == "MYR"
        assert cost["pricing_source"] == "confirmed"

    def test_large_board(self, guh_board: dict, guh_profile: dict) -> None:
        """200×150mm = 300 cm² → 120 + (300 × 0.035) = 130.50"""
        board = {**guh_board, "board_bbox": {"width_mm": 200.0, "height_mm": 150.0}}
        cost = _estimate_cost(board, guh_profile)
        assert cost["total"] == 130.50

    def test_zero_pricing_flagged_estimate(self) -> None:
        fab_no_pricing: dict[str, Any] = {
            "fab_name": "Zero Fab",
            "slug": "zero",
            "capabilities": {"max_layers": 2, "min_trace_mm": 0.2, "min_space_mm": 0.2,
                             "min_drill_mm": 0.3, "min_annular_ring_mm": 0.15,
                             "max_board_size_mm": [100, 100], "copper_weight_oz": [1]},
            "pricing": {"setup_cost": 0, "per_cm2_cost": 0,
                        "min_order_qty": 1, "lead_time_days": 5},
        }
        board = {"board_bbox": {"width_mm": 50.0, "height_mm": 50.0},
                 "layer_count": 2}
        cost = _estimate_cost(board, fab_no_pricing)
        assert cost["pricing_source"] == "estimate"
        assert cost["total"] == 0.0


# ===================================================================
# load_fab_profiles
# ===================================================================


class TestLoadFabProfiles:
    def test_loads_guh_only(self) -> None:
        """The real fabs/ dir should contain guh.json and skip schema.json."""
        profiles = load_fab_profiles(_FABS_DIR)
        slugs = [p["slug"] for p in profiles]
        assert "guh" in slugs
        assert all(p["slug"] != "schema" for p in profiles)

    def test_skips_schema_json(self) -> None:
        """Even if schema.json is the only non-guh file, it must be skipped."""
        # Just verify schema.json exists in the dir
        assert (_FABS_DIR / "schema.json").exists()
        profiles = load_fab_profiles(_FABS_DIR)
        assert all(p["slug"] != "schema" for p in profiles)


# ===================================================================
# score_fab_for_board
# ===================================================================


class TestScoreFabForBoard:
    def test_guh_all_pass_default_weights(
        self, guh_board: dict, guh_profile: dict
    ) -> None:
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        result = score_fab_for_board(guh_board, guh_profile, weights)
        assert result["fab_name"] == "GUH PCB Sdn Bhd"
        assert result["slug"] == "guh"
        assert all(v == "pass" for v in result["compatibility"].values())
        assert result["score"] == float(FULL_SCORE)
        assert result["recommendation_reason"] == "All criteria met — best match."
        assert result["estimated_cost"]["total"] == 122.80

    def test_guh_with_cost_priority(
        self, guh_board: dict, guh_profile: dict
    ) -> None:
        weights = {"cost": 2.0, "quality": 1.0, "speed": 1.0}
        result = score_fab_for_board(guh_board, guh_profile, weights)
        # 100 * (4/3) = 133.3
        assert result["score"] == 133.3

    def test_failing_fab(self, guh_board: dict, guh_profile: dict) -> None:
        board = {**guh_board, "layer_count": 12}
        weights = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
        result = score_fab_for_board(board, guh_profile, weights)
        assert result["compatibility"]["layers"] == "fail"
        assert result["score"] == float(FULL_SCORE - CRITERION_PENALTY)
        assert "layers" in result["recommendation_reason"]


# ===================================================================
# select_best_fab  (integration)
# ===================================================================


class TestSelectBestFab:
    def test_returns_envelope(self, guh_board: dict) -> None:
        result = select_best_fab(guh_board, fabs_dir=_FABS_DIR)
        assert set(result.keys()) == {"success", "data", "error"}
        assert result["success"] is True
        assert result["error"] is None

    def test_ranks_guh_first(self, guh_board: dict) -> None:
        result = select_best_fab(guh_board, fabs_dir=_FABS_DIR)
        ranked = result["data"]["ranked_fabs"]
        assert len(ranked) >= 1
        assert ranked[0]["slug"] == "guh"
        assert ranked[0]["score"] == float(FULL_SCORE)

    def test_priority_weights_in_output(self, guh_board: dict) -> None:
        result = select_best_fab(guh_board, priorities=["cost"], fabs_dir=_FABS_DIR)
        assert result["data"]["priority_weights"] == {
            "cost": 2.0, "quality": 1.0, "speed": 1.0,
        }

    def test_single_fab_no_priorities(self, guh_board: dict) -> None:
        """With only one fab, sorting still works — returns the single fab."""
        result = select_best_fab(guh_board, fabs_dir=_FABS_DIR)
        assert len(result["data"]["ranked_fabs"]) == 1

    def test_empty_priorities_default_equal(self, guh_board: dict) -> None:
        """Empty priorities list -> all weights = 1.0."""
        result = select_best_fab(guh_board, priorities=[], fabs_dir=_FABS_DIR)
        assert result["data"]["priority_weights"] == {
            "cost": 1.0, "quality": 1.0, "speed": 1.0,
        }
        assert result["data"]["ranked_fabs"][0]["score"] == float(FULL_SCORE)

    def test_board_with_no_bbox(self) -> None:
        """Board missing board_bbox should use fallback dimensions."""
        board: dict[str, Any] = {
            "layer_count": 2,
            "copper_layer_count": 2,
            "min_trace_mm": 0.2032,
            "min_space_mm": 0.2032,
            "copper_weight_oz": 1,
            "min_drill_mm": 0.3,
        }
        result = select_best_fab(board, fabs_dir=_FABS_DIR)
        assert result["success"] is True
        # Fallback dimensions 100×80 are within GUH 600×600 — should pass
        assert result["data"]["ranked_fabs"][0]["score"] == float(FULL_SCORE)

    def test_board_data_via_design_rules(self) -> None:
        """min_trace_mm and min_space_mm from design_rules are respected."""
        board: dict[str, Any] = {
            "layer_count": 2,
            "board_bbox": {"width_mm": 100.0, "height_mm": 80.0},
            "design_rules": {
                "min_track_width": 0.1,  # below GUH 0.2032
                "min_clearance": 0.2032,
            },
            "copper_weight_oz": 1,
            "min_drill_mm": 0.3,
        }
        result = select_best_fab(board, fabs_dir=_FABS_DIR)
        ranked = result["data"]["ranked_fabs"]
        assert ranked[0]["compatibility"]["trace_width"] == "fail"
