# Harness C189-C191: bounded discovery reuse

Core harness only. Source checkpoint for independent review; no build, installation, activation, native compilation, downloads, live models, WSL or LM Studio in this slice. No credentials or user workloads were touched. All test processes finished.

## Read first and current authority

- [Current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), active item B09-03.
- [Canonical receipts and item state](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Harness intake and remaining research](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md), [research map](side_auditor/FINDINGS_MAP.md).
- [Accepted Claude C182-C188 audit](2026-09-29-CLAUDE-HARNESS-C182-C188-COMBINED-AUDIT.md).
- [Previous combined handoff](2026-09-29-HARNESS-C182-C188-COMBINED-CLAUDE-HANDOFF.md).
- Evidence directory: `artifacts/maintenance/harness-discovery-reuse-20260929/`.

User rules remain: direct assistant changes to the harness, simple robust code, portability, efficient resource use, meaningful targeted tests, no unrelated installation/creative work, and no app build without permission. Audit a coherent slice without repeating successful models or unrelated suites.

## C189: audit acceptance

The clean audit is recorded. Offline verification matched two final C187 source files, their originals, all 59 previous evidence files, and unchanged `pyproject.toml`. There were no audit fixes to absorb. See `audit-acceptance.json`.

The new diagnosis is accepted: C188's lead consumed parts of five turns rereading five schemas from earlier in the same conversation. It reached the final tool-free turn before Run. This is separate from permission, provider availability or Qwen's answer budget.

## C190: bounded recent-tool preferences

Conversation projection retains chat text, while the mediator's schema promotion was scoped to one request. The fix makes recently used tool definitions available again without importing old schema bodies or tool results.

1. For a new mediated chat request, the fabric reads at most three completed model executions from that capsule's conversation. For each, it reads at most 64 prepared and 64 successful tool records through the existing verified, indexed event-store reader. It never scans all sessions or the execution archive.
2. Only successfully completed, allowed invocations contribute hints. Schema lookups contribute the requested tool ID/name; failed lookups do not. The result is capped at 12 distinct preferences. Malformed old invocation data is skipped. An unreadable old operation falls back to ordinary discovery with a warning.
3. The mediator resolves those names against the **current routed catalog**, discards unavailable names, and snapshots only the IDs in the existing per-run context-policy event. Definitions always come from the current registry; this cannot import another role's permissions or outdated schemas.
4. Those IDs get priority on the normal optional schema page. An exact tool name in the current request outranks unrelated history. Existing page size, 24 KiB optional target, actual encoded context checks, output reservation and required-schema rules are unchanged. A large preferred schema can be omitted; it is never forced into a small context.
5. A short host note tells the model to invoke already advertised definitions directly. Actual `tool.schema` calls remain available and are neither blocked nor silently answered from an old result. A completed attempt consumes the temporary preference, while ordinary in-turn schema retention still applies.
6. Resume uses the saved preference snapshot, not a new history scan. Completed replay still returns the saved outcome without inference. Old run markers lacking the field keep their previous requests and behavior. No tool catalog or routing-policy version changed; the optional saved marker explicitly controls the new per-run behavior. New turns in existing conversations can benefit.

The eight-turn lead limit, last tool-free turn, permissions, approval requirements, model output budgets and prepare-versus-Run boundary are unchanged. There is no implicit dispatch after the lead runs out of turns.

Production changes:

- `src/agent_rocko/orchestrator_fabric.py`: bounded conversation-specific lookup and composition callback.
- `src/agent_rocko/mediated_harness_composition.py`: passes that optional callback to the sole mediator.
- `src/agent_rocko/mediated_model_tools.py`: current-catalog filtering, persisted preference snapshot, optional ranking and saved host note.
- `tests/foundation/test_chat_tool_preferences.py`: seven behavioral cases using the real fabric/mediator with deterministic provider stand-ins.

## C191: truthful retry-only example

The `orchestrator-workload-context` example now states that its same-model retry covers transient failures only. Output/context exhaustion and malformed answers need an explicitly authorized backup. It points to `workloads_without_fallback`. Its example policy still grants only the stated retry, and does not invent backup agents or expand permission.

Changed `config/product/api-examples-v1.json` and regenerated the matching `contracts/product/agent-rocko-openapi-v1.json` and `agent-rocko-api-manifest-v1.json`. Both regenerate byte-identically. The notes remain within the existing 1,024-character validation bound.

## Verification and limits

**81 distinct focused cases passed:** seven new tests on final source, plus 74 existing cases covering saved turn limits, context rollover, discovery versions, recovery preview and phase discovery. No full suite. The 74 existing cases preceded the final recent-tool-only ranking refinements; those refinements were exercised by the final seven-case run. Unaffected suites were not repeated.

The new cases verify actual cross-chat collection, failed-lookup exclusion, conversation isolation, readable/current definitions in the first request, 8K/16K bounds, oversized-schema omission, explicit new-tool priority, write approval remaining mandatory, exact resume, completed replay, and fallback when optional old history is damaged.

Development corrections are retained honestly in the logs: the first integration run exposed a wrong call signature when deriving an operation stream; it now uses the existing operation authority. A new large-schema fixture initially omitted its type and exceeded the enum-count bound; the fixture was corrected. The new explicit-name case exposed sentence punctuation in selection tokens; the recent-preference path now handles the trailing period. An overlong draft example note was refused during API generation and shortened before regeneration. These were local, seconds-long checks, not model runs.

Ruff F is clean. Seven source/config/test/generated files have exact identities. All unchanged lines retain their original endings; `pyproject.toml` is unchanged. Five files trace to earlier receipts. The composition file has no prior source-change receipt, so its captured pre-edit original is the explicit baseline; the test file is new.

Evidence:

- `source-identities.json`, `source-chain-verification.json`, `line-ending-verification.json`, `source-verification.json`.
- `source.diff` covers human-readable source/config changes; generated one-line API documents are excluded from that diff and are verified by regeneration and hashes. All six existing originals are under `originals/`.
- `final-new-tests.txt` (7 passed), `regression-tests.txt` (74 passed), `lint.json` (empty findings).
- Earlier narrow runs: `new-tests.txt`, `chat-integration.txt`, `chat-integration-final.txt`, `small-context.txt`, `small-context-corrected.txt`, `preferences-final.txt`, `explicit-tool-corrected.txt`.
- `verify_source.py` documents the offline checks. `accept_audit.py`, `edit_source.py` and `record_checkpoint.py` are one-time records, **not scripts to rerun**. The initial edit script alone is not the final patch; use the final diff and identities.
- `evidence-manifest.json` freezes the handoff and supporting evidence after recording.

**No live reduction in discovery calls or autonomous dispatch is claimed yet.** The deterministic tests prove the definitions are available without a discovery call; a model can still choose to look them up again. No Grok, Qwen or reviewer work from C186/C188 was repeated.

## Next focused work after this audit

1. One bounded live lead continuation using the new preferences. Measure which schemas were advertised, redundant lookups, provider turns/tokens and whether an authorized workflow reaches Run with margin. Preserve the eight-turn limit and explicit Run authority. Stop the observer promptly if the lead finishes with a prepared-only workflow; do not repeat C188's idle waiting.
2. Then qualify the lead's own selection of local reasoning/answer allowance and an explicit recovery plan using `workload_context`. C188's 7,168 allowance was operator-selected, and its successful answer used fewer than 4,096 tokens; that remains insufficient proof of autonomous budgeting.
3. Preserve successful prior outputs and perform only new/missing work. Use Grok and local workers where appropriate, Codex as the authorized backup. Do not reload models merely to reread old successful evidence.

B09-03 remains open. Broader model-quality claims, unrelated donor completion and installed delivery are not closed by this slice. Installation backup, native guardian delivery, creatives and UI work remain parked during this core harness focus.
