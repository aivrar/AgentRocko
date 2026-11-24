# ADR 0040: headless whole-product and portable qualification

## Status

Accepted for the current pre-UI foundation on 2026-08-29. Source, isolated
wheel, independently relocated rootfs, and fresh portable lifecycle profiles
pass within the boundaries below. This closes Area 9 for the implemented
headless foundation; it does not claim complete donor parity, perceptual output
quality, every optional pack, or measured superiority over another harness.

## Context

The pre-UI services were developed as bounded slices. Passing their unit tests
was not enough to prove that the slices compose into one product, survive wheel
installation, exist in the generated Linux rootfs, remain usable by an
independent client, and stop without leaving processes or listeners behind.

The lean default must also remain truthful. Heavy TTS, Omni/ComfyUI, model
inference, and CLI packs are optional. Their declared routes must not be
reported ready merely because their schemas are installed.

## Decision

Agent Rocko uses four complementary qualification profiles:

- the complete source suite plus static analysis on the Windows development
  interpreter;
- an isolated, no-venv wheel target that proves imports, public exports,
  packaged contracts/configuration, and exact native-component lock data;
- a relocated rootfs import that proves direct CPython 3.14.7, native modules,
  installed product data, build-toolchain removal, resource configuration, and
  product doctor behavior without starting a listener or workload;
- a separate fresh rootfs import that performs real first start, authenticated
  native API use, restart, durable-state recovery, and coordinated shutdown.

The fresh profile uses the one public ingress at `127.0.0.1:10190`. It checks
capability discovery, health/product/contracts, typed query transport,
observability/resources, SSE terminal delivery, invalid authentication,
concurrent health requests, bounded multi-range/resumed artifact download with
final hash validation, VME revision/conflict/delete/restart behavior, native
shutdown, legacy shutdown, idempotent stop, and absence of owned process and
listener survivors.

Query-string types are an explicit route-contract concern. Integer, boolean,
and string-array query parameters use a fixed allowlist shared by HTTP decoding
and OpenAPI generation. The transport does not guess types from field names.
Malformed or repeated scalar integers fail before application-service dispatch.

The qualified immutable rootfs is generation
`AgentRocko-0.1.0-20260829-014249`, 1,247,385,600 bytes, SHA-256
`4571CAFC3310A5343B8610F162CE019DD782DA757A070684C8C652D17584B90C`.
It contains one direct AR-owned CPython 3.14.7 and no venv. The default remains
lean and does not start embedded engines.

## Qualification boundaries

- The source suite ran under development CPython 3.13.11; installed Linux
  profiles prove the product runtime is direct CPython 3.14.7.
- CPU-only product/API/lifecycle behavior is exercised. Local model loading and
  GPU profiles are deferred by user direction while the GPUs are occupied.
- Non-loopback TLS behavior is source-qualified but was not exercised inside
  this rootfs run.
- The exact native Codex component lock and lifecycle are qualified. Other
  optional Python, source-build, model, and content packs remain pending until
  their production drivers and live workloads are qualified.
- Creator control planes and core VME semantics are present, but individual
  TTS/Omni engines, broader donor feature parity, perceptual media review, and
  the eventual visual UI remain later work.
- Competitor workflows and comparable performance/quality measurements have
  not been run; no superiority claim follows from this qualification.

## Consequences

- The implemented pre-UI services now have source, wheel, and real portable
  installation evidence rather than source-only claims.
- Remote clients can use installed authorized services without entering the
  harness and without another public port.
- A stopped product has no owned listener/process survivor in the checked
  ingress and private-worker ports.
- First-start unavailable states remain evidence of leanness, not failures:
  harness/model bindings are not installed and TTS is stopped until its
  optional runtime is selected and qualified.
- Failed qualification attempts remain recorded. They exposed missing explicit
  first-resource initialization in a manual relocation invocation and a real
  GET query-type transport defect; neither failure was hidden or reclassified.

## Excluded alternatives

- Adding another Python, default venv, public port, scheduler, resource owner,
  artifact authority, or donor runtime to make a qualification pass.
- Loading local models or occupying GPUs against the user's stated boundary.
- Treating generated schemas, mocked adapters, or route presence as proof that
  an optional runtime is installed and usable.
- Beginning visual UI work before the required discussion with the user.
