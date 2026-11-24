# ADR 0022: Qualified ecosystem projections, remote trust, and product operations

Date: 2026-08-28

Status: accepted and backend-foundation qualified

## Context

H1-H5 established canonical conversations, model routing, resources, recursive
operations, self-building, containment, and benchmarked promotion. H6 must make
those authorities usable by skills, standard agent clients, optional remote
workers, and installed-product operations without recreating TQ's accumulated
ports, environments, stores, queues, or implicit plugin behavior.

The governing rules remain **No fancy precarious voodoo code** and **Speed is
King; Quality is God**. Ecosystem breadth is useful only when its trust,
resource, lifecycle, and evidence boundaries remain explicit.

## Decision

### Qualified Agent Skills packages

`AgentSkillPackageAuthority` imports one bounded Agent Skills-compatible
directory. It parses strict YAML front matter, reads only declared regular
files inside the source root, stores an immutable content-addressed copy, and
keeps scripts/assets inert. Publication requires H5 qualification, an
independent exact-bound review, and an immutable `HarnessSkill` projection.
Import never mutates live routing policy.

### Protocol projections over canonical authorities

`AgentRockoMcpServer` is a transport-neutral MCP JSON-RPC projection over the
H3 headless API. It implements stable protocol negotiation, ping, tool listing,
and bounded tool calls. It creates no listener, event store, scheduler, or
lifecycle owner.

`AgentRockoAcpServer` is a stable ACP v1 projection over `ModelHarnessRuntime`.
Its small SQLite registry stores only external-session bindings and replay
identity; the canonical harness event store remains conversation authority.
Workspace roots, request shapes, session identities, prompt blocks, streaming
notifications, replay, load, and cancellation are bounded and fail closed.
MCP-server injection and additional working directories remain disabled until
their trust policy is separately qualified.

Both adapters are connection-scoped building blocks. This ADR does not claim a
new public endpoint, remote publication, TLS/auth transport, or another port.

### Remote-node trust and H2 admission

`RemoteNodeAuthority` separates pairing policy, transport authentication,
short-lived signed capability/capacity attestation, admission, completion, and
revocation. A transport-supplied authenticator owns proof verification; AR does
not store its secret. Eligible work must match paired identity, mTLS peer hash,
capability, role, data class, capacity ceiling, health, sequence, and expiry.

`RemoteNodeAdapter` reserves the node's provider slot through H2 and binds a
durable external activity. Remote and H2 fencing tokens must both match.
Transport loss marks cleanup required and deliberately retains H2 ownership
until a signed terminal receipt arrives. Status never advertises available
slots for revoked, stale, or unhealthy nodes.

This qualifies trust/admission mechanics, not a live federation transport.

### Lean product operations

`ProductDoctor` checks the product/distro manifests, direct Python identity,
absence of a venv, exact lean-core dependency lock, state/log/release paths,
cgroup-v2 installation boundary, optional-component state, broker integrity,
and readable comprehensive logs. Source-mode drift warns; installed-mode
identity failures fail.

`ProductUpdateProjection` is a read-only view over the existing optional-
component planner. An absent installed-state has one stable epoch identity and
does not create a state directory or lock file. It exposes expensive-work and
qualification blockers and never executes commands.

`DiagnosticBundleBuilder` creates one bounded, deterministic, redacted ZIP
with exact entry hashes and no overwrite. The CLI exposes `product doctor`,
`product updates`, and `product diagnostics` without adding a daemon or port.

The Linux base installer now installs only AR, PyYAML 6.0.3, and setuptools
80.9.0 from `qualified-core-cp314.lock`. Historical TQ, vLLM, Torch, TTS,
Omni, and browser graphs are no longer eager base installs.

> Security supersession (2026-08-29): the qualified setuptools pin is now
> 84.0.0. This replaces 80.9.0, which is affected by CVE-2026-59890. The
> original paragraph above is retained as the historical record of this ADR.

### First exact optional native component

Codex CLI 0.150.1 is the first qualified native-archive component for the
x86_64 Linux distro. Its lock binds the official non-prerelease tag, artifact
URL/size/SHA-256, sole payload path/size/SHA-256/mode, exact `--version`
stdout, and qualification evidence. The downloaded qualification archive is
not retained.

`QualifiedNativeArchiveInstallDriver` has no downloader, generic command
driver, `extractall`, or shell. It accepts only the pre-acquired locked
artifact, rejects undeclared members, links, traversal, digest/target/mode
drift, and installs through the existing component transaction. Prepared and
committed binaries must pass an injected
`ResourceGovernedNativeComponentProbe`, which executes explicit argv through
H2's fenced no-shell native-process runner. Failure restores the exact prior
target and leaves installed-state unchanged.

Acquisition and user-approved execution composition remain separate gates; a
plan being executable does not silently download or install it.

## No-voodoo consequences

- No protocol or plugin dispatch uses reflection, runtime code injection,
  task-string guessing, monkeypatching, or silent fallback success.
- Strict fields, byte/count/time/path bounds, content hashes, immutable copies,
  explicit dependency injection, and ordinary state machines own every new
  boundary.
- Archives are manually streamed member by member; no generic extractor or
  shell command interprets untrusted paths.
- Remote capacity and completion are proof- and fence-bound; disconnection
  never fabricates cleanup.
- Product observation is genuinely read-only when no state exists.
- Expensive or unqualified work remains visible and blocked rather than being
  retried, guessed, or installed into an ad hoc environment.

## Speed/quality consequences

- MCP and ACP reuse canonical H1-H3 authorities rather than copy state.
- H2 remains the sole resource authority for local binary proof and remote
  work, preserving concurrency and cleanup attribution.
- Immutable caches share exact qualified artifacts without duplicating donor
  installations; optional components remain dormant until selected.
- Fast planning, projection, and protocol handling cannot bypass exact hashes,
  independent publication review, resource fencing, rollback, or installed-
  product health checks.

## Rejected alternatives

- Copy TQ's package/plugin folders and enable them by filename convention.
- Run MCP, ACP, remote nodes, or donor applications on separate public ports.
- Let an ACP binding database become a second conversation store.
- Treat a remote heartbeat as proof of identity, capacity, or completed work.
- Pipe a release installer into a shell or use `tar.extractall` on downloads.
- Install all historical foundation, TTS, Omni, ComfyUI, and inference
  dependencies in the base distro.
- Make a time-varying synthetic empty state that invalidates first-install
  plans.
- Call a transport-neutral adapter, read-only update plan, or controlled
  archive proof a finished end-user setup/update experience.

## Qualification evidence

- Focused H6/product gate: 96 passed, 2 expected platform skips, 10.59 seconds.
- Broad backend/contract/packaging gate: 1,323 passed, 6 expected skips, 353
  subtests, 90.93 seconds.
- Broad Ruff: clean.
- Built-wheel boundary: root MCP/ACP/native-driver exports imported and nested
  lock/contract data were present.
- Official Codex x86_64 archive: 103,098,758 bytes and SHA-256
  `ab308870bc7fc048c23dc49d03f6b8af9ce7fc99b9da882d6688be7a90155c7a`.
- Sole Linux payload: 268,330,432 bytes and SHA-256
  `abf1bb1643a79f73aa78ee627e111e02d4f8c98f25813a0cf6ce277709664386`;
  Ubuntu returned exactly `codex-cli 0.150.1`.

No local model, GPU, provider credential, provider inference, second Python,
venv, public listener, new port, optional product install, or UI work was used.
The one official release archive used for qualification was removed.

Exact commands and hashes are recorded in
`docs/qualification/2026-08-28-h6-ecosystem-product.json`.

## Honest remaining boundary

H6 backend completeness is 64%, not 10/10. Live MCP/ACP transport composition
and authentication, A2A, live remote federation, broader plugin/tool/provider
surfaces, acquisition and transactional setup/update execution, whole-product
release promotion, build-toolchain removal from the final rootfs, a fresh
CPython 3.14.7 portable rebuild, donor-product runtime breadth, and the unified
UI remain. Representative semantic and neutral competitor proof also remain
outside H6.

Owners: ADR 0018, ADR 0019, ADR 0020, and ADR 0021
