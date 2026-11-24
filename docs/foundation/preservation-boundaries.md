# F0 preservation boundaries for runtimes

> Historical F0 record only. ADR 0010 and `CURRENT-USER-DIRECTIVES.md`
> supersede this file for final product topology. In particular, four permanent
> runtime islands, separate default Python environments, and the VME Windows
> build are not requirements of the unified Agent Rocko Linux distro.

## Immutable runtime boundaries

F0 must preserve the current runtime isolation of the suite.

- TQ process, Omni process, TTS process, and Video Maker/VME process remain separate and must not be collapsed into one supervisor in F0.
- TQ Python/runtime environment, Omni environment, TTS environment, and Video Maker/VME Windows environment remain separate and must not be merged in F0.
- TQ VHDX/ext4 image, Omni VHDX/ext4 image, TTS VHDX/ext4 image, and Video Maker/VME VHDX/ext4 image remain isolated in F0.
- No migration path in F0 assumes shared process memory, shared package interpreter state, or shared writable boot-time state across these boundaries.

## Integration contract for F0

- Interoperability should occur only through explicit boundaries.
- Processes must interact through defined interfaces (e.g., bridge endpoints and registry contracts) rather than through environment sharing.
- Any cross-cutting orchestration in F0 should preserve these boundaries unless explicitly changed by a later phase.

## F0 exclusions (do not infer)

- Environment merging across TQ, Omni, TTS, or Video Maker/VME is excluded.
- Consolidated VHDX layout is excluded.
- Cross-runtime shared writable storage beyond explicitly listed exchange channels is excluded until a later phase.

## Restartable review boundary

- A sole worker identity is durably bound to its assignment and survives a checkpoint round trip.
- Completion is a separate boundary: an immutable independent review verdict must bind that worker, assignment, authoritative verification receipt, and the exact current evidence identifiers.
- The operation driver checkpoints the complete frozen path atomically after every successful transition; recovery reconstructs only through the path serialization contract.

## Unresolved facts

These facts are intentionally unresolved because no source evidence was provided in this assignment:

- Whether any F0 tooling currently requires temporary helper state outside the stated boundaries.
- The final operator sequence for cold-starting each process after boundary-preserving deployment.
- Any concrete non-boundary F0 acceptance artifacts beyond this document set.
