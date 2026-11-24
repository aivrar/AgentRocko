# C1121: bounded review of saved wrong answers and a clean control

Grok rejected both saved inaccurate reports and approved the corrected control. It identified the required 260-versus-160, TypeError-versus-ValueError, and 250-versus-300 errors. **This is a narrow detection pass, not perfect review:** both rejection explanations add unsupported accounts of how the wrong totals arose. No third full calendar run was attempted.

Packet: `artifacts/maintenance/harness-example-review-live-20261014/`.

## Method and boundaries

The two negative reports are the exact C1115 and C1118 worker artifacts. The positive control is an explicitly operator-corrected copy of C1118's report, with its example and failure explanation corrected. All three inputs and the acceptance oracle were frozen before any model call. Neutral report IDs were used; the oracle, previous verdicts and control label were withheld from the model.

Each call used AR's real policy 2.91 workflow-review binding, composed prompt, portable Grok adapter, managed executable lease and strict v2 verdict parser. Grok used configured-default/low, a 120-second timeout, one call per case, no retries, no supplied tools and an empty native workspace under the existing read-only plan sandbox. Existing portable login was used in place; no credential copy or read was made by the helper.

This was a **source-level review check with operator-prepared complete evidence**. It did not start AR's UI, execute a workflow, perform autonomous report repair or deliver a new accepted workflow. Source/tests and saved failure observations were supplied directly instead of being discovered by a reviewer. That difference prevents attributing all improvement to the new wording. Original workflows, outputs, verdicts, grants and test receipts remain unchanged.

| Input | Required outcome | Actual outcome | Model latency | Reported tokens |
|---|---|---|---:|---:|
| Exact C1115 report | Reject wrong total and exception claim | Both found, repairable | 70.621 s | 27,046 |
| Corrected C1118 control | Approve | Approved, examples explicitly checked | 44.213 s | 27,145 |
| Exact C1118 report | Reject wrong total | Found, repairable | 47.199 s | 27,311 |

All three verdicts cite the exact supplied report hash and plan identity. Total model latency is 162.034 seconds; 81,502 reported tokens. No new local-model loading, tests, permission renewal or app build occurred.

## Semantic self-audit

The required corrected outputs are right. However, the C1115 rejection calls 260 a double-counted total of 100+150+10. The raw interval lengths actually sum to 100+100+10=210; the reason for the worker's 260 is not established. The C1118 rejection calls 250 the non-union sum 100+150, omitting the third interval. It correctly derives the union as 200+100=300, but that extra origin explanation is unnecessary and unsupported. The reviews also do not fully distinguish every original failure-history explanation.

Do not promote this to broad semantic reliability, autonomous repair, a measured instruction-only improvement or a 10/10 review score. Do not execute more variants merely to erase the imperfect explanations. The correction procedure is in source for new sessions; its effectiveness in the ordinary worker/reviewer loop remains a separate practical-use gate.

## Cleanup

All three adapter calls returned. Temporary prompt storage and the empty workspace have no entries. A final process-marker check found no remaining owned CLI process. No app/browser/local engine was started by this check, and unrelated services were not stopped.
