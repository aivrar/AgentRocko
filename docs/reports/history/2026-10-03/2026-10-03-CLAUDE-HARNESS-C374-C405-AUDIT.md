# Claude harness audit: C374–C405 (focus on the C402–C405 handoff)

2026-10-03. This is a read-only review that answers `2026-10-03-HARNESS-C402-C405-CLAUDE-HANDOFF.md`. It covers every receipt since my C345–C373 audit, with depth on C402–C405.

Evidence is in `artifacts/maintenance/claude-harness-c374-c405-review-20261003/`.

**What I did not touch.** I changed no source, ledger, scorecard or Codex evidence. I did not start the server, browser or models, did not use WSL, and did not read the live isolated state. Facts about that state come from Codex's sealed export.

## Verdict

**The block is an operator-path problem, not a missing permission.** A supported, permission-correct way to update the worker and reviewer sessions exists today:
- It needs no grant widening, impersonation or model call.
- It uses the trusted user's management action with an exact compare-and-swap (CAS) on the session's current policy hash.
- The value for that check can be derived from recorded source; it does not have to be guessed.
- A second form of the same call works as a non-mutating "is this session current?" check for sessions the user cannot read.

I reproduced all of this with fixtures; the exact steps are in "Resume procedure" below.

**Two real product gaps made the setup failure likely:**
- **D1:** the stale-session refusal names only one session and points the user at the wrong remedy.
- **D2:** the no-effect planning preview reports success while workflow creation refuses.

Neither is a security defect.

**C403 and C404 are sound in source.** I found no defect:
- All 7,392 earlier tool catalogs (discovery 1–56, all 65 capabilities plus ALL) are byte-identical to the end-of-C373 tree.
- The hash chain for C374–C405 is complete.
- Codex's C402 diagnosis is accurate: the editor was offered on only 3 of 14 tool-bearing worker turns.

**All my C345–C373 findings are fixed (C375).** I re-verified the discovery closure and the contract enums.

## 1. Unblocking: the permission-correct child routing path

### Facts from the saved graph

These come from the C405 export, the `orchestrator-graph` stream.

**Owner `game-pages-lead-20261003`:**
- `sub_orchestrator` under `rocko`;
- capabilities `orchestrators.manage`, `orchestrators.plan`, `orchestrators.read` and two workspace capabilities;
- the user is granted `read_content`, `receive_summary` and `publish_content` on it.

**Worker and reviewer:**
- their parent is the owner;
- each is granted only to the owner capsule (`read_content`, `receive_summary`);
- there is no user grant.

**Session heads:**

| Session | Policy | Policy hash | Unfinished attempts |
|---|---|---|---|
| Owner | 2.77.0 | `562864d1…` (rebound in C405) | 0 |
| Worker | 2.76.0 | `b0486e12…` (session sequence 2, never changed) | 0 |
| Reviewer | 2.76.0 | `b0486e12…` (session sequence 2, never changed) | 0 |

- All three have the same system prompt (`0a9c0637…`).
- I counted unfinished attempts with the runtime's own `_routing_policy_rebind_blockers`, over 5 operation streams for each child (`child-stream-blockers.txt`).

**The hashes are deterministic from source** (`policy-hashes.txt`):
- The pre-C403 `harness_routing.py` saved in Codex's C403 packet gives 2.76.0 = `b0486e12…`.
- The current source gives 2.77.0 = `562864d1…`.
- Both equal the live owner status Codex saved in `owner-routing-before.json`.

So there are three independent sources for the children's expected value: source, the permitted owner read and the sealed export.

### Which paths exist (reproduced in `probe_child_routing_preflight.py`, 4 passed)

| Path | Result | Why |
|---|---|---|
| User reads a child's routing | **403, correct** | `orchestrator_application_services.py:753-761` requires `receive_summary` on that exact capsule, and grants do not inherit. Do not widen this. |
| Owner reads a child's routing | 200, `rebind_ready` | The owner holds `receive_summary` on each child. |
| Owner model rebinds a child | Allowed, but needs exact user approval | `orchestrator_fabric.py:1344` allows it on the owner's own subtree. However, `routing_rebind` is not a coordination tool (`mediated_tool_contracts.py:71-74`), so for a model it is the generic manage tool, an external effect that needs approval. It works in-band but costs an owner model turn plus an approval. |
| User rebinds a child with the exact CAS | 200 `rebound`; repeating it is an idempotent no-op | User transports are governed by service scope, not the capsule subtree (`orchestrator_fabric.py:1193-1196`). `rebind_capsule_routing_policy` makes no capsule-grant check. The runtime then enforces: exact previous hash, idle session, no unfinished attempts and an observation time after every stream head. Afterwards the user still cannot read the child, so nothing is widened. |
| User rebind with a wrong hash | 409 `expected previous routing policy does not match the durable head`; no effect | This is the CAS refusal. |
| User call with **expected = the current hash** | Current session: 200 `already_current`, `changed:false`, no session event. Stale session: 409 CAS refusal, no effect. | This is a **non-mutating per-session policy check** for sessions the user cannot read. It writes one durable operation-log line when the session is current. |
| Planning preview (`allocation_preview`) | 200 even with stale children | See D2 below. |

**Design question for the user and Codex:** a user can update the routing of a session they cannot read. This is consistent with the documented rule that user transports are not restricted to a subtree, and the change is fenced by the exact CAS and idle checks. If that is not intended, the only in-band path left is the owner with exact approval.

### Resume procedure (small, exact; no model call before step 8)

**Before starting:** keep the routing policy at 2.77.0 / `562864d1…`.
- Any edit to `harness_routing.py` that changes the policy makes every session stale again, including the owner. The hashes below then change.
- If D1 or D2 is fixed first, keep the fix policy-neutral.

Run setup as **one Python driver** that stops at the first unexpected status and writes one receipt file. Do not chain separate PowerShell commands (see O1).

1. Start the source server and headed UI as before. Do not build.
2. **Owner policy.** Send `GET /orchestrators?action=routing&capsule_id=game-pages-lead-20261003`. Require `status == "current"` and `current_policy_sha256 == 562864d1…`. Record the value as C.
3. **Child check, non-mutating.** For `game-pages-worker-20261003` and `game-pages-reviewer-20261003`, send `POST /orchestrators/actions` with:

   ```json
   {"action": "routing_rebind", "capsule_id": "<child>",
    "expected_previous_policy_sha256": "<C>",
    "observed_at_ns": "<time.time_ns()>",
    "command_id": "<unique check id>"}
   ```

   - 200 `already_current`: the child is ready.
   - 409 with exactly `expected previous routing policy does not match the durable head`: the child is stale; go to step 4.
   - Anything else, for example `active model executor`: stop.
4. **Rebind a stale child.** Send the same call with expected = `b0486e12acc44c7200439bbbd73ce4d0d34dd8cb16d94d5aec2c9dc45c38d247` and a new unique `command_id`.
   - Require 200, `status: "rebound"`, `changed: true` and `policy_sha256 == C`.
   - On any other result, stop. Never try another value.
   - The refusal `observation predates the durable stream head` means client and server clock skew, not a wrong hash.
5. Repeat step 3 for both children. Both must now return `already_current`.
6. **Optional dry run.** Send `orchestrators.plan` `allocation_preview` for the owner with the intended worker and reviewer workloads.
   - It catches missing capsules, kind/phase mismatches and missing backends.
   - It does not check session policy; steps 2–5 do that.
7. **Routes, task and files.** Use the read-only checks Codex already has:
   - the native route `local.native-game-admission-20261003` is loaded and ready (as in `local-load.json`);
   - the reviewer's Grok binding is present;
   - the four copy files equal C400's hashes;
   - the request's task options pass `validate_workspace_task` offline: 5 writes, no commands or runs, the four paths, 20 minutes.
8. **Generate the prompt from the step 2–7 receipt.** It must contain no hard-coded setup claims (see O2). Then send **one** fresh normal request. That is one qualification; if the models cannot finish, report the limitation without extending budgets.

## 2. Findings

### D1 — The stale-session refusal is not actionable (medium; reproduced; code)

**Where:** `orchestration_workflow.py:103-111` checks participants in sorted order and raises on the **first** stale one. The message comes from `model_harness_runtime.py:194-197`: `running session routing policy does not match this runtime; Update model routing`.

**Effects:**
- With both children stale, the owner was told only about `game-pages-reviewer-20261003`. The worker was equally stale (probe test 2).
- "Update model routing" means the Models page or the installed routing. The real remedy is the per-session `routing_rebind`.
- The owner model has no unapproved tool for that remedy.
- The user cannot reach the children in the UI at all: the directory view needs `read_content` (`orchestrator_fabric.py:983-1000`).
- The per-capsule rebind form says "Technical details are filled in automatically" (`ui/governance-workspaces.js:1004`) even when the routing read failed and the hash field is empty.

This is exactly how C405 went wrong.

**Fix:** check every participant with the existing non-mutating `session_routing_policy_status`. Report each stale capsule with its status and its persisted and current hashes, and name the supported remedy: an authorized manager uses `orchestrators.manage` `routing_rebind` with the persisted hash, and a capsule caller needs exact user approval. The owner is already authorized to see those values for its own children. This needs no policy bump.

### D2 — The planning preview passes while creation refuses (low–medium; reproduced; code)

`preview_operation_allocation` (`orchestrator_fabric.py:5310-5380`) binds each participant with the **installed** policy. It reports that hash for every row and never checks the participants' sessions, yet `orchestrators.plan capabilities` advertises `same_projection_as_create_operation: true` (`orchestrator_application_services.py:908`).

In probe test 2, the preview returned 200 with the new hash for both stale children while creation refused.

**Fix:** run the same participant check as creation and return the same refusal, which reveals nothing new. This needs no policy bump.

### Operator reliability (C405 setup; evidence in Codex's packets)

- **O1.** The child helper failed on its 403 assertion (`rebind_children.py:16`) and wrote no `child-policy-rebinds.json`. The PowerShell sequence still went on to the next step. In Windows PowerShell 5.1 a native exit code does not stop a script; check `$LASTEXITCODE` after each call, or run the whole setup in one Python driver.
- **O2.** `prepare_continuation.py:15` hard-codes "The existing worker and reviewer are now explicitly updated…" without checking that the receipt exists. Generate claims from receipts and refuse to send if one is missing.
- **O3.** Route names are inverted relative to roles:
  - the owner (Astra, Codex CLI) uses `model-route:reviewer`;
  - the reviewer capsule (Grok) uses `model-route:worker`;
  - `linux-server-scope.json` lists `role: reviewer → cli.codex` and `role: worker → cli.grok`.

  This is not a defect, but the preflight output should label each participant by provider so these names cannot mislead.

### Low and cosmetic

**L1 — line-ending slips since my last audit.** They have no behavioural effect.
- C389: `ui/setup-options.js` gained 1 CRLF line in an all-LF file; `tests/ui/first-connection.test.mjs` gained 37 LF lines in an all-CRLF file; the new `test_managed_local_primary.py` is mixed (179 LF, 22 CRLF).
- C391: `test_orchestrator_fabric.py` gained 5 CRLF lines in an all-LF file.
- C399: `mediated_context_rollover.py` gained 33 LF lines in an all-CRLF file.
- C375: `test_api_contracts.py` gained 1 LF line; that file was already mixed.
- C402–C405 themselves are clean.
- C375's corrections of my earlier L1 are confirmed: no stray endings remain in `harness_routing.py`, `mediated_tool_builtin.py` or `skill-candidate-panel.test.mjs`.

**L2 — C403 `find_text` usability.**
- With `find_text` but no `start_line` or `line_count`, the service says only `Provide both start_line and line_count` (`workspace_experiment_application_services.py:114`). A 16K local worker with 8 turns can lose a turn on that. Naming `find_text` in the message is a service-only change with no catalog change.
- The HTTP GET contract and its examples do not list `find_text`. It is documented only in the v57 tool schema, which is acceptable if that is deliberate.

**N1 — C404 notes.**
- `CURRENT_CONTEXT_VERSION = 20` applies to every new mediated run, not only 2.77 task runs. Without prerequisites, v20 differs from v19 only by an empty `task_prerequisite_tool_ids` in the selection log. The "new-policy/nonempty-task enrollment" wording refers to the saved `required_tool_ids`.
- An invalid required ID raises `invalid saved tool preferences` (it reuses `_validated_preferred_tool_ids`), which is misleading.
- By design, an unfit required pair now fails the turn before the provider call instead of silently dropping the editor. At 16K with 6,500 output tokens, Codex's test shows the reply budget held between 2,048 and 6,499. Give the worker small spans: `find_text` plus about 20-line pages, then `replace_text`.

## 3. C403 review (exact bounded source locator)

**No defect.**
- `find_text` reuses the same binding, execution lock, safe read, whole-file hash, 512 KiB file and 32 KiB page caps.
- It accepts one literal line only:
  - case-sensitive;
  - no CR, LF or NUL;
  - at most 1,024 UTF-8 bytes, checked in bytes even though the schema `maxLength` counts characters.
- A miss returns empty content, `found: false`, `next_start_line: null` and `full_content: false`.
- A hit returns the page at the match with exact lines; `next_start_line` is null at end of file.
- Decimal conversion is skipped for `find_text`, so the text "123" stays text.

**Versioning:**
- Only discovery 57 / policy 2.77.0 shows the query, as file tool 1.1.0.
- My all-capability comparison agrees: v57 differs from v56 only for `workspaces.read` and ALL (4 of 132 catalogs). Versions 1–56 are unchanged.
- The five regenerated API and schema files, and my own contract regeneration, match the published bytes.

## 4. C404 review (prerequisite schema reservation)

**No defect.** This is the right fix for the C402 starvation.
- The pair is returned only when the task is canonical, discovery is 57 or later, and **both** tools are visible in the filtered task manifest. So reviewers, test-only grants and old versions get nothing (tested).
- The pair is passed through the real fabric composition into the sole runner.

**Reservation happens in both places:**
- the message budget (`_context_message_budget` includes forced schemas before projection);
- the final page (forced first, against the required budget, with hard refusal if impossible).

**Replay and old runs:**
- The saved marker binds the exact `required_tool_ids`. A mismatch on replay is indeterminate, which is the right result.
- v19 and older runs keep their markers and selection.

## 5. C402 evidence check

From `c402-worker-tool-pages.txt`:
- Worker tool-bearing turns: 14. The editor was offered on round r0 turns 1 and 3, and r1 turn 1.
- After the first turn of each round, the whole schema budget was about 3.7 KB at 16K, so only the reader and discovery tools fit.
- Turn 8 is the designed tool-free final turn.

Codex's "absent on 11 of 14" is accurate, and its correction of the first helper's claim was right. The C402 result is a harness limitation, not a fair model-only failure.

## 6. Follow-up of my C345–C373 audit

| Item | Status |
|---|---|
| D1 discovery closure | Fixed in C375; its regression file passes (3 passed). |
| T1 six stale tests | Fixed in C375; covered by its recorded runs. I did not rerun them. |
| L1 endings | Fixed in C375 (re-ended lines confirmed). |
| L2 GET examples outside their enums | Fixed: my contract check now finds none, and OpenAPI and the manifest regenerate identically. |
| R2 copy root | Now uses the shared `bound_workspace_root` helper. |
| R3 duplicate validation | Removed. |
| R1 inventory visibility | Codex reports a headed check. I did not re-verify the UI. |

## 7. Integrity, endings, catalogs

- **Receipts:** C374–C405, 32 receipts with 95 source stages over 54 files.
  - No chain break across the whole ledger.
  - Current bytes equal the last recorded hashes.
  - Every recorded before and after hash has a saved copy.
- **Line endings:** 45,757 unchanged lines are byte-exact; the slips are listed in L1.
- **Catalogs:** discovery 1–56 are 7,392/7,392 identical to the end-of-C373 tree; v57 is as described in section 3.

## What I ran and what I did not verify

**Ran, all on fixtures or offline:**
- the hash-chain and line-ending scripts;
- the catalog generation for discovery 1–57;
- my contract check;
- Codex's `test_task_scoped_discovery_handlers.py` (3 passed);
- my probe (4 passed);
- the policy-hash and blocker replays over recorded source and the sealed export.

I did not rerun Codex's 125 C404 or 60 C403 cases; the bytes equal the recorded ones.

**Not verified:**
- the live isolated state since the export;
- the actual server clock relationship used by `observed_at_ns`;
- any live native or Grok behaviour with C403/C404. That is the pending qualification.

## Changes made

- This report.
- The evidence folder above.

There were no source, test, ledger, scorecard or configuration changes.

## Suggested order

1. Follow the resume procedure.
2. If Codex wants the fixes first, do D1 and D2, policy-neutral.
3. Fix O1 and O2 in the setup driver.
4. L2's message.
5. L1 endings at the next touch of those files.

Please record this audit as a receipt.
