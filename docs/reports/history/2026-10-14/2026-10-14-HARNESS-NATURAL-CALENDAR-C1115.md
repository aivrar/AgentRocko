# C1115 — local calendar implementation, accepted with an answer-quality miss

One fresh UI request produced a working implementation, an autonomous repair, seven passing frozen tests, independent Grok approval and normal completion delivery. No follow-up prompt or operator code edit occurred after Send. This is a coding-completion pass, **not an overall answer-quality or speed pass**.

The local Qwen worker wrote an incorrect usage result (`260` instead of `160`) into its final prose. Grok approved the exact output without catching it, and the lead repeated it. The implementation itself computes the correct interval union. No historical acceptance, output or test receipt has been rewritten.

## Setup and scope

- Owner `c1115-calendar-lead`, copy `c1115-calendar-copy`, workflow `c1115-busy-periods-1`.
- Natural request: finish the calendar busy-period helpers, use local Qwen, run supplied checks, obtain independent Grok review, fix issues and give usage examples. The prompt supplied no tool names, graph, agent IDs or reply reserve.
- Operator prepared the isolated three-file fixture, routes and a UI grant of six writes/three tests for one implementation file and one exact unittest command. Seven test methods, README and acceptance criteria were frozen before any model call.
- Grok low was the lead and requested independent reviewer. Dense local Qwen used the existing four-slot/16K-per-slot profile, reasoning off. This task needed one worker. It neither demonstrates four-way useful work nor changes prior concurrency qualifications.
- Source remained policy 2.89/discovery 66 during the trial. C1116 and C1117 came afterward. A different task/profile is not a matched comparison with C1111/C1114.

Several operator setup mistakes were refused before inference: mismatched fixed reviewer resource identity, a reused guarded launch filename, and a fixed Grok/Grok pair that violated independent fixed routes. Setup returned to the working Grok/Sol fixed pair, with per-agent Grok reviewing Qwen. A display-name readiness check was wrong because the UI lists capsule IDs. A later interruption expired the browser controller. The resumed controller reused the existing owner and sent the task once. Saved failures, corrected profiles and before/after criteria are retained. The interruption is not execution time.

Cold setup took 221.41 seconds for load-plan and 227.46 seconds for load; this is separate from warm task time. No app build, installed-app activation or unrelated model shutdown occurred.

## Exact result

Qwen's first implementation omitted the initial empty-merge guard; its first test run failed. It read the failure and corrected the guard, then the exact granted command passed all seven frozen tests. The worker used two writes and two test attempts. The reviewer read current source and the matching passing test record, and approved in the first workflow round. README/tests are byte-identical.

- Implementation `busy_periods.py`: `4f4360d68a4979b3b5d8ff24b55fff0b81c88fdcfd75f2b32f09d92af7b634c7`.
- Passing run `busy-periods-impl-2`, record `36725c240a8a440c7735d14939a9f3ee12cd7a321deabcf7de669c21f6bd0a40`.
- Worker output `1554913cf53823d33cfae45065ea4113ef1287e077dc2760eb0d2cf1f07d63ae`.
- Review `b71fd87df26c54597f34d5063698f8f2f1abf44bb84bf82e01dcaced6c1e4892`, approving that exact worker output.

The worker's example claims `total_busy_seconds([(0,100),(50,150),(200,210)]) == 260` while also writing “150 + 10.” Correct arithmetic is **160**. Its validation prose also describes the wrong-length shape case as TypeError although the implementation and reviewer correctly identify ValueError. Passing tests do not validate every prose claim. This is a concrete independent-review weakness, not a reason to modify the correct implementation or manufacture another green test run.

## Cost and UI

| Boundary | Seconds |
|---|---:|
| Send to Run | 195.789 |
| Run to accepted | 224.205 |
| Accepted to saved final answer | 24.185 |
| Warm total | **444.178** |

Twenty completed exchanges reported 656,852 total tokens; summed model latency was 406.180 seconds. These provider totals and summed latency are not exclusive wall-clock accounting. All 32 mediated calls succeeded at the transport level; one test subprocess failed. The original 300-second target failed.

The one visible Edge session recorded the final transcript and UI projection. The terminal screenshot retains the scrolled earlier progress paragraph; it is not evidence of the complete final answer, which is preserved in the transcript. The permission panel stayed stale during work until an operator read-only refresh; this was not task steering and led to C1116.

## Preservation and audit

Compact export verifies 217 new events, 87 artifact bodies, and exact preservation of 13,452 prior events across 812 streams. Owned app/model/browser shutdown is clean, all source broker reservations are zero, base resource configuration is unchanged. No global WSL shutdown or Omni mutation.

C165's complete shadow report/reply and source addendum were read and acknowledged; mailbox replies were archived unchanged. It confirms C1112 and the prior qualified results. Correction to the sealed C1114 prose: the returned cursor succeeded. The third failed call was unauthorized earlier-owner workflow listing, alongside the wrong operation ID and preview-before-children errors. Strict pre-Run C1114 used seven exchanges/335.795 summed seconds/379,850 reported tokens; eight exchanges refers to the whole lead stream including later progress prose. The sealed C1114 report remains unchanged.

Evidence: `artifacts/maintenance/harness-compact-natural-task-20261014/manifest.json`. Ratings stay unchanged; useful learning remains inactive. Next is the narrow versioned preview-guidance correction, not another unbounded model retry or a claim of universal 10/10.
