# Harness C137-C139: combined independent audit handoff

2026-09-28. The user requested a larger source batch before the next Claude audit. Review C137 as well as C138/C139: C137 has not yet had that audit. Nine production files and five test files across three receipts. No packaging, installation, activation, new dependencies or model downloads. Installed guardian remains stopped; owned Qwen model and temporary CLI credentials removed; AR WSL stopped. User LM Studio and Omni left alone.

## Source of truth and rules

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness audit intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
- [Research entry](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [research index](side_auditor/README.md).
- [Prior Claude C134/C135 audit](2026-09-28-CLAUDE-HARNESS-C134-C135-AUDIT.md), accepted in C136. Do not repeat its unchanged checks.
- Harness only; assistant fixes it directly. Preserve authority, cancellation, deadlines, owned resources and exact replay. No speculative cleanup or unrelated creative/donor work. No broad tests or builds for audit. Source tests are authorized; app packaging/install/activation require permission. Do not start installed guardian or replay activation scripts. Keep portable paths and original LF/CRLF bytes. Git is not a clean baseline: use saved originals and receipt hash chains. Do not touch user LM Studio models or Omni.

## Review scope

| Receipt | Production code | Review focus |
|---|---|---|
| C137 | orchestrator_application_services.py; durable_agent_graph.py; orchestrator_fabric.py; conversation_branches.py; workspace_session_bindings.py; workflow_delivery_journal.py | Validate before task-slot reservation; exact plain/shared/conversation retries; collisions/concurrency; uncertain publication retains reservation; context initialized only after admission. |
| C138 | native_cli_provider.py; mediated_model_tools.py | Complete-response diagnostic facts; content privacy/finish allowlist; one policy-persisted format correction; unchanged budgets and authority; no replayed tools; no retry on cleanup/cancellation/indeterminate work; legacy policy compatibility. |
| C139 | workspace_commands.py | Return exact command from saved host request for review; preserve old record hashes; override untrusted child command fields; fresh/read/replay/running/interrupted paths and existing access checks. |

All paths above are under src/agent_rocko/. Tests: C137 adds test_capsule_creation_admission.py and updates test_conversation_branches.py/test_workspace_session_bindings.py; C138 adds test_mediated_protocol_recovery.py; C139 adds test_workspace_command_receipt.py, under tests/foundation/.

## Evidence index

- [C137 handoff](2026-09-28-HARNESS-C137-CLAUDE-AUDIT-HANDOFF.md) and [results](artifacts/maintenance/harness-capsule-create-admission-20260928/RESULTS.md). Its directory contains SOURCE-REVIEW.md, source.diff, source-identities.json, originals/, focused/adjacent/baseline logs and natural137/.
- [C138 results](artifacts/maintenance/harness-response-recovery-20260928/RESULTS.md), [source review](artifacts/maintenance/harness-response-recovery-20260928/SOURCE-REVIEW.md), [diff](artifacts/maintenance/harness-response-recovery-20260928/source.diff), [identities](artifacts/maintenance/harness-response-recovery-20260928/source-identities.json). Same directory: originals/, before.txt, before-native.txt, focused-tests.txt, guard-tests.txt, adjacent-tests.txt, privacy-tests.txt, private-label-before.txt, lint.txt, Linux-selection/attempt logs, comparison-conditions.json and cleanup-verification.json. natural138/ and natural138b/ retain full live evidence; each result.json includes exact isolated state root. natural138b/worker-output.txt and reviewer-output.txt are hash-checked exports.
- [C139 results](artifacts/maintenance/harness-test-command-receipt-20260928/RESULTS.md), [diff](artifacts/maintenance/harness-test-command-receipt-20260928/source.diff), [identities](artifacts/maintenance/harness-test-command-receipt-20260928/source-identities.json). Same directory: originals/, before.txt, before-running.txt, focused-tests.txt, wire-receipt-test.txt, lint.txt, saved-live-receipt.json, saved-receipt-read-output.txt, saved-comparison-artifacts.json, worker-verification.json and final-process-state.json.
- Evidence scripts record how a run was performed. Do not rerun existing live tags or assume drivers are general test frameworks. Use a fresh state/tag for new execution; old request/credential/effect identities must not be reused blindly.

## Results and honest limits

C137:64targeted passes;2catalog assertions also fail against saved pre-change code; one unchanged lint finding. C138:205distinct relevant passes;17Linux process cases do not run correctly on Windows and the Linux runtime lacks pytest;1platform skip. C139:48targeted passes. No full-suite claim. Original line-ending bytes and root pyproject hash preserved. Test setup/assertion corrections are recorded rather than hidden; see results.

C138b reaches the local worker: lead Sol medium, Qwen3.8-27B16K/4K worker, Astra medium reviewer. Qwen uses5calls,85.417s inference,1write and1exact authorized test run;4tests pass and only stats.py changes. Reviewer checks actual evidence and blocks solely because the saved test result omitted invocation fields. C139 repairs that view; a real read as the reviewer returns the exact command and unchanged original receipt. No repeat worker inference, file writes or tests were needed. The reviewer has not been called again, and the blocked workflow has not been rewritten as accepted.

The first C138 run retained the old isolated fixture, which omitted the API-examples binding and did not explicitly identify precreated agents as existing. It reached ready-without-run and was ended through normal cleanup. The corrected fixture changes are disclosed, so C138b is not an unchanged performance comparison. C137's exact malformed answer was not retained; neither C138 live run triggered format correction. That fix has deterministic failure/reconstruction evidence, not a claimed live recovery.

## Next sensible work

Audit this batch, then continue the saved reviewed task using existing code/test evidence, with no unnecessary repair/test rerun. Verify final reviewer approval and owner delivery through AR. Preserve the retained blocked/rejected evidence. Investigate the lead's5unnecessary status reads only within existing workflow feedback/routing, without broad new orchestration mechanisms. Do not inflate this small-task success into general unsupervised coding readiness.

B09-03 remains open. C129/C132 native rollback fixes are still source-only and the installed guardian must stay stopped. B10 installed gates and unavailable Apple/other-Unix qualification remain separate. Size/portability remains deferred. The new command-result fields are additive; no API request schema, routing policy or dependencies changed.
