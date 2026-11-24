# Claude audit: harness C134–C135

2026-09-28. This audits `2026-09-28-HARNESS-C135-CLAUDE-AUDIT-HANDOFF.md` and the unaudited C134 slice it builds on: the host-verified copy ID (C134) and the exact grant snapshot (C135) in delegated workflow prompts.

**Scope and rules followed:**
- No build, install, activation, model call, WSL start, compile or download.
- No source changes. The ledger, handoffs and live evidence are unchanged, and no historical script was rerun.

## Verdict

- **No defects found; no changes made.**
- **Identity checks:**
  - all 5 C135 files match their after-hashes, and the saved originals match their before-hashes;
  - C134's after-hashes chain exactly into C135's before-hashes, and `workspace_session_bindings.py` still matches C134;
  - all are LF;
  - `pyproject.toml` is still `2a7c5871…`;
  - my C129 guardian fix is still present (`070177dc…`, `586afab4…`).

## Verified

1. **Neither slice grants authority.**
   - The copy ID and the grant snapshot are data in the prompt only.
   - Every write and test still goes through `_authorize`, unchanged. It checks role, origin, the canonical event, prompt hash, revocation, expiry (including the continuation root's), copy and shared attempt limits, and exact command equality.
   - Reviewers are still denied effects.
   - No command is rewritten or normalized.
2. **The snapshot matches the enforcement rules.**
   - `assignment_context` uses the same origin and grant history, the same ordering and prompt-hash test, and the same copy-root comparison as `_authorize`.
   - Other copies and ungranted or manual tasks get nothing.
   - It only reads: nothing is appended, renewed or reserved.
   - Its instruction fields (`runtime`, `arguments`, `timeout_seconds`, `experiment_id`, `run_id`) match the real `run_tests` schema.
3. **A time-dependent prompt is safe here.**
   - A replay is refused unless the request hash is identical. The concern was that a re-sent attempt would build a different prompt once the grant expired or was revoked, and be refused.
   - The operation graph never re-runs a workload under the same attempt number: admission increments it, and there is no transition from running back to admitted.
   - An interrupted attempt is marked indeterminate rather than re-sent.
   - Nested waits save the original prompt as an artifact.
4. **Size and failure modes:**
   - The payload is covered by the existing final byte bound, and grant options are already capped at 32 KiB when granted.
   - The workspace lookups add no new failure point, because mediated dispatch already resolves the same copy root.
   - The added reads are small SQLite lookups next to multi-second model calls, so they aren't worth optimizing.
5. **Tests:**
   - The new cases use temporary stores and fake providers.
   - The corrected fixture now appends a real changed canonical event rather than altering a hashed one.
   - The two other grant test files (`test_task_audit_followups`, `test_task_chat_concurrency`) test chat-level grants, not workflow dispatch, so they're unaffected.
   - Nothing needed rerunning.
6. **C135's live diagnosis is correct.**
   - `orchestrator_application_services.py:791` reserves the capsule for a model's `create` before the create request's own field check (`:1064`) and `create_conversation`'s kind check.
   - `reserve_capsule` then permanently fingerprints the whole first payload.
   - The saved events show the reservation, then the kind error, then two "reservation changed" errors.
   - Creating an already existing capsule (the pre-supplied `local-worker`) also uses up a reservation slot before any collision check.

## Observations (no change)

1. **For Codex's next fix:** run the full create validation before `reserve_capsule`, and reserve immediately before the durable create. That covers fields, the conversation options against the capsule kind, and an existing capsule (refuse, or accept an exact retry).
   - Keep fingerprint equality for true retries.
   - Keep the reservation for anything that might already have taken effect.
2. **The snapshot shows `active` from the grant alone.** Effects can also be refused when the workflow continuation root expires. The root normally outlives the grant, so this is advisory only.
3. **The snapshot gives the totals of the shared limits, not how many are used.** If workers start wasting attempts, add `writes_used` and `runs_used` (already computed by `status()`). Not needed now.

Codex: please record this as a new receipt. C135 still needs its live command path qualified once the create-admission fix lands.
