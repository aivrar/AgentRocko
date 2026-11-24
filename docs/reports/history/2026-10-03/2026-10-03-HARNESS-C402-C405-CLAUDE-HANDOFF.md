# Focused harness checkpoint and Claude review request: C402–C405

2026-10-03. The user authorized a pause for a focused Claude review after repeated operator setup mistakes. This is a source-development checkpoint, not installed acceptance. **Do not build, install, activate, download, run models, or restart WSL for this audit.** No such action is needed to review these changes.

## Read first and canonical scope

1. This handoff.
2. `2026-10-03-HARNESS-CAMPAIGN-ADMISSION.md` — current exercise, C397–C405, strengths and unproven claims.
3. `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md`.
4. `docs/reports/audits/2026-09-26-four-donor/HARNESS-QUICK-REFERENCE.md`.
5. `docs/reports/audits/2026-09-26-four-donor/work-ledger.json` — authoritative receipts, ending at C405 after recording this checkpoint.
6. `docs/reports/audits/2026-09-26-four-donor/WORK-BLOCKS.md` and `COMPLETION-LOG.md`.
7. `2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md` — wider ledger; current work is the harness, not donor/media/backup/native-build work.

The wider exploration is in `side_auditor/`; do not reopen the entire research backlog for this audit. We are qualifying bounded local coding with a lead, worker and independent reviewer. Speed and quality both matter. Keep changes small and complete; no speculative refactors, repeated green testing, global cleanup or unrelated work.

## What is proven, and what is not

- C400 previously completed a real small edit: native Qwen at 16K context, independent Grok approval, Astra explicit finish/delivery without operator continuation. Exact files and evidence are saved in `artifacts/maintenance/harness-context-original-live-20261003/`.
- C401 returns an informational hash-bound read-back hint from a successful localized edit. It does not execute a read or grant permission. `artifacts/maintenance/harness-edit-readback-hint-20261003/`.
- C402 attempted dynamic difficulty/reactor help. Qwen made reads but no edits; Grok rejected both rounds correctly. Actual schema-selection logs show the editor was absent on 11 of 14 tool-bearing worker turns. This is a harness problem; it is not a fair model-only failure result.
- C403 adds a bounded literal source-page lookup. C404 reserves the authorized reader/editor pair together in new runs. These are tested in source, **not yet qualified with a native live edit**.
- C405's two subsequent attempts did not create a workflow. The first stopped at stale child routing. The second was cancelled because my helper had not established the child update it claimed. No Qwen or Grok inference ran in either setup attempt.
- No additional accepted campaign version, formal nonempty reviewer-suggestion admission, controlled speedup or learned-procedure utility has been proven here. The existing 20-paired-case learning gate remains; do not manufacture examples or call transcript retention “learning.”

## Review targets

### 1. C403: exact bounded source locator

Packet: `artifacts/maintenance/harness-workspace-find-page-20261003/`.

Read `README.md`, `source-changes.json`, `legacy-catalog-check.json`, `api-contract-check.json`, `line-endings-check.json`, `manifest.json`; originals and frozen final source are included. The packet contains eight recorded source/test files:

- `src/agent_rocko/workspace_file_edits.py`
- `src/agent_rocko/workspace_experiment_application_services.py`
- `src/agent_rocko/workspace_task_tools.py`
- `src/agent_rocko/harness_routing.py`
- `src/agent_rocko/mediated_tool_builtin.py`
- `src/agent_rocko/mediated_model_tools.py` (policy enrollment set only in this receipt)
- `src/agent_rocko/mediated_tool_contracts.py`
- `tests/foundation/test_workspace_literal_source_page.py`

`find_text` is an optional case-sensitive single-line literal, capped at 1024 UTF-8 bytes. It uses the existing copy authorization, lock, safe regular-file read, whole-file SHA, 512 KiB file and 32 KiB page caps. It returns an exact line page at the first match at/after `start_line`, with explicit miss/partial/continuation metadata; no regex or execution. Only discovery57/policy2.77/file-tool1.1.0 adds the query. Earlier catalogs are unchanged.

Final evidence: 60 distinct relevant cases pass across the focused reader and discovery runs. The 13 new reader cases fail against the original reader. Two real workspace capability catalogs across versions1–56 give112 catalogs/850 identical definitions; this is **not an all-application catalog claim**. Five generated API/schema files match published bytes. The generated core manifest has a narrower scope than the combined published manifest and was not copied. 9662 unchanged source lines/endings preserved.

Mistakes retained: initial missed discovery registration; new tests initially assumed wrong application-service envelope fields. Final logs are `new-cases-final-confirmed.txt` and `discovery-integration-tests.txt`; the 34 existing focused cases passed in `focused-tests-final.txt`. That latter run's single failure was the new helper, subsequently fixed. Logs use PowerShell UTF-16 encoding.

### 2. C404: task prerequisite schema reservation

Packet: `artifacts/maintenance/harness-task-tool-reservation-20261003/`.

Read `README.md`, `source-changes.json`, `self-audit.json`, `final-tests.txt`, `line-endings-check.json`, `manifest.json`, originals and frozen final source. Do not rerun its sealed one-time edit/record scripts.

Changed production files:

- `workspace_task_tools.py`: derives reader/replace prerequisites only from a canonical workspace task and a filtered visible manifest, discovery57+.
- `orchestrator_fabric.py`: forwards those prerequisites through actual recursive execution.
- `mediated_harness_composition.py`: forwards to the sole mediated runner.
- `mediated_model_tools.py`: validates role-visible IDs, saves exact nonempty prerequisite metadata, and reserves these schemas before projecting evidence/reply sizing for context20 only.
- `mediated_context_rollover.py`: enrolls new runs at context20 with distinct media type; old versions stay supported.
- `mediated_context_tools.py`: context20 uses the unchanged exact reader definition.

Tests: new `test_workspace_task_schema_reservation.py`, plus one deliberately updated stale discovery assertion in `test_task_workspace_authorization.py` (56→57).

Review for: authority preservation, correct reservation in both projection and final tool selection, actual encoded16K fit/reply floor, exact restart/replay binding, unchanged versions1–19, CLI/hosted/local compatibility, and wrapper forwarding. The normal workflow test exercises the real composition path and effect checks; the constrained capacity test shows the old policy dropping the editor and the new one retaining reader/editor/archive within the same capacity. No model-specific branch, parser for text tool calls, context increase or turn-limit increase was added.

Final result: **125 tests pass in123.94s**, Ruff clean;19 old reader definitions,112 old workspace catalogs/850 definitions identical;11924 unchanged source lines/endings preserved. All final tests ran after the last production edit. `pyproject.toml` is unchanged.

Mistakes retained: guarded edit refused an inaccurate text pattern; two initial new-test helper mistakes; unconditional prerequisite enrollment initially broke44 legacy-policy fixture cases and was corrected to new-policy/nonempty-task enrollment. First related run had45 failures including the stale discovery assertion; the final125-case run includes and passes them. Do not dismiss those first failures as model failures.

### 3. Actual native failure evidence (C402)

Packet: `artifacts/maintenance/harness-current-choice-local-20261003/`.

Read `README.md`, `self-audit.json`, `actual-tool-visibility.json`, `missing-edit-schemas.json`, `worker-actions.json`, `case-costs.json`, `case-file-identities.json`, `observation-outcome.json`, `final-saved-events.json`, `final-saved-artifacts.json`, and `live-result/`.

Workflow `game-pages-selected-help-v1-20261003`; operations `workflow-aae6228b505f5599d151f678c59fe9b9-r0` and `-r1`. 16 native model calls,16 real file reads, no edits. Two final answers contain XML-like tool text; it was never executed. Grok made6 calls and rejected missing implementation. Native observed latency173.25s; Grok237.54s. The four files exactly equal C400, despite the copy's older original checkpoint still showing C400's earlier HTML change.

1123 cumulative events/59 streams/299 verified artifacts preserve earlier prefixes. They are cumulative, not additional independent trials. The first audit helper incorrectly asserted the editor was present on every turn; the retained operational trace corrected that assumption.

### 4. Help needed: permission-correct routing preflight, operator reliability (C405)

Packets:

- `artifacts/maintenance/harness-task-tools-live-20261003/`
- `artifacts/maintenance/harness-task-tools-live-continue-20261003/`

The source app ran the final C404 code with an owned headed AR Playwright/Edge UI. Reused isolated state `/var/tmp/ar-campaign-admission-20261003` in `linbox-Agent_Rocko`. Existing source-owned copy and roles:

- owner `game-pages-lead-20261003` (Astra)
- worker `game-pages-worker-20261003` (native Qwen)
- reviewer `game-pages-reviewer-20261003` (Grok)
- copy `game-pages-copy-20261003`

I explicitly rebound the idle owner to policy2.77 using the normal management service, but missed the child sessions. The lead inspected source, planned separate HTML and JavaScript tasks, then workflow creation failed because the reviewer remained on the previous policy. Nothing was saved or run for the worker/reviewer.

I then made two preventable setup errors:

1. First owner rebind attempt used `POST /orchestrators` instead of the published `/orchestrators/actions`;404, no effect. Corrected attempt succeeded; both receipts preserved.
2. My child preflight tried direct-user `GET /orchestrators?action=routing&capsule_id=<child>`;403 because the children are deliberately shared with the parent capsule, not that user principal. The read denial is correct; **do not widen grants merely to make the test convenient**. PowerShell continued into preparation despite that helper failure, and the next prompt falsely claimed the child update had happened. I cancelled the new request; cancellation completed with409 `model execution was cancelled`. No workflow or native/Grok call ran.

Please inspect the supported, permission-correct update path before another inference. Relevant code is `orchestrator_application_services.py` (read `routing`, manage `routing_rebind`) and `orchestrator_fabric.py` (`require_orchestrator_management_authority`, `capsule_routing_policy_status`, `rebind_capsule_routing_policy`). It may be possible for the owner to inspect/update its children with exact approval, or for the trusted user to perform an exact-CAS maintenance action using established metadata. Determine the actual supported path; do not guess, impersonate a principal, bypass a check, silently migrate historic runs, or create unnecessary replacement roles. Also assess whether the existing UI gives the user/owner a clear actionable stale-child diagnosis.

The next test must validate **all participating session policies, actual ready route, task scopes, finite budgets and baseline files before any model call**, then use one fresh normal request. Keep a bounded stop condition: one valid qualification; if models cannot finish, report the remaining limitation instead of extending limits indefinitely.

Evidence: first `chat-responses.jsonl`, `owner-routing-before.json`, failed and successful owner rebind receipts, `rebind_children.py`; continuation `setup-cancel.json`, `chat-responses.jsonl`, `pause-self-audit.json`, `setup-model-costs.json`, final saved events/artifacts, both `observation-outcome.json` (no workflow), and unchanged file reads. The two setup attempts have9 saved observed Codex calls totaling244.54s,323374 prompt tokens and5161 completion tokens; a cancelled unfinished call may add unrecorded usage. This avoidable cost belongs to my setup mistakes, not Qwen/Grok.

## Safe pause and resume constraints

All owned resources are stopped:

- source server10218: normal shutdown clean, no survivors; process session92138 exited0.
- headed governed browser: clean stop, no remaining workers/resources; session67169 exited0.
- native route `local.native-game-admission-20261003`: released normally, state stopped;3090 has no compute process.
- both senders and passive observers ended; no active workflow in these setup attempts.
- preview10219 was never started, because no changed game existed.
- unrelated3060 workloads, LM Studio, portable login profiles, Omni and other WSL state were preserved. No global WSL shutdown or broad process kill.

Native recipe stays unchanged: Qwen3.8-27B Q4_K_M,16K context, reasoning off, one slot, Buun b10888,3090 only. Configuration and reviewed plan are in first packet `local-configuration.json`/`local-plan.json`; existing profiles are used in place, never copied/read for secrets. No new downloads or model packs.

The captured source UI screenshot is `harness-task-tools-live-20261003/operator-ui/paused-checkpoint.png`; visually inspected, dark layout/no unused white area. It shows an older blocked message because the retained chat is scrolled above the latest request; do not call it proof of the latest result or a new game visual check.

The final export has1208 cumulative events/61 streams/320 verified artifacts, with all prior event prefixes unchanged. Source files still match C404. No app/native build, installation, activation, learning publication or source promotion happened.

## Audit scope / requested response

Review source and saved evidence first. Do not rerun passing suites unless you identify an uncovered material case. No full suite is needed. If a focused test is warranted, preserve originals/line endings and test only the behavior at issue. Record exact findings and a small supported resume procedure; do not edit Codex's ledger or sealed evidence. If you fix source, keep the original and exact diff in a separate audit packet and report hashes. The user invited your help; avoid another broad audit or unrelated feature work.
