# C1184: bounded-reasoning local worker completes a reviewed UI task

One UI request produced a correct free-time interval utility, one passing 15-test run, independent Sol 6.1 approval, and an accurate 107-word delivered answer. There were no follow-up prompts, manual repairs, failed calls or retries. The final answer arrived in 311.237 seconds. This is a successful bounded task, not universal 10/10 reliability or a controlled reasoning-on/off comparison. Production source and scoped ratings are unchanged.

## Actual configuration and result

- Stock llama.cpp, dense Qwen3.8-27B Q4_K_M, one 3090, four configured 16K slots. Only one worker was exercised.
- Runtime PID/start identity captured before Send: `--reasoning on --reasoning-budget 1024 --parallel 4 --ctx-size 65536 --port 18536`. All four actual local request bodies were captured and contain no reasoning/template override. This is stronger than merely recording intended settings, but it does not expose hidden reasoning text.
- Sol 6.1 medium led and reviewed through the portable Codex CLI. Ten CLI and four local model calls completed. No Grok/Astra/hosted API call, app build or installed activation.
- One permitted write and one exact supplied command, out of four writes/two test attempts granted. README and the 15 tests remained unchanged. The saved test receipt matches the review's current-copy manifest.
- Only `time_windows.py` changed: 2,929 bytes, SHA-256 `3a718502dab5a9d40b7c9bc7432616f8b90f82dc1b15628a90d6e8bd59e63f74`.
- The local worker read all three files, wrote once, ran tests once and handed back its result. The independent reviewer read current and original files, changes and the exact receipt. The lead delivered the result automatically, with a completed task list and honest limits.

## Quality verification

Manual inspection supports the README contract: reject Boolean/invalid integer endpoints and malformed intervals, validate even out-of-horizon entries, merge touching intervals without mutation or aliasing, clip correctly, and return maximal free windows meeting the threshold. CLI keys, UTF-8 errors, input preservation and script entry are covered by source inspection and the supplied tests.

The frozen independent oracle contained 387 small discrete occupancy cases before Send and was outside the selected copy. It ran once after manual inspection of the delivered module: all cases passed, including input nonmutation. These are root-only semantic checks, not 387 additional AR test receipts or an exhaustive benchmark. The 15 AR checks took 0.050 seconds; the independent oracle took approximately 0.005 seconds. No passing test was rerun.

The reviewer approval is justified for this task. Its exact output and the lead's accurate final are preserved in actual-outputs.json/final-answer.md. Correct approval of one implementation does not establish sensitivity to deliberately flawed work.

## Time and resource attribution

Four local calls used 32,665 prompt tokens and 3,846 generated tokens. Engine totals: 32.955 seconds prefill and 108.371 seconds decode, about 991.2 prefill and 35.49 decode tokens/second. All four reported zero cached tokens; this alone does not identify a caching defect. Calls took 11.740, 63.428, 18.517 and 47.782 seconds. The last call returned a 901-byte worker report; saved telemetry does not separate its hidden reasoning from visible-answer tokens.

Send-to-final was 311.237 seconds, missing the unchanged 300-second practical warm target by 11.237 seconds. Settled UI observation was 340.428 seconds; the extra observation time is not model work. stage-timings.json partitions actual event boundaries rather than adding overlapping stages. Model-call durations sum to 278.326 seconds.

Separate cold setup: plan 244.111 seconds, load 221.981 seconds, readiness 0.183 seconds. No cold-start optimization or repeated load experiment was attempted. Preflight had 53.03 GiB Windows free/50.22 GiB Linux available; 3090 idle beforehand. The 3060 desktop was untouched.

## Integrity, cleanup and limits

All 14 prepared requests match captured canonical requests, and all four local wire identities match. All 39 source pins stayed unchanged. The incremental export preserves 20,100 earlier events across 1,162 streams and verifies 177 new events/62 referenced artifacts, with no unresolved references. Normal UI shutdown stopped the owned model, source app and Windows resource counter; the single browser closed cleanly. Broker activities, processes and reservations are zero. No global WSL shutdown or Omni changes.

The final screenshot was inspected: Turn complete, accurate usage/limits, one write/test and reset execution mode. A private helper used a wrong Models label during cold load, failed before any action, then used Open Models; this is not an AR failure or task rescue. The source copy and receipts remain available for inspection.

Operator assistance was explicit: fixture/README/tests, desired local worker and Sol reviewer, exact bounded grant, reasoning profile, and a short final-answer limit. AR selected its task plan and drove it after one Send. This differs from C1180 in task, reviewer and reasoning setting, so no causal uplift is claimed. No model-specific prompt workaround or new universal default was introduced.

Next: inspect these saved planning/worker requests for material avoidable overhead before any new live task. Do not repeat this green utility or raise ratings by weakening quality/speed gates. Remaining gaps include broader adverse review/recovery behavior, lower-cost planning, useful learned procedures and installed/cross-platform qualification.
