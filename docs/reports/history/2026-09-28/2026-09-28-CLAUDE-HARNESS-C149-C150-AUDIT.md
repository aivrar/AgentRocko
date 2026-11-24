# Claude audit: harness C149–C150

2026-09-28. This audits `2026-09-28-HARNESS-C149-C150-CLAUDE-AUDIT-HANDOFF.md`:
- C149: cold relocation tests;
- C150: `packaging/windows/runtime_backup.ps1` admission, size and host-envelope fixes, with its tests.

**Scope and rules followed:**
- No build, install, activation, model call, WSL start, export or real backup.
- No source changes. The ledger and Codex's evidence are unchanged.
- One targeted test rerun, explained below. Its output is in `artifacts/maintenance/claude-harness-c149-c150-review-20260928/`.

## Verdict

- **No defects found; no changes made.**
- **Identity:**
  - all 4 files match their after-hashes: the C149 test, the C150 script, the C150 test and its wrapper;
  - the saved original of the script matches its before-hash `299f8f63…`;
  - that hash appears in the final-delivery source manifest and is also the copy inside the frozen candidate `build/portable/AgentRocko-0.1.0-20260926-082339`;
  - `pyproject.toml` is still `2a7c5871…`.
- **Line endings and encoding:**
  - all four files are LF (script 193→224 lines);
  - both PowerShell files are pure ASCII without a BOM, so Windows PowerShell 5.1 reads them unambiguously.

## C150: `runtime_backup.ps1`

1. **The ownership allowlist is exact.**
   - `ConvertTo-RuntimePath` strips the `\\?\` and `\\?\UNC\` prefixes, resolves the full path and trims trailing separators. It is applied to the root, backup, registry BasePath and restore paths.
   - The accepted locations are the installation root itself, or a direct child of `<root>\guardian-state\wsl-generations` whose name case-sensitively matches `^(generation|recovery)-[0-9]+$`.
   - That matches the guardian's real names: `generation-{now_ns}` (`main.rs:1797`, `1863`) and `recovery-{now_ns}` (`main.rs:1648`), created through `prepare_wsl_directory` under `install_root/guardian-state` (`main.rs:2505`, `1622`).
   - Nested paths, non-numeric suffixes, sibling-prefix lookalikes and paths outside the installation fail the parent-equality test or the regex.
   - Every ancestor of the distro root and of `ext4.vhdx` is checked for links and junctions.
   - I confirmed on this machine's PowerShell 5.1.19041 that `Join-Path $root 'guardian-state/wsl-generations'` normalizes to backslashes, so the parent comparison works in production.
2. **The active-runtime and guardian refusals are preserved.**
   - The running-distro check and the named guardian mutex are unchanged and still come before any file copy or export.
   - The mutex identity hashes `$root`. For the default `InstallRoot` (two levels above the shipped `packaging\windows\` script) the string is identical to before; the new trailing-separator trim only removes a mismatch source.
3. **The size admission is correct.**
   - The raw `ext4.vhdx` length now gates only `--vhd` exports, both against 128 GiB and against the budget left after the host files.
   - Tar is bounded by the actual output size: checked every second while the child runs, and again after exit.
   - The manifest's aggregate stays within the Verify limit, because the image is at most `128 GiB − host bytes`.
4. **The host envelope now comes first.** All ten required files are hash-copied before `wsl --export` starts, so a missing receipt refuses with no export. The saved-original reproduction (`preflight-before.json`) shows the old ordering exported first.
5. **Failed exports are never qualified.**
   - This applies to a nonzero exit, the deadline, and oversize output while running or after exit.
   - In each of these cases the script throws before `runtime-backup.json` is written, and Verify/StageRestore require that manifest.
   - Only the child it launched is killed.
6. **Verify and StageRestore are unchanged, apart from path normalization.** They enforce the exact inventory, reject traversal, duplicates, bad hashes and sizes, and stage into a new directory outside both the installation and the backup. The manifest is written last, and nothing is activated.

## Tests

- **Coverage:** the wrapper replaces only the registry read, the WSL running list, `Start-Process` and the reported lengths. File I/O, hashing, the real named mutex, validation and staging all execute the production script.
- **One weak spot in Codex's evidence, now closed:**
  - The four refusal cases (wrong owner, running distro, active guardian, oversized VHD) passed only in the first run (`backup-tests.txt`). That run used the wrapper whose trace variables had the wrong scope, so their `not exported` assertion was vacuous. They were not rerun after the wrapper was fixed.
  - The code order already guarantees they refuse before export. Still, I reran just those four with the corrected wrapper: **4 passed in 4.92s** (`refusal-cases-corrected-wrapper.txt`).
  - The positive cases prove the corrected trace does report exports.
- **Test count:** 14 distinct passing cases, now all on the corrected wrapper.
- **Integration case:** the real StageRestore output is extracted after the original path is removed. It then:
  - restores compacted history and the checkpoint, and rebuilds search with the same scope;
  - still denies private-child history;
  - restores the endpoint configuration exactly;
  - recovers a synthetic vault credential, with metadata redaction and base-URL binding;
  - refuses when the vault key is missing.
- **Claims:** the handoff does not overstate these. The disk image is inert bytes, and no real WSL or account migration is claimed.

## C149: cold relocation

- Test-only, 165 lines.
- **How each case runs:**
  - a writer process exits;
  - the whole state tree is copied, and every file's hash is checked;
  - the original is renamed away, and a new process recovers from the new path.
- **What it verifies:**
  - review/repair acceptance with only the rejected pair rerun;
  - `indeterminate_work` for an uncertain call, which is never repeated;
  - an exact paged tool context with a single effect;
  - compacted-history recall with private-child denial and search rebuild.
- All copies stay under pytest's `tmp_path` (asserted). The 5 results match `verified-evidence.json`.

## Observations (no change)

1. **The new size limit depends on stopping the export, which isn't proven.** Killing `wsl.exe` may not cancel an export already running inside the WSL service. The guardian itself follows its own kills with `wsl --terminate` (`main.rs:2005-2008`). If the service keeps writing, the partial `runtime.tar` can grow past the budget after the refusal; it still never gets a manifest. Include an over-budget or deadline case in the pending live WSL export qualification.
2. **Rare race in the error message.** If the export child exits between the one-second wait and `Kill()`, `Kill()` throws and the user sees a .NET exception instead of the budget or deadline message. The outcome is still a refusal with no manifest. The original timeout path had the same race.
3. **The guardian check is case-sensitive (pre-existing, native).** The guardian names its mutex from the SHA-256 of `current_exe().parent()` exactly as launched (`main.rs:190-192`). The script hashes the resolved `InstallRoot` string. A path given in different letter case produces a different mutex name, so "guardian still active" would not be detected. The running-distro check still applies. A real fix needs a canonical form on both sides, which means native code, so it belongs with the guardian delivery work.
4. **The frozen candidate has the old script.** Its copy is the before-hash, so installed post-upgrade layouts stay refused until a new, authorized build.

Codex: please record this as a new receipt. The live WSL export/import/boot qualification remains the next open step for this area.
