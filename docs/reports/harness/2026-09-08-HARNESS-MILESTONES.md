# Agent Rocko harness milestones

Updated September 8, 2026 (local time). This is a short progress view; the
[readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) remains the issue
register and the [acceptance plan](2026-09-07-HARNESS-HARDENING-ACCEPTANCE.md)
defines the remaining gates. Earlier checkpoints in those files are historical.

## Proven milestones

| Milestone | Evidence and limits |
| --- | --- |
| Unattended coding with independent review | Trial 07 produced and qualified an isolated candidate, obtained Grok's independent review, delivered completion to Chat, and released all tracked resources. This was a bounded coding task, not general application completion. |
| Automatic rejection and repair | Trial 08 rejected a deliberately seeded defect, automatically created one repair round, qualified the second candidate, obtained approval, delivered completion, and cleared resources without operator steering. This was a disclosed repair test, not blind defect detection. |
| Correct tool discovery across CLI naming | Installed 50 resolved exact provider-facing tool names within the role's visible catalog. Grok's schema lookups succeeded during both trial 08 reviews. Hidden or ambiguous tools remain denied. |
| Truthful timeout and cleanup reporting | Trial 09 reported the initiating author timeout, delivered the failure to Chat, and cleared resources. It produced no candidate; the failure is retained. |
| Saved endpoint connections | Installed 54 passed actual UI save/reopen, restart persistence, and removal. The QA entry was removed and the original configuration restored. The startup override remained active, so this did not test live activation of a saved route. |
| Credential destination binding | Installed 53/54 checks the saved provider and HTTPS base URL before returning a key to either endpoint routing path. Mismatched destinations are rejected; reopen, rotation, deletion, and correct bindings have regression coverage. |
| Connections UI feedback | Native screenshots verified consistent controls and persistent removal feedback. The full UI suite passed 485 tests. This accepts this UI slice, not every workspace. |
| Shared operation/status/output read | Installed 56 passed exact native state/receipt/page comparison and visible reviewed-workflow inspection. In an isolated four-preview benchmark, event verification fell 90% and median time fell from 66 ms to 11 ms. Native request latency has not yet shown a clear improvement. |
| Native UI under concurrent reads | Installed 56 handled 12 reads at concurrency 4 without failures, lost controls/selection, or page errors. The visible interface maintained roughly60fps during the short sample; resources were clear before and after. This is not a model-load soak. |

## Work in progress

| Next milestone | Current state | Acceptance needed |
| --- | --- | --- |
| Reduce idle polling overhead | Installed 57 also removes a duplicate workflow-directory read. Idle dispatcher still uses 11.1% of one CPU core in a 20-second sample; no firm overall gain claimed. | Remove redundant journal reads while retaining recovery and resource checks; remeasure. |
| Complete connection management | Saved routes and existing credential references work. | General key editor, host provider-budget/CLI settings, and native activation of saved routes. |
| Dependable interruption recovery | Existing deterministic coverage and truthful failure receipts; broader live acceptance remains open. | Cancellation/restart, uncertain effects, and cause-specific recovery without duplicate work. |
| Context and archive reliability | Durable evidence exists, but trial 09 recall reported incomplete coverage. | Useful permission-scoped retrieval, small-context rollover, preserved constraints, and no repeated effects. |
| Supplied-input reasoning workers | Installed60 nested05 selected the correct no-tool route and passed child and outer reviews with host lifecycle evidence. | Broader task/provider variety remains open. |
| Dynamic teams under load | Installed60 nested05 passed child work/review, durable parent wait, exact task continuation, independent outer review, completion delivery and cleanup. Verified176events52artifacts; no repeated create/run calls. | Broader shared-budget exhaustion, restart/cancellation, and sustained mixed-route work. |
| Responsive startup and idle behavior | Installed69 reached full readiness in136.289 seconds with4abortedreads. New timing evidence identifies cold telemetry lookup/insertion/commit and serialized lock waits; speed remains open. | Identify the slow steps, then demonstrate improvement under representative load. |
| Release readiness | Installed Python source is verified; native host remains build 33. | Native/portable relocation and lifecycle qualification plus remaining operator/UI gates. |

## Roadblocks and limits

There is no hard architectural blocker at this checkpoint. Grok 4.6 with xhigh
reasoning has passed independent review roles, but its latest author trial
exhausted a 300-second task budget before producing a candidate. That role is
not qualified. Increasing the timeout or replaying uncertain work is not being
counted as a fix.

The harness is improving, but it is not yet proven 10/10. A passing coding trial,
a passing repair trial, and passing test suites do not establish every recovery,
resource, context, UI, or four-distro creative workflow. Direct Codex work remains
focused on the harness before returning to general app self-building.

Latest nested04 checkpoint: parent return saved, outer review rejected; completion delivered and all tracked resources clear. Canonical audit and reviewer lifecycle evidence fix are next. UI child-content access and a recovered workspace read timeout remain open.

Nested04 canonical join is now verified (168 events/47 artifacts): child review, durable wait, original-task continuation, no repeated team effects, and shared return budgets. Overall review remains rejected; candidate60 supplies the missing reviewer evidence and is under regression, not installed.

Installed60 adds verified reviewer lifecycle evidence and passes219Linux/contained6+51 checks. Fresh nested05 is running on Codex/Grok; live acceptance pending. Startup remains182.967s and the newly reproduced round-review UI gaps remain open.

Latest: nested05 fully accepted with verified lifecycle evidence, main delivery and clean resources. Status/review inspection feedback and intermittent session bootstrap timeout are the next direct fixes. No10/10 claim.

Installed62: actual native Tasks and reviews now exposes saved outputs and approved Grok review; exact selected round, wide/narrow nooverflow,0.956sinspection, allresourcesclear. Status correction passed held real nested review. Startup182.873s remainsopen; measured44.667s orchestration/Omnimanager interval needs finer attribution. Empty error outline fixed only in workspace pending qualification.

Installed63: empty error outline fixed and actual wide/narrow review inspector accepted; all resources clear. Startup182.958s remains open. Stage measurements identify directory discovery22.095s and master reconstruction24.782s. Candidate64 adds a standard directory index; compatibility passed, broader/native qualification pending. Isolated graph profile confirms repeated mailbox validation dominates CPU; existing typed-input corruption checks remain required.

Installed64 directory discovery fell22.095s to0.378s with a standard SQLite covering index. 144Linux/contained6+51 passed; actual wide/narrow UI accepted. First startup169.410s vs182.958s, with a suspected one-time index creation cost in model-harness initialization. Same-source normal restart is under observation; no overall readiness claim.

Installed64 repeat startup163.307s; discovery1.852s vs22.095s baseline. Found normal startup rebuilding/reinstalling unchanged code. Candidate65 separates verification from explicit installation; real package-record verification0.471s, 677files checked. Native65 acceptance pending.

Installed65: ordinary startup now verifies the installed package without reinstalling it (before/after hashes and mtimes identical). Full startup FAILED: global Ready112.282s but Settings stays Unavailable after recovery. Existing timings show a roughly9ms Settings handler blocked by seconds of synchronous audit delivery. Fixing that bottleneck is the current H09 priority; no full startup/10/10 claim.

Installed66: truthful Settings readiness and slow append-stage diagnostics pass78Linux/UI495/contained6+51, with2932installed comparisons matching. Normal startup and actual stage attribution are under observation; storage latency is not yet fixed.

Installed66 native UI accepted: Settings failure is reflected in global status; full readiness142.503s,4abortedreads retained. Saved05 review inspection1.008s, both screenshots viewed, allresourcesclear. The next bounded gap is on-demand parent-published child lifecycle evidence; overall harness and startup performance remain incomplete.

Native68: startup136.018s/4abortedreads remains slow. Child inspector FAILED because UI expected a boolean where the host publishes an event reference. Actual wire fixture reproduced the failure;69corrects exact reference validation,24focused/UI519passed, native acceptance pending.

Installed69 child inspector accepted:0.828s explicit saved-evidence read, child results/review/coordinator and return tool records visible, wide/narrow screenshots viewed, allresourcesclear.70addresses confirmed SQLite setup connection leaks; startup/locality/recovery/load gates remainopen.

Installed70 explicitly closes telemetry/H1 connections on failed setup;83Linux/77Windows+1skip/contained6+51passed and2932installed comparisonsmatch. Native readiness/savedinspector confirmationpending. No performancefixclaim.
