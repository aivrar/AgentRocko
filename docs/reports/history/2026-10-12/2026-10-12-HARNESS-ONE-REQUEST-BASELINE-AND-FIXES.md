# One-request autonomy: baseline and corrections

Checkpoint C978, 2026-10-12 UTC. The larger [harness operation](2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md) continues. This checkpoint closes a diagnosed source-fix slice, not the autonomy qualification or the whole roadmap. No full distro build, activation or installed-app qualification.

## Baseline outcome

The user-facing request was: “Finish the workout timer helper according to its README. Use a local worker for the implementation and a different model to review it. Run its tests and give me the finished result.” It was sent once in the visible source UI. No follow-up or rescue message was sent.

Disclosed setup supplied an isolated original workspace, five writes to one file, two exact offline test attempts, Full auto 32, portable GPT 6.1 Sol lead, native dense Qwen 27B worker and Grok reviewer. Qwen used the stock b11429 CUDA engine, one actual 32K slot, reasoning off, F16 cache, four CPU threads and only the 3090. Model identity and exact load settings are in the packet. Frozen acceptance tests and README predate model use.

- Sol created the children, previewed and ran the ordinary workflow. It returned an honest initial pending reply.
- Qwen read all three files, made three actual edits and ran two tests. Both tests failed; the second exposed overly restrictive minute parsing. Its third edit remained untested. At the eighth, tool-free final turn it produced text resembling a tool call rather than a useful handoff. This is not evidence that the tool parser lost a real call.
- Grok inspected current code, original code and the task, but spent calls trying to discover a missing test-run ID and reached its task deadline. There was no independent approval.
- The workflow correctly remained blocked and cleared its workload resources. However, its automatic completion notice failed before a model call, leaving chat showing only the initial pending reply. **H1 failed the useful autonomous completion gate.**

Baseline final copied file SHA-256: `628e54a35f7887be0e2f1ac97f3b145adb862f83593fe21db5a484957646ef3b`. A plausible code read is not a test pass. The operator did not fix this file or run an extra test on it. The original frozen source/tests remain unchanged.

## Corrections

1. Optional Full auto continuation guidance checked a 32 KiB context limit but omitted routing's 16,384-character limit for the composed core prompt. The saved H1 context reached 16,503 characters with that core, causing `ValueError` before delivery. The optional note now fits both limits or is omitted. Mandatory context, authorization and limits are unchanged. Exact replay after the fix fits 5,747 characters.
2. A new typed read-only `application.workspaces.test_runs` alias exposes existing authorized copy history. Reviewers can find run IDs, then inspect the real test result and source identity. No new store, execution, approval or authority is introduced. Reviewer discovery prefers these evidence tools instead of depending on a worker's prose handoff.
3. New default-policy workspace-edit workers have at most twelve turns rather than eight, allowing a bounded edit/test/repair/final-report sequence. This is the existing repository-author-sized margin, not unlimited autonomy. Their task deadline, total tool ceiling and finite user edit/test grants remain unchanged. Old bindings keep their exact allowance; reviewers keep eight turns.
4. Routing 2.84/discovery 64 enrolls the tool. The routing test and phase inventory already lagged at 2.82 while the prior production policy was 2.83; both now track 2.84.

## Verification and self-review

- Notification: 11 targeted final-byte checks pass, including exact fit, routing overflow, UTF-8 overflow and saved-reply replay without duplicate provider work. Before the fix, the routing-overflow regression failed and the other two new boundary cases passed.
- Workspace/routing: 52 checks passed; one already-stale phase inventory expectation failed. After correcting that inventory, only its affected test was rerun and passed. New real service tests show a reviewer discovering an omitted run ID and distinguishing a failed test from a passing test; they execute no real command or model.
- All 126 affected workspace catalogs for discovery 1–63 match the pre-edit source with available capabilities. The new alias is absent from those catalogs. Saved policy and grant identities are not rewritten.
- The changed files' before hashes match their last ledger receipts. Byte-preserving edits retain all unchanged source bytes and original line endings. Ruff passes the new tests and workspace tool module.
- Recovery resolves readers from the same versioned registry and exact definition hash; the alias uses that existing path. No name-only recovery exemption was added.

Setup mistakes are retained, not hidden: the initial new test run used temporary state inside the source tree and was refused before workspace materialization; final tests use OS temp outside source. One edit script stopped at an unmatched stale-test assertion after saving five production edits; a separate completion script preserved originals and generated the final change record. An initial restart command named a nonexistent interpreter and did not run; the exact owned process was then stopped with its observed interpreter. A UI tab action used the wrong role, had no effect, and was corrected from the visible snapshot. These are operator errors, not AR defects.

## Evidence and continuation

Packet: `artifacts/maintenance/harness-swarms-20261012/`. C978 seals a selected checkpoint manifest; later live evidence remains separate.

- `h1-baseline-export/`: consistent read-only event export (232 events, 14 streams) and 67 verified referenced blobs.
- `operator-ui/h1-terminal-visible.png`, `h1-terminal-chat.json`, `h1-workflow-after-review-timeout.json`: missing useful final delivery and the actual blocked workflow.
- `notification-budget-source.json`, `.diff`, `notification-budget-original.py`, `replay_notification_context.py`, `notification-budget-tests.json/txt`.
- `workspace-handoff-source.json`, `workspace-handoff-originals/`, `workspace-handoff-tests.json/txt`, `routing-inventory-tests.json/txt`, `workspace-catalogs-before.json`, `workspace-catalogs-after.json`, `source-chain-self-check.json`.
- `frozen-task.json`, `fixture/`, `criteria.md`, `simple-task-result.json` and source-only launch boundaries.

Next: one justified retry with the same original fixture/model profile, a fresh owner/copy/request and a disclosed four-test grant. It must deliver without operator rescue. Baseline history stays blocked. The source app restarted cleanly to load the corrections; reloading local weights is recorded separately from warm task time. The separate direct 90-second conversion passed in one CLI call but took 107.53 seconds and 41,312 tokens, so simple-task efficiency remains open.

Distinct model lanes, two-worker overlap, steering/task-list repair, browsing, local review calibration and held-out skill utility remain in the operation plan. No ratings are raised at this checkpoint. Shadow review is requested in parallel, not treated as a reason to stop.
