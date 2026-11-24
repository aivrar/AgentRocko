# Claude audit: harness C117–C122

2026-09-28. This audits the C117–C122 entries in `2026-09-28-HARNESS-C115-C116-CLAUDE-AUDIT-HANDOFF.md`:

- C117/C118: audit follow-up;
- C119: chat admission;
- C120: test-history admission;
- C121: current-file paging;
- C122: end-to-end journey.

Before the audit, the hash chain was continuous across the four manifests, and all 27 current files matched their latest after-hashes.

**Scope and rules followed:**
- No build, package, install, activation, model call, sandbox run, browser run or download.
- The ledger, source of truth, handoffs and historical receipts are unchanged. Codex keeps its ledger; the superseding hashes are in `source-changes.json`.

Evidence, originals, the diff and hashes are in `artifacts/maintenance/claude-harness-c117-c122-review-20260928/`.

## Verdict

- **No authority widening found.** The new admission paths spend or check the same exact user grant, and never widen it.
- **1 defect confirmed and fixed** (Low, model-facing).
- **4 observations** recorded without change.
- C122's claims match its saved receipts.

## Confirmed defect (fixed)

### F1 — Low — every paged current-file read called a complete file partial

**Path:** `src/agent_rocko/workspace_file_edits.py`, `read_file`, reached through discovery 34 `application.workspaces.file`.

**Trigger:**
- Discovery 34 always supplies `start_line=1, line_count=200`, so every `.file` read is a paged read.
- `read_file` set `full_content=False` for every paged read, even when the page held the whole file.

**Actual:**
- A worker reading a 2-line file got `full_content: false`.
- The same tool's description says "Never replace a whole file with a partial page", and `.write_file` replaces whole files. A careful model is therefore told its complete file is partial just before a whole-file write.
- The paired reviewer tool `.baseline_file` reports `true` for the same situation, so the two readers disagree about the same file.
- C122's saved worker requests show this on every read: `request-2.json` reports `full_content: false` for the complete 2-line `stats.py` and for `test_stats.py`. Qwen still wrote correctly; a more cautious model could stall or keep paging.

**Expected:** a page that holds the whole file is reported complete.

**Evidence:** `repro-before.txt` shows `total_lines: 2 | start_line: 1 | full_content: False`.

**Fix:**
- `full_content = start_line == 1 and line_count >= len(lines)`, the exact rule `baseline_file` already uses.
- Partial pages stay `false`. Whole-file reads (UI editor, discovery 32/33) are unchanged.
- Tool definitions, discovery hashes and stored events are unchanged; only this result flag changes.
- Added assertions for a complete page, a first-line-only page, and a later page.

## Verified sound

1. **C117 records:** Codex's record of F1–F3 from my C115/C116 audit matches the hashes and diff I delivered.
2. **C118 UI (O5):** an invalid draft keeps the box checked, and the client error still blocks Send. Editing the fields, disabling permission, or choosing builds clears it. A send clears the draft.
3. **C118 line endings (O6):** I compared every C115–C121 file against the pre-C115 originals:
   - unchanged lines have their original terminators;
   - new lines use each file's dominant style;
   - that covers all 18 existing files; new test files are LF.

   O6 is fully resolved.
4. **C119 admission:**
   - The grant, mailbox delivery and context build all run under the runtime's one lease, so a busy rejection saves no grant and no mailbox message.
   - The previous "busy retry poisons the request" defect is gone.
   - A borrowed lease is validated (stream, lock namespace, live descriptor) and never closed by the borrower.
   - A cancelled request never starts preparation, and the finally path always cleans up the active-chat entry.
5. **C119 checkpoint tail:**
   - Only three event types may follow the verified snapshot: `effect_reserved`, `revoked` and `candidate_reserved`.
   - A repository-wide search confirmed these are the only task events written to an owner stream without its lease.
   - `grant_workflow` takes the owner lease.
   - User messages, grants and unknown events still fail closed.
6. **C120 run admission:**
   - The callback is wired only for `application.workspaces.run_tests` with a task-grant approval.
   - The approval event is present on the second execution pass (approve → re-execute), so a granted run cannot skip admission.
   - Replayed and interrupted runs never execute, so they spend nothing.
   - The per-run-ID lease rules out a primary-key failure after spending an attempt.
   - Lock order (workspace DB transaction → mutation lock → correlation lease) has no cycle with grant or revoke.
7. **C121 dispatch:**
   - Disclosure and dispatch both use `workspace_task_request(..., discovery_version)` from the catalog's version.
   - The new early return is equivalent to the old generic path for discovery 32/33: no transform applied to these tool IDs.
8. **C122 evidence:**
   - `verification.json` agrees with RESULTS: one write, one run, 4 real tests OK, the stated hashes, delivery, and zero owned processes, resources and credentials.
   - The first owner message truthfully reports "still active".

## Observations (no change)

- **O1 — line numbering:** both page readers split on Python `str.splitlines`. That also breaks at `\f`, `\v`, `\x1c`–`\x1e`, `\x85`, ` ` and ` `, while tracebacks count only `\n`, `\r\n` and `\r`.
  - In such files, `start_line=N` may not match "line N" in a test failure.
  - Content reconstruction stays exact. This behaviour predates C121.
  - Fix if wanted: split on `\r\n|\r|\n` in both readers.
- **O2 — replays after revocation:** replaying a completed permission-bearing request re-runs `grant()`. After revocation, expiry or copy release, the replay fails instead of returning the saved result. This predates C119.
- **O3 — orphan grants:** if the stream transport closes between grant and mailbox, an unused grant stays listed as "active" until expiry. It cannot authorize anything without that exact request's message.
- **O4 — C122 scope:** the owner prompt dictates the phases, tools, run ID and command. "Model-owned" is accurate (the model made the calls), but it is not evidence of autonomous planning. The owner's five status polls are correctly kept open.
- **Cosmetic:** the fabric logs "failed after durable delivery" even for busy rejections that delivered nothing, and a stale draft-error line can remain in the panel after switching to builds.

## Verification (focused only)

- **File reading** (`test_workspace_file_paging_tools.py`, `test_workspace_file_edits.py`): 18 passed, in `tests-file-reading.txt`.
- **Reproduction:**
  - `repro-before.txt`: the defect assertion passes on unfixed code.
  - `repro-after.txt`: it fails as intended (`full_content: True`).
- **Lint:** Ruff F clean on both changed files (`lint.txt`).
- **Hash chain and line endings:** checked by `check_chain_and_endings.py` (read-only).
- **Not run:** Codex's C119/C120 suites (no change there), routing, full suites, browser, live models and builds.

## Changed files

Both files are LF and remain LF:

- `src/agent_rocko/workspace_file_edits.py`
- `tests/foundation/test_workspace_file_paging_tools.py`

There are no native, dependency, catalog, routing, contract or stored-data format changes.
