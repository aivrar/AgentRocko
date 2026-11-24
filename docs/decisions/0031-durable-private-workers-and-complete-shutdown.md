# ADR 0031: Compose private workers with exact containment and H2 cleanup

- Status: accepted
- Date: 2026-08-28

## Context

Agent Rocko already had a pure listener-lease state machine, exact distro
process containment, H2 resource leases, a TTS runtime supervisor, and a
dedicated MiniMax worker supervisor. They were individually useful, but the
engine supervisors still selected fixed loopback ports and recorded processes
without one durable worker generation tying reservation, readiness, heartbeat,
restart reconciliation, resource ownership, and release together. Whole-
distro shutdown could kill contained processes, but it did not always prove
that private listener and H2 records were also clear.

Creating another process manager, copying H2 state into a worker table, or
letting each donor server publish itself would create competing authority.

## Decision

`PrivateWorkerLifecycleAuthority` composes the existing immutable listener
transitions and `DistroProcessContainment` in one durable SQLite worker
registry. It does not replace either authority. Every worker generation has an
exact definition, listener lease, holder, operation, process incarnation,
readiness evidence, heartbeat, lifecycle state, cleanup state, and failure
code. Port reservation happens before spawn; a listener becomes discoverable
only after the exact contained process passes its declared readiness probe.

The lifecycle state vocabulary distinguishes reservation, live process,
readiness, loading, residency, busy work, draining, unloading, stopping,
degradation, quarantine, failure, stopped state, and verified cleanup. Illegal
transitions, stale generations, command reuse with different input, duplicate
component processes, occupied ports, stale readiness, and ambiguous restart
identity fail closed. Internal command replay retention is bounded.

A plain heartbeat thread renews the listener lease only while both the exact
process incarnation and adapter probe remain healthy. Repeated probe or renewal
failure marks the worker degraded and stops advertising it. On process restart,
persisted readiness is demoted. A process is adopted only when its PID start
token, component cardinality, listener generation, and current readiness all
match. Otherwise every exact component process is quarantined and stopped.
When the distro instance changes, exact prior-instance workers are reaped
before the registry is rebound.

The current TTS gateway and MiniMax Music 3 worker use this lifecycle. Their
static adapter definitions are packaged in `config/product/private-workers.json`
and state only behavior implemented now. MiniMax additionally reserves CPU,
RAM, process, I/O, and stable-GPU-UUID VRAM through H2 before spawn, binds its
exact process to that lease, renews the lease with its readiness heartbeat, and
confirms process cleanup before release. Fresh first-start resource policy
includes stable NVIDIA UUID capacity with 512 MiB safety headroom per device.
No model was loaded to qualify this control path.

`DistroRuntimeComposition` constructs the worker authority beside containment
and always adds its shutdown participant. When H2 is enabled it also adds a
final resource participant. The resource finalizer stops only exact contained
process identities, recovers only proven-missing bindings, refuses to invent
cleanup for an activity whose owner did not confirm it, releases clear leases,
and proves zero remaining H2 ownership. The existing durable distro shutdown
receipt remains the final authority.

## Consequences

- Private loopback addresses remain implementation details behind the one AR
  ingress. Independent clients use authenticated application services, not
  donor ports.
- Closing a client or future GUI view does not stop a worker or job. Explicit
  adapter cancellation, unload, failure cleanup, or whole-product shutdown does.
- TTS descendants share the exact contained process group/cgroup even when the
  donor gateway creates engine children internally; whole-distro hard release
  therefore reaches the complete tree.
- An unconfirmed H2 activity makes shutdown incomplete instead of being
  silently declared clean. Its owning adapter must cancel and confirm it.
- ComfyUI, broader Omni/TTS workers, inference servers, and compatibility
  environments must register through this same boundary as they are transferred
  in Area 5. Catalog entries alone are not runtime readiness.
- This decision adds no public listener, visual UI, Python, venv, model load, or
  donor-runtime mutation.
