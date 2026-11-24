# Claude audit handoff: harness C127

> **Latest, C128 (2026-09-28): independent audit accepted; no defects found and no code changed.** [Claude report](2026-09-28-CLAUDE-HARNESS-C127-AUDIT.md) confirms both replay fixes and unchanged authority boundaries. Its seven additional adjacent test files passed **124 tests in 223.32s**; [saved log](artifacts/maintenance/claude-harness-c127-review-20260928/replay-adjacent-tests.txt) was reviewed without rerunning. Codex verified all five current/original hashes, LF, unchanged pyproject and both C126 fixes: [verification](artifacts/maintenance/harness-saved-reply-recovery-20260928/audit-acceptance.json).
>
> C124-C125 audit O1/O2 are independently verified in source. O3 polling observation remains for the next useful workflow; broader B09/B10 and installed qualification remain open. The small extra candidate read under the chat lock needs no speculative change. The audit-request text below is historical; do not repeat it. No build, install, models or service changes.

2026-09-28. **Stopped at the requested audit checkpoint. No build, package, installation, activation, downloads or live models.**

## Read first

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
- [Work ledger: C127 and B09-03](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)
- [Harness intake and prior milestones](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md)
- [C127 results, exact verification history and limits](artifacts/maintenance/harness-saved-reply-recovery-20260928/RESULTS.md)
- [Exact source diff](artifacts/maintenance/harness-saved-reply-recovery-20260928/source.diff)
- [Five-file source manifest](artifacts/maintenance/harness-saved-reply-recovery-20260928/source-changes.json)
- [Audit that raised O1/O2](2026-09-28-CLAUDE-HARNESS-C124-C125-AUDIT.md)
- [C126 acceptance](artifacts/maintenance/harness-c124-c125-audit-acceptance-20260928/RESULTS.md)
- [Previous handoff](2026-09-28-HARNESS-C124-C125-CLAUDE-AUDIT-HANDOFF.md)
- Research entry: [side_auditor/START_HERE.md](side_auditor/START_HERE.md) and [findings map](side_auditor/FINDINGS_MAP.md).

## Scope and rules

Harness only; the assistant directly repairs the harness. Small complete fixes, targeted tests, no speculative refactors or unrelated donor work. Preserve unrelated edits, line endings and historical failures. Git is not a clean baseline: use saved originals and receipt hashes. Do not rerun historical edit/probe scripts. No build/package/install/activation without explicit user permission. Keep the installed guardian stopped under B10-03 and leave user LM Studio alone. No downloads/new runtimes; Grok is near quota. No delegated agents were used.

## Audit this slice

1. `src/agent_rocko/model_harness_runtime.py`: `_saved_reply_context` and its ordinary-chat/notification replay callers. Completed replay now returns no fresh inference input, plus the request's historical receipt head. The outer response schema is unchanged; context semantics deliberately change on replay. It does not return the original/current full context. Prompt/system authority and notification provenance must still be checked. No projection, summary, model, tool, checkpoint or new canonical event should run.
2. `src/agent_rocko/task_build_authorization.py`: exact completed-request branch inside existing session/grant leases. Match old grant and canonical user message before skipping candidate lookup. No permission renewal or new effects. New and unfinished requests still require candidates; manual workflow grants unchanged.
3. `tests/foundation/test_saved_reply_recovery.py`: four reproduced failures, two for actual context overflow and two for simulated candidate removal through the application service. Check fixture isolation and denial coverage.
4. Existing tests changed in `test_model_harness_runtime.py` and `test_workflow_notification_runtime.py`: deliberate removal of full-context replay dependency. Existing no-second-call, origin and receipt assertions remain.

## Evidence and results

Artifacts: `artifacts/maintenance/harness-saved-reply-recovery-20260928/` contains originals, diff, hashes, before/after test logs, lint and verification JSON. Four new tests fail before fixes. Combined targeted run: 129 passed / 1 obsolete expectation failed (48.58s); corrected only that expectation and reran its case: 1 passed (5.83s). **130 distinct final cases pass.** No full suite, no successful-suite repetition. All five files lint clean; LF preserved; root pyproject unchanged. Fake executors/temp stores only, no UI screenshots or live-model qualification this slice. Candidate deletion is simulated; nothing built or deleted in the live app.

## Remaining / resume

C124-C125 audit O1 and O2 addressed in source, pending this independent review. O3 advisory polling observation remains for the next useful real workflow; do not replay C122 merely to inflate evidence. C122 was prescribed model-owned execution, not proof of autonomous planning. Broader B09/B10 and stopped installed-app blockers remain in the source of truth; this slice does not certify installed readiness or remove event-store/session-policy bounds. Review findings should be added as a new ledger receipt; do not silently overwrite C127 evidence.

All owned checks are complete and no long-running process was started. Stop for audit before the next implementation slice.
