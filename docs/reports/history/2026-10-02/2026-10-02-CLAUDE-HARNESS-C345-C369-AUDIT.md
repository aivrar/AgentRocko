# Claude independent audit: C345–C373

2026-10-02. Read-only review of every code change since my C344 audit (2026-10-01 19:22). Evidence is in `artifacts/maintenance/claude-harness-c345-c369-review-20261002/`. The folder is named for the range at the start; Codex recorded C370–C373 during the audit, and they are covered here.

**I changed no source, ledger or Codex evidence.** I made no builds, installs, downloads, model calls, credential reads or WSL changes.

## Scope

- **C345–C369: 25 receipts.**
  - **15 change source:** C345, C346, C347, C348, C350, C351, C353, C355, C356, C358, C360, C362, C364, C366 and C369. That is 130 recorded file changes across 66 files.
  - **10 are live qualification records** with no source change: C349, C352, C354, C357, C359, C361, C363, C365, C367 and C368.
- **C370–C373: recorded at 19:36, while I was auditing.** I reviewed C371 and C373 while they were still unrecorded work in Codex's packets. Their recorded after-hashes equal the bytes I reviewed:
  - **C371, terminal drain:** `src/agent_rocko/orchestration_workflow_runtime.py` (`f058d4ca…`; first receipt for this file, and its starting bytes equal the frozen 27 Sep delivery) and new `tests/foundation/test_workflow_terminal_drain.py` (`25fdb4be…`).
  - **C373, action feedback:** `src/agent_rocko/orchestrator_application_services.py` (`8cd14dcb…`; continues from C355) and new `tests/foundation/test_orchestrator_action_feedback.py` (`440be541…`).
  - **C370 and C372** are live qualification records with no source change.
- **Not re-examined:** the model runs, screenshots and ratings behind the 12 live receipts.

## Verdict

**No blocker.**
- Older tool catalogs, saved sessions and stored records are unchanged.
- No new permission was added:
  - every new write tool needs the file's current hash;
  - every write stays inside the existing grant: same copy, same file allowlist, same shared finite write counter;
  - candidate archive and delete require the owner's permission plus explicit approval.

**One medium defect reproduces.** C369's tool filtering doesn't reach the model's own discovery tools. A model in a task without test permission can still see `run_tests`, and asking for its schema ends the worker's task.

**The rest is low or cosmetic:**
- **Six stale tests (T1).** Running the batch's own tests once on the current code gives 529 passed, 2 skipped, **6 failed**. All six failures are out-of-date expectations, not source defects. Each receipt re-ran only its own focused tests, so these drifted unnoticed.
- new lines with the wrong line endings in three files;
- six pre-existing API examples that contradict their published schema;
- a few UI and code notes.

All four of my C344 findings, and the extra C344 notes, are fixed.

## Reproduced defects

| # | Severity | What | Where | Reproduction | Smallest fix |
|---|---|---|---|---|---|
| D1 | Medium | **C369's filtering stops at the offered tool list. The model's discovery tools still see the full, unfiltered set.** `excluding()` copies each entry's handler unchanged, and the `tool.catalog_page`/`tool.schema` handlers are closures over the original registry. In a discovery-56 task with no test allowance, the model can still find `application.workspaces.run_tests` (and the write tools when writes are zero), with the unfiltered catalog hash. A successful lookup promotes that tool for the next turn; the next turn then raises `MediatedModelToolTurnError: promoted tool is outside the exact routed catalog`, the worker's task fails and the workflow blocks with `workload_execution_failed:edit`. The designed response is the gentle "No tool schema is available for that name in this role" LookupError. This is exactly the C368 situation, a worker wanting its own ungranted test, and the new `workspace.edit` 1.3.0 guidance names append, replace and create explicitly. There is no permission bypass: execution resolves only the filtered registry, and the authorizer is unchanged. | Discovery closures: `mediated_tool_builtin.py:1831` (`registry.manifest`), `:1927` (`registry.model_schema`). Subset copy: `mediated_tool_registry.py:104-116`. Applied at `orchestrator_fabric.py:4935-4937`. Promotion: `mediated_model_tools.py:2930`. Hard error: `:1559-1562`. Intended answer: `mediated_tool_builtin.py:1937`. Codex's test checks `registry.model_schema` directly and leaves the discovery tools out of its counts (`tests/foundation/test_workspace_task_tool_visibility.py:38-43`), so it can't see this. | `repro_c369_discovery_lookup.py` (Codex's own C369 fixtures, write-only grant):<br>• **Test 1:** the filtered registry's `tool.schema` returns the `run_tests` schema, and `tool.catalog_page` lists it.<br>• **Test 2:** a scripted worker's first call is `tool.schema` for `run_tests`, and the workflow ends `blocked`, `workload_execution_failed:edit`, after one model request.<br>`probe_turn_error_cause.py` captures the exact exception text. The saved operation doesn't contain that text, so an operator sees only `workload_execution_failed:edit`. | Filter **before** the registry is built, so the discovery closures share the filtered set: pass the excluded tool IDs into `_recursive_tool_registry` → `default_mediated_tool_registry` (skip them when registering application tools), and stop using `excluding()` here. Add a test where the hidden tool's `tool.schema` lookup gets the LookupError and the worker continues. Catalogs for discovery 1–55 are unaffected. |

## Low findings

- **T1 (test drift): six tests no longer match the current code.** One run of the batch's 30 Python test files on the current bytes: **529 passed, 2 skipped, 6 failed** (`batch-python-tests.txt`, `batch-python-failures-detail.txt`). None is a source defect.

  | Test | Expects | Actual now | Out of date since (inferred) |
  |---|---|---|---|
  | `test_browser_interaction_preapproval.py::test_only_new_policy_enrolls_browser_preapproval` | default policy `2.70.0` | `2.74.0` | C358 |
  | `test_candidate_catalog_status.py::test_only_new_policy_enrolls_candidate_label_correction` | `2.70.0` | `2.74.0` | C358 |
  | `test_harness_routing.py::test_default_policy_advertises_executable_recursive_phases` | `2.73.0` | `2.74.0` | C369 |
  | `test_mediated_discovery_versions.py::test_only_explicit_new_routing_enrolls_discovery` | discovery 51 for the default binding | 56 | C348 |
  | `test_workload_context_preview.py::test_preview_distinguishes_grants_from_phase_tools_and_review_contract[None]` and `[16384]` | exact `tool_access` dict | adds C369's `canonical_workspace_task_attached` | C369 |

  - **Why it matters.** The checks for older behaviour are still green, but these tests no longer guard what they were written for, and a real regression in these areas would sit among known failures.
  - **Fix:**
    - pin each test to its own explicit policy version (`replace(binding, policy_version="2.70.0")`) instead of the moving default;
    - update the preview expectation;
    - after each policy bump, run every test file that names a policy or discovery version.
  - **UI:** the 3 UI test files in the batch pass, 73/73 (`batch-ui-tests.txt`).
- **L1 (record/convention): new lines with the wrong line ending.** Python reads either ending the same way, so behaviour is unaffected, but this breaks the preserve-endings rule, and the receipts record only unchanged-line preservation (which is true):
  - **C360:** `src/agent_rocko/harness_routing.py`, previously all CRLF, gained 11 LF lines (now 2,348 CRLF / 11 LF).
  - **C360:** `src/agent_rocko/mediated_tool_builtin.py`, previously all CRLF, gained 2 LF lines (lines 1660–1661 area).
  - **C355:** `tests/ui/skill-candidate-panel.test.mjs`, previously all LF, gained 35 CRLF lines.
  - **Minor, C347:** `tests/ui/model-workspaces.test.mjs` appended 39 CRLF lines after an LF tail; this matches the file's majority.
  - **Fix:** use each file's own ending for future edits. Any normalization of exactly these lines should be its own recorded change.
- **L2 (contract, pre-existing): six GET examples use an action their own published enum doesn't allow.** C346 fixed the Canvas case (my C344 D4). A sweep finds six more, all present before C345:
  - `artifact-storage-budget` (`storage_budget`)
  - `capsule-memory-get` (`memory_get`)
  - `capsule-memory-search` (`memory_search`)
  - `agent-profiles` (`profiles`)
  - `orchestrator-workflow-draft` (`workflow_draft`)
  - `orchestrator-workload-context` (`workload_context`)

  Contract-validating clients would reject them; the runtime accepts them. The regenerated OpenAPI and manifest still match the committed bytes.

  **Fix:** add the values to `_OPENAPI_QUERY_PARAMETER_SCHEMAS` in `api_contracts.py`, plus one contract test that every GET example's action is inside its published enum. Evidence: `contract-check.txt`.

## Code-supported risks and notes

- **R1: candidates can be managed only while a finished workflow is selected.** The new "Saved proposed skills" inventory (archive/delete) lives inside the capture panel, which is hidden unless a finished, owner-matching workflow with eligible worker outputs is selected (`skill-candidate-panel.js:165-174`). Once an owner reaches the 128-candidate limit, new captures are refused until something is deleted, but the delete controls are reachable only through such a workflow. Fix: render the inventory outside the capture panel's hidden container.
- **R2: the copy path is computed twice.** `workspace_artifact_handoff.py:18` rebuilds the copy path itself instead of using `workspace_materialization._root`/`experiment_root`. They agree today, but if `_directory()` normalizes the state path (links, casing), the clean 409 falls back to the old 500. Fix: derive `copy_root` from `_root(authority)`.
- **R3: duplicated lines (cosmetic).** The `skill_candidates` read block repeats two statements (`orchestrator_application_services.py:454-458` and `459-463`).
- **R4: possible lock wait on candidate delete.** It locks the skill-package database, then the learned-artifacts database. Package qualification uses the same order, which is good. I did not prove the publication path's order. The worst case is a 5-second "database is locked" retry, not corruption.
- **C371, terminal drain** (`orchestration_workflow_runtime.py`):
  - It waits at most 30 seconds, never re-enters a supervisor that is still draining, and fails closed with cleanup-required.
  - The 1-second wait doesn't wake on shutdown, which costs at most 1 second.
  - The unchanged lines and endings are preserved. Codex notes the running live process still uses the pre-fix code.
- **C373, action feedback.** Two messages now point to `{"action":"capabilities"}`, which both `orchestrators.read` and `orchestrators.plan` really support. The file's LF convention is kept.
- **A miss in my C344 audit.** The new `skill-candidate-panel.js` wasn't in the served UI file list, so the panel would not have loaded in the real app; C347 fixed it. I have now checked that all 86 imported UI modules are served.

## C344 follow-up (verified in source)

| C344 item | Fix | Where |
|---|---|---|
| D1: missing test record | C345 addendum (C344 unchanged) | ledger C345 |
| D2: importer identity | UI principals → `user` | `workflow_skill_candidates.py:88` |
| D3: "unreviewed" label | UI says "Source work `<status>` (not accepted)"; tool text changed in the **new** discovery 51 only | `skill-candidate-panel.js:123`, `mediated_application_services.py:1208-1213` |
| D4: Canvas enum | `inspect_workspace_file` added | `api_contracts.py:166` |
| R2: missing copy gave 500 | Exact copy-root absence → 409 | `workspace_artifact_handoff.py` |
| Frontmatter encoding | `json.dumps(description)` | `workflow_skill_candidates.py:96` |
| Duplicate save | "Already saved" when replayed | `skill-candidate-panel.js:150` |

## What holds up

**Integrity**
- 130/130 recorded changes link up. The only break is `tests/foundation/test_workspace_commands.py`, recorded for the first time in C366; its starting bytes equal the frozen 27 Sep delivery.
- Every current file matched its last recorded hash at the start of the audit. Saved originals exist for every starting point.

**Line endings**
- 56,974 unchanged lines are byte-exact, including endings, across 68 files.

**Catalogs** (full method: 65 capabilities plus ALL, both coordination modes)
- Discovery 1–50: 6,600/6,600 identical to the pre-C345 tree.
- Each new version changes only its intended scope:

| Version | Change |
|---|---|
| 51 | Candidate tool wording (orchestrators) |
| 52 | Browser effects 1.1, with pre-approval validation |
| 53 | Adds `replace_text` |
| 54 | Adds `create_file`; `write_file` 2.0 makes the current hash required |
| 55 | Adds `append_text` |
| 56 | No catalog change; filtering happens per task at runtime |

- Policies 2.69–2.74 map to discovery 51–56, and the context-policy and tool-contract tables cover them.

**Write tools (C358/C360/C362/C364)**
- `replace_text` and `append_text` require a 64-character current hash, an allowed path and the existing size limits (`task_workspace_authorization.py:367-386`).
- `create_file` can't carry a hash (`additionalProperties: false`), so it can never overwrite an existing file.
- From discovery 54, `write_file` requires the current hash in its schema, so a missing hash is refused before any attempt is reserved. Older versions keep their exact behaviour.
- `append_text` reads the whole file (no paging) and writes it back with a hash check, so stale or racing appends fail and nothing is truncated.
- Every write shares the existing finite write counter; no attempts are refunded.
- The new error messages explain CRLF mismatches and ambiguous matches without normalizing anything.

**Candidates (C353/C355)**
- Inbox, archive and delete are checked against the owner's `read_content`/`publish_content`. Disposition refuses any operation or coordination context.
- Retained limits (128 per owner, 1,024 total) are counted inside the import transaction.
- Delete:
  - is allowed only for archived packages with no qualification or publication reference;
  - checks every file against the manifest and refuses links before unlinking anything;
  - writes a durable marker first, which import, qualification, publication and loading all respect;
  - can be retried after a crash.
- Workflow evidence is untouched.

**Review independence (C350)**
- One conservative check (equal models, or an unresolved "configured-default" on the same CLI provider, are not independent) is used everywhere: admission, planning, primary-route checks, saved-author review and recovery.

**Context 16/17 and the final turn (C356/C366)**
- Exact completion facts are retained from an allowlist of fields, at most 2 KB each, and labelled as past evidence.
- The final turn offers no tools.
- Requests with no tools accept only complete, ordered, non-reused earlier tool exchanges.

**Browser (C347/C348)**
- Interactions are validated by one shared check, and an invalid request is returned before any approval.
- The visible-browser launch is opt-in only; no production code turns it on.

**Other checks**
- **Served UI:** all imported modules are served.
- **API contract:** the regenerated OpenAPI and manifest match the committed bytes.

## What I ran, what it covered, what I did not verify

**Snapshot:** fingerprints of 68 files before any run (`final-bytes-identities-before-run.json`). They include the bytes C371 and C373 later recorded, apart from the C373 test, which was created afterwards and checked separately. None of the 68 changed during my runs.

**Ran** (fixtures only):
- full catalog builds for the pre-C345 tree (discovery 1–50) and the current tree (1–56);
- contract regeneration;
- the D1 reproduction (2 passed) and the exception probe (1 passed);
- one run of the batch's own 30 Python test files on the current bytes: **529 passed, 2 skipped, 6 failed** (T1). I re-ran the six failures alone with tracebacks.
- the 3 UI test files: **73/73 passed**.

The C371 and C373 tests, written while I was reviewing, were not in my run; Codex reports them passing. Don't add my numbers to Codex's totals.

**Not verified:**
- the 12 live qualification receipts (model behaviour, screenshots, ratings);
- native/installed delivery and Linux containment;
- the publication path's lock order (R4).

## Changes made

None to source, ledger, scorecard or Codex evidence. New files:
- `E:\AgentRocko\2026-10-02-CLAUDE-HARNESS-C345-C369-AUDIT.md`
- `artifacts/maintenance/claude-harness-c345-c369-review-20261002/`

**Suggested order for Codex:**
1. D1, the filter-before-build fix plus a lookup test.
2. T1, update the six stale tests so the batch is green again.
3. L2 enum values plus a contract test.
4. R1 inventory placement.
5. L1 and R2–R4 as convenient.

Please record this audit as a receipt.
