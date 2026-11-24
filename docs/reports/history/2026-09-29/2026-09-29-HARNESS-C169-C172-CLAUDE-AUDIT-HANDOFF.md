# Claude audit handoff: C169-C172 core harness slice

2026-09-29, E:\AgentRocko. Please audit this larger coherent batch following C168. No app build, install, activation, native compilation, download or new live run is needed for the review. No UI files changed. Source is ahead of the installed app.

## Read first

1. [Results and exact qualification limits](artifacts/maintenance/harness-recovery-efficiency-20260929/RESULTS.md).
2. [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md); [canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), receipts C169-C172; [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
3. [Source diff](artifacts/maintenance/harness-recovery-efficiency-20260929/source.diff), [hashes](artifacts/maintenance/harness-recovery-efficiency-20260929/source-identities.json), [previous-receipt chain](artifacts/maintenance/harness-recovery-efficiency-20260929/source-chain-verification.json), and `originals/` beside them.
4. Previous [C165-C167 audit](2026-09-29-CLAUDE-HARNESS-C165-C167-AUDIT.md), accepted as C168. Your four-line recovery fix remains unchanged and is now exercised live after real reads and a genuine executor input rejection.

## Review scope

| Receipt | Files | What to examine |
|---|---|---|
| C169 | `src/agent_rocko/native_cli_diagnostics.py`; `tests/foundation/test_native_cli_diagnostics.py` | Same bounded inspection/redaction, head and tail terminal evidence, no raw failure text or invented classification. |
| C170 | `src/agent_rocko/mediated_model_tools.py`; new `src/agent_rocko/workflow_wait_yield.py`; new `tests/foundation/test_workflow_wait_yield.py` | Saved optional policy marker; legacy runs unchanged; exact trusted pending-read match; whole workflow snapshot; sole consecutive reads only; cancellation, replay and reconstruction; honest host waiting result and ongoing notifications. |
| C171 | Evidence only, no production recovery change | Rejected-before-effect call plus six actual Grok reads, controlled transport failure, automatic approved Sol fallback, independent Astra approval, no repeated edits/tests. Operator-prepared policy, not spontaneous model choice. |
| C172 | `src/agent_rocko/orchestration_workflow.py`; `src/agent_rocko/orchestrator_application_services.py`; new `tests/foundation/test_workload_context_preview.py`; `config/product/api-examples-v1.json`; `contracts/product/agent-rocko-openapi-v1.json`; `contracts/product/agent-rocko-api-manifest-v1.json` | Reuse of real admission estimate, owner/child visibility, no inference/effects/default widening, dependent/CLI unknowns, bounded JSON query, published example and generated metadata consistency. |

Eleven changed files, including three new files. Existing line endings preserved; all recorded originals chain to prior receipts. `pyproject.toml` is unchanged. No schemas/catalog/routing version changes. C170 uses a saved run-policy marker instead of retroactively altering old runs.

**Behavior tradeoff to scrutinize:** C170 ends the current owner turn after two unchanged sole reads, even if the owner had other unfinished work. The notice explicitly says work remains pending; completion notification resumes the conversation. It neither cancels the background workflow nor claims success. Mixed/intervening tools and fresh user requests remain available. This is a deliberately narrow scheduling rule, not a general model-loop guard.

## Evidence and honest limits

Artifacts root: `artifacts/maintenance/harness-recovery-efficiency-20260929/`.

- 173 distinct targeted tests pass across focused runs: 51 waiting/mediated, 71 diagnostics, 43 context/workflow/recovery, eight API contract cases. Logs and corrected intermediate fixture failures are explained in `RESULTS.md`. No full-suite run. Five selected regressions fail on original source. Lint: one pre-existing E731, no new findings.
- `recover171b/acceptance-verification.json`, `inspect-saved.txt`, `review-saved.txt`, `verified-tool-results.json`, `all-events.json`: accepted in 169.622s, two rounds, original 14-test receipt/source fingerprint unchanged. Inputs and transport failure were test injections; six successful Grok reads were real. Sol medium backup and Astra medium reviewer completed. Initial `recover171` was a driver setup mistake and is not counted as acceptance.
- `budget172b/qualification-verification.json`, `verified-tool-results.json`, `initial-owner.json`, `observation.json`: Sol chose 5,000 output tokens after preview at 16K; real request estimate 7,980. Two pending polls triggered `workflow_wait`, then a terminal notification resumed the owner and was delivered.
- **The repository assessment did not pass.** Qwen made no real tool calls, only textual markup. Grok reviewer reached 300s after 64 prepared calls, with no verdict. The owner explicitly reported failure. Zero repair rounds were permitted. Do not infer successful local inspection or independent approval from the worker's scheduler status `completed`.
- `budget172/`: Grok lead spent eight turns/26 discovery calls and never created a workflow. No local inference occurred. Do not repeat it for this audit.
- Final GET-query parsing was edited after the live process imported the service; that transport branch has focused test evidence, not live evidence. Final diagnostic retention likewise has focused tests; the live recovery does not qualify all final diagnostic bytes.
- API metadata initially failed two tests before our new example. `api-metadata-preexisting-diff.json` and `api-metadata-refresh.json` trace the old drift to C107/C108 examples and C110 schema. Only generated OpenAPI/manifest files were refreshed; the two failing tests now pass. No broader contract rewrite.
- Copied fixture labels in some driver records still say "fresh"/"planted bugs" or refer to earlier preflight tests. The actual live work here is read-only retained-code inspection; no new fixture test execution is claimed. Follow canonical tools/effects and the results description.

`verify_saved_evidence.py` performs offline assertions only. Other `live_*.py` scripts are one-time records, not rerun instructions. `evidence-manifest.json` fingerprints the evidence and this handoff. No credentials are included.

## Next queue after this audit

Stay on core harness B09-03. Start from saved Qwen tool-markup and Grok repeated-read/discovery traces; determine root causes before another model call or fix. Do not execute text as tool calls, blindly increase limits, add another round of generic advice, or claim broader model-owned route/recovery qualification. C170 is live-proven for its narrow condition, not all polling patterns. Installation/backup/native delivery and broader app work remain parked.

Use targeted behavioral tests for actual changes; include `test_workflow_failure_recovery.py` if recovery/routing changes. No repeated successful suite/build/model run solely for an audit. Preserve permission/privacy/effect checks and portability. Keep the canonical ledger coherent and do not silently rewrite previous receipts; record any new audit fixes as new receipts with hashes. Prefer a combined review, not another per-file back-and-forth.

## Stopped state

No active operation needs resuming. Independent cleanup confirms no temporary CLI credential copies, owned LM Studio models or owned processes. AR WSL is stopped; Omni remains running. 3090 is free (6 MiB, 0%); the user's 3060 workload was left alone. Guardian was not started. Retained immutable fixtures/state are available for audit. B09-03 stays open; this is an audit checkpoint, not a 10/10 harness claim.
