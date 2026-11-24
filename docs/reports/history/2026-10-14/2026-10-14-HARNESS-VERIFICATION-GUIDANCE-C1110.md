# C1110: make test-only work explicit

The built-in workspace skill previously began with an unconditional source-read instruction, even when a worker had only been assigned an exact test command. The instruction is now conditional on editing. The lead now has concise guidance to pass the authorized command and copy ID for test-only work instead of delegating rediscovery.

Evidence: `artifacts/maintenance/harness-verification-guidance-20261014/`. Start with `changes.json`, the four diffs, `scope-verification.json`, the two test logs and `manifest.json`.

## Changes

1. `src/agent_rocko/harness_routing.py`: condition source inspection on editing; make supplied test commands direct to execute under the existing grant; report the actual receipt or refusal. A supplied saved run must be checked with `test_result` and `changes` before considering another run.
2. `src/agent_rocko/mediated_tool_builtin.py`: enroll the new policy in the **same discovery version 66**. No tool definition changes.
3. `config/product/harness-library/recursive-phase-dispositions.json`: keep the published policy version synchronized.
4. `tests/foundation/test_harness_routing.py`: update its current-policy expectation.

Policy is now **2.89.0**, primary role **1.15.0**, and workspace skill **1.4.0**. Existing saved policies are not rewritten or silently switched. Before a later live continuation on retained sessions, inspect owner and children and use the supported exact-hash update if appropriate; do not claim they were updated without checking.

Permissions, phase routes, allowed skills, review independence, finite attempt limits, timeout behavior and model routing are unchanged. This is model-independent guidance, not a provider-specific retry rule or a larger budget. It cannot guarantee that every model follows the advice.

## Validation

**59 distinct existing tests passed across two targeted runs.** These cover routing, allowed tools for write-only/test-only grants, shared continuation attempts/revocation/replay, and workflow failure recovery. No implementation-mirroring test was added.

- First run: **42 passed, 17 failed**. One failure caught the omitted phase-manifest version update. Sixteen stopped before the behavior under test because I placed pytest's scratch folder inside the repository; workspace copies correctly refuse storage there.
- After updating the manifest and moving test state outside the repository, **only the 17 failed cases were rerun: 17 passed**. The 42 passing cases used the final Python code; the only later production-file edit was the manifest's version field, covered by its rerun. No successful unchanged cases were repeated just to produce a combined total.
- The scope check compares full before/after policy structures after removing the two intended instruction/version changes: all permissions, roles' allowed skills, and phase mappings are equal.
- All 90 sampled historical discovery mappings (1.0.0 and 2.0.0 through 2.88.0) match the saved implementation. The new policy selects the same 66. This is a mapping check, not a claim to have rebuilt thousands of catalogs.
- All unchanged lines in the four files retain exact bytes and endings. Every before-hash traces to C1014; the saved originals and final hashes are recorded.

The change was made **after** C1109's successful assisted live run. Its behavioral benefit has not had a new model run; the observed C1109 success must not be attributed to it. No app build, installation or activation occurred.

## Self-audit and remaining work

The new instructions still require the exact granted command. Source text cannot supply new authority, a returned refusal must not be bypassed, and a receipt from different source does not qualify the current copy. The guidance adds no tool or route and does not remove the reviewer's source inspection.

Do not add a general loop detector or deterministic new workflow stage based solely on the earlier single verifier stall. The supported bounded continuation succeeded. The next meaningful check is ordinary unassisted task decomposition, with cost measured and a stop condition if repeated reads recur.

The broader ratings audit remains a roadmap, not a completed 10/10 certificate. This slice does not qualify learning gains, every provider, high-scale performance, installed builds or other platforms.

Automatic approval review rejected deletion of this slice's two temporary pytest folders with “blocked by policy” and no detailed reason. They are retained and excluded from the sealed packet. This did not block model, source-app or browser shutdown, all of which completed in C1109.
