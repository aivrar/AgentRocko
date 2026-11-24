# C1141: local throughput and autonomous repair qualification

The one-prompt coding workflow reached independent approval and automatic delivery after a genuine rejection and repair. Three writes and three authorized test runs occurred; the last run passed all11 frozen checks. No operator follow-up, repair, new grant or hidden retry occurred. **Root self-review then found an uncovered temporary-file collision in the accepted generated utility.** This is a qualification of the autonomous loop, not an unrestricted quality pass or10/10 result.

Evidence: `artifacts/maintenance/harness-window-qualification-20261014/manifest.json`. The original five fixture files and prompt match C1137/C1132. Twenty source pins remained exact through normal cleanup. This was the source app in isolated state through one visible AR-controlled Edge, not an installed/native release test. The helper's explicit development startup composition remains recorded.

## Throughput and setup

Fresh unchanged AR admission passed after the later48.8GB host-headroom observation. This does not revise C1138's earlier legitimate RAM refusal. The single3090 configuration retained20GiB RAM/22GiB VRAM reservations, stock Qwen3.8 dense27B Q4_K_M, four16K request slots, q8 cache, reasoning off, no speculation. The3060 retained desktop use; no unrelated workload was evicted.

One short UI JSON0..127 request returned the exact128 integers. Measured decode35.9404 tokens/s, prefill924.5005 tokens/s, adapter15.4881s, Send-to-saved-answer22.2484s. The earlier dualGPU calibration decoded23.7891 tokens/s. Source/host differ, so this is an observed comparison, not a controlled causal speedup or broad four-slot throughput proof. GPU snapshots are not peak measurements.

Cold plan282.5763s and load237.1327s are separate from inference. They do not identify individual hash, transfer, cache or startup costs. No reservations, host settings or cache controls were relaxed. The sample's raw `model_calls:0` field is an unused pre-call initializer; the exact transcript/log join proves one call and is the authoritative count.

## Coding and review

- Sol6.1 low selected Qwen for implementation and Grok low for independent review. It chose a700s workflow deadline, one repair round,6500 worker/4500 reviewer reply ceilings, and called Run through the normal route.
- Qwen's first two edits/tests still rejected valid CLI arguments because it compared list slices with tuples. Its last permitted turn returned an explicit incomplete answer, not fake executable markup. It incorrectly said all three test attempts were exhausted; the actual active grant showed2/3 used. That model claim neither consumed nor revoked the remaining attempt.
- Grok rejected the parsing defect and direct destination truncation on write failure, citing exact current-source receipts.
- The existing automatic repair reused the remaining grant. Qwen made one repair write and one test run;11 checks passed. Grok approved that exact worker output/source, and Sol delivered the completion. The original workflow itself was accepted; no linked rescue workflow or user follow-up was needed.
- Only `timing_report.py` changed in the owned copy. The four other fixture files and `summarize()` AST remained unchanged. No source-workspace promotion happened.

Final helper:4258 bytes, SHA-256 `ec496b51af18d07e7c80ad1ce84f138841df83f865f55411b4e665394010ac5b`.
Passing run `c1141-export-qwen-run3`: record `9de7bd1e7c14856f3fd29593bdc92620ecc9f9f9324c7a42213621fea4506292`, manifest `642bdb0d6125167e6732836880c121758989420e2d1966868b2d60f614b24923`, full391-byte log `2412f4349da9697539080dec6b133f9478a3437c39b613d5e69e714a07050d04`. The native containment receipt is retained separately. Repeated receipt reads are not extra test executions.

## Context and efficiency boundaries

The saved API policies include recent-result4 and final-answer1 at context32. The first worker reached turn12 and returned an incomplete answer; the repair completed in four calls. Workflow context12 ran a real repair, exercising the C1136 path. These facts do not establish that every proposed C1139 source window fit or caused completion. The archive lookup explicitly used `view:exchange`; it is not uptake of C1133's file-content view. No request ceiling or turn cap was raised by the fixes.

Send-to-Run64.6321s; workflow Run-to-finish603.2020s; finish-to-saved-final35.5940s; total703.4281s. This misses the small-task efficiency target and is longer than C1137's672.2065s. The outcomes, plans and source/hardware differ; no end-to-end causal improvement claim.

Thirty mediated calls:8 Sol (92.1158s,217813 reported tokens),16 local (240.5120s,150347 tokens),6 Grok (282.0792s,191106 tokens). The separate calibration is not in those totals. Local decode35.1700 tokens/s across4481 generated tokens; prefill966.8513 tokens/s,11/16 calls with positive prefix-cache observations. Summed model latency is not wall time. Initial review alone consumed228.28s across three calls; repair review53.80s. Neither all review time nor all rereads are disposable waste.

## New root finding: accepted code can consume a neighboring file

The repair writes to the fixed path `OUTPUT.tmp` using mode `w`, then renames it to OUTPUT. In two fresh disposable-folder probes, the delivered helper successfully writes its report but removes (1) its own valid input when that input is named `report.json.tmp`, or (2) an unrelated pre-existing sibling with that name. Both returned0. The original acceptance, fixtures, owned copy and saved history were untouched. Reproduction: `root-temp-collision-reproduction.json`.

The11 checks do not cover that case. Grok's final approval missed it; its claim that the failure-safety finding is covered by that passing run is too broad. The final chat accurately describes the fixed-name temporary-write implementation but does not disclose this new risk. A correction needs exclusively created unique temporary storage and cleanup of only its own file on failure. Do not quietly modify the accepted artifact or relabel root tests as AR's tests. Next: a bounded saved-work correction with frozen collision/cleanup checks and explicit operator-supplied finding, without repeating the whole local implementation or cold-load experiment.

## Integrity and cleanup

All15528 earlier events across918 streams are exact prefixes;337 new events and163 referenced artifacts verify. Normal UI shutdown and browser quit finished; source listener closed, exact owned model/source processes absent, all four broker active counts zero, resource configuration unchanged. No global WSL shutdown or Omni change.

C176 full report/mail were whole-read, acknowledged and archived; FULL246 matched. It found no material source defect in C1139/C1140, and corroborated the separate capacity-label issue. Root test scratch is identified in its reproduction, not a running resource leak. Ratings remain bounded engineering judgments; no blanket increase or useful-learning claim follows from this run.
