"""Fabrication Report Generator — builds structured, Markdown, and JSON reports
from board data and DFM analysis results.

The FabReportGenerator takes BoardReader output + DFMEngine results and produces
a comprehensive fabrication report with board summary, DFM check results,
violation details, rule-based recommendations (no AI), and pricing estimates.

Output formats: structured dict, formatted Markdown, and pretty-printed JSON.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kicad_mcp_sea.dfm_engine import DFMEngine

logger = logging.getLogger(__name__)

# Path to the fabs/ directory at the project root
_FABS_DIR = Path(__file__).resolve().parent.parent.parent / "fabs"

# ---------------------------------------------------------------------------
# Rule-based recommendation templates (one per DRC violation pattern)
# ---------------------------------------------------------------------------
_RECOMMENDATION_TEMPLATES: dict[str, str] = {
    "track_width": "Increase trace width to at least {fab_limit}",
    "clearance": "Increase spacing between traces to at least {fab_limit}",
    "drill_size": "Use drill size of at least {fab_limit}",
    "annular_width": "Increase annular ring to at least {fab_limit}",
    "copper_weight": "Reduce copper weight to {fab_limit} or use alternative fab",
}

# ---------------------------------------------------------------------------
# Badge symbols for Markdown rendering
# ---------------------------------------------------------------------------
_STATUS_BADGE: dict[str, str] = {
    "pass": "✅ PASS",
    "warning": "⚠️ WARN",
    "warn": "⚠️ WARN",
    "fail": "❌ FAIL",
    "error": "❌ FAIL",
    "info": "ℹ️ INFO",
}

# ---------------------------------------------------------------------------
# Section header translations (English / Malay)
# ---------------------------------------------------------------------------
_SECTION_HEADERS: dict[str, dict[str, str]] = {
    "en": {
        "header": "Fabrication Report",
        "board_summary": "Board Summary",
        "dfm_summary": "DFM Check Summary",
        "violations": "DRC Violation Details",
        "recommendations": "Recommendations",
        "pricing": "Pricing Estimate",
    },
    "ms": {
        "header": "Laporan Fabrikasi",
        "board_summary": "Ringkasan Papan",
        "dfm_summary": "Ringkasan Semakan DFM",
        "violations": "Perincian Pelanggaran DRC",
        "recommendations": "Cadangan",
        "pricing": "Anggaran Harga",
    },
}

# Default pricing fallback (used when fab profile cannot be loaded)
_DEFAULT_PRICING: dict[str, Any] = {
    "setup_cost": 120.0,
    "per_cm2_cost": 0.035,
    "min_order_qty": 5,
    "lead_time_days": 10,
}


class FabReportGenerator:
    """Generates fabrication reports from board data and DFM analysis results.

    Parameters
    ----------
    fabs_dir:
        Override the fab profile directory. Defaults to ``<project>/fabs/``.
    """

    def __init__(self, fabs_dir: Path | None = None) -> None:
        self._fabs_dir = fabs_dir or _FABS_DIR
        self._dfm_engine = DFMEngine(fabs_dir=self._fabs_dir)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def generate_report(
        self,
        board_data: dict[str, Any],
        dfm_result: dict[str, Any],
        language: str = "en",
    ) -> dict[str, Any]:
        """Build a structured fabrication report.

        Parameters
        ----------
        board_data:
            Full BoardReader output dict. Must contain ``board_bbox``
            (with ``width_mm``, ``height_mm``), ``copper_layer_count``,
            ``component_count``, ``net_count``, ``file_name``.
        dfm_result:
            Output from ``DFMEngine.run_dfm()``. Must contain
            ``board_info``, ``fabrication_house``, ``checks``, ``summary``.
        language:
            Output language code (``"en"`` for English, ``"ms"`` for Malay).

        Returns
        -------
        dict
            Structured report with keys: ``header``, ``board_summary``,
            ``dfm_summary``, ``violations_detail``, ``recommendations``,
            ``pricing_estimate``.
        """
        # -- Header -----------------------------------------------------------
        fab_name = dfm_result.get("fabrication_house", {}).get("name", "Unknown Fab")
        board_name = board_data.get("file_name", "unknown.kicad_pcb")
        generated_at = datetime.now(timezone.utc).isoformat()

        header = {
            "fab_name": fab_name,
            "board_name": board_name,
            "generated_at": generated_at,
            "language": language,
        }

        # -- Board summary ----------------------------------------------------
        bbox = board_data.get("board_bbox") or {}
        width_mm = bbox.get("width_mm", 0.0)
        height_mm = bbox.get("height_mm", 0.0)
        copper_layers = board_data.get("copper_layer_count", 0)
        layer_count = board_data.get("layer_count", copper_layers)
        component_count = board_data.get("component_count", 0)
        net_count = board_data.get("net_count", 0)

        board_summary = {
            "width_mm": width_mm,
            "height_mm": height_mm,
            "layers": layer_count,
            "component_count": component_count,
            "net_count": net_count,
        }

        # -- DFM summary ------------------------------------------------------
        summary = dfm_result.get("summary", {})
        total_checks = summary.get("total_checks", 0)
        passed = summary.get("passed", 0)
        warnings = summary.get("warnings", 0)
        failures = summary.get("failures", 0)

        dfm_summary = {
            "total_checks": total_checks,
            "passed": passed,
            "warnings": warnings,
            "failed": failures,
            "badge_passed": _STATUS_BADGE.get("pass", "✅ PASS"),
            "badge_warnings": _STATUS_BADGE.get("warning", "⚠️ WARN"),
            "badge_failed": _STATUS_BADGE.get("fail", "❌ FAIL"),
        }

        # -- Violations detail ------------------------------------------------
        checks = dfm_result.get("checks", [])
        violations_detail: list[dict[str, Any]] = []

        for check in checks:
            vtype = check.get("violation_type", "unknown")
            severity = check.get("severity", "info")
            status = check.get("status", "info")
            detail = check.get("detail", "")
            fab_limit = check.get("fab_limit", "")

            recommendation = self._make_recommendation(vtype, fab_limit)

            violations_detail.append(
                {
                    "type": vtype,
                    "severity": severity,
                    "details": detail,
                    "dfm_status": status,
                    "dfm_detail": detail,
                    "recommendation": recommendation,
                }
            )

        # -- Recommendations (deduplicated) -----------------------------------
        recommendations: list[str] = []
        seen_recommendations: set[str] = set()
        for v in violations_detail:
            rec = v.get("recommendation", "")
            if rec and rec not in seen_recommendations:
                recommendations.append(rec)
                seen_recommendations.add(rec)

        # -- Pricing estimate -------------------------------------------------
        fab_slug = dfm_result.get("fabrication_house", {}).get("slug", "")
        pricing = self._load_pricing(fab_slug)

        area_cm2 = (width_mm * height_mm) / 100.0
        setup_cost = pricing.get("setup_cost", 0)
        per_cm2_cost = pricing.get("per_cm2_cost", 0)
        total_pcb_cost = setup_cost + (area_cm2 * per_cm2_cost)
        lead_time_days = pricing.get("lead_time_days", 0)

        pricing_estimate = {
            "area_cm2": round(area_cm2, 2),
            "setup_cost": setup_cost,
            "per_cm2_cost": per_cm2_cost,
            "total_pcb_cost": round(total_pcb_cost, 2),
            "estimated_lead_time_days": lead_time_days,
        }

        return {
            "header": header,
            "board_summary": board_summary,
            "dfm_summary": dfm_summary,
            "violations_detail": violations_detail,
            "recommendations": recommendations,
            "pricing_estimate": pricing_estimate,
        }

    def generate_markdown(self, report: dict[str, Any]) -> str:
        """Render the report as formatted Markdown.

        Produces at least 6 sections: header, board summary, DFM summary
        (with badges), DRC violation details, recommendations, and pricing.

        Parameters
        ----------
        report:
            Structured report from ``generate_report()``.

        Returns
        -------
        str
            Formatted Markdown string.
        """
        header = report.get("header", {})
        board_summary = report.get("board_summary", {})
        dfm_summary = report.get("dfm_summary", {})
        violations_detail = report.get("violations_detail", [])
        recommendations = report.get("recommendations", [])
        pricing_estimate = report.get("pricing_estimate", {})
        language = header.get("language", "en")

        labels = _SECTION_HEADERS.get(language, _SECTION_HEADERS["en"])

        lines: list[str] = []

        # -- Section 1: Header ------------------------------------------------
        lines.append(f"## {labels['header']}")
        lines.append("")
        lines.append(f"**Fab:** {header.get('fab_name', '')}")
        lines.append(f"**Board:** {header.get('board_name', '')}")
        lines.append(f"**Generated:** {header.get('generated_at', '')}")
        lines.append(f"**Language:** {language}")
        lines.append("")

        # -- Section 2: Board Summary -----------------------------------------
        lines.append(f"## {labels['board_summary']}")
        lines.append("")
        lines.append("| Property | Value |")
        lines.append("|----------|-------|")
        lines.append(
            f"| Width | {board_summary.get('width_mm', 0):.1f} mm |"
        )
        lines.append(
            f"| Height | {board_summary.get('height_mm', 0):.1f} mm |"
        )
        lines.append(
            f"| Layers | {board_summary.get('layers', 0)} |"
        )
        lines.append(
            f"| Components | {board_summary.get('component_count', 0)} |"
        )
        lines.append(
            f"| Nets | {board_summary.get('net_count', 0)} |"
        )
        lines.append("")

        # -- Section 3: DFM Summary (with badges) -----------------------------
        lines.append(f"## {labels['dfm_summary']}")
        lines.append("")
        lines.append("| Check | Count | Badge |")
        lines.append("|-------|-------|-------|")
        lines.append(
            f"| Total | {dfm_summary.get('total_checks', 0)} | — |"
        )
        lines.append(
            f"| Passed | {dfm_summary.get('passed', 0)} |"
            f" {dfm_summary.get('badge_passed', '')} |"
        )
        lines.append(
            f"| Warnings | {dfm_summary.get('warnings', 0)} |"
            f" {dfm_summary.get('badge_warnings', '')} |"
        )
        lines.append(
            f"| Failed | {dfm_summary.get('failed', 0)} |"
            f" {dfm_summary.get('badge_failed', '')} |"
        )
        lines.append("")

        # -- Section 4: DRC Violation Details ---------------------------------
        lines.append(f"## {labels['violations']}")
        lines.append("")
        if not violations_detail:
            lines.append("_No DRC violations found._")
            lines.append("")
        else:
            lines.append(
                "| # | Type | Severity | DFM Status | Detail | Recommendation |"
            )
            lines.append(
                "|---|------|----------|------------|--------|---------------|"
            )
            for idx, v in enumerate(violations_detail, start=1):
                vtype = v.get("type", "unknown")
                severity = v.get("severity", "info")
                dfm_status = v.get("dfm_status", "info")
                detail_text = v.get("details", "")
                rec = v.get("recommendation", "")

                badge = _STATUS_BADGE.get(dfm_status, "ℹ️ INFO")
                lines.append(
                    f"| {idx} | `{vtype}` | {severity} | {badge} |"
                    f" {detail_text} | {rec} |"
                )
            lines.append("")

        # -- Section 5: Recommendations ---------------------------------------
        lines.append(f"## {labels['recommendations']}")
        lines.append("")
        if not recommendations:
            lines.append("_No recommendations._")
            lines.append("")
        else:
            for idx, rec in enumerate(recommendations, start=1):
                lines.append(f"{idx}. {rec}")
            lines.append("")

        # -- Section 6: Pricing Estimate --------------------------------------
        lines.append(f"## {labels['pricing']}")
        lines.append("")
        lines.append("| Item | Value |")
        lines.append("|------|-------|")
        lines.append(
            f"| Board Area | {pricing_estimate.get('area_cm2', 0):.2f} cm² |"
        )
        lines.append(
            f"| Setup Cost | ${pricing_estimate.get('setup_cost', 0):.2f} |"
        )
        lines.append(
            f"| Per cm² Cost | ${pricing_estimate.get('per_cm2_cost', 0):.4f} |"
        )
        lines.append(
            f"| Total PCB Cost | ${pricing_estimate.get('total_pcb_cost', 0):.2f} |"
        )
        lines.append(
            f"| Est. Lead Time |"
            f" {pricing_estimate.get('estimated_lead_time_days', 0)} days |"
        )
        lines.append("")

        return "\n".join(lines)

    def generate_json(self, report: dict[str, Any]) -> str:
        """Render the report as pretty-printed JSON.

        Parameters
        ----------
        report:
            Structured report from ``generate_report()``.

        Returns
        -------
        str
            Pretty-printed JSON string.
        """
        return json.dumps(report, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _make_recommendation(
        violation_type: str, fab_limit: str
    ) -> str:
        """Return a rule-based recommendation string for a violation type.

        Uses template strings — no AI involved.

        Parameters
        ----------
        violation_type:
            DRC violation type (e.g. ``"track_width"``, ``"clearance"``).
        fab_limit:
            Human-readable fab limit string (e.g. ``">= 0.2032 mm"``).

        Returns
        -------
        str
            Recommendation string or empty string if no template matches.
        """
        template = _RECOMMENDATION_TEMPLATES.get(violation_type)
        if template is None:
            return ""
        return template.format(fab_limit=fab_limit)

    def _load_pricing(self, fab_slug: str) -> dict[str, Any]:
        """Load pricing data from a fab profile JSON file.

        Parameters
        ----------
        fab_slug:
            Fab profile slug (e.g. ``"guh"``).

        Returns
        -------
        dict
            Pricing dict with keys ``setup_cost``, ``per_cm2_cost``,
            ``min_order_qty``, ``lead_time_days``.
        """
        if not fab_slug:
            return dict(_DEFAULT_PRICING)

        path = self._fabs_dir / f"{fab_slug}.json"
        try:
            if path.exists():
                with open(path, "r") as f:
                    profile = json.load(f)
                pricing = profile.get("pricing", {})
                return {
                    "setup_cost": pricing.get("setup_cost", _DEFAULT_PRICING["setup_cost"]),
                    "per_cm2_cost": pricing.get("per_cm2_cost", _DEFAULT_PRICING["per_cm2_cost"]),
                    "min_order_qty": pricing.get("min_order_qty", _DEFAULT_PRICING["min_order_qty"]),
                    "lead_time_days": pricing.get("lead_time_days", _DEFAULT_PRICING["lead_time_days"]),
                }
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load pricing for fab %s: %s", fab_slug, exc)

        return dict(_DEFAULT_PRICING)
