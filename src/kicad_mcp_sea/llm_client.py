"""LLM client for KiCad DRC violation explanations via Ollama.

Uses a local Ollama instance to generate structured explanations of
PCB Design Rule Check (DRC) violations, constrained by GBNF grammar
for reliable JSON output.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx

# --- Defaults ---
_DEFAULT_OLLAMA_HOST = "http://localhost:11434"
_DEFAULT_MODEL = "qwen2.5:7b"

# --- Paths ---
_GRAMMAR_DIR = Path(__file__).resolve().parent.parent.parent / "grammars"
_PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


def _load_grammar(name: str) -> str:
    """Read a GBNF grammar file from the grammars/ directory."""
    path = _GRAMMAR_DIR / name
    if not path.exists():
        msg = f"GBNF grammar file not found: {path}"
        raise FileNotFoundError(msg)
    return path.read_text(encoding="utf-8")


def _load_prompt_template(language: str, name: str) -> str:
    """Read a prompt template for the given language.

    Templates live under ``prompts/{language}/{name}.txt``.
    """
    path = _PROMPT_DIR / language / f"{name}.txt"
    if not path.exists():
        msg = f"Prompt template not found: {path}"
        raise FileNotFoundError(msg)
    return path.read_text(encoding="utf-8")


# ──────────────────────────────────────────────
#  GBNF grammars (loaded once at module level)
# ──────────────────────────────────────────────
try:
    _DRC_EXPLANATION_GRAMMAR = _load_grammar("drc_explanation.gbnf")
except FileNotFoundError:
    _DRC_EXPLANATION_GRAMMAR = ""

try:
    _COMPONENT_SUGGESTION_GRAMMAR = _load_grammar("component_suggestion.gbnf")
except FileNotFoundError:
    _COMPONENT_SUGGESTION_GRAMMAR = ""

try:
    _DRC_EXPLANATION_BULK_GRAMMAR = _load_grammar("drc_explanation_bulk.gbnf")
except FileNotFoundError:
    _DRC_EXPLANATION_BULK_GRAMMAR = ""


class LLMClient:
    """Async HTTP client for a local Ollama instance.

    Reads configuration from environment variables:

    * ``OLLAMA_HOST`` – base URL (default ``http://localhost:11434``)
    * ``OLLAMA_MODEL`` – model tag (default ``qwen2.5:7b``)

    .. note::

       HTTP connections are pooled at the class level via a shared
       ``httpx.AsyncClient``.  The session is created lazily on the
       first instantiation and reused across all instances for the
       lifetime of the process, eliminating TCP handshake overhead
       on repeated calls.
    """

    _session: httpx.AsyncClient | None = None
    """Class-level shared HTTP client session for connection pooling."""

    def __init__(
        self,
        host: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.host = (host or os.getenv("OLLAMA_HOST", _DEFAULT_OLLAMA_HOST)).rstrip(
            "/"
        )
        self.model = model or os.getenv("OLLAMA_MODEL", _DEFAULT_MODEL)
        self._timeout = timeout
        self._client = self._get_shared_session()

    @classmethod
    def _get_shared_session(cls) -> httpx.AsyncClient:
        """Return the class-level shared HTTP session, creating it if needed."""
        if cls._session is None or cls._session.is_closed:
            cls._session = httpx.AsyncClient(timeout=httpx.Timeout(30.0))
        return cls._session

    # ── life-cycle helpers ──────────────────────────────────────

    async def close(self) -> None:
        """Close the shared HTTP session.

        After this call the next ``LLMClient`` instantiation will
        create a fresh session.
        """
        if LLMClient._session is not None:
            await LLMClient._session.aclose()
            LLMClient._session = None

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()

    # ── connection check ────────────────────────────────────────

    async def check_connection(self) -> bool:
        """Return ``True`` if the Ollama server is reachable.

        Hits ``GET /api/tags`` – any 2xx response is considered healthy.
        Returns ``False`` on connection / timeout errors.
        """
        try:
            resp = await self._client.get(f"{self.host}/api/tags")
            return resp.is_success
        except httpx.RequestError:
            return False

    # ── DRC explanation ─────────────────────────────────────────

    async def explain_violation(
        self,
        violation: dict[str, Any],
        language: str = "en",
    ) -> dict[str, Any]:
        """Send a DRC violation to Ollama and return a structured explanation.

        Parameters
        ----------
        violation:
            Dictionary describing the DRC violation. Expected keys:
            ``violation_id``, ``rule_name``, ``description``, ``layer``,
            ``net``, ``location``, ``items``.
        language:
            ``"en"`` for English, ``"ms"`` for Bahasa Malaysia.

        Returns
        -------
        dict
            JSON-parsed response with keys: ``violation_id``,
            ``explanation_en`` (or ``explanation_ms``), ``severity``,
            ``recommendation``.  On error (Ollama unreachable, parse
            failure, …) returns a fallback dict with the error message.
        """
        # --- connectivity guard ---
        if not await self.check_connection():
            lk = language or "en"
            fallback_lang = "explanation_ms" if lk == "ms" else "explanation_en"
            return {
                "violation_id": violation.get("violation_id", "unknown"),
                fallback_lang: "Ollama not available. Please ensure the Ollama "
                "service is running.",
                "severity": "minor",
                "recommendation": "Start the Ollama service and try again.",
            }

        try:
            return await self._generate(
                violation=violation,
                language=language,
                grammar=_DRC_EXPLANATION_GRAMMAR,
                prompt_name="drc_explanation",
            )
        except Exception as exc:  # noqa: BLE001
            lk = language or "en"
            fallback_lang = "explanation_ms" if lk == "ms" else "explanation_en"
            return {
                "violation_id": violation.get("violation_id", "unknown"),
                fallback_lang: f"Failed to generate explanation: {exc}",
                "severity": "minor",
                "recommendation": "Check the Ollama logs and try again.",
            }

    # ── bulk DRC explanation ────────────────────────────────────

    async def explain_violations_bulk(
        self,
        violations: list[dict[str, Any]],
        language: str = "en",
    ) -> list[dict[str, Any]]:
        """Send multiple DRC violations to Ollama in one call.

        Batches up to 5 violations in a single prompt to reduce LLM
        overhead.  Falls back to per-violation error dicts when the
        LLM is unreachable or the response cannot be parsed.

        Parameters
        ----------
        violations:
            List of violation dicts.  Each dict should contain keys
            ``violation_id``, ``rule_name``, ``description``,
            ``layer``, ``net``, ``location``, ``items``.
        language:
            ``"en"`` for English, ``"ms"`` for Bahasa Malaysia.

        Returns
        -------
        list[dict[str, Any]]
            One response dict per input violation (same order).  Each
            has keys: ``violation_id``, ``explanation_en`` (or
            ``explanation_ms``), ``severity``, ``recommendation``.
            On error each entry contains the error message.
        """
        if not await self.check_connection():
            lk = language or "en"
            fallback_lang = "explanation_ms" if lk == "ms" else "explanation_en"
            return [
                {
                    "violation_id": v.get("violation_id", "unknown"),
                    fallback_lang: "Ollama not available. Please ensure the Ollama "
                    "service is running.",
                    "severity": "minor",
                    "recommendation": "Start the Ollama service and try again.",
                }
                for v in violations
            ]

        try:
            return await self._generate_bulk(
                violations=violations,
                language=language,
                grammar=_DRC_EXPLANATION_BULK_GRAMMAR,
            )
        except Exception as exc:  # noqa: BLE001
            lk = language or "en"
            fallback_lang = "explanation_ms" if lk == "ms" else "explanation_en"
            return [
                {
                    "violation_id": v.get("violation_id", "unknown"),
                    fallback_lang: f"Failed to generate explanation: {exc}",
                    "severity": "minor",
                    "recommendation": "Check the Ollama logs and try again.",
                }
                for v in violations
            ]

    # ── component suggestion ────────────────────────────────────

    async def suggest_components(
        self,
        query: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Suggest alternative PCB components via the LLM.

        Parameters
        ----------
        query:
            Dictionary with ``component`` (required), ``specs``,
            ``package``, ``quantity``.

        Returns
        -------
        list[dict]
            Each dict has keys: ``component``, ``manufacturer``,
            ``alternatives`` (list), ``notes``.
        """
        if not await self.check_connection():
            return [
                {
                    "component": query.get("component", "unknown"),
                    "manufacturer": "",
                    "alternatives": [],
                    "notes": "Ollama not available.",
                }
            ]

        try:
            prompt = self._render_prompt(
                template=_load_prompt_template("en", "component_suggestion"),
                data=query,
            )
            body = {
                "model": self.model,
                "prompt": prompt,
                "stream": False,
                "options": {
                    "temperature": 0.3,
                    "grammar": _COMPONENT_SUGGESTION_GRAMMAR,
                },
            }
            resp = await self._client.post(
                f"{self.host}/api/generate",
                json=body,
            )
            resp.raise_for_status()
            raw = resp.json()
            return self._parse_json_list(raw.get("response", "[]"))
        except Exception as exc:  # noqa: BLE001
            return [
                {
                    "component": query.get("component", "unknown"),
                    "manufacturer": "",
                    "alternatives": [],
                    "notes": f"LLM error: {exc}",
                }
            ]

    # ── internal helpers ────────────────────────────────────────

    async def _generate_bulk(
        self,
        violations: list[dict[str, Any]],
        language: str,
        grammar: str,
    ) -> list[dict[str, Any]]:
        """Core bulk-generate: render multi-violation prompt, send, parse."""
        # Build a template context with a numbered list of violations
        prompt = self._render_bulk_prompt(violations, language)

        body: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.3,
            },
        }
        if grammar:
            body["options"]["grammar"] = grammar

        resp = await self._client.post(
            f"{self.host}/api/generate",
            json=body,
            timeout=httpx.Timeout(self._timeout),
        )
        resp.raise_for_status()

        raw = resp.json()
        raw_text = raw.get("response", "")
        if not raw_text.strip():
            lk = language or "en"
            fb_key = "explanation_ms" if lk == "ms" else "explanation_en"
            return [
                {
                    "violation_id": v.get("violation_id", "unknown"),
                    fb_key: "Empty response from model",
                    "severity": "minor",
                    "recommendation": "Try again.",
                }
                for v in violations
            ]

        return self._parse_json_list(raw_text)

    async def _generate(
        self,
        violation: dict[str, Any],
        language: str,
        grammar: str,
        prompt_name: str,
    ) -> dict[str, Any]:
        """Core generate method: load template, build request, parse response."""
        template = _load_prompt_template(language, prompt_name)
        prompt = self._render_prompt(template, violation)

        body: dict[str, Any] = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": 0.3,
                "grammar": grammar,
            },
        }

        resp = await self._client.post(
            f"{self.host}/api/generate",
            json=body,
            timeout=httpx.Timeout(self._timeout),
        )
        resp.raise_for_status()

        raw = resp.json()
        raw_text = raw.get("response", "")
        if not raw_text.strip():
            return self._fallback(violation, language, "Empty response from model")

        return self._parse_json_dict(raw_text, violation, language)

    @staticmethod
    def _render_prompt(template: str, data: dict[str, Any]) -> str:
        """Replace ``{{ key }}`` placeholders with values from *data*."""
        for key, value in data.items():
            template = template.replace("{{ " + key + " }}", str(value or ""))
            # also try brace without spaces
            template = template.replace("{{" + key + "}}", str(value or ""))
        return template

    @staticmethod
    def _render_bulk_prompt(
        violations: list[dict[str, Any]],
        language: str,
    ) -> str:
        """Render the bulk prompt template with a numbered list of violations.

        Loads the ``drc_explanation_bulk.txt`` template for *language* and
        replaces the ``{{ violations }}`` placeholder with a rendered list
        of violations.
        """
        template = _load_prompt_template(language, "drc_explanation_bulk")

        lines: list[str] = []
        for idx, v in enumerate(violations, start=1):
            lines.append(
                "Violation {}:\n"
                "- Rule ID: {}\n"
                "- Rule Name: {}\n"
                "- Description: {}\n"
                "- Layer: {}\n"
                "- Net: {}\n"
                "- Location: {}\n"
                "- Affected Items: {}".format(
                    idx,
                    v.get("violation_id", ""),
                    v.get("rule_name", ""),
                    v.get("description", ""),
                    v.get("layer", ""),
                    v.get("net", ""),
                    v.get("location", ""),
                    v.get("items", ""),
                )
            )

        violations_block = "\n".join(lines)
        return template.replace("{{ violations }}", violations_block)

    @staticmethod
    def _parse_json_dict(
        raw: str,
        violation: dict[str, Any] | None = None,
        language: str = "en",
    ) -> dict[str, Any]:
        """Parse a JSON object from the model response string."""
        # Strip markdown fences if present
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            # Remove ```json ... ``` fence
            lines = cleaned.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # Attempt to extract first JSON object via text scan
            parsed = _extract_json_obj(cleaned)
            if parsed is None:
                return {
                    "violation_id": (
                        violation.get("violation_id", "unknown")
                        if violation
                        else "unknown"
                    ),
                    "explanation_en" if language != "ms" else "explanation_ms": (
                        "Failed to parse LLM response as JSON."
                    ),
                    "severity": "minor",
                    "recommendation": "Review the model output manually.",
                }

        return parsed

    @staticmethod
    def _parse_json_list(raw: str) -> list[dict[str, Any]]:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            cleaned = "\n".join(lines).strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            parsed = _extract_json_list(cleaned)
        return parsed if isinstance(parsed, list) else [parsed] if isinstance(parsed, dict) else []

    @staticmethod
    def _fallback(
        violation: dict[str, Any],
        language: str,
        reason: str,
    ) -> dict[str, Any]:
        lang_key = "explanation_ms" if language == "ms" else "explanation_en"
        return {
            "violation_id": violation.get("violation_id", "unknown"),
            lang_key: reason,
            "severity": "minor",
            "recommendation": "Try again or check Ollama configuration.",
        }


# ── recovery helpers ──────────────────────────────────────────────


def _extract_json_obj(text: str) -> dict[str, Any] | None:
    """Scan *text* for the first ``{…}`` block that can be parsed as JSON."""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for end in range(start, len(text)):
        ch = text[end]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start : end + 1]
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    return None
    return None


def _extract_json_list(text: str) -> list[Any]:
    """Scan *text* for the first ``[…]`` block that can be parsed as JSON."""
    start = text.find("[")
    if start == -1:
        return []
    depth = 0
    for end in range(start, len(text)):
        ch = text[end]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                candidate = text[start : end + 1]
                try:
                    result = json.loads(candidate)
                    return result if isinstance(result, list) else []
                except json.JSONDecodeError:
                    return []
    return []
