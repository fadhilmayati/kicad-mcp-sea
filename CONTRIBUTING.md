# Contributing

> How to set up, develop, test, and submit changes to kicad-mcp-sea.

## Development Setup

### Prerequisites

- Python 3.11 or later
- [KiCad](https://www.kicad.org/) 8+ (IPC API enabled)
- [Ollama](https://ollama.com/) (optional, for AI review features)

### One-time Setup

```bash
# Clone the repository
git clone https://github.com/kiedma/kicad-mcp-sea.git
cd kicad-mcp-sea

# Create and activate a virtual environment
python3.11 -m venv .venv
source .venv/bin/activate

# Install package in editable mode with dev dependencies
pip install -e ".[dev]"
```

### Verify Setup

```bash
# Check the CLI works
kicad-mcp-sea serve --help

# Run the test suite
pytest

# Run linting
ruff check .
```

## Code Style

This project uses [ruff](https://docs.astruat.com/ruff/) for linting and formatting.

```bash
# Check for style issues
ruff check .

# Auto-fix what ruff can fix
ruff check --fix .

# Format code
ruff format .
```

Configuration is in `pyproject.toml`:

```toml
[tool.ruff]
target-version = "py311"
line-length = 88
```

Rules follow the default ruff rule set with a line length of 88 (Black-compatible).

Static type checking is also enforced:

```bash
mypy src/
```

Makefile shortcuts are available:

```bash
make lint       # ruff check .
make lint-fix   # ruff check --fix .
make typecheck  # mypy src/
```

## Testing

### Running Tests

```bash
# Run all tests
pytest

# Run tests with verbose output
pytest -v

# Stop on first failure
pytest -x

# Run a specific test file
pytest test/test_server.py

# Run a specific test
pytest test/test_server.py::test_analyze_board_dry_run

# Skip benchmarks (faster)
pytest --benchmark-skip
```

### Test Structure

Tests live in the `test/` directory and use `pytest` with `pytest-asyncio` for async tests.

| Test File | What It Tests |
|-----------|--------------|
| `test_server.py` | MCP tool definitions, dry_run, error handling |
| `test_board_reader.py` | BoardReader IPC integration |
| `test_dfm_engine.py` | DFM rule checking logic |
| `test_fab_report.py` | Report generation |
| `test_fab_selection.py` | Fab scoring and ranking |
| `test_bom_crossref.py` | BOM cross-reference matching |
| `test_ai_review.py` | AI enrichment pipeline |
| `test_llm_client.py` | Ollama client integration |

### Benchmarks

```bash
# Run all benchmarks
pytest test/ --benchmark-only

# Run a specific benchmark
pytest test/bench_dfm.py --benchmark-only
```

### Writing Tests

- All tools return a `{"success": bool, "data": ..., "error": ...}` envelope. Test both success and error paths.
- Use `dry_run=True` to test tool signatures without requiring KiCad or board files.
- Async tools return `dict`, not coroutines. Test them as regular functions.
- Fixtures live in `test/fixtures/`.

## Pull Request Workflow

### Branch Naming

```
<type>/<short-description>
```

Examples: `feat/add-jlpcb-profile`, `fix/board-reader-crash`, `docs/update-readme`.

### Conventional Commits

Commit messages follow the [Conventional Commits](https://www.conventionalcommits.org/) format:

```
<type>(<scope>): <description>

[optional body]
```

Types:

| Type | Usage |
|------|-------|
| `feat` | New feature or tool |
| `fix` | Bug fix |
| `docs` | Documentation changes |
| `test` | Test additions or changes |
| `refactor` | Code restructuring |
| `chore` | Build, CI, dependencies |

Scopes: `server`, `dfm`, `board-reader`, `fab-selector`, `fab-report`, `llm`, `bom`, `cli`, `docs`, `profiles`.

Examples:

```
feat(server): add crossref_bom tool
fix(dfm): handle missing fab profile gracefully
docs(readme): add quick-start section
chore(deps): bump fastmcp to 2.1.0
```

### PR Process

1. Fork the repository.
2. Create a feature branch from `main`.
3. Make your changes.
4. Run `ruff check .` and `pytest` locally.
5. Push your branch and open a pull request against `main`.
6. The CI workflow runs lint + test on Python 3.11, 3.12, and 3.13.
7. Request review from a maintainer.
8. Squash-merge when approved.

### PR Title Format

```
<type>(<scope>): <description>
```

Same as commit messages. The PR title is used as the squash-merge commit message.

## Issue Templates

### Bug Report

When filing a bug report, include:

- **Description**: What happened vs. what you expected.
- **Steps to reproduce**: The exact command or MCP call.
- **Environment**: Python version, KiCad version, OS, Ollama version (if relevant).
- **Logs**: Output with `LOG_LEVEL=DEBUG` if possible.
- **Board file**: A minimal `.kicad_pcb` that triggers the bug (if shareable).

### Feature Request

When requesting a feature, include:

- **Problem**: What workflow is difficult or impossible today.
- **Proposed solution**: How the feature should work.
- **Alternative approaches**: What else you considered.
- **Use case**: Why this matters for your PCB workflow.

### Fab Profile Request

When requesting a new fab profile, include:

- **Fab name and location**.
- **Capability thresholds** (trace, clearance, drill, annular, layers, board size, copper weight).
- **Pricing structure** (setup cost, per-cm2 cost, MOQ, lead time).
- **Contact information** (public website or email).
- **Source**: Link to the fab's capability page or datasheet.

## Project Structure

```
kicad-mcp-sea/
├── fabs/               # Fab capability profiles (JSON)
│   ├── schema.json     # JSON Schema for profile validation
│   └── guh.json        # Example: GUH PCB profile
├── grammars/           # GBNF grammars for LLM output
│   ├── drc_explanation.gbnf
│   ├── drc_explanation_bulk.gbnf
│   └── component_suggestion.gbnf
├── src/kicad_mcp_sea/  # Package source
│   ├── server.py       # MCP tool definitions
│   ├── board_reader.py # KiCad IPC integration
│   ├── dfm_engine.py   # DFM rule engine
│   ├── fab_selector.py # Fab scoring/ranking
│   ├── fab_report.py   # Report generator
│   ├── llm_client.py   # Ollama integration
│   ├── distributors/   # Distributor catalogs
│   └── prompts/        # LLM prompt templates
├── test/               # Test suite
├── docs/               # Documentation
└── pyproject.toml      # Package config
```

## Getting Help

- Open an issue on [GitHub](https://github.com/kiedma/kicad-mcp-sea/issues).
- Check existing issues and discussions before posting.
- For urgent bugs, mention `@kiedma` in the issue.
