# Process truth, disclosure behavior and latency evidence

This bounded continuation addresses misleading Process outcomes and the layout
of inspected runs. All four donor ports and the wider reliability/creative
campaign remain incomplete. Evidence: artifacts/qa/process-truth-20260906/.
The correction is installed and native final checks pass. Normal codex-grok
launcher PID 19664 started at 18:09:50.516305 UTC. Final main Chat is Ready,
dark and empty, with zero active workload resource ownership.

## AR-authored corrections

The durable operation read model previously treated failed/cancelled jobs as
proof of successful stages and terminal jobs as proof of resource cleanup.
The actual retained stability-review-20260906-02 operation demonstrated the
contradiction: reviewer job CANCELLED, generic review/verify COMPLETED,
completion PENDING and job cleanup known.

The corrected projection uses supported state progression and retained
admission identity without inventing release evidence. Failed/cancelled work
leaves uncertain earlier stages unknown; a terminal unsuccessful parent no
longer advertises pending completion. Parent cancellation with unsettled
children stays in progress. Unknown stage observations have a reason and no
fabricated timestamp. Job and final-receipt cleanup remain unknown because
this read model has no exact resource release receipt. Known successful
mandatory progression remains visible. No state transitions, broker scans,
history rewrites, schema changes or additional read-side IO were added.

Process now places state, update time and Jobs first. Run details and Stages
are initially collapsed, with all existing metadata retained. Cleanup unknown
is labelled Not confirmed, with a short explanation. Native details/summary
provide keyboard access without new dependencies, timers or toasts.

Review found a real race in the first UI version: details.open changes before
its queued toggle event, so an intervening redraw could lose the user's choice.
AR's correction captures at most two connected, operation-bound disclosures
before replacement. Changing operations resets preferences; detached events
cannot overwrite the current operation. Toggles neither fetch nor redraw.

Actual AR Codex CLI capsule harness_builder_20260905 authored all changes:

- process-phase-author-20260906-01: backend projection and 21 regression cases;
  completed in 130.190 seconds.
- process-ui-author-20260906-01: Process layout and disclosures; 70.953 seconds.
- process-ui-correction-20260906-01: disclosure race repair and deterministic
  mounted-renderer regression; 86.236 seconds.
- process-ui-fixture-20260906-01: missing test client interfaces; 28.514 seconds.

External Codex supplied source context, applied exact replies with backups and
hash receipts, and ran verification. This is recorded development bootstrap,
not proof of autonomous source inspection or portable promotion. No production
change in this pass was independently authored by external Codex.

## Verification and review

The existing projection baseline passed 43 tests. The new 21 cases failed
before repair; the combined projection, schema and recovery checks then passed
85 tests in 6.45 seconds. The Python files pass Ruff. Final UI checks pass all
27 tests, including the new disclosure race regression. It fails before the
repair by observing false/false instead of true/true, then passes after repair.
It covers refresh, same/different operation, close, detached events and absence
of extra client reads/redraws on toggle. Production factory checks were retained.

The installed fixed behavioral evaluator passed 6 host and 28 candidate checks
against the final exact 996-file QA source copy in 3.982 seconds. Aggregate
limits were 256 MiB, 16 PIDs and half a CPU, with complete cgroup cleanup and
no limit failures. This was an external evaluator invocation, not promotion.

Native review process-truth-review-20260906-01 took 245.110 seconds. Both Codex
and Grok accepted the supplied backend semantics and blocked the UI race.
Grok's actual process selected grok-4.6 and xhigh with read-only/plan controls.
Both output artifact hashes were verified. Second native review
process-truth-review-20260906-02 accepted the corrected UI boundary in
170.169 seconds: worker ACCEPT, Grok approved, no blocking findings and an exact
dependency artifact hash. Both final output hashes were verified. This was a
changed-code follow-up; the original rejection remains recorded.

## Installed native checks

Normal restart installed the two production files. All six hashes match across
workspace, copied source and installed package. Static UI was observed after
94.834 seconds. The first native check then timed out after 30 seconds waiting
for the disabled agent selector. A later read-only inspection found it enabled;
the control check was repeated without sending or replaying any model request.
This exposes an additional cold UI hydration delay, not a fixed startup path.

Actual Process controls selected stability-review-20260906-02. The read model
shows source revision 11 unchanged, cancelled parent/reviewer, unknown
verify/review, completion not applicable, and unknown cleanup with no stage
timestamp. The rendered text matches. Run details and Stages begin collapsed;
Jobs remain visible first, including cancelled outcome and Not confirmed
cleanup. Keyboard expansion, same-run reinspection, switching to another run
and resetting disclosures all pass. No operation state transition or model
execution was invoked by these checks.

Screenshots installed-process-collapsed.png and installed-process-expanded.png
show the real native window. The recorded expanded text retains all stage and
metadata fields; the expanded screenshot itself shows only the visible portion.
The page remains dark at 1441 x 901 CSS pixels without document-width overflow.
The cards still use substantial vertical space; this is a targeted improvement,
not a finished overall UI redesign. Broader output linking and the global Work
inspector remain outside this correction.

final-health.json/final-ready.png capture the final main Chat: Ready, empty
composer, no dialogs or visible connection warning. Broker revision 560 has
zero active leases, activities, processes, cleanup-required entries and provider
quota reservations. No main Chat Send, creative package/model installation,
CLI update or model-default change occurred in this pass.

## Performance evidence and next work

Read-only traces of the prior main Chat smoke confirm 115,402 projected context
bytes from 30 selected events, with 141 events omitted from working context
under a retained loss receipt. The full native request was 150,497 bytes.
Provider metrics record 49,424 input tokens with native_cli_cumulative semantics,
33.390 seconds model latency and 32.076 seconds to first output; the UI showed
37.7 seconds. This is one retained-conversation observation, not a benchmark.
No new main Chat/model request was made to obtain this evidence.

The two author calls illustrate the same context overhead: the 25,537-byte
backend assignment produced a 184,317-byte native request; the 13,548-byte UI
assignment produced a 137,787-byte request. Prior context is still included,
and provider-side work also contributes to latency. These observations do not
prove that context alone caused the delay or justify an arbitrary lower cap.

Six first-party read probes took 142-475 ms; two capsule responses were about
196 KB. Despite the helper's during-author filename/initial description, both
captured broker snapshots were idle: the author had completed before the reads.
read-latency-conditions-correction.json retains this correction. This is not a
concurrency benchmark. No production performance setting was changed.

Next priorities are measured context selection/recall quality, startup phase
profiling and appropriately bounded provider retries/recovery, followed by
tested CLI updates/promotion and managed creative activation. Preserve the
searchable canonical archive and required instructions; do not blindly reduce
context limits, drop tools or guess task complexity from prompt length. Broader
Work/Operations layout, labels, creative/video UI and donor parity remain open.

## QA limitations and corrections

The Windows computer-use helper reported its native pipe unavailable. Existing
native WebView CDP was used; no viewport emulation or local agent model was used.
The first exact UI patch attempt correctly refused because the supplied text
used LF while the existing module used CRLF. No write occurred. The bootstrap
helper now preserves the target's consistent line endings, with no content edits.

The first new disclosure test failed at factory construction, before testing
the race: the source packet omitted validation of other-tab client methods.
AR added explicit fail-if-called unused interfaces. The real race was then
reproduced separately; production validation and regression assertions were
not weakened. All attempts and review rejections are retained.
