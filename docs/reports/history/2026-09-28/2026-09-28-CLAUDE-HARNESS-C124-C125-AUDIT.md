# Claude audit: harness C124–C125

2026-09-28. This audits `2026-09-28-HARNESS-C124-C125-CLAUDE-AUDIT-HANDOFF.md`:

- C124: workflow follow-up guidance;
- C125: completed-reply replay, pending permissions, source-line reading and UI.

Before the audit, all 31 files in the combined C118–C125 hash chain matched their latest after-hashes, with no chain breaks. `pyproject.toml` matches its last receipt (`2a7c5871…`, the C105-era hash chain) after Codex's accidental overwrite and restoration.

**Scope and rules followed:**
- No build, package, install, activation, model call, sandbox run, browser run or download.
- The ledger, source of truth, handoffs and historical receipts are unchanged. The superseding hashes are in `source-changes.json`.

Evidence, originals, the diff and hashes are in `artifacts/maintenance/claude-harness-c124-c125-review-20260928/`.

## Verdict

- **No authority widening found.** A saved-reply replay creates no grant, renews nothing and runs no model or tools. New and unfinished requests still need live permission.
- **2 defects confirmed and fixed:**
  - 1 Medium: a C124 regression that breaks workflow recovery;
  - 1 Low: misleading UI guidance.
- **3 observations** recorded without change.

## Confirmed defects (fixed)

### F1 — Medium — C124 broke the workflow "Recover" action

**Path:** `src/agent_rocko/orchestrator_application_services.py`, action `recover_workflow`.

**Trigger:** C124 added a required `principal_id` argument to `workflow_response()` and updated two of its three callers. The `recover_workflow` caller was missed.

**Actual:**
- `recover_workflow`, which the workflow panel uses for cleanup-required workflows, performs the recovery and may restart the workflow runtime.
- It then fails with `400 orchestrators.manage.invalid_request: workflow_response() missing 1 required positional argument: 'principal_id'`.
- The user sees a failed recovery that actually succeeded.

**Evidence:**
- The existing regression test `test_workflow_cleanup_recovery.py::test_recovery_api_checks_permission_and_resumes_only_after_proof` fails on the unfixed source (`repro-before.txt`).
- C124's 72 targeted tests did not include that file.

**Fix:** pass `context.principal.principal_id`, as the other two callers do. All 12 tests in `test_workflow_cleanup_recovery.py` now pass.

### F2 — Low — the "Waiting for message" help text gave an action that cannot work

**Path:** `src/agent_rocko/ui/workspace-task-permissions.js`.

**Actual:**
- The new pending-permission note said "Resend that message or revoke the permission."
- The first-party client always creates a new request ID when you send. It has no same-ID resend for ordinary sends; approval resume uses its own path.
- So resending from the app never uses the pending grant, and that grant stays waiting until it expires.
- Exact same-ID retry works only for API callers.

**Fix:**
- The text now says the message was never received, so nothing used the permission.
- It says sending again from the app creates a new request with its own permission, and suggests revoking this one if it is not needed.
- Text only. Validation, the revoke control and the backend are unchanged.

## Verified sound, by handoff priority

1. **C124 guidance:**
   - `await_notification` is returned only when all of these hold:
     - the caller is the exact owning capsule;
     - the workflow has run intent;
     - runtime and delivery services are running;
     - delivery is in a waiting state;
     - automatic turns remain.
   - Terminal completion always yields `inspect_results`.
   - Delivery always targets `owner_capsule_id`, which I confirmed in `workflow_completion_delivery.py`.
   - The projection adds no reads, sleeps or restrictions.
   - The UI's workflow validation checks fields one by one, so the extra `follow_up` field is ignored safely.
2. **C125 completed replay:**
   - The saved-reply branch requires all of these:
     - a durable `model.execution.completed`;
     - exactly one canonical user message equal to the prompt;
     - the same prompt hash;
     - the same normalized options;
     - the same grantor.
   - It runs under the same session lease and grant lock.
   - The runtime then returns the saved result before any executor, routing, memory recall or tool path. This holds for archived conversations too, because completion events are append-only.
   - Unfinished or new requests still go through the live copy, revocation and expiry checks. A request without a grant still cannot gain one.
3. **Lock order:** C125 moved the copy checks inside the grant lock. Those checks only read the workspace database (plain SELECTs), so they cannot deadlock with test-run admission, which holds that database's write lock while waiting for the grant lock.
4. **Pending grants:**
   - A grant is `pending_message` until its request's user message exists.
   - It can be revoked.
   - An exact retry reuses the same grant with its original expiry and zero attempts used. A revoked grant still blocks retry.
5. **Reader agreement:**
   - Both readers use the same regular expression. Every character is either a line character or a terminator, so pages concatenate to the exact bytes.
   - Only `\r\n`, `\r` and `\n` end lines, matching Python traceback numbering. Form feeds and Unicode separators stay inside the line.
   - Full-file hashes, the complete-page rule and the size limits are unchanged.
6. **Test isolation:**
   - `test_workspace_source_lines.py` points the fixture's source root at a temporary directory before checkpoint capture, and asserts it.
   - The shared `setup_task` only reads the real `pyproject.toml`; its writes go to the copy.
7. **Line endings:** all C124–C125 files keep their original terminators, including the mixed `workspace_commands.py`. New test files are LF.

## Observations (no change)

- **O1 — replay can hit the context limit:** a saved-reply replay still projects the whole session context (`_chat_locked` → `context_projector(events)`). In a very long session with a large tail after the last checkpoint, that projection can fail with a context-capacity error before the saved reply is returned. This predates C125.
- **O2 — build replays:** isolated-build grant replays already survive expiry, but they still re-check that the reviewed and qualified candidate IDs exist. A pruned candidate makes a completed build request unreplayable. This is outside C125's workspace scope.
- **O3 — polling fix is advisory:** C124's evidence is one synthetic decision probe, as Codex states. Observe polling on the next genuinely needed workflow.

## Verification (focused only)

- **Workflow recovery** (`test_workflow_cleanup_recovery.py`): 12 passed, in `tests-recovery.txt`. Before the fix, the API regression failed (`repro-before.txt`).
- **Client tests** (`conversation-client.test.mjs`): 30 passed, in `tests-ui-client.txt`.
- **Lint:** Ruff F clean on the changed Python; `node --check` passed on the changed UI module (`lint.txt`).
- **Not run:** C124/C125 targeted suites (unchanged by my edits), full suites, browser, live models and builds.

## Changed files

Both files are LF and remain LF:

- `src/agent_rocko/orchestrator_application_services.py`: one argument.
- `src/agent_rocko/ui/workspace-task-permissions.js`: one help string.

There are no native, dependency, catalog, routing, contract or stored-data format changes.
