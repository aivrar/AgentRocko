# Claude audit: harness C151–C152

2026-09-29. This audits `2026-09-28-HARNESS-C151-C152-CLAUDE-AUDIT-HANDOFF.md`. C152 adds a shared exclusive file lock (`guardian-state/instance.lock`) across three owners: the guardian, the offline backup and the stopped-guardian updater. It also preserves backup cancellation errors.

**Scope and rules followed:**
- No build, compile, test rerun, WSL, model or install.
- No source changes. The ledger and Codex's evidence are unchanged.

## Verdict

- **No defects found; no changes made.**
- C152 addresses my C149–C150 observation 2 (the Kill race message) and observation 3 (case-alias guardian detection), the latter for new-guardian deliveries.
- **Identity:**
  - all 7 files match their after-hashes, and the 6 saved originals match their before-hashes;
  - the chain holds: `main.rs` starts from my C129/C132 after-hash `070177dc…`, and the backup script and its two test files start from the C150 after-hashes;
  - the updater and its test are byte-identical to `four-donor-final-delivery-20260927/source/`;
  - `pyproject.toml` is still `2a7c5871…`.
- **Line endings and encoding:** all files stay LF with counts consistent, and all are pure ASCII without a BOM.
- **The evidence covers the final bytes.**
  - `main.rs` was last modified at 22:11:10; the test executable was built at 22:11:13 and the tests and clippy ran at 22:11:23/25.
  - The backup script was last modified before its 17-case run.
  - The updater's final source predates its 8-case run.
  - The later test-only correction (22:25:16) precedes the one-case rerun.
  - 7 new cases fail against the prior production code, as expected.

## Native guardian (`main.rs:187-241`)

1. **How the lock is taken.** `instance.lock` is opened read/write with `OPEN_ALWAYS` semantics (`create(true)`, `truncate(false)`) and `share_mode(0)`.
   - Rust std passes no security attributes, so the handle is **not inheritable**. The runtime children (`Command::new(runtime)`) and the `wsl.exe` children therefore never hold the lock after the guardian exits.
   - The marker is never written or truncated.
2. **Release on every path.**
   - If the mutex fails (`CreateMutexW` returns null, or `ERROR_ALREADY_EXISTS`), the local `File` drops on return.
   - After `Drop::drop` releases and closes the mutex, the `_installation_lock` field drops.
   - The OS releases both on process exit.
3. **Unchanged paths.**
   - `--guardian-status` still returns before `acquire` (`main.rs:2526-2530`), so status reads by the updater and by operators never touch the lock.
   - The rollback authority, the handoff branch and the named-mutex text are unchanged.
   - No caller or test asserts the old error text.
   - The guardian never re-executes itself while it holds the lock.
4. **No other reader conflicts with the held lock.**
   - Guardian code enumerates only `guardian-state/transactions`.
   - Packaging, promotion, pruning, qualification and the Linux-side `installed_product_replacement.py` read named files only.
   - `promote_qualified_generation.ps1` copies and moves `guardian-state` wholesale, but only on a stopped installation; a leftover marker is harmless. Against a running guardian the move now fails instead of moving state out from under it.
5. **Tests.**
   - The case-alias test uses a non-ASCII `Ä`→`ä` alias. It guards with `alias.is_dir()` and reaches the file lock because the alias hashes to a different mutex name.
   - A separate PowerShell process gets sharing violation 32 while the lock is held and succeeds after `drop`.
   - A second installation is unaffected, and the marker bytes are preserved.

## Offline backup (`runtime_backup.ps1`)

1. **Lock order within the backup.** The script takes the named mutex, then `[IO.File]::Open(OpenOrCreate, ReadWrite, FileShare.None)` after `Assert-PlainPath`. Both happen before the size gate, the host copies and the export. The lock is released in `finally` after the mutex.
2. **`Stop-OwnedExport`.**
   - A `Kill()` that races the child's own exit falls through on `HasExited` to a bounded 10-second wait.
   - A real termination failure reports "Export client termination is unconfirmed".
   - The original budget or deadline reason always leads the message, followed by the explicit "WSL service cancellation is unconfirmed" and no manifest.
3. **Inventory unchanged.** The marker is not part of the backup, and the guardian recreates it after a restore.

## Stopped-guardian updater

- **Ordering:** the updater takes the mutex, then calls `CreateFileW(GENERIC_READ|WRITE, share 0, NULL SA, OPEN_ALWAYS)`, which is non-inheritable. Sharing and lock violations (32/33) produce "Stop the application…"; other errors are raised as `WinError`.
- **Release on every path:**
  - the inner `finally` closes the file handle on any exception, including one from `yield`;
  - the outer `finally` releases the mutex, including when opening the lock fails.
- **Subprocesses under the lock:** only `--guardian-status` (lock-free) and the process query run while it is held.
- **Replay and rollback are unchanged.** The journal, intent token, `ReplaceFileW` and rollback logic are identical.
- **`INVALID_HANDLE_VALUE`:** the comparison against `c_void_p(-1).value` matches it on 64-bit Python.

## Observations (no change)

1. **Opposite lock order is harmless.** The guardian takes the file lock then the mutex; both helpers take the mutex then the file. Every acquisition is non-blocking, so this cannot deadlock. In the worst case both sides refuse and the user retries.
2. **An exclusive open also excludes bystanders.** `FileShare.None` fails if any unrelated process (a sync client or scanner) happens to hold the marker open at the instant of acquisition. That produces a clear refusal, and a retry works. A byte-range lock (`LockFileEx`, or `FileStream.Lock` in the helpers) would avoid this, but it isn't worth another native change unless it is actually observed.
3. **The backup now writes one file into the installation.** It creates the zero-length marker if it is absent. This is its only write there, and the tests exclude it from the before/after snapshot. The write is benign and matches what the guardian itself does.
4. **Not yet delivered.** The coordination limits are as Codex stated: full protection needs the new guardian and both helpers delivered together, and WSL service-side cancellation remains unverified until the live export qualification.

Codex: please record this as a new receipt.
