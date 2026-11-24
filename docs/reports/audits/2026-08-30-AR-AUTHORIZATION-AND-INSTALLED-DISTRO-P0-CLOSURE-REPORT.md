# Agent Rocko authorization and installed-distro P0 closure

Date: 2026-08-30

Scope: two bounded non-UI P0 findings from the sweeping foundation truth audit.
No model, GPU, donor daemon, new listener, second Python, venv, download, or UI
work belongs to this tranche.

## Outcome

Two older audit findings are closed in current source:

1. Supplemental Product State no longer collapses provider-specific read
   authority into `product-state:read`.
2. The native guardian can safely replace an already registered stale Agent
   Rocko WSL generation instead of merely activating a new envelope above old
   Linux code.

## Provider-specific Product State authorization

The application-service boundary has one immutable mapping from each production
supplemental provider to its declared domain scope:

- global resources and private workers: `resources:read`;
- model routes: `models:manage`;
- observability: `observability:read`;
- optional components: `components:read`;
- orchestrator graph: `orchestrators:read`;
- self-build: `self-build:manage`; and
- VME projects: `vme:projects`.

An untargeted aggregate read returns core operation/artifact state and only the
supplemental sections authorized by the caller's held scopes. An explicit
provider without its provider scope returns 403. A provider without a declared
scope cannot be explicitly read and returns 503. The narrow continuation uses
the same check. `ProductStateProjection` accepts a validated bounded provider
selection and remains principal-neutral.

This preserves useful core reads, avoids treating Product State as an omnibus
admin permission, and does not manufacture filtered items inside provider
implementations.

## Installed WSL source/rootfs replacement

Portable guardian bootstrap now writes an exact, strict WSL marker only when
the package explicitly supplies `--wsl-distro linbox-Agent_Rocko`. Test fixture
guardians do not touch an AR distro. For a configured installed product, the
guardian compares `/etc/agent-rocko-build-id` to the active guardian build ID
before launching the replaceable runtime.

A mismatch is handled by an explicit recovery-first transaction. The guardian
stops the exact distro, archives AR persistent state, exports and fsyncs a full
prior-distro recovery image, unregisters only after both succeed, imports the
verified active rootfs, and restores persistent state. Candidate import or
restore failure reimports the complete prior distro. If that recovery also
fails, the host backup is retained and the error is reported as recovery
required. Temporary archives are removed after success or successful recovery.

The preserved persistent boundary is `/var/lib/agent-rocko`,
`/var/cache/agent-rocko`, and `/var/log/agent-rocko`. Linux setup continues to
derive and atomically write the installed build identity from the bounded
envelope manifest. No alternate identity source, generic command input, shell
interpolation, registry guessing, or cross-distro operation was added.

## Evidence

- Exact formerly failing orchestrator reconciliation test: 1 passed.
- Product State application/projection/domain/HTTP gates: 66 passed.
- Portable packaging contract: 17 passed.
- Native guardian: 5 Rust unit tests passed.
- Native guardian Clippy: passed with warnings denied.
- Rust formatting and focused Ruff checks: passed.

No live WSL distro was unregistered during this source tranche. A real
stale-generation replace/restore/rollback run is intentionally retained as a
later destructive release qualification, not mislabeled as completed here.
