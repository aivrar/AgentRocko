# Portable storage and source updates — completed

2026-10-16. The model separation, qualified runtime replacement, installed browser checks, and real source apply/restore are complete. AR is stopped and both virtual disks are released.

## What changed

Downloaded models now live in `storage/models.vhdx`, a portable ext4 disk inside the AR folder. The five existing Linux model/cache paths are verified bind mounts into that disk. Models are still read through Linux ext4; there is no required C: drive or loose-model transfer through Windows paths.

Python, dependencies, libraries and the installed application baseline stay in the runtime. Runtime builds/replacements exclude the external model roots. Ordinary Python/UI updates now use a stopped-app source transaction, without a distro build/export, dependency installation or model transfer. This is a controlled update followed by normal startup, not hot reload of an active task. Dependency/native/bootstrap changes retain their appropriate build/delivery path.

## Preserved data

| Data | Result |
| --- | --- |
| Main model roots | 399,691,817,845 bytes / 1,579 entries copied and verified; all five bindings checked. Only verified migration originals were removed. |
| Prepared model data | 10,517,562,233 verified bytes retained under `models/prepared/retained-20261016`. No model was redownloaded for this operation. |
| Private development state | 46 roots / 230,745 entries retained, with 342,083,043,757 bytes copied. Existing inode relationships were reused where applicable; the hardlink-reuse count is not extra physical data. |
| Restored paths | All 46 private aliases and two prepared-cache aliases restored; formerly valid model links resolve. The old private apps were not launched. |
| Normal app state | A 16,620,247,040-byte archive restored through the normal guardian replacement. The UI shows six saved projects, 24 media items on its first page, prior Rocko chat history and 160 orchestrators. |

Volume ID: `7a22c413a97d4e3aace8a354f2d5fbfa`. Filesystem UUID: `4ca49ed1-158d-43e2-97bc-ae3a10916cc2`. The dynamic model VHD is 754,240,716,800 bytes at close, with a 1 TiB maximum. The runtime VHD is 48,113,909,760 bytes; its reusable image is 30,024,878,080 bytes.

Endpoint and harness-settings databases are also in the existing model store. A runtime-only backup does not include them. A complete portable backup must include the stopped model disk and retained private state.

## Installed delivery and source-update proof

The corrected baseline built in 4,271.824 seconds (about 71 minutes). Fresh, Relocated and Mixed candidate profiles passed in 793.901, 841.911 and 1,304.931 seconds. Exact preservation gates passed before cleanup and arming. The normal installed guardian then completed transaction `rootfs-replace-62aabee9b14f97f80b83387ce0c8c865`.

- Installed build: `build-f72a4af2ff8cd9b4c6248ce8704e3c791738b7398e029224332def675f90ba1a`.
- Frozen source manifest: `4fe1f8219ed83825e813042eb94ee61330b54305075a823e448ba3c4616ebce1`.
- Guardian SHA-256: `0f4211bae06a3eaa76bf539f452b373dcff4bebc4ed868f520fab40cd8697be3`.

One visible Edge window, controlled through AR's browser runtime, checked the real installed UI. A two-file patch added a Python marker and changed the visible brand caption to **Source update verified**. Public Prepare/Apply, using its default installation path, passed in **94.84 seconds**. The patch was visible after normal startup. Restoring both original files passed in **86.52 seconds**, with exact original hashes and the marker absent. The final screenshot shows **Unified AI workspace** again.

The two source transactions performed no dependency installation or rootfs export. Image inode, size and modification time stayed unchanged throughout both updates and subsequent normal sessions. Patched and restored startups took 49.18 and 56.22 seconds. The first replacement/startup took 3,854.75 seconds, including image verification, ordinary-state archival, import and restore; that one-time work is not the ordinary source-update path.

All three sessions shut down through the UI and the guardian exited successfully. The browser closed cleanly. Both VHDs were opened exclusively after shutdown, and AR's distro was confirmed stopped after WSL's idle exit. No global WSL shutdown was used. No model call was requested.

## Audit and live corrections

The supplied portable-storage audit was useful and all six findings were addressed:

- Preservation proofs now bind to the exact volume, inventory, journal, helper identities and current data before destructive cutover.
- Exact source-update retries reconcile interrupted pre-mutation preparation after baseline verification, retaining diagnostics.
- Failed volume inspection reports detachment as unconfirmed.
- Source updates refuse pending replacement, recovery, safe mode or mismatched guardian/Linux identities.
- Windows bootstrap inputs are covered by source-update guards.
- Initial volume intent and activation metadata are durably/atomically published. Unknown or incomplete disks still require inspection, never reformatting.

The live public-updater check then found one further Windows bug: invoking the GUI-subsystem guardian did not reliably wait or set `$LASTEXITCODE` in PowerShell 5.1. A one-line output pipeline fixes it. A new GUI-process regression fails before the fix; all nine final Windows cases pass afterwards. Earlier tests had mocked that process boundary. This correction was delivered only to the Windows maintenance launcher, without rebuilding Linux. The frozen Linux bootstrap reference remains unchanged; application-only candidates must retain that reference's native/dependency/packaging inputs.

Recorded source checks include 38 Windows cases with one Linux-only skip, 17 Linux updater cases, 30 guardian tests with two existing ignored, native qualification, and the final nine launcher cases. These overlap earlier checks and are not summed into a fabricated unique total. All 29 changed source/test files are fingerprinted, with unchanged-line endings preserved. The later two-file launcher/test delta is recorded separately from the frozen runtime snapshot.

## Remaining limits and cleanup

Native-window visual testing, real standard-user UAC, full model-disk relocation to another machine, cross-OS movement, old private-app relaunch and model inference were not qualified here. Four already-broken ACE-Step links remain documented as pre-existing. Separation does not improve physical USB-drive bandwidth or qualify Strata.

Completed qualification distros and migration originals were cleaned through their supported paths. Historical evidence and candidate/recovery images remain. Automatic approval review rejected removal of two temporary guardian-test folders as **blocked by policy**, without further detail; they remain untouched. Exact paths are in `temporary-cleanup.json`. This is an optional cleanup residue, not an incomplete migration.

## Reference files

- [Plan](2026-10-16-PORTABLE-MODELS-AND-SOURCE-UPDATES-PLAN.md)
- [Usage, source-update commands, backup scope and recovery](2026-10-16-PORTABLE-MODELS-AND-SOURCE-UPDATES-USAGE.md)
- [Structured completion result](artifacts/maintenance/portable-models-source-repair-20261016/RESULTS.json)
- [Audit dispositions](artifacts/maintenance/portable-models-source-repair-20261016/AUDIT-FOLLOWUP.md)
- [Installed UI proof and screenshots](artifacts/maintenance/portable-models-source-repair-20261016/installed-ui-acceptance.json)
- [Final source changes](artifacts/maintenance/portable-models-source-repair-20261016/combined-source-changes.json)
- Transfer/preservation evidence: `artifacts/maintenance/portable-models-source-20261016/`
- Corrected build/delivery/update evidence: `artifacts/maintenance/portable-models-source-repair-20261016/`
- [Supplied audit](shadow_auditor/2026-10-16_portable_storage_read_only_audit/PORTABLE_STORAGE_AND_SOURCE_UPDATES_READ_ONLY_AUDIT_20261016.md)
