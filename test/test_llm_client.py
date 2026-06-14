"""Tests for LLMClient — Ollama integration with mocked HTTP responses."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from kicad_mcp_sea.llm_client import (
    LLMClient,
    _DRC_EXPLANATION_GRAMMAR,
    _extract_json_list,
    _extract_json_obj,
    _load_grammar,
    _load_prompt_template,
)

# ── sample violation ────────────────────────────────────────────

SAMPLE_VIOLATION = {
    "violation_id": "DRC-001",
    "rule_name": "Clearance",
    "description": "Track-to-track clearance below minimum",
    "layer": "F.Cu",
    "net": "GND",
    "location": "(50.0, 30.0)",
    "items": "Track (50.0, 30.0)-(52.0, 30.0), Track (50.5, 30.0)-(53.0, 30.0)",
}

SAMPLE_EXPLANATION_RESPONSE = {
    "violation_id": "DRC-001",
    "explanation_en": (
        "Two copper tracks on the top layer are spaced closer than "
        "the minimum allowed clearance of 0.2 mm. This increases the "
        "risk of short circuits during soldering or in humid conditions."
    ),
    "severity": "major",
    "recommendation": (
        "Increase the spacing between the two tracks to at least 0.2 mm, "
        "or reroute one of the tracks through a different layer."
    ),
}

# ── fixtures ────────────────────────────────────────────────────


@pytest.fixture
def client() -> LLMClient:
    """Return a client pointing at a local override host (safe for tests)."""
    return LLMClient(host="http://test-ollama:11434", model="test-model:latest")


# ── constructor tests ───────────────────────────────────────────


class TestConstructor:
    """LLMClient() reads defaults from env vars and constructor kwargs."""

    def test_defaults_when_no_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Without env vars, fall back to built-in defaults."""
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
        monkeypatch.delenv("OLLAMA_MODEL", raising=False)
        c = LLMClient()
        assert c.host == "http://localhost:11434"
        assert c.model == "qwen2.5:7b"

    def test_env_vars_override_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """OLLAMA_HOST and OLLAMA_MODEL are picked up from the environment."""
        monkeypatch.setenv("OLLAMA_HOST", "http://my-ollama:8080")
        monkeypatch.setenv("OLLAMA_MODEL", "llama3.1:8b")
        c = LLMClient()
        assert c.host == "http://my-ollama:8080"
        assert c.model == "llama3.1:8b"

    def test_constructor_kwargs_override_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Explicit kwargs take precedence over env vars."""
        monkeypatch.setenv("OLLAMA_HOST", "http://should-not-use:11434")
        monkeypatch.setenv("OLLAMA_MODEL", "should-not-use")
        c = LLMClient(host="http://custom:11434", model="custom-model:7b")
        assert c.host == "http://custom:11434"
        assert c.model == "custom-model:7b"

    def test_host_trailing_slash_stripped(self) -> None:
        """Trailing slashes on the host URL are removed."""
        c = LLMClient(host="http://localhost:11434/")
        assert c.host == "http://localhost:11434"


# ── connection check ────────────────────────────────────────────


class TestCheckConnection:
    """check_connection() hits GET /api/tags."""

    @pytest.mark.asyncio
    async def test_returns_true_on_200(self, client: LLMClient) -> None:
        """A 200 response from /api/tags yields True."""
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.is_success = True
        client._client.get = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]
        assert await client.check_connection() is True
        client._client.get.assert_awaited_once_with(  # type: ignore[attr-defined]
            "http://test-ollama:11434/api/tags"
        )

    @pytest.mark.asyncio
    async def test_returns_false_on_4xx(self, client: LLMClient) -> None:
        """A 4xx / 5xx response yields False."""
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.is_success = False
        client._client.get = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]
        assert await client.check_connection() is False

    @pytest.mark.asyncio
    async def test_returns_false_on_connection_error(
        self, client: LLMClient
    ) -> None:
        """A network error yields False."""
        client._client.get = AsyncMock(  # type: ignore[method-assign]
            side_effect=httpx.ConnectError("refused")
        )
        assert await client.check_connection() is False


# ── explain_violation ───────────────────────────────────────────


class TestExplainViolation:
    """explain_violation() sends a prompt with GBNF grammar to /api/generate."""

    @pytest.mark.asyncio
    async def test_english_explanation(self, client: LLMClient) -> None:
        """English prompt returns a parsed explanation dict."""
        # Mock connection check
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        # Mock generate endpoint
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": json.dumps(SAMPLE_EXPLANATION_RESPONSE),
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        result = await client.explain_violation(SAMPLE_VIOLATION, language="en")
        assert result["violation_id"] == "DRC-001"
        assert "explanation_en" in result
        assert "recommendation" in result
        assert result["severity"] == "major"

        # Verify the request body contained grammar + model
        call_kwargs = client._client.post.call_args[1]  # type: ignore[attr-defined]
        body = call_kwargs["json"]
        assert body["model"] == "test-model:latest"
        assert "grammar" in body["options"]
        assert "Clearance" in body["prompt"]

    @pytest.mark.asyncio
    async def test_malay_explanation(self, client: LLMClient) -> None:
        """Malay prompt returns explanation_ms instead of explanation_en."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        ms_response = dict(SAMPLE_EXPLANATION_RESPONSE)
        ms_response["explanation_ms"] = "Penjelasan dalam Bahasa Malaysia."
        del ms_response["explanation_en"]

        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": json.dumps(ms_response),
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        result = await client.explain_violation(SAMPLE_VIOLATION, language="ms")
        assert "explanation_ms" in result
        assert "Penjelasan" in result["explanation_ms"]

    @pytest.mark.asyncio
    async def test_ollama_not_running(self, client: LLMClient) -> None:
        """When Ollama is unreachable, return a graceful fallback."""
        client.check_connection = AsyncMock(return_value=False)  # type: ignore[method-assign]
        result = await client.explain_violation(SAMPLE_VIOLATION, language="en")
        assert "Ollama not available" in result["explanation_en"]
        assert result["severity"] == "minor"

    @pytest.mark.asyncio
    async def test_http_error_returns_fallback(self, client: LLMClient) -> None:
        """An HTTP error from the API returns a fallback dict."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        client._client.post = AsyncMock(  # type: ignore[method-assign]
            side_effect=httpx.HTTPStatusError(
                "500 error", request=MagicMock(), response=MagicMock()
            )
        )
        result = await client.explain_violation(SAMPLE_VIOLATION, language="en")
        assert "explanation_en" in result
        assert "violation_id" in result

    @pytest.mark.asyncio
    async def test_grammar_is_passed_in_options(self, client: LLMClient) -> None:
        """The GBNF grammar text is passed in the options.grammar field."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": json.dumps(SAMPLE_EXPLANATION_RESPONSE),
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        await client.explain_violation(SAMPLE_VIOLATION)
        call_kwargs = client._client.post.call_args[1]  # type: ignore[attr-defined]
        grammar = call_kwargs["json"]["options"]["grammar"]
        assert "root" in grammar
        assert "violation_id" in grammar

    @pytest.mark.asyncio
    async def test_prompt_includes_violation_data(self, client: LLMClient) -> None:
        """The rendered prompt contains violation details."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": json.dumps(SAMPLE_EXPLANATION_RESPONSE),
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        await client.explain_violation(SAMPLE_VIOLATION)
        call_kwargs = client._client.post.call_args[1]  # type: ignore[attr-defined]
        prompt = call_kwargs["json"]["prompt"]
        assert "DRC-001" in prompt
        assert "Clearance" in prompt

    @pytest.mark.asyncio
    async def test_markdown_fence_stripped(self, client: LLMClient) -> None:
        """Markdown code fences around JSON in the response are removed."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        fenced = f"```json\n{json.dumps(SAMPLE_EXPLANATION_RESPONSE)}\n```"
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": fenced,
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        result = await client.explain_violation(SAMPLE_VIOLATION)
        assert result["violation_id"] == "DRC-001"


# ── suggest_components ──────────────────────────────────────────


class TestSuggestComponents:
    """suggest_components() sends a prompt and returns a parsed list."""

    @pytest.mark.asyncio
    async def test_returns_list_of_suggestions(self, client: LLMClient) -> None:
        """A valid response is parsed into a list of dicts."""
        client.check_connection = AsyncMock(return_value=True)  # type: ignore[method-assign]
        sample_list = [
            {
                "component": "Resistor R1",
                "manufacturer": "Yageo",
                "alternatives": ["RC0603FR-0710KL"],
                "notes": "0603, 10kΩ ±1%",
            }
        ]
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {
            "model": "test-model:latest",
            "response": json.dumps(sample_list),
            "done": True,
        }
        client._client.post = AsyncMock(return_value=mock_resp)  # type: ignore[method-assign]

        result = await client.suggest_components(
            {"component": "Resistor", "specs": "10kΩ", "package": "0603", "quantity": 100}
        )
        assert isinstance(result, list)
        assert result[0]["component"] == "Resistor R1"
        assert "Yageo" in result[0]["manufacturer"]

    @pytest.mark.asyncio
    async def test_fallback_when_ollama_down(self, client: LLMClient) -> None:
        """Graceful fallback when Ollama is unreachable."""
        client.check_connection = AsyncMock(return_value=False)  # type: ignore[method-assign]
        result = await client.suggest_components({"component": "Resistor"})
        assert len(result) == 1
        assert "Ollama not available" in result[0]["notes"]


# ── context manager ─────────────────────────────────────────────


class TestContextManager:
    """async with LLMClient() closes the session on exit."""

    @pytest.mark.asyncio
    async def test_async_context_manager_closes_client(self) -> None:
        """The async context manager calls close()."""
        client = LLMClient(host="http://localhost:11434")
        client._client.aclose = AsyncMock()  # type: ignore[method-assign]
        async with client as c:
            assert c is client
        client._client.aclose.assert_awaited_once()  # type: ignore[attr-defined]


# ── helper tests ────────────────────────────────────────────────


class TestExtractJsonObj:
    """_extract_json_obj() scans text for the first JSON object."""

    def test_extracts_object_from_text(self) -> None:
        text = "Here is the result: {\"key\": \"value\"} and more text"
        result = _extract_json_obj(text)
        assert result == {"key": "value"}

    def test_returns_none_when_no_brace(self) -> None:
        assert _extract_json_obj("plain text") is None

    def test_handles_nested_braces(self) -> None:
        text = '{"outer": {"inner": "val"}}'
        result = _extract_json_obj(text)
        assert result == {"outer": {"inner": "val"}}


class TestExtractJsonList:
    """_extract_json_list() scans text for the first JSON array."""

    def test_extracts_array_from_text(self) -> None:
        text = 'Some text [{"a": 1}, {"b": 2}] trailing'
        result = _extract_json_list(text)
        assert result == [{"a": 1}, {"b": 2}]

    def test_returns_empty_when_no_bracket(self) -> None:
        assert _extract_json_list("no array here") == []

    def test_returns_empty_on_invalid(self) -> None:
        assert _extract_json_list("[broken") == []


class TestPromptTemplate:
    """Prompt template loading and rendering."""

    def test_load_english_template(self) -> None:
        template = _load_prompt_template("en", "drc_explanation")
        assert "{{ violation_id }}" in template
        assert "explanation_en" in template

    def test_load_malay_template(self) -> None:
        template = _load_prompt_template("ms", "drc_explanation")
        assert "{{ violation_id }}" in template
        assert "explanation_ms" in template
        assert "Bahasa Malaysia" in template or "penjelasan" in template

    def test_render_prompt(self) -> None:
        data = {"violation_id": "DRC-099", "rule_name": "Silk Clearance"}
        rendered = LLMClient._render_prompt(
            "Violation: {{ violation_id }}, Rule: {{ rule_name }}", data
        )
        assert "DRC-099" in rendered
        assert "Silk Clearance" in rendered

    def test_load_nonexistent_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            _load_prompt_template("en", "nonexistent_template")


class TestGBNFGrammar:
    """GBNF grammar files are loadable and syntactically reasonable."""

    def test_drc_grammar_loads(self) -> None:
        grammar = _load_grammar("drc_explanation.gbnf")
        assert grammar.startswith("#") or grammar.startswith("root")
        assert "root" in grammar
        assert "violation_id" in grammar

    def test_component_grammar_loads(self) -> None:
        grammar = _load_grammar("component_suggestion.gbnf")
        assert "root" in grammar
        assert "alternatives" in grammar

    def test_drc_grammar_has_required_fields(self) -> None:
        assert "violation_id" in _DRC_EXPLANATION_GRAMMAR
        assert "explanation_en" in _DRC_EXPLANATION_GRAMMAR
        assert "explanation_ms" in _DRC_EXPLANATION_GRAMMAR
        assert "severity" in _DRC_EXPLANATION_GRAMMAR
        assert "recommendation" in _DRC_EXPLANATION_GRAMMAR

    def test_component_grammar_has_required_fields(self) -> None:
        from kicad_mcp_sea.llm_client import _COMPONENT_SUGGESTION_GRAMMAR

        assert "component" in _COMPONENT_SUGGESTION_GRAMMAR
        assert "manufacturer" in _COMPONENT_SUGGESTION_GRAMMAR
        assert "alternatives" in _COMPONENT_SUGGESTION_GRAMMAR
        assert "notes" in _COMPONENT_SUGGESTION_GRAMMAR
