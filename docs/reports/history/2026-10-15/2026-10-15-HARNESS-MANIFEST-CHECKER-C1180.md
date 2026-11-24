# C1180: local implementation, automatic delivery, and an explicit quality correction

The fresh source-UI task completed from one Send: Sol 6.1 planned and started the task list, local Qwen implemented the portable manifest checker and ran its supplied checks, Grok independently reviewed the saved code, and Sol automatically delivered a 121-word result. It used one write and one test run, without a follow-up or approval click. **This was not a clean first-attempt quality pass:** the implementation and review missed a trailing-newline validation boundary. One explicitly assisted UI correction subsequently fixed it and completed its own test/review/delivery sequence.

Evidence: `artifacts/maintenance/harness-manifest-checker-ui-20261015/manifest.json`. No application source changed during this qualification. This is the final C1179 source, not a packaged or installed build.

## What the task proved

The operator supplied a README, one unimplemented Python module and thirteen frozen tests; selected Sol 6.1 medium as lead; requested local Qwen implementation and independent Grok review; and granted four writes/two exact test runs. The prompt contained no graph, tool IDs or implementation. The lead chose its graph and execution budgets. The visible UI showed the initial task and automatic final delivery; screenshots were inspected rather than repeatedly collected.

Qwen read all three files, wrote `manifest_checker.py`, ran the exact authorized `python -m unittest discover -s artifacts/maintenance/harness-manifest-checker-ui-20261015/fixture` with a 20-second timeout, and returned its result. All thirteen tests passed in 0.044 seconds. Grok read the current copy, original source and saved receipt, then approved. Only the implementation changed; README and tests stayed byte-identical. The current source-manifest observation matched the test receipt, independently of the file hash.

Initial implementation: 4,251 bytes, SHA-256 `4b250d86736380dd844b554b6fcdb06a44fdae70188af05740c41f8f00bab478`. Its hashing uses 1 MiB binary chunks; path and record validation, file status reporting, CLI exit codes and static symlink refusal are present. Concurrent filesystem swaps, unusual filesystem/platform behavior and exhaustive correctness are not qualified.

Both local worker runs saved `fit_leading_tool_schema=3`, exercising C1179's new policy. All nine actual local HTTP envelopes fit the existing conservative 16K bounds. No schema lookup, context exhaustion, transport failure, unauthorized write, hidden retry or limit increase occurred. The local runtime was configured with reasoning off, as in the preceding worker qualification; this is not a matched comparison against reasoning on.

## Missed boundary and correction

The initial code used `re.match` with `^[0-9a-f]{64}$`. Python's dollar anchor accepts a position before a final newline, so a 65-character digest was treated as a changed file instead of malformed input. The thirteen supplied tests omitted that boundary. Grok explicitly approved the validation and missed it. Root saved a static concern before final delivery and then reproduced the defect on the exact preserved module. The shadow auditor independently reached the same conclusion without executing the module.

One new UI message identified the defect and requested Qwen correction, the same supplied checks, and independent Grok review. A **new bounded grant**, two writes/one test, was explicitly selected; this was not automatic renewal or reuse of the old grant. No operator edited the code or frozen tests. The already-loaded model was reused.

Qwen made exactly one localized change: `$` to `\Z`. Corrected implementation: 4,252 bytes, SHA-256 `9ca4622bd337e7218ca3868ac9706b8c876a89d95e70f07d3676ab4b5836f8d5`. The supplied thirteen checks passed once on these bytes in 0.031 seconds. Grok approved the actual corrected source and its matching new receipt. Sol automatically delivered a factual 127-word final, explicitly saying the frozen suite does not test the newline boundary. Root then ran the same independent two-case probe: an exact digest succeeds and a digest plus newline now raises ValueError. These probes are separate evidence, not extra workspace test receipts.

The first workflow, result, grant counters and tests remain historical and unchanged. The only difference in its later read response is the fresh observation timestamp. The correction is separately linked and accepted. It is assisted quality recovery, not autonomous discovery of the defect. No learned skill was published.

## Time and remaining costs

| Scope | Initial task | Explicit correction |
|---|---:|---:|
| Send to final reply | 352.273 s | 237.331 s |
| Observed model exchanges | 16 | 13 |
| Sol / local Qwen / Grok exchanges | 8 / 5 / 3 | 6 / 4 / 3 |
| Writes / supplied test runs | 1 / 1 | 1 / 1 |

Cold setup was separate: load-plan 246.524 seconds, load 220.325 seconds, route-status 0.183 seconds. There was no second load for correction. Different task size, existing agents/history and explicit assistance prevent a causal speed comparison.

Initial recorded model latencies sum to 321.894 seconds: 87.204 planning, 99.975 Qwen, 111.997 Grok and 22.719 final delivery. Correction sums to 219.383 seconds. These sums are not an aggregate concurrent-throughput benchmark. Across nine local calls, engine counters show 35.634 generated tokens/second and 1,002.391 prompt tokens/second; only one call reports cache reuse. Prompt processing accounts for 74.627 seconds and generation for 96.285 seconds. Thus CLI coordination/review and prompt reuse remain relevant alongside local generation speed. No model or harness-specific hack was added to force this result.

The initial task still exceeded the 300-second warm target and initially missed a contract edge. Ratings remain unchanged. The next useful step is offline attribution of the saved prompt/cache behavior and avoidable coordination costs, not another unchanged coding trial or a model sweep. Stronger review calibration and representative learned-skill utility remain open; a single regex mistake does not justify another universal prompt rule.

## Integrity and limitations

All 39 application/test source pins matched at launch and clean close. All 19,603 previous events in 1,134 streams remain exact; 330 new events and 126 referenced artifacts verify. Actual HTTP captures are available for local calls. CLI captures are canonical AR requests, **not actual CLI stdin**. Grok's saved identity is `configured-default`, so no precise upstream model version is inferred.

Normal UI shutdown and browser close succeeded. The source port closed, no owned model/app processes remained, active resource/quota counts were zero, the resource configuration stayed unchanged, and the shutdown receipt includes the Windows resource counter. No global WSL shutdown, Omni change, app build, installation or activation occurred.

`qualification-notes.json` discloses evidence-helper corrections and stale descriptive fields inherited in the frozen repair criteria; the actual UI grant, request lineage and counters establish the executed scope. Raw UTF-16 console logs and retained runtime databases are identified, not silently discarded. Shadow progress messages were read whole and archived. This sample qualifies source-UI task execution and explicit repair; it does not qualify universal model reliability, all platforms, installed delivery, causal speed gains or useful learning.
