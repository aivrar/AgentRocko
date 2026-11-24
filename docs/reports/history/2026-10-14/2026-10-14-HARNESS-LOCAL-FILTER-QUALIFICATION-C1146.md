# C1146: autonomous local feature and exact context evidence

One user prompt in the visible source UI completed a new request-prefix filter on the corrected C1143 timing helper. Qwen implemented it, repaired its own syntax error after a real failed test, passed all 19 frozen checks, received independent Grok approval and delivered the final reply. No follow-up prompt, extra permission, operator retry or manual code repair was used. The result remains in an isolated workspace copy; it was not published into AR production code.

## Result and authority

- Qwen made 11 provider calls, two writes and two test executions within the granted four writes and three tests. The first edit put a block between `try` and `except`; the failed test exposed it, and the next edit repaired it.
- Only `timing_report.py` changed. Its final SHA-256 is `f37191c12a20ea2c46301060dc049441b25c0eb5838943dda7f3c9d4c5e56433`. All other fixture files and frozen tests remained unchanged.
- Final test output: 19 methods passed. Output SHA-256 `ae62b9f60949f315e5772e93c4d52c15ebab3389468007c034cce929513caf93`; test record `e900eb2672825da7494295e7c416e53b5000671c555cb2569d270de5e1e64c67`.
- Grok approved the exact worker output (`e96651039ba2a9a2d1f707bcf51ba4871247b1c8585818a13fba886e73b7ed06`) after inspecting the changed file, baseline and saved test evidence. Root review also checked the final code. Full-input validation precedes filtering; flag refusal, case-sensitive prefix, empty results, both output orders and existing atomic saving are covered.
- The 14 existing tests were not rerun during baseline preparation. Four of five new methods failed before implementation, with five assertion failures because one method uses two subcases. After implementation the model ran the full supplied suite. No post-success test rerun was needed.

## Timing and limits

| Stage | Seconds |
|---|---:|
| Prompt to Run | 83.85 |
| Worker | 197.69 |
| Review after worker | 111.55 |
| Completion delivery | 26.04 |
| Prompt to final reply | **419.89** |

The 300-second small-task target remains missed. Cold preparation was separate: plan 236.04 seconds and load 238.60 seconds. There were 22 provider calls and 415,986 reported tokens across all routes. Local engine aggregate decode speed was 35.09 tokens/second; eight of 11 calls reported cached tokens. Those are observations, not a controlled cache or hardware speedup.

Sol used four calls before Run and two schema lookups, then a queued response. All six C1144 preferences are in the saved policy; raw native CLI prompts were not captured, so this does not prove all six tools were simultaneously visible. Completion still took three Sol calls. Qwen reread source before editing and once after the passing test. The workload differs from previous runs, so lower total time cannot be attributed solely to C1144/C1145.

## Context qualification

A declared test-only passive wrapper saved each local canonical request and the provider encoder's output before passing the same request to the unchanged runner. All 11 canonical hashes match normal prepared receipts. These are encoder captures, not network packet captures. Every envelope satisfies the runtime conservative bound with the same 512-token margin, caller ceiling 6,500 and 2,048 floor.

The local saved policy is reply-budget version 5, context version 32. Multiple complete files were visible together, including five full reads on turn 5. Actual prompt usage left 221 to 4,800 tokens after the reserved reply and margin across the run; there was not a large unused margin on every turn. The failed test's full log tail remained visible during the repair, and the passing test log remained visible in the final answer turn. This run therefore does not establish missing failure text as its cause of delay. Older C1141 snapshots do lose full failure text while retaining outcome identities; that is the next bounded offline check.

## Integrity, UI and cleanup

All 22 live source pins stayed unchanged. Incremental export preserves all 16,074 earlier events across 946 streams exactly; 228 new events and 112 saved artifacts verify, with no unresolved references. The final transcript and approval were inspected in the UI, including a readable screenshot after collapsing the permission panel. Normal UI shutdown and browser quit left no owned app/model/browser process or resource reservation; the source port closed and resource configuration hash stayed unchanged. No global WSL shutdown, Omni mutation, app build or installation occurred.

The source launcher used the previously declared development dependency check rather than installed-image reconciliation. The run qualifies that source composition, not the installed app. Preparation-only helper mistakes and a read-only progress-print error are preserved in the packet; none altered production source or a running request. The watcher printed a null workflow field while active because of a helper nesting mistake; the saved workflow and terminal records are correct.

## Assessment and next work

| Area | Rating / 10 |
|---|---:|
| Architecture | 9 |
| Simple tasks | 8.5 |
| Task-list completion | **8.5** (previously 8) |
| Role coordination | 9 |
| Independent review | 9 |
| Context handling | 8 |
| Resource management | 8.5 |
| Efficiency | 6.5 |
| Useful learning | 6 |

These are scoped engineering judgments, not completion percentages or rankings against other projects. One autonomous local feature with self-repair strengthens task completion. Speed, stronger review challenges, held-out learning benefit and broader platform/provider qualification remain open. Continue with an offline failure-detail retention reproduction; do not repeat this successful model task or enlarge limits to manufacture a pass.

Packet: `artifacts/maintenance/harness-local-filter-20261014/manifest.json`. Supporting summaries: `completion-self-audit.json`, `actual-local-envelope-qualification.json`, `stage-timings.json`, `code-export/receipt.json`, `linux-cleanup.json`. C180 material triage was wholly read, identified and archived; no acknowledgment-only reply was requested.
