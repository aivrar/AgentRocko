# C1171: leave time for resource-query cleanup

The shadow auditor's C197 finding `SA-RESOURCE-PLANNING-PREFLIGHT-CLEANUP-BUDGET-01` is fixed in source. Planning previously started a WSL host query with five seconds left even though a failed four-second query can require another 2.5 seconds to reap its Windows child. Planning now requires seven seconds on WSL. Native Windows and non-WSL Linux retain the five-second threshold.

This is an advisory planning preflight, not a change to workload admission. Fresh observations, CPU/RAM/commit margins, the sampling lock, cancellation and post-query deadline checks are unchanged. An unreadable kernel identity reports unavailable without starting a counter. No healthy sample is cached and no permission is widened.

The two new cases with 5.5 and 6.6 seconds remaining failed before the fix. Four controls passed: sufficient WSL time, native Linux, native Windows, and a deadline expiring during failed-query cleanup. On the final source, those six and the existing eleven planning cases passed together: **17 passed in 1.50 seconds**. The tests use controlled counters and clocks; no app, model, WSL instance or native query was launched for this slice.

Self-audit: the change uses the same bounded kernel identity check as the actual sampler. It refuses before taking the sampling lock or starting a subprocess. It does not claim that operating-system stalls can never exceed a deadline; the existing post-call deadline check still handles that case. All unchanged source lines retain their original bytes and endings. The candidate was prepared while C1170 ran but applied only after that run's final source verification, cleanup and seal.

Evidence: `artifacts/maintenance/harness-counter-planning-budget-20261014/`, including the before/final test logs, exact original and final source, and manifest. C1170's accepted research workflow and its imperfect final synthesis remain as recorded. No new live acceptance or rating increase is claimed. Next: inspect existing final-delivery guidance and saved recall costs before selecting a narrowly justified improvement.
