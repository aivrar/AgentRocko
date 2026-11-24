# Agent Rocko creative H2 job ownership completion report

Date: 2026-08-30

## Outcome

The production Agent Rocko composition now has one durable creative-activity
ownership layer on top of the existing single `GlobalResourceBroker`. It covers
TTS submitted/recovery work, individual ComfyUI workflows, and in-process VME
audio generation/recovery without creating another operation authority,
process manager, public listener, Python environment, or shutdown finalizer.

The machine-readable transfer truth is updated in
`config/product/creative-donor-transfer.json`. TTS job H2, Comfy per-workflow
H2, and VME audio activity H2 are now `bound` rather than planned or inferred.

## One authority topology

- `CreativeResourceLeaseAuthority` durably maps each exact creative operation
  to one broker request, fenced lease, and closed activity kind.
- Activity kinds are honest: `tts_job`, `comfy_workflow`, and `media_job`.
- The broker receipt is persisted before activity binding. Binding is
  idempotent, so a crash after broker bind and before local activation can be
  replayed without a second lease or binding.
- A prepared record whose local receipt was lost is reconciled through the
  broker's deterministic request ID during release/shutdown. Any discovered
  activity is stopped before the lease is released.
- `CreativeResourceLifecycleMonitor` is one bounded daemon thread, not one
  thread per job. It pages at most 16 records per engine per cycle, checks its
  stop signal between records, and uses bounded private-client timeouts.
- Production derives creative activity resources from the worker profile but
  sets process slots and provider slots to zero. These jobs run inside an
  already-owned product/private-worker process and do not falsely double-own a
  process or model-provider route.

## TTS exact job and reusable-worker ownership

TTS submit, chunk rerun, and job recovery acquire a `tts_job` activity lease
before the private effect. The adapter then attaches the exact donor job ID.
Known admission rejection is pre-effect, records a rejected product operation,
and closes the prepared resource record. An ambiguous donor response retains
the lease because work may have been accepted.

The donor worker manager observes the exact PID start token immediately after
spawn and fails closed if that identity cannot be established. The donor job
manager records each assignment as:

- worker ID;
- PID and process-start token;
- first/last assignment timestamps;
- assignment count; and
- exact release timestamp/status.

Assignment release runs in the inference `finally` path. Gateway startup marks
interrupted jobs failed and closes any stale exact assignments. A private,
content-free `/api/jobs/{job_id}/resource-lifecycle` projection exposes only
job ID, lifecycle state, and worker-assignment evidence to AR's monitor.

A reusable TTS worker is deliberately not broker process-bound to an
individual job. Broker process binding means that one lease owns that PID until
the PID incarnation stops, while a TTS worker serves multiple jobs. AR instead
ties exact PID-incarnation observations to the job's logical broker lease. This
preserves exact attribution without granting one job false ownership of a
shared long-lived worker.

Status, stream, cancellation, monitor reconciliation, gateway restart, and
whole-product shutdown converge on the exact resource record for each attempt;
rerun/recovery effects receive their own operation-scoped record and lease.
Worker histories and process tokens stay private at the remote application
boundary.

## ComfyUI process plus workflow ownership

The existing Comfy supervisor remains the sole owner of the private ComfyUI
process and its process-level H2 lease. Each `/prompt` submission now acquires
a separate `comfy_workflow` activity lease before the effect and attaches the
exact prompt ID after acceptance.

Submit, refresh, cancel, and resource reconciliation share the existing
per-operation fence. Terminal completion/failure/cancellation, durable terminal
truth, or an observed owning-process generation change releases the workflow
activity exactly once.

The background reconciliation seam only calls bounded prompt history. It never
downloads outputs, imports artifacts, or mutates the product operation. The
ordinary API refresh remains the sole authority that imports media into CAS and
advances the product operation document. Thus monitor shutdown cannot be held
open by a large Comfy output transfer.

## VME in-process audio ownership

VME audio generation and each recovery attempt use distinct `media_job`
activity IDs. Their resource vector reserves CPU/RAM/I/O only: no child-process,
GPU, provider, or network ownership is invented. The existing local
single-flight lock still owns rendering concurrency; H2 adds global admission
and capacity accounting without changing rendering semantics.

Every normal generation/recovery path releases in a bounded `finally`. A new
VME audio runtime releases any stale `vme.audio` activity because in-process
work cannot survive that runtime restart. Recovery from a retained exact WAV
uses a new lease and never repeats rendering.

## Shutdown order and survivor truth

The production shutdown coordinator sorts these participants so that:

1. `activity-creative-resource-monitor` stops polling;
2. browser, Comfy supervisors, embedded TTS runtime, model harness, and the
   global private-worker authority stop their owned work/processes;
3. `resource-creative-activities` releases remaining logical activities; and
4. the existing `resources-finalizer` proves no broker process/activity lease
   survives.

There is one broker, one product operation authority per capability, bounded
idempotent cleanup, and no second donor daemon or lifecycle table pretending to
own the same work.

## Principal implementation surfaces

- `src/agent_rocko/creative_resource_leases.py`
- `src/agent_rocko/creative_resource_monitor.py`
- `src/agent_rocko/comfy_workflow_runtime.py`
- `src/agent_rocko/tts_application_services.py`
- `src/agent_rocko/vme_audio_generation.py`
- `src/agent_rocko/cli.py`
- `engines/tts_server/server/job_manager.py`
- `engines/tts_server/server/worker_manager.py`
- `engines/tts_server/server/worker_registry.py`
- `engines/tts_server/server/tts_api_server.py`

## Verification

Python compilation and Ruff completed with no findings on every touched runtime
and focused test. The bounded adjacent regression set passed 139 tests covering:

- durable receipt/binding crash windows and shutdown cleanup;
- exact TTS assignment/release/restart and application-service behavior;
- TTS recovery activity leases and terminal monitoring;
- Comfy submit/refresh/cancel, lightweight monitor reconciliation, process
  generation fencing, private supervision, and schemas;
- VME generation/recovery/restart activity leases;
- global broker/activity contracts;
- distro/runtime/resource shutdown composition;
- machine transfer truth; and
- canonical CLI composition, including preserved browser-control wiring.

No UI, model, download, GPU, donor-daemon, new-port, new-venv, or alternate
Python work was performed for this tranche.
