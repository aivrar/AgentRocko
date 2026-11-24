# C1065: preserve useful concurrency when a reviewer route has one slot

The context preview no longer suggests serializing the whole workflow merely because one route has a single slot. Resource admission enforces the route's limits. Independent workers do not need artificial dependencies, reviewers still cannot depend on reviewers, and lowering `max_workers` deliberately caps the entire workflow, including other routes.

This corrects C1063's overly conservative advice. It changes only the preview's guidance string, not scheduling, admission, permissions, limits, tool catalogs or saved execution. Shared independent review remains available when it preserves relevant evidence and responsibilities.

## Evidence

The saved C1062 run has six reviewer admissions across two rounds and 12 Sol calls. Every reviewer requested one Codex provider slot, and none of those calls overlapped. Local provider calls overlapped for 95.51 seconds. Each reviewer's complete 300-second task budget began after its admission. The time from submission to admission includes prerequisite work as well as capacity waiting; it is not a pure queue-time measurement. The parent workflow deadline still bounds the entire run.

Source inspection confirms the mechanism: the supervisor admits eligible work before executing it, while the mediated runner records a fresh task budget when execution starts. Existing resumed tasks retain their original budget; the wording does not promise indefinite queueing or automatic recovery from every admission refusal.

All six affected preview/coverage/repair tests pass on the final code in 6.87 seconds. No new model or browser run, unrelated suite, or application build was needed. The archived C1062 event file matches its sealed hash before the offline timing check. Production changes are confined to one function's text; original line endings remain intact.

The external one-way note `shadow_auditor/for_shadow_auditor_20261013_124457.md` identified this issue. It also proposes preview/create binding and plan reuse. Those are separate interface changes; no approval, resource grant or automatic graph rewrite has been inferred from this wording correction.

Evidence: `artifacts/maintenance/harness-route-concurrency-guidance-20261013/`. No measured speedup or automatic adoption by a model is claimed.
