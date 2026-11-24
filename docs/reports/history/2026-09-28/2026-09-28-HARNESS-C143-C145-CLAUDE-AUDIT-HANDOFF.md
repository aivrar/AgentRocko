# Harness C143–C145 checkpoint — 2026-09-28

**C146 update:** [Claude audited C140-C145](2026-09-28-CLAUDE-HARNESS-C140-C145-AUDIT.md), including C142: no defects and no changes. [Acceptance receipt](artifacts/maintenance/harness-c140-c145-audit-acceptance-20260928/RESULTS.md). Pending-review statements below describe the original checkpoint and are superseded by this update.

Continue from the [canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md),
[work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) and
[C140–C142 handoff](2026-09-28-HARNESS-C140-C142-CLAUDE-AUDIT-HANDOFF.md).
That previous source slice remains available for independent Claude review; no
external audit of C142 was performed or claimed here.

## Completed

- **C143:** C142's workspace-read disclosure works with a real Sol medium inspector
  in the previously blocked application-service phase, with only `workspaces.read`.
  One schema lookup, four successful reads, two worker model turns. An Astra medium
  reviewer approved the inspection report in one further turn.61.659s operation.
  No owner planning run, second repair, test execution or repeated old code review.
- **C144:** the17 Linux-specific C138 cases pass in8.48s. Existing pure-Python test
  packages were temporarily copied to Linux; no download/install. Temporary tools
  and state removed. One pre-collection setup failure is documented, not hidden.
- **C145:** the catalog mismatch is explained and its existing test corrected.
  The exact old12-tool fingerprint is reproduced from retained definitions. The
  current13-tool catalog differs only by approved memory-save tooling and workflow
  completion help/derived hash. The old Canvas explanation was wrong. No production
  behavior changed; old in-flight catalog migration is not claimed.

## Evidence and review targets

- [C143 results](artifacts/maintenance/harness-inspector-qualification-20260928/RESULTS.md),
  `verified-evidence.json`, the two exported outputs, `inspect143/`,
  `final-process-state.json`, and `qualify_inspector.py` in that directory.
- [C144 results](artifacts/maintenance/harness-linux-native-20260928/RESULTS.md),
  `tests.txt`, `results.xml`, `result.json`, `test-packages.json`, `run_offline.py`.
- [C145 results](artifacts/maintenance/harness-legacy-catalog-20260928/RESULTS.md),
  `installed217-catalog.json`, `current-catalog.json`, `exact-legacy-delta.json`,
  `originals/`, `test.diff`, `source-identities.json`, `test.txt`.
- Only two test files changed this turn:
  `tests/foundation/test_recursive_coordination_mediation.py` and
  `tests/fixtures/legacy-coordination-catalog-v1.json`. The11 C142 source identities
  remain unchanged. Review the catalog test's permission checks and precise limits;
  do not describe its repaired expectation as a new runtime compatibility fix.

## Remaining scope and rules

B09-03 stays open for its remaining concrete legacy/role/recovery qualifications;
B10 installed startup/guardian/candidate acceptance and B09-07 unavailable-platform
qualification remain separate. Unprompted polling efficiency is still an observation.
The recent inspector and17 Linux cases are no longer pending. The stale B09-03
verification status is corrected to match these receipts.

No new runtime code, app build, packaging, installation, activation, guardian start,
model download or local-model load occurred. No build without user permission. Keep
the installed guardian stopped until its source rollback fixes receive authorized
delivery. AR WSL is stopped; user Omni and LM Studio were left alone.

Do not repeat the accepted repair, tests, reviewer return or inspector run. Keep
further work narrowly tied to a remaining acceptance case. Preserve line endings,
dirty user changes, scope/authority and exact saved receipts. Do not silently repin
historical hashes or treat optional research as additional mandatory implementation.
