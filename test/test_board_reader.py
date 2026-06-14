"""Unit tests for the BoardReader KiCad IPC integration layer.

All KiCad IPC calls are mocked — no real KiCad instance is required.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import List
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp_sea.board_reader import BoardReader


# ---------------------------------------------------------------------------
# Fixtures — mock objects that mimic kipy IPC types
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def mock_kipy():
    """Mock the entire ``kipy`` module so tests never need a real KiCad.

    Provides a ``mock_kicad`` (the KiCad connection) and a ``mock_board``
    (the open board) that tests can reconfigure per scenario.
    """
    with patch("kicad_mcp_sea.board_reader.kipy") as mk:
        mock_kicad = MagicMock()
        mock_board = MagicMock()
        mk.KiCad.return_value = mock_kicad
        mock_kicad.get_board.return_value = mock_board

        # ── Board metadata defaults ─────────────────────────────────────
        # Layer IDs from kipy BoardLayer enum:
        #   BL_F_Cu = 3, BL_B_Cu = 34, BL_Edge_Cuts = 47
        mock_board.get_copper_layer_count.return_value = 4
        mock_board.get_enabled_layers.return_value = [
            3,  # F.Cu
            34,  # B.Cu
            37,  # B.Paste
            39,  # B.SilkS
            47,  # Edge.Cuts
        ]
        mock_board.get_nets.return_value = [
            _make_mock_net("GND"),
            _make_mock_net("+5V"),
            _make_mock_net("CLK"),
        ]
        mock_board.get_footprints.return_value = [
            _make_mock_footprint("U1", "ATMEGA328P"),
            _make_mock_footprint("R1", "10k"),
            _make_mock_footprint("R2", "10k"),
            _make_mock_footprint("C1", "100nF"),
        ]
        mock_board.get_tracks.return_value = [
            _make_mock_track(0, 0, 100, 0, 0, 250_000, "GND"),
            _make_mock_track(100, 0, 200, 0, 0, 250_000, "GND"),
            _make_mock_track(50, 0, 150, 50_000, 31, 200_000, "+5V"),
            _make_mock_arc_track(0, 0, 50, 50, 100, 0, 0, 250_000, "GND"),
        ]
        # F.Cu = 3, B.Cu = 34 (from BoardLayer enum)
        mock_board.get_vias.return_value = [
            _make_mock_via(150_000_000, 200_000_000, 600_000, 300_000, 3, 34, "GND"),
            _make_mock_via(50_000_000, 100_000_000, 500_000, 250_000, 3, 34, "+5V"),
        ]
        mock_board.get_zones.return_value = [
            _make_mock_zone("GND_POUR", "GND", [0, 31], 0, 500_000, 250_000, True),
        ]
        mock_board.get_dimensions.return_value = [
            _make_mock_dimension(0, 0, 100_000_000, 0, 10_000_000),
        ]
        mock_board.get_text.return_value = [
            _make_mock_board_text("REV 1.0", 5_000_000, 5_000_000, 44),
        ]
        # Edge.Cuts = 47
        mock_board.get_shapes.return_value = [
            _make_mock_edge_shape(47, 0, 0, 100_000_000, 80_000_000),
        ]
        mock_board.get_stackup.return_value = _make_mock_stackup()
        mock_board.get_title_block_info.return_value = _make_mock_title_block()
        mock_board.name = "test_board.kicad_pcb"

        # KiCad 11+ design rules
        dr = MagicMock()
        dr.min_clearance = 200_000
        dr.min_track_width = 150_000
        dr.min_via_diameter = 450_000
        dr.min_hole_diameter = 250_000
        mock_board.get_design_rules.return_value = dr

        yield mk


def _make_mock_net(name: str) -> MagicMock:
    n = MagicMock()
    n.name = name
    n.code = hash(name) & 0xFFFF
    return n


def _make_mock_footprint(ref: str, value: str) -> MagicMock:
    fp = MagicMock()
    fp.reference = ref
    fp.value = value
    fp.position.x = 50_000_000
    fp.position.y = 60_000_000
    fp.layer = 0  # F.Cu

    lib_id = MagicMock()
    lib_id.library = "my_lib"
    lib_id.name = f"Footprint_{ref}"
    fp.library_id = lib_id

    fp.pads = [MagicMock(), MagicMock()]  # two pads
    fp.locked = False
    return fp


def _make_mock_track(
    sx: int,
    sy: int,
    ex: int,
    ey: int,
    layer: int,
    width: int,
    net_name: str,
) -> MagicMock:
    t = MagicMock()
    t.start.x = sx
    t.start.y = sy
    t.end.x = ex
    t.end.y = ey
    t.layer = layer
    t.width = width
    net = MagicMock()
    net.name = net_name
    t.net = net
    t.locked = False
    # Not an ArcTrack (no 'mid' attribute)
    return t


def _make_mock_arc_track(
    sx: int,
    sy: int,
    mx: int,
    my: int,
    ex: int,
    ey: int,
    layer: int,
    width: int,
    net_name: str,
) -> MagicMock:
    from kicad_mcp_sea.board_reader import ArcTrack as KipyArcTrack

    t = MagicMock(spec=KipyArcTrack)
    t.start.x = sx
    t.start.y = sy
    t.mid.x = mx
    t.mid.y = my
    t.end.x = ex
    t.end.y = ey
    t.layer = layer
    t.width = width
    net = MagicMock()
    net.name = net_name
    t.net = net
    t.locked = False
    t.length.return_value = 157_080  # ~quarter circle
    return t


def _make_mock_via(
    x: int,
    y: int,
    diameter: int,
    drill: int,
    top_layer: int,
    bottom_layer: int,
    net_name: str,
) -> MagicMock:
    v = MagicMock()
    v.position.x = x
    v.position.y = y
    # Via may expose position or center
    v.center = MagicMock()
    v.center.x = x
    v.center.y = y
    v.size = diameter
    v.width = diameter
    v.drill = drill
    v.top_layer = top_layer
    v.bottom_layer = bottom_layer
    v.layer_from = top_layer
    v.layer_to = bottom_layer
    net = MagicMock()
    net.name = net_name
    v.net = net
    v.is_through = True
    return v


def _make_mock_zone(
    name: str,
    net_name: str,
    layers: List[int],
    priority: int,
    clearance: int,
    min_thickness: int,
    is_filled: bool,
) -> MagicMock:
    z = MagicMock()
    z.name = name
    z.priority = priority
    z.clearance = clearance
    z.min_thickness = min_thickness
    z.is_filled = is_filled
    net = MagicMock()
    net.name = net_name
    z.net = net
    # Zone.layers is an iterable
    z.layers = layers
    return z


def _make_mock_dimension(
    sx: int,
    sy: int,
    ex: int,
    ey: int,
    height: int,
) -> MagicMock:
    d = MagicMock()
    d.__class__.__name__ = "AlignedDimension"
    d.start.x = sx
    d.start.y = sy
    d.end.x = ex
    d.end.y = ey
    d.height = height
    d.extension_height = 5_000_000
    return d


def _make_mock_board_text(value: str, x: int, y: int, layer: int) -> MagicMock:
    t = MagicMock()
    t.value = value
    t.position.x = x
    t.position.y = y
    t.layer = layer
    t.visible = True
    t.mirrored = False
    attrs = MagicMock()
    attrs.font_name = "Arial"
    sz = MagicMock()
    sz.x = 1_000_000
    sz.y = 1_000_000
    attrs.size = sz
    attrs.bold = False
    attrs.italic = False
    attrs.angle = 0
    t.attributes = attrs

    # Not a BoardTextBox (no 'bottom_right' attribute)
    return t


def _make_mock_edge_shape(
    layer: int,
    min_x: int,
    min_y: int,
    max_x: int,
    max_y: int,
) -> MagicMock:
    s = MagicMock()
    s.layer = layer
    bbox = MagicMock()
    bbox.pos.x = min_x
    bbox.pos.y = min_y
    bbox.size.x = max_x - min_x
    bbox.size.y = max_y - min_y
    s.bounding_box.return_value = bbox
    return s


def _make_mock_stackup() -> MagicMock:
    st = MagicMock()
    l1 = MagicMock()
    l1.layer = 0
    l1.type = 0
    l1.thickness = 35_000  # 35 µm copper
    l1.material_name = "Copper"
    l1.enabled = True
    l1.user_name = "F.Cu"

    l2 = MagicMock()
    l2.layer = -1  # dielectric
    l2.type = 1
    l2.thickness = 1_600_000  # 1.6 mm core
    l2.material_name = "FR-4"
    l2.enabled = True
    l2.user_name = "Dielectric"

    l3 = MagicMock()
    l3.layer = 31
    l3.type = 0
    l3.thickness = 35_000
    l3.material_name = "Copper"
    l3.enabled = True
    l3.user_name = "B.Cu"

    st.layers = [l1, l2, l3]
    return st


def _make_mock_title_block() -> MagicMock:
    tb = MagicMock()
    tb.title = "Test Board"
    tb.company = "Test Corp"
    tb.revision = "1.0"
    tb.date = "2025-01-15"
    tb.comments = {0: "Comment 0", 1: "Comment 1"}
    return tb


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestBoardReaderConstruction:
    """BoardReader initialisation and import checks."""

    def test_init_requires_kicad_python(self):
        """BoardReader raises ImportError when kicad-python is not installed."""
        with patch("kicad_mcp_sea.board_reader.kipy", None):
            with pytest.raises(ImportError, match="kicad-python is not installed"):
                BoardReader()

    def test_init_defaults(self, mock_kipy):
        """BoardReader initialises without error with default args."""
        reader = BoardReader()
        assert reader._timeout_ms == 5000
        assert reader._headless is False
        assert reader._kicad is None
        assert reader._board is None

    def test_init_custom_params(self, mock_kipy):
        """BoardReader accepts custom connection parameters."""
        reader = BoardReader(
            socket_path="/tmp/kicad.sock",
            timeout_ms=10000,
            headless=True,
            kicad_cli_path="/opt/kicad/bin/kicad-cli",
        )
        assert reader._socket_path == "/tmp/kicad.sock"
        assert reader._timeout_ms == 10000
        assert reader._headless is True
        assert reader._kicad_cli_path == "/opt/kicad/bin/kicad-cli"


class TestIsKiCadRunning:
    """Tests for is_kicad_running()."""

    def test_returns_true_when_ping_succeeds(self, mock_kipy):
        """is_kicad_running returns True if ping() succeeds."""
        reader = BoardReader()
        # Initial call with no active connection
        assert reader.is_kicad_running() is True
        mock_kipy.KiCad.return_value.ping.assert_called_once()

    def test_returns_false_when_ping_fails(self, mock_kipy):
        """is_kicad_running returns False if ping() raises."""
        mock_kipy.KiCad.return_value.ping.side_effect = RuntimeError("IPC error")
        reader = BoardReader()
        assert reader.is_kicad_running() is False

    def test_reuses_existing_connection(self, mock_kipy):
        """When a connection is already open, ping() is called on it."""
        reader = BoardReader()
        reader._kicad = MagicMock()
        assert reader.is_kicad_running() is True
        # Only the initial import check should have called KiCad()
        # Verify our mock manually
        reader._kicad.ping.assert_called_once()

    def test_existing_connection_failure(self, mock_kipy):
        """When existing connection's ping fails, returns False."""
        reader = BoardReader()
        reader._kicad = MagicMock()
        reader._kicad.ping.side_effect = RuntimeError("lost connection")
        assert reader.is_kicad_running() is False


class TestReadBoard:
    """Tests for read_board()."""

    def test_read_board_success(self, mock_kipy, tmp_path):
        """read_board returns a complete metadata dict."""
        board_file = tmp_path / "test.kicad_pcb"
        board_file.write_text("(kicad_pcb (version 20231125))")

        reader = BoardReader()
        result = reader.read_board(str(board_file))

        assert result["file_name"] == "test.kicad_pcb"
        assert result["file_path"] == str(board_file.resolve())
        assert result["copper_layer_count"] == 4
        assert result["layer_count"] == 5
        assert result["component_count"] == 4
        assert result["net_count"] == 3
        assert result["track_count"] == 4
        assert result["via_count"] == 2
        assert result["zone_count"] == 1
        assert isinstance(result["drc_violations"], list)
        assert "dimensions" in result
        assert "stackup" in result
        assert "title_block" in result
        assert "board_bbox" in result

    def test_read_board_file_not_found(self, mock_kipy):
        """read_board raises FileNotFoundError for missing path."""
        reader = BoardReader()
        with pytest.raises(FileNotFoundError, match="not found"):
            reader.read_board("/nonexistent/path.kicad_pcb")

    def test_read_board_connection_error(self, mock_kipy, tmp_path):
        """read_board raises ConnectionError when KiCad unreachable."""
        board_file = tmp_path / "test.kicad_pcb"
        board_file.write_text("(kicad_pcb)")

        mock_kipy.KiCad.side_effect = RuntimeError("Connection refused")

        reader = BoardReader()
        with pytest.raises(ConnectionError, match="not reachable"):
            reader.read_board(str(board_file))

    def test_read_board_ping_failure(self, mock_kipy, tmp_path):
        """read_board raises ConnectionError when ping fails after connect."""
        board_file = tmp_path / "test.kicad_pcb"
        board_file.write_text("(kicad_pcb)")

        mock_kipy.KiCad.return_value.ping.side_effect = RuntimeError("no server")

        reader = BoardReader()
        with pytest.raises(ConnectionError, match="not reachable"):
            reader.read_board(str(board_file))


class TestGetBoardMetadata:
    """Tests for get_board_metadata()."""

    def test_layers_serialized_correctly(self, mock_kipy):
        """Layer list includes id, name, and copper flag."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = MagicMock()
        # Use BoardLayer enum values: F.Cu=3, B.Cu=34, Edge.Cuts=47
        reader._board.get_copper_layer_count.return_value = 4
        reader._board.get_enabled_layers.return_value = [3, 34, 47]

        meta = reader.get_board_metadata()
        layers = meta["layers"]
        assert len(layers) == 3
        assert layers[0]["id"] == 3
        assert layers[0]["name"] == "F.Cu"
        assert layers[0]["is_copper"] is True
        assert layers[1]["id"] == 34
        assert layers[1]["name"] == "B.Cu"
        assert layers[1]["is_copper"] is True
        assert layers[2]["id"] == 47
        assert layers[2]["name"] == "Edge.Cuts"
        assert layers[2]["is_copper"] is False

    def test_nets_serialized(self, mock_kipy):
        """Net list has name and code."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        names = [n["name"] for n in meta["nets"]]
        assert "GND" in names
        assert "+5V" in names
        assert "CLK" in names

    def test_footprints_serialized(self, mock_kipy):
        """Footprint list has reference, value, position, layer."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        fps = meta["footprints"]
        refs = [f["reference"] for f in fps]
        assert "U1" in refs
        assert "R1" in refs
        # Check library_id for U1
        u1 = next(f for f in fps if f["reference"] == "U1")
        assert u1["library_id"]["library"] == "my_lib"

    def test_tracks_serialized(self, mock_kipy):
        """Track list has start, end, layer, width, net."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        assert meta["track_count"] == 4
        # One of them should be an arc track
        types = set(t["type"] for t in meta["tracks"])
        assert "segment" in types
        assert "arc" in types

    def test_vias_serialized(self, mock_kipy):
        """Via list has position, diameter, drill, layers, net."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        assert meta["via_count"] == 2
        for v in meta["vias"]:
            assert "diameter_mm" in v
            assert "drill_mm" in v
            assert "net" in v
            assert v["start_layer_id"] == 3
            assert v["start_layer"] == "F.Cu"
            assert v["end_layer_id"] == 34
            assert v["end_layer"] == "B.Cu"

    def test_zones_serialized(self, mock_kipy):
        """Zone list has name, net, layers, priority, clearance."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        assert meta["zone_count"] == 1
        z = meta["zones"][0]
        assert z["name"] == "GND_POUR"
        assert z["net"] == "GND"
        assert len(z["layers"]) == 2

    def test_dimensions_serialized(self, mock_kipy):
        """Dimension list has start, end, height."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        assert len(meta["dimensions"]) == 1
        d = meta["dimensions"][0]
        assert d["type"] == "AlignedDimension"
        assert d["start"] is not None
        assert d["end"] is not None
        assert d["height_mm"] == 10.0  # 10_000_000 nm

    def test_text_serialized(self, mock_kipy):
        """Text list has value, position, layer, attributes."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        assert len(meta["text_items"]) == 1
        t = meta["text_items"][0]
        assert t["value"] == "REV 1.0"
        assert t["type"] == "text"
        assert t["text_attributes"]["font_name"] == "Arial"
        assert t["text_attributes"]["size_mm"]["x_mm"] == 1.0

    def test_stackup_serialized(self, mock_kipy):
        """Stackup layer list has thickness, material, name."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        stackup = meta["stackup"]
        assert len(stackup) == 3
        assert stackup[0]["material"] == "Copper"
        assert stackup[1]["material"] == "FR-4"
        assert stackup[1]["thickness_mm"] == 1.6

    def test_title_block_serialized(self, mock_kipy):
        """Title block has title, company, revision, date."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        tb = meta["title_block"]
        assert tb["title"] == "Test Board"
        assert tb["company"] == "Test Corp"
        assert tb["revision"] == "1.0"
        assert tb["date"] == "2025-01-15"
        assert "comments" in tb

    def test_board_bbox_computed(self, mock_kipy):
        """Board bounding box includes min/max/width/height in mm."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        bbox = meta["board_bbox"]
        assert bbox is not None
        assert bbox["width_mm"] == 100.0  # 100_000_000 nm
        assert bbox["height_mm"] == 80.0
        assert bbox["min_x_mm"] == 0.0
        assert bbox["min_y_mm"] == 0.0

    def test_design_rules_serialized(self, mock_kipy):
        """Design rules (KiCad 11+) are serialized when available."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = reader._kicad.get_board()
        meta = reader.get_board_metadata()
        dr = meta["design_rules"]
        assert dr["min_clearance"] == 0.2
        assert dr["min_track_width"] == 0.15
        assert dr["min_via_diameter"] == 0.45
        assert dr["min_hole_diameter"] == 0.25

    def test_graceful_on_api_failure(self, mock_kipy):
        """Individual API failures are caught and don't crash the reader."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = MagicMock()
        reader._board.get_footprints.side_effect = RuntimeError("IPC fail")
        reader._board.get_tracks.side_effect = RuntimeError("IPC fail")
        reader._board.get_zones.side_effect = RuntimeError("IPC fail")

        meta = reader.get_board_metadata()
        assert meta["component_count"] == 0
        assert meta["track_count"] == 0
        assert meta["zone_count"] == 0


class TestDRCViolations:
    """Tests for DRC violation detection."""

    def test_empty_when_gui_mode(self, mock_kipy):
        """get_drc_violations returns [] in GUI mode (no kicad-cli)."""
        reader = BoardReader(headless=False)
        reader._connected_file = "/fake/path.kicad_pcb"
        violations = reader.get_drc_violations()
        assert violations == []

    def test_parses_kicad_cli_json(self, mock_kipy):
        """_parse_drc_json handles kicad-cli JSON output."""
        drc_output = json.dumps(
            {
                "violations": [
                    {
                        "type": "clearance",
                        "severity": "error",
                        "position": {"x": 10.0, "y": 20.0},
                        "layer": "F.Cu",
                        "message": "Clearance violation: 0.15mm < 0.20mm",
                    },
                    {
                        "type": "annular_width",
                        "severity": "warning",
                        "position": {"x": 30.0, "y": 40.0},
                        "layer": "B.Cu",
                        "message": "Annular width too small",
                    },
                ]
            }
        )
        reader = BoardReader()
        violations = reader._parse_drc_json(drc_output)
        assert len(violations) == 2
        assert violations[0]["type"] == "clearance"
        assert violations[0]["severity"] == "error"
        assert violations[0]["position"]["x_mm"] == 10.0
        assert violations[0]["layer"] == "F.Cu"
        assert violations[1]["severity"] == "warning"

    def test_parse_invalid_json(self, mock_kipy):
        """_parse_drc_json returns [] on invalid JSON."""
        reader = BoardReader()
        assert reader._parse_drc_json("not-json") == []

    def test_parse_empty_json(self, mock_kipy):
        """_parse_drc_json returns [] on empty violations array."""
        reader = BoardReader()
        assert reader._parse_drc_json("[]") == []

    def test_parse_flat_array(self, mock_kipy):
        """_parse_drc_json handles JSON root array format."""
        drc_output = json.dumps(
            [
                {
                    "rule": "silk_to_copper",
                    "level": "error",
                    "pos": {"x": 5.0, "y": 6.0},
                    "layer": "F.Silkscreen",
                    "msg": "Silk to copper too close",
                }
            ]
        )
        reader = BoardReader()
        violations = reader._parse_drc_json(drc_output)
        assert len(violations) == 1
        assert violations[0]["type"] == "silk_to_copper"

    def test_run_kicad_cli_drc_file_not_found(self, mock_kipy):
        """_run_kicad_cli_drc returns [] when kicad-cli not found."""
        reader = BoardReader(headless=True, kicad_cli_path="/nonexistent/kicad-cli")
        result = reader._run_kicad_cli_drc("/fake/board.kicad_pcb")
        assert result == []


class TestClose:
    """Tests for close()."""

    def test_close_cleans_up_connection(self, mock_kipy):
        """close() calls close on the KiCad client and clears references."""
        reader = BoardReader()
        mock_kicad = MagicMock()
        reader._kicad = mock_kicad
        reader._board = MagicMock()
        reader.close()
        mock_kicad.close.assert_called_once()
        assert reader._kicad is None
        assert reader._board is None

    def test_close_no_connection(self, mock_kipy):
        """close() does nothing when there is no active connection."""
        reader = BoardReader()
        reader.close()  # should not raise


class TestContextManager:
    """Tests for context manager support."""

    def test_context_manager_closes(self, mock_kipy, tmp_path):
        """Using 'with BoardReader()' closes the connection on exit."""
        board_file = tmp_path / "test.kicad_pcb"
        board_file.write_text("(kicad_pcb)")

        with BoardReader() as reader:
            result = reader.read_board(str(board_file))
            assert result["file_name"] == "test.kicad_pcb"
            # During 'with', connection is alive
            assert reader._kicad is not None

        # After exit, connection is closed
        assert reader._kicad is None

    def test_context_manager_handles_exception(self, mock_kipy):
        """Context manager exits cleanly even if an exception occurs."""
        reader = BoardReader()
        mock_kicad = MagicMock()
        reader._kicad = mock_kicad
        try:
            with reader:
                raise ValueError("test error")
        except ValueError:
            pass
        mock_kicad.close.assert_called_once()
        assert reader._kicad is None


class TestSerializers:
    """Direct serializer unit tests (no board connection needed)."""

    def test_serialize_layers(self):
        """_serialize_layers produces correct output for mixed layers.

        Layer IDs from BoardLayer enum: F.Cu=3, B.Cu=34, Edge.Cuts=47.
        """
        result = BoardReader._serialize_layers([3, 34, 47])
        assert result[0] == {"id": 3, "name": "F.Cu", "is_copper": True}
        assert result[1] == {"id": 34, "name": "B.Cu", "is_copper": True}
        assert result[2] == {"id": 47, "name": "Edge.Cuts", "is_copper": False}

    def test_serialize_empty_layers(self):
        """_serialize_layers returns [] for empty input."""
        assert BoardReader._serialize_layers([]) == []

    def test_serialize_nets(self):
        """_serialize_nets converts Net objects to dicts."""
        net1 = _make_mock_net("GND")
        net2 = _make_mock_net("+5V")
        result = BoardReader._serialize_nets([net1, net2])
        assert result[0]["name"] == "GND"
        assert result[1]["name"] == "+5V"

    def test_serialize_empty_nets(self):
        """_serialize_nets returns [] for empty input."""
        assert BoardReader._serialize_nets([]) == []

    def test_serialize_footprint_without_library_id(self):
        """_serialize_footprints handles missing library_id gracefully."""
        fp = _make_mock_footprint("J1", "Connector")
        fp.library_id = None
        result = BoardReader._serialize_footprints([fp])
        assert result[0]["library_id"] is None
        assert result[0]["reference"] == "J1"

    def test_serialize_track_without_net(self):
        """_serialize_tracks handles tracks with no net."""
        t = _make_mock_track(0, 0, 100, 0, 0, 250_000, "")
        t.net = MagicMock()
        t.net.name = ""
        result = BoardReader._serialize_tracks([t])
        assert result[0]["net"] == ""

    def test_serialize_via_without_position(self):
        """_serialize_vias handles vias with no position."""
        v = _make_mock_via(0, 0, 600_000, 300_000, 0, 31, "GND")
        v.position = None
        v.center = None
        result = BoardReader._serialize_vias([v])
        assert result[0]["position"] is None

    def test_serialize_empty_for_all_types(self):
        """All serializers return [] for empty input."""
        assert BoardReader._serialize_footprints([]) == []
        assert BoardReader._serialize_tracks([]) == []
        assert BoardReader._serialize_vias([]) == []
        assert BoardReader._serialize_zones([]) == []
        assert BoardReader._serialize_dimensions([]) == []
        assert BoardReader._serialize_text([]) == []


class TestEdgeCases:
    """Edge cases and defensive coding."""

    def test_get_board_bounding_box_no_edge_shapes(self, mock_kipy):
        """_get_board_bounding_box returns None when no Edge.Cuts shapes."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = MagicMock()
        reader._board.get_shapes.return_value = []  # no shapes at all

        meta = reader.get_board_metadata()
        assert meta["board_bbox"] is None

    def test_get_board_bounding_box_non_edge_shapes(self, mock_kipy):
        """_get_board_bounding_box ignores non-Edge.Cuts shapes."""
        reader = BoardReader()
        reader._connect(str(tempfile.mkdtemp()))
        reader._board = MagicMock()

        # Shape on F.Cu (not Edge.Cuts)
        shape = MagicMock()
        shape.layer = 0  # F.Cu
        shape.bounding_box.return_value = MagicMock()
        reader._board.get_shapes.return_value = [shape]

        meta = reader.get_board_metadata()
        assert meta["board_bbox"] is None

    def test_repeated_read_board_caches_connection(self, mock_kipy, tmp_path):
        """Calling read_board twice reuses the existing KiCad connection."""
        board_file = tmp_path / "test.kicad_pcb"
        board_file.write_text("(kicad_pcb)")

        reader = BoardReader()
        reader.read_board(str(board_file))
        # Record the kicad object
        first_kicad = reader._kicad
        reader.read_board(str(board_file))
        # The same KiCad instance should be reused
        assert reader._kicad is first_kicad

    def test_connection_error_custom_message(self, mock_kipy):
        """ConnectionError includes helpful message about KiCad setup."""
        from kicad_mcp_sea.board_reader import KiCadConnectionError as KipyConnErr

        mock_kipy.KiCad.side_effect = KipyConnErr("socket not found")

        with tempfile.NamedTemporaryFile(
            suffix=".kicad_pcb", delete=False, mode="w"
        ) as f:
            f.write("(kicad_pcb)")
            path = f.name

        reader = BoardReader()
        with pytest.raises(ConnectionError, match="API Server"):
            reader.read_board(path)

        Path(path).unlink(missing_ok=True)


class TestDRCCLI:
    """Tests for kicad-cli DRC subprocess integration."""

    def test_run_kicad_cli_drc_success(self, mock_kipy):
        """_run_kicad_cli_drc parses successful DRC output."""
        drc_json = json.dumps(
            {
                "violations": [
                    {
                        "type": "clearance",
                        "severity": "error",
                        "position": {"x": 1.0, "y": 2.0},
                        "layer": "F.Cu",
                        "message": "test violation",
                    }
                ]
            }
        )

        with patch("subprocess.run") as mock_run:
            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = drc_json
            proc.stderr = ""
            mock_run.return_value = proc

            reader = BoardReader(headless=True, kicad_cli_path="/usr/bin/kicad-cli")
            result = reader._run_kicad_cli_drc("/board.kicad_pcb")

        assert len(result) == 1
        assert result[0]["type"] == "clearance"
        assert result[0]["severity"] == "error"

    def test_run_kicad_cli_drc_nonzero_exit(self, mock_kipy):
        """_run_kicad_cli_drc returns [] when kicad-cli exits with error."""
        with patch("subprocess.run") as mock_run:
            proc = MagicMock()
            proc.returncode = 1
            proc.stdout = ""
            proc.stderr = "Error parsing board"
            mock_run.return_value = proc

            reader = BoardReader(headless=True)
            result = reader._run_kicad_cli_drc("/board.kicad_pcb")

        assert result == []

    def test_run_kicad_cli_drc_timeout(self, mock_kipy):
        """_run_kicad_cli_drc handles subprocess timeout."""
        with patch("subprocess.run") as mock_run:
            import subprocess

            mock_run.side_effect = subprocess.TimeoutExpired(
                cmd="kicad-cli", timeout=120
            )

            reader = BoardReader(headless=True)
            result = reader._run_kicad_cli_drc("/board.kicad_pcb")

        assert result == []

    def test_run_kicad_cli_drc_json_error(self, mock_kipy):
        """_run_kicad_cli_drc handles non-JSON output."""
        with patch("subprocess.run") as mock_run:
            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = "not valid json"
            proc.stderr = ""
            mock_run.return_value = proc

            reader = BoardReader(headless=True)
            result = reader._run_kicad_cli_drc("/board.kicad_pcb")

        assert result == []

    def test_get_drc_violations_headless_cli(self, mock_kipy):
        """get_drc_violations runs kicad-cli in headless mode with connected_file."""
        drc_json = json.dumps(
            {
                "violations": [
                    {
                        "type": "min_width",
                        "severity": "error",
                        "position": {"x": 5.0, "y": 10.0},
                        "layer": "B.Cu",
                        "message": "Track width too small",
                    }
                ]
            }
        )

        with patch("subprocess.run") as mock_run:
            proc = MagicMock()
            proc.returncode = 0
            proc.stdout = drc_json
            proc.stderr = ""
            mock_run.return_value = proc

            reader = BoardReader(headless=True)
            reader._connected_file = "/tmp/test.kicad_pcb"
            violations = reader.get_drc_violations()

        assert len(violations) == 1
        assert violations[0]["type"] == "min_width"
