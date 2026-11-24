# C1137: one-prompt local implementation with autonomous handoff recovery

The fresh UI request completed without an operator follow-up: Qwen implemented the output-file option, repaired a missing import after a real test failure, and passed all eleven frozen checks. Its last response was unexecuted tool markup. AR refused to accept that as completion, preserved the source and tests, and delivered the blocked result to the lead. Sol 6.1 independently inspected the saved work and started a linked read-only handoff/review workflow. Qwen produced the handoff, Grok approved the exact work, and the final answer appeared automatically in the visible UI.

This is a narrow autonomous recovery success, not a clean first-workflow success or a general 10/10 claim. Original `c1137-export-workflow` remains blocked; linked `c1137-export-handoff` is accepted. Both notifications are delivered. No source code changed during this qualification, no app build ran, and no extra grant was issued.

## Evidence and exact result

- One natural user message, zero operator repair prompts or implementation changes. The operator selected the model roles, owned copy, six writes/three test attempts and frozen acceptance fixtures. This setup assistance is explicit.
- Only `timing_report.py` changed: SHA-256 `00350ef4034b3a08da3e93883a65d3410200b5545e00fb92c15932b4f9b99438`, 4,277 bytes. README, both test files and saved data retain their frozen hashes.
- Two writes and two actual tests: the first test exposed the missing `Path` import (five failures); the second passed all eleven cases. Later test-result reads are not extra executions. Handoff and review made no edits and ran no commands.
- Passing run `run-export-2`, record `a31b1414508512e9d334bc22f2904d350f32a4aaca368047b35b55af28cea3ee`, current-copy manifest `7f1da6afe4d2b13d1e3751e7fd661c884afb47ee924be7598ee8db64590aa7d3`, output hash `146f8bbef58a5563e0358152a66f7894491b6dad71017760688a8e196f8a412c`.
- Qwen handoff `857eab2bd345cbe887485da1df73f85c7f5e6ecdfbb6d99ba08672b51735f646`; Grok verdict `185c5fea2f4f75c274f182bab72feb12d52b4911958feb8622aa8a6d315fb2f3` cites that exact handoff.
- I read the implementation, frozen checks, handoff, review and final reply. The command examples and bad-input protection are supported. The helper does not promise atomic write-failure protection. Grok's broad phrase about OSError checks preceding opening is imprecise: write errors are caught after opening. This does not invalidate the tested bad-input behavior, and the final user answer makes no atomic-write claim.
- All fifteen launch source identities stayed exact. The export preserves 15,179 previous events in 899 streams byte-for-byte; 332 new events and 166 referenced artifacts verify with no unresolved references.

## Context and remaining waste

New runs used context 32, fresh-result reply policy 3 and workflow context 12. All sixteen latest result bodies across eleven saved projections were retained whole. The final worker projection still contained the correct passing-test observation, full short log and source-manifest hash. Thus this run does not support blaming the rereads on missing fresh files or a lost passing receipt.

After the passing test, Qwen spent five calls/seven read tools (66.251 seconds) rereading files. Its twelfth and final allowed call emitted a closed textual file-read request; the tools were correctly unavailable on the final answer turn. The C1131 guard caught it. No new retry is justified merely to bypass that boundary: the existing lead-owned continuation recovered properly.

The linked workflow used 3,000 worker reply tokens versus 6,000 for implementation, as chosen by the lead. It was a fresh linked workflow, not a scoped blocking-findings repair round; C1136's particular repair framing remains source-tested, not live-qualified here. The decoded archive reader was never used, so C1133's live benefit remains unproved. Whole-batch retention was exercised; the partial-batch fallback has saved replay/test evidence but this run does not isolate it.

## Timing

| Stage | Observed time |
|---|---:|
| Send to initial Run | 93.093 s |
| Initial workflow, ending blocked | 232.957 s |
| Initial finish to linked Run | 86.908 s |
| Linked handoff/review workflow | 235.363 s |
| Linked finish to saved final | 23.885 s |
| Send to saved final | **672.206 s** |

35 completed model calls reported 711,380 tokens: 16 Sol, 16 Qwen, 3 Grok. Summed model-call latency is 601.323 s. Local calls account for 279.033 s, with 140.293 s prompt evaluation and 138.096 s generation; actual decode is 24.273 tokens/s and prompt evaluation 868.648 tokens/s. Nine of sixteen local calls reused some prefix (26,661 cached tokens). CLI latency is not an isolated reasoning-time measure.

Cold preparation/load precedes Send and is separate. Same task/fixture/profile as C1132 does not make a controlled speed experiment: source, plan wording, task limits, edits, local outputs, review and recovery paths differ. C1132 failed in 740.008 s; C1137 succeeded in 672.206 s, but no causal speedup percentage is claimed. The five-minute efficiency goal is still missed.

## Cleanup, custody and next work

The final screenshot was inspected: completed reply and used permission counts are visible. Shutdown used AR's normal UI. The one browser session closed cleanly; source port, source process and managed llama process are absent, all four broker active/reservation counts are zero, and the resource configuration is unchanged. No global WSL stop or Omni mutation.

C172/C173 full reports and the progress letters were read, hashed and archived. Source remains pinned through this result; only analysis helpers were adapted for the lead-created second workflow, with originals retained. Scripts observed existing work and did not issue model follow-ups. One broad file search was stopped; it affected no application state.

Next: assess the remaining post-test reread/closure cost from these exact saved turns before another model run; use the shadow review and keep existing successful implementation untouched. Then continue the broader planning/learning priorities without changing grants or adding a retry ladder. Ratings remain unchanged pending broader earned evidence; this outcome strengthens the specific autonomous saved-work recovery claim.

Packet: `artifacts/maintenance/harness-repair-qualified-20261014/manifest.json`.
