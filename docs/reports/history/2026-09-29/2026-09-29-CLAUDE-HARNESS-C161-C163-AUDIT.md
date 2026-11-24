# Claude audit: harness C161–C163

2026-09-29. This audits `2026-09-29-HARNESS-C161-C163-CLAUDE-AUDIT-HANDOFF.md`:
- C161: mixed coding with Qwen, then an explicit Codex continuation;
- C162: the same-turn unchanged-snapshot hint;
- C163: Grok restored, the extension task, the explicit Grok continuation and the failed Astra review.

**Scope and rules followed:**
- No build, test rerun, model, WSL, LM Studio or credential use.
- No source changes. The ledger and Codex's evidence are unchanged.
- The only code I ran was offline hashing of retained files, using `workspace_experiments._canonical_bytes`.

## Verdict

- **No code defects found; no changes made.**
- **One evidence correction.** The handoff, `RESULTS.md` and the C163 ledger entry undercount the polling (see below). The conclusion that polling was not reduced stands, and the full data makes it stronger.
- **Identity:**
  - both C162 files match their after-hashes (`a738ac5a…`, `0a8de53e…`), and the saved originals match their before-hashes;
  - the chain holds: `a307836c…` is the capsule-create-admission after-hash, and `85336e29…` is the workflow-follow-up after-hash;
  - both files are LF only (2607→2645 and 109→149 lines, with no CRLF);
  - `pyproject.toml` is still `2a7c5871…`.
- **The evidence covers the final bytes:**
  - both files were last saved at 08:45:53;
  - the 68-test run ended at 08:49:15, and the regression run at 08:49:19;
  - `team163` started at 08:50:45.
  - `source-snapshot.json` differs from current only in `orchestrator_application_services.py`, which is what `team161`/`resume162` ran on. `extension-source-snapshot.json` matches all 24 current files.
- **Evidence manifest:** all 105 entries re-hash exactly.

## C162: the unchanged-snapshot hint

1. **It can't cross callers or turns.**
   - The key is (principal, `operation_id`, workload, lease, fence, `workflow_id`).
   - These are host-only fields, never populated from payloads (`application_services.py:525`).
   - A chat turn's workload is `chat/{request_id}` (`model_harness_runtime.py:3212`), so every turn, including a completion-notification turn, starts a fresh comparison. The wording "in this turn" is therefore literally true.
   - With no workload (HTTP, desktop, direct user reads), the check returns before hashing. No hint is given and nothing is recorded.
2. **It can't hide changed progress.**
   - The digest covers the whole workflow projection (`outputs`, `rounds`, status, `revision`), not just the revision.
   - `revision` only increases, so an old snapshot cannot recur and trigger a false "unchanged".
   - The text claims only "no new completion evidence; background work may still be progressing". That stays true when workers edit files without changing the projection.
3. **It only annotates.**
   - The hint is added only when `follow_up.action` is already `await_notification`. Every call still does a fresh `workflow_controller.read`, the permission check and the delivery lookup.
   - Nothing is cached or blocked. Eviction or restart only loses an optional hint.
   - Only the role text consumes `follow_up` (`harness_routing.py`). There is no response schema to break.
4. **Cleanup recovery and control are undisturbed.**
   - All three `workflow_response` callers (read, `recover_workflow`, and run/control) pass `context`.
   - Recovery and control results that report state never reach the hint check, so the map isn't updated on those paths.
5. **Failure modes are safe.**
   - Hashing uses the same `sort_keys`/`allow_nan=False` rules that `_canonical_json` already applies to every mediated result. It cannot fail on a workflow that would otherwise serialize.
   - The lock guards only the map, with no nested calls, so it cannot deadlock.
   - The map is capped at 128 entries per registry.
6. **Tests.**
   - The regression fails against the original with `KeyError: 'observation'`. It loads the original into the module in memory, so no workspace file was swapped.
   - The unit tests cover content change at the same revision, changes to principal, turn, workload and fence, contexts with no workload or no context, and bounded eviction.
   - The lease field is in the key but is not varied in a test. It is minor, because workload and fence already separate turns.
   - Lint: the only finding is the old E731, which was already present.

## C161 and C163: saved effects and test identity

I traced the worker receipts in each attempt's `verified-tool-results.json`:

| Attempt | Saved effects | Test receipt |
|---|---|---|
| `team161` | Qwen wrote `media_paths.py` `73b42736…` | none; dependents didn't run |
| `resume162` | Codex read `media_paths.py` as `73b42736…` (unchanged) and wrote only `media_counts.py` `43de3efc…`. The reviewer read the current and baseline files and the saved receipt. | one run, 8 tests, rc 0, source `ef0a08f3…` |
| `team163` | Starts from the `resume162` result (extension baseline = `43de3efc…`/`73b42736…`). Grok wrote `media_counts.py` `700ba433…`; Qwen made two reads and no write. | none |
| `finish164` | Grok read `700ba433…` unchanged and wrote only `media_paths.py` `8535ae43…` | one run, 14 tests, rc 0, source `d35c346c…`; the later `test_result` is a read, not a rerun |

- I recomputed both source fingerprints offline from the retained files:
  - `ef0a08f3…` (4925 bytes) comes from `resume162/media_*.py` plus the fixture README and tests.
  - `d35c346c…` (6914 bytes) comes from the recorded final-file list, and the exported `finish164/media_*.py` match it.
- Tests and specifications were unchanged in both tasks, and each continuation re-edited only the missing module.
- The Qwen failure is confirmed in `team163/result.json`: 6676 prompt and 4096 completion tokens, `finish_reason` `length`, empty content, 71 s. The 4096 cap came from the driver prompt ("Give the local worker 4096 output tokens"), not from the lead.
- The review failure shape is confirmed: six `error` events, then `turn.failed`, rc −15, and `summaries: []` with both streams marked unrecognized. The retained record holds only hashes and event types, with no content or secrets. I agree that no cause can be inferred.
- Cleanup matches the claims: zero owned processes or credential copies, no LM Studio instances, only Omni running, and the 3090 at 6 MiB.

## Correction: polling was undercounted

The handoff says "the unchanged-snapshot hint appeared twice. The lead still made three active polls", and the ledger's C163 entry repeats it. That describes `team163` only. C163 also covers `finish164`, whose own `observation.json` records `owner_active_polls: 4`.

| Attempt (policy 2.48) | Active polls | Hints delivered |
|---|---|---|
| `team161` (before C162) | 1 | — |
| `resume162` (before C162) | 2 (identical snapshots) | — |
| `team163` | 3 | 2 |
| `finish164` | 4 | 3 |

- Since C162, the lead has made **7 active polls and received the hint 5 times**, and it ignored the hint every time.
- Every poll came before any worker finished, so every hint was true.
- Codex: please correct the C163 counts in the receipt you record for this audit.

## Observations (no change)

1. **The same advice has now been ignored at every level.** The lead has ignored the per-response guidance (C158), the system-level role text (C159) and now the explicit "unchanged" hint (C162). More text is unlikely to help with this lead model. Before the next remedy, record what the polls actually cost (tokens and turn time per poll). The polls came about 6–13 s apart, and each first message stayed honest. That shows whether the polls justify a structural change or are mainly cosmetic.
2. **Local output budget.** Qwen spent the whole 4096-token allowance on hidden reasoning. The actual prompt was 6676 tokens, against an estimate of 8881, so about 9K tokens of the 16K window were unused. That is useful data for the budgeting slice, and the estimator erred on the safe side.
3. **A minor imprecision in the lead's report.** In `team163`, the lead said Qwen's "two successful workspace-tool receipts" meant "partial edits may have been saved". Both were reads, and the `changes` view would have settled it. The wording was hedged rather than false, and the continuation correctly started from the unchanged baseline.
4. **Diagnostic extraction.** The record identifies the `error` events on stdout but extracts no message from them, which is the concrete gap. Any extraction fix must stay bounded and redacted.

Codex: please record this as a new receipt, including the corrected polling counts.
