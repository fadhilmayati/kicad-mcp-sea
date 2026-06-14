"""CLI entry point for kicad-mcp-sea.

Usage:
    kicad-mcp-sea serve --port 8080
    kicad-mcp-sea serve --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import argparse
import sys


def main() -> None:
    """Parse CLI args and start the MCP server."""
    parser = argparse.ArgumentParser(
        prog="kicad-mcp-sea",
        description="KiCad PCB manufacturing audit via MCP + Ollama",
    )
    sub = parser.add_subparsers(dest="command", required=True, help="sub-command")

    # -- serve ---------------------------------------------------------------
    serve = sub.add_parser("serve", help="Start the MCP server (HTTP transport)")
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind address (default: 127.0.0.1)",
    )
    serve.add_argument(
        "--port",
        type=int,
        default=8080,
        help="Listen port (default: 8080)",
    )

    args = parser.parse_args()

    if args.command == "serve":
        _run_serve(args.host, args.port)
    else:
        parser.print_help()
        sys.exit(1)


def _run_serve(host: str, port: int) -> None:
    """Start the MCP server with HTTP transport."""
    from .server import mcp

    # FastMCP supports transport="http" (Streamable HTTP) as well as
    # the default stdio transport.  We use HTTP so clients connect via
    # a TCP port.
    mcp.run(transport="http", host=host, port=port)


if __name__ == "__main__":
    main()
