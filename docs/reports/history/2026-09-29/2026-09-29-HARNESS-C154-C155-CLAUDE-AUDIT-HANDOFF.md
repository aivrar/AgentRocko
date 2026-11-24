# C154-C155: backup process fix and real WSL recovery qualification

**Superseded as the review entry point by the larger
[C154-C156 combined handoff](2026-09-29-HARNESS-C154-C156-CLAUDE-AUDIT-HANDOFF.md).**
This checkpoint and its original evidence remain unchanged below.

Review this as one combined batch. C151-C152 was already accepted as C153;
unchanged native code and its tests need no repeated audit or compilation.

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md).
- [Ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Full results, test mistakes and exact scope](artifacts/maintenance/harness-live-wsl-recovery-20260929/RESULTS.md).

## Source change and regression scope

The real WSL export succeeded but the backup helper reported failure: a redirected
Windows PowerShell 5.1 child lost ExitCode after it exited. Obtaining its process
handle before waiting preserves the actual code; existing disposal releases it.

- [Production helper](packaging/windows/runtime_backup.ps1): four added lines,
  including the explanatory comment; no other production code changed.
- [Backup tests](tests/packaging/test_runtime_backup.py): two actual-child cases,
  for exit zero and nonzero. The zero-exit case fails on the original code.
- [Fixture](tests/packaging/fixtures/runtime_backup_host.ps1): real redirected
  child option and safe trace handling for real versus fake Process objects.

All 19 affected cases pass. No exit-code inference from stdout, no weakened
failure/manifest policy, and no native changes or builds. Check process-handle
ownership, nonzero refusal and whether the evidence covers final source bytes.

## Live qualification

`artifacts/maintenance/harness-live-wsl-recovery-20260929/` contains:

- `run.py` and `live-backup-host.ps1`: one-time qualification drivers, not runtime
  dependencies or production testing switches. Do not rerun by default.
- `result.json`: successful 27.95-second real WSL round trip and cleanup.
- `backup-manifest.json`, `backup-trace.json`, `cancel-trace.json`: real helper
  results and exporter logs. All temporary distros and large files are gone.
- `exit-code-reproduction.json`, `regression-before.txt`, `backup-tests.txt`,
  `lint.txt`: causal reproduction and source checks.
- `first-attempt/`, `second-attempt/`: retained failed attempts. First cleanup
  lost child logs; the subsequent run preserved them before the source repair.
- `originals/`, `source-identities.json`, `source.diff`, `verified-evidence.json`:
  exact source baselines, final changes, line endings and evidence hashes.

The 4.46 MB fixture reuses existing Linux binaries and synthetic harness state.
Real exports preserve ownership/mode/link metadata and 12 harness-state files.
Restored stores retain history/search privacy, endpoint settings and a synthetic
encrypted credential. The booted OS is a minimal fixture; **AR itself was not
started from a restored full installation**. Identity mapping and cancellation
size injection are test-only seams, explicitly described in RESULTS.md.

## Confirmed limit and next work

The killed export client's partial output grew by about 52 MiB during the next
second, then stayed stable for the rest of the observation. No completion manifest
was published. This confirms the existing warning; it does not establish a hard
backend byte cap or universal cancellation deadline. Do not treat a quiet period
as proof of cancellation or redesign it speculatively in this review.

No app build, compile, install, activation, download, model or guardian start.
Only two unique test distros were imported and then unregistered after verifying
their exact owned paths. All pre-existing registrations were preserved; Omni
remained running. No global shutdown or installed AR backup occurred.

B09-03 retains full installed recovery and external account/workspace portability;
B10-02/03/04 retain coordinated delivery/acceptance. Larger coherent batches,
preserved dirty work and LF, targeted tests, and no app builds without permission
remain the rules. Record audit findings under these owners rather than duplicating
the backlog or rerunning already accepted model/guardian tests.
