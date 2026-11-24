# Six harness gaps: implementation and qualification

User-authorized scope: work through autonomous continuation, evidence-backed review, local-worker task sizing, browser efficiency, free-route resilience and enforceable per-worker file boundaries. Preserve C1235's sealed game/evidence. No new inference engines, broad refactor, app build, paid API fallback or model-specific patching. Use 6.1 Sol for GPT work. No subagents or shadow-auditor messaging in this run.

Evidence packet: `artifacts/maintenance/harness-six-gaps-20261018/`.

## Approach

1. Reuse existing finite Full auto/notification budgets and canonical task origin. Fix missing coverage rather than introduce unbounded continuation or renew effect/write allowances. An ordinary response may still finish when the job is actually complete or needs user input.
2. Bind coding assignments to exact file scopes. Enforce the scope at the real write boundary under the existing outer workspace grant; reject conflicting concurrent scopes. This also supplies concrete inputs for review and sizing.
3. Require host-verifiable source evidence for scoped coding approvals. Do not equate a fresh read count with correctness: preserve exact hashes, full-file coverage and existing behavior-test receipts, and keep old unscoped saved runs unchanged.
4. Show practical worker sizing information using actual route limits/file metadata and the existing context calculation. Keep tasks smaller and escalation finite; do not special-case Qwen or silently raise reply/turn limits.
5. Make browser action-plus-observation a bounded native operation so a model need not spend a separate round and approval merely observing each action. Preserve action receipts if the observation fails. Add narrowly scoped optional browser permission for a task if it can be safely expressed through existing grants; no unrestricted authenticated browsing or arbitrary JavaScript.
6. Check practical free-route budgets and cooldown/fallback/re-entry using existing routing/recovery. Keep account budgets distinct from context length. Never burn remote quotas deliberately; use controlled protocol failures for exhaustion qualification and disclose them separately from real hosted/local calls.

## Verification

Use necessary regression tests at the affected boundaries: replay/expiry/revocation, cross-worker write refusal, unsupported review approval, small versus large context, committed browser action with failed observation, exhausted free pool plus local backup and cooldown return. Run relevant groups after final edits; avoid unchanged broad suites.

Then one bounded source-UI qualification, visibly open, combining a small scoped local worker, distinct hosted/CLI review and actual model-operated browser acceptance. Stop a failing model approach after positive evidence that it is not converging; retain saved work and escalate under existing authority. Operator setup errors/assistance remain explicit. Self-audit significant changes and seal receipts at completion.

## Initial findings

- Full auto already grants a finite 24-turn/900-second owner work profile and preserves guidance on ordinary workflow completion. C1235's browser-only follow-ups used Approval guided, so some friction was test setup rather than a missing scheduler.
- Browser actions currently invalidate refs and return no updated snapshot; every action then needs another model turn/read approval. Plain page keys were added in C1235, but older versioned hints remain narrow.
- Workspace write authorization currently checks the outer task's editable paths, not each assignment's subset.
- Free/trial routes already suppress capacity during a 429 cooldown and recover when it elapses. Stronger qualification and request-size-aware handling are needed; do not replace this with a second route scheduler.

## Completion — C1236

All six items have been implemented or qualified. Final verification: 130 Python tests and 212 UI tests passed; six generated API outputs reproduce exactly; 1,041 affected historical definitions across discovery 1..74 are unchanged. Earlier overlapping test counts are superseded by these final runs.

The visible source-UI qualification completed: the two-slot 32K Qwen worker made one scoped edit and passed the frozen six-case oracle once; a distinct reviewer inspected and approved; the lead resumed automatically into real browser controls. After a punctuation-key correction and a stale operator preview-helper restart, the final browser-only follow-up passed. Accepted coding work was not rerun. All managed resources and listeners are released; isolated credentials are absent.

The final report records setup assistance, follow-ups, retained Windows cache and the limits of real-provider quota and larger-model/task qualification. No app build or installation was performed. See [2026-10-18-HARNESS-SIX-GAPS-RESULT.md](2026-10-18-HARNESS-SIX-GAPS-RESULT.md) and the packet's README, self-audit and manifest for the authoritative outcome.
