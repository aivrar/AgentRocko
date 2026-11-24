# C415-C416: audit recorded and both preview defects repaired

Claude confirms the intended context-capacity/JavaScript slice is genuinely finished, with no safety or permission defect. Both modest preview defects are confirmed and now repaired in source. One final targeted run passes **61 cases**. No build, installation, activation, download, live model call, WSL startup or browser replay.

## C415: independent findings and corrected claims

The unchanged report is `2026-10-03-CLAUDE-HARNESS-C409-C414-AUDIT.md`; its evidence is `artifacts/maintenance/claude-harness-c409-c414-review-20261003/`. Its final source identities, replay, listener isolation and combined tests are recorded without editing the audit or any sealed packet.

The completed game stands: Qwen made the exact four-line edit, Grok approved its exact output, and Astra itself finished the campaign. Prior events/results are intact. Claude independently ran the 43 C413 cases together with related preview cases: 69 passed. These are independent audit results, not added to Codex's earlier totals.

Corrections to the older prose:

- C412's 18,347-byte preview was optimistic. Actual runtime result room was **16,653 bytes**, and both source pages fit with **206 bytes spare**. The omitted host note was mandatory overhead.
- The missing-origin fallback worked for user/UI callers; authorized capsule callers without live owned lineage were incorrectly refused before this fix.
- The browser state checks covered all six combinations but did not isolate the difficulty listener: each check selected the reactor afterwards. Source review and Claude's independent stub-DOM isolation confirm both listeners separately. No duplicate browser run is needed.
- The sealed script specifies `headless=False` and installed Edge. Journals record actions, not an independent attestation of browser mode. Screenshots were inspected.

## C416: small shared corrections

Five files changed:

- `src/agent_rocko/orchestration_workflow.py`: minimum initial fit and evidence capacity reserve the first-turn host cue built by the runtime's own note builder, using actual route identifiers, routed turn limit, default task budget and normalized workflow deadline. Workspace discovery reuse adds its mandatory cue. The preview reports `host_note_bytes` and its initial-turn basis. Required discovery schemas now use the runtime's `strict=False` serialization, closing the smaller schema-envelope discrepancy too.
- `src/agent_rocko/mediated_model_tools.py`: extracts the existing discovery cue into one shared helper. Its exact text and the original execution-note function are unchanged; runtime/saved request behavior is preserved.
- `src/agent_rocko/orchestrator_application_services.py`: resolves task lineage only for an owning capsule with mediated identity. If that host resolver reports no usable lineage via `PermissionError`, the already-authorized read preview excludes private request/grant overhead. Participant read checks remain. Canonical event validation errors are not swallowed.
- `tests/foundation/test_workload_evidence_capacity.py`: compares the preview with the real runner's `_context_message_budget` for the exact same request, with ordinary reads and canonical workspace tasks at two reply reserves.
- `tests/foundation/test_workflow_preview_payload.py`: owning/other capsule callers with/without mediated identity through the real service, participant authorization, no execution/admission, canonical request inclusion and forged-event rejection.

Capacity remains an **initial-turn estimate**, not guaranteed space for every later turn. Optional schemas, calls, receipts, later feedback/recovery and dependencies need more room. Minimum-fit tokens conservatively round the separately reserved cue. CLI-owned and unknown context stay unestimated. No permission, context, answer or time limit is increased; no model-specific exception is added. No routing-policy or tool-definition change.

## Verification and self-audit

Corrected regression fixtures fail on the old production bytes: two actual capacity mismatches and four actual capsule refusals. All pass after the fix. The final run on final bytes is **61 passed in 38.10 seconds** across:

- `test_workload_evidence_capacity.py`
- `test_workflow_preview_payload.py`
- `test_workload_context_preview.py`
- `test_participant_policy_preflight.py`
- `test_mediated_time_feedback.py`
- `test_mediated_request_target.py`
- `test_workspace_task_tool_visibility.py`

This covers runtime-budget equality, the read-only service boundary, impossible initial-context admission, unknown/CLI context, participant preflight, saved feedback compatibility, request target and fixture workspace-tool use. Unchanged C413 authorization suites and completed live/browser work were not rerun.

All five source chains match prior recorded hashes. **7,379 unchanged lines** retain exact bytes and line endings, including CRLF in `mediated_model_tools.py`. The execution-note AST and discovery cue text are unchanged. Ruff reports only the already-recorded E731 lambda in unchanged memory-access code; no new lint finding. No production edit followed final tests.

Disclosed setup mistakes:

1. Initial new fixtures selected a sorted reviewer while setting a worker phase and supplied incomplete mediated identity. The helpers were corrected before the six valid old-code reproductions. Initial failures are not regression proof.
2. The first after run put scratch state inside the repository. The existing workspace-copy safety check refused it; 13 passed and five setup cases failed. The final run used a fresh external temp folder and passed. Logs are retained. Automatic approval review blocked scratch-folder deletion without a detailed reason; these temporary folders remain, no process is running, and no source fix is blocked.

Original game files and sealed acceptance are unchanged. No further tests, inference or build are needed to close these defects in source. Installed/native and cross-OS evidence remain separate.

## Efficiency adjustments for subsequent qualifications

- For an operator plan with N distinct edit regions, explicitly choose a sufficient finite grant, normally N + 1, or plan a verified combined edit. Never silently increase user permission. C412's three-write grant for four regions caused avoidable follow-through; its diagnostic is still useful.
- Future visual oracles should inspect help immediately after each selector change so one listener cannot mask another. Claude's isolation already closes the current product gap.
- The next live exporter should retain new events/artifacts plus immutable predecessor-packet identity and per-stream previous count/final hash, verifying against that sealed baseline. This is an exporter recommendation, not a production feature delivered here. No cumulative export was needed for this source-only follow-up.
- The lead's repeated-context cost is measured, but there is no demonstrated need for a new caching or orchestration refactor here.

## Reference and handoff

- `docs/reports/audits/2026-09-26-four-donor/work-ledger.json`: C415/C416 receipts and current checkpoint.
- `HARNESS-ACTIVE-ROADMAP.md`, `HARNESS-QUICK-REFERENCE.md`, `WORK-BLOCKS.md`, `COMPLETION-LOG.md` in that directory: focused queue.
- `2026-10-03-HARNESS-JS-SLICE-COMPLETION-RESULTS.md`: completed original slice with a pointer to these corrections.
- `2026-10-03-HARNESS-CONTEXT-CAPACITY-RESULTS.md`: retained C410-C412 history.
- `2026-10-03-CLAUDE-HARNESS-C409-C414-AUDIT.md` and `artifacts/maintenance/claude-harness-c409-c414-review-20261003/`: unchanged independent report/evidence.
- `artifacts/maintenance/harness-capacity-audit-followup-20261003/`: read `source-changes.json`, `source-diff.txt`, `source-static-audit.json`, `self-audit.json`, `final-tests.txt` and `manifest.json`. Exact originals/final source, before/final logs, line-ending checks and audit-file fingerprints are retained.

The intended JS slice remains finished; both audit defects are repaired in source. Broader reviewer-proposal admission into a further accepted version, learned utility, installed/native, clean-machine and cross-OS qualifications remain separate. No rating or item-verification status is inflated. Sealed scripts are records, not instructions to rerun effects.
