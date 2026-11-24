# Core harness C189-C196: combined Claude audit

This is the combined audit requested by the user. **C189-C191 were not separately audited.** Review their implementation together with the refinements below. Work is from source with isolated state; no app build, packaging, installation, activation, native compilation or downloads.

## Authority and scope

- [Current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), active item B09-03.
- [Canonical work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) and [harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [Research entry point](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [research index](side_auditor/README.md).
- [Accepted C182-C188 audit](2026-09-29-CLAUDE-HARNESS-C182-C188-COMBINED-AUDIT.md).
- [C189-C191 detailed source handoff](2026-09-29-HARNESS-C189-C191-CLAUDE-HANDOFF.md). Its 24 KiB description is the historical C190 implementation; C195 below refines it for new large-context runs.

User rules: core agent harness only; direct assistant fixes, not AR self-building the harness. Keep portability, strict permissions, bounded resources and efficient execution. No speculative redesign, unrelated donor/creative/UI work, packaging, or repetitive successful tests/model work. Do not enlarge turn/time/output limits to conceal a failure. Preserve line endings and evidence. Test helpers below are one-time records, not a launch/maintenance interface. Do not rerun live drivers or receipt publishers.

## Changes to audit

**C189** records the clean C182-C188 audit and its diagnosis: repeated schema discovery consumed the lead's eight turns. No audit code fixes were needed.

**C190** adds bounded recent-tool preferences to new chat turns. It reads at most three completed turns from the same capsule's verified history, at most 64 prepared and 64 successful records per operation, and retains at most 12 IDs. It resolves those IDs against the current scoped catalog, saves them in the run's context-policy marker, and advertises current definitions. Old bodies and permissions are never imported. Exact current user tool names outrank unrelated history. Old saved markers, exact approval and replay rules remain intact. The production files are `orchestrator_fabric.py`, `mediated_harness_composition.py` and `mediated_model_tools.py`.

**C191** corrects the workload-context example's retry-only explanation. Same-model retry covers transient failures; output/context exhaustion or malformed answers need an explicitly authorized backup. The example grants no backup. Its two generated API references match regeneration. No additional API generation was needed in C193/C195.

**C193** fixes a demonstrated tool/service mismatch. The workload preview service already accepted larger assignments, but generic `orchestrators.read` exposed only 4,096 characters. Policy **2.52 / discovery 39** allows **32,768 characters** on that generic read tool, retaining the existing **64 KiB encoded-argument bound**, actual model-context checks, service validation and capsule visibility. No new action or permission was added. All 38 earlier read catalogs match the captured original exactly. The routing version, discovery compatibility table and phase-disposition version were updated together. Historical sessions do not upgrade automatically; C194 deliberately rebound only the isolated test lead through the existing managed action.

**C195** refines C190 after live evidence showed that its page was still too small. New runs with nonempty recent preferences and at least 32K declared context save `recent_schema_page_bytes=32768`. This may exceed the ordinary 14%-of-context / 24 KiB optional target, but is still clamped by the actual encoded request, reserved answer, context and hard schema limits. It is not a forced promotion. Small contexts and ordinary pages retain their prior behavior. Once preferences have been used, the ordinary target applies again. Old markers without the field retain their exact earlier page behavior. Only `mediated_model_tools.py` and its preference tests change in C195.

## Live attempts and limits

All three attempts used the real source composition, durable workflow runtime, production route resolver, resource broker and CLI adapters. Astra medium led; Qwen3.8-27B was loaded through the real LM Studio SDK at 16K on the 3090 only; Grok4.6 high was assigned independent review. The 3060 workload was excluded from loading. Private auth copies were temporary and removed. No provider route or reply was faked.

The task is deliberately new work: turn C188's already approved findings into six proposed regression cases, then independently review them. It is supplied-evidence analysis, not another source inspection or coding run. Proposed tests are not executed tests. Existing `pool-workflow` and `pool-complete` work and their source copies must remain unchanged. The same isolated conversation is used to exercise recent-schema reuse. No operator Run is used in these attempts.

| Receipt | Observed result | Qualification limit |
|---|---|---|
| C192 | Eight lead calls, five schema lookups, 293,107 provider tokens and 140.398 provider seconds. Worker/reviewer identities created; preview payloads of 4,616 and 4,204 characters rejected. One additional example lookup had no matching published example. | No workflow creation, dispatch, worker or reviewer inference. Qwen loaded but never called. The five looked-up tools were absent from their actual requesting pages, so this is not evidence of redundant lookups against an already advertised schema. |
| C194 | After the preview fix, real 6,579- and 5,097-character previews passed. Lead reduced output allowance from 16,384 to 10,240 after seeing that the first did not fit 16K. Eight lead calls, five schema lookups, 288,299 provider tokens and 163.886 provider seconds; zero tool failures. | Still no workflow creation/dispatch/inference. The lead selected recovery disabled, despite available authorized backups. This is an open behavior gap, not successful autonomous recovery planning. |

The observer exits promptly when the lead ends without a workflow or with a prepared-only workflow. It no longer spends C188's extra five minutes waiting for work that was never dispatched. Both earlier attempts stopped and unloaded cleanly before code changes and the next attempt.

## Tests and evidence integrity

- C190/C191: 7 final behavioral preference tests and 74 related tests passed, as detailed in the previous handoff. These were not all rerun here.
- C193: **129 distinct cases passed** across the focused and corrected runs: 124 existing cases plus four new cases and the corrected phase-disposition check. New cases exercise the real preview/service boundary, character and UTF-8 byte caps, and permission denial. All 38 old read catalogs match the captured pre-edit module. Ruff F is clean.
- C195: **11 final preference cases pass**. They check real six-tool orchestration schemas at 16K/32K/64K, legacy-page comparison with the same scoped catalog, approval, resumed old/new markers, completed replay and existing preference isolation/context cases. **29 other context-rollover/schema-lifetime cases** passed before the final new-path-only refinement and were not repeated. Ruff F is clean.
- No full suite, app rebuild or native compilation. Final source identities and unchanged line endings are recorded. `pyproject.toml` remains unchanged.

Development corrections are retained rather than hidden. C193's first test draft used the wrong fixture principal/exception and overlong parameter IDs; those fixture mistakes were fixed. The phase-disposition manifest still carried the previous routing version and was updated. C195's first new catalog fixture declared services without binding them and used a repository-worker route: those early failures are **not causal evidence**. The final test binds services, uses the chat route, asserts all six tools are in the routed catalog, then compares the legacy and new pages. An intermediate resume assertion also incorrectly expected a consumed preference to keep the larger page; it now checks the initial saved behavior and normal post-consumption page. Early logs remain available for audit.

## File and evidence index

All paths below are relative to `E:\AgentRocko` unless absolute.

- `artifacts/maintenance/harness-discovery-reuse-20260929/`: C189-C191 originals, source diff, source identities, source chains, tests, API regeneration checks and evidence manifest. Its historical identity for `mediated_model_tools.py` and `test_chat_tool_preferences.py` intentionally precedes C195.
- `artifacts/maintenance/harness-preview-payload-20260929/`: C193 `originals/`, `source.diff`, `source-identities.json`, `source-chain-verification.json`, `line-ending-verification.json`, `legacy-catalogs.json`, `focused-tests.txt`, `corrected-tests.txt`, `lint.json`.
- `artifacts/maintenance/harness-recent-schema-page-20260929/`: C195 `originals/`, `source.diff`, `source-identities.json`, `line-ending-verification.json`, `before-change-test.txt` with explicit fixture correction, `targeted-tests.txt`, `final-preferences-tests.txt`, `final-real-catalog-tests.txt`, `lint.json`.
- `artifacts/maintenance/harness-discovery-live-20260929/run192/`, `run194/`, `run196/`: actual prompts, initial owner responses, driver stages, resource samples, event/log exports, hash-verified model turns/tool results and `canonical-observations.json`.
- `artifacts/maintenance/harness-discovery-live-20260929/`: live drivers and their logs; offline `export_run.py` and `summarize_run.py`; one-time `record_slice.py`; final qualification, cleanup and evidence manifest.
- Live retained state: `/tmp/ar-pool186a` inside **linbox-Agent_Rocko**. This is isolated qualification state, not the installed user backend. Do not reset it or rerun its immutable IDs. Successful prior evidence remains intact. Auth copies must be absent.

C193 production/config paths: `src/agent_rocko/mediated_application_services.py`, `mediated_tool_builtin.py`, `mediated_tool_contracts.py`, `harness_routing.py`; `config/product/harness-library/recursive-phase-dispositions.json`. Tests: `test_workflow_preview_payload.py`, `test_harness_routing.py`, `test_mediated_discovery_versions.py`, `test_task_workspace_authorization.py` under `tests/foundation/`.

C195 production/test paths: `src/agent_rocko/mediated_model_tools.py`, `tests/foundation/test_chat_tool_preferences.py`. Use the chained receipt hashes and final merged identities, not an earlier slice's intermediate bytes.

## Final live result and next work

**C196 completed in 345.318 seconds through final delivery.** Astra created the workflow on turn 4 and invoked Run on turn 5, leaving two possible tool turns before the unchanged tool-free eighth turn. Its initial chat ended on turn 6. Both initial and completion chats made **zero schema lookups**. All seven preferred orchestration tools were present on the initial 32 KiB page.

The initial lead used 182,741 provider tokens over six calls (148.028 provider seconds); completion used 154,883 over five calls (45.516 seconds). These are observations, not a controlled performance benchmark against the earlier failed attempts. The one tool failure was a first-turn existence check of the not-yet-created workflow; it did not execute an effect or block subsequent creation. There was no repeated in-progress polling.

The lead chose **10,240 output tokens** for Qwen with **16,384 context**. Qwen used **2,518 prompt / 6,156 completion tokens** and finished in **119.447 seconds**. The allowance includes reasoning. This proves that a lead-selected larger allowance served this task; it does not prove the earlier different 4,096-token failure would have succeeded unchanged. Grok high reviewed in **51.734 seconds**. Its strict verdict referenced the exact worker artifact (`7772fb83b748d3fa24ec85f6aae12b385183c9bbaa75705097f7dd11c174118a`, 5,099 bytes). One round was accepted, resources cleared, and the canonical completion was delivered. No operator dispatch, source rereads by models, edits or test execution occurred.

**Content quality did not pass.** Grok approved unsupported claims, then Astra's completion report correctly identified them:

1. Qwen interpreted per-slot model context capacity as filtering candidates to a requested slot. The summary did not establish that behavior; source uses `request_context_tokens` as context capacity.
2. Qwen and Grok conflated missing status with unknown health. These are separate conditions; missing status adds `availability_unknown`, while unknown health alone does not exclude an otherwise eligible route.
3. The draft assumed partial output or a truncation indicator at a scan bound, although the supplied summary only established that bounds exist.

The qualification input was itself limited: the operator supplied C188's approved **review summary**, not the complete original findings. The lead passed that summary to both models. Do not attribute the outcome solely to Qwen or treat the proposed plan as ready. `worker-plan.txt`, `review-verdict.json`, the exact saved assignments and the lead's final response preserve the discrepancy. Mechanical acceptance records remain immutable; they are not rewritten as rejection after the fact.

**Recovery choice remains open.** In C196 the lead explicitly disabled retries and backups despite the authorized alternatives. No failure occurred, so no automatic recovery ran. C192's unexecuted draft had configured backups; that is not live recovery qualification.

Cleanup is complete: runtime and delivery stopped cleanly; zero active leases/activities; Qwen unloaded; copied credentials and owned processes absent; only the AR test distro was terminated. Omni remains running. The 3090 returned to 6 MiB / 0%; the 3060's preexisting workload remains. Guardian stayed stopped. Prior workflow journals, source copies and all 16 final source identities were preserved. No build or installation is needed for the next source test.

**Next after Claude audit:** keep focus on evidence fidelity and the completion loop. Hand workers/reviewers exact relevant saved evidence, make unsupported assumptions explicit review blockers, and use an authorized bounded continuation when the owner finds defects after an approved review. Qualify model-chosen backups separately from mere recovery preview. Reuse the saved results; do not repeat completed inspections. Do not add output-specific semantic parsing, blanket retries or larger turn caps. B09-03 remains open; no general self-building or 10/10 claim is made.

The source of truth, ledger and intake point to this checkpoint. `final-qualification.json`, `output-verification.json`, `final-process-state.json`, `source-verification.json` and `evidence-manifest.json` are the final compact evidence entry points.
