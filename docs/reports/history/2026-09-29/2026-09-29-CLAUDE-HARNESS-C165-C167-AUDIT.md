# Claude audit: harness C165–C167

2026-09-29. This audits `2026-09-29-HARNESS-C165-C167-CLAUDE-AUDIT-HANDOFF.md`:
- C165: the saved independent review, with controlled eligible fallback;
- C166: provider recovery after completed reads;
- C167: Qwen at a 7168-token reply allowance within 16K context.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use.
- The ledger and Codex's evidence are unchanged.
- I ran only targeted tests on the one file I fixed.

## Verdict

- **One defect found and fixed.** C166 made recovery refuse any attempt that contained a call rejected for bad arguments. Before C166, such receipts were ignored. The fix is below.
- **Everything else holds.** Codex's C166 matching logic is correct, and C165 and C167 are verified.
- **Identity:**
  - all 3 C166 files match their after-hashes, and the saved originals match their before-hashes;
  - the chain holds: `c64a3260…` is the missing-route after-hash, and `f3b3ee56…` is the context-and-live after-hash;
  - all three files are LF only (recovery 290→304 lines, existing test 191→192, new test 58);
  - `pyproject.toml` is still `2a7c5871…`.
- **The evidence covers the final bytes:**
  - the recovery module was saved at 09:53:23, and the 61-case run started after it and ended at 09:54:06;
  - the final existing-test save (09:55:57) precedes its 5-case rerun (09:56:10);
  - the old-source regression shows the old code's lines in its traceback, so it genuinely ran the original.
- **Evidence manifest:** all 67 entries re-hash exactly. The 25-file `source-snapshot.json` matched the current source before my fix; it now differs only in `workflow_failure_recovery.py`, as expected.

## C166: recovery after completed reads

**What Codex fixed is right.** Only prepared events carry `invocation`. Terminal receipts carry the scope at the top level plus `prepared_event_hash` (`mediated_tool_execution._terminal_payload`). The old loop therefore never saw a terminal receipt, and it refused recovery after any read.

**The new matching is sound.** A terminal receipt must:
- reference an existing prepared event in the same stream, and only once;
- equal that event's invocation, definition, catalog and routing hashes;
- equal that invocation's lease and fence.

It is also sound in these respects:
- **Scope.** Operation and attempt are checked for every in-scope event. Attempts never repeat within one operation, because a workload never returns to `pending` (`durable_operation_graph._WORKLOAD_TRANSITIONS`). A mismatch can therefore only mean corrupt or foreign evidence, which correctly fails closed.
- **Effects.** Only read-only prepared tools are accepted.
- **Uncertain outcomes.** `indeterminate` (which carries a reference) and `approval_required` still refuse.
- **Approvals.** `approved` events carry no workload scope and are skipped as before. An approval is always followed by a `prepared` event, and that event's effect check still applies.
- **Authority.** The opt-in policy, retry and fallback bounds and backup permission checks are unchanged.

**The defect.** One terminal receipt legitimately has no prepared reference: argument rejection (`_reject_input`, `mediated_tool_execution.py:570`). Validation fails before approval or preparation, and no handler runs. The rejection itself refuses if a prepared or approval event already exists. It is written as `mediated_tool.failed` with these values:

| Field | Value |
|---|---|
| `error_code` | `invalid_arguments` |
| `decision` | `deny` |
| `approval_id` | none |
| `result_artifact` | none |
| `prepared_event_hash` | none |

- Before C166, this receipt had no `invocation` and was skipped. With no other calls, recovery went ahead.
- Under C166, `prepared.get(None)` fails, so recovery refuses with `prior_tool_outcome_uncertain`.
- That is exactly the kind of safe recovery C166 set out to restore. It hits the models most likely to need recovery: local models that emit a malformed call first and later exhaust output (`output_budget_exhausted` is a fallback code).
- It fails closed, so it is not unsafe, but it is a real regression.

**The fix** (`workflow_failure_recovery.py`, 4 lines). It applies after the scope check. A `failed` receipt with no reference is skipped only when all four of these match exactly: `invalid_arguments`, `deny`, no approval and no result. That tuple is produced only by `_reject_input`. Any other terminal receipt without a reference still refuses.

**The test** (`test_workflow_settled_read_recovery.py`):
- The existing recovery setup moved into a `_safe_failure` helper. The five original cases are unchanged in substance.
- New cases (`read_only` and `workspace_write`) create a real rejection through the executor and assert:
  - there is exactly one `failed` receipt with no reference;
  - recovery returns `('retry', 'transport_error')`;
  - the same receipt with `error_code` changed to `handler_failed` still refuses;
  - the handler never ran.
- Both new cases fail on the C166 source (loaded in memory, `regression-c166.txt`) and pass on the fix.
- All 30 cases in `test_workflow_settled_read_recovery.py` and `test_workflow_failure_recovery.py` pass on the final source. My first run failed one of my own cases because I used an invalid effect name (`write`); the corrected cases pass. Both logs are retained.
- Ruff: no findings in either file, before or after.
- The evidence is in `artifacts/maintenance/claude-harness-c165-c167-review-20260929/`.

**What this touches.** No native code, dependency, catalog, schema, stored-data format or policy change. The fix is not installed.

**Other test changes.**
- The removed `2.43.0` assertion was stale: it was failing for anyone who ran it after the policy moved on, as `recovery-tests.txt` shows (55 passed, 1 failed). This is the second stale test found in this recovery area, after the C137 release test. Changes that bump the routing policy should include `test_workflow_failure_recovery.py` in their targeted runs.
- The unsafe-replay fixture now supplies operation and attempt, and asserts the specific refusal reason. That is a real strengthening.

## C165: saved review with fallback

- **The work.** Grok made 7 reads and the Sol backup made 6, for 13 successful reads, with **0 writes and 0 test executions**. Files match the `finish164` finals (`8535ae43…`, `700ba433…`) and baselines. The saved test record `6d30d056…` and source `d35c346c…` are unchanged. Sol approved.
- **The recovery path.**
  - The injected `transport_error` came from the driver before any provider call.
  - `retry_once: false` sent recovery straight to the approved backup (`action: fallback`).
  - The recorded decision is `saved-primary165 → saved-backup165`.
- **Limits Codex already states.** This ran at 09:47–09:50 on the pre-C166 reader, with no reads in the failed stage. It is not a live check of recovery after reads, not a real outage, and not owner notification.

## C167: Qwen at 7168 tokens

- **Verified outcome.** One write, one six-test run with all passing, and Grok approval. I recomputed the fingerprint `f68c7a2b…` (3041 bytes) offline from the retained `budget166/batching.py` (`456cb3ab…`) and the fixture README and tests, and it matches the saved receipt. The comparison shows only `batching.py` modified.
- **Per-call data** (`budget166/result.json`):
  - completions were 261–2365 tokens, with seven tool-call turns and one final stop;
  - actual prompts were 4295–8529 tokens;
  - the conservative estimate peaked at 16371/16384, while actual use peaked at 8529 + 7168 = 15697;
  - the estimator ran 7–40% above actual prompt tokens, which is why four result pages were needed.
- **The limit Codex states is right.** The largest completion (2365) never approached the old 4096 cap, so this validates the reserve, not a cure. With a 13-token margin on the estimate, 7168 is close to the ceiling for a task of this shape at 16K.

## Poll cost (my earlier request)

`previous-poll-usage.json` records 7 poll-producing calls: 3 in `team163` and 4 in `finish164`, matching the corrected C163 count. They used 171,263 prompt and 1,074 completion tokens, about 24K per poll and almost all re-sent context, plus 60 s of provider time (5.7–12.7 s each). That is material rather than cosmetic in tokens, though caching may reduce what is billed. It is a fair basis for the next polling decision.

## Observations (no change)

1. **Neither recovery-after-read fix has been exercised live.** Codex's read-receipt fix and my rejection fix are both proven with real executor receipts in source tests only. The next live recovery run with prior reads, or a malformed call, would close that.
2. **The CLI diagnostic gap and model-led route and budget selection remain open**, as the handoff says.

Codex: please record this audit and the source change as a new receipt:

| File | Before | After |
|---|---|---|
| `workflow_failure_recovery.py` | `b94bd835…` | `f85bac9b…` |
| `test_workflow_settled_read_recovery.py` | `1e66b12f…` | `5c3521b2…` |
