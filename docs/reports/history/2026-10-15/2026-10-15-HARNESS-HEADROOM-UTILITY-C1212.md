# C1212: one-prompt local coding, review and delivery passed

The visible source-app trial completed from one Send. Local Qwen 3.8-27B implemented the offline slot planner, ran the exact eight frozen tests once, and supplied a correct example. Independent Codex GPT 6.1 Sol inspected the source, baseline and matching test receipt and approved. The lead delivered the result automatically. The main coder independently read the code, verdict and final example; no material defect was found. Both start and final screenshots were inspected.

## Result and authority

- Only `slot_plan.py` changed, to 1928 bytes, SHA-256 `93bae7dc0aabe474e3b9336f1d3092a142e7edfa5158eaa7332b4e750569e1ed`.
- The implementation validates exact CPU/RAM mapping keys and nonnegative integer values excluding booleans, requires positive per-slot costs, clamps overcommitted headroom to zero, uses integer-only capacity calculations and never mutates inputs.
- The README and tests retain their pre-model fingerprints. The one run `slot-plan-run-1` passed 8 tests in 0.002s, exit 0. The complete 106-byte test log hashes to `75ff54e727b57e4bd7b88956ed0c92c4b9a416e6f0976707e8fb54aa385ac0bd`; both later changes observations match its current-copy manifest.
- One of four permitted writes and one of two test runs were used. General Mapping support was inspected in source, not claimed as a separately exercised test.
- The task list, workflow acceptance, exact independent review and delivered chat are saved. There were no model/tool failure events, manual retries or follow-up prompts.
- The fixture/contract/tests, named role choices, runtime and bounded permission came from the operator. The lead chose the graph and assignments. This is autonomy after setup, not discovery of all user requirements or permissionless execution.

The source workspace fixture remains its original stub. The result stays in AR's owned `c1212-slot-copy`; portable retained copies are in `artifacts/maintenance/harness-headroom-utility-ui-20261015/delivered/`. Nothing was promoted into AR's own live resource scheduler. It is a pure offline CPU/RAM utility, not a GPU estimator or system configuration change.

## Time, context and model controls

- Send to final saved reply: 232.426 seconds; settled observation: 257.344 seconds. The declared 300-second small-coding target passed for this task.
- Five local calls and ten Sol6.1 calls: six lead-planning calls, two reviewer calls and two final-delivery calls. Reported summed call latency 215.939 seconds is not wall time because some work overlaps.
- Native local counters: 3397 generated tokens in 48.216 seconds, approximately 70.454 tokens/second; 15271 new prompt tokens in 18.533 seconds. Four of five calls report cache reuse, totaling 35954 tokens. No causal speedup or aggregate concurrent-throughput claim follows.
- Actual runtime: Qwen 3.8-27B Q4_K_M, stock-next llama, MTP 3, two 32768-token sequences, reasoning on/budget 1024/medium, four CPU threads and the3090. The worker used one sequence for this task; this is not a two-worker scaling test.
- Cold managed plan 227.382 seconds and load 223.223 seconds are separate, approximately 7.5 minutes combined. They are not hidden in the warm task result.
- Portable Codex reported 0.153.2; the actual Sol calls prove this profile worked here, not that startup updating or every CLI model was requalified.

## Completion-page qualification

The new C1211 saved policy `completion_tool_page:1` is present on the actual final workflow notification. Both completion requests contain only `application_orchestrators_read`, `tool_catalog_page` and `tool_schema`: 9651 canonical JSON bytes of tools. Their full canonical requests are 44824 and 60748 bytes and match the recorded prepared-request hashes. The lead made one evidence read and then delivered its answer. This demonstrates live adoption; it is not a matched before/after speed measurement. Discovery remained available, and permissions/catalog definitions were not changed in this task.

## Setup mistakes and cleanup

The first materialization stopped at the 64-copy limit before any model call. The operator retained the exact files/test history of completed C1184, used normal completion/archive/release/remove services, then resumed the original newly captured checkpoint. The retained 11724 bytes of removed copy/test-log state had already been recorded; its checkpoint and sealed historical evidence remain. Earlier setup attempts stopped on a correct full-graph 403, an observer-helper argument collision and an invalid active-to-archived transition. These were operator preparation errors, not harness defects or model-led recovery. A metadata-only preparation NameError and a later read-only diagnostic key error also had no product effect. Original attempts and corrected records are preserved.

Normal UI shutdown stopped the source app and managed Qwen; the browser controller closed cleanly. Resource workloads/processes/activities/provider reservations are all zero, no owned process survivor was found, and resource configuration is unchanged. No global WSL stop, unrelated workload cleanup, build, install or activation occurred. All 43 source pins match. The incremental export proves22079old events across 1287 streams unchanged, plus 189 new events and 52 verified artifact blobs. C1211's wording correction about ten repeated tests is additive in this packet, without changing its sealed report.

The source-development dependency composition is explicitly disclosed; this is not an installed-image/native packaging test. Broad research accuracy, model-selected sizing, useful learned-skill benefit and cross-platform behavior remain qualified limits. This task is complete and must not be rerun merely to improve a score.

## Evidence and operation closeout

`artifacts/maintenance/harness-headroom-utility-ui-20261015/qualification.json`, `self-audit.json`, `completion-page-observation.json`, `test-receipts.json`, `actual-outputs.json`, `delivered/`, screenshots, native counters, shutdown receipts and the incremental export support this report. The manifest seals the packet.

See `2026-10-15-HARNESS-FOCUSED-OPERATION-CLOSEOUT.md` for the whole bounded operation's dispositions and honest remaining work.
