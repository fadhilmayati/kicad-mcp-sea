"""DFM (Design for Manufacturing) Engine — compares KiCad DRC violations
against fab profile rules to determine manufacturability.

The DFMEngine loads a fabrication house profile (JSON) and cross-references
every DRC violation from BoardReader output against the fab's DFM rules.
Each check produces a deterministic pass/warning/fail verdict based on the
fab's stated capabilities — no AI, no randomness, no file writes.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Path to the fabs/ directory at the project root
_FABS_DIR = Path(__file__).resolve().parent.parent.parent / "fabs"

# ---------------------------------------------------------------------------
# DRC violation type → DFM rule name mapping
# ---------------------------------------------------------------------------
# Keys are the ``type`` field returned by BoardReader's DRC violations.
# Values are the ``rule_name`` in the fab profile's ``dfm_rules`` array.
_DRC_TYPE_TO_RULE: dict[str, str] = {
    "track_width": "track_width",
    "clearance": "clearance",
    "drill_size": "drill_size",
    "annular_width": "annular_width",
    "copper_weight": "copper_weight",
}

# DFM rule name → fab capabilities key (fallback lookup for limits)
_DFM_RULE_TO_CAP_KEY: dict[str, str] = {
    "track_width": "min_trace_mm",
    "clearance": "min_space_mm",
    "drill_size": "min_drill_mm",
    "annular_width": "min_annular_ring_mm",
    "copper_weight": "copper_weight_oz",
}


class DFMEngine:
    """Deterministic DFM analysis engine.

    Loads fab profiles from the project's ``fabs/`` directory and compares
    BoardReader DRC violations against the fab's manufacturing rules.

    All methods are read-only and produce deterministic results.
    """

    def __init__(self, fabs_dir: Optional[Path] = None) -> None:
        """Initialise the engine.

        Parameters
        ----------
        fabs_dir:
            Override the fab profile directory. Defaults to ``<project>/fabs/``.
        """
        self._fabs_dir = fabs_dir or _FABS_DIR

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_fab_profile(self, slug: str) -> dict[str, Any]:
        """Load a fab profile JSON file from ``fabs/{slug}.json``.

        Parameters
        ----------
        slug:
            Fab profile slug (e.g. ``"guh"``).

        Returns
        -------
        dict
            Parsed fab profile JSON.

        Raises
        ------
        FileNotFoundError
            If ``fabs/{slug}.json`` does not exist.
        """
        path = self._fabs_dir / f"{slug}.json"
        if not path.exists():
            raise FileNotFoundError(
                f"Fab profile not found: {path} "
                f"(slug={slug!r}). Available fabs: "
                f"{[p.stem for p in self._fabs_dir.glob('*.json') if p.stem != 'schema']}"
            )
        with open(path, "r") as f:
            return dict(json.load(f))

    def fab_list(self) -> list[dict[str, Any]]:
        """Return metadata for every fab profile in ``fabs/``.

        Returns
        -------
        list[dict]
            Each entry contains ``fab_name``, ``slug``, ``location``,
            ``country``, and ``capabilities``.
        """
        results: list[dict[str, Any]] = []
        for path in sorted(self._fabs_dir.glob("*.json")):
            if path.stem == "schema":
                continue
            try:
                profile = json.loads(path.read_text())
                results.append(
                    {
                        "fab_name": profile.get("fab_name", ""),
                        "slug": profile.get("slug", path.stem),
                        "location": profile.get("location", ""),
                        "country": profile.get("country", ""),
                        "capabilities": profile.get("capabilities", {}),
                    }
                )
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Skipping %s: %s", path.name, exc)
        return results

    def run_dfm(
        self,
        board_data: dict[str, Any],
        fab_slug: str,
    ) -> dict[str, Any]:
        """Run DFM analysis: compare board DRC violations against fab rules.

        Parameters
        ----------
        board_data:
            Full BoardReader output dict (must contain ``drc_violations`` list
            and board metadata fields).
        fab_slug:
            Fab profile slug to check against.

        Returns
        -------
        dict
            Structured DFM report with keys:

            - ``board_info`` — pass-through board metadata
            - ``fabrication_house`` — fab name and slug
            - ``checks`` — list of per-violation check results
            - ``summary`` — total / pass / warning / fail counts
        """
        profile = self.load_fab_profile(fab_slug)

        # Build a lookup: rule_name → dfm_rule dict from fab profile
        dfm_rules: dict[str, dict[str, Any]] = {}
        for rule in profile.get("dfm_rules", []):
            if isinstance(rule, dict) and "rule_name" in rule:
                dfm_rules[rule["rule_name"]] = rule

        drc_violations: list[dict[str, Any]] = board_data.get("drc_violations", [])

        checks: list[dict[str, Any]] = []
        passed = 0
        warnings = 0
        failures = 0

        for violation in drc_violations:
            vtype = violation.get("type", "unknown")
            rule_name = _DRC_TYPE_TO_RULE.get(vtype)

            # No matching DFM rule → skip as info
            if rule_name is None or rule_name not in dfm_rules:
                checks.append(
                    {
                        "rule_name": None,
                        "status": "info",
                        "violation_type": vtype,
                        "measured_value": None,
                        "fab_limit": None,
                        "detail": violation.get("message", ""),
                        "severity": violation.get("severity", "info"),
                    }
                )
                continue

            fab_rule = dfm_rules[rule_name]
            measured = self._extract_measured_value(violation)
            status, detail = self._check_rule(rule_name, measured, fab_rule)

            if status == "fail":
                failures += 1
            elif status == "warning":
                warnings += 1
            else:
                passed += 1

            checks.append(
                {
                    "rule_name": rule_name,
                    "status": status,
                    "violation_type": vtype,
                    "measured_value": measured,
                    "fab_limit": self._fab_limit_value(fab_rule),
                    "detail": detail,
                    "severity": fab_rule.get("severity", "error"),
                }
            )

        # Board info: forward metadata fields
        board_info = {
            "file_name": board_data.get("file_name", ""),
            "file_path": board_data.get("file_path", ""),
            "copper_layer_count": board_data.get("copper_layer_count", 0),
            "component_count": board_data.get("component_count", 0),
            "track_count": board_data.get("track_count", 0),
            "via_count": board_data.get("via_count", 0),
            "board_bbox": board_data.get("board_bbox"),
        }

        return {
            "board_info": board_info,
            "fabrication_house": {
                "name": profile.get("fab_name", ""),
                "slug": profile.get("slug", fab_slug),
            },
            "checks": checks,
            "summary": {
                "total_checks": len(checks),
                "passed": passed,
                "warnings": warnings,
                "failures": failures,
            },
        }

    # ------------------------------------------------------------------
    # Rule evaluation
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_measured_value(violation: dict[str, Any]) -> Optional[float]:
        """Extract the numeric measured value from a DRC violation.

        Priority:
        1. ``violation["measured_value"]`` (explicit field)
        2. ``violation["details"]["measured_value"]`` (nested details)
        3. Parse from ``violation["message"]`` for patterns like
           ``"0.15 mm"`` or ``"value 0.20mm"``

        Returns ``None`` if no numeric value can be extracted.
        """
        # Direct field
        mv = violation.get("measured_value")
        if mv is not None:
            try:
                return float(mv)
            except (ValueError, TypeError):
                pass

        # Nested details
        details = violation.get("details")
        if isinstance(details, dict):
            mv = details.get("measured_value")
            if mv is not None:
                try:
                    return float(mv)
                except (ValueError, TypeError):
                    pass

        # Fallback: parse message
        msg = violation.get("message", "")
        if msg:
            import re

            # Patterns: "0.15 mm", "0.20mm", "value 0.15", "=0.15"
            for pat in [
                r"([+-]?\d+\.?\d*)\s*mm",
                r"([+-]?\d+\.?\d*)\s*oz",
                r"value\s+([+-]?\d+\.?\d*)",
                r"=?\s*([+-]?\d+\.?\d*)\s*(mm|oz)",
            ]:
                match = re.search(pat, msg, re.IGNORECASE)
                if match:
                    try:
                        return float(match.group(1))
                    except ValueError:
                        continue

        return None

    @staticmethod
    def _check_rule(
        rule_name: str,
        measured: Optional[float],
        fab_rule: dict[str, Any],
    ) -> tuple[str, str]:
        """Compare a measured value against a fab DFM rule.

        Returns
        -------
        tuple[str, str]
            ``(status, detail)`` where status is ``"pass"``, ``"warning"``,
            ``"fail"``, or ``"info"``.
        """
        if measured is None:
            return "info", f"No measured value available for {rule_name}"

        rule_min = fab_rule.get("min")
        rule_max = fab_rule.get("max")

        if rule_min is not None and rule_max is not None:
            # Range rule (e.g. copper_weight: must be between min and max)
            if rule_min <= measured <= rule_max:
                # Check if within 10 % of either boundary → warning
                span = rule_max - rule_min
                margin = span * 0.1 if span > 0 else rule_min * 0.1
                low_bound_warn = rule_min + margin
                high_bound_warn = rule_max - margin
                if measured <= low_bound_warn or measured >= high_bound_warn:
                    return (
                        "warning",
                        f"{rule_name}: {measured} is within 10% of limit "
                        f"[{rule_min}, {rule_max}]",
                    )
                return (
                    "pass",
                    f"{rule_name}: {measured} is within fab range [{rule_min}, {rule_max}]",
                )
            return (
                "fail",
                f"{rule_name}: {measured} is outside fab range [{rule_min}, {rule_max}]",
            )

        if rule_min is not None:
            # Lower-bound rule (track_width, clearance, drill_size, annular_width)
            limit = rule_min
            if measured >= limit:
                margin = limit * 0.1
                if measured < limit + margin:
                    return (
                        "warning",
                        f"{rule_name}: {measured} is within 10% of minimum {limit}",
                    )
                return (
                    "pass",
                    f"{rule_name}: {measured} meets fab minimum {limit}",
                )
            return (
                "fail",
                f"{rule_name}: {measured} is below fab minimum {limit}",
            )

        if rule_max is not None:
            # Upper-bound rule
            limit = rule_max
            if measured <= limit:
                margin = limit * 0.1
                if measured > limit - margin:
                    return (
                        "warning",
                        f"{rule_name}: {measured} is within 10% of maximum {limit}",
                    )
                return (
                    "pass",
                    f"{rule_name}: {measured} is within fab maximum {limit}",
                )
            return (
                "fail",
                f"{rule_name}: {measured} exceeds fab maximum {limit}",
            )

        return "info", f"{rule_name}: no min/max limits defined in fab profile"

    @staticmethod
    def _fab_limit_value(fab_rule: dict[str, Any]) -> str:
        """Return a human-readable representation of the fab rule limit."""
        rmin = fab_rule.get("min")
        rmax = fab_rule.get("max")
        unit = fab_rule.get("unit", "")
        if rmin is not None and rmax is not None:
            return f"[{rmin}, {rmax}] {unit}".strip()
        if rmin is not None:
            return f">= {rmin} {unit}".strip()
        if rmax is not None:
            return f"<= {rmax} {unit}".strip()
        return "no limit"
