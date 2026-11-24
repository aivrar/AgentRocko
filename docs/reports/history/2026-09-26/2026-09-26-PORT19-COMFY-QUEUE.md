# PORT19 Comfy queue controls — 2026-09-26

Direct assistant implementation. Source-only: no image build, activation, installed
app startup, model download/load or inference. Previous checkpoint:
[Comfy bounded waiting](2026-09-26-PORT19-COMFY-WAIT.md).

## Completed

Adapted the donor's queue selection, pending removal and broad cancellation intent
to AR's existing operation ownership and exact private instance generation:

- `comfy.workflows`, `action: queue`: requires 1–25 explicit, distinct AR operation
  IDs; validates every document before private I/O; reads the queue once per exact
  instance. Returns small per-run facts, excluding private prompt IDs/workflow
  graphs. A changed revision or generation invalidates the observation. No durable
  operation writes, artifact imports, background polling or whole-history scan.
- `action: clear_pending`: validates all IDs before effects, then uses the existing
  operation fence and durable cancellation intent. Rechecks pending state and
  process generation. Deletes only exact pending entries and never calls running
  job cancellation or global interrupt. Start/finish races restore the prior
  operation document without releasing inputs/resources or collecting outputs.
  A lost reply retains uncertain intent; no false success or automatic replay.
- Saved runs: **Check queue**, **Clear pending (N)** and **Cancel listed (N)**.
  Selection limits the check; otherwise it checks nonterminal runs on the current
  page. Changes to selection invalidate the observation. Each run's skipped,
  failed or completed cancellation result stays visible inline. Existing Cancel
  selected is hidden while the observed-scope controls are shown, avoiding two
  competing cancellation buttons.
- Cancel listed uses existing exact batch cancellation. New arrivals, unselected
  runs and foreign prompts are outside its explicit ID list. This intentionally
  does not introduce a wildcard cancel-all or silently traverse every history page.
- API examples and generated contract/index files updated. Main mediated service
  access uses the existing authority; specialist read-action floors are unchanged.

## Related defects fixed

1. Ordinary cancellation could report success when a pending job started during
   deletion: it checked only whether the prompt disappeared from the pending list.
   It now detects the running prompt and returns an actionable error, preserving
   cancellation intent instead of a false final receipt.
2. Queue identity parsing recursively inspected workflow graph/metadata values.
   It could mistake nested data for other prompt identities. The shared parser now
   reads only top-level queue rows and rejects malformed/incomplete queue responses.

The shared cancellation finalizer retains existing receipt, resource and input
cleanup behavior. No parallel cancellation framework was introduced.

## Verification

- Seven new behavioral Python cases plus the existing batch-cancel case pass
  (8 total, 7.22s). Cover single-snapshot reads, bounds/identity preflight, generation
  mismatch, mixed outcomes, foreign/unselected preservation, start/finish races,
  uncertain effects after lost replies, and strict queue parsing.
- Four existing cancellation/interrupt/wait regressions pass (4.24s).
- 53 relevant UI/client checks pass. The 36 workspace/feedback cases were rerun
  only after hiding the duplicate cancellation button; the unchanged client tests
  were not repeated.
- Three generated API contract checks and seven donor-index checks pass.
- Source Chromium exercises the real typed client and Comfy application/runtime
  services against a disposable private HTTP fixture. It checks selected queue
  scope, removal, a job starting after observation, visible skipped outcomes, and
  exact listed cancellation. Four fixture submissions, one exact pending deletion,
  two exact job cancellations, zero global interrupts; unselected work remains
  active. The fixture acknowledges cancellation; no model execution is claimed.
- Screenshots at 1441/900/480 pixels; inspected 900 and 480. No page/reported errors
  or horizontal overflow. The first browser run used the wrong capitalization in
  an expected label (`Not pending` vs `Not Pending`); the fixture was corrected.
- Ruff passes API/runtime/new tests. The service retains its previously recorded
  unrelated E731 (now line 196). No full suite or packaged build was run.

Evidence: `tests/foundation/test_comfy_queue_controls.py`,
`tests/ui/comfy-client.test.mjs`, `artifacts/maintenance/comfy-queue-tests.log`,
`comfy-queue-regressions.log`, `comfy-queue-ui-tests.log`, and
`artifacts/maintenance/port19-comfy-queue/` (browser script/log, observation JSON,
four screenshots, generated-contract log and final contract/UI test logs).

The browser adapter is source validation, not authenticated ingress or installed
native acceptance. Queue requests retain existing bounded private transport
timeouts; this does not claim the wait action's interruptible transport for every
batch request.

## Remaining / next sensible work

`tool.comfyui_execution` stays **partial**. Next: reconcile upstream history cleanup
and independent model unloading with exact ownership and resource lifecycle. Keep
AR's durable archive distinct from disposable upstream history. Existing ordinary
Cancel's dedicated-instance interrupt fallback remains unchanged; pending-only
removal cannot reach it.

Broader source backlog remains: owned workspace preview lifecycle, Omni archive
export/retention, RIFE/AI upscale integration, remaining memory differences, and a
combined build/installed qualification. Do not repeat accepted weighted trials.

Continue direct implementation; preserve portable operation, small coherent
changes, targeted checks and useful screenshots. No AR self-modification, broad
refactors, extra llama forks, or routine per-change rebuilds. Existing dirty files
include earlier assistants' source work; do not discard them. The scorecard is the
master scope: `2026-09-06-OVERALL-READINESS-SCORECARD.md`.
