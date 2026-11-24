# Claude audit: harness C225–C229

2026-09-30. This audits `2026-09-30-HARNESS-C225-C229-CLAUDE-HANDOFF.md`, covering:
- C226: the recorded author identity;
- C227: the Grok negative control;
- C228: lead-owned plan correction and completion;
- C229: recorded attempt identities.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run.
- I did one `pytest --collect-only` (no execution, no bytecode, no cache) to confirm which files the final 40-case run covered.
- No source changes. The ledger and Codex's evidence are unchanged.

## Verdict

- **No defects found; no changes made.**
- **Identity.**
  - All 16 files match `final-source-identities.json`.
  - `workflow_failure_recovery.py` chains C223 → C226 → C229. Both saved originals match their before-hashes, and all four ledger rows (two source files and two new tests) match.
  - The 15-file live set equals C223's final set plus the C226 changes, so both live runs used C226 bytes.
  - `pyproject.toml` is unchanged, and the C225–C229 rows are unique.
  - C225 cites my C222–C224 report at its exact hash (`5c91365a…`).
- **Earlier fixes survive.** My C168 guard, the C221 sort and the C223 wording are all intact.
- **Line endings.** LF only. Both steps have 0 changed endings on unchanged lines (53 and 40 added LF lines), and the new tests are LF.
- **Evidence manifest:** 53/53 re-hash. Lint is clean.
- **Tested bytes.**
  - **C229 source** (01:31:09.1) was covered by the 40-case run, which ended 01:32:27.7 after 77.13 s, so the session began after the save.
  - **What the 40 cases were.** Collection gives exactly 40 for the four files named:
    - attempt identity: 2;
    - author identity: 8;
    - failure recovery;
    - sequential preview.
  - **The C226 preview-only cases** weren't rerun. C229 changed only `plan`, so that is correct.
  - **Before-fix logs.** `regressions-before.txt` (2 failed) and `attempt-regressions-before-final.txt` (2 failed) show the defects on the old code.

## C226 code review: recorded author

- **`recorded_output_route`: checks exact identity, fails closed.**
  - The receipt must equal the operation's saved output.
  - That workload and attempt must have exactly one `recursive.model.accepted` and one `recursive.model.completed`.
  - Role and phase must match, the route must have the four non-empty fields, the result's `response_sha256` must equal the receipt's `model_result_sha256`, and the result's provider, origin, model and privacy must equal the admitted route.
  - It makes no live lookup; the test replaces `resolve` with an assertion to prove that.
- **The `/v1` question.** `ModelRoute.endpoint` keeps the path, but `_review_identity` uses the `endpoint_origin` property on both sides. The recorded origin and a live `…/v1` endpoint therefore compare as the same origin, so the "`/v1` assertion" really was only a test mistake.
- **Scope in `plan`.**
  - Only completed workers kept in this round, or carried from earlier rounds and not rescheduled, use recorded identity.
  - A failed or rescheduled worker uses its prospective current route.
  - `assignment_identity` checks the receipt's workload, capsule, role and phase against the spec.
- **Errors.** They are `ValueError` or `KeyError`, which the caller (`orchestration_workflow.py:1179`) turns into `model_recovery_blocked:<reason>`. Nothing crashes or is accepted.

## C229 code review: recorded attempts

- **`plan` sees the failing round.** It receives `journal.snapshot()['rounds']` including the failing round, so `attempted_identities(...)[-1]` is the failed attempt's own admitted route.
- **Checks on each admission.** Role and phase must match the spec for that round, `attempt` must be an integer of at least 1, and the four route fields must be valid.
  - If a model started or completed without an admission record, it is refused (`recorded_attempt_route_missing`).
  - If no model was admitted at all, the existing configured-route check is kept.
- **Retry now requires the same model.** A retry needs the live route to have the **same** identity as the failed attempt. Prior retries are compared by all their recorded identities.
- **Exclusions.** The exclusion list is built from every recorded identity of every used capsule, so an alias can't bring back an exhausted model.
- **Efficiency.** Each operation stream is read once per plan.
- **Limits of the change.** Nothing is rewritten, committed decisions are honoured, and prospective candidates still use live metadata.
- **Tests.** Both real-workflow cases end `recovery_candidates_exhausted` with zero alias requests:
  - exhausted output;
  - a transient failure with `retry_once` after rebinding.

## C227 negative control (verified from saved exports)

**Criteria timing.** `negative-acceptance.json` (01:14:47) predates Grok's first call (01:15:12). The defective note hashes to `d01f2502…`, as declared.

**The verdict.** Grok read the full file and **rejected** the note, citing `evidence_sha256` = `[d01f2502…]`, with two blocking findings that match the planted defects exactly:
- it drains `pending` before sorting and slicing, so paging does not bound traversal;
- the cursor uses strict `>`, so the returned `next_after_path` is passed back unchanged.

Its extra byte-bound suggestion is also correct. The workflow blocked with `repair_budget_exhausted` (repair rounds 0), as designed.

**Blinding.** The acceptance file and the word "defect" never reached Grok. The fixture's model name (`deliberate-bad-note`) appears only in the fixture's own model events.
- However, the reviewer's evidence includes the worker assignment, whose agent is named **`fixture-worker`**. That name signals a test, though not that the answer is wrong.
- Future negative controls should use neutral agent and workflow names.

## C228 lead run (verified from saved exports)

**Lead (Astra).**
1. Read fleet routes and examples.
2. Created four agents.
3. Previewed with Astra backups for both roles. The result was `fallback_combinations: conflicts (1)`.
4. Previewed again with the reviewer backup removed and `retry_once: true` (`not_configured`).
5. Created the workflow.
6. **Run**, on turn 6 of 8.
7. Replied that the workflow had started.

There were no schema lookups and no tool failures. The durable run is `run-cursor-example228`.

**Workers and review.**
- **Qwen.** Two reads, then 5,151 prompt + 6,144 completion tokens, ending `length` with an empty answer. About 10.7K of context was still free; the lead's ceiling was the binding limit.
- **Astra fallback.** Automatic, one read, 2,107 characters (`fbb9964e…`).
- **Grok.** One read, then approval of `fbb9964e…` (`71f3d01a…`) after 123.4 s and 8,738 completion tokens, under the driver's 240 s limit.
- **Outcome.** `reviews_accepted`, 285.16 s after the run request, and delivered.

**Quality, checked against the source myself.** The example is correct and correctly labelled as not executed:
- the call matches the function's signature;
- the cursor is reused unchanged and iteration stops on `has_more`, not on a short page;
- the 32 KiB trimming recomputes the continuation, and while `has_more` is true the page is never empty;
- the full scan and sort cost is stated;
- the no-loss, no-snapshot and exactly-once limits are stated.

Grok's review walks the actual branches, and the lead's final report is accurate.

**Cleanup.** It is consistent: the owned model is unloaded, the 3090 is at 6 MiB, Omni is the only running WSL distro, the guardian was not started, and there were no builds, installs or downloads.

## Wording point (evidence unaffected)

**The plan correction was prompted.** The owner prompt told the lead to "Preview … backup independence, including backup combinations and shared recovery/repair rounds, before committing". It also gave the 3,700 and 5,120-token observations.
- The `operator_constraints` list in `qualification.json` omits both.
- So C228 shows that the lead **acts correctly on the combination warning when asked to check it**, which is useful. It does not show that the lead checks unprompted.
- The first plan, Astra for both backups, came despite that instruction, and the preview then did its job.

## Observations for the next slice (no change)

1. **LM Studio identity is per loaded instance, not per model.** Recorded and live LM Studio routes name the instance (`ar-lms-<random>`), not the model key (`qwen3.8-27b`). Under C226/C229 this has two effects:
   - A same-model **retry** after an unload or reload is refused, because the instance ID changed. That is safe but loses an option.
   - An **alias** of the same model loaded as a new instance counts as a different model. It would not be excluded after exhausting output, and it would count as independent for review.

   This is pre-existing in the identity rule, not introduced here. If local backups or local reviewers are ever used, include the LM Studio model key in the identity.
2. **Local sizing has consistent evidence now.** Two runs exhausted with plenty of context free: 5,120 of about 9.8K available in C220, and 6,144 of about 10.7K in C228. The limit is the reply allowance, which reasoning consumes, not the context.
   - Codex's decision not to keep raising limits blindly is right. The qualified small-inspection lane (C218) is the reliable path for now.
3. **The negative control was an easy case.** Both planted errors contradict one or two obvious lines. A later control with subtler errors would test Grok more strongly, for example:
   - the ordering of the excluded-directory check;
   - the case of at most one row when the response is too large.

   Neutral names should be used too (point above).
4. **Grok's review cost is steady and high.** It used 8,738 completion tokens and 123 s for a roughly 1.8K-character verdict (C228), against 7,680 and 99 s in C218. The 240 s bound has now worked twice; 180 s failed once (C220).

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence. The collect-only check wrote no files.
