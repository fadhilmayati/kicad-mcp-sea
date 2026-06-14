# decisions.md — sea-kicad-fab-mcp

## Task 13: PyPI Packaging + KiCad PCM (2026-06-14)

### Decision: Use PEP 621 `readme` field instead of setuptools-specific `long_description`
- **Context**: Task spec requested `long_description = "file: README.md"` but setuptools rejects `long_description` + `long_description_content_type` as unknown `[project]` keys per PEP 621.
- **Decision**: Use `readme = "README.md"` which is the standard PEP 621 field. Setuptools auto-detects content type from `.md` extension.
- **Rationale**: PEP 621 compliance, future-proof, same behavior.

### Decision: Use `pip install --no-deps` for test verification
- **Context**: `fastmcp>=2.0` is a dependency not available on PyPI (local/private package).
- **Decision**: Verify package installs with `--no-deps`; verify CLI help works (argparse doesn't import server module).
- **Rationale**: Package structure and entry point are correct; full runtime depends on external deps outside this task scope.

### Decision: PCM `download_url` points to GitHub Releases
- **Context**: Task spec explicitly sets `download_url` to GitHub Releases URL.
- **Decision**: Follow the spec exactly. Must match actual release artifact when cutting v0.1.0.
- **Rationale**: KiCad PCM downloads from release URLs, not PyPI.

### Decision: PCM `status` set to `"testing"`
- **Context**: Task spec sets `status: "testing"`, project is alpha.
- **Decision**: Use `"testing"` per spec.
- **Rationale**: Accurately reflects project maturity (pre-release).

### Decision: Existing README.md and LICENSE retained with enhancements
- **Context**: Both files already existed with solid content from previous work.
- **Decision**: Added tool reference table and Project Status section to README; left LICENSE as-is (MIT, 2026).
- **Rationale**: No need to replace working content; only augment what was missing per the task spec.

### Decision: Setuptools deprecations (license table, classifiers) deferred
- **Context**: Build produces deprecation warnings about `license = {text = "MIT"}` as TOML table and license classifiers.
- **Decision**: Not addressed now. Fix in a future cleanup pass.
- **Rationale**: Still functional until 2027-02-18; out of scope for this task.

## Task 14: Documentation (2026-06-14)

### Decision: Enhance existing docs rather than recreate
- **Context**: Most doc files already existed with solid content. The task spec said "create" but the files were already there.
- **Decision**: Only made targeted enhancements where content was missing: added ADR-007 to architecture.md, added sequence diagram to README, added 3 FAQ questions to README, added Python API + curl sections to usage.md.
- **Rationale**: Wastes no time recreating content. The existing docs were already comprehensive.

### Decision: ChatGPT-style MCP curl commands
- **Context**: FastMCP HTTP transport uses Streamable HTTP which expects JSON-RPC 2.0 messages.
- **Decision**: Use the standard MCP `tools/call` method with JSON-RPC envelope in curl examples. Tools are called by name with typed arguments in the `params` object.
- **Rationale**: Matches the MCP spec and works with any compliant MCP server.
