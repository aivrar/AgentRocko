# ADR 0010: Agent Rocko product identity, Linux distro, and stable ingress

## Status

Approved and implemented for the corrected foundation by the 2026-08-27
pre-build repair. Full distro assembly and real transport/capability execution
remain subsequent work.

## Context

The F0 foundation intentionally modeled TQ, Omni, TTS, and Video Maker/VME as
four isolated donor runtimes. That preserved useful contracts while the harness
and orchestration foundations were being worked out, but it also allowed a
temporary migration topology to become an executable product constraint. The
active registry required `preserve_runtime`, modeled the separate native
Windows VME build, and had no identity for Agent Rocko itself.

The user has now reaffirmed the final-product boundary: the four applicable
donor distros are being brought together as one Agent Rocko Linux distro. The
separate VME Windows build is out of scope. Dependencies are shared wherever
they can be qualified together, and the distro owns one directly installed
Python by default. Users reach the product through one Agent Rocko endpoint,
not a set of published donor ports.

## Decision

- The canonical installed service identity is `agent_rocko`.
- `tq`, `omni`, `tts`, and `video_maker` remain valid donor/migration
  identities while their capabilities are brought behind the Agent Rocko
  contract. They are not the installed product identity.
- The target distribution is the `agent-rocko` Linux distro.
- The default runtime is one Agent Rocko-owned Python installation, installed
  into directly. A venv is not part of the default layout.
- The exact canonical Python version remains deliberately unset until the TQ,
  Omni, TTS, and VME distro dependency inventories have been qualified
  together. Choosing a version before that evidence would create a false
  constraint.
- A narrow Agent Rocko-owned compatibility environment may be introduced only
  after an incompatibility is reproduced and documented. It must not recreate
  a whole donor distro or become the default.
- The stable local Agent Rocko ingress is `127.0.0.1:10190`. It is the one
  public product endpoint. Internal ports or sockets are private,
  Agent-Rocko-managed implementation details.
- Initial HTTP service remains loopback-only. Authentication is required before
  any non-loopback exposure. WebSocket support is planned on the same ingress
  but is not represented as implemented until transport tests prove it.
- `config/product/agent-rocko.json` is the active installed product manifest.
  The former F0 service registry and schema are retained only under
  `config/migration/` and `contracts/migration/` as historical evidence; they
  are not installed runtime configuration.

## Schema and compatibility treatment

The product manifest starts at schema version `2.0.0` because it replaces the
F0 donor service-registry model rather than extending it.

The contract-spine identity schemas retain their existing schema version while
adding `agent_rocko` to the allowed service IDs. This is a pre-release repair:
the change only broadens accepted identities, existing donor payloads remain
valid, and no released production store requiring a wire migration is known.
All schemas, validators, checkpoint paths, and package artifacts must still be
requalified together. A future incompatible identity change requires an
explicit versioned migration.

## Consequences

- Active configuration can no longer make the Windows VME build or four
  permanent `preserve_runtime` islands part of the Agent Rocko endpoint.
- The current source package can identify its own records as `agent_rocko`.
- Port `10190` is reserved as the project default; tests may bind port `0` to
  obtain an isolated ephemeral listener.
- This decision prepares the product boundary. It does not claim that Linux
  distro assembly, dependency convergence, authentication, WebSocket transport,
  real donor execution, or release packaging are already complete.

## Supersedes

This ADR supersedes ADR 0001 and `docs/foundation/preservation-boundaries.md`
for final product topology. Those documents remain historical F0 construction
records and still explain why typed boundaries and fail-closed migration work
were created.
