# Agent Rocko optional rootfs review and group plumbing

Date: 2026-08-31

## Outcome

The first bounded part of the optional immutable-rootfs lifecycle now exists.
Agent Rocko can create and approval-bind an exact no-effect review for a
qualified Python component selection, and the portable builder can accept a
bounded list of shared Python group identifiers as fixed process arguments.

This does **not** yet make a component installable. The reviewed request is not
connected to the portable builder, candidate qualification, installed-product
replacement authority, native guardian, or component-state reconciliation.

## Implemented authority

`src/agent_rocko/rootfs_component_replacement.py` now provides:

- canonical review and request digests;
- catalog fingerprint, installed-state revision/change-token, active-build,
  operation, selection, dependency, shared-graph, and exact-lock binding;
- explicit expensive-work confirmation plus separately expiring exact-review
  approval;
- stale active-build/state/lock refusal and exact idempotent replay/conflict
  handling;
- real-root/parent/leaf checks that reject symbolic links and Windows
  junctions; and
- a durable host handoff containing fixed repository-relative lock identities
  and opaque request identity, while reporting no command, image, replacement,
  or promotion effect.

Every selected Python component must be represented by exactly one narrow,
qualified graph group owned only by that component. Its component source must
be that group's exact one-root lock, and the root requirement version must
equal the component target version. This prevents a reusable dependency group
from being mistaken for the selected engine itself.

The initial review correctly rejected `inference.vllm` while it named only
`python.accelerated-inference`: that group contains reusable Torch/inference
roots, not the engine root. The bounded follow-up has now added the exact
single-root `python.vllm-runtime` group, owned only by `inference.vllm`, with
the 13-byte `vllm==0.28.0` lock and SHA-256
`6f2c9ef7009c224761fd2772c9a995e32168fb1c2d7b3da821897486889ebcf0`.
The real product graph therefore passes reviewed selection only when both the
shared accelerated group and the narrow runtime group are present. The lean
default still selects neither group.

## Portable builder boundary

`packaging/build-portable.ps1` now accepts `-PythonGroups` with these rules:

- at most 32 identifiers;
- lowercase `python.*` identifiers only;
- no duplicates;
- deterministic sorting;
- a comma-joined value passed as the single explicit
  `AR_PYTHON_GROUPS=<value>` argument to `env` before the fixed `bash` and
  `setup.sh` arguments; and
- no `AR_PYTHON_GROUPS` argument for the lean default.

The builder accepts no command text or shell fragment from this input.
`-StageOnly` with a nonempty group selection fails before staging because a
source-only stage cannot truthfully activate an immutable rootfs graph.

## Verification

The independent combined CPU/static check passed **35 tests** across:

- `tests/foundation/test_rootfs_component_replacement.py`;
- `tests/packaging/test_rootfs_component_selection.py`;
- `tests/foundation/test_shared_dependency_graph.py`; and
- `tests/packaging/test_portable_contract.py`.

Ruff is clean for the new authority and focused tests. No WSL distribution,
portable image, process, network request, package install, GPU/model operation,
venv, second Python, guardian transaction, or UI work was started.

The narrow vLLM follow-up passed **106 focused tests with 1 expected skip**
across graph/catalog schemas, reviewed selection, runtime resolution, portable
contracts, component services, and adjacent TTS/VME/Omni dependency
inventories. An independent local subset then passed **88 tests**, and Ruff
remained clean. See
`docs/foundation/vllm-runtime-root-lock-2026-08-31.md` for the exact lock and
single-owner evidence.

## Still required

1. Connect an approved durable request to one fixed portable-builder
   invocation and bind the request, graph receipt, selected components, and
   exact locks into candidate-envelope metadata.
2. Run the existing independent portable qualification on that envelope.
3. Submit the exact qualified envelope through
   `InstalledProductReplacementAuthority`; leave switching, health, rollback,
   and safe mode with the compiled guardian.
4. Reconcile durable optional-component state only after exact immutable
   rootfs/runtime proof, including rollback and lean-replacement reversal.

Read this report together with
`docs/reports/runtime/2026-08-30-AR-OPTIONAL-ROOTFS-LIFECYCLE-GAP-AUDIT.md`. The earlier audit
describes the complete lifecycle; this report closes only its reviewed-plan
and selected-group argument portions.

## 2026-08-31 lifecycle closure follow-up

The four composition items above are now implemented in source. The fixed
request/receipt path, immutable installed-root evidence, independent
qualification contract, separate installed-product replacement approval,
native-guardian handoff, startup reconciliation, lean reversal, and qualified
rollback projection are described precisely in
`docs/reports/runtime/2026-08-31-AR-OPTIONAL-ROOTFS-LIFECYCLE-CLOSURE.md`.

This updates the implementation status, not the qualification status of a real
portable generation. No WSL/rootfs build, install, promotion, service, model,
GPU, network, port, or UI work was performed by the closure tranche.
