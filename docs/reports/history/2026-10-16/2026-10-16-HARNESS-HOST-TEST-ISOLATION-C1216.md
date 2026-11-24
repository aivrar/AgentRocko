# C1216: authors preserve automatic test attempts

Shadow NEW-19 was reproduced with real workflow/grant/registry/supervisor code and a fixture sandbox. An author consumed the one allowed test before its dependent host test stage, leaving the workflow blocked. The new regression fails before the change and passes after it.

New policy2.95.0/discovery71 removes run_tests from model authors whose output feeds an explicit host test, including transitive dependencies. Removal happens before discovery closures capture the registry, so schema lookup cannot offer it again. Preview and runtime use the same immutable graph; repair uses the original graph. The host still runs the exact original granted command through normal mediation and atomic attempt checks. No provider/model-name exception, extra grant, retry, reserved attempt or fabricated result was added.

Ordinary model-driven tests and saved policies through2.94 keep their catalog behavior. The host stage itself retains the tool. Independent branches keep their own manual-test tools; this is assignment-aware coordination, not global isolation of every shared grant. A used/expired/revoked allowance can still refuse a host stage normally. No blanket reservation for every possible repair is introduced.

## Verification
- 67 targeted cases pass together in136.24s on the final source/test bytes. Covers host execution, exact command permission, expiry/revocation, altered-source/failing-test refusal, abandoned-result recovery, repair with a fresh host result, ordinary author tests, actual discovery handlers and required test-tool retention. Native execution is a fixture in these cases; no live model or app was started.
- New regression failed before the fix; the single-case pass is included in67, not additive.
- Actual old application projections:20,262 definitions, discovery1..70,65 real capabilities, both coordination modes, exact original/current equality. This is not the earlier empty-catalog mistake. Filtered registry behavior is separately tested with real tool.schema/catalog_page handlers.
- Eight changed files, unchanged-line endings byte-exact, Python AST valid, no dependency/settings/contract-format change. No UI production code changed; the C1215 visible UI proof is retained, not rerun or claimed to exercise2.95.
- Ports10228/18536 remain closed after C1215 cleanup. No build, install, activation, new model, account call or cold load.

## Auditor intake and evidence correction
Read and archived025315 mail and its complete2064-byte C233 report (SHA-256 ba536981f276cd241a4235174e60a9ff53717528e3cba8dc6a386699d515a10e). C1215 exported56 blobs directly referenced by events but omitted one nested375-byte original-task blob. The original sealed criteria.prompt and actual hashed user event reproduce those exact bytes. An additive supplement/proof here resolves all93 structured references without altering C1215, rerunning the task or claiming a fresh original export. Future exports must traverse nested JSON references; direct unresolved=[] alone is not recursive closure.

Full source/diff, before/after tests,67-case log, old-definition proof and intake are in artifacts/maintenance/harness-host-test-isolation-20261016. C1215's accepted host-test run remains the live evidence; this versioned isolation is source-qualified.
