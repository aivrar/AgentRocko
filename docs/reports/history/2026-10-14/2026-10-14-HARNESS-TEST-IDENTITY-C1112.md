# C1112: distinguish workspace test fingerprints from file fingerprints

C1111 repaired its duration helper and passed eight tests, then unnecessarily requested another test because Qwen mistook different kinds of fingerprint for a changed file.

`workspace_commands.py` now labels the returned `source_sha256` as a workspace file-manifest digest, including paths, file hashes and modes. It explicitly distinguishes this from an individual file's `sha256` and supplies the existing permission-checked `experiment_changes` request. New-run guidance points to `test_evidence.matching_runs` instead of treating a different file digest as grounds for a rerun.

The same identity explanation appears when reading historical results. This only changes the current response projection: saved database rows, their receipt hashes and previously saved tool results remain unchanged. Reading a receipt still does not scan current source. The suggested changes request runs only if invoked normally, under existing access checks. No tests, scans, permissions, grants, limits, policies or catalog definitions were added or changed.

## Verification

Four targeted files cover test freshness, workspace commands, command receipts and failure guidance. **14 distinct cases pass across two runs:** 13 passed initially; one regression case failed because the test passed an internal immutable mapping directly to the JSON service boundary. It was corrected to use the actual wire projection and passed. Production bytes did not change between those runs; successful cases were not rerun.

The extended regression failed before the production change. It proves that an unchanged passing copy can have a file hash different from its test-manifest hash; follows the returned changes request to find the matching receipt; verifies that this check performs no additional test admission; then edits the copy and confirms the old receipt no longer matches. Replay and historical receipt hashes remain identical and do not execute the command again.

Original source chains to C1104; the test chains to C1081. Final source copies, originals, diffs, identities and test logs are in `artifacts/maintenance/harness-test-identity-20261014/`. Source line endings are preserved. No application build or installed-app change occurred.

## Limits and next check

This removes an observed ambiguity; it does not prove Qwen will always follow the explanation. C1113 attempts read-only verification/review of the preserved source through the UI. Its outcome must be recorded separately. Initial code-generation errors and the unrelated Codex CLI notification failure are not fixed by this response change. No rating increase is claimed from targeted tests alone.
