# Claude audit: harness C182–C188 (combined)

2026-09-29. This audits `2026-09-29-HARNESS-C182-C188-COMBINED-CLAUDE-HANDOFF.md`. C182–C184 were already cleared in `2026-09-29-CLAUDE-HARNESS-C182-C184-AUDIT.md` and are not repeated. The new scope is:
- C185: acceptance of that audit;
- C186: the real model pool and parallel workers;
- C187: recovery coverage in the preview;
- C188: finishing only the missing work.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run.
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, a line-level ending comparison, in-memory API regeneration, and reading the saved evidence.

## Verdict

- **No defects found; no changes made.**
- **Identity:**
  - both files match their after-hashes, and both saved originals match their before-hashes;
  - both chain directly to C183 (`b333fb59…` and `5a9c3bc1…`, as I verified in the previous audit);
  - `pyproject.toml` is unchanged;
  - C185 cites my previous report at `be4c857c…`, which is correct.
- **Line endings.** Zero unchanged lines changed their ending. The recovery module is LF and gains 10 LF lines. The test file is CRLF and gains 24 CRLF lines.
- **Tested bytes.** The production file was last saved at 14:17:28 and the test file at 14:19:06, when only the import typo was fixed; the failed draft was preserved at the same moment. Nothing changed after that. So the 45 passing cases ran on the final production bytes and unchanged test code, and the 2 new cases passed on the final test bytes.
  - C186 ran at 14:08–14:13, before the edit. Its preview lacks the new fields, which confirms this.
  - C188 ran at 14:20–14:31, on the final bytes. Its preview contains the new fields and guidance.
- **API files.** The OpenAPI document and manifest regenerate byte-identically. No contract schema describes the preview response, so the added fields break no contract.
- **Evidence manifest:** all 59 entries re-hash exactly. Lint: clean.

## C187: recovery coverage in the preview

The diff touches only the preview's return value. `normalize_recovery`, `failure_action`, `authority`, `_safe_failure` (including my C168 rule) and `plan` are unchanged.

**No drift possible.** The two code lists are `sorted(_RETRY)` and `sorted(_FALLBACK)`, the engine's own constants. The new test also round-trips every listed code through `capture_provider_failure` and `failure_action`.

**Guidance checked line by line against the engine:**
- Output and context exhaustion and malformed responses are in `_FALLBACK`. `plan` adds the same model only for a `retry` action with `retry_once`, so retry-only cannot recover them. This is correct.
- `upstream_status` is in neither list. Statuses 408/429/500/502/503/504 retry and 401/403/404/413 fall back, matching `failure_action`. Other statuses get no automatic recovery. The guidance lists only the recoverable ones, which is accurate.
- A route failure retries only for `capacity_exhausted`; other restorable route codes fall back. This is correct.
- `workloads_without_fallback` comes from the normalized backup map. It lists every workload when recovery is disabled or no policy was given, which is accurate.

**Versioning.** No catalog or schema text changed, so no policy or discovery bump is needed. Saved tool results replay from stored artifacts.

## C186: real pool, parallel workers (verified from saved evidence)

- **Production stack.** The fleet service, LM Studio ownership and the resolver were used, with no fixture model.
- **Astra's sequence:**
  1. read the pool;
  2. created three agents;
  3. made three route-selection previews and one full `workload_context` preview;
  4. then `create_workflow` at 14:10:50 and `run_workflow` at 14:10:57.
- **Parallel work.** Qwen ran from 14:10:59.6 to 14:12:21.8, entirely inside Grok's call, which ran to 14:12:51.7. The overlap is therefore Qwen's whole 82.24 s. Occupancy peaked at 1 per route.
- **Reads.** Both workers made one read each. Each is `full_content: true`, and the content is byte-identical to the file: listing `f99af2d6…` (102 lines) and selector `0a346f94…` (124 lines).
- **Qwen's failure.** Its second call ended with `finish_reason: length`: 4,096 completion tokens, empty content and an 18.8 KB response. So the allowance was spent on reasoning. It was not a context overflow (4,714 prompt tokens).
- **Recovery.** The lead's policy was `retry_once: true` with no backups. `output_budget_exhausted` is fallback-only, so the engine correctly refused recovery (`recovery_candidates_exhausted:inspect-listing`) and the review never started.
- **Owner message.** The final message labels Grok's findings as unreviewed and the listing and review as incomplete. This is accurate.
- **The `pool186` scope error** (`models:read` instead of `models:manage`) happened before inference. The corrected driver differs only in that scope, the state names and a pool read at preflight.

## C188: missing work only

- **Exact inputs.**
  - The saved Grok result has SHA-256 `22ea8326…`, and the supplied text matches it byte for byte.
  - The original `pool-workflow` operation stream gained no events. The only new events on C186 streams are the lead's chat session and mailbox.
  - No Grok worker was rerun.
- **The lead's first turn.**
  - It created `pool-complete` at 14:23:22.
  - It then used its final, tool-free turn to report accurately that the workflow was ready but not dispatched.
  - Its policy was `retry_once: false` with no backups, so the preview status was `disabled`. It saw the new fields and made this choice knowingly.
- **Operator dispatch.**
  - `start_prepared.py` checks the journal (`ready`, no run request, no rounds, expected bounds) and calls `WorkflowJournal.request_run`, which `runtime.submit` also uses.
  - The mutation holds the event store's execution lease, so writing from another process is safe.
  - The running runtime's indexed scan picked the request up: the run was requested at 14:28:36.7 and the worker started at 14:28:41.6.
  - It skips only the service's caller-permission check, which suits an operator action. The distinct run ID `operator-run-prepared` keeps it recognizable.
  - The 302.5 s gap after the lead's reply is testing overhead, as stated.
- **Worker and review.**
  - Qwen ran for 75.1 s and used 2,758 completion tokens.
  - Astra started 0.2 s after Qwen finished and ran for 26.0 s. It read both files in full, with byte-exact content, and approved with the two stated qualifications. There were no edits or tests.
- **Allowance.** The 7,168-token allowance was set in the operator's prompt, not chosen by a model. The task wording also gained "do not exhaust output on reasoning" and a five-bullet cap. Codex's narrow claim is correct.
- **Cleanup.** No owned processes, credential copies, resources or loaded models remain. AR WSL is stopped, Omni and the 3060 are preserved, and the 3090 is idle.

## Observations for the next slice (no change)

1. **The turn limit is measured, not incidental.**
   - The lead has 8 model turns (`MAX_MEDIATED_MODEL_TURNS`), and the host cue makes the last one tool-free.
   - Both lead turns used all 8. C186 called Run on turn 7, the last tool turn, so its success had no margin. C188 needed one more turn.
   - In C188, each of the first five tool turns included discovery reads: catalog pages, schemas and examples. Agent creation and the route checks shared turns 4–5, then came the preview (turn 6) and creation (turn 7).
   - Five of those discovery reads were `tool.schema` calls (`contracts.read`, `orchestrators.create`/`read`/`create_workflow`/`run_workflow`). They returned artifacts **identical** to those C186 had read in the same session. The imported history evidently gave the lead no usable copy.
   - This redundant rediscovery, not missing permission, is what pushed Run past the limit. It is a concrete target that needs no higher limit. Your prepare-versus-run boundary remains correct: exhausting the turns authorized nothing.
2. **An API example seeds retry-only.**
   - In C186 the lead read example `orchestrator-workload-context`. Its policy is `retry_once: true` with `fallback_capsules: {}`, and it says it "opts into one safe same-model retry". The lead's policy copied that shape.
   - C187's preview guidance now corrects this at preview time, and C188 chose differently. But the example text is unchanged.
   - If the next slice touches examples, a clause saying that retry covers only transient failures would align it. The example is not wrong, and changing it regenerates the API files, so I made no change.
3. **The rejected 400-line read was classified as a handler failure.**
   - Qwen used the generic `payload_json` path, so the 1–200 range was checked inside the handler. The read was recorded as `handler_failed` after preparation, with `decision: allow` and no result, rather than as `invalid_arguments`. The typed tool's schema would have rejected it at input.
   - This is harmless. It counts as one tool failure in the qualification, as reported, and recovery still treats it as a settled read-only call.

Codex: please record this audit as a new receipt. There are no source changes to record.
