# Agent Rocko pre-UI integration and qualification report

## Result

The current headless foundation is integrated and qualified in source, an
isolated wheel target, an independently relocated Linux rootfs, and a separate
fresh portable lifecycle. The final rootfs uses one direct CPython 3.14.7, no
venv, one public ingress, a lean optional-component default, and coordinated
shutdown with no checked process or port survivor.

This closes the nine-area pre-UI convergence pass for what is implemented. It
does not mean all four donor applications have complete runtime/feature parity,
all optional packs have live proof, Agent Rocko beats every competing harness,
or the full product and UI are finished.

## Milestones completed

- Bound canonical harness chat, durable harness operations, model inference,
  and honest model catalog/status to application services without another
  server or authority.
- Kept the default distro lean: optional embedded engines remain off and
  unavailable bindings are reported honestly.
- Generated the API manifest/OpenAPI from the service catalog and aligned GET
  query decoding with explicit integer, boolean, and array types.
- Passed 1,710 tests, 6 expected skips, 399 subtests, maintained product-scope
  Ruff, focused packaging, and focused API/transport checks. The known 43 E402
  findings in transplanted TTS engine files remain separately recorded.
- Built and isolated-qualified a universal wheel without a venv.
- Built portable generation `AgentRocko-0.1.0-20260829-014249` and qualified it
  both relocated and from a clean first start through restart and shutdown.
- Proved authenticated independent-client access, concurrency, SSE, resumable
  artifact bytes, current VME semantics, persistent credentials/state, and
  exact cleanup.

## Artifact

- Path: `build/portable/AgentRocko-0.1.0-20260829-014249`.
- Rootfs: 1,247,385,600 bytes.
- SHA-256:
  `4571CAFC3310A5343B8610F162CE019DD782DA757A070684C8C652D17584B90C`.
- Python: direct AR-owned CPython 3.14.7.
- Venv: none.
- Public ingress: `127.0.0.1:10190`.
- Donor runtime used during final qualification: no.

## Honest remaining work

The final full Agent Rocko product still needs qualified optional-pack drivers
and live engine workloads across TTS, Omni/ComfyUI, inference backends and CLIs;
broader VME/media parity and perceptual review; deliberate GPU/mixed-load/
remote-node performance runs; neutral competitor benchmarks; and the unified
visual experience. GPU/model loading was specifically deferred because the
user directed this pass to avoid it while the GPUs are busy.

Before any visual UI work, stop and discuss layout, dashboard convergence, and
the six unimplemented TQ side-work dashboard concepts with the user.

Read ADR 0040 and
`docs/foundation/pre-ui-headless-integration-and-qualification.md` for the
binding and evidence details.
