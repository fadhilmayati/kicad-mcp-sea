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
