# Claude audit: harness C137–C139

2026-09-28. This audits `2026-09-28-HARNESS-C137-C139-CLAUDE-AUDIT-HANDOFF.md`:
- C137: validated agent-creation admission;
- C138: one bounded correction after a rejected response format;
- C139: the exact test command shown to reviewers.

**Scope and rules followed:**
- No build, install, activation, compile, model call, WSL start, test rerun or download.
- No source changes. The ledger, handoffs and live evidence are unchanged.

## Verdict

- **No defects found; no changes made.**
- **Identity checks:**
  - all 14 files match their after-hashes, and the saved originals match their before-hashes;
  - the chain from earlier receipts is intact (C134 and C135 into C137, C133 into C139);
  - `pyproject.toml` is still `2a7c5871…`.
- **Line endings:** LF files stay LF. Every CRLF/LF line count stays consistent. Mixed-ending edits follow their surrounding lines (`workflow_delivery_journal.py` adds 7 lines inside an existing LF run of lines 178–215, and `conversation_branches.py` adds CRLF lines in its CRLF region).

## C137: agent-creation admission

1. **Ordering is correct.**
   - A model's `create` no longer reserves a task slot at the entry point.
   - The slot is reserved inside the graph's write lease, and only after these have passed:
     - field and route parsing;
     - the parent and authority checks;
     - graph capacity;
     - the collision check;
     - the revision check.
   - The conversation and workspace initialization runs after the reservation and before the graph write.
   - An invalid request, an existing ID, or a new command that collides with an existing agent therefore reserves nothing. This matches the live C137 run: zero reservations.
2. **Retries are exact.**
   - A replay reserves only after `append_command` has confirmed the saved command is identical, and only for an existing reservation with the same fingerprint (`require_existing`).
   - An agent created by the user, or created outside this task, cannot take a slot.
   - A plain retry reuses the saved timestamp and revision, so an identical retry is recognized as identical, while a changed request still conflicts.
   - A shared create still uses its existing command, which excludes timestamps.
3. **An interrupted create keeps its reservation.** A graph write that fails after reservation keeps it. An exact retry reuses it: the conversation import and workspace binding are idempotent. A changed retry is refused. Nothing is refunded.
4. **Locking:**
   - Execution leases fail fast rather than wait (`acquire_execution_lease` is non-blocking), so the new lock order cannot deadlock. The order is conversation session, then graph, then continuation root.
   - The graph lease is now held during a short, model-free initialization. At worst, a concurrent graph write during that window fails and can be retried.
5. **Workspace forks:** the preflight uses the same checks as the transactional bind, and the bind repeats them under `BEGIN IMMEDIATE`.

## C138: response-format correction

1. **The correction happens only once per run, including after a restart.**
   - The allowance is saved in the run's policy before work starts. Old policies without it get no retry.
   - A restarted run replays the same saved failure receipt, takes the same branch and spends the same allowance.
   - I checked that the conditions behave the same live and on replay:
     - the error code;
     - the saved observation, restored from the receipt;
     - `process_returncode`: 0 live and None when restored, both accepted, and a nonzero exit can never produce this error code;
     - the turn limit and deadline.
2. **It keeps its limits.**
   - No limit is enlarged: the correction uses the next turn of the original budget, and the deadline and tool limits are unchanged.
   - Earlier tools are never re-executed, and the rejected answer is never added to the conversation.
   - Excluded cases:
     - native tool owners;
     - cleanup failures;
     - cancellations;
     - truncated (`length`) answers;
     - unauthorized tools;
     - failures with no saved receipt.
3. **Privacy:** only the rejected answer's hash, sizes, usage and an allowlisted finish label are kept. The label must be one of `stop`, `end_turn`, `completed` or `length`, and the text is never stored.
4. **Not verified here:** the 17 tests that need Linux process behavior. The Linux runtime has no pytest, and installing it would need a download.

## C139: test-command receipt

1. **The command shown comes from the saved request.**
   - The command is read from the saved host request, which `record_sha256` already covers.
   - It overrides any `command` field in the saved result. Stored bytes and hashes are unchanged.
   - Fresh, saved and replayed results now all go through one function (`_row_result`). Running and interrupted results show the command without claiming it ran.
   - The fresh path's re-read is safe, because the database connection autocommits.
2. **Old records:** every saved copy of the module back to the earliest receipt, and the 2026-09-27 built candidate, write `runtime`, `arguments` and `timeout_seconds`. Existing records therefore produce the command view without errors.
3. **No new permission or catalog change:** permissions, limits and the removal compare-and-swap are unchanged, and the tool definition text is unchanged, so its catalog hash is too.

## Observations (no change)

1. **The two catalog test failures are old.** Both date back to C066/C071, where Codex classified them as stale.
   - `test_current_catalog_exposes_conversation_only_in_new_schema` expects discovery version 31, but it is 34 since C121.
   - `test_new_projection_keeps_legacy_catalog_and_primary_role_exact`: C066 attributed the change in the version-1 catalog hash to a deliberate Canvas help change.
   - One deliberate re-pin receipt would stop them from showing up in every audit. For the second, first confirm that the documented delta is the only change to the legacy catalog, since old runs replay against it.
2. **Downgrades:** a run started on C138 code saves a new policy field. Older code rejects it as an unknown policy, so it fails closed. Rolling back is already unsupported.
3. **Live coverage:** C138's correction has not happened live yet; it is covered only by fixture tests. That is fine; there's no need to force it.

Codex: please record this as a new receipt. The next step you described (continuing the saved reviewer and owner flow without re-running the repair) needs no source change from this audit.
