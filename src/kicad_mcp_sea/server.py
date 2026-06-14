"""MCP server definition for kicad-mcp-sea.

Registers 6 MCP tools on a FastMCP instance:
  - analyze_board    — real (wraps BoardReader)
  - run_dfm          — stub
  - generate_fab_report — stub
  - ai_review        — stub
   - crossref_bom     — real (BOM vs distributor cross-ref)
   - select_best_fab  — real (fab selection agent, formula-based)

Every tool returns a consistent JSON envelope.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import re
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Structured logging — configurable via LOG_LEVEL env var
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=getattr(logging, os.environ.get("LOG_LEVEL", "INFO").upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)

try:
    from .board_reader import BoardReader
except ImportError:  # pragma: no cover
    BoardReader = None  # type: ignore[assignment,misc]

# ---------------------------------------------------------------------------
# MCP server singleton
# ---------------------------------------------------------------------------

mcp = FastMCP(
    name="kicad-mcp-sea",
    instructions="""KiCad PCB manufacturing audit via MCP + Ollama.

Available tools:
- **analyze_board**   — Parse and analyse a KiCad PCB file (BoardReader).
- **run_dfm**         — Run DFM (Design for Manufacturing) checks.
- **generate_fab_report** — Generate a fabrication report for a target fab.
- **ai_review**       — AI-powered review of a PCB design against fab rules.
- **crossref_bom**    — Cross-reference BOM against distributor inventory.
- **select_best_fab** — Rank PCB fabs by board compatibility (formula-based).
""",
)

# ---------------------------------------------------------------------------
# helpers — consistent JSON envelope
# ---------------------------------------------------------------------------


def _ok(data: dict | list | str | None = None) -> dict:
    return {"success": True, "data": data, "error": None}


def _err(message: str) -> dict:
    return {"success": False, "data": None, "error": message}


# ---------------------------------------------------------------------------
# Global error handler wrapper
# ---------------------------------------------------------------------------


def _safe_call(fn):
    """Catch-all decorator ensuring every tool returns the envelope contract."""
    if asyncio.iscoroutinefunction(fn):

        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            try:
                return await fn(*args, **kwargs)
            except Exception as exc:
                logger.exception("Unhandled error in %s", fn.__name__)
                return _err(f"Internal error: {exc}")

        return wrapper
    else:

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception as exc:
                logger.exception("Unhandled error in %s", fn.__name__)
                return _err(f"Internal error: {exc}")

        return wrapper


# ---------------------------------------------------------------------------
# AI enrichment helpers
# ---------------------------------------------------------------------------

_ai_cache: OrderedDict[tuple, dict] = OrderedDict()
"""In-memory LRU cache for AI explanations.

Keyed by ``(violation_type, details, language, model)`` to avoid
redundant LLM calls.  Evicts least-recently-used entries when the
cache exceeds ``AI_CACHE_MAXSIZE`` entries.
"""

AI_CACHE_MAXSIZE = 100
"""Maximum number of entries in the AI explanation LRU cache."""


def _make_ai_cache_key(
    violation: dict,
    language: str,
    model: str,
) -> tuple:
    """Build a stable cache key for an AI explanation.

    The key combines the violation *type*, *details* (which embed the
    measured value and fab limit), the output *language*, and the
    Ollama *model* so that different models produce different cache
    entries.
    """
    vtype = violation.get("type", "unknown")
    details = violation.get("details", violation.get("dfm_detail", ""))
    return (vtype, details, language, model)


def _cache_ai_get(key: tuple) -> dict | None:
    """Lookup *key* in the LRU cache, promoting it on hit."""
    if key in _ai_cache:
        _ai_cache.move_to_end(key)
        return _ai_cache[key]
    return None


def _cache_ai_put(key: tuple, value: dict) -> None:
    """Insert *key -> value* into the LRU cache, evicting if full."""
    _ai_cache[key] = value
    _ai_cache.move_to_end(key)
    while len(_ai_cache) > AI_CACHE_MAXSIZE:
        _ai_cache.popitem(last=False)


def _run_async(coro) -> Any:
    """Run an async coroutine synchronously.

    Creates a new event loop if none exists; reuses the current one if
    it's already running (used by MCP servers that operate on a live
    loop internally).
    """
    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(coro)


async def _enrich_with_ai(
    violations_detail: list[dict[str, Any]],
    language: str,
) -> tuple[list[dict[str, Any]], str | None, dict[str, int]]:
    """Enrich ``violations_detail`` entries with ``ai_explanation``.

    Batches violations into groups of 5 and sends each batch to the local
    Ollama instance via ``LLMClient.explain_violations_bulk``.

    * **Caching** — repeated violations of the same type use a cached
      result keyed by ``(violation_type, language)``.
    * **Timeout** — 30 seconds per bulk call.  On timeout each violation
      in the batch falls back to its rule-based recommendation.
    * **Bulk** — up to 5 violations per LLM call, batched sequentially.

    When Ollama is unreachable the function returns a ``warning`` string
    and the violations are left unchanged (rule-based fallback).

    Returns
    -------
    tuple[list[dict], str | None, dict[str, int]]
        ``(updated_violations_detail, warning_message_or_None, ai_status)``
        where ``ai_status`` contains ``cached_hits``, ``cached_misses``,
        and ``failed`` counts.
    """
    from .llm_client import LLMClient

    client = LLMClient()

    if not await client.check_connection():
        await client.close()
        return (
            violations_detail,
            "Ollama not available — using rule-based analysis",
            {"cached_hits": 0, "cached_misses": 0, "failed": 0},
        )

    model = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")

    # ── Phase 1: check cache for each violation ──────────────────────
    batch_indices: list[int] = []
    batch_data_list: list[dict[str, Any]] = []

    for idx, v in enumerate(violations_detail):
        key = _make_ai_cache_key(v, language, model)
        cached = _cache_ai_get(key)

        if cached is not None:
            v["ai_explanation"] = cached
            continue

        vtype = v.get("type", "unknown")
        # Build a dict that matches the prompt template fields
        batch_indices.append(idx)
        batch_data_list.append({
            "violation_id": vtype,
            "rule_name": vtype,
            "description": v.get("details", v.get("dfm_detail", "")),
            "layer": "",
            "net": "",
            "location": "",
            "items": "",
        })

    cached_hits = len(violations_detail) - len(batch_indices)

    # ── Phase 2: process cache misses in batches of 5 ────────────────
    BATCH_SIZE = 5
    failed_count = 0
    success_count = 0

    for i in range(0, len(batch_indices), BATCH_SIZE):
        chunk_indices = batch_indices[i : i + BATCH_SIZE]
        chunk_data = [batch_data_list[j] for j in range(i, min(i + BATCH_SIZE, len(batch_indices)))]

        try:
            results = await asyncio.wait_for(
                client.explain_violations_bulk(chunk_data, language),
                timeout=30.0,
            )

            for rel_idx, abs_idx in enumerate(chunk_indices):
                if rel_idx < len(results):
                    result = results[rel_idx]
                    v = violations_detail[abs_idx]
                    key = _make_ai_cache_key(v, language, model)
                    _cache_ai_put(key, result)
                    v["ai_explanation"] = result
                    success_count += 1
                else:
                    failed_count += 1

        except asyncio.TimeoutError:
            logger.warning(
                "Bulk AI enrichment timed out for batch %d",
                i // BATCH_SIZE,
            )
            failed_count += len(chunk_indices)
            # Fallback: use rule-based recommendation (already in the violation)
        except Exception as exc:
            logger.warning("Bulk AI enrichment failed: %s", exc)
            failed_count += len(chunk_indices)

    await client.close()

    ai_status = {
        "cached_hits": cached_hits,
        "cached_misses": len(batch_indices) - failed_count,
        "failed": failed_count,
    }

    warning = None
    if failed_count > 0:
        warning = (
            f"{failed_count} violations used rule-based fallback "
            f"(AI enrichment failed or timed out)"
        )

    return violations_detail, warning, ai_status


# ---------------------------------------------------------------------------
# BOM cross-reference helpers
# ---------------------------------------------------------------------------


def _normalise_value(raw: str) -> str:
    """Normalise a component value for fuzzy matching.

    Strip whitespace, lowercase, and remove unit suffixes while preserving
    SI multiplier prefixes (k, M, n, u, p, etc.).
    """
    v = raw.strip().lower()
    # Strip composite µF / uF (microfarad) — both the prefix and unit letter
    v = re.sub(r"[µu]f\b", "", v, flags=re.IGNORECASE)
    # Strip pure unit names after a digit, dot, or SI prefix letter (optional space allowed)
    v = re.sub(r"(?<=[\d.a-z])\s*(?:ohm|[ωΩ]|%)\b", "", v, flags=re.IGNORECASE)
    # Strip lone unit letters (F, H, V, W) that follow an SI prefix letter
    v = re.sub(r"(?<=[a-z])(?:f|h|v|w)\b", "", v, flags=re.IGNORECASE)
    v = re.sub(r"[^a-z0-9.]", "", v)
    return v


def _tokenise(raw: str) -> set[str]:
    """Split a string into lowercased tokens for keyword matching."""
    tokens: set[str] = set()
    for part in re.split(r"[\s,;/()\[\]]+", raw.lower()):
        part = part.strip()
        if part:
            tokens.add(part)
    return tokens


def _match_component(
    comp_value: str,
    catalog_entries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Try to match a BOM component value against catalog entries.

    Returns the best-matching catalog entry or None.
    """
    if not catalog_entries:
        return None

    norm_val = _normalise_value(comp_value)
    val_lower = comp_value.strip().lower()

    if not norm_val and not val_lower:
        return None

    candidates: list[tuple[dict[str, Any], int, int]] = []
    # priority, score — higher is better

    for idx, entry in enumerate(catalog_entries):
        score = 0
        priority = 0

        cat_val = entry.get("value", "")
        cat_desc = entry.get("description", "").lower()
        cat_mpn = entry.get("mpn", "").lower()
        cat_norm = _normalise_value(cat_val)

        # ── Exact value match (highest) ──────────────────────────────
        if cat_val.lower() == val_lower:
            priority = 5
            score = 100
            candidates.append((entry, priority, score))
            continue

        # ── Normalised value match ───────────────────────────────────
        if cat_norm and cat_norm == norm_val:
            priority = 4
            score = 90
            candidates.append((entry, priority, score))
            continue

        # ── MPN prefix match (e.g. "7805" matches "L7805CV") ────────
        if norm_val and cat_mpn.startswith(norm_val):
            priority = 3
            score = 80 - abs(len(cat_mpn) - len(norm_val))
            candidates.append((entry, priority, score))
            continue

        # ── Value appears in description ─────────────────────────────
        if norm_val and norm_val in cat_desc:
            priority = 2
            score = 60
            candidates.append((entry, priority, score))
            continue

        # ── Value tokens match description tokens ────────────────────
        val_tokens = _tokenise(comp_value)
        desc_tokens = _tokenise(cat_desc)
        overlap = val_tokens & desc_tokens
        if len(overlap) >= 1 and len(overlap) / max(len(val_tokens), 1) >= 0.3:
            priority = 1
            score = 30 + 10 * len(overlap)
            candidates.append((entry, priority, score))

    if not candidates:
        return None

    candidates.sort(key=lambda t: (-t[1], -t[2]))
    return candidates[0][0]


def _match_by_footprint_keywords(
    comp_value: str,
    catalog_entries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Fallback matcher using footprint keywords for generic parts.

    Used when value-based matching fails — e.g. for generic parts
    like 'LED', 'HEADER', 'USB' that have multiple catalog variants.
    """
    best: dict[str, Any] | None = None
    best_score = 0

    for entry in catalog_entries:
        keywords = entry.get("footprint_keywords", [])
        desc = entry.get("description", "").lower()
        cat_val = entry.get("value", "").lower()
        val_lower = comp_value.strip().lower()
        score = 0

        if cat_val == val_lower:
            score += 30

        desc_tokens = _tokenise(desc)
        val_tokens = _tokenise(comp_value)
        overlap = val_tokens & desc_tokens
        score += 10 * len(overlap)

        for kw in keywords:
            if kw in val_lower or val_lower in kw:
                score += 20

        if score > best_score:
            best_score = score
            best = entry

    return best if best_score > 0 else None


def _crossref_board_components(
    components: list[dict[str, Any]],
    catalog: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Cross-reference each board component against the distributor catalog.

    Returns a list of result dicts, one per component.
    """
    results: list[dict[str, Any]] = []

    for comp in components:
        ref = comp.get("reference", "?")
        value = comp.get("value", "")
        lib_info = comp.get("library_id") or {}
        lib_name: str = lib_info.get("name", "")

        result: dict[str, Any] = {
            "ref": ref,
            "value": value,
            "matched_mpn": None,
            "manufacturer": None,
            "distributor_status": "unmatched",
            "unit_price": None,
            "total_price": None,
        }

        # Strategy 1: value-based matching
        matched = _match_component(value, catalog)

        # Strategy 2: fallback — footprint keyword matching for generic parts
        if matched is None:
            matched = _match_by_footprint_keywords(value, catalog)

        # Strategy 3: fallback — library name matching
        if matched is None and lib_name:
            matched = _match_component(lib_name, catalog)
            if matched is None:
                matched = _match_by_footprint_keywords(lib_name, catalog)

        if matched is not None:
            price = matched.get("unit_price_myr", 0)
            result["matched_mpn"] = matched.get("mpn")
            result["manufacturer"] = matched.get("manufacturer")
            result["distributor_status"] = (
                "in_stock" if matched.get("in_stock", False) else "out_of_stock"
            )
            result["unit_price"] = price
            result["total_price"] = price

        results.append(result)

    return results


# ---------------------------------------------------------------------------
# tools
# ---------------------------------------------------------------------------


@mcp.tool()
@_safe_call
def analyze_board(board_path: str, dry_run: bool = False) -> dict:
    """Parse and analyse a KiCad PCB file and return structured board data.

    Args:
        board_path: Absolute or relative path to a ``.kicad_pcb`` file.
        dry_run:    When ``True``, return a plan without executing.

    Returns:
        JSON envelope — ``success`` + ``data`` (board dict) or ``error``.
    """
    logger.info("Running analyze_board with board_path=%s", board_path)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "analyze_board",
            "would_read": board_path,
            "description": "Parse and return board metadata + DRC violations",
        })

    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        reader = BoardReader()
        result = reader.read_board(board_path)
        return _ok(result)
    except ConnectionError:
        logger.warning("KiCad not running for analyze_board(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "warning": "KiCad not running — limited data. No board data available.",
            "status": "degraded",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to analyse board: {exc}")


@mcp.tool()
@_safe_call
def run_dfm(board_path: str, fab_slug: str, dry_run: bool = False) -> dict:
    """Run DFM (Design for Manufacturing) checks against a fab profile.

    Parses the board file via BoardReader, then runs DFM analysis via
    DFMEngine which cross-references DRC violations against the fab's
    manufacturing rules.

    Args:
        board_path: Path to the ``.kicad_pcb`` file.
        fab_slug:   Fab capability profile slug (e.g. ``jlpcb-1-6``).
        dry_run:    When ``True``, return a plan without executing.

    Returns:
        JSON envelope with DFM results.
    """
    logger.info("Running run_dfm with board_path=%s fab_slug=%s", board_path, fab_slug)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "run_dfm",
            "would_read": board_path,
            "would_check_against": fab_slug,
            "description": "Run DFM checks against fab profile and return violations",
        })

    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        from .dfm_engine import DFMEngine
    except ImportError:
        return _err("DFMEngine is not available (dfm_engine.py not yet implemented).")

    try:
        reader = BoardReader()
        board_data = reader.read_board(board_path)

        fabs_dir = Path(__file__).resolve().parent.parent.parent / "fabs"
        engine = DFMEngine(fabs_dir=fabs_dir)
        result = engine.run_dfm(board_data, fab_slug)
        return _ok(result)
    except ConnectionError:
        logger.warning("KiCad not running for run_dfm(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "fab_slug": fab_slug,
            "warning": "KiCad not running — limited data. DFM analysis requires KiCad connection.",
            "status": "skipped",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to run DFM: {exc}")


@mcp.tool()
@_safe_call
def generate_fab_report(board_path: str, fab_slug: str, language: str = "en", dry_run: bool = False) -> dict:
    """Generate a human-readable fabrication report for a target fab.

    Parses the board file via BoardReader, runs DFM analysis, then builds a
    structured report with board summary, DFM results, violation details,
    recommendations, and pricing estimate via FabReportGenerator.

    Args:
        board_path: Path to the ``.kicad_pcb`` file.
        fab_slug:   Fab capability profile slug.
        language:   Output language code (default ``"en"``).
        dry_run:    When ``True``, return a plan without executing.

    Returns:
        JSON envelope with the structured report.
    """
    logger.info("Running generate_fab_report with board_path=%s fab_slug=%s language=%s", board_path, fab_slug, language)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "generate_fab_report",
            "would_read": board_path,
            "would_check_against": fab_slug,
            "would_generate_in": language,
            "description": "Generate a structured fabrication report with DFM results and pricing",
        })

    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        from .dfm_engine import DFMEngine
        from .fab_report import FabReportGenerator
    except ImportError:
        return _err("DFMEngine or FabReportGenerator is not available.")

    try:
        reader = BoardReader()
        board_data = reader.read_board(board_path)

        fabs_dir = Path(__file__).resolve().parent.parent.parent / "fabs"
        engine = DFMEngine(fabs_dir=fabs_dir)
        dfm_result = engine.run_dfm(board_data, fab_slug)

        report_gen = FabReportGenerator(fabs_dir=fabs_dir)
        report = report_gen.generate_report(board_data, dfm_result, language)
        return _ok(report)
    except ConnectionError:
        logger.warning("KiCad not running for generate_fab_report(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "fab_slug": fab_slug,
            "warning": "KiCad not running — limited data. Fab report requires KiCad connection.",
            "status": "skipped",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to generate fab report: {exc}")


@mcp.tool()
@_safe_call
async def ai_review(board_path: str, fab_slug: str, language: str = "en", dry_run: bool = False) -> dict:
    """Run an AI-powered review of a PCB design against fab rules.

    Wires together BoardReader → DFMEngine → FabReportGenerator →
    LLMClient to produce fabrication reports enriched with AI-generated
    explanations in English and Malay.

    * AI explanations are cached in-memory by ``(violation_type, language)``.
    * Violations are processed in bulk batches of 5 with a 30-second
      timeout per batch — on timeout the batch falls back to rule-based
      recommendations from FabReportGenerator.
    * When Ollama is not running the entire AI enrichment phase is skipped
      and a ``warning`` field is added to the report payload.

    Args:
        board_path: Path to the ``.kicad_pcb`` file.
        fab_slug:   Fab capability profile slug.
        language:   Output language code (``"en"`` for English,
                    ``"ms"`` for Bahasa Malaysia).
        dry_run:    When ``True``, return a plan without executing.

    Returns:
        JSON envelope — ``success`` + ``data`` (dict with ``report``
        and ``ai_status``) or ``error``.
    """
    logger.info("Running ai_review with board_path=%s fab_slug=%s language=%s", board_path, fab_slug, language)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "ai_review",
            "would_read": board_path,
            "would_review_against": fab_slug,
            "would_generate_in": language,
            "description": "Run AI-powered review with DFM analysis and LLM enrichment",
        })

    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        from .dfm_engine import DFMEngine
        from .fab_report import FabReportGenerator
    except ImportError:
        return _err("DFMEngine or FabReportGenerator is not available.")

    try:
        reader = BoardReader()
        board_data = reader.read_board(board_path)

        fabs_dir = Path(__file__).resolve().parent.parent.parent / "fabs"
        engine = DFMEngine(fabs_dir=fabs_dir)
        dfm_result = engine.run_dfm(board_data, fab_slug)

        report_gen = FabReportGenerator(fabs_dir=fabs_dir)
        report = report_gen.generate_report(board_data, dfm_result, language)

        # ── AI enrichment ────────────────────────────────────────────────
        ai_status: dict[str, int] = {
            "cached_hits": 0,
            "cached_misses": 0,
            "failed": 0,
        }

        try:
            violations = report.get("violations_detail", [])
            if violations:
                updated, warning, ai_status = await _enrich_with_ai(
                    violations, language
                )
                report["violations_detail"] = updated
                if warning:
                    report["warning"] = warning
        except ImportError:
            report["warning"] = "LLMClient not available — using rule-based analysis"
        except Exception as exc:
            logger.warning("AI enrichment failed: %s", exc)
            report["warning"] = f"AI enrichment failed ({exc}) — using rule-based analysis"

        return _ok({"report": report, "ai_status": ai_status})
    except ConnectionError:
        logger.warning("KiCad not running for ai_review(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "fab_slug": fab_slug,
            "warning": "KiCad not running — limited data. AI review requires KiCad connection.",
            "status": "skipped",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to run AI review: {exc}")


@mcp.tool()
@_safe_call
def crossref_bom(
    board_path: str,
    distributor: str = "gennex",
    language: str = "en",
    dry_run: bool = False,
) -> dict:
    """Cross-reference the board BOM against a distributor's inventory.

    Parses the component list from the board file via BoardReader, then
    fuzzy-matches each component value/description against the distributor's
    offline catalog.  Works 100 % offline — no API calls.

    Args:
        board_path:  Path to the ``.kicad_pcb`` file.
        distributor: Distributor slug (default ``"gennex"``). Use ``"all"``
                     to check across every known distributor sequentially.
        language:    Not yet used (reserved for future localisation).
        dry_run:     When ``True``, return a plan without executing.

    Returns:
        JSON envelope with BOM cross-reference data.

        The ``data`` payload contains:

        .. code-block:: json

            {
              "components": [
                {
                  "ref": "R1",
                  "value": "10k",
                  "matched_mpn": "CR0805-10K",
                  "manufacturer": "Yageo",
                  "distributor_status": "in_stock",
                  "unit_price": 0.08,
                  "total_price": 0.08
                }
              ],
              "summary": {
                "total_components": 25,
                "matched": 20,
                "unmatched": 5,
                "total_bom_cost": 12.50,
                "currency": "MYR",
                "price_note": "Estimate — contact distributor for current quote"
              },
              "distributor": {"name": "...", "slug": "gennex"}
            }
    """
    logger.info("Running crossref_bom with board_path=%s distributor=%s language=%s", board_path, distributor, language)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "crossref_bom",
            "would_read": board_path,
            "would_check_against": distributor,
            "description": "Cross-reference BOM components against distributor catalog",
        })

    # ── Validate distributor before touching the filesystem ──────────────
    from .distributors import is_known, list_known, load_catalog

    distributors_to_check: list[str]

    if distributor == "all":
        distributors_to_check = list_known()
    else:
        if not is_known(distributor):
            available = ", ".join(sorted(list_known()))
            return _err(
                f"Unknown distributor '{distributor}'. "
                f"Available: {available}"
            )
        distributors_to_check = [distributor]

    # ── Parse board components via BoardReader ───────────────────────────
    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        reader = BoardReader()
        board_data = reader.read_board(board_path)
    except ConnectionError:
        logger.warning("KiCad not running for crossref_bom(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "distributor": distributor,
            "warning": "KiCad not running — limited data. BOM cross-reference requires KiCad connection.",
            "status": "skipped",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to read board: {exc}")

    components = board_data.get("footprints", [])

    if not components:
        return _err("No components found in board file.")

    # ── If checking multiple distributors (or "all" was explicitly requested) ─
    if distributor == "all":
        all_results: list[dict[str, Any]] = []
        combined_matched = 0
        combined_unmatched = 0
        combined_cost = 0.0
        dist_info: dict[str, Any] = {"name": "multi", "slug": "all"}

        for d_slug in distributors_to_check:
            try:
                catalog_data = load_catalog(d_slug)
            except Exception as exc:
                logger.warning("Failed to load catalog '%s': %s", d_slug, exc)
                continue

            catalog = catalog_data.get("catalog", [])
            crossref = _crossref_board_components(components, catalog)

            for cr in crossref:
                cr["distributor_slug"] = d_slug
                all_results.append(cr)
                if cr["distributor_status"] != "unmatched":
                    combined_matched += 1
                else:
                    combined_unmatched += 1
                if cr["total_price"] is not None:
                    combined_cost += cr["total_price"]

        return _ok({
            "components": all_results,
            "summary": {
                "total_components": len(components),
                "matched": combined_matched,
                "unmatched": combined_unmatched,
                "total_bom_cost": round(combined_cost, 2),
                "currency": "MYR",
                "price_note": "Estimate — contact distributor for current quote",
            },
            "distributor": dist_info,
        })

    # ── Single distributor ────────────────────────────────────────────────
    try:
        catalog_data = load_catalog(distributor)
    except ValueError as exc:
        return _err(str(exc))
    except Exception as exc:
        logger.warning("Failed to load distributor catalog: %s", exc)
        return _ok({
            "warning": f"Distributor catalog not found for '{distributor}': {exc}",
            "components": [],
            "summary": {
                "total_components": len(components),
                "matched": 0,
                "unmatched": len(components),
                "total_bom_cost": 0,
                "currency": "MYR",
                "price_note": "Estimate — contact distributor for current quote",
            },
            "distributor": {"name": distributor, "slug": distributor},
        })

    catalog = catalog_data.get("catalog", [])
    dist_meta = catalog_data.get("distributor", {"slug": distributor, "name": distributor})

    crossref = _crossref_board_components(components, catalog)

    matched_count = sum(
        1 for c in crossref if c["distributor_status"] != "unmatched"
    )
    unmatched_count = len(components) - matched_count
    total_cost = sum(
        c["total_price"] for c in crossref if c["total_price"] is not None
    )

    return _ok({
        "components": crossref,
        "summary": {
            "total_components": len(components),
            "matched": matched_count,
            "unmatched": unmatched_count,
            "total_bom_cost": round(total_cost, 2),
            "currency": "MYR",
            "price_note": "Estimate — contact distributor for current quote",
        },
        "distributor": {
            "name": dist_meta.get("name", distributor),
            "slug": dist_meta.get("slug", distributor),
        },
    })


@mcp.tool()
@_safe_call
def select_best_fab(
    board_path: str,
    priorities: list[str] | None = None,
    language: str = "en",
    dry_run: bool = False,
) -> dict:
    """Rank PCB fabs by board compatibility — formula-based, no AI.

    Loads all fab profiles from the ``fabs/`` directory, checks each fab's
    capabilities against the board requirements, scores them with priority
    weighting (cost / quality / speed), and returns a ranked list.

    Args:
        board_path: Path to the ``.kicad_pcb`` file (analysed via BoardReader).
        priorities:  Optional priority axes.  Zero or more of
            ``"cost"``, ``"quality"``, ``"speed"``.  Listed axes receive
            double weight.  Defaults to all equal.
        language:  Output language code (default ``"en"``).
        dry_run:   When ``True``, return a plan without executing.

    Returns:
        JSON envelope with ranked fab list, compatibility matrix per fab,
        cost estimates, and priority weights.
    """
    logger.info("Running select_best_fab with board_path=%s priorities=%s language=%s", board_path, priorities, language)

    if dry_run:
        return _ok({
            "dry_run": True,
            "tool": "select_best_fab",
            "would_read": board_path,
            "would_compare_priorities": priorities or ["cost", "quality", "speed"],
            "description": "Rank PCB fabs by board compatibility using formula-based scoring",
        })

    if BoardReader is None:
        return _err("BoardReader is not available (board_reader.py not yet implemented).")

    try:
        from .fab_selector import select_best_fab as _run_selection

        reader = BoardReader()
        board_data = reader.read_board(board_path)

        fabs_dir = Path(__file__).resolve().parent.parent.parent / "fabs"
        result = _run_selection(
            board=board_data,
            priorities=priorities or [],
            language=language,
            fabs_dir=fabs_dir,
        )
        return result
    except ConnectionError:
        logger.warning("KiCad not running for select_best_fab(%s)", board_path)
        return _ok({
            "board_path": board_path,
            "warning": "KiCad not running — limited data. Fab selection requires KiCad connection.",
            "status": "skipped",
        })
    except FileNotFoundError:
        return _err(f"Board file not found: {board_path}")
    except Exception as exc:
        return _err(f"Failed to select fab: {exc}")


# ---------------------------------------------------------------------------
# convenience factories (Seeed-Studio style)
# ---------------------------------------------------------------------------


def create_server() -> FastMCP:
    """Return the configured FastMCP server instance."""
    return mcp


def get_server() -> FastMCP:
    """Return the singleton FastMCP server instance."""
    return mcp
