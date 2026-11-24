# Agent Rocko generic Omni private-worker foundation report

Date: 2026-08-30  
Scope: non-UI, no-weight, eleven non-MiniMax Omni engines; superseded with production lifecycle composition

## Outcome

Agent Rocko now has an isolated AR-owned supervisor and manager for the eleven generic Omni engine families transferred earlier. The implementation keeps one direct Python, one public product port, token-authenticated loopback workers, exact H1 listener/process lifecycle, mandatory H2 admission and process binding, distro containment, bounded request/response handling, deterministic engine/mode route selection, exact active-operation cancellation, and process-first shutdown.

It does not copy the donor gateway, expose a raw route proxy, create a public Omni port, download a model, allocate a GPU, or claim that source transfer is weighted-runtime qualification.

## Files

- `src/agent_rocko/omni_private_worker.py`
  - exact eleven-engine runtime matrix;
  - immutable engine/variant/instance/placement/port launch contract;
  - bounded token-authenticated private client;
  - H1/H2/containment-aware per-worker supervisor;
  - collision-safe bounded manager;
  - shared-manager shutdown participant.
- `tests/foundation/test_omni_private_worker.py`
  - deterministic no-weight private worker and focused ownership/protocol tests.
- `docs/foundation/generic-omni-private-workers.md`
  - architecture, truth matrix, safety bounds, deferred qualification, and exact typed application-service delta.

The root integration pass subsequently composed this manager through the shared
CLI, `omni.manage`, application-service catalog, native example, generated
OpenAPI/manifest, source manifest, and donor feature-disposition ledger. See
`docs/foundation/generic-omni-private-workers.md` for current truth.

## Donor facts adapted

The feature family is the non-MiniMax private-worker lifecycle and its closed load/health/unload/infer/stream/abort, ACE-Step, and Audio Lab route selection. Source facts were taken from:

- `engines/omni/server/omni_worker.py`;
- `engines/omni/server/ace_step_loaders.py`;
- `engines/omni/server/audio_lab_loaders.py`;
- `engines/omni/server/moss_tts_loaders.py`;
- `engines/omni/server/config.py`;
- `engines/omni/server/resource_limits.py`.

The donor gateway, worker manager, registry, API proxy, and public listener were not copied.

## Verification

- `python -m ruff check src/agent_rocko/omni_private_worker.py tests/foundation/test_omni_private_worker.py` — passed.
- `python -m ruff format --check src/agent_rocko/omni_private_worker.py tests/foundation/test_omni_private_worker.py` — passed after formatting.
- Focused and adjacent foundation suite — 63 passed:
  - generic Omni private worker;
  - Omni engine catalog;
  - Omni placement;
  - Omni source transfer;
  - private-worker lifecycle;
  - global resource broker.

The fake worker is a real contained subprocess using the active Python and standard-library HTTP server. It performs no weight load, GPU access, model download, or external network call.

## Truthful remaining work after production lifecycle composition

- Add engine-specific operations to `omni.generate` behind existing authentication, scopes, approvals, operation identity, idempotency, and job documents.
- Convert authorized input artifacts to bounded private worker payloads and commit verified private media responses to `ProductArtifactStore`; never expose raw base64 or private paths remotely.
- Keep the reconciled exactly-once donor transfer ledger current as inference modes are adapted.
- Qualify optional dependencies, managed model content, representative GPU/CPU inference, cancellation, artifacts, unload reclamation, and restart recovery per engine/variant.
- Keep Moshi full-duplex chat and Audio Lab ranked fan-out unsupported until native AR-owned implementations are designed and proven.
