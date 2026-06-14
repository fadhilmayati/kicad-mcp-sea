# Usage

> Complete reference for all kicad-mcp-sea tools, CLI commands, and MCP client configuration.

## Server Modes

### HTTP Server (default)

```bash
kicad-mcp-sea serve --host 127.0.0.1 --port 8080
```

The server listens for MCP Streamable HTTP connections. All six tools are exposed as MCP tools with typed parameters and consistent JSON response envelopes.

| Argument | Default | Description |
|----------|---------|-------------|
| `--host` | `127.0.0.1` | Bind address |
| `--port` | `8080` | Listen port |

### Helper

```bash
kicad-mcp-sea serve --help
```

Prints usage information and exits.

## Tool Reference

Every tool accepts a `dry_run` parameter. When `True`, the tool returns a plan describing what it would do, without touching external services or reading board files.

All tools return a consistent JSON envelope:

```json
{
  "success": true,
  "data": { "...": "..." },
  "error": null
}
```

On failure:

```json
{
  "success": false,
  "data": null,
  "error": "Board file not found: /path/to/nonexistent.kicad_pcb"
}
```

---

### analyze_board

Parse a KiCad PCB file and return structured board data.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `dry_run` | boolean | no | Preview without executing |

```bash
# Via MCP client:
# Call the analyze_board tool with board_path="/path/to/board.kicad_pcb"
```

**Dry run example**:

```json
// Call with dry_run=true
{
  "success": true,
  "data": {
    "dry_run": true,
    "tool": "analyze_board",
    "would_read": "simple.kicad_pcb",
    "description": "Parse and return board metadata + DRC violations"
  }
}
```

**Output**: board metadata including dimensions, layer count, stackup, component list, DRC violations, and design rules.

---

### run_dfm

Check a design against IPC-compatible DFM rules for a specific fab.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `fab_slug` | string | yes | Fab profile slug (e.g. `guh`) |
| `dry_run` | boolean | no | Preview without executing |

```bash
# Via MCP client:
# Call run_dfm with board_path="simple.kicad_pcb", fab_slug="guh"
```

**Dry run example**:

```json
{
  "success": true,
  "data": {
    "dry_run": true,
    "tool": "run_dfm",
    "would_read": "simple.kicad_pcb",
    "would_check_against": "guh",
    "description": "Run DFM checks against fab profile and return violations"
  }
}
```

**Output**: DFM check summary with per-violation status (pass/warning/fail), measured values vs. fab limits, and rule-based recommendations.

---

### generate_fab_report

Generate a structured fabrication report for a target fab.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `fab_slug` | string | yes | Fab profile slug |
| `language` | string | no | Output language code (`"en"` or `"ms"`) |
| `dry_run` | boolean | no | Preview without executing |

```bash
# Via MCP client:
# Call generate_fab_report with board_path="simple.kicad_pcb", fab_slug="guh", language="en"
```

**Dry run example**:

```json
{
  "success": true,
  "data": {
    "dry_run": true,
    "tool": "generate_fab_report",
    "would_read": "simple.kicad_pcb",
    "would_check_against": "guh",
    "would_generate_in": "en",
    "description": "Generate a structured fabrication report with DFM results and pricing"
  }
}
```

**Output**: board summary, DFM check results, violation details with rule-based recommendations, and pricing estimate.

---

### ai_review

AI-powered review of a PCB design against fab rules with LLM-generated explanations.

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `fab_slug` | string | yes | Fab profile slug |
| `language` | string | no | Output language (`"en"` or `"ms"` for Malay) |
| `dry_run` | boolean | no | Preview without executing |

The `ai_review` tool wires together BoardReader, DFMEngine, FabReportGenerator, and LLMClient. It calls Ollama (local) to generate natural-language explanations of each DRC violation, including why it matters and how to fix it. When Ollama is unavailable, it falls back to rule-based recommendations with a warning.

**Malay language example**:

```json
// Call ai_review with board_path="simple.kicad_pcb", fab_slug="guh", language="ms"
// Violation explanations are returned in Bahasa Malaysia
{
  "success": true,
  "data": {
    "report": {
      "board_summary": { "...": "..." },
      "violations_detail": [
        {
          "type": "track_width",
          "status": "fail",
          "detail": "...",
          "ai_explanation": {
            "explanation_ms": "Jejak pada lapisan F.Cu terlalu sempit. Lebar minimum yang diperlukan oleh pengilang ialah 0.2032 mm tetapi rekabentuk hanya menyediakan 0.12 mm. Ini boleh menyebabkan litar terbuka semasa proses etsa.",
            "severity": "critical",
            "recommendation": "Tambah lebar jejak kepada sekurang-kurangnya 0.2032 mm"
          }
        }
      ]
    },
    "ai_status": {
      "cached_hits": 0,
      "cached_misses": 1,
      "failed": 0
    }
  }
}
```

---

### select_best_fab

Rank SEA fabs by board compatibility using formula-based scoring (no AI).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `priorities` | string[] | no | Priority axes: `"cost"`, `"quality"`, `"speed"` |
| `language` | string | no | Output language code |
| `dry_run` | boolean | no | Preview without executing |

The scoring engine evaluates each fab against six criteria: layer count, trace width, clearance, drill size, board dimensions, and copper weight. Priority axes (cost/quality/speed) receive double weight in the final score.

```json
// Call select_best_fab with board_path="simple.kicad_pcb", priorities=["cost", "speed"]
// Returns ranked fabs with compatibility matrix and cost estimates
```

**Output**: ranked fab list, per-fab compatibility matrix (pass/fail per criterion), score breakdown, cost estimates, and priority weight configuration.

---

### crossref_bom

Cross-reference the board BOM against distributor inventory (offline, no API calls).

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `board_path` | string | yes | Path to a `.kicad_pcb` file |
| `distributor` | string | no | Distributor slug (`"gennex"` or `"all"`) |
| `language` | string | no | Reserved for future use |
| `dry_run` | boolean | no | Preview without executing |

Fuzzy-matches each BOM component against the distributor's offline catalog using normalised value matching, MPN prefix matching, and description token overlap.

```json
// Call crossref_bom with board_path="simple.kicad_pcb", distributor="gennex"
{
  "success": true,
  "data": {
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
      "price_note": "Estimate - contact distributor for current quote"
    },
    "distributor": {
      "name": "Gennex Sdn Bhd",
      "slug": "gennex"
    }
  }
}
```

## MCP Client Configuration

### Claude Desktop

Add to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "kicad-mcp-sea": {
      "command": "kicad-mcp-sea",
      "args": ["serve", "--port", "8080"],
      "env": {}
    }
  }
}
```

### VS Code Copilot (MCP Support)

Add to your VS Code settings (`settings.json`):

```json
{
  "mcp.enabled": true,
  "mcp.servers": {
    "kicad-mcp-sea": {
      "command": "kicad-mcp-sea",
      "args": ["serve", "--port", "8080"]
    }
  }
}
```

### Custom MCP Client (stdio transport)

```json
{
  "mcpServers": {
    "kicad-mcp-sea": {
      "command": "kicad-mcp-sea",
      "args": ["serve", "--port", "8080"]
    }
  }
}
```

The server uses HTTP transport by default. Some MCP clients expect stdio transport. If your client requires stdio, you can modify `__main__.py` to use `mcp.run(transport="stdio")` or configure the client to use the SSE endpoint at `http://127.0.0.1:8080/mcp`.

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server URL (used by ai_review) |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Ollama model for DFM explanations |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

## All Tools at a Glance

| Tool | Inputs | Output |
|------|--------|--------|
| `analyze_board` | board_path, dry_run | Board metadata, DRC violations |
| `run_dfm` | board_path, fab_slug, dry_run | DFM violations summary |
| `generate_fab_report` | board_path, fab_slug, language, dry_run | Structured fab report |
| `ai_review` | board_path, fab_slug, language, dry_run | Report + AI explanations |
| `select_best_fab` | board_path, priorities, language, dry_run | Ranked fab list |
| `crossref_bom` | board_path, distributor, language, dry_run | BOM cross-ref results |

## Python API

You can import and run the server programmatically from any Python application:

### Basic Setup

```python
from kicad_mcp_sea.server import mcp

# Start the server with HTTP transport
mcp.run(transport="http", host="127.0.0.1", port=8080)
```

### Using the Factory Function

```python
from kicad_mcp_sea.server import create_server

# Get a configured FastMCP instance
server = create_server()

# Run with explicit host/port
server.run(transport="http", host="0.0.0.0", port=9090)
```

### Calling Tools Directly (for Testing)

Each tool function is a plain Python function that can be called directly:

```python
import asyncio
from kicad_mcp_sea.server import analyze_board, run_dfm

# Analyze a board (blocking call)
result = analyze_board(board_path="simple.kicad_pcb", dry_run=False)
print(result["success"])   # True or False
print(result["data"])      # Board metadata dict
print(result["error"])     # None on success

# Run DFM check
dfm_result = run_dfm(board_path="simple.kicad_pcb", fab_slug="guh")
if dfm_result["success"]:
    summary = dfm_result["data"]["summary"]
    print(f"{summary['failures']} violations found")
```

## Curl Examples

When the server is running (via `kicad-mcp-sea serve`), you can call tools using curl. The server uses the Streamable HTTP transport for MCP:

### Dry Run (all tools)

Each tool accepts `dry_run=true` to preview its behavior without side effects:

```bash
# analyze_board dry run
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "analyze_board",
      "arguments": {
        "board_path": "simple.kicad_pcb",
        "dry_run": true
      }
    }
  }'
```

```bash
# run_dfm dry run
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "run_dfm",
      "arguments": {
        "board_path": "simple.kicad_pcb",
        "fab_slug": "guh",
        "dry_run": true
      }
    }
  }'
```

```bash
# ai_review dry run
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "ai_review",
      "arguments": {
        "board_path": "simple.kicad_pcb",
        "fab_slug": "guh",
        "language": "en",
        "dry_run": true
      }
    }
  }'
```

```bash
# select_best_fab dry run
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "select_best_fab",
      "arguments": {
        "board_path": "simple.kicad_pcb",
        "priorities": ["cost", "speed"],
        "dry_run": true
      }
    }
  }'
```

```bash
# crossref_bom dry run
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "crossref_bom",
      "arguments": {
        "board_path": "simple.kicad_pcb",
        "distributor": "gennex",
        "dry_run": true
      }
    }
  }'
```

### Live Tool Invocation

Set `dry_run` to `false` (or omit it) for real execution against a running KiCad instance:

```bash
# Real analyze_board call
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "analyze_board",
      "arguments": {
        "board_path": "/path/to/your/board.kicad_pcb"
      }
    }
  }'
```

### Create Server

```bash
# List available tools (discovery endpoint)
curl -X POST http://127.0.0.1:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
    "params": {}
  }'
```
