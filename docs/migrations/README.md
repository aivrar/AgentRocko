# Donor migration evidence index

This directory retains source audits and migration evidence for folding TQ,
Omni Studio, TTS Server, and the Linux Video Maker Editor into one Agent Rocko
product. The old F0 template remains historical scaffolding; it is not the
current UI transfer authority.

## Current integrated UI record

Read `2026-09-01-AR-FULL-UI-INTEGRATION-AND-QUALIFICATION.md` for the current
53-route unified UI, nine themes, exact application controls, honest backend
limits, focused adaptation evidence, and the still-pending final Playwright
gate. Concrete AR route mounts do not by themselves make an entire donor
surface `mount_ready`; the exact control-transfer ledger remains the authority
for that separate parity claim.

## Current UI audits

| Donor | Source audit | Current UI state |
| --- | --- | --- |
| TQ | `2026-08-29-TQ-UI-DONOR-AUDIT.md` | Qualified behavior redistributed into AR routes; whole donor surface not claimed mount-ready |
| Omni Studio / ComfyUI | `2026-08-29-OMNI-UI-DONOR-AUDIT.md` | Qualified behavior redistributed into AR routes; optional/native gaps remain explicit |
| TTS Server | `2026-08-29-TTS-UI-DONOR-AUDIT.md` | Qualified behavior redistributed into Speech, Media, Models, and Operations |
| Linux VME | `2026-08-29-VME-UI-DONOR-AUDIT.md` | Linux project/editor controls mounted; separate Windows VME remains excluded |

The separate VME Windows build is excluded. Source audit means that controls,
routes, parameter families, defects, resource behavior, and AR destinations
were inspected. It does not mean browser behavior, GPU inference, or a donor
UI transfer was qualified.

## Machine-readable transfer authority

The current surface ledger is
`../../config/migration/ui-control-transfer-ledger.json`, validated by
`../../contracts/migration/ui-control-transfer-ledger.schema.json` and
`../../tests/foundation/test_ui_control_transfer_ledger.py`.

Every surface is presently `mount_ready: false`. Before that can change, every
preserved control needs an exact selector-to-contract record, correct scope and
defaults, request/response mapping, progress/cancel/recovery semantics,
resource cleanup rules, and qualification evidence. A missing or silently
dropped parameter fails the gate.

## Guardrails

- Never copy four donor controllers into the browser and let their polling,
  caches, jobs, or state authorities run side by side.
- No secret, bearer token, or live private endpoint belongs in an audit or
  transfer record.
- Keep durable state server-owned and use bounded, revisioned projections.
- Record preserve, improve, unify, optional-pack, compatibility, or retire
  decisions explicitly.
- Do not call fixture-backed dashboards live or source-wired model paths
  qualified without the required evidence.
