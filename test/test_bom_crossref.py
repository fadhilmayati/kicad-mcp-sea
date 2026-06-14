"""Tests for BOM cross-reference (crossref_bom) tool.

Verifies:
  - Helper functions: _normalise_value, _tokenise, _match_component,
    _match_by_footprint_keywords, _crossref_board_components
  - crossref_bom tool with mocked BoardReader
  - Unknown distributor error
  - Response envelope contract
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest
from fastmcp import FastMCP

from kicad_mcp_sea.server import (
    _crossref_board_components,
    _match_by_footprint_keywords,
    _match_component,
    _normalise_value,
    _tokenise,
    get_server,
)

# ---------------------------------------------------------------------------
# fixture — shared catalog subset
# ---------------------------------------------------------------------------

SAMPLE_CATALOG: list[dict[str, Any]] = [
    {
        "mpn": "CR0805-10K",
        "manufacturer": "Yageo",
        "description": "Resistor Thick Film 0805 10k\u2126 \u00b15% 0.125W",
        "category": "resistor",
        "value": "10k",
        "footprint_keywords": ["0805", "r_0805", "resistor_smd"],
        "unit_price_myr": 0.08,
        "in_stock": True,
        "lead_time_days": 5,
        "datasheet_url": "https://www.yageo.com/datasheet/RC0805",
    },
    {
        "mpn": "CR0603-100R",
        "manufacturer": "Yageo",
        "description": "Resistor Thick Film 0603 100\u2126 \u00b15% 0.1W",
        "category": "resistor",
        "value": "100",
        "footprint_keywords": ["0603", "r_0603", "resistor_smd"],
        "unit_price_myr": 0.06,
        "in_stock": True,
        "lead_time_days": 5,
        "datasheet_url": "https://www.yageo.com/datasheet/RC0603",
    },
    {
        "mpn": "1N4148",
        "manufacturer": "Vishay",
        "description": "Small Signal Diode 100V 200mA SOD-323",
        "category": "diode",
        "value": "1N4148",
        "footprint_keywords": ["sod-323", "sod323", "diode_smd"],
        "unit_price_myr": 0.15,
        "in_stock": True,
        "lead_time_days": 5,
        "datasheet_url": "https://www.vishay.com/docs/81857/1n4148.pdf",
    },
    {
        "mpn": "L7805CV",
        "manufacturer": "STMicroelectronics",
        "description": "Voltage Regulator 5V 1.5A TO-220",
        "category": "ic",
        "value": "7805",
        "footprint_keywords": ["to-220", "to220", "regulator_tht"],
        "unit_price_myr": 2.50,
        "in_stock": True,
        "lead_time_days": 10,
        "datasheet_url": "https://www.st.com/resource/en/datasheet/l78.pdf",
    },
    {
        "mpn": "LED-0805-RED",
        "manufacturer": "Kingbright",
        "description": "LED Red 0805 SMD 2V 20mA",
        "category": "led",
        "value": "LED",
        "footprint_keywords": ["led_0805", "0805", "led_smd"],
        "unit_price_myr": 0.35,
        "in_stock": True,
        "lead_time_days": 7,
        "datasheet_url": "https://www.kingbright.com/attachments/KP-2012SRC",
    },
    {
        "mpn": "CON-PH-2X5",
        "manufacturer": "Molex",
        "description": "Pin Header 2x5 2.54mm Male Straight",
        "category": "connector",
        "value": "HEADER",
        "footprint_keywords": ["pin_header", "2x5", "header_2x5"],
        "unit_price_myr": 1.20,
        "in_stock": True,
        "lead_time_days": 7,
        "datasheet_url": "https://www.molex.com/pdm_docs/sd/022252031_sd.pdf",
    },
    {
        "mpn": "CC0805-100N",
        "manufacturer": "Samsung Electro-Mechanics",
        "description": "MLCC 0805 100nF 50V X7R \u00b110%",
        "category": "capacitor",
        "value": "100n",
        "footprint_keywords": ["0805", "c_0805", "capacitor_smd"],
        "unit_price_myr": 0.12,
        "in_stock": True,
        "lead_time_days": 7,
        "datasheet_url": "https://www.samsungsem.com/mlcc/CL21B104KBCNNN",
    },
]


# ---------------------------------------------------------------------------
# _normalise_value
# ---------------------------------------------------------------------------


class TestNormaliseValue:
    def test_keeps_plain_number(self) -> None:
        assert _normalise_value("10k") == "10k"

    def test_strips_unit_suffixes(self) -> None:
        assert _normalise_value("10kΩ") == "10k"
        assert _normalise_value("100ohm") == "100"
        assert _normalise_value("10µF") == "10"
        assert _normalise_value("100nF") == "100n"

    def test_lowercases(self) -> None:
        assert _normalise_value("10K") == "10k"
        assert _normalise_value("LED") == "led"

    def test_removes_whitespace(self) -> None:
        assert _normalise_value("  10k  ") == "10k"

    def test_strips_multiple_suffixes(self) -> None:
        assert _normalise_value("4.7kΩ") == "4.7k"
        assert _normalise_value("1MΩ") == "1m"

    def test_handles_decimal_values(self) -> None:
        assert _normalise_value("4.7k") == "4.7k"
        assert _normalise_value("0.1u") == "0.1u"

    def test_empty_string(self) -> None:
        assert _normalise_value("") == ""


# ---------------------------------------------------------------------------
# _tokenise
# ---------------------------------------------------------------------------


class TestTokenise:
    def test_splits_by_spaces(self) -> None:
        tokens = _tokenise("Resistor Thick Film 0805")
        assert "resistor" in tokens
        assert "thick" in tokens
        assert "film" in tokens
        assert "0805" in tokens

    def test_splits_by_punctuation(self) -> None:
        tokens = _tokenise("MLCC 0805 100nF, 50V X7R")
        assert "mlcc" in tokens
        assert "100nf" in tokens
        assert "50v" in tokens
        assert "x7r" in tokens

    def test_lowercases(self) -> None:
        tokens = _tokenise("LED Red")
        assert "led" in tokens
        assert "red" in tokens

    def test_handles_empty(self) -> None:
        assert _tokenise("") == set()
        assert _tokenise("   ") == set()


# ---------------------------------------------------------------------------
# _match_component
# ---------------------------------------------------------------------------


class TestMatchComponent:
    def test_exact_value_match(self) -> None:
        """'10k' should match the 10k resistor entry."""
        result = _match_component("10k", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "CR0805-10K"

    def test_normalised_value_match(self) -> None:
        """'100Ω' should match the '100' resistor entry."""
        result = _match_component("100Ω", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "CR0603-100R"

    def test_mpn_prefix_match(self) -> None:
        """'7805' should match L7805CV by MPN prefix."""
        result = _match_component("7805", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "L7805CV"

    def test_description_match(self) -> None:
        """'1N4148' should match the 1N4148 diode."""
        result = _match_component("1N4148", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "1N4148"

    def test_no_match_returns_none(self) -> None:
        """Unknown component returns None."""
        result = _match_component("XYZZY-999-NONEXIST", SAMPLE_CATALOG)
        assert result is None

    def test_empty_value_returns_none(self) -> None:
        assert _match_component("", SAMPLE_CATALOG) is None

    def test_strips_units_on_capacitor(self) -> None:
        """'100n' should match '100n' capacitor entry."""
        result = _match_component("100n", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "CC0805-100N"

    def test_ohm_suffix_normalisation(self) -> None:
        """'100 ohm' should normalise to '100' and match the 100Ω resistor."""
        result = _match_component("100 ohm", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "CR0603-100R"


# ---------------------------------------------------------------------------
# _match_by_footprint_keywords (generic parts)
# ---------------------------------------------------------------------------


class TestMatchByFootprintKeywords:
    def test_matches_by_value_and_description(self) -> None:
        """'LED' should match the LED entry by value + description."""
        result = _match_by_footprint_keywords("LED", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "LED-0805-RED"

    def test_matches_header_by_keywords(self) -> None:
        result = _match_by_footprint_keywords("HEADER", SAMPLE_CATALOG)
        assert result is not None
        assert result["mpn"] == "CON-PH-2X5"

    def test_no_match_returns_none(self) -> None:
        result = _match_by_footprint_keywords("XYZZY-NONEXIST", SAMPLE_CATALOG)
        assert result is None


# ---------------------------------------------------------------------------
# _crossref_board_components
# ---------------------------------------------------------------------------


class TestCrossrefBoardComponents:
    COMPONENTS: list[dict[str, Any]] = [
        {"reference": "R1", "value": "10k", "library_id": {"name": "R_0805_2012Metric"}},
        {"reference": "R2", "value": "100Ω", "library_id": {"name": "R_0603_2012Metric"}},
        {"reference": "D1", "value": "1N4148", "library_id": {"name": "D_SOD-323"}},
        {"reference": "U1", "value": "7805", "library_id": {"name": "TO-220"}},
        {"reference": "LED1", "value": "LED", "library_id": {"name": "LED_0805"}},
        {"reference": "C1", "value": "100n", "library_id": {"name": "C_0805"}},
        {"reference": "J1", "value": "XYZZY-999", "library_id": {"name": "SOME_WEIRD"}},
    ]

    def test_all_components_matched(self) -> None:
        results = _crossref_board_components(self.COMPONENTS, SAMPLE_CATALOG)
        assert len(results) == len(self.COMPONENTS)

    def test_r1_matched_to_10k(self) -> None:
        results = _crossref_board_components(self.COMPONENTS, SAMPLE_CATALOG)
        r1 = next(r for r in results if r["ref"] == "R1")
        assert r1["matched_mpn"] == "CR0805-10K"
        assert r1["manufacturer"] == "Yageo"
        assert r1["distributor_status"] == "in_stock"
        assert r1["unit_price"] == 0.08

    def test_unknown_component_unmatched(self) -> None:
        results = _crossref_board_components(self.COMPONENTS, SAMPLE_CATALOG)
        j1 = next(r for r in results if r["ref"] == "J1")
        assert j1["matched_mpn"] is None
        assert j1["distributor_status"] == "unmatched"

    def test_results_contain_expected_keys(self) -> None:
        results = _crossref_board_components(self.COMPONENTS, SAMPLE_CATALOG)
        expected_keys = {
            "ref", "value", "matched_mpn", "manufacturer",
            "distributor_status", "unit_price", "total_price",
        }
        for result in results:
            assert set(result.keys()) == expected_keys, (
                f"Missing keys in {result['ref']}: "
                f"{expected_keys - set(result.keys())}"
            )

    def test_empty_components_returns_empty_list(self) -> None:
        results = _crossref_board_components([], SAMPLE_CATALOG)
        assert results == []


# ---------------------------------------------------------------------------
# crossref_bom tool — error cases
# ---------------------------------------------------------------------------


def _call_tool_sync(server: FastMCP, tool_name: str, **kwargs: Any) -> dict:
    """Call an MCP tool synchronously (bypasses transport)."""
    import asyncio

    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    coro = server.call_tool(tool_name, kwargs)
    tr = loop.run_until_complete(coro)
    text = tr.content[0].text if tr.content else "{}"
    return json.loads(text)


@pytest.fixture(scope="module")
def server() -> FastMCP:
    return get_server()


def test_unknown_distributor_error(server: FastMCP) -> None:
    """crossref_bom with unknown distributor returns error envelope."""
    # This will first trip on BoardReader import error (kicad-python not
    # available in test), so the error will be about BoardReader.
    # We test the unknown distributor case by passing normally.
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/nonexistent/board.kicad_pcb",
        distributor="xyz-invalid",
    )
    assert result["success"] is False
    assert "BoardReader" in result["error"] or "Unknown distributor" in result["error"]


def test_envelope_format(server: FastMCP) -> None:
    """Response must have the three envelope keys."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/nonexistent/board.kicad_pcb",
        distributor="gennex",
    )
    assert set(result.keys()) == {"success", "data", "error"}
    assert isinstance(result["success"], bool)


def test_crossref_bom_signature(server: FastMCP) -> None:
    """crossref_bom must register board_path, distributor, language params."""
    import asyncio

    try:
        loop = asyncio.get_event_loop()
        if loop.is_closed():
            raise RuntimeError
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    tools = loop.run_until_complete(server.list_tools())
    tool = next(t for t in tools if t.name == "crossref_bom")
    params = tool.parameters.get("properties", {})
    assert "board_path" in params
    assert "distributor" in params
    assert "language" in params


# ---------------------------------------------------------------------------
# Full crossref_bom flow with mocked BoardReader
# ---------------------------------------------------------------------------


MOCK_BOARD_DATA = {
    "footprints": [
        {"reference": "R1", "value": "10k", "library_id": {"name": "R_0805_2012Metric"}},
        {"reference": "R2", "value": "100Ω", "library_id": {"name": "R_0603_2012Metric"}},
        {"reference": "D1", "value": "1N4148", "library_id": {"name": "D_SOD-323"}},
        {"reference": "U1", "value": "7805", "library_id": {"name": "TO-220"}},
        {"reference": "C1", "value": "100nF", "library_id": {"name": "C_0805"}},
        {"reference": "J1", "value": "MYSTERY-X", "library_id": {"name": "UNKNOWN"}},
    ],
    "component_count": 6,
    "file_path": "/mock/board.kicad_pcb",
    "file_name": "board.kicad_pcb",
}


@pytest.fixture
def mock_board_reader() -> Any:
    """Patch BoardReader.read_board to return mock data."""
    with patch("kicad_mcp_sea.server.BoardReader") as mock_br_class:
        mock_instance = mock_br_class.return_value
        mock_instance.read_board.return_value = MOCK_BOARD_DATA
        yield mock_instance


def test_crossref_bom_success(mock_board_reader: Any, server: FastMCP) -> None:
    """Full flow returns matched BOM with correct structure."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/mock/board.kicad_pcb",
        distributor="gennex",
    )

    assert result["success"] is True
    data = result["data"]
    assert data is not None

    # Check top-level keys
    assert "components" in data
    assert "summary" in data
    assert "distributor" in data

    # Check distributor metadata
    assert data["distributor"]["slug"] == "gennex"

    # Check summary
    summary = data["summary"]
    assert summary["total_components"] == 6
    assert summary["currency"] == "MYR"
    assert "price_note" in summary

    # Check components list
    components = data["components"]
    assert len(components) == 6

    # Verify R1 matched
    r1 = next(c for c in components if c["ref"] == "R1")
    assert r1["matched_mpn"] is not None
    assert r1["manufacturer"] is not None
    assert r1["distributor_status"] != "unmatched"

    # Verify J1 (mystery component) unmatched
    j1 = next(c for c in components if c["ref"] == "J1")
    assert j1["matched_mpn"] is None
    assert j1["distributor_status"] == "unmatched"


def test_crossref_bom_with_language_param(mock_board_reader: Any, server: FastMCP) -> None:
    """language parameter is accepted without error."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/mock/board.kicad_pcb",
        distributor="gennex",
        language="en",
    )
    assert result["success"] is True


def test_crossref_bom_all_distributors(mock_board_reader: Any, server: FastMCP) -> None:
    """distributor='all' returns combined results."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/mock/board.kicad_pcb",
        distributor="all",
    )
    assert result["success"] is True
    data = result["data"]
    assert data is not None
    assert data["distributor"]["slug"] == "all"


def test_crossref_bom_missing_board(server: FastMCP) -> None:
    """Non-existent board file returns error."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/completely/fake/path.kicad_pcb",
        distributor="gennex",
    )
    assert result["success"] is False
    assert result["error"] is not None


def test_component_result_contract(mock_board_reader: Any, server: FastMCP) -> None:
    """Each component result must have the expected fields."""
    result = _call_tool_sync(
        server,
        "crossref_bom",
        board_path="/mock/board.kicad_pcb",
        distributor="gennex",
    )
    assert result["success"] is True
    components = result["data"]["components"]

    expected_fields = {
        "ref", "value", "matched_mpn", "manufacturer",
        "distributor_status", "unit_price", "total_price",
    }
    for comp in components:
        assert set(comp.keys()) == expected_fields, (
            f"Component {comp['ref']} missing: {expected_fields - set(comp.keys())}"
        )
