# Fab Profiles

> Extensible, no-code factory profiles for KiCad MCP SEA.

A **fab profile** is a standalone JSON file that describes a PCB fabrication house's capabilities, DFM rules, pricing, and contact info. Profiles live in `fabs/` and are loaded by filename — adding a new fab is as simple as dropping a new `*.json` file.

---

## Schema

Every fab profile must conform to `fabs/schema.json` (JSON Schema draft-07). The schema defines these top-level fields:

| Field | Type | Required | Description |
|---|---|---|---|
| `fab_name` | string | yes | Full company name |
| `slug` | string | yes | URL-safe identifier (`[a-z0-9]+(-[a-z0-9]+)*`) |
| `location` | string | yes | City or district |
| `country` | string | yes | Country name |
| `capabilities` | object | yes | Technical specs (see below) |
| `dfm_rules` | array | yes | DFM rule list (≥5 entries) |
| `pricing` | object | yes | Cost and lead-time info |
| `contact` | object | yes | Phone, email, website |

### `capabilities`

| Field | Type | Description |
|---|---|---|
| `max_layers` | integer | Maximum PCB layer count |
| `min_trace_mm` | number | Minimum trace width (mm) |
| `min_space_mm` | number | Minimum copper clearance (mm) |
| `min_drill_mm` | number | Minimum drill diameter (mm) |
| `min_annular_ring_mm` | number | Minimum annular ring width (mm) |
| `max_board_size_mm` | [number, number] | Max dimensions `[width, height]` (mm) |
| `copper_weight_oz` | number[] | Available copper weights (oz/ft²) |

### `dfm_rules`

An array of rule objects. Each rule must have one of these **rule_name** values:

| rule_name | Description |
|---|---|
| `track_width` | Minimum trace/line width |
| `clearance` | Minimum copper-to-copper spacing |
| `drill_size` | Minimum finished hole diameter |
| `annular_width` | Minimum pad annular ring |
| `copper_weight` | Available/internal copper weight limits |

Each rule object:

| Field | Type | Required | Description |
|---|---|---|---|
| `rule_name` | string | yes | One of the 5 recognised types |
| `severity` | string | yes | `"error"`, `"warning"`, or `"info"` |
| `description` | string | yes | Human-readable explanation |
| `min` | number | no | Numeric minimum for this rule |
| `max` | number | no | Numeric maximum for this rule |
| `unit` | string | no | Unit for the values (e.g. `"mm"`, `"oz"`) |

### `pricing`

| Field | Type | Description |
|---|---|---|
| `setup_cost` | number | One-time tooling / setup fee |
| `per_cm2_cost` | number | Cost per cm² of board area |
| `min_order_qty` | integer | Minimum board quantity per order |
| `lead_time_days` | integer | Typical turnaround (working days) |

### `contact`

| Field | Type | Format | Description |
|---|---|---|---|
| `phone` | string | — | Phone number with country code |
| `email` | string | email | Sales or inquiry address |
| `website` | string | uri | Company website URL |

---

## Adding a New Fab

1. **Create a JSON file** in `fabs/` named after the fab slug, e.g. `fabs/my-fab.json`.

2. **Fill in the fields** following the schema. Use an existing profile as a template.

3. **Validate** against the schema:

   ```bash
   # Check basic JSON validity
   python3 -c "import json; json.load(open('fabs/my-fab.json'))"

   # Validate against schema (requires jsonschema library)
   pip install jsonschema  # if not already installed
   python3 -c "
   import json, jsonschema
   schema = json.load(open('fabs/schema.json'))
   data   = json.load(open('fabs/my-fab.json'))
   jsonschema.validate(data, schema)
   print('✓ Profile is valid')
   "
   ```

4. **Commit** the new file. No code changes needed — profiles are auto-discovered.

---

## Example: Minimal Profile

```json
{
  "fab_name": "Example PCB Co",
  "slug": "example-pcb",
  "location": "Shah Alam",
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
    { "rule_name": "track_width",     "severity": "error",   "description": "Min trace 0.15 mm", "min": 0.15, "unit": "mm" },
    { "rule_name": "clearance",       "severity": "error",   "description": "Min spacing 0.15 mm", "min": 0.15, "unit": "mm" },
    { "rule_name": "drill_size",      "severity": "error",   "description": "Min drill 0.25 mm",    "min": 0.25, "unit": "mm" },
    { "rule_name": "annular_width",   "severity": "warning", "description": "Min annular 0.13 mm",  "min": 0.13, "unit": "mm" },
    { "rule_name": "copper_weight",   "severity": "info",    "description": "1-2 oz copper",       "min": 1, "max": 2, "unit": "oz" }
  ],
  "pricing": {
    "setup_cost": 100.0,
    "per_cm2_cost": 0.04,
    "min_order_qty": 5,
    "lead_time_days": 12
  },
  "contact": {
    "phone": "+603-1234-5678",
    "email": "info@examplepcb.com",
    "website": "https://examplepcb.com"
  }
}
```

---

## Notes

- Profiles are pure JSON — no Python, no database, no config file edits.
- The `slug` field must match the filename stem (e.g. `guh` ↔ `fabs/guh.json`).
- All dimensional values are in **millimetres** unless stated otherwise.
- Currency is generally MYR but the schema does not enforce this; document your convention.
