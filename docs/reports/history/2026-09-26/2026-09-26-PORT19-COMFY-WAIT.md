# PORT19 Comfy wait port - 2026-09-26

Direct implementation by the assistant. Source-only checkpoint: no image build,
activation, installed application startup, model load/download or inference.
Earlier editor work remains recorded in `2026-09-26-PORT19-VME-REVIEW.md`.

## Implemented

Ported TQ `tools/comfyui_tools.py` `comfyui_execution wait_job` through AR's existing
`comfy.workflows` service as `action: wait`. It takes an AR operation ID, never a
caller-selected upstream prompt, URL or process. Default wait is 20 seconds; callers
can choose 1-600 seconds and a 0.5-10 second polling interval, preserving the donor's
long-wait range. The UI offers common values for both controls. A shorter enclosing
request/task deadline takes precedence.

- Reuses `HTTPExecutionControl` for cancellable connection/header/body I/O and a
  total observation deadline. No polling thread, new server or new process authority.
  Each private JSON response is capped at 8 MiB. Known job states use one request;
  older job APIs fall back to exact-prompt history and queue observations.
- Checks instance generation before and after I/O and rechecks the durable revision
  before using the observation. Concurrent cancellation/refresh wins over an older
  HTTP observation. Poll spacing also applies after revision conflicts.
- Waiting never submits, cancels, imports output files, or writes operation state.
  Existing resource-monitor lease renewal remains independent. Lost/unknown jobs
  return indeterminate promptly; HTTP failures propagate without blind retries.
- Responses distinguish the saved operation from the runtime observation. Terminal
  upstream work returns `refresh_required`; the existing status/refresh authority
  performs any artifact import or failure reconciliation separately. Durable terminal
  runs return immediately without contacting Comfy.
- UI: Wait for run, Stop waiting, duration/interval choices, inline feedback, Last
  observed status and Collect outputs. Stopping observation leaves the job running.
  Read events preserves the latest runtime observation. Cancel disables after an
  observed terminal result. Async view epochs reject stopped/stale responses.
- Added a discoverable API example and regenerated the API documents and donor index.
  The existing main mediated service can call wait; specialist action floors and
  routing policy remain unchanged. No permission widening is claimed.

## Bug found and fixed

`_history_terminal` previously accepted `completed: true` before inspecting explicit
error status or execution-error messages. A contradictory upstream record could be
treated as successful. Failure evidence now takes precedence in ordinary refresh,
resource reconciliation and wait. The test verifies wait reports failure and the
subsequent refresh persists failure.

## Verification

- Eight new behavioral Python cases pass: observation versus collection, durable
  terminal replay, timeout/missing prompt, contradictory failure, stalled HTTP user
  cancellation/deadline/wait timeout, process replacement/concurrent cancellation,
  and request identity/bounds.
- Three existing runtime refresh/failure/cancellation regressions pass.
- Three focused API contract checks and seven donor-index checks pass. The two
  generated-file checks were repeated only after the final timeout-document update.
- 51 relevant UI/client checks pass. The new client wait test was repeated after
  restoring the donor's longer wait/shorter polling options. It checks 600s/0.5s
  serialization without actually sleeping or launching a long test.
- Source Chromium uses the real typed client and Comfy application/runtime services
  with a disposable private HTTP job fixture. It verifies stop-wait, completion,
  observation retention across event reads, separate output collection, terminal
  controls, and exactly one job submission. No page/reported errors or horizontal
  overflow at 1441/900/480 pixels. Screenshots inspected at 900 and 480 pixels.
- Browser fixture initially lacked the workspace's required `discover` callback;
  the fixture was corrected. Product code was not weakened to accommodate it.
- Ruff passes for changed API/runtime/new tests; JS syntax checks pass. The service
  file still has its previously recorded unrelated E731 at line 187.

Evidence: `tests/foundation/test_comfy_wait.py`, `tests/ui/comfy-client.test.mjs`,
and `artifacts/maintenance/port19-comfy-wait/{check_ui.py,browser-run.log,
source-comfy-wait-check.json,source-comfy-wait-1441.png,source-comfy-wait-900.png,
source-comfy-wait-480.png,api-generation.json}`.

The browser transport is a disposable adapter, not authenticated-ingress or installed
acceptance. Context cancellation during stalled private HTTP is tested separately.

## Remaining / next sensible work

`tool.comfyui_execution` stays **partial**. Reconcile single-snapshot owned queue
selection (clear pending/cancel all), upstream history cleanup and independent model
unloading. In particular, a clear-pending action must never reuse cancellation's
running-job interrupt fallback if a queued job starts during the operation. Preserve
exact instance/generation ownership and per-operation outcomes.

Broader backlog remains: owned workspace preview lifecycle, Omni archive export and
retention, RIFE/AI upscale integration, remaining memory differences, and the final
combined build/installed qualification. Do not repeat completed weighted trials or
claim four-donor completion from these source checks. Continue direct implementation,
portable bounded code, focused tests and screenshots; no AR self-modification.
