"""KiCad IPC API Board Reader — read-only board introspection via kicad-python.

BoardReader uses the official KiCad IPC API (kicad-python / ``kipy``, MIT license)
to read PCB board data from a running KiCad instance or headless kicad-cli
API server. All IPC calls are read-only; no board modifications are performed.

KiCad IPC Setup
===============
**GUI mode (Mac & Linux):**
    1. Install KiCad 9.0+ and enable the API server::
          Preferences → Plugins → API Server
    2. Launch KiCad and open a board file.
    3. Create a ``BoardReader()`` (default parameters auto-detect the socket).

**Headless mode (Linux CI / Xvfb):**
    ``BoardReader(headless=True, kicad_cli_path="/usr/bin/kicad-cli")``
    kicad-python will auto-start ``kicad-cli api-server`` in the background.

    For machines without a display, wrap in Xvfb::

        Xvfb :99 &
        DISPLAY=:99 BoardReader(headless=True, ...)

**KiCad 11 (Feb 2027) adds native headless ``kicad-cli api-server``** with no
display dependency. kicad-python 0.7+ supports this natively.

All methods return JSON-serializable Python dicts/lists.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

try:
    import kipy
    from kipy.board_types import (
        BoardShape,
        BoardText,
        BoardTextBox,
        FootprintInstance,
        Track,
        ArcTrack,
        Via,
        Zone,
    )
    from kipy.common_types import Vector2
    from kipy.errors import ConnectionError as KiCadConnectionError
    from kipy.util.units import to_mm
    from kipy.util.board_layer import canonical_name as layer_canonical_name
    from kipy.util.board_layer import is_copper_layer
    from kipy.util.board_layer import layer_from_canonical_name
except ImportError:  # pragma: no cover
    kipy = None
    KiCadConnectionError = ConnectionError
    BoardShape = object
    BoardText = object
    BoardTextBox = object
    FootprintInstance = object
    Track = object
    ArcTrack = object
    Via = object
    Zone = object
    Vector2 = object

    def to_mm(x: int) -> float:  # type: ignore[misc]
        return x / 1_000_000.0

    def layer_canonical_name(layer: int) -> str:  # type: ignore[misc]
        return f"Layer-{layer}"

    def is_copper_layer(layer: int) -> bool:  # type: ignore[misc]
        return 3 <= layer <= 34

    def layer_from_canonical_name(name: str) -> int:  # type: ignore[misc]
        return 47  # Edge.Cuts fallback


# Edge.Cuts canonical layer ID in KiCad's layer numbering
try:
    _EDGE_CUTS_LAYER = layer_from_canonical_name("Edge.Cuts")
except Exception:
    _EDGE_CUTS_LAYER = 47  # KiCad 9.x+ stable value


class BoardReader:
    """Read-only KiCad PCB board reader via the KiCad IPC API.

    Connects to a running KiCad instance (GUI mode) or starts a headless
    ``kicad-cli api-server`` (headless mode) using ``kicad-python``.

    Parameters
    ----------
    socket_path:
        Path to the Unix domain socket for KiCad IPC. Leave as ``None`` to
        auto-detect from the ``KICAD_API_SOCKET`` environment variable or the
        default platform-dependent location.
    client_name:
        Unique client identifier sent to the KiCad API server. A random name is
        generated if not provided.
    timeout_ms:
        Maximum time (milliseconds) to wait for KiCad API responses.
    headless:
        If ``True``, start a headless ``kicad-cli api-server`` instead of
        connecting to a running KiCad GUI.
    kicad_cli_path:
        Path to the ``kicad-cli`` binary (required in headless mode if the
        binary is not on ``$PATH``).
    kicad_token:
        Authentication token for the KiCad API connection.

    Raises
    ------
    ImportError
        If ``kicad-python`` is not installed.
    """

    def __init__(
        self,
        socket_path: Optional[str] = None,
        client_name: Optional[str] = None,
        timeout_ms: int = 5000,
        headless: bool = False,
        kicad_cli_path: Optional[str] = None,
        kicad_token: Optional[str] = None,
    ) -> None:
        if kipy is None:
            raise ImportError(
                "kicad-python is not installed. "
                "Install it with: pip install kicad-python"
            )

        self._socket_path = socket_path
        self._client_name = client_name
        self._timeout_ms = timeout_ms
        self._headless = headless
        self._kicad_cli_path = kicad_cli_path
        self._kicad_token = kicad_token

        self._kicad: Optional[kipy.KiCad] = None
        self._board: Optional[kipy.board.Board] = None
        self._connected_file: Optional[str] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def is_kicad_running(self) -> bool:
        """Check whether the KiCad IPC API server is accessible.

        Attempts a ``ping()`` to the current or a temporary connection.
        Returns ``True`` if the server responds, ``False`` otherwise.
        """
        try:
            if self._kicad is not None:
                self._kicad.ping()
                return True
            # Quick disposable connection test
            tmp = kipy.KiCad(
                socket_path=self._socket_path,
                timeout_ms=min(self._timeout_ms, 2000),
                headless=False,
            )
            tmp.ping()
            tmp.close()
            return True
        except Exception:
            return False

    def read_board(self, path: str) -> Dict[str, Any]:
        """Read a ``.kicad_pcb`` file and return full board metadata.

        This is the main entry point.  It connects to KiCad, opens (or
        locates) the board, reads all available IPC properties, runs DRC
        analysis, and returns the result as a JSON-serialisable dictionary.

        Parameters
        ----------
        path:
            Absolute or relative path to the ``.kicad_pcb`` board file.

        Returns
        -------
        dict
            Keys include ``dimensions``, ``layers``, ``component_count``,
            ``net_count``, ``track_count``, ``via_count``, ``zone_count``,
            ``drc_violations``, ``stackup``, ``title_block``, and more.

        Raises
        ------
        ConnectionError
            When KiCad is not reachable via the IPC API.
        FileNotFoundError
            When the board file does not exist on disk.
        RuntimeError
            On unexpected IPC errors.
        """
        board_path = Path(path)
        if not board_path.exists():
            raise FileNotFoundError(f"Board file not found: {board_path}")

        try:
            self._connect(file_path=str(board_path))
            self._ensure_board()
            self._connected_file = str(board_path.resolve())

            metadata = self.get_board_metadata()
            drc = self.get_drc_violations()

            return {
                **metadata,
                "drc_violations": drc,
                "file_path": self._connected_file,
                "file_name": board_path.name,
            }
        except KiCadConnectionError as exc:
            raise ConnectionError(
                "KiCad IPC API not reachable. Ensure KiCad is running with "
                "the API server enabled (Preferences > Plugins > API Server), "
                "or use headless=True with a valid kicad-cli path."
            ) from exc
        except Exception as exc:
            raise RuntimeError(f"Failed to read board via IPC: {exc}") from exc

    def get_board_metadata(self) -> Dict[str, Any]:
        """Return metadata for the currently open board.

        Uses the KiCad IPC API to read every available property of the board.
        All distance values are returned in **millimetres** for readability.

        Returns
        -------
        dict
            Structured metadata with counts, layer info, net list, footprints,
            tracks, vias, zones, dimensions, text, stackup, title block and
            board bounding box.
        """
        self._ensure_board()
        board = self._board
        result: Dict[str, Any] = {}

        # -- Layers -----------------------------------------------------------
        try:
            copper_count = board.get_copper_layer_count()
            enabled = board.get_enabled_layers()
            result["copper_layer_count"] = copper_count
            result["layer_count"] = len(enabled)
            result["layers"] = self._serialize_layers(enabled)
        except Exception as exc:
            logger.warning("Failed to read layer info: %s", exc)
            result["copper_layer_count"] = 0
            result["layer_count"] = 0
            result["layers"] = []

        # -- Nets -------------------------------------------------------------
        try:
            nets = board.get_nets()
            result["nets"] = self._serialize_nets(nets)
            result["net_count"] = len(nets)
        except Exception as exc:
            logger.warning("Failed to read nets: %s", exc)
            result["nets"] = []
            result["net_count"] = 0

        # -- Footprints (components) ------------------------------------------
        try:
            footprints = board.get_footprints()
            result["footprints"] = self._serialize_footprints(footprints)
            result["component_count"] = len(footprints)
        except Exception as exc:
            logger.warning("Failed to read footprints: %s", exc)
            result["footprints"] = []
            result["component_count"] = 0

        # -- Tracks -----------------------------------------------------------
        try:
            tracks = board.get_tracks()
            result["tracks"] = self._serialize_tracks(tracks)
            result["track_count"] = len(tracks)
        except Exception as exc:
            logger.warning("Failed to read tracks: %s", exc)
            result["tracks"] = []
            result["track_count"] = 0

        # -- Vias -------------------------------------------------------------
        try:
            vias = board.get_vias()
            result["vias"] = self._serialize_vias(vias)
            result["via_count"] = len(vias)
        except Exception as exc:
            logger.warning("Failed to read vias: %s", exc)
            result["vias"] = []
            result["via_count"] = 0

        # -- Zones ------------------------------------------------------------
        try:
            zones = board.get_zones()
            result["zones"] = self._serialize_zones(zones)
            result["zone_count"] = len(zones)
        except Exception as exc:
            logger.warning("Failed to read zones: %s", exc)
            result["zones"] = []
            result["zone_count"] = 0

        # -- Dimensions -------------------------------------------------------
        try:
            dimensions = board.get_dimensions()
            result["dimensions"] = self._serialize_dimensions(dimensions)
        except Exception as exc:
            logger.warning("Failed to read dimensions: %s", exc)
            result["dimensions"] = []

        # -- Text objects -----------------------------------------------------
        try:
            text_items = board.get_text()
            result["text_items"] = self._serialize_text(text_items)
        except Exception as exc:
            logger.warning("Failed to read text: %s", exc)
            result["text_items"] = []

        # -- Board stackup ----------------------------------------------------
        try:
            stackup = board.get_stackup()
            result["stackup"] = self._serialize_stackup(stackup)
        except Exception as exc:
            logger.warning("Failed to read stackup: %s", exc)
            result["stackup"] = []

        # -- Title block ------------------------------------------------------
        try:
            tb = board.get_title_block_info()
            result["title_block"] = self._serialize_title_block(tb)
        except Exception as exc:
            logger.warning("Failed to read title block: %s", exc)
            result["title_block"] = {}

        # -- Board bounding box -----------------------------------------------
        try:
            bbox = self._get_board_bounding_box()
            result["board_bbox"] = bbox
        except Exception as exc:
            logger.warning("Failed to compute board bounding box: %s", exc)
            result["board_bbox"] = None

        # -- Design rules (KiCad 11+) ----------------------------------------
        try:
            dr = board.get_design_rules()
            result["design_rules"] = self._serialize_design_rules(dr)
        except Exception:
            result["design_rules"] = {}

        # -- Shape count (graphic shapes) ------------------------------------
        try:
            shapes = board.get_shapes()
            result["shape_count"] = len(shapes)
        except Exception:
            result["shape_count"] = 0

        return result

    def get_drc_violations(self) -> List[Dict[str, Any]]:
        """Return DRC violations for the board.

        The KiCad IPC API does **not** currently expose DRC markers directly.
        This method uses two strategies:

        1. **Headless mode** — runs ``kicad-cli drc <board>`` and parses the
           structured JSON output.
        2. **GUI mode** — reads design rule settings only (no violations); the
           list will be empty.

        When ``kicad-cli`` is unavailable or the board path is unknown, an
        empty list is returned.

        Returns
        -------
        list[dict]
            Each violation has keys: ``type``, ``severity``,
            ``position`` (``{"x_mm", "y_mm"}``), ``layer``, ``message``.
        """
        violations: List[Dict[str, Any]] = []

        # Try to run kicad-cli drc in headless mode
        if self._headless and self._connected_file:
            try:
                result = self._run_kicad_cli_drc(self._connected_file)
                if result:
                    return result
            except Exception as exc:
                logger.debug("kicad-cli DRC failed: %s", exc)

        # Fallback: design-rule context (no violation markers)
        # If KiCad 11+ is available, the design_rules give tolerances but
        # not violation locations.
        return violations

    def close(self) -> None:
        """Close the KiCad IPC connection and release resources."""
        if self._kicad is not None:
            try:
                self._kicad.close()
            except Exception as exc:
                logger.debug("Error closing KiCad connection: %s", exc)
            self._kicad = None
            self._board = None

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------

    def _connect(self, file_path: Optional[str] = None) -> None:
        """Establish (or reuse) a connection to the KiCad API server."""
        if self._kicad is not None:
            return

        try:
            self._kicad = kipy.KiCad(
                socket_path=self._socket_path,
                client_name=self._client_name,
                timeout_ms=self._timeout_ms,
                headless=self._headless,
                kicad_cli_path=self._kicad_cli_path,
                kicad_token=self._kicad_token,
                file_path=file_path,
            )
        except Exception as exc:
            self._kicad = None
            raise KiCadConnectionError(
                f"Failed to create KiCad connection: {exc}"
            ) from exc

        # Verify the connection is alive
        try:
            self._kicad.ping()
        except Exception as exc:
            self._kicad.close()
            self._kicad = None
            raise KiCadConnectionError(f"KiCad did not respond to ping: {exc}") from exc

    def _ensure_board(self) -> None:
        """Ensure we hold a reference to the open board."""
        if self._board is not None:
            return
        if self._kicad is None:
            raise RuntimeError("Not connected to KiCad. Call read_board() first.")
        self._board = self._kicad.get_board()
        if self._board is None:
            raise RuntimeError(
                "No board is open in KiCad. Open a .kicad_pcb file first."
            )

    # ------------------------------------------------------------------
    # Board bounding box from Edge.Cuts shapes
    # ------------------------------------------------------------------

    def _get_board_bounding_box(self) -> Optional[Dict[str, float]]:
        """Compute board outline bounding box from Edge.Cuts shapes.

        Returns ``min_x_mm``, ``min_y_mm``, ``max_x_mm``, ``max_y_mm``,
        ``width_mm``, ``height_mm``, or ``None`` if no edge-cuts shapes exist.
        """
        shapes = self._board.get_shapes()
        edge_shapes = [s for s in shapes if s.layer == _EDGE_CUTS_LAYER]
        if not edge_shapes:
            return None

        min_x = float("inf")
        min_y = float("inf")
        max_x = float("-inf")
        max_y = float("-inf")

        for shape in edge_shapes:
            try:
                bbox = shape.bounding_box()
                if bbox is None:
                    continue
                # Box2: pos is the min corner, size is width/height
                # Use individual fields from the protobuf wrapper
                p = bbox.pos
                s = bbox.size
                bx1 = p.x
                by1 = p.y
                bx2 = p.x + s.x
                by2 = p.y + s.y
                min_x = min(min_x, bx1)
                min_y = min(min_y, by1)
                max_x = max(max_x, bx2)
                max_y = max(max_y, by2)
            except Exception:
                continue

        if min_x == float("inf"):
            return None

        w_nm = max_x - min_x
        h_nm = max_y - min_y

        return {
            "min_x_mm": to_mm(min_x),
            "min_y_mm": to_mm(min_y),
            "max_x_mm": to_mm(max_x),
            "max_y_mm": to_mm(max_y),
            "width_mm": to_mm(w_nm),
            "height_mm": to_mm(h_nm),
        }

    # ------------------------------------------------------------------
    # kicad-cli DRC runner
    # ------------------------------------------------------------------

    def _run_kicad_cli_drc(self, board_path: str) -> List[Dict[str, Any]]:
        """Run ``kicad-cli drc`` and parse JSON output.

        Returns structured DRC violations or an empty list on failure.
        """
        cli = self._kicad_cli_path or "kicad-cli"
        try:
            proc = subprocess.run(
                [cli, "drc", board_path, "--format", "json"],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0:
                logger.warning(
                    "kicad-cli drc exit code %d: %s", proc.returncode, proc.stderr
                )
                return []
            return self._parse_drc_json(proc.stdout)
        except FileNotFoundError:
            logger.warning("kicad-cli not found at %s", cli)
            return []
        except subprocess.TimeoutExpired:
            logger.warning("kicad-cli drc timed out for %s", board_path)
            return []
        except Exception as exc:
            logger.warning("kicad-cli drc error: %s", exc)
            return []

    def _parse_drc_json(self, raw: str) -> List[Dict[str, Any]]:
        """Parse kicad-cli DRC JSON output into structured violation dicts.

        The JSON schema varies by KiCad version but typically contains a
        ``violations`` array.  This parser handles both the array-of-objects
        and the nested ``severity_summary`` / ``violations`` formats.
        """
        import json

        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []

        violations: List[Dict[str, Any]] = []

        # Try direct violations array
        raw_violations = data if isinstance(data, list) else data.get("violations", [])

        for v in raw_violations:
            if not isinstance(v, dict):
                continue
            pos = v.get("position", v.get("pos", {})) or {}
            violations.append(
                {
                    "type": v.get("type", v.get("rule", "unknown")),
                    "severity": v.get("severity", v.get("level", "error")),
                    "position": {
                        "x_mm": pos.get("x", 0),
                        "y_mm": pos.get("y", 0),
                    },
                    "layer": v.get("layer", ""),
                    "message": v.get("message", v.get("msg", "")),
                    "violating_items": v.get("items", v.get("violating_items", [])),
                }
            )

        return violations

    # ------------------------------------------------------------------
    # Serializers — convert IPC objects to plain JSON dicts
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_layers(enabled_layers: Sequence[int]) -> List[Dict[str, Any]]:
        """Convert layer IDs to readable dicts with name + copper flag."""
        return [
            {
                "id": layer_id,
                "name": layer_canonical_name(layer_id),
                "is_copper": is_copper_layer(layer_id),
            }
            for layer_id in enabled_layers
        ]

    @staticmethod
    def _serialize_nets(nets: Sequence) -> List[Dict[str, Any]]:
        """Convert Net objects to plain dicts."""
        result = []
        for net in nets:
            try:
                result.append(
                    {
                        "name": str(net.name or ""),
                        "code": int(net.code)
                        if hasattr(net, "code") and net.code
                        else 0,
                    }
                )
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_footprints(
        footprints: Sequence,
    ) -> List[Dict[str, Any]]:
        """Convert FootprintInstance objects to plain dicts."""
        result = []
        for fp in footprints:
            try:
                pos = getattr(fp, "position", None)
                pos_mm = (
                    {"x_mm": to_mm(pos.x), "y_mm": to_mm(pos.y)}
                    if pos is not None
                    else None
                )
                lib_id = getattr(fp, "library_id", None)
                lib_info = (
                    {
                        "library": str(lib_id.library)
                        if hasattr(lib_id, "library")
                        else "",
                        "name": str(lib_id.name) if hasattr(lib_id, "name") else "",
                    }
                    if lib_id is not None
                    else None
                )

                pads = getattr(fp, "pads", None)
                pad_count = len(pads) if pads is not None else 0

                result.append(
                    {
                        "reference": str(getattr(fp, "reference", "")),
                        "value": str(getattr(fp, "value", "")),
                        "position": pos_mm,
                        "layer": layer_canonical_name(getattr(fp, "layer", 0)),
                        "layer_id": getattr(fp, "layer", 0),
                        "library_id": lib_info,
                        "pad_count": pad_count,
                        "locked": bool(getattr(fp, "locked", False)),
                    }
                )
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_tracks(tracks: Sequence) -> List[Dict[str, Any]]:
        """Convert Track / ArcTrack objects to plain dicts."""
        result = []
        for t in tracks:
            try:
                start = getattr(t, "start", None)
                end = getattr(t, "end", None)
                net = getattr(t, "net", None)

                entry: Dict[str, Any] = {
                    "type": "arc" if isinstance(t, ArcTrack) else "segment",
                    "layer": layer_canonical_name(getattr(t, "layer", 0)),
                    "layer_id": getattr(t, "layer", 0),
                    "width_mm": to_mm(getattr(t, "width", 0)),
                    "net": str(net.name)
                    if net is not None and hasattr(net, "name")
                    else "",
                    "locked": bool(getattr(t, "locked", False)),
                    "start": (
                        {"x_mm": to_mm(start.x), "y_mm": to_mm(start.y)}
                        if start is not None
                        else None
                    ),
                    "end": (
                        {"x_mm": to_mm(end.x), "y_mm": to_mm(end.y)}
                        if end is not None
                        else None
                    ),
                }

                if isinstance(t, ArcTrack):
                    mid = getattr(t, "mid", None)
                    entry["mid"] = (
                        {"x_mm": to_mm(mid.x), "y_mm": to_mm(mid.y)}
                        if mid is not None
                        else None
                    )
                    try:
                        entry["length_mm"] = to_mm(t.length())
                    except Exception:
                        pass

                result.append(entry)
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_vias(vias: Sequence) -> List[Dict[str, Any]]:
        """Convert Via objects to plain dicts."""
        result = []
        for v in vias:
            try:
                pos = getattr(v, "position", getattr(v, "center", None))
                net = getattr(v, "net", None)

                start_layer = getattr(v, "top_layer", getattr(v, "layer_from", None))
                end_layer = getattr(v, "bottom_layer", getattr(v, "layer_to", None))
                # `size` on the kicad-python Via corresponds to pad diameter
                diameter = getattr(v, "size", getattr(v, "width", 0))
                drill = getattr(v, "drill", 0)

                result.append(
                    {
                        "position": (
                            {"x_mm": to_mm(pos.x), "y_mm": to_mm(pos.y)}
                            if pos is not None
                            else None
                        ),
                        "diameter_mm": to_mm(diameter),
                        "drill_mm": to_mm(drill),
                        "start_layer": layer_canonical_name(start_layer)
                        if start_layer is not None
                        else "",
                        "start_layer_id": start_layer
                        if start_layer is not None
                        else -1,
                        "end_layer": layer_canonical_name(end_layer)
                        if end_layer is not None
                        else "",
                        "end_layer_id": end_layer if end_layer is not None else -1,
                        "net": str(net.name)
                        if net is not None and hasattr(net, "name")
                        else "",
                        "is_through": bool(getattr(v, "is_through", True)),
                    }
                )
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_zones(zones: Sequence) -> List[Dict[str, Any]]:
        """Convert Zone objects to plain dicts."""
        result = []
        for z in zones:
            try:
                net = getattr(z, "net", None)
                layers_attr = getattr(z, "layers", None)

                layer_ids: List[int] = []
                try:
                    layer_ids = list(layers_attr) if layers_attr is not None else []
                except Exception:
                    layer_ids = []

                result.append(
                    {
                        "name": str(getattr(z, "name", "")),
                        "net": str(net.name)
                        if net is not None and hasattr(net, "name")
                        else "",
                        "layers": [layer_canonical_name(lid) for lid in layer_ids],
                        "layer_ids": layer_ids,
                        "priority": int(getattr(z, "priority", 0)),
                        "clearance_mm": to_mm(getattr(z, "clearance", 0)),
                        "min_thickness_mm": to_mm(getattr(z, "min_thickness", 0)),
                        "is_filled": bool(getattr(z, "is_filled", False)),
                    }
                )
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_dimensions(
        dimensions: Sequence,
    ) -> List[Dict[str, Any]]:
        """Convert Dimension objects to plain dicts."""
        result = []
        for d in dimensions:
            try:
                start = getattr(d, "start", None)
                end = getattr(d, "end", None)
                height = getattr(d, "height", 0)
                ext_height = getattr(d, "extension_height", 0)

                result.append(
                    {
                        "type": d.__class__.__name__,
                        "start": (
                            {"x_mm": to_mm(start.x), "y_mm": to_mm(start.y)}
                            if start is not None
                            else None
                        ),
                        "end": (
                            {"x_mm": to_mm(end.x), "y_mm": to_mm(end.y)}
                            if end is not None
                            else None
                        ),
                        "height_mm": to_mm(height),
                        "extension_height_mm": to_mm(ext_height),
                    }
                )
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_text(
        text_items: Sequence,
    ) -> List[Dict[str, Any]]:
        """Convert BoardText / BoardTextBox objects to plain dicts."""
        from kipy.board_types import BoardTextBox  # noqa: F811

        result = []
        for item in text_items:
            try:
                pos = getattr(item, "position", None)
                attrs = getattr(item, "attributes", None)

                text_val = str(getattr(item, "value", ""))
                is_textbox = isinstance(item, BoardTextBox)

                entry: Dict[str, Any] = {
                    "type": "textbox" if is_textbox else "text",
                    "value": text_val,
                    "layer": layer_canonical_name(getattr(item, "layer", 0)),
                    "layer_id": getattr(item, "layer", 0),
                    "position": (
                        {"x_mm": to_mm(pos.x), "y_mm": to_mm(pos.y)}
                        if pos is not None
                        else None
                    ),
                    "visible": bool(getattr(item, "visible", True)),
                    "mirrored": bool(getattr(item, "mirrored", False)),
                }

                if attrs is not None:
                    entry["text_attributes"] = {
                        "font_name": str(getattr(attrs, "font_name", "")),
                        "size_mm": (
                            {
                                "x_mm": to_mm(attrs.size.x),
                                "y_mm": to_mm(attrs.size.y),
                            }
                            if hasattr(attrs, "size") and attrs.size is not None
                            else None
                        ),
                        "bold": bool(getattr(attrs, "bold", False)),
                        "italic": bool(getattr(attrs, "italic", False)),
                        "angle_deg": float(getattr(attrs, "angle", 0)),
                    }

                if is_textbox:
                    br = getattr(item, "bottom_right", None)
                    if br is not None:
                        entry["bottom_right"] = {
                            "x_mm": to_mm(br.x),
                            "y_mm": to_mm(br.y),
                        }

                result.append(entry)
            except Exception:
                continue
        return result

    @staticmethod
    def _serialize_stackup(stackup) -> List[Dict[str, Any]]:
        """Convert BoardStackup to a list of layer dicts."""
        result = []
        try:
            layers = getattr(stackup, "layers", [])
            for layer in layers:
                try:
                    result.append(
                        {
                            "layer_id": getattr(layer, "layer", -1),
                            "name": layer_canonical_name(getattr(layer, "layer", -1)),
                            "user_name": str(getattr(layer, "user_name", "")),
                            "type": int(getattr(layer, "type", 0)),
                            "thickness_mm": to_mm(getattr(layer, "thickness", 0)),
                            "material": str(getattr(layer, "material_name", "")),
                            "enabled": bool(getattr(layer, "enabled", True)),
                        }
                    )
                except Exception:
                    continue
        except Exception:
            pass
        return result

    @staticmethod
    def _serialize_title_block(tb) -> Dict[str, str]:
        """Convert TitleBlockInfo to a plain dict."""
        result: Dict[str, str] = {}
        try:
            result["title"] = str(getattr(tb, "title", ""))
        except Exception:
            pass
        try:
            result["company"] = str(getattr(tb, "company", ""))
        except Exception:
            pass
        try:
            result["revision"] = str(getattr(tb, "revision", ""))
        except Exception:
            pass
        try:
            result["date"] = str(getattr(tb, "date", ""))
        except Exception:
            pass
        try:
            comments = getattr(tb, "comments", {})
            if comments:
                result["comments"] = {str(k): str(v) for k, v in comments.items()}
        except Exception:
            pass
        return result

    @staticmethod
    def _serialize_design_rules(dr) -> Dict[str, Any]:
        """Convert BoardDesignRulesResponse to a plain dict (KiCad 11+)."""
        result: Dict[str, Any] = {}
        try:
            # BoardDesignRulesResponse has various clearance/track/setup fields
            for attr in (
                "min_clearance",
                "min_track_width",
                "min_via_annular_width",
                "min_via_diameter",
                "min_microvia_diameter",
                "min_hole_diameter",
                "min_hole_to_hole",
                "min_silk_to_silk",
                "min_silk_to_copper",
            ):
                try:
                    val = getattr(dr, attr, None)
                    if val is not None:
                        result[attr] = to_mm(int(val))
                except Exception:
                    continue
        except Exception:
            pass
        return result

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    def __enter__(self) -> "BoardReader":
        return self

    def __exit__(
        self,
        exc_type: Optional[type],
        exc_val: Optional[BaseException],
        exc_tb: Optional[object],
    ) -> None:
        self.close()
