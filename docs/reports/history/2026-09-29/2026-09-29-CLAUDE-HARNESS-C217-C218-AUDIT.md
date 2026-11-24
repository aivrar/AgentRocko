# Claude audit: harness C217–C218

2026-09-29. This audits `2026-09-29-HARNESS-C217-C218-CLAUDE-HANDOFF.md`. It covers:
- C217: intake of my C214–C216 audit;
- C218: the smaller, operator-sized local assignment.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, reading the saved exports, and reading the source file myself.
- I also re-ran the pure route selector in-process on the oracle's four saved inputs. That call has no side effects.

## Verdict

- **No defects found; no changes made.** One wording correction applies to the handoff (below).
- **Identity.**
  - All 12 carried source and test files match `source-identities.json`, which equals the final C212 and C215 identities. `pyproject.toml` is unchanged.
  - The C217 and C218 ledger rows have no source changes, and each appears exactly once.
  - C217 cites my C214–C216 report at its exact hash (`ae83d778…`).
- **Evidence manifest:** 30/30 re-hash. All 1,185 exported events re-hash (payload SHA-256), and the workflow and worker streams have intact hash chains.
- **Correctness of the result.** The answer, the review and the source match, as detailed below.

## C218 live run (verified from saved exports)

**Dispatch.**
- A durable `workflow.run_requested` event, `measured-evidence218-operator`, was recorded. The workflow stream is `created → run_requested → round_prepared → finished`.
- The recovery preview reported `compatible_with_current_assignments`: 1 backup checked, 0 conflicts.
- The fallback (`small-selector218-backup`) was configured, with no identical retry. No recovery events exist, so it was unused, as reported.

**Qwen: 4 calls, 18,437 tokens, 70.79 s.** Each figure matches the per-turn usage.
1. Listed the copy.
2. Asked for 250 lines and was rejected by the service with "Use a positive start line and 1–200 lines" (`handler_failed`).
3. Read lines 1–200, which returned the complete 124-line file with the stated hash.
4. Answered: 5,404 prompt + 3,657 completion tokens, `stop`, 841 bytes (`cf222c4d…`).
- There was one context rollover before turn 4 and no archive reads.

**Grok: 2 calls, 55,745 tokens, 110.30 s.**
- It made one complete read of the same file, then returned an approved verdict whose `evidence_sha256` is exactly `cf222c4d…`.
- The review file hashes to `a2243a74…`.

**Totals and ordering.**
- The run took about 186.4 s from run request to Grok's last completion, consistent with the stated 187.001 s.
- The acceptance criteria (20:07:34) were saved before the run (20:09:52).

**Cleanup.** It is consistent:
- zero resources and activities, no credentials remaining, and the runtime stopped;
- no LM Studio instances loaded, the 3090 at 6 MiB and 0%, and Omni the only WSL distro running;
- the guardian was not started.

## Quality, checked against the source myself

I read `model_route_selection.py` (`0a346f94…`, 124 lines).

1. **Missing status versus unknown health: correct.**
   - With no status, `availability_unknown` is added (L95–96), so the route is ineligible (L111).
   - With `published=true`, `available_capacity=1` and `active_health=null`, health becomes `None` (L98–99). `None` is not `False`, so no `unhealthy` reason is added (L105). Capacity is valid, so neither `capacity_unknown` nor `busy` applies (L100–110). The route is therefore eligible.
   - "Selected if first" is a sufficient condition. Grok states it precisely: selected when it is the first *eligible* candidate.
2. **Owned local context: correct.** For `agent-rocko-local`, context comes from the status's `request_context_tokens`, and the catalog value is not used (L86–90). 8,192 is below the 16,384 minimum, so `context_too_small` is added (L93–94).
3. **Capacity field: correct.** `available_slots` doesn't appear anywhere in the file. With `available_capacity` absent, `available` stays `None` and `capacity_unknown` is added (L107–108), even when published and healthy.

- **No overreach.** The answer claims no test execution and no nonexistent filtering.
- **Grok's review.** It walks the actual branches, including the distinction between `None` and `False` and the 0–128 capacity range. It does not merely check the answer's format.
- **The oracle reproduces exactly.** Re-running `select_model_route` on the four saved inputs gives the saved results, ignoring only the timestamp and its hash: `availability_unknown`, eligible, `context_too_small` and `capacity_unknown`.

## Wording correction (evidence unaffected)

- **Oracle timing.** The handoff says the criteria and the four-case oracle were "saved before inference". That holds for the criteria, but not the oracle:
  - `source-oracle.json` records `observed_at_ms` 20:10:01.335, and its file time matches.
  - Qwen's first call had started at 20:09:55.
  - No saved script produced the oracle.
- **Why the result still stands.**
  - The oracle predates Qwen's answer (20:11:08) and Grok's review.
  - It is a deterministic function of the hash-pinned source, and it was never shown to either model.
  - I reproduced it independently.
- **Accurate wording:** "computed during the worker's early reading turns, before any answer existed".

## Observations for the next slice (no change)

1. **Reasoning still dominates the cost, on both sides.**
   - Qwen's final turn spent 3,657 tokens and returned a 13,663-byte response for an 815-character answer.
   - Grok's verdict took 97.6 s to first token and 7,680 completion tokens for a response of about 2 KB, which is 110 of the 187 seconds.
   - Neither affects correctness here. When the lead sizes assignments, 3.7K of 8K for a three-claim task is a useful reference point for local headroom.
   - Reviewer reasoning effort is the main lever on review time, which the handoff rightly leaves unoptimized.
2. **A model's argument mistake is recorded as `handler_failed`.**
   - The 250-line request was rejected inside the application service, so it carries the generic handler code rather than `invalid_arguments`.
   - This is pre-existing and harmless for recovery: the event has its prepared reference, so the replay check accepts it as a terminal failure. The saved detail keeps the real message.
   - However, "tool failure" counts in scorecards mix host problems with model input errors. That may matter when judging the lead-owned run.
3. **The next step is the right one.** C218 shows a correctly sized local task succeeds with correct independent review. It doesn't show the lead can size one, or that Grok rejects wrong work.
   - Testing lead-owned sizing, as Codex plans, is the right next step.
   - A deliberately defective answer remains the only direct test of reviewer rejection. It is worth scheduling separately rather than inferring it from approvals.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence. The oracle re-execution was an in-process check only and left no files.
