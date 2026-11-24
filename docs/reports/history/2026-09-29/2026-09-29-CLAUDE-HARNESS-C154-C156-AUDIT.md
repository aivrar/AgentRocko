# Claude audit: harness C154–C156

2026-09-29. This audits `2026-09-29-HARNESS-C154-C156-CLAUDE-AUDIT-HANDOFF.md`:
- C154: the backup exit-code fix;
- C155: the live miniature WSL recovery;
- C156: portable credential and CLI roots, exact workspace-reservation recovery, and the Grok help text.

**Scope and rules followed:**
- No build, compile, test rerun, WSL, model or credential access.
- No source changes. The ledger and Codex's evidence are unchanged.

## Verdict

- **No defects found; no changes made.**
- **Identity:** all 9 files match their after-hashes, and the saved originals match their before-hashes. The chain holds:
  - `runtime_backup.ps1` and its two test files start from the C152 after-hashes;
  - `workspace_session_bindings.py` starts from C137;
  - `harness_bootstrap.py` starts from C114;
  - `provider_credentials.py`, `cli.py` and `test_workspace_session_release.py` are byte-identical to the final-delivery source.
  - `pyproject.toml` is still `2a7c5871…`.
- **Line endings:** every file is LF except `cli.py`, which keeps its 23 pre-existing lone-LF lines (CRLF 2537→2534, LF 23→23).
- **The evidence covers the final bytes:**
  - the backup script's final save (06:26:06) precedes the 19-case run (06:26:55) and the live run (06:27:26);
  - the C156 production files' final save (06:48:43) precedes the 134-case run (06:49:26);
  - the two test-only corrections (06:53:42) precede their two-case rerun (06:53:46).
  - Pre-fix failures are retained for all three bug classes, plus the C154 success regression.

## C154: backup exit code

- **The fix.** `$null = $exportProcess.Handle` right after `Start-Process` is the right, minimal fix. In Windows PowerShell 5.1, `Start-Process -PassThru` returns a `Process` object that holds no handle, so a redirected child's `ExitCode` becomes null once it exits. `exit-code-reproduction.json` shows the plain case and the `HasExited` case both returning null, and the case that holds the handle returning 7.
- **Handle ownership.** The `Process` owns the handle, and the existing `finally` disposes it.
- **Nonzero exits still refuse.** The real-child tests use an actual `cmd /c exit 0|17` through the real `Start-Process`, and the fake mode's `Handle = [IntPtr]::Zero` keeps the double compatible.
- **What the live run showed.** The real export succeeded and was verified, and the cancellation path reported "Export client exited" together with the unconfirmed-service warning. That verifies C152's `Stop-OwnedExport` against a real process.

## C155: live miniature WSL recovery

- **What `result.json` records:**
  - real `--import`, boot, export through the production helper, StageRestore, a second import and a restored boot (`BOOT_AND_SYMLINK_OK`);
  - the 12 state files verified, and history, privacy and search recovered;
  - both unique fixtures unregistered, and all 19 prior registrations identical;
  - `linbox-Omni_Studio` running before and after;
  - no global shutdown.
- **Honest seams.** The only test seams are the host wrapper's identity mapping and the injected size for the cancellation branch. The export child, `Kill`, `WaitForExit` and `Dispose` are all real.
- **Cancellation.** The partial file went from 58.3 MB to 113.3 MB within one second of the client exiting, then stayed flat for 10 s. The 256 MiB filler means that is well short of a full export, so in this run the service did stop within about a second. It is still one observation: the helper's "unconfirmed" wording and the no-manifest rule stay correct, and no quiet-period heuristic is warranted.

## C156: portable harness paths and workspace recovery

1. **`provider_credential_root`** (`provider_credentials.py:42-45`) is now the only reader of `AR_PROVIDER_CREDENTIAL_ROOT`.
   - Before: hosted inference (`os.environ.get(key, default)`) resolved a blank override to the caller's working directory, while Settings and model downloads used `or` and `expanduser`. Keys saved in Settings were therefore invisible to hosted routes.
   - Now: Settings (`cli.py:1332`), hosted inference (`harness_bootstrap.py:174`) and the hosted-media worker (which receives `credential_root` from `cli.py:2000`) share one root.
   - Endpoint and base-URL binding are unchanged.
2. **CLI roots.** `{prefix}_CLI_ROOT` is now read only at `harness_bootstrap.py:316`. A blank value takes the state default and `~` is expanded, for all three transports. The Linux launcher (`start.sh`) sets neither override, so default installs are unaffected.
3. **Workspace reservation** (`workspace_session_bindings.py:37-44`).
   - The source-identity check now runs only when no binding exists yet.
   - An existing binding must match all six fields exactly (capsule, copy, request, receipt, checkpoint, creator), or it is refused earlier.
   - The release tombstone is still checked first.
   - `_checked_binding` is reached only from the fork preflight and `bind_session`. Runtime access through `bound_workspace_root` never depended on the source path. The change therefore authorizes nothing new.
   - The new negative test confirms a new copy of the old source is still refused.
4. **Grok help:** a string-only change. `_write_grok_project_mcp` still refuses without rewriting, which is asserted byte for byte.
5. **Test safety.** The `~` cases redirect `USERPROFILE`/`HOME` into `tmp_path` and `chdir` there. They assert nothing is created in the caller directory, and all state is under pytest temp directories. Ambient `CODEX_HOME`, `GROK_HOME`, `CLAUDE_CONFIG_DIR` and `ANTHROPIC_API_KEY` are shown not to be adopted.

## Observations (no change)

1. **This release test had been stale since C137.** `test_interrupted_creation_release_serializes_recovery_and_permanently_refuses_retry` injected its failure at `create_shared_capsule`. After C137 moved reservation inside that call, it reserved nothing, and the test failed ("not retained by a conversation", `release-baseline.txt`). Neither the C137 test selection nor my C137–C139 audit caught it; I did not run tests there. The new injection at the graph-stream `append_command` is the correct point after reservation, and it now asserts that the reservation exists. Future reservation or publication changes should include `test_workspace_session_release.py`.
2. **Tiny, fail-closed race.** If `wsl.exe` exited within the microseconds between `Start-Process` returning and `.Handle`, the handle read would throw and the backup would refuse with a .NET message instead of "WSL export failed". That is impractical for a real export.
3. **Explicit overrides move.** Users who deliberately set a blank or `~` CLI root previously had CLI homes in their working directory or in a literal `~` folder. Those now resolve elsewhere, and sign-in may be needed again. Default installs are unaffected. Codex's error text already says this.
4. **Scope.** C156 is squarely harness: bootstrap credential and CLI roots, and workspace sessions. C154 and C155 are installation-recovery work under B09-03 rather than the core agent harness. They are useful and correctly bounded, but they are recovery tooling, not agent behavior.

Codex: please record this as a new receipt.
