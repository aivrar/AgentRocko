# Pre-UI headless integration and qualification

## Purpose

This checkpoint joins the earlier application-service, ingress, product-state,
private-worker, creator, observability, optional-component, and native-API
slices into one qualified headless product. It is the final foundation gate
before any visual UI design discussion, not the end of the full Agent Rocko
build.

The governing architecture remains one portable Linux distro, one direct
AR-owned CPython 3.14.7, no default venv, one authenticated public ingress on
10190, one common semantic service registry, one resource broker, one artifact
authority, one shutdown authority, and optional heavy packs.

## Source advancement after the retained portable checkpoint

Current source now publishes 40 capabilities and 40 generated OpenAPI paths.
The two additions are `media.audio` and `vme.audio`. TTS gained typed
job/project/voice/archive parity and common-CAS imports; MiniMax gained a native
durable `omni.generate` binding and CAS output; the other eleven Omni families
have commit- and hash-bound source transfer plus a real no-weight authenticated
worker lifecycle proof; VME gained the 82-file Audiogen transfer, 51 recipes,
and the donor render-contract preflight; and a real Omni-to-VME artifact
composition is source-tested.

These are source and packaging-qualifier advances. They are newer than every
portable artifact named below. Do not describe a retained rootfs as containing
them until a new clean wheel/rootfs generation passes the same relocated and
fresh-lifecycle qualification.

## Production composition

The production CLI now installs real harness/model bindings when the model
harness is enabled:

- `harness.chat` performs direct or streaming chat through the canonical model
  harness;
- `harness.operations` provides durable analysis submission, snapshot/event
  replay, steering, pause, and cancellation;
- `models.inference` routes inference through H1 policy and H2 resource-owned
  execution with durable accepted/started/terminal receipts;
- `models.manage` reports model status/catalog truth without pretending that
  unimplemented load/unload actions exist.

The repository root is fixed by the product composition. Callers cannot choose
arbitrary host paths, and public projections redact private endpoints and
paths. Lean first start does not install these optional model bindings, so live
discovery correctly reports them `not_installed`.

All installed major services remain remotely addressable through the native
API. Agent Rocko may call direct application functions where that preserves
the same contract and authority; independent programs use the public API.
ComfyUI remains a private supervised API worker behind the AR service boundary.

## Transport correction found by integration

The first fresh-rootfs run revealed that GET query values arrived as strings.
Typed services require integers for cursors, limits, timestamps, and artifact
ranges; component filters also require booleans and string arrays. The fix is a
small explicit `APPLICATION_SERVICE_QUERY_PARAMETER_TYPES` table shared by the
HTTP decoder and OpenAPI generator. It deliberately avoids reflective or
name-based coercion. Regression tests cover successful decoding plus malformed
and repeated scalar rejection.

## Retained qualified profiles

### Source at the Area 9 checkpoint

- Development interpreter: CPython 3.13.11.
- Complete suite: 1,710 passed, 6 skipped, and 399 subtests.
- Maintained product source/tests/Linux-qualifier Ruff scope: clean. The
  separately recorded whole-repository audit still has 43 existing E402
  findings in the transplanted TTS engine files.
- Final focused packaging gate: 17 passed.
- Focused transport/API/observability gate after the query correction:
  28 passed.

### Isolated wheel at the Area 9 checkpoint

- Artifact:
  `build/area9-wheel-20260829-query-fix/agent_rocko-0.1.0-py3-none-any.whl`.
- Size: 1,059,316 bytes.
- SHA-256:
  `BBE44264908D1CC0CBA678962F4557B649B72CD4BC463432B544F5166E490C7C`.
- Installed into a plain isolated target with PyYAML, not a venv.
- Imports resolve from the target; required public exports, schemas, OpenAPI,
  API manifest/examples, and the exact Codex lock are present.

### Relocated portable rootfs at the Area 9 checkpoint

- Artifact generation: `AgentRocko-0.1.0-20260829-014249`.
- Rootfs size: 1,247,385,600 bytes.
- Rootfs SHA-256:
  `4571CAFC3310A5343B8610F162CE019DD782DA757A070684C8C652D17584B90C`.
- Direct `/usr/local/bin/python3.14`, version 3.14.7; no venv and user site
  disabled.
- Required native modules, runtime packages, installed contracts/configuration,
  product exports, and exact native lock pass.
- Build packages are absent after assembly. Product doctor passes.
- Qualification starts no listener, UI, local model, GPU workload, donor
  runtime, optional component, or network transfer.

### Fresh portable lifecycle at the Area 9 checkpoint

- Two real start-script runs use the same 10190 ingress and persisted native
  credential.
- 38 capabilities and 38 OpenAPI paths, including the production orchestrator,
  implementation-awareness, historical-recall, and self-build surfaces; schema and component
  offers are discovered.
- Required headless services are ready; lean harness/model bindings remain
  `not_installed`, and TTS remains `stopped`.
- Invalid authentication returns 401. Sixteen concurrent health requests pass.
- SSE produces a terminal receipt. A 2,700,008-byte artifact is resumed after
  12,345 bytes through the authenticated streaming-binary range route, and its
  final SHA-256 matches; an invalid range returns 400. The current 64 MiB
  binary-range bound completes this fixture in one streamed range rather than
  the three JSON/base64 ranges required by the earlier transport.
- VME exercises full current timeline semantics, CAS references, revision
  conflict, guarded delete, named revision, and restart persistence without
  exposing private paths.
- Native shutdown reports clean participants and no cgroup survivors. The
  second legacy shutdown and repeated stop are clean. Ports 10190, 18190, and
  18291 are closed and no owned process survives.

## Preserved evidence and limits

The final machine evidence is:

- `docs/qualification/2026-08-29-area9-source-wheel.json`;
- `docs/qualification/2026-08-29-area9-final-relocated-portable.json`;
- `docs/qualification/2026-08-29-area9-final-fresh-portable.json`.

Earlier failed attempts are deliberately retained. The first relocation was
manually invoked before the installed first-resource configuration step. The
first fresh lifecycle then found the GET query-type defect. The clean artifact
was rebuilt after the fix and both final profiles passed.

For current source, GPU/model execution, third-party credentials, live
optional-pack breadth,
single/mixed/rack workload performance, perceptual media quality, and
competitor-comparable benchmarks remain later evidence. Non-loopback TLS is
source-qualified but not rootfs-executed. These gaps do not block the verified
CPU-only headless foundation and must not be inflated into 10/10 full-product
or competitor-superiority claims.

No visual UI work was performed. The next phase must begin with the user-requested
UI options discussion before any dashboard or visual implementation.

## Foundation-close portable, 2026-08-29

ADR 0047 supersedes the earlier immutable generation named above. Current
generation `AgentRocko-0.1.0-20260829-145430` is 1,249,505,280 bytes with
SHA-256
`90452810A9BF70308518F605F91445D90986F46AD7783973EEEE44D2E7092772`.
Relocated and fresh profiles pass, and the envelope is visibly promoted. The
fresh profile reports 40 capabilities, 40 OpenAPI paths, 89 schemas, 16
concurrent health requests, one exact resumed streaming-binary range, two real
starts, and no checked port/process survivor.

The first fresh attempt is retained because it exposed an obsolete external
test assertion requiring multiple legacy JSON/base64 chunks. The runtime had
correctly used one 64 MiB-bounded binary range and produced the exact final
hash. The external gate was corrected to require one or more verified ranges,
then passed against a newly imported untouched rootfs. Read
`docs/reports/ui/2026-08-29-AR-PRE-UI-FOUNDATION-COMPLETION-REPORT.md` and the
`2026-08-29-pre-ui-*` qualification records for the complete closure ledger.
