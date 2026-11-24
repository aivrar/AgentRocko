# Task deadline and orchestration catalog repair checkpoint

The [overall scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) is the master
issue/acceptance register. This checkpoint records the installed repair batch and
its limits. All four ports remain incomplete; creative offers remain 34/35 blocked.

AR authored all production and test changes through its actual native Codex/Grok
roles. External Codex supplied bounded source context, reviewed the replies,
applied exact edits with before/after hashes, ran verification and installed the
verified bytes through external bootstrap. **This was not autonomous portable
promotion.** No creative package/model installation, local agent model execution,
CLI update or main-profile change occurred.

## Installed behavior

H07's first tranche gives the mediated model/tool runner one persisted task budget:
300 seconds by default, with a composition setting validated from 1–900 seconds.
Approval waits and downtime count against the saved deadline. A resumed runner
cannot replace it with a fresh allowance. Completed outcomes remain readable;
expired work cannot dispatch a new tool or produce a fresh success. Exact prepared
and completed receipts retain their recovery guards. The attached cancellation
signal uses a conventional lock, wall-clock observations and a monotonic bound.
It introduces no additional process/resource owner or background timer.

H13 prevents an already-cancelled tool handler from starting. A cancellation that
arrives after durable preparation produces a failed cancellation receipt before
handler entry. A successfully completed effect retains its success receipt even
if the task expires immediately afterwards. Timeout progress reports the task's
actual cause while preserving the tool receipt's original status.

H16 was found by widening verification: the previous fixed-route selector used a
nullable list-valued JSON-schema type unsupported by the mediated tool validator.
This broke orchestration tool catalog construction. The typed tool now accepts an
optional string enum of the two configured references; omission selects Automatic.
The raw application API still accepts missing/null/default inputs, and UI behavior
is preserved. A new packaged catalog regression exercises the actual projection,
registry and validator during AR's existing candidate qualification.

## Verification

All evidence is under [artifacts/qa/task-budget-20260906](../../../artifacts/qa/task-budget-20260906).

| Check | Observed result |
| --- | --- |
| Selected Windows regression suites | 287 passed, 7 subtests passed; 52.11s |
| Same selected suites on AR-owned Linux CPython 3.14.7 | 287 passed; 49.20s |
| Focused tests preloading actual installed module objects | 52 passed; 12.11s |
| Lint on changed production/test files | Passed |
| Fixed contained evaluator | 6 host / 29 candidate tests passed; 4.533s |
| Negative control with retained broken catalog schema | New packaged test rejects it; complete containment cleanup |
| Native main Codex orchestration read | One verified tool, two model rounds, persisted 300s budget; 64.938s |
| Native scoped Grok child orchestration read | One verified tool, two model rounds, persisted 300s budget; 39.315s |

Coverage includes a controlled real Python child stopped by the task signal, no
remaining child/pipe threads, 32 concurrent cancellation polls, wall rollback and
monotonic expiry, approval/preparation stop races, exact effect receipts and replay,
and typed-tool versus raw-API route validation. The Linux pytest dependency was
initially absent. Test support was installed with standard pip `--target` only in
the QA artifact directory; the app dependency environment and Python installation
were not changed and no venv was created.

The fixed evaluator retains its 256MiB/16-PID containment and recorded full cleanup.
Its previous 6/28 passing result did not cover the broken catalog. The new negative
control proves that the added packaged test catches that specific omission; it
does not establish complete self-build qualification.

Native tool artifacts were read from the actual operation journal and verified
against their SHA-256 values. Main operation is
`chat-tools-8d86871c1847581dc6d417ade1f23e85`; child operation is
`chat-tools-31ba742754e6bcda0c863585d3e8ac94`. Each has one budget event and one
completed outcome. The scoped child was created by external QA through the normal
API, not autonomously delegated by main.

## Retained failures and limits

The master scorecard records every source/test review defect and failed trial.
One native Codex test-author request exited unsuccessfully after 114.660s;
the diagnostic contained only a digest/byte count, without retrievable bytes (H14).
Grok's first review admission was rejected while Codex occupied the interactive
partition. Its later focused feedback repair completed in 207.954s, but the broader
catalog/edge-test author request timed out at 300s with no patch or verdict
(302.582s externally). Failed identities were reconciled as rejected with no active
ownership before new, independently supervised author requests. No failed identity
was replayed and these are not automatic retry successes.

Live H15 evidence shows Grok's alternate fixed chat route reserving CPU/RAM/process
capacity but an empty provider-slot map. That remains open. The current interactive
partition also admits only one task of this size. No provider-cap increase was used
to conceal these limits.

H07 remains partial: user budget controls/client reattachment, full legacy migration
acceptance and hard interruption of blocked transports/handlers remain. H09/H10/H12
typed safe recovery and repeated-failure handling were not implemented. H08 source
and test context still needs product-level work. The final main model round used
51,665 prompt tokens for one simple read, so context efficiency is still a priority.

## Installed state and resume

Normal codex-grok **PID 21220**, started **2026-09-06T22:38:37.2110329Z**.
Startup: static UI 107.255s, automatic Settings recovery ready 147.682s,
Video Editor restored 150.861s including 2.767s navigation. Startup remains slow.
Final Video Editor is dark/Ready, 1441x901 CSS pixels, no horizontal overflow,
open dialogs or drafts; revision 0 remains unchanged. Screenshot:
[final native view](../../../artifacts/qa/task-budget-20260906/final-native-video.png).

Broker **revision 786** has zero active leases, processes, activities or cleanup.
No tasks remain running. `final-install-manifest.json`, `installed-bootstrap.json`
and `installed-final-hashes.json` verify all five changed files in workspace,
copied source and installed package:

- `mediated_model_tools.py`: `b1bbe266f25769411332f3fcd2f43dc55bc9023eb545b6177bf74d047eded34f`
- `mediated_harness_composition.py`: `3a6535048a04f7c28ac34277976411dfe36791c54352b6e27dd159d457d6fc73`
- `mediated_tool_execution.py`: `474cca4cb908762adb8e6237950431bb1fd086c5352ac29b6913149e1f2ad62c`
- `mediated_orchestrator_tools.py`: `784f38c4470b354ce64b5416111da59a238c487fa9ced35491fd195df234e351`
- `self_build_tests/test_orchestrator_catalog.py`: `1fa90fefe14774418d3c0dd00d19cec73e00c6208e9d385281e588995e8687e3`

Do not replay any completed/rejected request in the native reply/reconciliation
artifacts, particularly `main-orchestration-catalog-smoke-20260906-01` and
`grok-child-catalog-smoke-20260906-01`. Continue H14/H15 diagnostics/accounting,
H08/H09/H10/H12 recovery/context work, and C01 managed creative activation followed
by the remaining library/model/UI/video acceptance. Overall scores remain unchanged.
