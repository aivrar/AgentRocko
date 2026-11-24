# ADR 0001: Runtime isolation and typed adapters as the F0 integration boundary

## Status

Superseded for final product topology by
`0010-agent-rocko-product-identity-linux-distro-and-ingress.md`.

Retained as a historical F0 construction decision. Its typed-boundary lessons
remain useful, but its mandatory four-runtime isolation and VME Windows
assumptions must not direct the unified Agent Rocko distro build.

## Context

- TQ, Omni, TTS, and Video Maker/VME are required to operate as a single suite.
- Current packaging and runtime evidence shows distinct Python/environment constraints and operational patterns.
- F0 is constrained to a minimal, non-disruptive integration path.

## Decision

- F0 integration is **adapter-first**:
  - All component-to-component interaction in F0 uses typed adapter contracts.
  - No component is allowed to reach into another component’s internal runtime for direct process or environment coupling.
  - Boundaries are preserved at typed interface boundaries (ports/protocol/schema contracts), not by shared process internals.
- Runtime isolation is mandatory in F0:
  - TQ runtime + control plane remains in its own process and environment.
  - Omni runtime remains in its own process and environment.
  - TTS runtime remains in its own process and environment.
  - Video Maker/VME runtime remains in its own process and environment.
  - Each remains on an isolated VHDX/ext4 storage unit in F0.

## Explicit F0 exclusions

- Environment merging is rejected for F0.
- VHDX consolidation is rejected for F0.
- TTS relocation (moving TTS runtime into another app’s environment/storage/process) is rejected for F0.
- Runtime control consolidation (single control process replacing current model separation) is rejected for F0.
- Unified-UI work is rejected for F0.

## Rejected alternatives

- Merge runtimes and expose one common process/venv for all apps in F0.
- Remove adapter contracts in favor of direct runtime coupling.
- Replace explicit boundaries with a unified control/UI layer in F0.

## Unresolved facts

This ADR does not infer unknown implementation details. The following remain unresolved pending additional sources:

- Final port-level mapping details for cross-app calls in F0.
- Exact release-readiness criteria for each adapter contract.
- Any migration ordering dependencies that are not explicitly captured in the current suite documentation.
