# C1188: explicit native reasoning effort and a two-worker UI trial

The qualified stock-next local engine now exposes an optional native reasoning-effort control alongside reasoning mode and the separate thinking-token budget. Existing saved configurations and defaults are preserved. Backend, UI, real load arguments and the loaded model's template were checked. The live task produced a correct, concise final explanation, but its formal workflow remained blocked by an overlong intermediate report. This is a successful control integration with a mixed task-quality result, not a universal model qualification or a speed improvement claim.

Evidence: `artifacts/maintenance/harness-native-effort-controls-20261015/manifest.json`.

## Source and verification

Five source/test files are recorded in the receipt: inference configuration and command compilation, fleet capability metadata, the Models form, its UI test file, and a new backend regression file. The optional field is omitted when unset. Unsupported engines, invalid levels, thinking-off and missing tool-template combinations are refused. The form preserves an explicit selection through save/remount/review, and clears it when switching to an incompatible configuration. No default, permission, tool catalog, routing policy, per-call request schema or task limit changed. Model templates may support fewer levels than the engine; the UI states that limitation. There is no model-name heuristic or automatic tuning.

- 77 Python tests and 90 UI tests passed on final source bytes. Logs and exact test/source identities are retained; no successful suite was repeated.
- Unchanged lines retain their exact line endings. Four representative existing full configurations serialize byte-identically through the saved original and current implementations. This is not an all-configurations enumeration.
- One visible source-development UI configured and loaded existing Qwen3.8-27B Q4_K_M on the 3090: four 16K slots, reasoning on, thinking budget 1,024, effort medium. Actual process arguments contain all three controls. No application distribution was built, installed or activated.
- Three no-generation native `/apply-template` probes confirmed the effective medium default and distinct low/xhigh instructions. These are formatting checks, not proofs of reasoning quality or numeric-budget enforcement.
- The saved UI image `operator-ui-resumed/native-effort-visible.png` shows the controls. `actual-final-answer.png` shows the correct conversation and completed response. Earlier loading/old-conversation screenshots are explicitly not result evidence.

## One distinct task, no rescue prompt

The single frozen user prompt asked for a task list, two local workers independently checking supplied template/engine documentation, independent Sol 6.1 review, and a practical final answer of at most 200 words. Source files and the oracle were frozen before Send. Sources were unchanged, no edits/tests were authorized, and no operator follow-up or manual retry occurred. The operator selected the local configuration, sources and role requirements; this is known-source documentation work, not autonomous web discovery or a held-out benchmark.

The lead used the newly advertised compact `routes` planning query, created and started the workflow through normal services, chose a 5,000-token ceiling per assignment, two workers, a 600-second workflow deadline and one repair round. The actual reply allowance varied with context. Thirteen local calls had no per-request reasoning override. Different workers' prepared-to-observed request lifetimes overlapped for 208.491 seconds; that includes transport/orchestration and is not a matched serial speedup or a GPU-kernel measurement.

The first independent review correctly rejected wrong line references, overbroad claims, corrupted literal thinking markers and a 1,990-word template report. One automatic repair corrected the substantive findings. The second review rejected only the template report's remaining 460 words against the lead's 400-word limit. Formal completion is therefore **blocked, repair_budget_exhausted**; no acceptance was manufactured.

Rocko automatically delivered a correct 188-word final answer, acknowledged that formal block, and separated documented settings from untested performance. The answer and corrected notes were checked against the exact sources. The output constraint on the final user answer and the unmet intermediate-worker constraint are different boundaries.

| Measurement | Observed value |
|---|---:|
| Send to saved final answer | 563.831 seconds |
| Completed calls | 27: 14 Sol CLI, 13 local |
| Local decoded tokens | 11,688 |
| Local per-call decode rate, weighted by decode time | 25.455 tokens/second |
| Local per-call prefill rate, weighted by prefill time | 779.361 tokens/second |
| Calls reporting cache reuse | 9 of 13 local calls |
| Operator follow-ups / manual retries | 0 / 0 |
| Failed model exchanges | 0; review rejections are distinct |

Cold setup is excluded from Send-to-answer. Summed per-call timings overlap and are not wall throughput. No causal comparison to C1184 or a different effort level is justified.

## Integrity, audit and cleanup

The incremental export preserves all 20,277 previous events in 1,174 streams exactly, adds 299 events, and verifies 124 referenced artifacts without unresolved references. All 39 live source pins remain exact. The actual final answer has SHA-256 `3f594d5b49eac14745edd665eccf2dc51393242dac74674fca9d156791999ed0`.

Normal UI shutdown completed all participants. The owned app, model and browser children are gone, the local port is closed, and all four broker reservation counts are zero. No unrelated GPU workload or Omni instance was stopped.

Shadow C208 and the relevant live notes were read, retained and archived. They confirmed the useful final/blocked-workflow distinction, complete source availability and limits on causal interpretation. The source-pin size metadata error they found was corrected before Send, with the original retained. Other setup and screenshot mistakes are disclosed in `execution-notes.md`; none is represented as a product fix or successful result screenshot.

The actual AR nonstream response decoder passes the provider's content through; it does not strip literal thinking tags. Whether the native parser contributed to the first report's malformed tags is not established by the saved content. Raw generated token identities were not captured. Do not patch literal source text, weaken the reviewer or retry the same task on that hypothesis.

## Next boundary

The configuration feature is complete. The remaining work is a bounded offline diagnosis of the already-saved overlong report, reply sizing and marker ambiguity, followed only by a justified change or distinct qualification. Keep formal acceptance separate from a useful final answer. Broader ratings remain unchanged: this run does not establish faster accepted work or useful learned transfer. No application, model or pending request remains running.
