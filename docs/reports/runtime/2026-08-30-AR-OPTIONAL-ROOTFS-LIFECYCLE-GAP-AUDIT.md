# Agent Rocko optional rootfs lifecycle gap audit

Date: 2026-08-30

## Outcome

The selected-component ends already exist and are strong, but the bounded
composition between them does not. The missing foundation is one explicit
rootfs-component replacement authority. It must turn a reviewed optional
selection into a complete qualified portable envelope, then hand that exact
envelope to the existing native guardian. It must never mutate the running
Python installation.

This was a read-only audit. It started no process and changed no product state.

## Existing authorities

- `src/agent_rocko/optional_components.py:1051` deterministically resolves
  component dependencies, shared groups, conflicts, and expensive-work
  confirmation without executing effects.
- `src/agent_rocko/shared_dependency_graph.py:175` enforces direct CPython
  3.14.7, no venv, exact roots-lock hashes, no live mutation, and immutable
  candidate-rootfs activation.
- `packaging/linux/assemble_shared_python_graph.py:57` performs image-only
  assembly with fixed argv and `shell=False`.
- `packaging/linux/setup.sh:146` already accepts `AR_PYTHON_GROUPS`, but only
  while `AR_IMAGE_BUILD=1`.
- `packaging/build-portable.ps1:128` and `:178` produce the exact six-file
  portable product envelope.
- `src/agent_rocko/installed_product_replacement.py:393` and `:613` hash,
  approval-bind, prepare, and arm that envelope.
- The compiled guardian owns switching, health checks, stale WSL generation
  replacement, rollback, and safe mode. The serving Python process does not
  promote itself.
- `src/agent_rocko/production_self_build.py:948` already identifies the same
  remaining boundary: independently build and qualify the complete portable
  envelope, then submit it to the native guardian.

## Why qualified vLLM is not installable yet

The optional catalog qualifies vLLM 0.28.0 and the shared accelerated group,
and the foundation constraint includes `vllm==0.28.0`. However:

1. `qualified-accelerated-inference-cp314.lock` contains ten reusable Torch/
   inference roots and deliberately does not contain vLLM itself;
2. the lean base installs only the core graph;
3. `packaging/build-portable.ps1` has no selected-group/component parameter and
   invokes setup without `AR_PYTHON_GROUPS`;
4. the general component-pack manager correctly rejects
   `immutable_rootfs_replacement` as a live managed-content install;
5. no vLLM component/rootfs pack driver exists; and
6. runtime resolution correctly requires both exact installed component state
   and the actual vLLM 0.28.0 distribution/console entry point.

This is why first-run now reports vLLM as catalog-selection-ready but not
installation-ready.

## Minimal implementation tranche

1. Add a narrow qualified `python.vllm-runtime` roots lock containing
   `vllm==0.28.0`. Do not add vLLM to the shared accelerated group, because
   that would install it for TTS and Omni owners and recreate bloat.
2. Add a strict reviewed rootfs plan binding catalog fingerprint, state
   revision, selected components, shared-graph digest, exact lock hashes,
   expected active build, operation identity, and explicit approval.
3. Extend `build-portable.ps1` with bounded validated group IDs and explicitly
   pass `AR_PYTHON_GROUPS`. Accept no arbitrary command or shell fragment.
4. Bind the resulting shared-graph build receipt and selected components into
   candidate-envelope metadata, then reuse the existing portable qualification.
5. Reuse `InstalledProductReplacementAuthority.prepare/arm`. Leave switch,
   WSL replacement, health, and rollback entirely with the compiled guardian.
6. Reconcile durable component state only after the immutable rootfs manifest
   and exact runtime environment are proven. Because WSL replacement preserves
   `/var/lib`, startup must not confuse present packages with absent component
   state. Deselect/removal and rollback use the same rebuild-and-reconcile path.

## Focused verification required

- vLLM narrow-runtime plus accelerated-group planning and deduplication;
- roots-lock tamper refusal, image-only execution, no venv/live mutation;
- reviewed-plan digest, stale state/active build, replay, confirmation, unknown
  identifiers, and fixed-command-only execution;
- portable-builder selected-group propagation while the default build remains
  lean and excludes vLLM;
- exact vLLM 0.28.0 distribution and console-entry resolution;
- existing guardian candidate drift, approval mismatch, replay, and competing
  pending replacement cases; and
- startup state reconciliation after promotion, rollback, and lean replacement.

No GPU, model, network, WSL, installation, build, daemon, listener, or UI work
was performed for this audit.

## 2026-08-31 implementation follow-up

The audited composition gap is now closed in source. Read
`docs/reports/runtime/2026-08-31-AR-OPTIONAL-ROOTFS-LIFECYCLE-CLOSURE.md` for the fixed builder
request/receipt, exact immutable evidence, independent qualification,
installed-product/native-guardian handoff, and proof-before-state
reconciliation contract, including lean reversal and qualified rollback.

That follow-up did not run or qualify a real portable build; the current
installed generation is unchanged.
