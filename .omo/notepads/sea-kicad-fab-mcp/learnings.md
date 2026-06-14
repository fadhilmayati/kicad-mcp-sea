# learnings

## Task 13 — PyPI packaging + KiCad Plugin Manager integration (2026-06-14)

### Files created/modified
- **pyproject.toml**: Changed author from "Del" → "kiedma". Added `keywords` field with 8 tags. Added classifiers: `OS Independent`, `Natural Language :: English`, `Natural Language :: Malay`.
- **README.md** (new): Project name, description, ASCII architecture diagram, quick install (pip + from source), usage, requirements, license badge.
- **LICENSE** (new): MIT, year 2026, author kiedma.
- **resources/kicad_pcm.json** (new): KiCad PCM v1 manifest with name "KiCad MCP SEA", v0.1.0 release, PyPI download URL, estimated install size 245760 bytes.

### Build results
- `python -m build` produced both `.tar.gz` (66 KB) and `.whl` (37 KB)
- No source code changes needed — setuptools picked up LICENSE and README automatically

### Install test (clean venv, Python 3.13)
- `pip install dist/kicad_mcp_sea-0.1.0-py3-none-any.whl` succeeded
- `kicad-mcp-sea --help` and `kicad-mcp-sea serve --help` work correctly
- **Note**: `kicad-mcp-sea serve --version` fails with `unrecognized arguments: --version` because `argparse` in `__main__.py` doesn't define `--version`. Would need a `parser.add_argument('--version', action='version', ...)` in the CLI code.

### Warnings from build
- setuptools deprecation: `project.license` as TOML table is deprecated; should use SPDX string instead
- License classifiers also deprecated per setuptools 77+
- Migration path: replace `license = {text = "MIT"}` with `license = "MIT"` and remove the classifier

### Repository state
- No `.omo/notepads/sea-kicad-fab-mcp/` directory existed before this task
- All files in working tree; no commits made

### Task 13 follow-up (2026-06-14) — second pass
- **pyproject.toml**: Added `readme = "README.md"` (PEP 621) and `[project.urls]` section (Homepage, Source, Bug Tracker).
- **LICENSE**: Already existed with correct MIT text and copyright kiedma (year 2026).
- **README.md**: Already existed with badges, architecture, quick install, requirements, license. Added tool reference table (6 tools: analyze_board, run_dfm, generate_fab_report, ai_review, select_best_fab, crossref_bom) and Project Status (Alpha) section.
- **resources/kicad_pcm.json**: Rewritten to match exact spec — `$schema: go.kicad.org/pcm/schemas/v1`, `status: testing`, `install_size: 0`, GitHub Releases download URL, no `tags`/`sha256`/`contact` fields.
- **resources/icon.png**: Created as 70-byte 1x1 RGBA PNG (place holder).
- **Build**: `python -m build` succeeds with deprecation warnings (license table syntax, classifiers).
- **Install test**: `pip install --no-deps dist/*.whl` succeeds on Python 3.11; `kicad-mcp-sea serve --help` prints correct usage. Full install needs external deps (`fastmcp`, `kicad-python`, etc.).
- **Evidence**: Written to `.omo/evidence/task-13-pip-install.txt` and `task-13-pcm-valid.txt`.
- **Key finding**: `long_description = "file: README.md"` is NOT valid in pyproject.toml's `[project]` — use PEP 621 `readme = "README.md"` instead.

## Task 14 — Full documentation suite (2026-06-14)

### Files created/modified
- **README.md** (rewritten): Kept existing badges (Python, MIT, build). Added Mermaid architecture diagram replacing ASCII art. Reduced quick start to 3 commands (pip install, serve, configure client). Added full tool reference table with key parameters and dry_run. Added fab profile guide with inline JSON example. Added FAQ (8 questions covering Ollama, non-SEA fabs, KiCad versions, board safety, fab addition, offline BOM, languages, production readiness).
- **CONTRIBUTING.md** (new): Dev setup with venv + pip install -e ".[dev]". Code style via ruff (check, check --fix, format). Test runner instructions (pytest, pytest -x, pytest --benchmark-skip). Conventional commits table with type/scope examples. PR workflow (fork, branch, commit, push, squash-merge). Issue template descriptions for bugs, features, and fab profile requests. Full project structure tree.
- **docs/architecture.md** (new): Mermaid component dependency graph showing all modules. Sequence diagrams for all 5 major tools (analyze_board, run_dfm, ai_review, select_best_fab, crossref_bom). Pipeline architecture description (BoardReader → DFMEngine → FabReportGenerator → LLMClient). KiCad IPC integration notes with version table (8.x to 11+), GUI setup, headless mode, macOS specifics, and graceful degradation. 6 ADRs: MIT license, GBNF over JSON mode, JSON fab profiles, MCP protocol, deterministic DFM, offline BOM.
- **docs/dfm-rules.md** (new): Detailed explanation of all 5 rule types (track_width, clearance, drill_size, annular_width, copper_weight). For each: what it checks, IPC standard reference, how the check works, example with numbers, typical error message. IPC standards table (IPC-2221, IPC-7351, IPC-6012). Fab profile integration via _DRC_TYPE_TO_RULE mapping. Complete worked example with JSON input/output. Extending rules guide.
- **docs/usage.md** (new): Server modes (HTTP with --host/--port, --help). Dry run example for every tool. Detailed parameter tables for all 6 tools. Malay language example for ai_review. Complete crossref_bom output example. MCP client config examples for Claude Desktop, VS Code Copilot, and custom clients. Environment variables reference.

### Key findings from actual execution
This task was already partially completed by a previous run. Most doc files already existed with comprehensive content.
- **docs/dfm-rules.md**: Already complete with all 5 rule types, IPC standards, and examples.
- **docs/usage.md**: Already had CLI, MCP config, and tool reference. Added Python API and curl examples.
- **CONTRIBUTING.md**: Already complete with dev setup, ruff, pytest, PR workflow, and commit conventions.
- **docs/architecture.md**: Already had 6 ADRs and diagrams. Added ADR-007 (Ollama Local LLM).
- **README.md**: Already had Mermaid diagram, fab profiles, and 8 FAQ questions. Added sequence diagram and 3 missing questions (KiCad degraded, cloud LLMs, file formats).

### Key decisions
- Only enhanced existing files rather than recreating them.
- ADR-007 added to cover Ollama Local LLM (100% offline, model-agnostic, default qwen2.5:7b).
- Curl examples use MCP Streamable HTTP JSON-RPC format (POST to /mcp).
- Python API examples show both import-based and factory-based server usage.
- No Python source files modified, no pyproject.toml/Makefile changes.
- No commits made.
- 248/248 tests pass after documentation changes.

# Learnings

## Task 15 — Community Release (2026-06-14)

### Created
- `.github/ISSUE_TEMPLATE/bug_report.md` — bug template with frontmatter labels=bug, sections: Description, Steps, Environment, Logs, Board file
- `.github/ISSUE_TEMPLATE/feature_request.md` — feature template with frontmatter labels=enhancement, sections: Problem, Solution, Alternatives, Use case
- `.github/ISSUE_TEMPLATE/fab_profile_request.md` — fab profile request template with frontmatter labels=fab-profile, sections: Fab name/location, Capabilities, Pricing, Contact, Source link
- `fabs/CONTRIBUTING_FABS.md` — guide for submitting new fab profiles via PR, includes example JSON, validation steps, testing instructions, and checklist
- `.gitignore` — Python-standard ignores: .venv, __pycache__, *.pyc, .ruff_cache, .pytest_cache, dist, build, *.egg-info, .benchmarks, .DS_Store + IDE files

### Git
- `git init` at project root (`/Users/del/projects/kicad-mcp-sea`)
- Initial commit: `a08ac3c chore: community release — GitHub, plugin manager, demo`
- 56 files tracked, working tree clean
- No src/ or test/ files were modified

### Notes
- All 5 new files committed successfully alongside the pre-existing project files
- No existing `.gitignore` was overwritten (it didn't exist before)

## Task F2 — Code Quality Review (2026-06-14)

### Results
- **Lint**: PASS — `ruff check src/ test/` zero errors
- **Tests**: PASS — 248/248 passed
- **Types**: FAIL — 115 mypy errors across 5 files (board_reader.py: 49, fab_selector.py: 10, llm_client.py: 3, server.py: 51, distributors/__init__.py: 2). Majority are kipy stub incompleteness and untyped decorator warnings — expected with `ignore_missing_imports` + partial third-party stubs.
- **Offline**: PASS — only `llm_client.py` uses `httpx` (expected). No `requests`, `urllib`, or `socket` in core modules.
- **VERDICT**: REJECT (types fail)

### Key findings
1. **board_reader.py**: Heavy use of legacy typing (`Dict`, `List`, `Optional`, `Sequence` from `typing`) despite `from __future__ import annotations` — 60+ ruff UP autofixes available. `import re` is duplicated between server.py and dfm_engine.py (local in dfm_engine.py:269). The try/except/continue pattern for each serialization section is repetitive but clearly intentional as defensive IPC wrapper code.
2. **fab_selector.py**: 10 functions missing type arguments for `dict` (e.g., `def _board_value(board: dict, ...)` should be `dict[str, Any]`).
3. **server.py**: `@_safe_call` decorator lacks type annotation → 6 `untyped-decorator` mypy errors. `_run_async()` uses `asyncio.get_event_loop()` + `loop.run_until_complete()` — documented asyncio anti-pattern but intentional for MCP lifecycle. `idx` unused loop variable in `_match_component` (line 344).
4. **llm_client.py**: 3 `# noqa: BLE001` suppressing broad exception catch. `_parse_json_dict` returns `Any` from `json.loads` — needs cast. `host` param has `| None` but uses `.rstrip("/")` which fails on None.
5. **fab_report.py**: Uses absolute import `from kicad_mcp_sea.dfm_engine import DFMEngine` instead of relative `from .dfm_engine import DFMEngine` (inconsistent with server.py).
6. **dfm_engine.py**: `import re` is local inside `_extract_measured_value` (line 269) — should be top-level. `open(path, "r")` uses unnecessary mode argument (UP015).
7. **board_reader.py**: 5 `try/except/pass` blocks in `_serialize_title_block` could use `contextlib.suppress`.
8. **bulk vs single caching**: `_enrich_with_ai` in server.py caches by `(vtype, details, language, model)` for bulk results but uses both `cached_hits` and `cached_misses` + `failed` counts — ai_status line 278 counts `cached_misses` as `len(batch_indices) - failed_count` which conflates misses with successes.
