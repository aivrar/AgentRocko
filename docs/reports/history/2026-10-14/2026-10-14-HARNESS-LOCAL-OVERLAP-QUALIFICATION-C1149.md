# C1149: local concurrency-report task, completed through the source UI

## Result

One normal UI prompt completed a distinct coding task: local Qwen implemented an interval report, ran the nine frozen tests once, and received independent Grok approval. Sol6.1 delivered the saved result automatically. There was one write, one test execution, one workflow round, no follow-up prompt, no additional permission and no operator repair. The task took354.182seconds warm, so the300-second efficiency target remains missed.

The operator supplied a stub, README contract, nine behavioral tests, local-worker/independent-review role requirements, and a finite four-write/three-test grant. The model chose its agents, assignments and workflow. This is autonomous completion within a supplied specification, not autonomous test design, formal multi-step task-list qualification, or a universal model benchmark.

Packet: `artifacts/maintenance/harness-overlap-report-20261014/`.

## Correctness and real execution

Only `concurrency_report.py` changed in owned copy `c1149-overlap-copy`. README and tests remained exact. Delivered helper SHA-256: `047921db66512662e38cd9b4e3fcbc0a687af5a727018a3aba2563437d3f0b16`.

The helper validates records, rejects Boolean timestamps and conflicting replays, deduplicates identical calls, computes exact integer elapsed/busy/summed intervals and half-open peak concurrency, handles zero-duration records, and avoids modifying input. Root inspection found no defect in its O(n log n) sweep. The nine supplied tests passed on the reviewed source; they were not rerun merely for this report. Grok examined current/original files and the exact saved test receipt, then approved worker output `d510e6d10b4f48e8fa4f8a476567bf30086080aa5c73c13b6a030eb0a94e8d1e`.

A separate operator oracle, frozen before Send/model calls, checked22 actual prior provider-call intervals. The delivered helper matched all six metrics. This is additional offline real-input evidence, not a tenth model-owned test, learned-skill reuse or a measure of exclusive GPU occupancy.

## Timing and model behavior

| Stage | Seconds |
|---|---:|
| Send to workflow Run |105.338|
| Worker wall time |121.527|
| Review after worker |105.049|
| Final delivery |19.973|
| Send to saved final answer |354.182|

Small transition intervals account for the difference between summed component rows and total. Seven Sol calls occurred before Run. In all there were10 Sol calls,6 Qwen calls and3 Grok calls; reported tokens totaled474,932. Provider latency sums were114.045s Sol,95.625s Qwen and98.907s Grok. Local engine observations show35.418decode tokens/s,963.564prefill tokens/s,37.369s prefill,58.021s decode and cache reuse on3of6calls. These are this task's measurements; the different task is not a controlled speedup over C1146.

Cold plan and load were separately244.933s and233.877s. No extra calibration generation, model sweep or second load was performed. This report does not attribute those wall times exclusively to disk or GPU work.

## What the recent fixes proved

All six exact caller-side canonical request hashes match prepared receipts; HTTP-encoder envelopes fit the16K limit. These are encoder captures, not packet captures or native CLI wire captures. The worker used saved API reply policy6. It never failed a test, so this does not exercise C1147's failed-test retention branch.

C1148 has live uptake: the first completion request advertises the existing workflow reader, the first completion call uses it directly, and the second call gives the final answer. No completion schema lookup occurred. Saved policy, catalog evidence and calls are joined in `completion-reader-live-proof.json`. No causal time-saved claim is made.

The planning preference was saved correctly, but six schema lookups were still needed. The exact call/catalog join proves all six tools were absent on the particular turn when requested, including tools shown on an earlier turn. This is a material remaining tool-selection issue, not six arbitrary model mistakes. The next investigation is bounded offline reproduction with the complete catalog and current budgets; do not simply enlarge every prompt or weaken scope checks.

## UI, setup and cleanup

`ui/completed-settled.png` shows the correct owner, completed answer and settled Ready state. A preliminary terminal screenshot showed Rocko because the test helper's URL navigation reloaded the app and reset selection; it is not completion proof. Normal sidebar Work/Chat clicks preserved the selected owner. The Work inventory is ID-ordered and the current task can be beyond its first25rows: this remains a discoverability limitation, with no server/UI rewrite in this slice.

The first launch helper stopped before Send because its readiness check searched clipped long option text. The existing owner was present. Selecting and checking the actual option value corrected this test setup, followed by exactly one Send. No app permission was widened and no failed model task was retried. The executed helper and correction evidence are retained.

All22 source pins stayed unchanged. The export preserves16,302 earlier events across958 streams, adds205 events and verifies83 result blobs with no unresolved references. Normal UI shutdown and owned browser cleanup completed. Port10228 closed, no matching source processes remained, and all tracked work/provider/resource counts returned to zero. Resource configuration stayed exact. No distro build, installation, global WSL shutdown or unrelated workload changes occurred.

## Self-audit and limits

The packet contains exact review/test/file bindings, final source inspection, stage attribution, actual local envelope checks, old-event prefix proof, final UI evidence and cleanup. Tests already passing were not rerun. The helper was not promoted into app source. Final answer correctly says it remains in the isolated copy and supplies no invented View/Download link.

Shadow C181 and joined C182 reports were read whole, recorded and their incoming mail archived. C182's elapsed-nanosecond correction is accepted: recorded context phases account for only2.341s across C1146's11 local calls. They do not explain its whole residual dispatch time. Preserve fresh resource guards; do not claim an unmeasured cache or context-processing gain.

Current scoped ratings remain: architecture9, simple execution8.5, task-loop8.5, coordination9, independent review9, context8, resources8.5, efficiency6.5 and demonstrated useful learning6. Broader task-list/recovery, held-out learning benefit, installed/native and other platforms remain separate qualification gaps. This run adds useful autonomous-task breadth but does not justify10/10 or competitive-ranking claims.
