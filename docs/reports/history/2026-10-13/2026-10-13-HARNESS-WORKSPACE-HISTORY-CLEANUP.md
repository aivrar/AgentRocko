# C1081: reviewed workspace cleanup reclaims test capacity

Deleting a released workspace copy now also removes its retained test records and their owned logs. This fixes C141's confirmed lifecycle gap without raising the shared 128-run limit or deleting evidence automatically.

## Behavior and safeguards

- The existing removal review includes the test-record count and log bytes. Its fingerprint binds the exact records, owned log names and filesystem identities in addition to the copy tree. The UI review and confirmation disclose the additional deletion.
- Active/unreleased conversation ownership still refuses cleanup. Release retains its existing execution/resource checks and permanent tombstone. New runs cannot resume on a released copy.
- Only the selected final copy's rows are removed. Other copies' records/logs remain unchanged; pending staging cleanup never removes a final copy's history.
- Log cleanup refuses missing runtime ownership, escaped paths, links/nonregular entries and logs also retained by another copy. A missing log after interrupted cleanup is permitted.
- The copy receipt remains until log cleanup and the database commit succeed. A partial failure retains the rows and receipt, so a new review can finish after reopening the state. No new retention daemon, permission, schema migration or unreviewed purge was added.
- Fresh test results now explicitly identify a new attempt and a source observation before execution admission. Historical lookup/replay keeps its current-source warning. Neither path claims a post-run scan. The original recorded result hashes and execution/admission behavior are unchanged.

Log identity follows the existing copy-removal filesystem identity approach; no extra full log-content scan was introduced. Already-removed copies are not silently purged. Their retained runs can still be removed through the existing exact owned-run API; this change closes the lifecycle for reviewed removals going forward.

## Verification

**60 Python tests and 16 UI tests pass on their final affected code.** The meaningful new cases cover shared capacity exhaustion across copies, successful reclamation, another copy's preserved evidence, stale record/log reviews, active-owner refusal, partial log deletion and reopening, unowned/nonregular/shared logs, and pending-versus-final copy isolation. Existing workspace execution, admission, release, binding, file-edit and materialization tests are included. UI testing checks the disclosure and exact reviewed deletion request.

The final regression test also runs against the saved original modules without replacing repository source: it fails because the removed copy leaves 127 rows behind. The same final test passes with the fix. An initial test-helper mistake placed pytest scratch state inside the source workspace; AR correctly refused it. The tests were moved to system temporary state, and those early failures/logs are retained as fixture failures, not product failures.

Targeted lint passes. Self-audit verifies unchanged-line endings, unchanged `pyproject.toml`, and identical command-execution AST except the fresh return metadata. Tool definitions and routing policy are untouched. No model, app build, installation or new browser run was needed for this lifecycle fix; the changed UI text is covered by the focused UI tests.

Automatic approval review rejected recursive deletion of the two initial scratch folders with `blocked by policy`, without a detailed reason. They remain explicitly inventoried and excluded from the sealed evidence packet; no alternative deletion method was attempted. This did not stop independent work.

## Evidence and continuation

`artifacts/maintenance/harness-workspace-history-cleanup-20261013/` contains exact originals, final files, patch, tests, self-audit and residue inventory. `tests-before-final.txt` is the valid old-code reproduction; `tests-final.txt` is the 60-case run; `tests-ui.txt` is the 16-case run.

Shadow C142's whole report and letter are acknowledged and archived here. It confirms that the local adapter discards optional engine cache/prefill/decode observations, although overall latency and token counts are retained. Any later observation change must preserve strict saved-result compatibility, unknown-versus-zero meaning and bounded content-free logging; it cannot recover old discarded data or prove a cache speedup retroactively.

The broader harness objective continues. C1080 remains a failed quality gate, not an accepted concurrency comparison. No rating is increased from these test counts alone.
