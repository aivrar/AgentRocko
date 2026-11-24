# C832: uncertain Omni requests and accurate input discovery

The full R01-R26 creative operation remains open. This source batch closes shadow finding SA-UI-RESOURCE-01 and corrects two public modality claims; no model, package build, installation or activation is part of this receipt.

## Behavior

The mounted Omni generation panel now treats every retained generation as unsettled until a matching authoritative terminal status clears it. Losing both the generation acknowledgement and the subsequent status response no longer allows a successful dry-run to enable a second generation or overwrite the original IDs. Both the button and its event handler enforce this. An unrelated completed-operation response cannot settle the original. Confirmed resource waits keep C831's exact manual replay; unknown outcomes are never automatically retried. The retained operation ID, status controls and a clear pending-outcome notice remain visible. This is mounted-panel continuity, not persistence across reloads.

Nemotron Nano Omni and Qwen3 Omni discovery now advertise text/image only, matching all their current public input schemas and the private worker's explicit audio/video refusal. This removes an unsupported claim; it does not remove a functioning modality or add a new engine implementation. Other engines and operation modes are unchanged.

## Verification and self-audit

- The new lost-acknowledgement/status-failure regression fails against C831, then passes after the fix. It also exercises a stale click, unrelated terminal status, preservation of both original IDs, and a new identity only after matching settlement.
- Both cross-layer catalog/schema cases fail on the original metadata and pass with the correction.
- Final affected suites: 37 UI cases and 21 Python catalog/service cases pass. No full-suite rerun or repeated generation.
- Source proof preserves every unchanged line byte. No dependencies, pyproject.toml, permission/action sets, API schema or historical tool definitions changed.
- C831's known-resource-wait tests remain passing. The completed old receipt is unchanged; this is a new correction.

The running source/backend and browser were started before this edit; no loaded-version or native retry qualification is claimed here. MiniMax's UI-authorized content download continues independently. MiniCPM speech remains quality-unqualified; no blind dependency change or repeated speech generation is justified by the shadow source review. P5 missing AnyGPT is a generic missing-pack scenario, not the original missing-SFX scenario. P9 exposed hosted capability but found no saved provider key; configured no-network billing still needs its own scoped evidence.

Audit input: shadow_auditor/mail_archive/main_coder_read/for_main_coder_20261009_141441.md and shadow_auditor/2026-10-09_full_closure_preflight/FULL_CLOSURE_AND_MINICPM_SOURCE_AUDIT.md, fully read and exact archived. Logs and originals are in this packet. Continue the full larger operation.

