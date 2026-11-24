# C988 — saved-work recovery, cancellation and finite autonomy

The large harness operation continues. This is source/development evidence, not a distro build or installed qualification. The user's latest requirement is explicit: one request to verified completion, with steering while work runs. No universal10/10 claim.

## H2g: correct local result, assisted completion

The ordinary UI prompt asked Sol6.1 to finish a small workout timer through local Qwen27B/NInfer and an independent reviewer. The original worker timed out after saving correct code. Sol preserved it, requested the exact tests, then created a linked saved-work handoff/review workflow. The local worker verified the saved result without rewriting it; Grok independently approved it; the owner delivered an accurate final answer automatically.

**One operator approval was needed for the lead's test request.** It used generic `workspaces.manage experiment_run`, outside the original delegated editing-worker grant. This was a correct permission boundary and an autonomy failure. No operator code/test edits or follow-up prompts were supplied. The original workflow remains blocked; the linked review is accepted. This is not an unassisted pass.

- Only `durations.py` changed: `d9ef156df4e7444d8c370d066c469005429523c136889648bc40e6d00235d856`.
- Frozen README and eight tests unchanged. One saved test run, exit0, eight passes, tested snapshot matches the current copy. Exact106-byte output SHA: `698d16d7b93c4bd9707d3cfacda6fb1e0fea99ed0cda6e69bedc42772940540a`.
- Grok's exact independent verdict and worker handoff are in `h2g-reviewed-outputs.json`. I read the final code against the frozen README; the implementation matches the required ASCII formats, integer/type bounds, rejection cases and formatting.
- 37 saved provider calls:1,375,499 prompt tokens,25,923 completion tokens,827.769 provider seconds; first-to-last saved call span1,083.525seconds. Counts exclude H3c. This is a quality result, not a speed pass.
- The lead selected7,000 output tokens; H2f selected4,096. The improved result cannot be attributed solely to the output-reservation fix. Actual owned process argv confirmed reservation0 before H2g.
- Active Process/Chat tab switching preserved the same foreground request. A full page reload remains distinct and can cancel a foreground stream.

## Controls: distinguish operation from workflow

H3c used the visible generic operation control. It really committed cancellation, despite its form returning to initial wording after refresh. The local call unwound, no reviewer ran, and the route returned to two free slots. A second workflow-driver tick treated the still-owned supervisor execution lease as a resource failure and permanently saved `harness_resources_not_clear`.

A deterministic test reproduces that failure. The source now defers `busy` just like `draining`; the existing owner retains its resources, and no second executor starts. After cleanup, cancelling only a native operation still correctly leaves its enclosing workflow blocked as `predecessor_cancelled`. This does not silently change operation cancellation into workflow cancellation.

H3d used the normal workflow panel Run/Cancel. My initial selector used the visible caption `Cancel`; AR's browser snapshot names that control from its longer title, so the selector did nothing. By the corrected click, Grok's review had started. The workflow then reached `cancelled/user_cancelled`, resources clear, local route ready/zero active/two available. Therefore the early-worker/no-reviewer gate was missed; this establishes review-stage workflow cancellation only. No blind replacement run was made. No files or test runs changed in that probe.

Operator setup errors are retained: one wrong Agent label; one GET request to a POST read-only fleet endpoint, before Run; the Cancel caption/title mismatch. These were operator errors, not model failures. I corrected the earlier suspicion of failed UI submission from the durable H3c events.

## Source changes

1. `orchestration_workflow.py`: treat an owned busy supervisor as temporary, preserving leases and eventual terminal assessment. No permissions, catalog, routing, deadlines or retry counts changed.
2. `task_execution_authorization.py`: new Full auto guidance version34 explains saved-code recovery through a delegated editing-worker follow-up under the same original request/copy/grant. It forbids the generic owner test workaround and duplicate completed work; expired/revoked/exhausted grants still require the specific missing permission. It adds no authority. Versions1–33 remain byte-exact. The next fresh live task must qualify whether the guidance changes model behavior.

## Verification and self-audit

- Before-fix cancellation test fails on the permanent wrong reason. Final three related workflow files:43 passed,1 failed in88.04seconds. The failure was an existing injected-cancel fixture encountering a real short mutation-lease collision before its intended post-commit injection; a single isolated rerun passed. Do not describe the combined run as all-green or sum the rerun into a clean total.
- Final guidance/authority/budget files:96 passed in115.77seconds. Saved prompts, attempt limits and revocation checks remain intact.
- Incremental export validates1,939 prior events plus389 new events/138 new blobs; H3d adds63 events/11 new blobs while preserving the2,328-event prefix. No unresolved artifact references.
- H2g final chat was inspected in the visible browser and saved as a screenshot. H3d cancellation screenshots are saved and inspected; the immediate post-click image is a transitional stopping view, and the later public terminal record proves cancellation.
- Model released through its normal UI control: publishedfalse, contained processes0. Source server exited0 through Shut down. Visible browser stopped cleanly with zero workers/resources. No forced shared-runtime stops, build, installation or activation in this checkpoint.

## References and next work

- Evidence root: `artifacts/maintenance/harness-swarms-20261012/`.
- `checkpoint-C988/manifest.json` enumerates final sources, originals, tests, live scripts, incremental history, calls and screenshots. Previous sealed packets remain unchanged.
- `2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md` remains the operation plan. S1's prior one-prompt pass stands; S2 now has a useful NInfer result with disclosed assistance. Useful parallel throughput, steering/campaign repair, remaining model formats, research recovery and held-out learning remain open.
- Shadow request `for_shadow_auditor_20261012_113000.md` covers these changes. Runtime compiled-launch identity and initial installer I/O admission remain open; no borrowed qualification from startup logging alone.
- Next: restart only the source app with current fixes; continue the prepared model/format lanes, then use a proven lane for a genuine task-list repair/steering qualification. No third blind NInfer coding retry. Keep autonomy and actual end-to-end latency as gates, not just accepted code.
