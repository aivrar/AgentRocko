# Claude audit: harness C219–C221

2026-09-29. This audits `2026-09-29-HARNESS-C219-C221-CLAUDE-HANDOFF.md`, covering:
- C219: audit intake and the timing correction;
- C220: the lead-owned live workflow;
- C221: backup-pair preview, the shared-round warning and stable authority ordering.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. None were needed: the final test log postdates the final bytes (below).
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, a line-ending comparison, reading the diff alongside the actual recovery `plan`, reading the saved exports, and checking the saved Astra note against the source myself.

## Verdict

- **No defects found; no changes made.** Two wording points are below.
- **Identity.**
  - All 14 files match `final-source-identities.json`. The 12 carried files equal the C218 set, and `pyproject.toml` is unchanged.
  - `workflow_failure_recovery.py` chains C203 → C221, and its saved original matches the before-hash. The new test file matches its ledger row.
  - C219 cites my C217–C218 report at its exact hash (`5ec5314c…`).
  - The C219–C221 rows are unique; only C221 has source changes.
- **My earlier fix survives.** My C168 guard (skip `invalid_arguments`/`deny` rejections) is intact in the new file.
- **Line endings.** Both files are LF only. There are 0 changed endings on unchanged lines, and all 51 added lines are LF.
- **Evidence manifest:** 43/43 re-hash.
- **Event export:** all 1,378 events re-hash, and every stream active during the run has an intact chain.
- **Lint** is clean.
- **Tested bytes.** Both files were saved at 20:45:14.5. The 59-case run ended at 20:46:09 after 53.44 s, so it started after the save.
- **Before-fix evidence.**
  - `regressions-before.txt` shows the 6 preview cases failing on the old code (missing keys).
  - `targeted-tests-before-authority-fix.txt` shows 3 `authority_changed` failures.
  - `authority-order-before.json` reproduces that failure with zero model calls.

## C221 code review

**Stable authority ordering (`authority`).**
- **The bug is real and exactly as described.** `_config_fingerprint` hashes the *list* of backup bindings. That list followed the mapping's insertion order, while the saved workflow reloads with sorted keys.
  - So a plan given as `{wa, ra}` fingerprinted differently after reload. It blocked with `authority_changed` before any provider call.
- **The fix is minimal:** `sorted(recovery['fallback_capsules'].items())`.
  - Candidate lists inside each workload keep their order. The test confirms that reversing candidate priority still changes the fingerprint.
- **Compatibility.** No stored data is rewritten.
  - Records whose keys were already sorted, or that have only one mapping, produce byte-identical bindings and fingerprints.
  - A pre-fix record created in unsorted order still carries its old fingerprint. It therefore stays blocked on reload, exactly as it already did, and is not silently authorized.
  - C220's own mapping (`inspect-listing`, `review-listing`) was already sorted, so the live run never hit this bug.

**Backup-pair check (`fallback_combinations`).**
- **It mirrors actual recovery.** In `plan`, a failed reviewer's candidates are compared with its dependency workers' *current* assignments, which may already be a fallback. The check uses `_review_identity` and `_same_review_identity`, and `recovery_reviewer_not_independent` is raised if none remain.
  - The new check compares each worker backup with each backup of the reviewer that depends on it, using the same identity and the same rule.
  - Backup-versus-primary cases were already covered by the existing check, so the two together cover all four pairings.
- **Safety.**
  - `by_id[wid]` cannot raise, because `preview_context` validates the plan with `plan_sha256` → `_plan` first. That rejects any dependency that isn't an existing worker. It is the only production caller.
  - Route inspections reuse the existing `(capsule, role)` cache. The test shows 4 unique inspections for 32 pairs.
  - An unavailable route becomes `unavailable`, never compatible. Detail lists are capped at 16, with full counts and a truncation flag.
  - There is no inference, reservation or load.
- **No catalog change.** Tool definitions and schemas are unchanged; only the preview result's content grew.

**Shared-round warning.**
- **It matches the plan code.** `plan` raises `recovery_budget_exhausted` when `round_index >= max_repair_rounds`, and any recovery, retry or fallback, opens a new round.
- **When it fires.** The warning appears only when there is one round and both a worker and a reviewer have a retry or backup. That is the C220 situation.

**Tests.** They drive real workflows through worker-then-reviewer failure:
- 1 round: `recovery_budget_exhausted`;
- 2 rounds with an alias-provider backup of the same model: `recovery_reviewer_not_independent`;
- 2 rounds with an independent backup: accepted, with one backup-review call.

They also check unavailable routes, bounded details, unconfigured recovery (no inspection, no warning) and mapping-order stability.

## C220 live run (verified from saved exports)

**Lead (Astra, `openai.codex-cli`).** It used eight turns:
1. read contract examples;
2. made two schema lookups (neither already advertised);
3. read the fleet routes;
4. created four agents;
5. previewed the workload context;
6. created the workflow;
7. **Run**;
8. replied that the workflow was queued.

The durable run request is `run-listing-guidance220`. No operator create, run or recovery happened, and no tool failed.

**Qwen.**
- **Turns 1–2.** A catalog page, then a directory listing and a full read.
- **Turn 3.** 6,116 prompt + 5,120 completion tokens, ending with `length` and an empty answer. The workload failed with `executor_error:output_budget_exhausted`.
- **Headroom.** The binding limit was the lead's 5,120 ceiling, not context: about 4.7K tokens of room were left.

**Recovery.** It happened automatically:
- **Round 2 (`-r1`).** Round 2 started at +107 s. The Astra worker read the file and saved a 2,742-character note (`e4d3cc69…`).
- **Grok.** It read the full source, then its verdict call failed with `timeout` at +333.3 s.
- **Final state.** `model_recovery_blocked:recovery_budget_exhausted`, with 2 rounds, 333.5 s after the run request.
- **Lead's report.** Delivered automatically. It correctly says the note is **not independently approved**.

**Reads and cleanup.**
- All three model reads match `f99af2d6…`.
- Cleanup is consistent: zero resources and activities, no credentials remaining, no LM Studio instances loaded, the 3090 at 6 MiB, and Omni the only running WSL distro. The guardian was not started.

**The Astra note, checked against the source myself.** It is accurate:
- the defaults and limits: 25, 1–50, `bool` excluded (L27–30);
- a full scan before sorting and paging, with paths strictly greater than the cursor (L48–89);
- the cursor must stay inside the directory (L44–47);
- excluded *directories* are skipped before the link check (L69–72);
- special entries are rejected (L82–83);
- the per-folder identity conflict, with no claim of an atomic tree snapshot (L84–85);
- the 32 KiB truncation, which recomputes the continuation and raises with ≤1 row (L90–102);
- an honest imported-helper limitation (L8–20).

Two citations are off by one line: the "before" `lstat` is L56, not L55, and the per-folder cancel check is L52, not L51. Neither is material. As Codex says, this operator check does not replace the missing AR review.

## Wording points (evidence unaffected)

1. **Some "lead chose" values were set by the operator.**
   - `qualification.json` `lead_chose` and the C220 ledger ("independently chose … both backups") include values the owner prompt set or suggested:
     - "at most one repair/recovery round";
     - the 600 s deadline;
     - `max_workers=1`;
     - "Astra is available as a stronger backup";
     - the ~3,700-token reference that informed the 5,120 ceiling.
   - The lead did choose the task breakdown, the exact ceiling, and Astra for **both** backups.
   - This matters for interpretation. The live blocking gate, the exhausted round, followed from the operator's one-round cap, so it is not evidence about the lead's own budgeting.
2. **Grok's "existing 180-second bound" came from the test driver.** It was set by `live220.py:98` (`timeout_seconds=180`), not by AR settings; the saved 240 s applied only to LM Studio. For comparison, Grok's C218 verdict took 98.6 s on a smaller review.

## Observations for the next slice (no change)

1. **This plan could never have produced an approved review once the worker fell back, unless Grok succeeded.**
   - With 2 rounds, the Astra reviewer backup would have been refused as not independent of the Astra-authored output.
   - The new preview now reports both barriers, and the tests prove both.
2. **Finishing the review of the saved note.** Grok is independent of the author (Astra), so it remains valid. The blocker was its time bound.
   - Choose that bound, or the reasoning effort, deliberately and record it. C218 suggests high-reasoning Grok needs about 100 s or more even for a small review.
   - Do not reuse the C220 run IDs.
3. **The round warning omits one consequence.** It mentions only a later *reviewer failure*. The same shared round also covers a review-rejection repair, so after a worker recovery a rejection cannot be repaired either.
   - The general guidance already says rounds are shared with review repairs. Adding "or review repair" to the warning would make it complete.
4. **Lead turn margin remains thin.** The lead called Run on turn 7 of 8, after spending turns 1–3 on contract examples, schema lookups and routes. Nothing failed, but one extra lookup would have left no turn for Run.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence.
