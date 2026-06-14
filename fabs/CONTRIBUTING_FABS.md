# Contributing Fab Profiles

> Add support for your favourite PCB fabrication house in minutes — no coding required.

KiCad MCP SEA loads **fab profiles** from standalone JSON files in the `fabs/` directory. Each file describes one fab's capabilities, DFM rules, pricing, and contact information. Profiles are auto-discovered at startup — drop a new file and it just works.

---

## Quick Start

1. **Choose a slug** — a URL-safe identifier like `my-fab`.
2. **Create `fabs/my-fab.json`** following the schema.
3. **Validate locally** against `fabs/schema.json`.
4. **Test with the MCP server** to verify DFM rules fire correctly.
5. **Submit a pull request** with your new file.

---

## Step-by-Step Guide

### 1. Pick a slug

The slug must:
- Match `[a-z0-9]+(-[a-z0-9]+)*` (e.g. `jlcpcb`, `pcbway`, `my-local-fab`).
- Be **unique** — not already used by an existing file in `fabs/`.
- Match the filename stem (e.g. slug `my-fab` → filename `fabs/my-fab.json`).

### 2. Write the JSON profile

Use this minimal template as a starting point:

```json
{
  "fab_name": "My Fab",
  "slug": "my-fab",
  "location": "City",
  "country": "Malaysia",
  "capabilities": {
    "max_layers": 4,
    "min_trace_mm": 0.15,
    "min_space_mm": 0.15,
    "min_drill_mm": 0.25,
    "min_annular_ring_mm": 0.13,
    "max_board_size_mm": [500, 400],
    "copper_weight_oz": [1, 2]
  },
  "dfm_rules": [
    { "rule_name": "track_width",   "severity": "error",   "description": "Min trace 0.15 mm",    "min": 0.15, "unit": "mm" },
    { "rule_name": "clearance",     "severity": "error",   "description": "Min spacing 0.15 mm",   "min": 0.15, "unit": "mm" },
    { "rule_name": "drill_size",    "severity": "error",   "description": "Min drill 0.25 mm",     "min": 0.25, "unit": "mm" },
    { "rule_name": "annular_width", "severity": "warning", "description": "Min annular 0.13 mm",   "min": 0.13, "unit": "mm" },
    { "rule_name": "copper_weight", "severity": "info",    "description": "1-2 oz copper",          "min": 1, "max": 2, "unit": "oz" }
  ],
  "pricing": {
    "setup_cost": 100.0,
    "per_cm2_cost": 0.04,
    "min_order_qty": 5,
    "lead_time_days": 12
  },
  "contact": {
    "phone": "+603-1234-5678",
    "email": "info@myfab.com",
    "website": "https://myfab.com"
  }
}
```

**Required fields** — every profile must include:

| Field | Type | Description |
|---|---|---|
| `fab_name` | string | Full company name |
| `slug` | string | URL-safe identifier |
| `location` | string | City or district |
| `country` | string | Country name |
| `capabilities` | object | Technical specs |
| `dfm_rules` | array | ≥5 DFM rule entries |
| `pricing` | object | Cost and lead-time info |
| `contact` | object | Phone, email, website |

See **[docs/fab-profiles.md](../docs/fab-profiles.md)** for the complete schema reference, including all `capabilities` sub-fields and supported `rule_name` values.

### 3. Validate against the schema

```bash
# Basic JSON validity check
python3 -c "import json; json.load(open('fabs/my-fab.json'))"

# Full validation (requires jsonschema)
pip install jsonschema  # if not already installed
python3 -c "
import json, jsonschema
schema = json.load(open('fabs/schema.json'))
data   = json.load(open('fabs/my-fab.json'))
jsonschema.validate(data, schema)
print('✓ Profile is valid')
"
```

### 4. Test with the MCP server

```bash
# Start the server in development mode
cd /path/to/kicad-mcp-sea
uv run src/kicad_mcp_sea/server.py

# In another terminal, trigger a DFM check with your profile:
# (Adjust the tool call for your MCP client — this is the MCP protocol JSON)
echo '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"run-dfm","arguments":{"board_path":"/path/to/board.kicad_pcb","fab_profile":"my-fab"}}}' | ...
```

Verify that:
- The profile is loaded (check server logs for `Loaded fab profile: my-fab`).
- DFM rules are applied correctly.
- Pricing and contact info render as expected.

### 5. Submit a pull request

1. Fork the repository.
2. Commit your new `fabs/my-fab.json` file.
3. Open a PR with the title `Add fab profile: <Fab Name>`.
4. In the PR description, note that you've validated the profile against `schema.json`.

That's it — no Python code, no configuration changes, no database updates.

---

## Validation Checklist

Before submitting, confirm:

- [ ] `slug` matches the filename stem exactly.
- [ ] All required fields are present (see schema).
- [ ] `dfm_rules` contains **at least 5** entries.
- [ ] The file passes `jsonschema.validate()` against `fabs/schema.json`.
- [ ] Dimensional values are in **millimetres**.
- [ ] No existing profile uses this slug.

---

## Schema Reference

The full JSON Schema lives at **[fabs/schema.json](schema.json)** (draft-07).

For a human-readable walkthrough of every field, sub-field, and accepted value, see **[docs/fab-profiles.md](../docs/fab-profiles.md)**.

---

## Questions?

Open a [GitHub issue](../.github/ISSUE_TEMPLATE/fab_profile_request.md) or ask in the discussion forum. We'd love to include your local fab!
