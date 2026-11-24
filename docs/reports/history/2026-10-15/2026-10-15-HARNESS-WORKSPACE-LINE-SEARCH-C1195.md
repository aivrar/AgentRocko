# C1195: disclose existing exact source-line search

Restricted application-service workers can now discover the existing current-file literal search through `application.workspaces.read`. The example supplies the required `start_line` and `line_count`; help explains case sensitivity, the first match, `search.matched_line`, continuation with the same whole-file hash, and partial-page limits. This addresses the citation difficulty observed in C1193 without changing file contents or permissions.

The change applies only to new default policy 2.93.0 / discovery 69. Generic workspace-read tool version is 1.1.0 there. Existing sessions retain their versioned definitions; no saved session is migrated. Before a later live workflow, check every selected session's policy through the supported preflight/update path.

Verification: **36 focused tests passed in 15.94 seconds on final source**, including the real read service with and without contract discovery, exact CR/LF line handling, case-sensitive misses, continuation, preserved hashes, no writes or native calls, and hidden typed edit tools. All **136 enabled workspace catalogs** across discovery 1–68 and two principals match the pre-change fingerprints. This is the affected catalog scope, not a claim to have rebuilt every unrelated catalog. Current routing/disposition records and workspace task visibility passed in the same run. No successful cohort was repeated.

Self-audit: only description/version mapping and current-version expectations changed. Recovery resolves the saved invocation's version against the session registry and verifies its definition fingerprint; no new special-case allowlist is needed. The service, paging implementation, API contracts, authority, effects and budgets are unchanged. Unchanged lines retain their original bytes. Eight source/test/config files are recorded, including the new integration test.

The C211 full shadow report and mail were read completely, retained and archived exactly. Its context-14 live qualification and all 14 saved slot joins stand. C1193 remains formally blocked on its operator-selected worker length limit, despite its correct automatically delivered 150-word final answer. Neither that run nor its four successful source findings are repeated here.

Operator setup accounting: the edit helper initially failed Python parsing before it could change any source; its quoting was corrected, and it then validated all proposed files before writing. No model startup, task retry or test rerun resulted. Several read-only file lookups during preparation used incorrect historical filenames; these were operator lookup mistakes, not AR failures.

No app build, model call, UI launch, installed-state change or new performance claim. Guidance adoption and fewer citation errors remain unqualified live. Next: extract the already emitted CLI timing/cache observations for C1193's 15 exact request IDs. No fresh load is needed for that attribution.

Evidence: `artifacts/maintenance/harness-workspace-line-search-help-20261015/manifest.json`, `tests-final.txt`, `test-receipt.json`, `legacy-workspace-catalogs.json`, and the retained C211 intake.
