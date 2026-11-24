# Remaining practical qualification gaps

Reviewed 2026-10-25 after the completed 19-option local inference engine operation. This is an evidence review, not a new app test, security certification or authorization to access external accounts. No app state, credentials, models or processes were changed.

“No full live qualification found” means none was established by the reviewed records. It does not mean no automated test exists or that every historical evidence directory was exhaustively searched. Older September readiness lists are historical and must not reopen work completed in October.

## Least-proven user workflows

| Priority | Area | Existing evidence | Missing practical proof |
|---|---|---|---|
| 1 | Real accounts and reusable browser sign-in | Six built-in connector adapters, encrypted credential handling, OAuth/refresh/permission unit tests; October 18 research proposal | A real chat-led connection, harmless authorized read/draft, renewal/revocation and delegated access. Saved named browser profiles/user handoff were proposed, not delivered by that report; both current browser creation paths still use new_context without a saved-state/profile input. |
| 2 | Fresh-machine onboarding and whole-user recovery | Actual fresh WSL import, normal-user launch, partial-import refusal, rollback and unusual-backup recovery on this computer | A second physical PC with a different Windows account/hardware/drive path; complete restore of a disposable user's chats/projects/model bindings/credentials, documenting which secrets require sign-in again. Existing small recovery tests do not prove this whole-user journey. |
| 3 | External clients and remote operation | Gateway inference/creative transport, Windows publication/refusal and LM Studio lifecycle tests on this host; MCP/ACP authority/transport tests | A real second-machine client consuming inference and creative APIs, streaming, cancellation, authentication/revocation and reconnect. Gateway closeout explicitly excludes a separate physical remote machine. General outbound MCP account connectivity is a distinct implementation gap, not something the AR MCP server alone provides. |
| 4 | Scheduled unattended work | Scheduled restart/single-execution/cancel/deadline and dispatcher/backoff tests; schedules UI repair | A recorded normal-user journey from chat scheduling through due-time execution, restart/missed-time handling, no duplicate effects and automatic delivery. No complete real-use qualification was found in this review. |
| 5 | Cross-boundary adversarial use | Numerous permission, credential, ownership, path and grant tests | A dedicated practical exercise combining untrusted web/email content with delegated tools; verify account/project separation, revocation and diagnostic redaction through actual clients. This is a recommended qualification, not a newly discovered vulnerability. |

## Areas tested substantially, with important remaining boundaries

- **Resource management:** short overlap and cleanup cases exist; no maximum-window multi-sequence, sustained mixed LLM + weighted creative workload, or inference multi-GPU scaling qualification follows. The new engine operation explicitly qualifies its listed compact profiles, not advertised maxima.
- **Creative production:** real products and two-GPU component placement were exercised. The Dead Air closeout still excludes a cold one-prompt production, weighted music/SFX breadth, AR vision/listening review, active music cancellation and controlled mid-render interruption. These are known gaps, not a neglected entire creative subsystem.
- **Learning and memory:** compaction, archive search and skill capture/reuse have substantial tests. Controlled skill-benefit comparison hit provider limits, and a genuinely blind compacted-memory usefulness experiment remains unproven. Do not label memory untested or claim measured learning gains.
- **Self-repair:** staged source qualification, actual source adoption, restart and continuation were exercised. Unattended one-prompt repair and a general opt-in repair mode remain distinct unqualified/unimplemented outcomes; partial self-update evidence does not deliver that mode.
- **Heterogeneous portability:** only available hardware can be physically qualified here. AMD/Intel GPU paths, many-GPU home labs, a fresh Windows account/machine and non-Windows platforms are not certified by these Windows/WSL/RTX results.

## Recommended next focus

Begin with a small release-readiness and real-account operation: a disposable complete backup/restore rehearsal; an external-client pass from a second PC when available; then one mail provider plus GitHub and one reusable browser sign-in. Exercise schedule/restart/delivery and authority boundaries with those same disposable fixtures. This covers new integration boundaries instead of repeating engine smoke tests. External messages/publications need the user's explicit task authorization.

Keep broader mixed-load, creative, learning and self-repair qualifications as named follow-up scopes. Avoid using a passing UI tour, automated test count or an engine load as proof that these user workflows work.

## Sources checked

- [Latest engine report](../../../artifacts/maintenance/local-inference-refresh-20261023/OPERATION-REPORT.md).
- [Connector/sign-in research and current gaps](../../../side_auditor/account-connectors-2026-10-18/RESEARCH-AND-PLAN.md).
- [Gateway closeout](../../../artifacts/maintenance/gateway-completion-20261018/README.md).
- [Portable release proof and limits](../../../artifacts/maintenance/current-portable-release-20261019/RESULT.md).
- [Practical deep-dive coverage](../../../artifacts/maintenance/public-readiness-deep-dive-20261020/COVERAGE.md).
- [Latest harness closeout](../../../artifacts/maintenance/harness-continuation-20261021/AFTER-OP-REPORT-20261022.md).
- [Creative closeout and open findings](../creative/2026-10-23-DEAD-AIR-AFTER-OP-REPORT.md).
- Current source/tests: browser_control.py, connectors/providers.py, connector_application_services tests, mcp_server.py, remote_node_authority.py, test_workflow_scheduled_start.py, test_schedule_dispatch_service.py, test_runtime_backup.py and test_mcp_live_authority.py. Source/test inspection was read-only; no test suite was rerun for this review.
