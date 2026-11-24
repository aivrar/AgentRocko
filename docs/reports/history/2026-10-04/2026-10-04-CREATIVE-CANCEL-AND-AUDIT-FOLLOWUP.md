# C450: Comfy cancellation and creative audit follow-up

2026-10-04. [Execution plan](2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md).
Evidence: artifacts/maintenance/creative-comfy-cancel-restart-20261004/manifest.json.

Live UI cancellation exposed a client deadline mismatch. The backend cancelled
the exact running job and released its lease, but the browser's five-second read
deadline reported a timeout and left the old active state visible. Single-job
cancellation now uses the existing bounded effect deadline, as batch cancellation
already does. No server, coding flow, permission, routing or scheduler changes.

The existing client regression fails before the source fix. All 20 Comfy client
tests pass on final bytes. Comfy was stopped and restarted with the same GPU
configuration and a new worker generation. A second UI-submitted job was
cancelled successfully; the visible panel shows Cancelled. Both job receipts
have no outputs, known cancellation/cleanup and released job leases. The second
cancel was fast, so it does not reproduce a slow response beyond five seconds;
the regression verifies use of the configured effect deadline. No third cancel
or image-quality attempt is necessary.

The checks used the existing checkpoint only, with a longer sampling plan to
keep a cancellation opportunity. Both upstream logs confirm interruption before
an output. This is operator-driven cancellation and restart, not model-driven
cancellation, crash recovery, sibling-queue qualification or semantic image
acceptance. Source/browser/resources shut down cleanly. No model download,
app build, install or activation occurred.

## C442-C449 audit recorded and corrections

Read [Claude's live audit](2026-10-04-CLAUDE-CREATIVE-C442-C449-LIVE-AUDIT.md).
Its report and evidence identities are recorded in this packet. Claude's final
offline checks report 145 targeted Python, 312 compiler/layer and 76 UI passes;
these overlap earlier checks and are not added to Codex's totals. C450 is outside
that audit's scope.

The audit's four recurring barriers are useful priorities: Comfy waits needing
approval; approval time consuming the model budget; costly discovery and failed
example lookups; and scarce working rounds. Preserve effect approvals and the
round cap. Address waits and discovery before another product trial.

Corrections superseding C449's wording, with its sealed packet unchanged:

- The expired approval was a `wait` progress check, not collection. The saved
  invocation confirms this. Collection succeeded in the follow-up.
- That follow-up included the exact operation ID, supplied by the operator.
  It does not prove autonomous recovery of that ID from the failed-turn note.
- Switching image models is not yet justified by this test. The repair's negative
  prompt included wanted object names, and its positive prompt was long. Those
  confounds must be removed before judging checkpoint capability.

Next: versioned read-only Comfy wait/preview access, non-fatal focused example
lookup with safe observe aliases, then narrow saved-image review. Keep actual
provider context metadata and approval-clock semantics separate from arbitrary
limit increases. The remaining recovery-note/list findings and meaningful UI
progress feedback stay on the same creative reliability slice.
