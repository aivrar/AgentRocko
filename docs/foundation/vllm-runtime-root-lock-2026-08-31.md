# Narrow vLLM runtime-root lock

Date: 2026-08-31

## Outcome

Agent Rocko now records the optional vLLM package root separately from the
shared accelerated-inference substrate. The exact lock is
`packaging/linux/requirements/qualified-vllm-runtime-cp314.lock`; it contains
only `vllm==0.28.0` and has SHA-256
`6f2c9ef7009c224761fd2772c9a995e32168fb1c2d7b3da821897486889ebcf0`.
That version was already present in the qualified CPython 3.14.7 foundation
and its no-model import/platform evidence is retained in
`docs/qualification/2026-08-27-shared-ml-vllm-cp314.json`.

`config/product/shared-python-graph.json` and
`config/product/optional-components.json` now agree on the qualified
`python.vllm-runtime` identity. Its only owner is `inference.vllm`. Selecting
that component requires both `python.accelerated-inference` and the narrow
runtime group, so common Torch/Transformers roots stay shared while the vLLM
package itself is not assigned to TTS, Omni, VME, or another component.

## Lean and lifecycle boundary

The default portable setup continues to install only
`qualified-core-cp314.lock`. It neither selects `AR_PYTHON_GROUPS` nor names
the vLLM runtime lock, and every optional component remains
`default_installed: false`. Therefore the lean core contains no vLLM root.

This tranche is metadata and reviewed-build input only. It performed no pip,
network, WSL, portable image, model, GPU, process, guardian, or installed-state
operation. Reviewed selection is not yet connected to builder invocation,
portable-envelope metadata, guardian submission/promotion, rollback, or state
reconciliation. The narrow lock also does not claim weighted model execution
or final GPU-stack qualification.
