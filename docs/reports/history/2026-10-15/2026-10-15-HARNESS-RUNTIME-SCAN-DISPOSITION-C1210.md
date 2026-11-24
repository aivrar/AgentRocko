# C1210: remaining scan cost does not justify another refactor

C1209 removed full workflow artifact projection from settled delivery scans. The separate runtime eligibility path intentionally revalidates completion, operation identity, descendants and current resource ownership. It remains unchanged.

One offline accepted-workflow fixture using fake providers measured nine artifact reads across seven distinct artifacts (10,403 bytes) in about 28.14 ms for eligibility. Direct completion validation read the seven distinct artifacts once (7,284 bytes), about 24.57 ms. There are two duplicate reads and 3,119 duplicate bytes in this fixture. These single sequential observations are not a benchmark, matched speedup or estimate for large live history.

Decision: retain the integrity path. The small observed duplicate work does not justify introducing another snapshot-reuse or caching mechanism now. No tests were rerun, no production source changed, and no app, browser or real model started. The measurement fixture remains isolated and is explicitly outside sealed evidence membership.

The saved C1208 call table was also checked against its sealed identity. It contains 14 completed model calls: five initial lead calls, four local author calls, three independent-review calls and two delivery calls. The local calls reported about 82.72 seconds in total. Planning, review and delivery involve substantial additional model time. Those call sums can overlap and do not establish causal overhead or a savings estimate. The accepted task is not rerun; the full attribution is in this packet's `saved-call-cost.json`.

The shadow auditor's C222 progress mail found no blocking defect in C1209's exact final source or 53 passing tests. That whole mail was retained and archived. This is a progress acknowledgement, not acknowledgement of a full report not yet published.

The remaining priorities are appropriately sized useful tasks, measured planning/review cost, reliable completion and useful learned behavior. A score is not grounds to add speculative source changes or repeatedly run an accepted task. There is no new rating increase or whole terminal-history finding closure here.

Evidence: `artifacts/maintenance/harness-runtime-scan-cost-20261015/`.
