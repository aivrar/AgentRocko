# ADR 0033: Distinct Omni engine catalog and placement truth

Date: 2026-08-28  
Status: accepted, qualified with limits

## Context

The Omni donor is not one interchangeable inference engine. Its current source
and operational reports describe dedicated single-device workers, compatible
standalone Hugging Face sharding, component placement, staged execution,
independent replicas, and explicit CPU offload. Audio Lab and ACE-Step also
expose broad but different operation surfaces. Flattening these behaviors into
one `devices` field would discard working semantics and repeat known failures.

The donor runtime, model weights, mutable environment, gateway, and ports are
not Agent Rocko architecture. They remain read-only evidence. This decision is
based on `04-Omni_Studio.md`, `appendices/OMNI-COMPLETE.md`, Sections 26-29 of
`docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, the current donor server source, and the two
dated Omni operational/future-enhancer reports named there.

## Decision

Agent Rocko owns a strict packaged Omni engine catalog and one authenticated
`omni.manage` application service.

- Twelve current engine families and their donor variant identities are
  inventoried in `config/product/omni-engines.json`.
- Catalog reads and engine discovery do not observe GPUs or load weights.
- Placement analysis observes current stable NVIDIA identities and host memory
  through trusted providers. Remote payloads cannot spoof device state.
- Dedicated workers accept only single-device placement. Standalone compatible
  engines may request their own sharding mode. Component split, staged work,
  replicas, and CPU offload remain separate named mechanisms.
- An otherwise valid placement is not execution readiness. Adapter transfer,
  optional-component installation, current hardware pressure, and engine-
  specific blockers remain separate facts.
- MOSS incompatibility evidence triggers compatibility-exception review. It
  does not preauthorize a venv or second Python.
- Audio Lab and ACE-Step modes remain engine-specific declarations; they are
  not flattened into generic workflow fields.

The catalog is bounded, versioned, installed with the distro, and validated
without importing donor code. Runtime adapters will be added only with their
real optional component, lifecycle, operation, artifact, and qualification
evidence.

## Consequences

The product can present one Models and Engines surface later without lying
about how different engines use resources. The current implementation is a
real discovery and placement-control slice, not proof that all twelve engines
are installed or executable. No model, GPU, donor environment, public port,
venv, or visual UI was added by this decision.

## Verification boundary

Unit and schema tests cover complete family/variant inventory, duplicate and
invalid catalog rejection, no-observation discovery, trusted resource
observation, single-device rejection, compatible sharding, component split,
and absent adapter/component blockers. Live engine execution and output review
remain per-adapter gates.
