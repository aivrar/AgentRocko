# C151-C152: combined guardian and backup follow-up audit

**Accepted as C153 (2026-09-29).** Claude found no defects and changed no code. [Report](2026-09-29-CLAUDE-HARNESS-C151-C152-AUDIT.md); [acceptance evidence](artifacts/maintenance/harness-c151-c152-audit-acceptance-20260929/RESULTS.md). This batch needs no further audit absent changes; the original review scope remains below.

This is one coherent batch across all three installation owners. Please review
the batch together; individual fixes do not need separate handoffs.

## Authority and accepted work

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md).
- [Canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Your C149-C150 report](2026-09-28-CLAUDE-HARNESS-C149-C150-AUDIT.md), accepted as
  C151, including the four corrected refusal checks. No cold-restore rerun.
- [Results, limits and test accounting](artifacts/maintenance/harness-guardian-backup-locks-20260928/RESULTS.md).

## Production review scope

1. [Native ownership](native/windows_guardian/src/main.rs): retain the old named
   mutex and add an exclusive, non-inherited Windows file handle. Check handle
   release on failed acquisition, Drop and process exit; check the unchanged
   read-only status path and existing rollback protections.
2. [Offline backup](packaging/windows/runtime_backup.ps1): hold the same file
   handle before copying/exporting. Preserve deadline/size errors during the
   exit-versus-Kill race and make uncertain service cancellation explicit.
3. [Stopped updater](packaging/windows/update_stopped_guardian.py): use the same
   file with CreateFileW, no sharing and OPEN_ALWAYS, throughout existing update
   admission, replacement and recovery. Check no handle leak on exceptions and
   that exact-input replay and rollback behavior remain unchanged.

Tests changed/added:

- [Native ownership tests](native/windows_guardian/src/ownership_tests.rs).
- [Backup tests](tests/packaging/test_runtime_backup.py) and
  [external-system fixture](tests/packaging/fixtures/runtime_backup_host.ps1).
- [Updater tests](tests/packaging/test_stopped_guardian_update.py).

53 distinct affected cases pass; two native tests remain intentionally ignored.
Rust and Python lint pass. Seven new regression cases failed before production
fixes. Tests use temporary installs and fake export processes, but actual Windows
file-sharing behavior and actual separate PowerShell processes. One mistaken
test assertion and its one-case rerun are preserved in the results.

Exact originals, before/after hashes, complete diff and all outputs are under
`artifacts/maintenance/harness-guardian-backup-locks-20260928/`. The seven source
and test files preserve LF. `pyproject.toml` is unchanged.
Four pre-edit hashes chain to earlier receipts; the updater and its test instead
match the retained final-delivery source exactly. Their baseline paths are in
`verified-evidence.json`; the native ownership test file is new.

## Do not overstate delivery or backup limits

No WSL, real export, model, download, app build, install or activation. Only
authorized offline guardian test compilation and lint ran. The installed guardian
remains stopped and unchanged; user Omni/LM Studio were not touched.

The old installed guardian does not hold the new file lock. Deliver the native
guardian and both maintenance helpers together to obtain full coordination.
Retaining the old named mutex supports older same-path callers; it does not
magically repair differently cased old-guardian callers.

Real WSL export cancellation, restore and boot remain the next open qualification
boundary. Killing the client is still not proof the WSL service stopped exporting.
There is no completion manifest after a failure; partial output may still grow.
Do not launch a large real backup or modify the installed app merely to review
this source batch. B09-03 stays open, with delivery tracked by B10-02/03/04.

Continue larger related batches with one handoff. Preserve dirty work, line
endings, old receipts and user data. No speculative refactoring or full-suite
reruns. No app build/package/install/activation without permission; targeted
guardian test compilation has prior authorization.
