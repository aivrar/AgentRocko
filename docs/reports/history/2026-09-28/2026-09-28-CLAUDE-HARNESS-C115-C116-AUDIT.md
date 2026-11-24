# Claude audit: harness C115–C116

2026-09-28. This audits `2026-09-28-HARNESS-C115-C116-CLAUDE-AUDIT-HANDOFF.md`. Before the audit, all 19 current hashes matched `audit-source-manifest.json`.

**Scope and rules followed:**
- No build, package, install, activation, model call, sandbox run, browser run or download.
- The ledger, source of truth and historical receipts are unchanged. Per the user's standing instruction, Codex keeps its ledger; the superseding hashes are in `source-changes.json`.

Evidence, originals, the diff and hashes are in `artifacts/maintenance/claude-harness-c115-c116-review-20260928/`.

## Verdict

- **No authority widening found.** Grants stay user-only, exact and finite, and are rechecked before each effect.
- **3 defects confirmed and fixed** (1 Medium, 2 Low). All are about usability of saved or UI-entered grants, not about permission leaks.
- **7 observations** recorded without change.
- The evidence claims match the saved receipts.

## Confirmed defects (fixed)

### F1 — Medium — a valid grant could be recorded, then made its own chat request unusable

**Path:** `src/agent_rocko/task_workspace_authorization.py`, `grant()` and `validate_workspace_task`.

**Trigger:**
- `context_suffix` repeats the grant's options JSON in that request's chat system context, and chat bounds that context to 32 KiB (`model_harness_runtime.py:2612`).
- Validation, and the UI form (16 KiB of paths plus 8 × 16 KiB commands), admit options far larger than that. For example, two valid 16 KiB commands.

**Actual:**
- The grant is durably appended as **active**.
- The chat then fails with `400 system_context must be null or bounded nonempty text`.
- Retrying the same request fails identically, and the unusable grant stays listed as active.
- Options over 64 KiB would instead fail at the event-payload limit.

**Expected:** refuse before recording, with an actionable message.

**Evidence:** `repro-before.txt` shows `send ok: False … system_context must be null or bounded nonempty text` and `recorded grants: {'big-task': 'active', …}`.

**Fix:**
- `grant()` checks the exact context text plus the capsule system context against 32 KiB before taking leases or appending. Otherwise it raises `ValueError('Workspace permission is too large for this conversation; name fewer files or shorter test commands')`.
- The context text moved unchanged into `_context_text()`. I verified it is byte-identical, so existing request context hashes are unchanged.

### F2 — Low — saved grants became uninspectable after the copy was released (handoff priority 3)

**Path:** `task_workspace_authorization.py`, `status()`.

**Trigger:** archive the conversation, then release its workspace copy.

**Actual:** `status()` raises `WorkspaceExperimentConflict: Session workspace was released`. The permission panel cannot list or revoke saved grants.

**Evidence:** `repro-before.txt`.

**Fix:** a released or changed binding now reports `experiment_id: null`, which blocks new grants in the UI. Saved grants are still listed and revocable.

### F3 — Low — blank argument lines silently became exact empty arguments (UI)

**Path:** `src/agent_rocko/ui/workspace-task-permissions.js`, `workspaceTaskFromDraft`.

**Trigger:** a trailing Enter or a blank line in the "Python arguments" box. C116's own test asserted `'test.py\nname with spaces\n'` → `[…, '']`.

**Actual:**
- The exact granted command gains `''`, for example `python -m unittest discover ''`.
- The run fails, or the worker omits `''` and is denied.
- Attempts are consumed.

**Expected:** exactness without a hidden trap.

**Fix:** reject blank argument lines with "Remove empty argument lines; each line is one exact argument." Nothing is silently trimmed. The API/backend is unchanged, so an API caller can still send `''` deliberately. The C116 test assertion is updated and 3 rejection cases are added.

## Verified sound, by audit priority

1. **Grant identity and authority:**
   - Only an authenticated local user or first-party UI can grant or revoke; publish permission is required.
   - The grant binds:
     - the canonical user message hash, and is ordered before that message;
     - the live copy binding and experiment.
   - Retroactive grants are refused.
   - Lineage comes from `resolve_workflow_continuation`, which is read-only and requires the live lease and fencing token.
   - Only the `worker.workspace-edit` role can use a grant; reviewers cannot.
   - Paths and commands must match exactly, and each write is limited to 32 KiB.
   - **Reservations:**
     - are durable per invocation and share one budget;
     - are not double-counted on replay;
     - failed attempts still count.
   - Revocation and expiry are rechecked at approval and again before execution (`require_current`).
   - `_records` rejects malformed history, rows after revocation and over-budget history.
   - The in-process lock and non-blocking cross-process leases cannot deadlock.
2. **Baseline and change review:**
   - Artifact identity, SHA-256 and size are all verified. The reader never falls back to the current file.
   - Absent files are reported explicitly.
   - Reads are bounded to a 512 KiB file and 200-line / 32 KiB pages.
   - Inherited access is limited to descendants whose resolved copy root equals this binding. Unrelated capsules still need `read_content`, as tested.
   - That bypass also covers write, run and run-removal calls. Effects remain approval-gated, though, and workflows refuse approval-required tools except the two task tools.
3. **UI:**
   - An invalid or oversized draft clears the previous draft and blocks Send.
   - A grant applies to one message only.
   - Build and workspace grants are exclusive in both the client and the server.
   - Saved API grants are inspected without re-tokenizing.
4. **Routing:**
   - 2.45.0 / discovery 33 adds only the read-only `baseline_file`.
   - Discovery 32 keeps its five tools with unchanged digests; implementation hashes come from service definitions, not source.
   - Discovery 31 is unchanged. No new read tool grants edit authority.
5. **Evidence truth:**
   - `owner116` remains `passed: false` and blocked.
   - `review-owner116d` passed on the saved receipt: 4 tests OK, source `efbc3f35…`, no rerun.
   - `process-cleanup.json` verifies zero credential copies and owned processes, plus the exact model unload receipt.
   - `browser6` shows zero errors and zero resources. As its report says, the component was mounted outside the app shell.

## Observations (no change)

- **O1:** reservation and revocation events are appended to the owner's session stream without that stream's lease. C114 build grants do the same. If an owner chat turn is compacting at that moment, its canonical-history check can fail that one turn. The window is narrow.
- **O2:** a grant sent while the owner session is busy fails with "lease unavailable" instead of queueing like an ordinary message. C114 build grants behave the same way.
- **O3:** the global 128-run retained-history cap was already flagged in my 2026-09-27 review. Delegated runs now count toward it, and a run refused because history is full still consumes that task's run reservation.
- **O4:** `.file` has no paging, so current files over about 60 KiB exceed the 64 KiB tool-result limit, while `.baseline_file` pages. Writes are capped at 32 KiB anyway, but reviewers cannot read large unchanged context files. Adding paging needs a new discovery version.
- **O5 (UI edge):** after an oversized draft error, the next render unchecks the box while the error still blocks Send, until the user toggles the box again.
- **O6 (line endings, user rule):**
  - Whole-file CRLF→LF conversions:
    - `config/product/harness-library/recursive-phase-dispositions.json`
    - `tests/foundation/test_harness_routing.py`
  - New LF lines inside CRLF files:
    - `harness_routing.py`
    - `mediated_application_services.py`
    - `mediated_tool_builtin.py`
    - `mediated_tool_contracts.py`
    - `workspace_commands.py`
    - `ui/conversation-client.js`
    - `ui/app.css`
    - `tests/ui/conversation-client.test.mjs`
  - This is functionally harmless; only tests parse the JSON. It can be normalized mechanically on request. My own edits preserve each file's existing endings.
- **O7:** the grant context text changed between C115 and C116. A paused request accepted under C115 source would fail its exact context identity on resume. This affects source test state only, and the current text is preserved byte-for-byte.

## Verification (focused only)

- **`tests/foundation/test_task_workspace_authorization.py`:** 33 passed (51.33 s): the 31 existing tests plus 2 new ones, in `tests-authorization.txt`.
- **`tests/ui/conversation-client.test.mjs`:** 30 passed, in `tests-ui-client.txt`.
- **Reproductions:**
  - `repro-before.txt`: both defect assertions pass on the unfixed code.
  - `repro-after.txt`: both fail as intended; the grant is refused with the new message, and status lists grants.
- **Lint:** Ruff F clean on the changed Python; `node --check` passes for the changed UI module (`lint.txt`).
- **Not run:** routing tests (no routing change), full suites, browser, live models and builds.

## Changed files

The superseding hashes and line-ending counts are in `source-changes.json`:

- `src/agent_rocko/task_workspace_authorization.py`
- `src/agent_rocko/ui/workspace-task-permissions.js`
- `tests/foundation/test_task_workspace_authorization.py`
- `tests/ui/conversation-client.test.mjs`

There are no native, dependency, catalog, routing, contract or stored-data format changes.
