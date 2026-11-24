# C1128: one-prompt local timing helper, repair, review and delivery

The broader harness bottleneck operation remains active. This qualification completed through one visible browser controlled by AR's BrowserControlRuntime, with no operator follow-up or manual retry. It used source development composition, not a rebuilt or installed app.

## Result

Grok planned and dispatched; Qwen3.8-27B on the unchanged stock four-slot/16K profile implemented the helper. The first saved test failed because `math` was not imported. Qwen corrected the code but did not obtain a new passing receipt in that round. Grok correctly rejected the unmatched old test. AR automatically started a repair round; a fresh test passed all five frozen cases, Grok approved, and the completion reply arrived without another user message. Only the permitted `timing_report.py` changed. README, test and saved input hashes are unchanged.

Final helper SHA-256: `a2d19a812df28c3dddbd16f44ec3308333c37fcaddf2826e06d1be8cf774549a`. A usable copy with its frozen inputs/tests is in `artifacts/maintenance/harness-prefix-local-20261014/delivered/`. These files are the model's output, not a new production AR module. No completed test was rerun by Codex for qualification.

The reported nine-call input totals match the saved passing test: 81,799 evaluated prompt tokens, 2,394 generated tokens, zero cached prefix tokens, 91.324596 seconds prefill and 99.070218 seconds decode. These are historical C1123 observations used as input, not new measurements of this run. The final explanation correctly distinguishes phase rates and attributes about 48%/52% of their engine time to prefill/decode. The reviewer checked code, unchanged inputs, exact test manifest and the numeric report.

## New runtime observation

- New task: 24 local calls, 16 Grok calls, 975.298 seconds from Send to the saved final answer. Startup is separate: 229.66 seconds plan verification and 246.95 seconds load.
- Local engine counters: 50,177 cached prefix tokens; cache reuse reported on 18/24 calls. Evaluated prompt tokens 156,987; generated tokens 4,265. Prefill 182.365 seconds; decode 178.483 seconds; adapter total 361.705 seconds. Aggregate decode is 23.896 tokens/sec, not output divided by entire task wall time.
- This demonstrates reuse in the new composition on this engine/model. It is not a causal before/after speedup benchmark: C1123 was a different task and had zero observed cache reuse. Changing schemas and history can still invalidate prefixes.
- Actual served template: build `b11429-d81235049`, template SHA-256 `c3cf9e34abf4f9e36c2d72165aa9c132d3e2a725b6c2586aaa3a8af9d7a81041`. Two synthetic `/apply-template` requests performed no inference and preserved the earlier assistant reasoning/tool exchange when status was appended. This template defaults `preserve_thinking` to true. Other templates/settings remain unqualified.

## Limits and self-audit

The task completed, but it is still inefficient. Planning consumed nearly the lead's five-minute turn. Qwen repeatedly requested the same successful test run in the repair round; AR returned saved receipts rather than executing more tests. There were two actual test runs, three writes and two workflow rounds. Repeated reads/replays and the long final Grok response remain concrete economy targets. No 10/10 or competitor superiority claim follows from this run.

My original 900-second observer expired while the already-accepted workflow was delivering. A separate passive observer collected that existing reply; it sent no prompt, grant, run, retry or model request. The timeout is retained. My analysis helper initially used a nonexistent result key (`model_id`), then was corrected to `observed_model`; no app/model/test action was repeated because of it.

The four recorded launch-source files stayed exact throughout this live run, and the served UI app hash matches C1126. Later edit-evidence production work began only after source shutdown. The two screenshots were visually inspected: work feedback and the saved terminal reply were present. The browser and source app shut down cleanly; no owned model process, broker lease/activity/process/quota reservation remains, and resource configuration is unchanged. Omni was untouched.

The delta export verifies all 14,271 old events in 859 streams as exact prefixes, all new event hash chains, and 217 referenced artifacts. No full historical body re-export was needed.

## Audit and next work

C169 was wholly read and acknowledged as FULL239. Its C1127 source qualification and test-cohort caveat are recorded here; `C1127-final-identity-supplement.json` identifies final source/test authorities without rewriting C1127 or repeating tests. All nine ratings remain unchanged.

Continue with bounded, permission-scoped intermediate edit locators; then address planning/schema repetition and small-context repetition using these saved observations. Useful learned-skill benefit still needs a distinct held-out check. No app build is needed.
