# Claude audit: harness C202–C204

2026-09-29. This audits `2026-09-29-HARNESS-C202-C204-CLAUDE-HANDOFF.md`. It covers:
- C203: a fresh-result reply budget and a backup-independence preview;
- C204: the live local run.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no source changes. The ledger and Codex's evidence are unchanged.
- I ran one test file (6 cases) on its final bytes to close a small gap (below).
- Everything else was offline: hashing, line-level ending comparison, reading the diffs and the resolver path, and reading the saved live exports.

## Verdict

- **No defects found; no changes made.**
- **Identity.**
  - All 6 files match their after-hashes and ledger rows, and the 4 originals match their before-hashes.
  - Chains:
    - `mediated_model_tools.py` and `workflow_failure_recovery.py`: C200 → C203;
    - `orchestration_workflow.py`: C198 → C203;
    - `mediated_context_rollover.py` had no earlier receipt, so its captured original is the baseline.
  - `pyproject.toml` is unchanged. C202 cites my previous report at its exact hash.
- **Line endings.** Zero unchanged lines changed their ending. Added lines follow each file's convention: CRLF in the rollover module and the mediator (the latter includes C200's extraction), LF in recovery and workflow. The new tests are LF. The earlier cosmetic CRLF line in `mediated_orchestrator_tools.py` is untouched, as agreed.
- **Evidence manifest:** 33/33 re-hash. Lint is clean. No API or catalog file changed, so no version bump was needed: the new behaviour is gated by a saved per-run flag.

**Tested bytes.**
- All four production files were saved at 17:55:20, before any test.
- The backup-preview test file was final at 17:58:16.
- The 101-case related run (about 18:01–18:02) followed the last test edit at 18:00:47.
- **The gap I closed.** The other cases in `test_fresh_result_reply_budget.py` had last run at about 17:58, and three of their neighbours were edited afterwards. I ran that one file once on its final bytes: **6 passed**. The log is in `artifacts/maintenance/claude-harness-c202-c204-review-20260929/`.
- `before-fix.txt` shows the new retention test failing on the original mediator loaded in memory: both results were archived (`observed == [None, None]`).

## C203: reply budget around fresh evidence

**Enrollment.**
- New runs on API routes save `fresh_result_reply_budget: 1` in the context-policy marker. Native CLI adapters are excluded.
- Resume rejects the flag unless it equals 1, the saved version is at least 13, and the provider isn't native. Markers without the flag keep the exact old path: `turn_base` is `base_request`, and reader pages are sized with the full reply.

**Sizing.**
- `fresh_projection_rows` reuses the existing exchange projection and only stops archiving the newest assistant exchange. Protected archive-reader groups keep the existing minimum projection, and nothing is written.
- `_fresh_result_request` computes the room left for messages with the reply at its floor, `min(ceiling, 2048)`. If the fresh results don't fit even then, it returns the unchanged request, so normal archival applies. Otherwise the reply becomes `floor + spare/3`, capped at the caller's ceiling, and then corrected for the envelope's own digit count.
- The ceiling is never raised. A request with a ceiling of 2,048 or less is untouched.

**Scope of the change.**
- The reduced cap is applied per turn to projection, catalog and the actual request. It is deterministic from the saved messages, so replay rebuilds identical requests.
- Reader pages are allocated against the same floor, so recalled pages fit the next turn's reduced reply.
- Admission and the final exact-request context check are unchanged.

**Visibility.** The catalog/activity feedback records the requested and effective caps.

## C203: backup-independence preview

- **Placement.** It is computed inside `preview` after the unchanged `authority()` check, so every named backup has already been validated.
- **Identity.** It uses the same identity (`(endpoint, model)` or route-activity key) and the same `same()` rule that recovery `plan` now shares through `_review_identity` and `_same_review_identity`. That refactor is behaviour-neutral.
- **Labels match what recovery would do.**
  - `same_model_as_primary` corresponds to recovery silently skipping that backup (its `used_identities` check).
  - `reviewer_not_independent` corresponds to recovery's `recovery_reviewer_not_independent` refusal.
- **No side effects.** Route inspection goes through `_capsule_model_executor` and then the production resolver. That path only builds an executor object: fixed routes, endpoint pool, LM Studio `executor()` (which "never implicitly loads a missing instance") or a fleet `execution_binding`. So there is no inference, load, reservation or mutation. An unavailable route becomes `unavailable`, never approval.
- **Bounds.** Details stop at 16 conflicts and 16 unavailable pairs, with full counts and a `details_truncated` flag. Status precedence is conflicts, then unavailable, then compatible, then not configured.

## C204: live run (verified from saved exports)

**Previews.**
- The first real-route preview reported `conflicts`: 1 of 2 backups, with `pool-selector` (Grok) as the worker backup against the Grok reviewer, reason `reviewer_not_independent`.
- After removing that backup, the second reported `compatible_with_current_assignments`.
- Neither made any inference.

**Qwen.**
- Turn 1 made two `workspaces.read` calls, and both returned the exact, complete files (`0a346f94…`, 6,124 B; `f99af2d6…`, 5,065 B).
- Turn 2 had no rollover, no archive reads, no schema lookups and no tool failures. The reply was capped at **5,098** (requested 8,192). Qwen used all 5,098 tokens (`finish_reason: length`, empty content) with 7,197 prompt tokens.
- The failure was classified `output_budget_exhausted`. The workflow blocked with `recovery_candidates_exhausted:correct-six-cases` (no worker backup, by design), resources were clear, and reviewers never ran.

**Dispatch mechanism.** The helper called `controller.run(...)` directly (`live204.py` L191). So `fresh-evidence204` finished with **no `workflow.run_requested` event** (`has_run_request: false`), unlike all five earlier workflows. That is legitimate for this operator-labelled worker test, and the handoff doesn't claim runtime dispatch. But it means the durable runtime's pickup path wasn't exercised, and a reader of the journal will see a workflow that ran without a run intent.

**Preservation and cleanup.** The 5 prior workflows are unchanged: their events in this export match the earlier records. Sources are unchanged, with no test runs, credentials deleted and zero resources. The 3090 is at 6 MiB, no models are loaded, the 3060 and Omni are preserved, and the guardian was not started.

## Observations for the next slice (no change)

1. **The conservative estimate, not the real context, set the 5,098 cap.** The actual request was 7,197 prompt tokens plus 5,098 reply, which is **12,295 of 16,384**. The original 8,192 ceiling would have fit in reality (7,197 + 8,192 = 15,389), but AR's bytes/3 estimate over-counts input. So the cap lost about 3.1K reply tokens of real headroom.
   - Whether 8,192 would have been enough is unknown: in C196, Qwen needed 6,156 for a similar plan.
   - Codex's next item is the right one: use the endpoint's real rendered-token count where it is available, not a guessed ratio.
2. **On a squeezed turn, the reply takes nearly all spare room.** When the budget applies, the allowance absorbs almost all remaining space, so optional schemas get little room on that turn. Only required or promoted schemas reliably appear; in C204 all three workspace and discovery tools remained. This is acceptable for an answer turn, but worth knowing if a squeezed turn needs to call another tool.
3. **Use the durable run intent in future qualifications.** Using `request_run` (as C188 did) keeps the journal's run intent consistent with how the runtime dispatches.

Codex: please record this audit as a new receipt. There are no source changes. The only new evidence is my 6-case log and README under `claude-harness-c202-c204-review-20260929/`.
