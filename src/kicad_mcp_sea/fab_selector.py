"""Fab Selection Agent — ranks PCB fabs by board compatibility.

Formula-based scoring, no AI, no randomness.  Works on-board data dicts
(produced by :class:`~kicad_mcp_sea.board_reader.BoardReader`) and fab
capability profiles (``.json`` files in the ``fabs/`` directory).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

FULL_SCORE = 100
CRITERION_PENALTY = 20  # points subtracted for each failing criterion

# ---------------------------------------------------------------------------
# Helpers — board data extraction
# ---------------------------------------------------------------------------

_BOARD_DEFAULTS: dict[str, Any] = {
    "layer_count": 2,
    "copper_layer_count": 2,
    "width_mm": 100.0,
    "height_mm": 80.0,
    "min_trace_mm": 0.2032,
    "min_space_mm": 0.2032,
    "copper_weight_oz": 1,
    "min_drill_mm": 0.3,
}


def _board_value(board: dict, *keys: str) -> Any:
    """Return the first non-``None`` value found by walking *keys on *board*.

    Falls back to ``_BOARD_DEFAULTS`` if none of the keys exist.
    """
    for k in keys:
        val = board.get(k)
        if val is not None:
            return val
    # Check nested design_rules
    dr = board.get("design_rules", {}) or {}
    for k in keys:
        val = dr.get(k)
        if val is not None:
            return val
    return _BOARD_DEFAULTS.get(keys[-1])


def _board_dimensions(board: dict) -> tuple[float, float]:
    """Extract width and height in mm from a board dict."""
    # Try board_bbox first (produced by BoardReader)
    bbox = board.get("board_bbox")
    if bbox:
        w = bbox.get("width_mm")
        h = bbox.get("height_mm")
        if w is not None and h is not None:
            return w, h
    # Fall back to top-level keys
    w = board.get("width_mm")
    h = board.get("height_mm")
    if w is not None and h is not None:
        return w, h
    return _BOARD_DEFAULTS["width_mm"], _BOARD_DEFAULTS["height_mm"]


# ---------------------------------------------------------------------------
# Compatibility checks
# ---------------------------------------------------------------------------


def _check_layers(board: dict, fab: dict) -> str:
    """``"pass"`` if board layer count ≤ fab max_layers, else ``"fail"``."""
    board_layers = _board_value(board, "layer_count", "copper_layer_count")
    max_layers = fab["capabilities"]["max_layers"]
    return "pass" if board_layers <= max_layers else "fail"


def _check_trace(board: dict, fab: dict) -> str:
    """``"pass"`` if board min trace ≥ fab min_trace_mm, else ``"fail"``."""
    board_trace = _board_value(board, "min_trace_mm", "min_track_width")
    fab_min = fab["capabilities"]["min_trace_mm"]
    return "pass" if board_trace >= fab_min else "fail"


def _check_space(board: dict, fab: dict) -> str:
    """``"pass"`` if board min space ≥ fab min_space_mm, else ``"fail"``."""
    board_space = _board_value(board, "min_space_mm", "min_clearance")
    fab_min = fab["capabilities"]["min_space_mm"]
    return "pass" if board_space >= fab_min else "fail"


def _check_size(board: dict, fab: dict) -> str:
    """``"pass"`` if board fits within fab max_board_size_mm, else ``"fail"``."""
    width, height = _board_dimensions(board)
    max_w, max_h = fab["capabilities"]["max_board_size_mm"]
    return "pass" if width <= max_w and height <= max_h else "fail"


def _check_copper(board: dict, fab: dict) -> str:
    """``"pass"`` if board copper weight is in fab's available weights."""
    board_cu = _board_value(board, "copper_weight_oz")
    available = fab["capabilities"]["copper_weight_oz"]
    return "pass" if board_cu in available else "fail"


def _check_drill(board: dict, fab: dict) -> str:
    """``"pass"`` if board min drill ≥ fab min_drill_mm, else ``"fail"``."""
    board_drill = _board_value(board, "min_drill_mm", "min_hole_diameter")
    fab_min = fab["capabilities"]["min_drill_mm"]
    return "pass" if board_drill >= fab_min else "fail"


# ---------------------------------------------------------------------------
# Scoring & ranking
# ---------------------------------------------------------------------------


def _build_compatibility(board: dict, fab: dict) -> dict[str, str]:
    """Compute per-criterion pass/warning/fail for *fab* against *board*."""
    return {
        "layers": _check_layers(board, fab),
        "trace_width": _check_trace(board, fab),
        "trace_spacing": _check_space(board, fab),
        "board_size": _check_size(board, fab),
        "copper_weight": _check_copper(board, fab),
        "min_drill": _check_drill(board, fab),
    }


def _build_priority_weights(priorities: list[str]) -> dict[str, float]:
    """Build a weight dict from a user priority list.

    Default weight for every axis is 1.0.  Each priority listed gets 2.0.
    """
    weights: dict[str, float] = {"cost": 1.0, "quality": 1.0, "speed": 1.0}
    for p in priorities:
        if p in weights:
            weights[p] = 2.0
    return weights


def _compute_score(compatibility: dict[str, str], weights: dict[str, float]) -> float:
    """Weighted score from the compatibility matrix.

    Starts at 100, subtracts 20 per failing criterion, then multiplies by
    the average of the three priority weights.
    """
    fail_count = sum(1 for v in compatibility.values() if v == "fail")
    base = FULL_SCORE - fail_count * CRITERION_PENALTY
    avg_weight = sum(weights.values()) / len(weights) if weights else 1.0
    return max(0.0, base * avg_weight)


def _estimate_cost(board: dict, fab: dict) -> dict[str, Any]:
    """Estimate manufacturing cost for *board* at *fab*.

    Formula: board area (cm²) × per_cm2_cost + setup_cost.
    All values are in the fab's local currency (default MYR).

    If pricing fields are missing or zero the result is flagged as
    ``"estimate"``.
    """
    width, height = _board_dimensions(board)
    area_cm2 = (width * height) / 100.0  # mm² → cm²

    pricing = fab.get("pricing", {})
    setup = pricing.get("setup_cost", 0.0)
    per_cm2 = pricing.get("per_cm2_cost", 0.0)
    currency = pricing.get("currency", "MYR")

    total = setup + (area_cm2 * per_cm2)

    return {
        "setup": setup,
        "per_cm2": per_cm2,
        "total": round(total, 2),
        "currency": currency,
        "pricing_source": "estimate" if (setup == 0 and per_cm2 == 0) else "confirmed",
    }


def _build_reason(compatibility: dict[str, str], score: float) -> str:
    """One-line recommendation reason."""
    failing = [k.replace("_", " ") for k, v in compatibility.items() if v == "fail"]
    if not failing:
        return "All criteria met — best match."
    return f"Incompatible: {', '.join(failing)}."


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def load_fab_profiles(fabs_dir: str | Path) -> list[dict[str, Any]]:
    """Load all fab profiles from *fabs_dir*, skipping ``schema.json``.

    Profiles are returned in alphabetical file-name order.
    """
    fabs_path = Path(fabs_dir)
    profiles: list[dict[str, Any]] = []
    for fp in sorted(fabs_path.glob("*.json")):
        if fp.name == "schema.json":
            continue
        with open(fp, encoding="utf-8") as f:
            profiles.append(json.load(f))
    return profiles


def score_fab_for_board(
    board: dict[str, Any],
    fab: dict[str, Any],
    weights: dict[str, float],
) -> dict[str, Any]:
    """Score a single fab against a board and return a result dict.

    Parameters
    ----------
    board:
        Board data dict (e.g. from ``BoardReader``).
    fab:
        Fab capability profile (parsed JSON).
    weights:
        Priority weights dict (from :func:`_build_priority_weights`).

    Returns
    -------
    dict
        ``fab_name``, ``slug``, ``compatibility`` (per-criterion dict),
        ``score``, ``estimated_cost``, ``recommendation_reason``.
    """
    compatibility = _build_compatibility(board, fab)
    score = _compute_score(compatibility, weights)
    cost = _estimate_cost(board, fab)
    reason = _build_reason(compatibility, score)

    return {
        "fab_name": fab["fab_name"],
        "slug": fab["slug"],
        "compatibility": compatibility,
        "score": round(score, 1),
        "estimated_cost": cost,
        "recommendation_reason": reason,
    }


def select_best_fab(
    board: dict[str, Any],
    priorities: list[str] | None = None,
    language: str = "en",
    fabs_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Rank fabs by board compatibility.

    Loads all fab profiles from *fabs_dir*, scores each against *board*,
    and returns a JSON envelope with the ranked list.

    Parameters
    ----------
    board:
        Board data dict (from :class:`~kicad_mcp_sea.board_reader.BoardReader`
        or a compatible test fixture).
    priorities:
        Zero or more of ``"cost"``, ``"quality"``, ``"speed"``.  Listed
        priorities receive double weight.  Defaults to all equal.
    language:
        Reserved for future localisation (currently unused).
    fabs_dir:
        Path to the ``fabs/`` directory.  Defaults to ``<package_root>/fabs/``.

    Returns
    -------
    dict
        JSON envelope with ``success``, ``data`` (``ranked_fabs`` list +
        ``priority_weights``), and ``error``.
    """
    if priorities is None:
        priorities = []

    # Resolve fabs directory relative to package root
    if fabs_dir is None:
        fabs_dir = Path(__file__).resolve().parent.parent.parent / "fabs"

    profiles = load_fab_profiles(fabs_dir)
    weights = _build_priority_weights(priorities)

    results = [score_fab_for_board(board, fab, weights) for fab in profiles]
    results.sort(key=lambda r: r["score"], reverse=True)

    return {
        "success": True,
        "data": {
            "ranked_fabs": results,
            "priority_weights": weights,
        },
        "error": None,
    }
