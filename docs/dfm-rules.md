# DFM Rules

> Design for Manufacturing rules engine: how kicad-mcp-sea checks your PCB against fab capabilities.

## Overview

The DFM (Design for Manufacturing) engine compares every DRC violation from your KiCad board against a target fab's capability profile. Each check produces a deterministic pass/warning/fail verdict based on numerical thresholds. No AI, no randomness, no file writes.

## Rule Types

The engine recognises five rule types, each mapped from a KiCad DRC violation category to a fab profile threshold.

### 1. Track Width (`track_width`)

**What it checks**: The width of copper traces on the board.

**IPC Standard**: IPC-2221 (Generic Standard on Printed Board Design) Section 9.2 — conductor width requirements based on current carrying capacity.

**How it works**: If the board contains a trace narrower than the fab's `min_trace_mm`, the rule fails.

```
Board min trace: 0.15 mm
Fab limit:       0.2032 mm
Result:          FAIL — trace is below fab capability
```

**Typical error message**: "Track width 0.12 mm on layer F.Cu is below the minimum of 0.2032 mm."

### 2. Clearance (`clearance`)

**What it checks**: The spacing between copper features (trace-to-trace, trace-to-pad, pad-to-pad).

**IPC Standard**: IPC-2221 Section 9.3 — electrical clearance based on voltage differential.

**How it works**: If the board has any copper-to-copper gap smaller than the fab's `min_space_mm`, the rule fails.

```
Board min clearance: 0.10 mm
Fab limit:           0.2032 mm
Result:              FAIL — spacing is below fab capability
```

**Typical error message**: "Clearance 0.08 mm between track (GND) and track (VCC) on layer F.Cu is below the minimum of 0.2032 mm."

### 3. Drill Size (`drill_size`)

**What it checks**: The finished hole diameter of vias and pads.

**IPC Standard**: IPC-2221 Section 12 — hole size requirements. IPC-7351 (Land Pattern Standard) specifies pad/hole ratios for different component classes.

**How it works**: If the board specifies a drill smaller than the fab's `min_drill_mm`, the rule fails.

```
Board min drill: 0.20 mm
Fab limit:       0.30 mm
Result:          FAIL — drill is below fab capability
```

**Typical error message**: "Drill diameter 0.20 mm for via (net GND) is below the minimum of 0.30 mm."

### 4. Annular Width (`annular_width`)

**What it checks**: The width of the copper ring around a drilled hole (the pad minus the hole).

**IPC Standard**: IPC-6012 (Qualification and Performance Specification for Rigid PCBs) Section 3.3 — minimum annular ring requirements for Class 1/2/3 boards.

**How it works**: If the annular ring (pad diameter minus hole diameter, divided by 2) is smaller than the fab's `min_annular_ring_mm`, the rule flags a warning.

```
Pad diameter:  0.60 mm
Hole diameter: 0.30 mm
Annular ring:  0.15 mm
Fab limit:     0.15 mm
Result:        PASS — meets minimum annular ring
```

**Typical error message**: "Annular ring width 0.10 mm for pad of R1 on layer F.Cu is below the minimum of 0.15 mm."

### 5. Copper Weight (`copper_weight`)

**What it checks**: The thickness of the copper foil used on board layers.

**IPC Standard**: IPC-2221 Section 8 — copper foil weight classifications (1 oz = 35 µm, 2 oz = 70 µm).

**How it works**: If the board's copper weight falls outside the fab's available range (`copper_weight_oz` array), the rule flags a warning or info.

```
Board copper: 4 oz
Fab range:    1-2 oz
Result:       FAIL — copper weight not available
```

**Typical error message**: "Board requires 4 oz copper but fab supports 1-2 oz. Consider using a different fab."

## How Rules Map to Fab Profiles

Each fab profile in `fabs/*.json` defines a `dfm_rules` array. Each rule entry specifies:

| Field | Example | Meaning |
|-------|---------|---------|
| `rule_name` | `"track_width"` | One of the 5 recognised types |
| `severity` | `"error"` | `"error"`, `"warning"`, or `"info"` |
| `description` | `"Min trace 0.15 mm"` | Human-readable rule |
| `min` | `0.15` | Minimum value (mm, oz, etc.) |
| `max` | `2.0` | Maximum value (where applicable) |
| `unit` | `"mm"` | Unit of measurement |

The DFM engine cross-references DRC violations against these rules by matching the violation type to `rule_name`:

```python
_DRC_TYPE_TO_RULE = {
    "track_width":    "track_width",
    "clearance":      "clearance",
    "drill_size":     "drill_size",
    "annular_width":  "annular_width",
    "copper_weight":  "copper_weight",
}
```

When a DRC violation matches a rule, the engine compares the measured value against the rule's `min`/`max` thresholds and returns a structured verdict:

```json
{
  "type": "track_width",
  "rule_name": "track_width",
  "severity": "error",
  "status": "fail",
  "detail": "Track width 0.12 mm on layer F.Cu (net VCC) is below minimum of 0.2032 mm"
}
```

## IPC Standards Reference

| Rule Type | Primary Standard | Section |
|-----------|-----------------|---------|
| Track Width | IPC-2221 | 9.2 Conductor Definition |
| Clearance | IPC-2221 | 9.3 Conductor Spacing |
| Drill Size | IPC-2221, IPC-7351 | 12. Hole Size, Land Pattern |
| Annular Width | IPC-6012 | 3.3 Plating Thickness |
| Copper Weight | IPC-2221 | 8. Copper Foil |

## Fab Profile Integration

Fab profiles define per-rule thresholds in the `capabilities` object and the `dfm_rules` array. See [docs/fab-profiles.md](fab-profiles.md) for the full schema.

The DFM engine loads profiles from `fabs/` directory. If a profile lacks a specific rule, the engine falls back to the fab's `capabilities` values for that check.

```mermaid
graph LR
    A[Board File] --> B[BoardReader]
    B --> C[DRC Violations]
    C --> D[DFMEngine]
    E[Fab Profile] --> D
    D --> F[Verdicts: pass/warn/fail]
```

## Complete Example

Given a board with these DRC violations:

```json
{
  "drc_violations": [
    {"type": "track_width", "layer": "F.Cu", "net": "VCC", "measured": 0.12, "limit": 0.2032},
    {"type": "clearance", "layer": "F.Cu", "net": "GND-VCC", "measured": 0.08, "limit": 0.2032}
  ]
}
```

And a fab profile with:

```json
{
  "dfm_rules": [
    {"rule_name": "track_width", "severity": "error", "min": 0.2032, "unit": "mm"},
    {"rule_name": "clearance", "severity": "error", "min": 0.2032, "unit": "mm"}
  ]
}
```

The engine produces:

```json
{
  "summary": {"pass": 0, "warning": 0, "fail": 2, "info": 0},
  "violations": [
    {"type": "track_width", "severity": "error", "status": "fail",
     "detail": "Track width 0.12 mm on layer F.Cu (net VCC) is below minimum of 0.2032 mm"},
    {"type": "clearance", "severity": "error", "status": "fail",
     "detail": "Clearance 0.08 mm between net GND and net VCC on layer F.Cu is below minimum of 0.2032 mm"}
  ]
}
```

## Extending Rules

To add a new rule type:

1. Add the rule name to `_DRC_TYPE_TO_RULE` in `src/kicad_mcp_sea/dfm_engine.py`.
2. Add the corresponding fab capability key to `_DFM_RULE_TO_CAP_KEY`.
3. Add a recommendation template in `src/kicad_mcp_sea/fab_report.py`.
4. Update the fab profile schema in `fabs/schema.json`.
5. Update existing fab profiles to include the new rule.

No changes to the MCP tool interface are needed since run_dfm is a generic tool that operates on whatever rules the profile defines.
