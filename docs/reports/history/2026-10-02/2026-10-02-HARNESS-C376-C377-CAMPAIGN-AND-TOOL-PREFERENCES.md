# Harness campaign outcome and task-tool preferences

2026-10-02. Continuing the focused harness operation after the independent spot audit.
Source-only work; no app/native build, installation, activation or download.

## C376: actual continuing campaign

The Astra lead used normal chat/approvals, planned and started a campaign with a
900-second deadline, one repair round and up to three versions. Native dense
Qwen 27B used the verified 16,384-context Buun load, reasoning off, on the 3090.
Grok independently reviewed both rounds against actual files and their baselines.

The first worker pass corrected the import directory but left an inaccurate
`parse_minutes("45 m")` explanation. Grok correctly rejected it. The repair worker
spent three turns listing the same files, then looked up/read schemas and files.
On its answer-only final turn it emitted an XML-shaped replacement as text. That
text was not executed. Grok read the saved guide and correctly rejected the still
missing correction. The campaign stayed blocked with `repair_budget_exhausted`.
The lead automatically received and accurately reported that outcome. No manual
cleanup recovery or completion prompt was needed; C371's delivery boundary held.

Evidence: 180 events in six streams and exact provider artifacts passed integrity
checks. Approved source and usage hashes stayed unchanged. No tests or commands
ran. There was one campaign version, no reviewer suggestions and no owner proposal
decisions: this does **not** qualify evolving campaign completion or learned utility.

Native inference totaled 172.06 seconds; Grok totaled 133.99 seconds. The load took
about 209 seconds. The observer reached delivered state at 534 seconds. Source,
browser and model were released cleanly; the 3090 returned to zero model memory.
The user's 3060 workload was not controlled. No other distro or guardian was stopped.

Headed AR Playwright screenshots show the real source chat and workflow controls;
`operator-ui/14-blocked-result.png` shows the honest terminal report. A transient
loading capture is retained as such, not presented as a UI defect.

## C377: remove an avoidable prerequisite lookup

The saved catalog observations show a concrete mismatch in selection: both local
attempts initially got append/replace/write/list tools but not the file reader.
The repair spent four turns before it could read its target. Small-context
selection later dropped the replacement schema again. This is a selection cost,
not permission to execute the worker's textual imitation of a call.

For a canonical attached workspace task on discovery 56+, recursive execution now
supplies optional tool preferences derived only from its already-filtered, role-
authorized manifest. Reading and localized replacement rank first. Existing
context-sized selection still decides what fits; the hints add no tool, permission,
turn, token ceiling, deadline or write/test attempt. Old policies and unattached
work keep their former path. The existing durable preference marker freezes each
new run's choices; resumed and completed runs keep their saved behavior.

Three files changed:

- `src/agent_rocko/workspace_task_tools.py`: bounded optional preference helper.
- `src/agent_rocko/orchestrator_fabric.py`: wire it through the existing composition.
- `tests/foundation/test_workspace_task_tool_preferences.py`: real workflow checks
  at 16K and 64K, exact permitted edit, independent read-only review, no tests and replay.

Verification: 51 existing relevant cases passed on final application bytes; the
two final new cases passed, for 53 distinct checks. Ruff is clean. Existing
published-definition ASTs, all untouched functions, unchanged line bytes and
`pyproject.toml` are exact. No catalog/policy/contract version changed. This is
source proof; live improvement is the next qualification, not already claimed.

## Execution self-audit

Operator mistakes remain visible: a worker was requested before its route load
finished, a read-only status probe used the wrong shape, and some path/log-field
guesses failed. None reran worker work or obtained extra permission. A source edit
script stopped at its duplicate-backup guard; only its unfinished edit was resumed.

The first test draft did not reproduce the live selection vocabulary. A later 8K
scripted case lacked the production model's context-recall behavior and became a
test-construction detour. Its failures are retained and excluded from qualifications.
The final integration scope is the demonstrated 16K worker baseline plus 64K;
existing smaller-context fit/replay checks passed. No universal 8K task-success claim.
The 70-second affected suite was not repeated after its successful cases; only the
changed new test file was rerun on final bytes. No full suite or build was used.

## Continue from here

The fresh source process is running from `harness-task-preference-live-20261002`.
Continue the same lead and owned copy with a newly loaded local worker, keeping the
existing Grok reviewer. Carry forward saved guide work; only the remaining localized
correction needs authorship/review. A new bounded request may use the three remaining
write attempts, no tests, and must not change the earlier blocked workflow.

Still open: genuine reviewer proposals/owner decisions/explicit campaign finish,
representative local completion reliability, useful held-out learned skills and
durable managed-local first-primary startup. Installed/native, fresh-machine sign-in,
cross-OS and fair competitor comparisons remain separate. No rating increase yet.

## Exact references

- `artifacts/maintenance/harness-campaign-finish-20261002/`: C376 requests, approvals,
  frozen criteria, saved files/events/providers, catalog observations, UI and cleanup.
- `artifacts/maintenance/harness-workspace-tool-preferences-20261002/`: C377 originals,
  final source, regression/final logs, source self-audit and exact changes. One-time
  edit scripts and test drafts are records; do not re-run them.
- `artifacts/maintenance/harness-task-preference-live-20261002/`: current live continuation.
- `docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md` and
  `work-ledger.json`: authoritative execution order and receipts.
- `side_auditor/START_HERE.md`: retained competitive research entry point.
