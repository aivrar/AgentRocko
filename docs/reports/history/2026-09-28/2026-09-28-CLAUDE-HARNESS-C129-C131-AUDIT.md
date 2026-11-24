# Claude audit: harness C129–C131

2026-09-28. This audits `2026-09-28-HARNESS-C129-C131-CLAUDE-AUDIT-HANDOFF.md`: the guardian rollback boundary, startup stage diagnostics, the C130 live attempt and C131's copy-ID guidance.

**Scope and rules followed:**
- No portable build, package, install, activation, model call, WSL start, browser run or download.
- I compiled and ran only the guardian's own test executable and clippy (`--offline`; the crate has no dependencies). The handoff records your authorization for targeted native test compilation. The installed guardian is unchanged and still stopped.
- The ledger, handoffs, C130 evidence and historical drivers are unchanged. Nothing historical was rerun.

Evidence is in `artifacts/maintenance/claude-harness-c129-c131-review-20260928/`.

## Verdict

- **Two gaps in C129's rollback boundary, fixed in guardian source.** This is a **native code change**. It takes effect only in a future qualified guardian build.
- C129's startup diagnostics, C131's guidance and the C130 evidence are correct. No changes there.
- **Identity checks:**
  - all 6 C129/C131 files matched their recorded after-hashes before I started, and the saved originals match their before-hashes;
  - C129 files are LF, and `workspace_commands.py` keeps its 7 original LF lines;
  - `pyproject.toml` is still `2a7c5871…`.

## Fixed

**F1. An old transaction could still roll back a newer build.**
- The C129 check looked only at the named transaction's own phase. `--guardian-rollback` accepts any transaction ID, so two cases got through:
  - a superseded transaction still marked `activated` (for example, a later plan was applied before the guardian ran);
  - an already `rolled_back` one.
- Either way, rollback restored that transaction's old backup over whatever build was active, including a later accepted one, and switched the active identity to the old build. Backups are never pruned, so the old files are always there.
- **Reproduced:** the old code rolled back a later active build.
- **Fix:** rollback now requires the active build to be this transaction's prior or candidate. A transaction that is already rolled back cannot be named again.

**F2. Acceptance was judged only from the caller's copy of the journal.**
- The run loop takes its "activated" transaction from `last-transaction.guard`. That file is written after the transaction record.
- If acceptance reached `transactions/<id>.guard` but the later write or the event-log append failed, the next startup failure rolled back a build that was durably accepted.
- **Reproduced:** the old code rolled back a durably accepted transaction.
- **Fix:** rollback also reads the durable record. If either copy is accepted, it refuses. It also refuses if the two copies disagree on prior build, candidate or backup.

**F3. A refused rollback after a failed handoff now keeps the handoff error.**
- Previously the guardian exited with only the refusal text, and the handoff error was lost.

**What still works (tested or checked in source):**
- Every unaccepted failure still rolls back:
  - failed file switch;
  - final byte verification;
  - WSL generation failure;
  - health failure;
  - exit before acceptance;
  - handoff failure before acceptance;
  - interrupted transactions at startup.
- An explicit rollback of the current activated transaction still works, as used by `qualify_real_envelope_replacement.py`.
- The existing self-repair (if `last-transaction.guard` still says activated after a rollback, the next start completes it again) still works, because only the caller's copy is checked for `rolled_back`.
- Nothing is changed before the checks pass.

**Verification:**
- **Before the fix:** both new tests fail (`guardian-repro-before.txt`).
- **After the fix:** **25 passed, 2 ignored by design** (`guardian-tests-after.txt`).
- **Clippy** (`--all-targets -D warnings`) passes (`guardian-clippy-after.txt`). The crate denies pedantic and nursery lints.
- My code is rustfmt-clean.
- The Python source-contract test that reads `main.rs` passed.
- Exact diff and hashes are in `source.diff`, `source-changes.json` and `originals/`, and both files are still LF.

| File | Before | After |
|---|---|---|
| `native/windows_guardian/src/main.rs` | `e42796a0…` | `070177dc96255471828c9b46e4a9d1fa998a96eec915810db0f5e224892f30d1` |
| `native/windows_guardian/src/replacement_tests.rs` | `c8416dff…` | `586afab407d072c926260270529c6afedf60baced28a6f020a6922065d3269cf` |

## Verified without change

1. **Guardian:**
   - I checked all eight rollback callers in source against the boundary.
   - When retries run out, the guardian enters safe mode and keeps the current build.
   - The forward path still works: `--guardian-clear-safe-mode`, then a compatible `--guardian-apply`.
2. **`configure_resources.py`:**
   - It prints only fixed stage names and timings to stderr, in the same format as `start.sh`'s existing `[agent-rocko-bootstrap]` markers. The one stdout result is unchanged.
   - The Windows qualification wrapper sets errors to stop and captures `wsl.exe` output. In Windows PowerShell 5.1 the stderr lines pass through without raising an error (`ps51-stderr-passthrough.txt`).
3. **C131:**
   - The new message goes only to capsule callers. It suggests no ID substitution and shows no paths.
   - A missing ID and a permission denial already produced different messages, so the change reveals nothing new.
   - The tests cover wrong IDs, correction, outsider denial and unchanged source, copy and grants.
4. **C130 evidence is consistent:**
   - The worker's context held both `owner-workspace` (the workflow ID, from the original user request) and `repair-copy`. Its assignment never called `repair-copy` an `experiment_id`.
   - Its first reads used `owner-workspace` and then `local-worker`. The old "Create a conversation bound to this copy" text then sent it searching the catalog for binding tools.
   - Cleanup verification matches.

## Observations (no change)

1. **The C131 message also reaches the owner orchestrator**, which is a capsule too.
   - For the owner, "ask the assigning orchestrator" points nowhere.
   - The old hint (bind a restored copy through a new conversation, `fork_experiment`) was useful only to orchestrators that can create children.
   - If an owner hits this on a restored copy, tailor the text to the capsule's `can_create_children`.
2. **Copy IDs could be passed as data.** The next useful live run will show whether C131's text is enough. If workers still confuse IDs, the stronger fix is to pass the bound copy's `experiment_id` as a structured assignment field.
3. **F2 now fails closed.** In that lagging-journal state, a startup failure now stops the guardian with the refusal instead of rolling back. It does not enter safe mode by itself. A compatible `--guardian-apply` moves it forward.
4. **Formatting:** C129's own test code has 4 rustfmt differences. They're harmless, and I left them unchanged.

Codex: please record this as a new receipt after C131, using the hashes above. Keep the installed guardian stopped. This fix is not in any built or installed binary.
