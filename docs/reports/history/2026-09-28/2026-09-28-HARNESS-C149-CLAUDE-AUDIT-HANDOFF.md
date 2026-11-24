# C149 harness cold-restore qualification

**Audit batching update:** review C149 together with C150 using the [combined handoff](2026-09-28-HARNESS-C149-C150-CLAUDE-AUDIT-HANDOFF.md). This standalone request is superseded; C149 is not independently accepted yet.

Start with the [canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
and [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
C147's independent audit was accepted as C148. This slice advances B09-03;
it does not close the broader recovery or installed-delivery items.

## Review target

Only one new test file:
[test_harness_cold_restore.py](tests/foundation/test_harness_cold_restore.py).
No production changes. Check that copies happen after subprocess exit, every
copied file is verified before reopening, the original path is unavailable, and
assertions exercise normal authorities rather than substituting recovery logic.

Five tests passed in 20.85s. They cover relocated worker/reviewer evidence and
repair, uncertain-call refusal, paged archived tool results at an 8K fixture
budget, and compacted conversation recall with unchanged private-history limits.
The source-recovery drivers they reuse are:

- `tests/foundation/test_workflow_process_recovery.py`
- `tests/foundation/test_context_process_recovery.py`
- Fixtures in `test_orchestration_workflow.py`, `test_orchestrator_fabric.py`,
  `test_mediated_tool_execution.py`, `test_context_checkpoint.py`,
  `test_historical_archive.py`, all under `tests/foundation/`.

[Results, limits and evidence index](artifacts/maintenance/harness-cold-restore-20260928/RESULTS.md).
That directory contains full test output, hashes, the one-time receipt script and
bookkeeping originals. No successful suites were rerun; no real models were used.

## Boundaries and next work

This is cold source-state qualification on the same OS/catalog, not a shipped
backup facility or whole-product restore. Broader recovery must separately cover
the real backup boundary, configuration, credentials, external workspace paths,
and installed restoration. Do not equate this with online backup or migration.

The saved source coding/review, inspector, Linux process and Buun vision evidence
is accepted. Do not repeat it. B10-02/B10-03/B10-04 retain native/startup/candidate
and installed acceptance. B09-07 remains blocked on a supported Apple/other-Unix
target. Owner polling efficiency is still an observation to check on the next
useful real task, not a reason for an identical model campaign now.

Harness only; assistant makes harness fixes directly. Make the smallest complete
change, preserve dirty work and line endings, and test only affected behavior.
No application build, packaging, installation, activation or guardian start
without permission. Source tests are allowed. Guardian rollback fixes are still
source-only; the installed guardian remains stopped. This slice did not start
WSL or touch user LM Studio/Omni, models, credentials or installed state.
