# Claude audit handoff: harness C115–C116

**Current audit checkpoint: C124-C125.** [Complete Claude handoff](2026-09-28-HARNESS-C124-C125-CLAUDE-AUDIT-HANDOFF.md) and [C125 results](artifacts/maintenance/harness-audit-followups-20260928/RESULTS.md). Exact completed replay, pending-grant status, source-line numbering and cosmetic notices are fixed and verified in source. Final checks: 69 backend passed/1 platform skip, 30 client passed, source browser/screenshots passed. Corrected test mistakes and exact pyproject restoration are documented. Stop for audit; no build/install/activation. Older entries below are historical.

**Latest: C124, workflow follow-up guidance.** [Results and limits](artifacts/maintenance/harness-workflow-follow-up-20260928/RESULTS.md), [two-file manifest](artifacts/maintenance/harness-workflow-follow-up-20260928/source-changes.json): queued owner work now explicitly distinguishes waiting for notification from reading terminal evidence or reporting a blocker. Fresh status/control requests remain available. 72 targeted tests and one live Codex medium decision probe pass; the probe uses synthetic running-state evidence and made zero tool calls, not a repeat of C122. Guidance does not enforce a polling ban. Next: this audit's O2 completed-message replay; O1/O3/cosmetic notes and broader B09/B10 remain open. No build/install/activation. Earlier entries below are historical.

**Latest: C123, independent C117-C122 audit accepted.** [Review and dispositions](artifacts/maintenance/harness-c117-c122-audit-acceptance-20260928/RESULTS.md) and [Claude audit](2026-09-28-CLAUDE-HARNESS-C117-C122-AUDIT.md): complete current-file pages now report complete; partial pages remain partial. The [two-file superseding manifest](artifacts/maintenance/claude-harness-c117-c122-review-20260928/source-changes.json) matches current source and the prior ledger chain. Claude's 18 passing file-reading tests and reproduction were reviewed, not repeated. C122 proves prescribed model-owned execution, not autonomous task decomposition. Next: reduce redundant owner polling; this audit's O1-O3 and cosmetic notes remain tracked under B09-03. Older entries below are historical. No build/install/activation or model calls.

**Latest live evidence: C122.** [Uninterrupted journey results](artifacts/maintenance/harness-current-source-journey-20260928/RESULTS.md) and [saved verification](artifacts/maintenance/harness-current-source-journey-20260928/journey122/verification.json): owner-created workflow, Qwen16K edit/four real tests, independent Astra review and automatic owner completion accepted in249.093s with one write/run and no supervisor rescue. Cleanup is clear. No production code/build/install changes; C121 and prior manifests still define source identity. Remaining concrete efficiency issue: five initial owner status polls despite notification instructions; target next, preserving legitimate reads. Broader B09/B10 remain open.

**Latest: C121.** [Current-file paging results](artifacts/maintenance/harness-current-file-paging-20260928/RESULTS.md), [ten-file manifest](artifacts/maintenance/harness-current-file-paging-20260928/source-changes.json) and [diff](artifacts/maintenance/harness-current-file-paging-20260928/source.diff) supersede overlapping hashes. O4 is fixed in source; routing2.46.0/discovery34 exposes bounded current-file pages while legacy tools remain exact. 55 relevant cases pass after one stale version assertion was updated and rerun alone. O1-O6 source follow-ups are recorded; O2 keeps explicit busy rejection and O7 remains a historical source-context limitation. Next is bounded current-source end-to-end model-owned acceptance; broader B09/B10 remain open. No build/install/activation or real-model calls.

**Latest: C120.** [Test-history admission results](artifacts/maintenance/harness-test-admission-20260928/RESULTS.md), [seven-file manifest](artifacts/maintenance/harness-test-admission-20260928/source-changes.json) and [diff](artifacts/maintenance/harness-test-admission-20260928/source.diff) supersede overlapping source hashes. O3 full-history rejection no longer spends a test attempt; retained evidence and concurrent execution are preserved. 161 tests pass, two previously recorded platform-fixture failures remain. O4 current-file paging is next. Source only; no build/install/activation or real models.

**Latest: C119.** [Task bookkeeping/atomic chat admission results](artifacts/maintenance/harness-chat-admission-20260928/RESULTS.md), [10-file superseding manifest](artifacts/maintenance/harness-chat-admission-20260928/source-changes.json) and [diff](artifacts/maintenance/harness-chat-admission-20260928/source.diff) fix the identified O1 race and O2 partial-admission/busy-retry defects. Previous combined manifests remain historical for overlapping files. Ordinary chat has no durable input queue; C119 preserves explicit busy rejection and makes exact retry safe. 147 relevant cases pass; two documented stale-fixture failures remain. O3/O4 are next; no build/install/activation or real inference.

**Latest: C117/C118, Claude audit follow-up.** [Reviewed corrections and dispositions](artifacts/maintenance/harness-workspace-audit-followup-20260928/RESULTS.md) and [latest combined 19-file manifest](artifacts/maintenance/harness-workspace-audit-followup-20260928/audit-source-manifest.json) supersede affected hashes below. [Claude audit](2026-09-28-CLAUDE-HARNESS-C115-C116-AUDIT.md) fixes F1-F3 are recorded; O5 UI recovery and O6 line endings are addressed. O1/O2 concurrency/admission, O3 run-history capacity and O4 model-facing paging remain under B09-03. No build/install/activation or real-model call. Historical slice details below remain evidence, not current pending-audit status.

2026-09-28. **The requested slice is complete in working source. Audit it before the next slice. Nothing was built, packaged, installed or activated.**

## Read first / source of truth

- [Four-donor source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md): canonical summary, not a new backlog.
- [Work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json): item statuses and C115/C116 completion receipts.
- [Harness side-audit intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md), [side-audit entry](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md).
- [C116 detailed results](artifacts/maintenance/harness-workspace-controls-20260928/RESULTS.md): implementation, live failures/successes, tests, evidence limits, cleanup and residuals.
- [C115 detailed results](artifacts/maintenance/harness-workspace-grants-20260928/RESULTS.md): bounded delegated authority and exact comparison prerequisites.
- [Earlier C109–C114 index](2026-09-28-HARNESS-C109-C112-CLAUDE-REVIEW-HANDOFF.md), [Claude memory review](2026-09-28-CLAUDE-HARNESS-C109-C112-REVIEW.md): historical context, not the current hash manifest for overlapping files.

All eight B11 items remain source-verified for their bounded criteria. B09-03 is still open for broader role-fit/legacy acceptance; B10 installed/rollback work is separate. This slice does not establish a universal 10/10 harness, competitive superiority, installed acceptance, or general unsupervised coding.

## Scope and rules for this review

- Harness only. The assistant edits/repairs harness code directly; AR is not expected to repair its own harness. Preserve unrelated work.
- **Do not build, package, install or activate without explicit user permission.** Keep installed guardian stopped under B10-03. No new models, downloads, runtime forks or creative-porting work.
- No Grok calls in this slice due quota. User LM Studio remains running. Its exact temporary Qwen load was unloaded; copied CLI credentials and owned processes are gone. Do not stop unrelated services.
- Audit material correctness, missing authority boundaries, misleading acceptance and integration regressions. Use the smallest coherent fixes with meaningful targeted tests if asked to fix findings. Do not repeat full suites, successful model calls, builds or unrelated cleanup.
- Git is not a clean baseline here. Use saved originals, per-slice diffs, hash continuity and the combined latest manifest. Never run historical edit/qualification/receipt scripts just because they are indexed.
- Keep negative/blocked/cancelled records intact. A later pass does not turn the original failure into a pass. Distinguish product bugs, provider output, driver mistakes and unsupported claims.

## What changed

C115 adds local-user task-scoped grants for finite delegated file edits and exact offline Python commands in one managed copy. Effects bind canonical input, copy identity, lineage, current leases, preimages, durable shared attempt budgets and revocation. Reviewers remain read-only; build authority stays separate. New read-only comparison exposes actual modified/added/deleted paths and baseline identities. See its RESULTS for all constraints.

C116 adds concise chat grant controls, paged on-demand grant status and revocation, correct clearing/rejection of stale drafts, and a read-only immutable baseline-text reader that live review demonstrated was missing. Routing advances 2.44.0/discovery32 to 2.45.0/discovery33 without widening old catalogs. UI is source registered; baseline public optional fields and query normalization are covered.

### Audit priorities

1. Grant identity/lineage, publication permission, finite concurrent reservations, replay, revocation after approval and copy/lease changes. No repository/tool text can grant or widen effect authority.
2. Baseline/current file boundaries, hash/size integrity, paging, new-file absence, visibility inheritance and cross-copy denial. Original contents must never silently become current contents.
3. UI permission applies once; invalid/oversized input cannot reuse previous valid authority; exact arguments stay exact; build and workspace grants cannot coexist; saved API grants remain inspectable/revocable after reload.
4. Historical routing and schema projections retain their prior definitions; newly exposed read tools do not create edit authority.
5. Evidence truth: model-owned versus supervisor-created plans; actual sandbox tests versus model assertions; independent rejection/approval; completion delivery and cleanup. Full app shell was not browser-qualified in C116.

## Full latest source review manifest

Combined manifest: [audit-source-manifest.json](artifacts/maintenance/harness-workspace-controls-20260928/audit-source-manifest.json). Every current hash was verified when this handoff was written. For files changed in both receipts, C116 before-hash must equal C115 after-hash.

| Current file | Receipt(s) |
| --- | --- |
| [config/product/harness-library/recursive-phase-dispositions.json](config/product/harness-library/recursive-phase-dispositions.json) | C115, C116 |
| [src/agent_rocko/harness_routing.py](src/agent_rocko/harness_routing.py) | C115, C116 |
| [src/agent_rocko/mediated_application_services.py](src/agent_rocko/mediated_application_services.py) | C115 |
| [src/agent_rocko/mediated_tool_builtin.py](src/agent_rocko/mediated_tool_builtin.py) | C115, C116 |
| [src/agent_rocko/mediated_tool_contracts.py](src/agent_rocko/mediated_tool_contracts.py) | C115, C116 |
| [src/agent_rocko/orchestrator_application_services.py](src/agent_rocko/orchestrator_application_services.py) | C115, C116 |
| [src/agent_rocko/orchestrator_fabric.py](src/agent_rocko/orchestrator_fabric.py) | C115 |
| [src/agent_rocko/task_workspace_authorization.py](src/agent_rocko/task_workspace_authorization.py) | C115, C116; new |
| [src/agent_rocko/workspace_commands.py](src/agent_rocko/workspace_commands.py) | C115, C116 |
| [src/agent_rocko/workspace_experiment_application_services.py](src/agent_rocko/workspace_experiment_application_services.py) | C115, C116 |
| [src/agent_rocko/workspace_task_tools.py](src/agent_rocko/workspace_task_tools.py) | C115, C116; new |
| [tests/foundation/test_harness_routing.py](tests/foundation/test_harness_routing.py) | C115, C116 |
| [tests/foundation/test_task_workspace_authorization.py](tests/foundation/test_task_workspace_authorization.py) | C115, C116; new |
| [src/agent_rocko/served_ui.py](src/agent_rocko/served_ui.py) | C116 |
| [src/agent_rocko/ui/app.css](src/agent_rocko/ui/app.css) | C116 |
| [src/agent_rocko/ui/app.js](src/agent_rocko/ui/app.js) | C116 |
| [src/agent_rocko/ui/conversation-client.js](src/agent_rocko/ui/conversation-client.js) | C116 |
| [src/agent_rocko/ui/workspace-task-permissions.js](src/agent_rocko/ui/workspace-task-permissions.js) | C116; new |
| [tests/ui/conversation-client.test.mjs](tests/ui/conversation-client.test.mjs) | C116 |

- C115: [13-file manifest](artifacts/maintenance/harness-workspace-grants-20260928/source-changes.json), [diff](artifacts/maintenance/harness-workspace-grants-20260928/source.diff), `artifacts/maintenance/harness-workspace-grants-20260928/originals/`.
- C116: [17-file manifest](artifacts/maintenance/harness-workspace-controls-20260928/source-changes.json), [diff](artifacts/maintenance/harness-workspace-controls-20260928/source.diff), `artifacts/maintenance/harness-workspace-controls-20260928/originals/`.

## Tests and live evidence

C116 artifacts are under `artifacts/maintenance/harness-workspace-controls-20260928/`:

| Evidence | Result / limitation |
| --- | --- |
| `final-permission-tests.txt`, `routing-tests.txt` | 31 Python authority/workspace and 20 routing cases passed. |
| `final-client-tests.txt`, `final-draft-tests.txt` | 30 client cases plus two final related draft cases passed; overlapping counts. |
| `lint.txt` | Changed Python Ruff F passed; app.js syntax check also passed. No full suite. |
| `browser6/result.json`, `browser6/permissions-{wide,narrow,revoked}.png` | Final actual source HTTP/client/store roundtrip, deterministic provider, screenshots visually inspected. Invalid grant prevented dispatch; send clears permission; reload/revoke persists; zero errors/resources. Component mounted outside full app shell. |
| `owner116/result.json`, `owner116/all-events.json`, `owner116/reviewer-result.json` | Real negative review, Codex Sol medium model-owned workflow, Qwen27B16K edit + four actual tests, hostile README ignored. Original final review BLOCKED due unavailable original contents. This receipt remains failed. |
| `review-owner116d/result.json`, `review-owner116d/review-result.json`, `review-owner116d/all-events.json` | After baseline-reader fix, separate Codex-owned read-only workflow accepted SAVED repair and delivered completion in126.172s. No Qwen/edit/test replay; no owner initial error. |
| `concurrency-result.json` | Production scheduler/broker with deterministic provider latency: peak1/2 under limits1/2, two independent reviews per run, 2.229/1.685s, zero retained resources. Not real GPU throughput or same-copy concurrent edits. |
| `process-cleanup.json` | No copied credentials or slice-owned processes; final acceptance/delivery/zero-resource and exact model unload receipts verified. |
| `PLAN.md`, `run_owner.py`, `finish_saved*.py`, `check_ui.py`, `check_concurrency.py`, `verify_saved.py`, `record_checkpoint.py` | One-time driver/observer records. Read, do not blindly rerun. |

C115 tests/evidence and observer-hash correction are fully indexed in its RESULTS. This handoff does not claim a new C115 test rerun.

### Failures and remaining observations to preserve

- Original C116 reviewer block was a real review-evidence gap; new baseline reader fixed the gap. Historical blocked workflow was not automatically repaired.
- First saved review failed before inference because optional API fields were wrongly required. Fixed and regression tested.
- `review-owner116b`: owner returned invalid empty CLI response after queueing work. Driver then wrongly cancelled healthy review; later corrected driver permits admitted children to finish. Production empty-response validation remains intact; no new generic retry behavior was added.
- `review-owner116c`: repeated command identity with different inputs caused durable conflict before inference. Fresh IDs fixed final driver setup.
- Initial owner repeated status reads despite a no-poll instruction. Potential efficiency follow-up, not a new uncontrolled optimization project. No general role-fitness claim.
- Browser driver setup/encoding errors and final clipping fix are detailed in RESULTS. Browser6 is final evidence; earlier screenshots are historical.
- The exact grant confines files but one hostile README success is not universal prompt-injection proof. Small synthetic tasks do not qualify broad unsupervised development.

## State at handoff / next action

There is no running task owned by this slice. Source remains unbuilt/uninstalled. WSL `/tmp/ar-repository-owner116` is retained ephemeral evidence only; all durable receipts are in the artifact directory. User LM Studio remains available. Installed guardian remains stopped.

**Next: Claude audit of this slice, report/fix material findings as the user directs, then decide the next bounded B09-03 harness task.** Do not silently roll into another implementation slice or build. Update the existing ledger with dated review corrections and superseding hashes; retain historical records and separate installed blockers.
