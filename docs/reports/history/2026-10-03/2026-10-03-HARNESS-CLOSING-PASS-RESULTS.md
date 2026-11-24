# Focused harness closing pass — C417–C420

2026-10-03. Current source assessment after checking the four remaining qualification areas. This is the latest checkpoint for this pass; earlier receipts and failed histories remain unchanged.

**Outcome:** one real harness regression repaired; the finite live coding/review run and learning comparison completed with honest negative results. The harness is usable for bounded work, but this pass does **not** prove all four qualification goals or justify a universal 10/10. Do not describe the blocked game campaign as completed, or the inactive procedure as useful learning.

## Four closing areas

| Area | Observed result | Disposition |
|---|---|---|
| Reviewer suggestions, owner decisions and another accepted campaign version | Grok produced two genuine optional suggestions and correctly rejected missing documentation. Astra declined those additions as unnecessary for the blocker and reported unfinished work. There was one version and one automatic repair, not another accepted version. | Partly demonstrated; accepted additional-version qualification remains open. |
| Longer coding task with less intervention, constrained local worker | Astra chose two dependent worker jobs and independent review. Native Qwen 27B at 16K, reasoning off, saved one real localized game.js edit and reread it. The two-file documentation job repeatedly reread, ended with a tool-call fragment, then hit context capacity during automatic repair. | Real single-file editing proven again; autonomous completion of this larger request not qualified. One operator continuation repaired an actual harness bug before the run; do not call this unassisted. |
| Useful learned procedure on unseen tasks | A local-model procedure was proposed from an operator-authored description of earlier reader mistakes, then tested on fresh generated interface cases. Five valid matched pairs: baseline 5/5, candidate 5/5, no improvement. | Kept in the learning authority as shadow/inactive. No publication, routing, review/canary fiction or learned-utility claim. B12-04 remains in progress. |
| Matched efficiency/quality comparison | Same model/load/settings, alternating order, exact argument oracle: baseline 966 tokens, candidate 1,691; total measured call time 8.96s vs 9.51s. Early futility stopped after five ties under the declared rule. | The extra procedure costs about 75% more tokens on this small family without a quality benefit. Not a competitor benchmark, coding benchmark or statistically meaningful latency claim. |

The successful C414 single-file local run and previous source qualification are retained. A new harder failure does not erase them; neither does an earlier success prove this campaign succeeded.

## Harness defect fixed directly

C416 introduced an import-scope regression in `orchestration_workflow._validate_initial_context`: actual mediated workflow/campaign creation reached the mandatory host-note calculation without initializing `tool_discovery_version_for_binding`. Preview did not hit that path. The resulting `UnboundLocalError` surfaced as a generic canonical-authority error.

The helper is now imported at function scope instead of inside two preview branches. No routing policy, tool catalog, published contract, permission, model limit or persisted format changed.

- Source: `src/agent_rocko/orchestration_workflow.py`, `6bc85643…` → `8dfd7a1e…`.
- New regression tests: `tests/foundation/test_workflow_creation_host_note.py`, `5a29a1e5…`, exercise real creation without a preview for ordinary workflows and campaigns.
- Both new cases fail on the previous source. The final combined creation/capacity/preview/campaign run passes **42 tests in 50.66s**; Ruff passes. No source edits occurred afterward.
- All **1,419 unchanged lines** retain their exact bytes and endings; both source/test files are LF.
- The repaired live request created and ran its workflow normally. Missing permission was not the cause of either failure.

## Live evidence and user-visible result

Fresh request `closing-pass-repair-keyboard-request-20261003` used the normal chat/run path. Campaign `game-pages-shortcuts-fixed-campaign-20261003`, workflow `game-pages-shortcuts-fixed-20261003-v1`, used existing prepared roles and the isolated copy; no source promotion occurred.

Only `game.js` changed during this request:

`03b7384acfa3e0a7a58cdca33273253c8f41a241b6b1bc0e2ea5e0d60f4efd2e`.

`index.html`, `README.md` and `styles.css` remain byte-identical to the C414 starting files. The code edit preserves the exact original simulation/lifecycle prefix and visibility-handler suffix. Qwen made one write; it did not change the app harness.

Grok independently checked saved source and rejected the stale visible help and README. The failed automatic repair retained the successful code job. Astra accurately reported the blocked result through the completion notification and did not claim final approval or finish the campaign. Optional suggestions concerned shortcuts inside expanded details and button labels; Astra explained why neither resolves the required documentation repair.

One governed, visible Edge check through AR's Playwright runtime confirms Enter starts, Space pauses/resumes and R resets when focus is outside controls; Enter in the name field remains untouched; native selection/Start/Pause work. The screenshot is visibly a **partial game**, not whole-task acceptance. The independent DOM oracle additionally exposes an omitted `role="textbox"` guard on a hypothetical non-contenteditable custom widget. This widget is absent from the game; the failing oracle is retained and no broad keyboard-safety pass is claimed.

Screenshots:

- [AR's final truthful blocked report](artifacts/maintenance/harness-closing-pass-repair-20261003/operator-ui/final-chat.png)
- [Saved partial game and native controls](artifacts/maintenance/harness-closing-pass-repair-20261003/partial-game-visual-corrected/partial-game-paused.png)

## Cost, limits and operator mistakes

The initial creation failure consumed seven Astra calls before any workflow/file effect: 279,961 input and 3,982 output tokens, about 212s cumulative provider latency. The repaired request plus its automatic continuation used:

| Provider | Calls | Input tokens | Output tokens | Cumulative call latency |
|---|---:|---:|---:|---:|
| Astra / portable Codex | 11 | 412,160 | 3,995 | 185s |
| Native Qwen / Buun | 15 | 125,723 | 2,820 | 200s |
| Grok / portable CLI | 4 | 162,550 | 14,622 | 265s |

These are **provider-reported counters**, not billing amounts or elapsed wall time. The passive observer saw a delivered terminal block at about 677s. It never called models or advanced work.

Operator mistakes are not credited as product/model failures:

- The first learning trial omitted the structured-JSON request flag. Fifteen pairs were interrupted and excluded. A corrected restart initially reused request IDs with changed inputs; that was refused before an effect. Fresh IDs and explicit JSON mode produced the five valid pairs. This was avoidable testing overhead.
- A failed edit assertion left source unchanged, but the shell continued into an old-code test run. Only `source-final-after-tests.txt` is the final passing run. The similarly named earlier logs are preserved as failed/before evidence.
- The first browser fixture expected bare `Ready`; the actual semantic snapshot says `Mission status: Ready`. The corrected fixture passed once, without code changes. The failed snapshot remains.
- Several short read/helper setup mistakes are retained in the session; no untrusted shell commands, model downloads or permission widening resulted.

There was no application/native build, installation, activation, update download or OpenRouter use. CLI profiles were used in place; credentials were not copied into evidence.

## Self-audit, records and cleanup

- Packet: `artifacts/maintenance/harness-closing-pass-repair-20261003/manifest.json` seals **198 files** across the initial and repair packets.
- `source-changes.json` in the initial packet records both changed source/test files and saved originals. `self-audit.json` confirms final hashes, endings, final tests, inactive learning, cleanup and limits.
- Incremental exports retain **93 predecessor streams as exact prefixes**, add **311 events** and **87 result artifacts**, and reference C414's sealed event export/manifest. Older sealed histories were not rewritten or exported again wholesale.
- See `independent-review.json`, `new-artifacts.json`, `new-events.json`, `history-prefix-proof.json`, `live-result/`, `learning-json-final/learning-result.json` and `learning-admission-decision.json`.
- Native model released normally; 3090 back to **0 MiB**. The existing Windows 3060 workload remains untouched. Browser runtimes stopped cleanly; preview stopped; source shutdown reports no survivors. All WSL distributions are stopped, matching the starting condition. Test ports 10218/10219/18529 have no listeners; guardian was never started.

## Readiness and next use

These remain engineering judgments about current source, not scores from an external benchmark:

| Dimension | Rating /10 | Practical limit |
|---|---:|---|
| Orchestration and reviewed task lists | 9 | New accepted version after genuine suggestions still needs stronger live evidence. |
| Permissions, evidence and safe recovery | 9.5 | This run failed safely; no universal or installed guarantee. |
| Context and history handling | 9 | Hard refusal is honest; automatic task sizing can still overfeed a 16K worker. |
| Constrained local workers | 8.5 | Good complete single-file jobs; this two-file documentation assignment failed. |
| Speed and resource management | 8 | Resource release is solid; repeated reads and expensive review still cost time. |
| First connection, UI and portability | 8.5 | Existing source checks retained; fresh-machine and installed qualification remain separate. |
| Coding and self-build foundation | 9 | Real edits/review/permissions proven; this larger campaign is not completed. |
| Focused source completeness | 9.5 | The creation regression is repaired; research/learning utility is not fully complete. |
| Breadth of proven reliability | 9 | Finite source scenarios, not every model/OS/task. |

Overall: **about 9/10 for bounded use with capable leads/reviewers**. No honest evidence here raises all dimensions to 10. Useful learned-procedure utility and superiority to other harnesses remain unproven.

The reasonable next stage is real, bounded use: keep local jobs small enough to retain the required source, set an explicit independent capable backup for context/output failures, and retain successful work when recovering. Avoid another blind repeat of this two-file local job or a larger context/turn ceiling. If continuing this particular example, only documentation plus review remains; preserve `03b7384a…`, split documentation by file or use a capable worker, and give any extra suggestions explicit owner dispositions. That is a declared assisted continuation, not retrospective autonomy proof.

This closes the **finite assessment/fix pass**, not every broader qualification. Continuing universal unattended-local qualification would require a deliberate task-decomposition/recovery exercise, not an improvised heuristic. The existing source can be used now while those limits are visible.
