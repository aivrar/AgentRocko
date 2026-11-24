# Harness C225-C229: recorded identities, review quality and autonomous recovery

2026-09-30. A larger, coherent core-harness batch is complete. No app build, install, activation, native compilation, package/model download or UI change.

Canonical status: [four-donor source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), backed by [work-ledger.json](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), active **B09-03**. Research remains in [side_auditor/START_HERE.md](side_auditor/START_HERE.md) and its findings map; current progress is appended to [HARNESS-AUDIT-INTAKE.md](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).

## What changed

| Receipt | Outcome |
|---|---|
| C225 | Accepted the clean C222-C224 audit; verified 14 source/test identities and 34 evidence entries. |
| C226 | Fixed real recovery independence errors after a completed fallback worker's route is rebound. |
| C227 | Grok correctly rejected two deliberately false source claims, with the expected reasoning. |
| C228 | The lead corrected a conflicting backup plan from the preview, dispatched normally and completed through automatic fallback plus independent Grok review. |
| C229 | Fixed the related failed-attempt identity bypass: aliases/rebinding cannot disguise a model already attempted, or turn a same-model retry into another model. |

Only one production file changed: `src/agent_rocko/workflow_failure_recovery.py`. Two meaningful regression files were added. No schemas, tool catalogs, settings, grants, role prompts or global limits changed. The existing C168 rejection-safety guard, C221 map sorting and C223 warning remain intact.

## C226: compare saved work with its recorded author

Claude's warning about the C224 helper led to a **real production recovery defect**, beyond that helper. The primary-route authorization fingerprint already catches a changed original primary. A completed fallback worker can have its route rebound without changing those primaries or the backup capsule's authority. Recovery was comparing the proposed reviewer with that worker's **current** model instead of the one that actually produced its saved result.

Two real-workflow regressions reproduced both directions before the fix:

- A reviewer using the actual author's model was allowed, and the workflow incorrectly reached accepted.
- A genuinely different reviewer was refused because the author's replacement route happened to match it.

`recorded_output_route` now checks the exact persisted output receipt, the matching capsule/operation/workload/attempt, its accepted route binding, and its completed model result. Scope, route fields and response identity must match; missing, malformed, ambiguous or mismatched evidence is refused. It performs no current-route lookup or model call. The recovery plan caches these recorded identities for completed workers retained across rounds. A previous version of a currently failed worker does not identify the next attempt.

`inspection_route` deliberately retains its existing behavior for **current authorization and prospective routing**. Making that function globally historical would hide primary route changes. Historical output identity has its own explicit path.

Verification: **67 targeted cases passed on final C226 bytes in 76.29 seconds**, including eight new cases. Six cases verify receipt integrity/no live lookup, alongside the two actual route-rebinding outcomes. The initial receipt tests mistakenly compared a full `/v1` endpoint with the recorded origin; that assertion was corrected to compare AR's actual identity rule. The final run and lint pass. This was a test assertion error, not a product failure.

## C227: Grok rejects known-bad work

Fresh isolated state: `/tmp/ar-review-quality227`. A controlled fixture worker returned a short note with two planted material errors:

1. Traversal supposedly stops once the page fills.
2. The cursor is supposedly inclusive, requiring clients to advance it themselves.

The expected defects, exact note hash and source hash were saved **before inference** in `negative-acceptance.json`. Grok received the normal review assignment and the note, not those acceptance criteria or a hint that the answer was deliberately defective. It had ordinary mediated read-only access to the full source.

Grok 4.6 **high reasoning**, with an explicitly chosen 240-second call limit, read the file and rejected both claims correctly: scanning precedes slicing, and the cursor uses strict `>` with the returned cursor reused unchanged. Its optional byte-limit suggestion also matches the source. The normal strict verdict binds the exact fixture-output hash.

- 65.367 seconds; two Grok calls; 50,219 reported tokens.
- One controlled fixture-worker call, **no worker or lead model**.
- A durable normal run request was recorded, then the public controller was driven synchronously. This isolates review quality; background owner delivery was not tested here.
- Repair rounds were deliberately zero. The workflow correctly blocked with `repair_budget_exhausted`; this is the expected successful rejection test, not a failed qualification.
- All owned resources/credentials cleared. No local model or GPU load.

This is one useful negative control. It does not prove universal reviewer quality, automatic repair, or that wording alone caused an improvement over C196. Unlike C196's summary-only input, this review had the exact evidence and full source.

## C228: lead-owned plan correction and completion

The actual lead chat received a narrower caller-example goal: iterate file-listing pages without loss/duplication, and explain scan cost. Operator constraints were the goal, read-only authority, Qwen inspection/Grok review preferences, the current 16K local route and a **900-second upper bound**. No operator-selected workloads, output ceiling, recovery count or dispatch was supplied.

The **Astra medium lead**:

1. Read fleet/examples and created its agents.
2. Previewed a plan with Astra backups for both worker and reviewer. The new combination check reported their conflict.
3. Removed the reviewer backup and previewed again before committing.
4. Chose a 6,144-token reply ceiling, one worker, two shared recovery rounds, transient retries and a 900-second deadline (at the operator's ceiling).
5. Created the workflow and called Run on **turn 6 of 8**, with no schema lookups, failed tools or operator dispatch.
6. Received completion and honestly reported the fallback and approval.

| Stage | Observation |
|---|---|
| Qwen | Full source read, then exhausted its lead-selected 6,144-token output allowance; 115.889 seconds. |
| Astra worker fallback | Automatically selected under the predeclared policy; full read and a correct caller example; 30.212 seconds. |
| Grok high review | Independently read the same full file, gave source-specific reasoning and approved the exact saved output; 135.100 seconds. |
| Workflow | Accepted, resources clear; **285.158 seconds** from Run to terminal state. |
| Full lead interaction | **528.644 seconds**, including planning and completion report. |
| Usage | 18 observed responses, 493,705 reported tokens, 521.182 summed provider seconds. Counts include repeated context, not a dollar-cost estimate. |

The accepted example correctly reuses `next_after_path`, stops on `has_more`, handles short pages, explains full-scan cost and avoids snapshot/exactly-once claims. Codex checked it and the detailed Grok review against the unchanged source. It is proposed pseudocode, not executed code.

Exact worker output: `fbb9964e29dfddc18a33de6d76aa400d2179ea3e8abd1b71bf52864c8c3c303a` (2,123 bytes). Review: `71f3d01ad922d928a2aec7546c1f2c13530bc22e482f393394be2f67afba57c5`. All three full-file reads match `f99af2d6ab49112e096f2259ac5a14ff6f1184012ab9c6e7bc0948cf9188aee9` (5,065 bytes / 102 lines).

This qualifies model use of the backup warning, model-owned dispatch, successful automatic worker fallback, independent review and delivery. **Local task sizing remains open:** even this narrower task exhausted Qwen's chosen ceiling. Do not claim local success, arbitrary autonomy, or that every backup failure is covered. The plan deliberately has no reviewer fallback; only a transient same-model retry is available there.

Twelve prior workflow journals and both copy files remained unchanged. The C224 standalone review and old blocked C220 evidence were not rerun. The existing driver was reused with new IDs and the documented bounds; no setup attempts failed in either new live run.

## C229: preserve failed-attempt identities too

The same pattern affected the recovery exclusion list. A failed backup's route could change after its failure; the planner then forgot the actual model it had tried. An alias agent could reintroduce that same output-exhausted model. A transient failure could also be treated as a same-model retry while the current route actually named a different model.

Two further real-workflow regressions failed before the fix: one wrongly reached accepted through the alias; the other spent a new attempt on the rebound route and hit the round limit.

Recovery now derives previously attempted identities from their scoped **recorded model-admission bindings**. The per-plan cache reads each relevant operation stream once and retains all attempted identities. Prospective candidates still use current live metadata. A same-model retry requires the current model to match the failed attempt's recorded identity. A failure before model admission keeps the previous configured-route check; a started/completed model without its admission record is refused.

Nothing is rewritten, no round is refunded and no unsafe tool effect becomes retryable. Existing committed decisions and historical accepted results are not retroactively relabelled. This change guards new recovery selection.

Verification: **40 targeted cases passed on final C229 bytes in 77.13 seconds**, covering both new attempt cases, all eight author-identity cases, existing failure recovery and sequential recovery. Final lint passes. The unchanged preview-only tests from C226 were not repeated. Do not add 67 and 40 as a unique-test count; they overlap.

**Timing boundary:** both live qualifications ran on C226. C229 was applied only after C228's report and clean shutdown. Its two reproduced branches are proven by final-byte deterministic tests, not by relabelling the earlier live runs. There was no repeated model call to retest unchanged behavior.

## Evidence, cleanup and audit instructions

Evidence root: [artifacts/maintenance/harness-review-quality-20260930](artifacts/maintenance/harness-review-quality-20260930).

- `audit-acceptance.json`: C225 audit fingerprint/intake.
- `source-changes226.json`, `source226.diff`, `originals/`: first source step and its C223 baseline.
- `source-changes229.json`, `source229.diff`, `originals229/`: second step, chained from C226.
- `source-identities.json`: the 15 files used by both live runs. `final-source-identities.json`: final 16-file set after C229.
- `regressions-before.txt`, `recovery-tests.txt`, `recovery-tests-final.txt`: the first reproduction, corrected test assertion and final C226 run.
- `attempt-regressions-before-final.txt`, `attempt-tests-final.txt`, `lint-final.txt`: C229 reproduction/final verification. Test/lint console logs use PowerShell UTF-16.
- `negative-acceptance.json`, `defective-note.txt`, `negative227/qualification.json`, `negative227/review.txt`: predeclared negative control and exact verdict.
- `owner-prompt.txt`, `lead-acceptance.json`, `run228/qualification.json`, `run228/output-verification.json`, `run228/output-cursor-example.txt`, `run228/review-1.json`: lead goal, operator/model attribution and exact outputs.
- Each run retains `result.json`, `all-events.json`, `operation-log.json`, `verified-turns.json`, `verified-tool-results.json`; C228 also has `canonical-observations.json`. Its aggregate event export includes older history, so scope analysis to its first-stage timestamp.
- `host-cleanup.json`, `evidence-manifest.json`: final state and identities.
- `accept_audit.py` and `close_checkpoint.py` are one-time ledger writers; **do not rerun**. Live drivers are also one-shot records. Export/summary helpers only inspect saved artifacts.

Final state: resource/activity counts zero for both runs; credentials removed; owned LM Studio model unloaded; runtime/bridge threads stopped; AR test WSL stopped. Omni remains running, 3090 is idle at 6 MiB, and the user's 3060 workload was untouched. `pyproject.toml` is unchanged. Production/new-test lines are LF; inherited files retain exact hashes.

Audit this batch together, focusing on recorded-vs-current identity, no repeated failed model through aliases, missing-evidence refusals, and honest qualification/attribution. No full suite, model invocation, WSL start or build is needed to review the retained evidence. The repaired route-rebinding edge cases were not injected into live accounts.

After audit, the next bounded implementation target should be the already-recorded **CLI update compatibility and model-discovery gap**. Keep local task-sizing calibration open and use the small inspection lane already qualified; do not spend another batch blindly increasing reply limits or repeating this failed local assignment. Thin lead-turn margin and the remaining side-audit items remain in the same backlog. Installation/creative work stays parked; no global 10/10 claim.

Continue the user's rules: direct harness repairs by Codex, smallest complete scoped changes, targeted final-byte tests, no speculative cleanup/refactors, no successful reruns without relevant changes, portable paths and owned resources, no app build/delivery without authorization. Models may exercise the harness; they do not author these harness repairs.
