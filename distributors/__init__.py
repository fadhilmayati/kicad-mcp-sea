"""Distributor catalog loader for kicad-mcp-sea.

Supports offline static JSON datasets per distributor.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_DISTRIBUTORS_DIR = Path(__file__).resolve().parent

# Registry of known distributors and their catalog files
KNOWN_DISTRIBUTORS: dict[str, str] = {
    "gennex": "gennex.json",
}

# ── Public helpers ──────────────────────────────────────────────────────────


def list_known() -> list[str]:
    """Return slug list of all registered distributors."""
    return list(KNOWN_DISTRIBUTORS)


def is_known(slug: str) -> bool:
    """Return True if *slug* is a registered distributor."""
    return slug in KNOWN_DISTRIBUTORS


def load_catalog(slug: str) -> dict[str, Any]:
    """Load a distributor catalog from its JSON file.

    Returns a dict with ``distributor`` metadata and ``catalog`` entries.
    Raises ``ValueError`` for unknown distributors.
    """
    if slug not in KNOWN_DISTRIBUTORS:
        raise ValueError(
            f"Unknown distributor '{slug}'. "
            f"Available: {', '.join(sorted(KNOWN_DISTRIBUTORS))}"
        )

    path = _DISTRIBUTORS_DIR / KNOWN_DISTRIBUTORS[slug]
    if not path.exists():
        return {"distributor": {"slug": slug, "name": slug}, "catalog": []}

    with open(path, encoding="utf-8") as f:
        return json.load(f)
