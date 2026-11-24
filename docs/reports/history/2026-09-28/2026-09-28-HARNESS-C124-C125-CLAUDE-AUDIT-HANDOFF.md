# Claude audit handoff: harness C124-C125

> **New audit checkpoint: [C127 saved-reply recovery handoff](2026-09-28-HARNESS-C127-CLAUDE-AUDIT-HANDOFF.md).** C124-C125 audit O1/O2 now addressed in source; this older handoff remains historical.

> **Latest, C126 (2026-09-28): Claude's independent audit is accepted and both fixes are recorded.** Recovery now passes its caller principal, and waiting-permission help explains that UI resends create new requests. See [audit](2026-09-28-CLAUDE-HARNESS-C124-C125-AUDIT.md) and [C126 review, evidence and residuals](artifacts/maintenance/harness-c124-c125-audit-acceptance-20260928/RESULTS.md). Saved 12 recovery / 30 client passes were reviewed, not rerun. All three response callers and 31 current source identities checked. The two C126 after hashes supersede the corresponding identities in the historical C123-C125 manifest below. C125 screenshots predate the corrected help string.
>
> This audit's O1 long-context saved-reply failure and O2 deleted-candidate build replay remain open under B09-03; next bounded source recommendation is O1. O3 polling remains observational on the next useful workflow. The audit-request text below is retained as historical scope, not a request to repeat the audit. No build, installation, live models or service changes. Broader B09/B10 remain open.

2026-09-28. **Stopped at the requested audit checkpoint. Source changes are
verified within the limits below. Nothing built, packaged, installed or activated.**

## Read first

- [Canonical source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
- [Work ledger and completion receipts](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)
- [Harness audit intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md)
- [Claude's C117-C122 audit](2026-09-28-CLAUDE-HARNESS-C117-C122-AUDIT.md)
- [C123 audit acceptance](artifacts/maintenance/harness-c117-c122-audit-acceptance-20260928/RESULTS.md)
- [C124 results and limitations](artifacts/maintenance/harness-workflow-follow-up-20260928/RESULTS.md)
- [C125 results, including corrected test mistakes](artifacts/maintenance/harness-audit-followups-20260928/RESULTS.md)
- [Earlier C115-C123 handoff](2026-09-28-HARNESS-C115-C116-CLAUDE-AUDIT-HANDOFF.md)
- [Research entry](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md)

## Scope and standing rules

Harness only; the assistant repairs harness source directly. AR is not asked to
repair its own harness. Preserve unrelated changes. Speed and quality: make the
smallest complete fixes; no speculative refactors, new research campaigns,
duplicate backlog, repeated successful suites/model journeys or unrelated work.

**No build, packaging, installation or activation without explicit user
permission.** Keep installed guardian stopped under B10-03. Leave user LM Studio
and unrelated services alone. No downloads or new runtimes. Grok is near quota;
C125 made no real model calls. No delegated agents were used in this slice.

Git is not a clean baseline. Use the saved originals, diffs and receipt hash
chains. Preserve original line terminators. Do not rerun historical edit,
recording or live-probe scripts. New permission/read regressions belong in
targeted tests. Treat existing failures and evidence limits honestly.

## What to audit

1. **C124 workflow guidance:** `follow_up` uses observed state and the exact
   owner. It must not promise automatic return when execution/delivery is
   stopped, permission is pending, the automatic-turn budget is empty, or the
   caller is different. Terminal evidence remains accessible. Guidance never
   blocks explicit status/control calls and does not grant authority.
2. **C125 completed-request replay:** exact canonical user prompt, original
   grant options and grantor must match. Completed replay may survive expiry,
   revocation and copy release without renewing the grant or executing effects.
   An unfinished/new request must still require live authority. Archived
   capsules must not acquire a new model execution path.
3. **Pending grants:** a grant without its message is displayed as waiting and
   remains revocable. Exact retry uses the same grant. A failed delivery must
   not spend attempts, extend expiry, or claim successful delivery.
4. **Reader agreement:** both readers preserve all bytes, use source line
   boundaries, retain full-file hashes and keep existing size/page limits.
5. **UI:** pending status validation/rendering, revoke control, stale draft error
   clearing, and continued mutual exclusion of workspace/build drafts.

## Source identities and evidence

[Combined current C123-C125 manifest](artifacts/maintenance/harness-audit-followups-20260928/audit-source-manifest.json)
records superseding identities. Main new review scope is C124-C125; C123 records
Claude's already-reviewed two-file complete-page correction.

| File | New review scope |
| --- | --- |
| `src/agent_rocko/orchestrator_application_services.py` | C124 follow-up; C125 permission progress wording |
| `src/agent_rocko/orchestrator_fabric.py` | C125 archived saved-reply path and accurate delivery failure log |
| `src/agent_rocko/task_workspace_authorization.py` | C125 exact completed-grant matching and pending status |
| `src/agent_rocko/workspace_commands.py` | C125 immutable source-line boundaries; mixed endings preserved |
| `src/agent_rocko/workspace_file_edits.py` | C123 complete-page flag; C125 current source-line boundaries |
| `src/agent_rocko/ui/workspace-task-permissions.js` | C125 pending validation/render/revoke and error clearing |
| `tests/foundation/test_workflow_follow_up.py` | C124 state and background-work integration coverage |
| `tests/foundation/test_task_audit_followups.py` | C125 exact retry, denial, pending admission/revocation |
| `tests/foundation/test_workspace_source_lines.py` | C125 both readers against actual traceback lines; isolated source |
| `tests/foundation/test_workspace_file_paging_tools.py` | C123 Claude assertions, unchanged in C124-C125 |

C124: `artifacts/maintenance/harness-workflow-follow-up-20260928/` contains
`source-changes.json`, `source.diff`, `originals/`, `targeted-tests.txt`,
`lint.txt`, `owner-decision-request.json`, `owner-decision.json` and the one-shot
`check_owner_decision.py`. **72 targeted tests passed.** One real Codex Sol
medium decision probe took 28.811s and returned acknowledgement with zero tool
calls, using synthetic queued-state evidence. No worker effects were run. This
does not prove every model avoids polling or replace C122's full workflow test.

C125: `artifacts/maintenance/harness-audit-followups-20260928/` contains
`source-changes.json`, `source.diff`, `originals/`, `backend-tests-final.txt`,
`client-tests.txt`, `lint.txt`, `line-endings.json`, `verification-notes.md`,
`source-restoration.json`, `check_ui.py` and `browser/`.
Final backend: **69 passed, 1 skipped** (Linux bubblewrap requirement).
Client: **30 passed**. Source HTTP component/browser passed with three screenshots,
zero browser errors and zero retained resources/activities. No full suite or
new live-model workflow. Successful unchanged C124 checks were not repeated.

## Corrected test mistakes to know about

The first C125 source-line fixture wrote through the shared test helper's real
repository source root and overwrote `pyproject.toml` with test text. The next
backend command failed at configuration parsing before any tests ran. Codex
restored the exact C105 bytes using its saved original plus exact diff. SHA-256
is `2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d` and remains
unchanged after the final tests. The new test now explicitly supplies a temporary
source root before checkpointing. Check this isolation. `pyproject.toml` is not
a production change in C125. No build/install occurred during the mistake.

A misplaced intermediate lifecycle edit was caught by the focused test and
reverted. The final diff does not modify notification lifecycle handling.
The client test command's output wrapper failed on a Unicode console glyph,
after all 30 tests passed; the retained log is complete. These are Codex mistakes,
not product regressions or failures to hide in the known-failures backlog.

## Resume state

C117-C122 audit O1-O3 and the cosmetic notes now have source fixes. O4 remains
an explicit evidence limit: C122 was a prescribed model-owned workflow, not
autonomous planning. C124's advisory polling improvement should be observed
during the next otherwise-needed workflow; do not rerun the accepted repair
just to obtain another pass. Broader B09-03 and B10 items remain open.

All slice-owned browser/server/test processes have finished. No app or guardian
launch, no model residency or copied credentials added in C125. C124's temporary
CLI credentials and directory were removed. Review this slice before starting
the next implementation task. Record any audit fixes in a superseding manifest;
Codex will add the next ledger receipt and preserve this historical evidence.
