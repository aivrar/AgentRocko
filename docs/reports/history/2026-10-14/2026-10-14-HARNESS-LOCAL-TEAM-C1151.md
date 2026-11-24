# C1151: one-prompt local coding team and task-list completion

The source harness completed a two-module extension from one visible UI prompt. Sol 6.1 created the task list and dependency graph; two Qwen 27B workers implemented independent modules; a third local assignment tested the integration; Grok independently reviewed the saved source and test evidence; Sol automatically delivered the result. There was no operator repair, extra grant, second Send or model retry.

This is a successful bounded team qualification, not a claim that the harness is universally 10/10. Speed and broader qualification remain open. No app source changed, no distribution was built or installed, and the generated example remains in an owned workspace copy.

## Setup and result

- Packet: `artifacts/maintenance/harness-team-report-20261014/`.
- Owner/copy: `c1151-team-lead` / `c1151-team-copy`.
- Workflow: `c1151-provider-report`; one round, formal task list requested, every task completed, accepted and delivered.
- Frozen operator inputs: the previously approved interval helper, a README interface contract, two unimplemented modules and 12 behavioral tests. The prompt requested a task list, local workers and independent Grok review, but supplied no workflow graph, tool IDs, implementation or rescue instructions.
- Initial UI grant: six writes and three test attempts; exactly two writes and one test used.
- Local profile: existing stock llama.cpp next, Qwen3.8 dense 27B Q4_K_M, four 16K slots on the 3090, unchanged resource configuration. No runtime sweep. The 3060 desktop and unrelated services were untouched.
- Lead: `gpt-6.1-sol`, low reasoning. Review route: `xai.grok-cli`, configured default, low reasoning. The records do not attest a specific underlying Grok version.

Only these two files changed in the copy:

| File | SHA-256 |
| --- | --- |
| `report_groups.py` | `bbf3b5fac8ba4c882cd0a1f23faa2e00a8e20b9e294b3c745a6bf93c758ce882` |
| `render_report.py` | `470a820d69402b6ed57c7befb6af827db94efdcd62d97d34de513a7cf0672db0` |

The grouping module adapts the new call fields into the preserved helper's request fields, validates and deduplicates records, and reuses the helper for overall and sorted provider summaries. The independent renderer produces the documented Markdown, escapes labels, preserves supplied order and exact integer metrics, and does not mutate inputs. Root read-through review found no defect against that contract. Copies of all final files are under `delivered/`.

## Tests and independent review

The local integration worker ran the exact authorized unittest discovery command once: **12 passed**, exit zero. The frozen helper, README and tests remained unchanged. No successful test was repeated by the operator.

- Run: `c1151-qwen-integration-run1`.
- Exact 111-byte output SHA-256: `72f09eca554e87a45b7156c6109520cf15e8b6ec157dc5c033610649b49b8698`.
- Test record: `fb52ad42a9e77b922da1af999ee4528cc63ee8ff40e9e0186d7326d016e36c9d`.
- Workspace manifest: `21aeb3c90f7a75abe2f7199ec4a8cd895d2dd9cc44e910f524a906995283f475`.

Grok read the current files, changes and saved test result. Its post-test changes scan matched the test manifest and matching-run record. Its schema-2 approval binds the saved plan and all three required worker outputs, with no blocking finding or suggested repair. `review-test-lineage.json` preserves these joins. This verifies the integrated current copy, not merely the workers' statements. The local test's aggregate containment and cleanup also completed.

## Concurrency and measured time

| Stage | Seconds |
| --- | ---: |
| UI Send to normal Run request | 107.444 |
| Parallel implementation stage | 156.530 |
| Integration after both implementations | 66.997 |
| Independent review after integration | 117.302 |
| Completion delivery | 34.428 |
| Send to saved final answer | **483.547** |

The implementation worker lifetimes overlapped by **122.853 seconds**. Their local prepared-to-response request intervals overlapped by **113.872 seconds**. Integration began after both implementations completed; review began after integration. These are application/request intervals, not a GPU-kernel utilization trace. There is no matched serial run, so no causal parallel speedup is claimed.

Twelve local calls reported 4,244 generated tokens, 80,029 newly processed prompt tokens and 20,563 cached tokens; four calls reported cache reuse. Summed per-call timing gives 24.240 decode and 737.392 prefill tokens/second. Because calls overlap, those ratios are not aggregate wall-clock throughput. Local adapter durations sum to 294.925 seconds; Grok to 110.111; Sol to 129.453. Total reported provider tokens: 540,536.

Cold planning and loading separately took 241.122 and 225.380 seconds. They are excluded from the warm task time and are not attributed exclusively to hashing, imports or disk I/O. The observed workflow settled early; the 1,200-second observer limit was never a required wait.

## Planning and context findings

C1150's ordered-preference flag was present on both new chat turns and absent on worker/reviewer turns. Planning reached Run on model call six and used four schema lookups. Every lookup targeted a tool absent from that exact call's advertised catalog; none was an ignored visible schema. Three looked-up tools had appeared on earlier pages. Preferred tools therefore still move off the bounded page when other schemas compete for space.

The previous, different C1149 task used six planning lookups and reached Run on call seven. This new observation supports uptake of the preference mechanism, not a controlled performance claim. Completion used two direct result reads and then answered, without a schema lookup. C1148's reader preference was used again.

All 12 captured local prepared request hashes and actual HTTP encoder payloads match the recorded requests and fit the 16K bound. Reply policy 6 was present; no failed test occurred, so its failure-retention branch gains no new live credit. The Markdown worker reread its file and recalled an archived result before answering. That additional context/receipt work is the next bounded offline investigation; it is not yet diagnosed as a product defect.

## UI, history and cleanup

The run used one visible Edge window through AR's governed browser runtime. The Process page showed reviewing status and automatic return; the final Chat screen showed the correct selected owner, ready state, exact file hashes and an honest no-promotion statement. The normal shutdown confirmation stopped the source app and model; browser cleanup reported zero remaining workers/resources. The source broker had zero active workloads, processes, activities or provider reservations, and its resource configuration hash was unchanged.

All 22 launch source pins were unchanged. All 16,507 prior events across 970 streams remained byte-exact. The incremental export verifies 288 new events and 126 referenced artifacts with no unresolved references. This packet exports only new events, not another full historical copy.

One operator UI setup error occurred before Send: the Loaded control was initially addressed with the wrong role and performed zero actions; the role was corrected before submission. It caused no model retry. Normal tab navigation was used during the task. After the successful run and clean shutdown, a household power outage interrupted report preparation only; no outage investigation or repeated model execution was needed.

## Ratings and remaining work

These remain engineering judgments within the source-harness scope, not percentages complete or a popularity forecast:

| Area | Rating |
| --- | ---: |
| Architecture and permission boundaries | 9/10 |
| Simple-request autonomy | 8.5/10 |
| Task-list completion and recovery | 8.5/10 |
| Worker coordination | 9/10 |
| Independent review and evidence | 9/10 |
| Context adaptation | 8/10 |
| Resource management | 8.5/10 |
| End-to-end efficiency | 6.5/10 |
| Proven useful learning | 6/10 |

C1151 adds real parallel implementation, integration and task-list completion evidence without operator rescue. It does not prove a repair round, campaign continuation, learned-skill benefit, all hardware/models or the installed/native app. The remaining immediate work is to inspect the exact successful-write/context recall and planning-page transitions without another model run, make a narrowly justified correction if one is found, and keep qualification proportional to the changed behavior. Larger limits, weaker review, repeated green trials and speculative cache changes are not warranted by this result.

Shadow C183/C184 full reports were read, recorded and archived; both pairs were acknowledged and matched. C185's material live-snapshot message was read and archived; its post-test manifest, mapper and multi-output-review boundaries are covered here. Final packet review is requested through the seal notice.
