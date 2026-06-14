# Architecture

> Internal design of kicad-mcp-sea: components, data flow, KiCad IPC integration, and architectural decisions.

## Component Dependency Graph

```mermaid
graph TD
    subgraph "MCP Layer"
        MCP[FastMCP Server<br/>server.py]
    end

    subgraph "Core Pipeline"
        BR[BoardReader<br/>board_reader.py]
        DE[DFMEngine<br/>dfm_engine.py]
        FR[FabReportGenerator<br/>fab_report.py]
        FS[FabSelector<br/>fab_selector.py]
        LC[LLMClient<br/>llm_client.py]
    end

    subgraph "Data Sources"
        FP[Fab Profiles<br/>fabs/*.json]
        GBNF[GBNF Grammars<br/>grammars/*.gbnf]
        PROMPTS[Prompt Templates<br/>prompts/{lang}/*.txt]
        DIST[Distributor Catalogs<br/>distributors/*.json]
    end

    subgraph "External Services"
        KICAD[KiCad IPC API<br/>kicad-python / kipy]
        OLLAMA[Ollama<br/>localhost:11434]
    end

    MCP --> BR
    MCP --> DE
    MCP --> FR
    MCP --> FS
    MCP --> LC

    BR --> KICAD
    DE --> BR
    DE --> FP
    FR --> DE
    FR --> FP
    FS --> BR
    FS --> FP
    LC --> OLLAMA
    LC --> GBNF
    LC --> PROMPTS
```

## Data Flow: MCP Request to Response

```mermaid
sequenceDiagram
    participant Client as MCP Client<br/>(Claude / VS Code / Custom)
    participant Server as kicad-mcp-sea
    participant BR as BoardReader
    participant DE as DFMEngine
    participant FR as FabReportGenerator
    participant FS as FabSelector
    participant LC as LLMClient
    participant KiCad as KiCad IPC
    participant Ollama as Ollama

    Note over Client,Ollama: analyze_board
    Client->>Server: analyze_board(board_path)
    Server->>BR: read_board(path)
    BR->>KiCad: IPC get board data
    KiCad-->>BR: board dict
    BR-->>Server: board metadata + DRC violations
    Server-->>Client: {"success": true, "data": {...}}

    Note over Client,Ollama: run_dfm
    Client->>Server: run_dfm(board_path, fab_slug)
    Server->>BR: read_board(path)
    BR->>KiCad: IPC get board data
    KiCad-->>BR: board dict
    Server->>DE: run_dfm(board_data, fab_slug)
    DE->>DE: Load fab profile JSON
    DE->>DE: Cross-ref DRC violations vs. fab rules
    DE-->>Server: violations + verdicts
    Server-->>Client: {"success": true, "data": {...}}

    Note over Client,Ollama: ai_review
    Client->>Server: ai_review(board_path, fab_slug, language)
    Server->>BR: read_board(path)
    Server->>DE: run_dfm(board_data, fab_slug)
    Server->>FR: generate_report(board_data, dfm_result)
    Server->>LC: explain_violations_bulk(violations, lang)
    LC->>Ollama: POST /api/generate (GBNF grammar)
    Ollama-->>LC: structured JSON explanations
    LC-->>Server: enriched violations
    Server-->>Client: {"success": true, "data": {report, ai_status}}

    Note over Client,Ollama: select_best_fab
    Client->>Server: select_best_fab(board_path, priorities)
    Server->>BR: read_board(path)
    Server->>FS: select_best_fab(board, priorities)
    FS->>FS: Load all fab profiles
    FS->>FS: Score each fab (cost/quality/speed)
    FS-->>Server: ranked fab list
    Server-->>Client: {"success": true, "data": {...}}

    Note over Client,Ollama: crossref_bom
    Client->>Server: crossref_bom(board_path, distributor)
    Server->>BR: read_board(path)
    Server->>BR: Extract component list
    Server->>Server: Fuzzy-match components vs. catalog
    Server-->>Client: {"success": true, "data": {components, summary}}
```

## Pipeline Architecture

The core pipeline follows a linear chain of processing stages:

```
Board File (kicad_pcb)
    │
    ▼
BoardReader ────► Board Dict (design rules, layers, components, DRC violations)
    │
    ▼
DFMEngine ──────► DFM Result (violation verdicts per fab profile)
    │
    ▼
FabReportGenerator ──► Structured Report (board summary + DFM + pricing)
    │
    ▼
LLMClient (optional) ──► Enriched Report (AI explanations per violation)
```

Each stage reads from the previous stage's output. Stages are deterministic except for `LLMClient` which contacts Ollama (falls back to rule-based when unavailable).

## KiCad IPC Integration

### How the Bridge Works

`BoardReader` uses the [`kicad-python`](https://github.com/kicad-python/kicad-python) library (also known as `kipy`) to communicate with KiCad's IPC API. This is a read-only bridge: no board files are modified.

### KiCad Version Notes

| Version | IPC Support | Headless | Notes |
|---------|-------------|----------|-------|
| 8.x | Partial | No | API server via plugin only |
| 9.x | Full | No | Stable IPC API, recommended |
| 10.x | Full | Partial | API server bundled |
| 11+ | Full | Native | `kicad-cli api-server` built in |

### Setup for GUI Mode (Mac & Linux)

1. Install KiCad 9+.
2. Enable the API server in Preferences > Plugins > API Server.
3. Launch KiCad and open a board file.
4. Create `BoardReader()` with default parameters (auto-detects the socket).

### Headless Mode (Linux CI)

```python
BoardReader(headless=True, kicad_cli_path="/usr/bin/kicad-cli")
```

`kicad-python` auto-starts `kicad-cli api-server` in the background. For machines without a display, wrap in Xvfb:

```bash
Xvfb :99 &
DISPLAY=:99 python3 -m kicad_mcp_sea
```

### macOS Considerations

KiCad IPC on macOS uses a Unix domain socket at `/tmp/kipy.sock`. If the socket is missing, check that:
- KiCad is running with the API server enabled.
- The board file is open in KiCad.
- No firewall is blocking local IPC.

### Graceful Degradation

All tools handle KiCad being unavailable through a `ConnectionError` catch. The server returns:
- Board analysis: `{"status": "degraded", "warning": "KiCad not running ..."}`
- DFM/report tools: `{"status": "skipped", "warning": "..."}`

## LLM Integration

### Ollama Connection

`LLMClient` connects to a local Ollama instance at `http://localhost:11434`. Configure via environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `OLLAMA_HOST` | `http://localhost:11434` | Ollama server URL |
| `OLLAMA_MODEL` | `qwen2.5:7b` | Model for DFM explanations |

### GBNF Grammars

LLM output is constrained by GBNF (GGML BNF) grammars to produce valid JSON. Three grammars are defined:

| Grammar | Purpose |
|---------|---------|
| `drc_explanation.gbnf` | Single DRC violation explanation |
| `drc_explanation_bulk.gbnf` | Batch DRC violation explanations |
| `component_suggestion.gbnf` | Component substitution suggestions |

Using GBNF over unstructured JSON mode provides tighter control over the output schema and works with any model that supports grammar-constrained generation.

### AI Enrichment Cache

AI explanations are cached in-memory using an LRU cache keyed by `(violation_type, details, language, model)` with a maximum of 100 entries. This prevents redundant LLM calls when the same violation type appears across multiple runs.

### Fallback Behavior

When Ollama is unreachable or a batch times out (30-second limit), the system falls back to rule-based recommendations from `FabReportGenerator._RECOMMENDATION_TEMPLATES`.

## Architectural Decision Records

### ADR-001: MIT License

**Context**: The project needed a license that maximizes adoption by both commercial and open-source KiCad users.

**Decision**: MIT License.

**Rationale**: MIT is the most permissive license, allowing unrestricted use, modification, and distribution. It aligns with KiCad's own licensing philosophy and removes friction for PCB fabs integrating the tool into their workflows.

**Status**: Accepted.

---

### ADR-002: GBNF Grammar over JSON Mode

**Context**: LLM output needed to be structured JSON for reliable downstream processing. Ollama supports both JSON mode and GBNF grammars.

**Decision**: Use GBNF (GGML BNF) grammars to constrain LLM output.

**Rationale**: GBNF provides finer control over the output schema than JSON mode. With GBNF the project can enforce field types, required fields, and value enums (e.g., severity levels "critical", "major", "minor"). It works with any model that supports grammar-constrained generation, not just instruction-tuned models.

**Status**: Accepted.

---

### ADR-003: JSON Fab Profiles

**Context**: Fab capability profiles needed to be extensible without code changes.

**Decision**: Represent each fab as a standalone JSON file validated by a JSON Schema draft-07 schema.

**Rationale**: JSON is human-readable, version-controllable, and requires no database. Adding a new fab is just creating a new `*.json` file in the `fabs/` directory. The schema provides self-documentation and client-side validation. No registry file or config update is needed.

**Status**: Accepted.

---

### ADR-004: MCP Protocol (FastMCP)

**Context**: The server needed to expose KiCad audit tools to AI assistants and IDEs.

**Decision**: Use the Model Context Protocol (MCP) via the FastMCP framework.

**Rationale**: MCP is the emerging standard for AI tool integration, supported by Claude Desktop, VS Code Copilot, and other MCP clients. FastMCP provides a simple decorator-based API for defining tools with typed parameters and consistent JSON envelopes. HTTP transport (Streamable HTTP) allows flexible client connectivity.

**Status**: Accepted.

---

### ADR-005: Deterministic DFM over AI-First

**Context**: DFM analysis must produce consistent, auditable results.

**Decision**: DFM analysis is deterministic (rule-based), not AI-driven. AI is used only for explanatory enrichment of violation results.

**Rationale**: Manufacturing rules are precise numerical thresholds. A rule-based engine produces the same result every time, which is essential for production decisions. AI is used downstream to help engineers understand violations, not to decide pass/fail status.

**Status**: Accepted.

---

### ADR-006: Offline BOM Cross-Reference

**Context**: BOM checking must work without internet access.

**Decision**: Use static JSON catalogs per distributor with fuzzy matching, no API calls.

**Rationale**: PCB fabs and design offices often work in air-gapped environments. Static catalogs bundled with the package ensure zero network dependencies. Fuzzy matching handles value normalisation (e.g., "10k" matches "10KΩ", "1uF" matches "1 µF") without external lookup services.

**Status**: Accepted.

---

### ADR-007: Ollama Local LLM

**Context**: AI-powered DFM explanations needed to work in offline environments without cloud API dependencies.

**Decision**: Use a local Ollama instance as the LLM backend, with environment-configurable host and model.

**Rationale**: Ollama runs 100% offline with no cloud dependency or API key required. The default model (qwen2.5:7b) balances capability with resource usage and fits on most developer laptops. The model selection is configurable via the `OLLAMA_MODEL` environment variable, making the system model-agnostic. The connection falls back gracefully when Ollama is unreachable, ensuring the core DFM pipeline never depends on AI availability. GBNF grammars constrain the output format regardless of which model is used.

**Status**: Accepted.
