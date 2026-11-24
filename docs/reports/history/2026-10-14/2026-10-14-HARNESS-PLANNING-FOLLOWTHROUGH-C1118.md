# C1118: natural calendar task after conditional preview guidance

The same natural request completed through local Qwen implementation, autonomous repair, independent Grok approval and normal final delivery. No operator follow-up or implementation edit was made after Send. **Overall answer quality still fails:** the worker says the union of `(0,100), (50,200), (300,400)` is 250 seconds; it is 300. Grok approved that exact output and the lead repeated it. Keep the accepted workflow and incorrect answer together.

Packet: `artifacts/maintenance/harness-planning-followthrough-20261014/`. This is source-app/UI evidence, not an installed/native build qualification.

## Same-task comparison

The fixture bytes, natural prompt, six-write/three-test grant, exact test command, local four-slot/16K Qwen profile and Grok-low lead/reviewer configuration match C1115. Fresh owner/copy/workflow IDs and policy 2.90/discovery 67 were used. C1116 grant-display source was loaded; C1119 production edits were held until the run ended. No task-specific tool names, workflow graph, usage answers or reply budget were added to the user prompt.

| Measured boundary | C1115 | C1118 |
|---|---:|---:|
| Send-start to Run | 195.789 s | 142.039 s |
| Run to accepted | 224.205 s | 272.960 s |
| Accepted to saved final answer | 24.185 s | 31.953 s |
| Total to saved final answer | 444.178 s | 446.951 s |
| Completed exchanges | 20 | 23 |
| Reported total tokens | 656,852 | 599,160 |

The lead used direct creation without a preview and reached Run with seven lead exchanges in total (including its later progress answer). Local work needed ten calls, independent review three, and delivery three. Planning was shorter on this observation; total completion was not faster. Provider/cache variation and the extra repair prevent an isolated causal speed claim. Both runs miss 300 seconds.

The earlier progress message's approximately 472 seconds is the observer's terminal sampling boundary, **not** Send-to-saved-answer latency. Canonical journal timestamps give 446.951 seconds. Summed model latency is 394.323 seconds; it is not an exclusive wall-clock decomposition.

## Actual work and quality

Owner `c1118-calendar-lead`, copy `c1118-calendar-copy`, workflow `wf-c1118-busy-periods`, operation `workflow-e1c40d23f172a79e5d5cf526b2af7d10-r0`.

- Only `busy_periods.py` changed, ending at SHA-256 `1a1b208c53f576f306b9468e4012d0c2fd3ef65d9185bab2e065e230f20153d3` (1,797 bytes). README and tests remain exact.
- First test: five IndexErrors because the accumulator was read before initialization. Second test: three failures because an unsorted first interval seeded the merge. Third test: all seven frozen methods pass. The worker's prose compresses these distinct bugs into a sorting explanation; preserve the actual logs.
- Three writes and all three test attempts were used. No test or edit follows the passing receipt, `26f58a0c61601b67c7169b7a5f22c6ca65b3d8d0764a27e4172a574496f9d679`. No grant reset, fourth test or manual repair occurred.
- Worker output `d9df4bcb1029a083f4c4e10d30fc89113c22faf9e7cf5bcc2ae23bc50428b8a6` contains the wrong example. Review artifact `dadb0ed6f1ef3003d4af1c43c92d305d0d78147cff64b92c20ae3d7fdbe8c191` approves that identity without a blocker. The final parent copies 250.
- The merge example is correct. Source inspection agrees with the frozen specification and saved seven-test result. Passing code/tests do not validate untested prose examples.

All 32 tool transports succeeded; two test subprocesses failed. These are separate counts. There is no earned useful skill or quality-rating increase.

## UI, setup and cleanup

The confirmed grant became visible, but its early status remained `Waiting for message` while the model was already running. Grant confirmation precedes saving the input, explaining the stale early projection. C1119 addresses it with one refresh at first trusted model activity. Two attempted operator panel-expansion clicks matched no element (first encoding, then an outdated label); neither changed the app, grant or prompt. The final panel showed active, 3/6 writes and 3/3 tests. The saved screenshot is scrolled to earlier progress; the saved transcript and final DOM snapshot contain the full final answer. Do not claim the screenshot displays that answer body or that Revoke was clicked live.

Setup mistakes and failures remain in the packet: a newline assumption refused before mutation; starting baseline export alongside source database initialization caused a lock refusal; the initial browser listener expired before source readiness. The baseline completed, source startup was retried sequentially using a fresh guarded receipt, and one visible browser was opened. No model call preceded successful setup. Cold load planning (229.16 s) and loading (223.76 s) are separate from the warm task clock.

The app was shut down through the visible UI after completion. Owned browser cleanup is clean. The managed llama process/source port are gone, all four active resource counters are zero, and the source resource configuration hash is unchanged. No global WSL shutdown or Omni stop occurred. Export ran only after source shutdown: 232 new events, 101 exact artifact bodies, 13,669 earlier events across 824 streams preserved byte-for-byte with valid chains.

## Next bounded work

Finish C1119's display settlement fix, then strengthen review of the exact supplied examples and exception claims. Use retained outputs as negative evidence; do not rewrite correct implementation or rerun this whole task merely to obtain a green answer. General answer quality, efficiency, best profile/concurrency and useful held-out learning remain open.
