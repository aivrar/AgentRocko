# ADR 0014: Opt-in component catalog, planning, and installed state

Date: 2026-08-27

Status: accepted and initially implemented

## Context

The donor applications provision expensive capabilities differently. TQ setup
eagerly installs vLLM, builds four llama.cpp variants, and provisions Codex and
Grok runtimes. Omni setup creates a venv and installs ComfyUI, Audio Lab, and
ACE-Step in one broad transaction. TTS has one shared venv plus 20 individually
selectable model installers, several of which create package override trees.

Those donor behaviors are useful evidence, but copying them would violate AR's
lean base, one direct CPython 3.14.7 runtime, opt-in cost visibility, and shared
dependency policy. AR needs one authority that can say what is optional, what
is installed, what needs an update, what can share dependencies, and what is
not yet safe to install before any UI or command runner starts expensive work.

## Decision

AR owns a strict product catalog at
`config/product/optional-components.json`. Every catalog component has
`default_installed: false` and declares:

- a stable ID, kind, capabilities, dependencies, and conflicts;
- its install method and whether native build work is required;
- a pinned or explicitly checked target and qualification status;
- the direct-Python, native-executable, or shared-Node compatibility boundary;
- shared dependency-group references;
- bounded download, install, and build estimates, with `null` preserving
  unknown cost instead of inventing precision;
- whether explicit expensive-work confirmation is required.

The initial catalog contains vLLM, stock/Buun/Rotor/Prism llama.cpp, Codex CLI,
Grok CLI, Omni core/ComfyUI/Audio Lab/ACE-Step, TTS core, and all 20 TTS donor
engine choices. Exact donor pins are retained only as provenance. A target or
shared group marked `pending_ar_qualification` is blocked by the planner; a
donor pin alone never becomes permission to install into AR.

Shared dependency groups use `install_scope: shared_once`. Planning expands
component dependencies in topological order and emits each compatible shared
group once even when several selected components use it. This is the authority
for avoiding duplicate dependency trees; it does not pretend known donor
conflicts have already been solved.

`OptionalComponentPlanner` is side-effect free. It emits install, update,
unchanged, or blocked-unqualified actions, known totals and unknown cost counts,
explicit build/update requirements, and an expensive-work confirmation gate.
Its output states `executes_commands: false`. A later executor must consume a
confirmed, still-current plan rather than recomputing silently.

`OptionalComponentStateAuthority` owns bounded installed state at
`/var/lib/agent-rocko/components/installed-state.json` in the Linux product.
It uses strict JSON, atomic replace, file and directory sync, thread and
cross-process locking, monotonically increasing revision CAS, a catalog
fingerprint, and exact installed version/ref records for components and shared
groups. State mutation and plan creation integrate with `OperationDebugLog`.

The contracts are:

- `contracts/product/optional-component-catalog.schema.json`;
- `contracts/product/optional-component-state.schema.json`.

## Current artifact boundary

The already-promoted immutable rootfs predates this decision. Its qualified
foundation lock includes vLLM 0.28.0 and other dependency candidates that the
future lean-base design now classifies as optional. That artifact remains valid
as historical qualification evidence, but it is not proof that the opt-in
layout has been packaged. The next deliberate rootfs rebuild must remove
optional payloads from the base recipe, install them only through qualified
component transactions, and repeat relocated lifecycle qualification.

No venv or second Python was introduced. No donor installer was copied or run.
No component command, build, download, update, or model acquisition is executed
by this slice.

## Consequences

- First-run and later settings UI can consume one backend plan rather than
  embedding install rules or opening donor ports.
- Unknown compatibility and cost remain visible blockers instead of hidden
  fallbacks.
- Installing several compatible capabilities can reuse one dependency group.
- Exact installed versions survive restart and expose required updates before
  execution.
- A catalog change is detectable from its SHA-256 fingerprint.
- Transaction execution, progress streaming, rollback, content acquisition,
  update discovery, and base-image slimming remain separate backend gates.
- No UI is introduced. The user must be notified before UI implementation.

## Verification

Focused tests validate both JSON schemas, the direct-Python/no-default-venv
policy, full requested component inventory, strict fields and references,
cycle/conflict rejection, dependency expansion, shared-group deduplication,
unknown estimates, expensive-work confirmation, qualification blockers,
install/update/unchanged visibility, atomic restart persistence, revision CAS,
concurrent same-revision exclusion, fail-closed state validation, operation-log
events, and secret redaction.
