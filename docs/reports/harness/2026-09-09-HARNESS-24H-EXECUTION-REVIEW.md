# Harness execution review: last 24 hours

Window: September 8, 2026, 14:13:34 UTC through September 9, 2026, 14:13:34 UTC.
Reviewed existing receipts and checkpoints; no model requests, app restart,
product changes, or test reruns were performed for this review.

Finding new defects is expected and remains in scope. The opportunity is to
reduce the cost of reproducing, fixing, and verifying each defect. Much of this
period also involved implementing missing integration behavior, including typed
candidate building, nested completion evidence, and saved provider controls.

**What the records show**

| Measurement | Recorded result | Interpretation |
| --- | --- | --- |
| Successful installation receipts | 34; 25.0 minutes of installer runtime | Frequent deployment creates measurable overhead. |
| Native launches | 37; 35 observations recorded full Ready | Two observers did not reach full readiness. The 76 result includes a manual Settings retry. |
| Recorded startup-to-Ready intervals | 89.9 minutes total; median 163.3 seconds | Some waiting overlapped useful work. Failed startup waits, shutdown, and separate verification are excluded from this total. |
| Python JUnit reports | 208; 19,168 test executions across 2,209 distinct test IDs | Repetition includes legitimate regression coverage, different platforms, and expected failing reproduction tests. It is not a count of wasted tests. |
| Recorded Python suite durations | 4.23 runtime hours summed across reports | Runs can overlap. This is not 4.23 hours of exclusive elapsed work. No identical report structures were found. |
| Six broad Linux runs, revisions 35–40 | 950–1,267 tests each; 64.0 runtime minutes combined | Related changes warranted regression coverage, but running cheaper contract checks first and batching changes can shorten the feedback cycle. |
| Ten captured UI test logs | 4,913 checks; 50.0 seconds combined | These checks are inexpensive; retain them when UI changes. This sample does not account for every UI command. |
| QA artifact activity | 615 Python files and 342 PNG files modified in the window | Evidence volume and helper maintenance are substantial. File counts do not measure writing effort or prove waste; some helpers are generated copies. |

Install plus successful/recovered startup intervals total about 115 minutes.
These figures do not explain all 24 hours: coding, investigation, model work,
coordination, and waits are not completely attributed. No complete CLI billing
or assistant token ledger was available in this review. There is no defensible
exact dollar saving or completion-time promise from these receipts alone.

Evidence: [machine-readable summary](../../../artifacts/qa/process-review-20260909/summary.json)
and [receipt/test inventory](../../../artifacts/qa/process-review-20260909/inventory.json).
Inventory scans only top-level files in the harness-readiness, endpoint-harness,
and diagnostics-accounting QA folders. File modification time selects the window;
explicit UTC launch timestamps identify launches. Other folders or unrecorded
commands may add work beyond these totals.

**Useful progress to preserve**

- Coding trial 07 produced and qualified an isolated candidate, obtained an
  independent Grok review, delivered completion to Chat, and cleared resources.
- Trial 08 completed the disclosed rejection/repair/review cycle with two
  candidates and one repair. It proved repair orchestration for that case.
- Nested trial 05 completed child work/review, durable parent waiting, return,
  outer review, and main completion. Its verified evidence remains useful.
- Standard indexing reduced measured directory discovery from 22.095 seconds
  to 0.378 seconds in the recorded comparison. Ordinary startup now verifies an
  installed package instead of rebuilding it on every launch. Overall startup
  remains slow and variable; those results do not close H09.
- Exact local owner recovery, context continuation across process exit,
  permission-scoped archive fixes, and saved provider/CLI controls were added
  and checked. Their limitations remain recorded in the scorecard.

These are real milestones. Whole-app autonomous construction and the four donor
ports are not established by these bounded successes.

**Where to change the working process**

| Finding | Concrete evidence | Change for the remaining work |
| --- | --- | --- |
| Deployment is too fragmented | 34 installations; revision 79 required a cycle for one feedback sentence | Group related fixes and their small UI follow-ups before one freeze/install. Deploy sooner for an active blocking fault or when installed evidence is necessary. Record minor findings immediately and include them in the next relevant batch. |
| Cheap integration checks sometimes run too late | Revision 52 and 67 failed generated API/example/manifest checks; revision 61 found an unserved JS import after a 284.5-second suite | Run existing schema/example/import/role-binding checks first when those surfaces change. Resolve those failures before the broader affected suite. Use the normal generator, never edit hashes to suppress a failure. |
| Full model workflows have exposed low-level failures late | Mixed01 could not fit its initial request; mixed02 reached one provider turn but retained only a generic invalid-tool error | Establish the actual request/tool budget and useful failure detail with a bounded provider probe before spending a full team/candidate/review run. Reproduce an observed defect offline where evidence permits. Preserve failed identities and never replay uncertain work. |
| QA implementation itself creates rework | Wrong result-envelope assertion in 77; nonexistent parser method in the 78 fixture; earlier schema/import fixture mismatches | Inspect actual signatures and wire shapes before writing the fixture. Reuse the existing logged runner and parameterize repetitive deployment/observation helpers. Avoid building a second automation framework. |
| Evidence maintenance competes with product work | Many copied per-revision helpers; multiple historical sections still say “current” or “running” | Maintain one authoritative current-state entry and a small receipt index. Preserve historical records with clear supersession. Capture changed UI paths and important state transitions; reuse unchanged screenshots and proofs. |
| Test selection can be more deliberate | 19,168 recorded executions across 2,209 test IDs | Run the reproduced failure and affected integration checks first; broaden at a meaningful batch boundary. Rerun accepted cases when changed dependencies, failures, or unresolved risk justify it. Keep cheap UI checks and meaningful recovery tests. |

As a conditional illustration, avoiding 18 deployment cycles at the recorded
median install-plus-startup duration avoids about 63 minutes of those operations.
This is not a forecast of 63 minutes less total development time: overlapping
work and necessary acceptance cycles affect the actual saving.

**Sequence toward near-10/10 harness readiness**

| Order | Work | Evidence required to close it |
| --- | --- | --- |
| 1 | Finish the API tool/context path in one coherent batch. Include the recorded nonstream tool-name type-validation follow-up. Preserve Codex author/Grok reviewer as the already-proven comparison path. | A diagnosable provider exchange using the actual visible tools and declared context; then one new bounded API coding/qualification/independent-review/completion case with no outside steering. No implicit context increase, guessed JSON, invented evidence, or blind retry. |
| 2 | Address measured startup/read latency. Start from retained initialization/audit timing evidence. | Identify the expensive phase and show a conventional correction, followed by one installed measurement with truthful Ready status and responsive controls. Preserve durable accounting; do not solve latency by dropping required writes or extending every timeout. |
| 3 | Close remaining archive and interruption gaps, grouping changes by affected component. Keep remaining operator-control limitations explicit. | Useful permission-scoped execution-body search; preserved constraints and exact recall; remaining CLI/nested cancel/restart outcomes with no duplicate effects or stranded attributable resources. Reuse already-proven local owner/process cases where their dependencies remain unchanged. |
| 4 | One combined installed/portable acceptance pass for remaining changed paths. | Actual supported lifecycle/portable behavior, changed UI controls usable, clear resource ownership, and canonical coding/review/completion evidence. Existing CLI coding, repair, and nested successes are rerun only if affected. |

Every newly found defect stays in the master reference file. Prioritize defects
that block useful coding, lose authority/history, duplicate effects, leak
resources, or misreport success. Bundle smaller usability/diagnostic corrections
with related work. This is scheduling, not removal from the quality target.

For each batch report: the capability now demonstrated, defects closed/newly
found, any regression, deployment count, test/model runtime where recorded, and
the exact next missing proof. A test count alone is not a readiness score.

Current product state remains installed79, Chat Ready and idle, no active model
request. Mixed01/02 remain failed terminal trials. API coding, startup efficiency,
execution-body search, broader recovery and final portable acceptance remain open.
The [master readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) remains
the complete issue register.
