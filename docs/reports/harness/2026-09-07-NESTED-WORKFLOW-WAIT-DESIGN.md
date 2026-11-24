# Durable nested workflow return — candidate implemented and qualified

H07 cannot pass by observing that a child launched a workflow. A parent worker's
output and its review must wait for the child's result. This design uses existing
H3 journals and completion delivery; it introduces no alternate scheduler or
mailbox authority. The first hardening batch is qualified separately.

1. Host-resolve and persist the exact parent workflow/round, operation, workload,
   attempt, capsule, assignment/context hashes and child configuration hash before
   child submission. Model-provided identity is insufficient. Start with one
   attached child workflow per parent workload; that workflow can contain multiple
   workers and independent reviewers. Reject a conflicting second attachment before
   effects. Recursive depth and shared budgets still apply.
2. Keep the initial model segment's terminal receipt, but withhold worker output
   and acceptance. Record a typed H3 `waiting_children` state. Review dependencies
   remain blocked. Require an actual natural model end; launching a workflow is
   not a safe point to kill a model or presume its tools have stopped.
3. Release the worker and coordinator H2 ownership after their actual process and
   activity cleanup. Exclude unresolved waits from eligible jobs, so even a single
   available runtime slot can execute the child. Waits are durable, not busy loops.
4. Reuse the child's canonical completion-delivery operation as the separately
   admitted continuation. Preserve original task instructions in their original
   role, frozen plan/context, permissions and exact child review evidence. Do not
   re-admit an already released H2 request or change its immutable H3 identity.
5. Once the continuation is terminal and resources are clear, validate the full
   binding and commit exactly one parent output carrying its original assignment
   and both child/continuation receipts. Complete the worker and admit its reviewer.
   Existing dispatcher wake hints and durable scans recover lost notifications.
6. Parent cancellation prevents continuation admission, controls the attached child
   and requires descendant cleanup. Pause preserves the binding and blocks automatic
   resume. Reject stale attempts, changed assignments, substituted completion
   notices and duplicate outputs. An uncertain started model segment remains
   indeterminate; tools must never be replayed to guess the result.

Primary source paths: `workflow_delivery_origin.py`, `durable_operation_graph.py`,
`recursive_operation_supervisor.py`, `orchestration_workflow_runtime.py`,
`workflow_completion_delivery.py`, `orchestrator_fabric.py`, and existing H2/H3
contracts. Current model-attempt and broker replay fences must remain unchanged.

Acceptance requires single-slot nesting without deadlock; no early worker/reviewer
completion; original instructions and exact receipts; duplicate/restart recovery
at each commit boundary; cancellation/pause races; child failure; cleanup failure;
root-budget exhaustion; then actual native main → child → reviewed workers → child
→ main completion. The one-attached-workflow policy is a deliberate first bound,
not evidence of unrestricted team resizing or arbitrary long-running autonomy.

Candidate02 implements this design.20 current nested integration tests pass;
independent review qualified shared-deadline propagation and descendant cleanup.
The frozen combined Linux candidate passes736 tests;175 relevant UI checks and
6host/51contained behavioral checks pass. Source manifest:
`artifacts/qa/harness-readiness-20260907/candidate-source-02.json`.
Native launch08 installation is verified. The first real nested trial failed
before child creation: its worker role omitted coordination tools, and the
recursive mediator did not translate the final inner result to the original
request ID. Candidate03 directly repairs both with catalog and multi-turn tests.
Candidate04 installed the repairs under routing2.4.0. Native nested02 passed:
the delegated coordinator dynamically created Codex/Grok child work/review,
released its parent slots while waiting, resumed via separate admission, passed
outer review and delivered the correct saved42 result to main. Canonical audit03
and native verification are saved in harness-readiness-20260907; all H2 counts zero.
Nested01 remains terminal and retained. Autonomous initial main-team selection,
live restart/cancellation and broader concurrency acceptance remain open.
Deadlines inherit immutable absolute timestamps; whole-tree clock rollback
resistance is not claimed. Public resource status derives from H2 receipts;
publication and cleanup still require child H1 owner-release proof.
