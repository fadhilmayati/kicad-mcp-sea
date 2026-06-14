"""Unit tests for the FabReportGenerator class.

Tests cover:
- generate_report() with good board and DFM data
- Header, board_summary, dfm_summary structure
- Violations_detail with recommendations
- Deduplicated recommendations list
- Pricing estimate computation
- generate_markdown() output (6 sections, badges, Malay)
- generate_json() output
- Edge cases: empty violations, missing dimensions, unknown fab
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kicad_mcp_sea.fab_report import FabReportGenerator

# ---------------------------------------------------------------------------
# Helpers — build board_data and dfm_result fixtures
# ---------------------------------------------------------------------------


def _make_board_data(**overrides: Any) -> dict[str, Any]:
    """Create board_data dict mimicking BoardReader output.

    Default: 100×80mm board, 2 layers, 10 components, 5 nets.
    """
    data: dict[str, Any] = {
        "file_name": "test_board.kicad_pcb",
        "file_path": "/tmp/test_board.kicad_pcb",
        "copper_layer_count": 2,
        "layer_count": 4,
        "component_count": 10,
        "net_count": 5,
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
        "drc_violations": [],
    }
    data.update(overrides)
    return data


def _make_check(
    rule_name: str = "track_width",
    status: str = "pass",
    violation_type: str = "track_width",
    measured_value: float | None = 0.30,
    fab_limit: str = ">= 0.2032 mm",
    detail: str = "track_width: 0.30 meets fab minimum 0.2032",
    severity: str = "error",
) -> dict[str, Any]:
    """Create a minimal DFM check dict mimicking DFMEngine output."""
    return {
        "rule_name": rule_name,
        "status": status,
        "violation_type": violation_type,
        "measured_value": measured_value,
        "fab_limit": fab_limit,
        "detail": detail,
        "severity": severity,
    }


def _make_dfm_result(
    checks: list[dict[str, Any]] | None = None,
    fab_name: str = "GUH PCB Sdn Bhd",
    fab_slug: str = "guh",
    **overrides: Any,
) -> dict[str, Any]:
    """Create dfm_result dict mimicking DFMEngine.run_dfm() output."""
    if checks is None:
        checks = []

    passed = sum(1 for c in checks if c["status"] == "pass")
    warnings = sum(1 for c in checks if c["status"] == "warning")
    failures = sum(1 for c in checks if c["status"] == "fail")

    result: dict[str, Any] = {
        "board_info": {
            "file_name": "test_board.kicad_pcb",
            "copper_layer_count": 2,
            "component_count": 10,
            "track_count": 20,
            "via_count": 5,
            "board_bbox": {
                "width_mm": 100.0,
                "height_mm": 80.0,
            },
        },
        "fabrication_house": {
            "name": fab_name,
            "slug": fab_slug,
        },
        "checks": checks,
        "summary": {
            "total_checks": len(checks),
            "passed": passed,
            "warnings": warnings,
            "failures": failures,
        },
    }
    result.update(overrides)
    return result


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def generator() -> FabReportGenerator:
    return FabReportGenerator()


@pytest.fixture
def full_board_data() -> dict[str, Any]:
    return _make_board_data()


@pytest.fixture
def mixed_checks() -> list[dict[str, Any]]:
    """One pass, one warning, one fail — covering all 3 statuses."""
    return [
        _make_check("track_width", "pass", "track_width", 0.30, ">= 0.2032 mm"),
        _make_check("clearance", "warning", "clearance", 0.19, ">= 0.2032 mm",
                     detail="clearance: 0.19 is within 10% of minimum 0.2032"),
        _make_check("drill_size", "fail", "drill_size", 0.25, ">= 0.3 mm",
                     detail="drill_size: 0.25 is below fab minimum 0.3"),
    ]


@pytest.fixture
def full_dfm_result(mixed_checks: list[dict[str, Any]]) -> dict[str, Any]:
    return _make_dfm_result(mixed_checks)


@pytest.fixture
def empty_dfm_result() -> dict[str, Any]:
    return _make_dfm_result([])


# ---------------------------------------------------------------------------
# Tests — generate_report structure
# ---------------------------------------------------------------------------


class TestGenerateReportStructure:
    def test_header_fields(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Header contains fab_name, board_name, generated_at, language."""
        report = generator.generate_report(full_board_data, full_dfm_result, language="en")
        header = report["header"]
        assert header["fab_name"] == "GUH PCB Sdn Bhd"
        assert header["board_name"] == "test_board.kicad_pcb"
        assert "generated_at" in header
        assert header["language"] == "en"

    def test_header_malay(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Header language is set to 'ms' when requested."""
        report = generator.generate_report(full_board_data, full_dfm_result, language="ms")
        assert report["header"]["language"] == "ms"

    def test_board_summary_fields(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Board summary contains dimensions, layers, components, nets."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        bs = report["board_summary"]
        assert bs["width_mm"] == 100.0
        assert bs["height_mm"] == 80.0
        assert bs["layers"] == 4
        assert bs["component_count"] == 10
        assert bs["net_count"] == 5

    def test_dfm_summary_counts(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict, mixed_checks: list,
    ):
        """DFM summary reflects check counts with badges."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        ds = report["dfm_summary"]
        assert ds["total_checks"] == len(mixed_checks)  # 3
        assert ds["passed"] == 1
        assert ds["warnings"] == 1
        assert ds["failed"] == 1
        assert "✅" in ds["badge_passed"]
        assert "⚠️" in ds["badge_warnings"]
        assert "❌" in ds["badge_failed"]

    def test_violations_detail_count(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict, mixed_checks: list,
    ):
        """violations_detail has one entry per check."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        assert len(report["violations_detail"]) == len(mixed_checks)

    def test_violations_detail_fields(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Each violation has type, severity, details, dfm_status, recommendation."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        for v in report["violations_detail"]:
            assert "type" in v
            assert "severity" in v
            assert "details" in v
            assert "dfm_status" in v
            assert "dfm_detail" in v
            assert "recommendation" in v

    def test_recommendations_deduplicated(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Recommendations list is deduplicated."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        recs = report["recommendations"]
        # Should have 3 unique recommendations
        assert len(recs) == 3
        # All should be unique
        assert len(set(recs)) == len(recs)

    def test_recommendation_templates(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Recommendations follow the expected template format."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        recs = report["recommendations"]
        # track_width recommendation
        assert any("Increase trace width to at least" in r for r in recs)
        # clearance recommendation
        assert any("Increase spacing between traces" in r for r in recs)
        # drill_size recommendation
        assert any("Use drill size of at least" in r for r in recs)

    def test_pricing_estimate_computed(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Pricing estimate computes area, cost, and lead time."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        pe = report["pricing_estimate"]
        # Area = 100 * 80 / 100 = 80.0 cm²
        assert pe["area_cm2"] == 80.0
        assert pe["setup_cost"] > 0
        assert pe["per_cm2_cost"] > 0
        # Total = setup + area * per_cm2
        expected_total = pe["setup_cost"] + (80.0 * pe["per_cm2_cost"])
        assert pe["total_pcb_cost"] == pytest.approx(expected_total)
        assert pe["estimated_lead_time_days"] > 0


# ---------------------------------------------------------------------------
# Tests — generate_report edge cases
# ---------------------------------------------------------------------------


class TestGenerateReportEdgeCases:
    def test_empty_violations(
        self, generator: FabReportGenerator, full_board_data: dict,
        empty_dfm_result: dict,
    ):
        """No violations → empty violations_detail and recommendations."""
        report = generator.generate_report(full_board_data, empty_dfm_result)
        assert report["violations_detail"] == []
        assert report["recommendations"] == []

    def test_missing_board_bbox(
        self, generator: FabReportGenerator, full_dfm_result: dict,
    ):
        """Missing board_bbox → zero dimensions, no crash."""
        board_data = _make_board_data()
        board_data.pop("board_bbox", None)
        report = generator.generate_report(board_data, full_dfm_result)
        assert report["board_summary"]["width_mm"] == 0.0
        assert report["board_summary"]["height_mm"] == 0.0
        assert report["pricing_estimate"]["area_cm2"] == 0.0

    def test_unknown_fab_slug(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Unknown fab slug → uses default pricing, no crash."""
        dfm_result = _make_dfm_result(
            [],
            fab_name="Unknown Fab",
            fab_slug="nonexistent",
        )
        # Should not raise
        report = generator.generate_report(full_board_data, dfm_result)
        assert report["pricing_estimate"]["setup_cost"] > 0

    def test_empty_fab_slug(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Empty fab slug → uses default pricing."""
        dfm_result = _make_dfm_result([], fab_slug="")
        report = generator.generate_report(full_board_data, dfm_result)
        assert report["pricing_estimate"]["setup_cost"] > 0

    def test_missing_checks_key(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Missing checks key in dfm_result → empty violations."""
        dfm_result = _make_dfm_result()
        dfm_result.pop("checks", None)
        dfm_result["summary"] = {"total_checks": 0, "passed": 0, "warnings": 0, "failures": 0}
        report = generator.generate_report(full_board_data, dfm_result)
        assert report["violations_detail"] == []

    def test_all_check_statuses(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """All 5 DFM rule types produce correct recommendations."""
        checks = [
            _make_check("track_width", "fail", "track_width", 0.15, ">= 0.2032 mm"),
            _make_check("clearance", "fail", "clearance", 0.10, ">= 0.2032 mm"),
            _make_check("drill_size", "fail", "drill_size", 0.20, ">= 0.3 mm"),
            _make_check("annular_width", "warning", "annular_width", 0.14, ">= 0.15 mm"),
            _make_check("copper_weight", "fail", "copper_weight", 4.0, "[1, 3] oz"),
        ]
        dfm_result = _make_dfm_result(checks)
        report = generator.generate_report(full_board_data, dfm_result)
        recs = report["recommendations"]
        assert any("Increase trace width" in r for r in recs)
        assert any("Increase spacing between traces" in r for r in recs)
        assert any("Use drill size of at least" in r for r in recs)
        assert any("Increase annular ring" in r for r in recs)
        assert any("Reduce copper weight" in r for r in recs)

    def test_unknown_violation_type_recommendation(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Unknown violation type → empty recommendation string."""
        checks = [
            _make_check("overlap", "info", "overlap", None, "",
                         detail="Overlapping footprints"),
        ]
        dfm_result = _make_dfm_result(checks)
        report = generator.generate_report(full_board_data, dfm_result)
        assert report["violations_detail"][0]["recommendation"] == ""
        assert report["recommendations"] == []


# ---------------------------------------------------------------------------
# Tests — generate_markdown
# ---------------------------------------------------------------------------


class TestGenerateMarkdown:
    def test_six_sections_present(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Markdown output has at least 6 sections (## headings)."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        # Count ## headings
        sections = [line for line in md.split("\n") if line.startswith("## ")]
        assert len(sections) >= 6, f"Expected >= 6 sections, got {len(sections)}"

    def test_section_names_english(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """English section headers match expected labels."""
        report = generator.generate_report(full_board_data, full_dfm_result, language="en")
        md = generator.generate_markdown(report)
        assert "## Fabrication Report" in md
        assert "## Board Summary" in md
        assert "## DFM Check Summary" in md
        assert "## DRC Violation Details" in md
        assert "## Recommendations" in md
        assert "## Pricing Estimate" in md

    def test_section_names_malay(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Malay section headers when language='ms'."""
        report = generator.generate_report(full_board_data, full_dfm_result, language="ms")
        md = generator.generate_markdown(report)
        assert "## Laporan Fabrikasi" in md
        assert "## Ringkasan Papan" in md
        assert "## Ringkasan Semakan DFM" in md
        assert "## Perincian Pelanggaran DRC" in md
        assert "## Cadangan" in md
        assert "## Anggaran Harga" in md

    def test_badges_in_dfm_table(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """DFM summary table contains badge symbols."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        assert "✅ PASS" in md
        assert "⚠️ WARN" in md
        assert "❌ FAIL" in md

    def test_badges_in_violations_table(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Violations detail table has status badges per row."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        # Should have badges for all 3 statuses in the violations table
        assert "✅ PASS" in md
        assert "⚠️ WARN" in md
        assert "❌ FAIL" in md

    def test_header_info_in_markdown(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Header fields are rendered in Markdown."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        assert "GUH PCB Sdn Bhd" in md
        assert "test_board.kicad_pcb" in md

    def test_board_summary_table(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Board summary table has dimensions, layers, components, nets."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        assert "100.0 mm" in md
        assert "80.0 mm" in md
        assert "4" in md  # layers
        assert "10" in md  # components
        assert "5" in md  # nets

    def test_pricing_table(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """Pricing table has area, costs, and lead time."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        md = generator.generate_markdown(report)
        assert "cm²" in md
        assert "$" in md
        assert "days" in md

    def test_empty_violations_markdown(
        self, generator: FabReportGenerator, full_board_data: dict,
        empty_dfm_result: dict,
    ):
        """Empty violations shows 'No DRC violations found'."""
        report = generator.generate_report(full_board_data, empty_dfm_result)
        md = generator.generate_markdown(report)
        assert "No DRC violations found" in md
        assert "No recommendations" in md


# ---------------------------------------------------------------------------
# Tests — generate_json
# ---------------------------------------------------------------------------


class TestGenerateJSON:
    def test_valid_json(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """generate_json produces valid, parseable JSON."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        json_str = generator.generate_json(report)
        parsed = json.loads(json_str)
        assert parsed == report

    def test_json_has_all_keys(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """JSON output contains all top-level report sections."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        json_str = generator.generate_json(report)
        parsed = json.loads(json_str)
        assert "header" in parsed
        assert "board_summary" in parsed
        assert "dfm_summary" in parsed
        assert "violations_detail" in parsed
        assert "recommendations" in parsed
        assert "pricing_estimate" in parsed

    def test_json_empty_violations(
        self, generator: FabReportGenerator, full_board_data: dict,
        empty_dfm_result: dict,
    ):
        """JSON with empty violations is still valid."""
        report = generator.generate_report(full_board_data, empty_dfm_result)
        json_str = generator.generate_json(report)
        parsed = json.loads(json_str)
        assert parsed["violations_detail"] == []
        assert parsed["recommendations"] == []

    def test_json_pretty_printing(
        self, generator: FabReportGenerator, full_board_data: dict,
        full_dfm_result: dict,
    ):
        """JSON output is pretty-printed with indentation."""
        report = generator.generate_report(full_board_data, full_dfm_result)
        json_str = generator.generate_json(report)
        lines = json_str.split("\n")
        # Pretty-printed JSON has indentation (at least 2 spaces per level)
        assert any(line.startswith("  ") for line in lines[1:])


# ---------------------------------------------------------------------------
# Tests — recommendation templates (rule-based, no AI)
# ---------------------------------------------------------------------------


class TestRecommendationTemplates:
    def test_track_width_template(self, generator: FabReportGenerator):
        """track_width recommendation uses correct template."""
        rec = generator._make_recommendation("track_width", ">= 0.2032 mm")
        assert rec == "Increase trace width to at least >= 0.2032 mm"

    def test_clearance_template(self, generator: FabReportGenerator):
        """clearance recommendation uses correct template."""
        rec = generator._make_recommendation("clearance", ">= 0.2032 mm")
        assert rec == "Increase spacing between traces to at least >= 0.2032 mm"

    def test_drill_size_template(self, generator: FabReportGenerator):
        """drill_size recommendation uses correct template."""
        rec = generator._make_recommendation("drill_size", ">= 0.3 mm")
        assert rec == "Use drill size of at least >= 0.3 mm"

    def test_annular_width_template(self, generator: FabReportGenerator):
        """annular_width recommendation uses correct template."""
        rec = generator._make_recommendation("annular_width", ">= 0.15 mm")
        assert rec == "Increase annular ring to at least >= 0.15 mm"

    def test_copper_weight_template(self, generator: FabReportGenerator):
        """copper_weight recommendation uses correct template."""
        rec = generator._make_recommendation("copper_weight", "[1, 3] oz")
        assert rec == "Reduce copper weight to [1, 3] oz or use alternative fab"

    def test_unknown_type_returns_empty(self, generator: FabReportGenerator):
        """Unknown violation type returns empty string."""
        rec = generator._make_recommendation("unrecognized_type", "some limit")
        assert rec == ""


# ---------------------------------------------------------------------------
# Tests — pricing
# ---------------------------------------------------------------------------


class TestPricing:
    def test_guh_pricing_loaded(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """GUH pricing is loaded from the actual JSON file."""
        dfm_result = _make_dfm_result([], fab_slug="guh")
        report = generator.generate_report(full_board_data, dfm_result)
        pe = report["pricing_estimate"]
        # guh.json: setup_cost=120, per_cm2_cost=0.035, lead_time_days=10
        assert pe["setup_cost"] == 120.0
        assert pe["per_cm2_cost"] == 0.035
        assert pe["estimated_lead_time_days"] == 10

    def test_area_computation(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Board area is correctly computed as cm²."""
        dfm_result = _make_dfm_result([], fab_slug="guh")
        report = generator.generate_report(full_board_data, dfm_result)
        # 100mm * 80mm = 8000 mm² = 80 cm²
        assert report["pricing_estimate"]["area_cm2"] == 80.0

    def test_total_cost_computation(
        self, generator: FabReportGenerator, full_board_data: dict,
    ):
        """Total PCB cost = setup + (area * per_cm2)."""
        dfm_result = _make_dfm_result([], fab_slug="guh")
        report = generator.generate_report(full_board_data, dfm_result)
        pe = report["pricing_estimate"]
        expected = 120.0 + (80.0 * 0.035)  # 120 + 2.80 = 122.80
        assert pe["total_pcb_cost"] == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Tests — constructor
# ---------------------------------------------------------------------------


class TestConstructor:
    def test_default_fabs_dir(self, generator: FabReportGenerator):
        """Default constructor uses project fabs/ directory."""
        assert generator._fabs_dir.name == "fabs"

    def test_custom_fabs_dir(self, tmp_path: Path):
        """Custom fabs directory is accepted."""
        gen = FabReportGenerator(fabs_dir=tmp_path)
        assert gen._fabs_dir == tmp_path
