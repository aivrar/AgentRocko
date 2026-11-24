# Portable model storage and source updates

Installed and checked on 2026-10-16. See the storage/source-update completion report for exact evidence and limits.

## What lives where

- `storage/models.vhdx` is the portable model disk. It stays inside the AR folder and contains an ext4 filesystem. Linux loads model files from ext4 through their existing Linux paths. Models are not exposed as a collection of loose Windows files.
- The existing model store also contains its endpoint and harness-settings databases. They move intact with that store, so a runtime-only backup is not a backup of those settings. Include the model disk in a complete portable backup.
- The runtime image contains Python, dependencies, libraries, bootstrap code and the installed application baseline. Changing these may still require a runtime/component build.
- Credentials, conversations, projects and generated media remain user state. They are not treated as disposable model cache.
- This installation also has earlier development setups under `/var/tmp`. This one-time migration retains those separately at the model volume's `retained-development-state/20261016` directory, outside the model inventory. A complete backup must include this archive too. Retaining the data does not certify that every old private test app can be relaunched unchanged.
- Source patches and their recovery records live under `/var/lib/agent-rocko/application-updates` inside AR Linux.

The model disk grows as files are added. Its default maximum is 1 TiB, not an immediate 1 TiB allocation. Creation supports a different maximum with `prepare_model_storage.ps1 -MaximumGiB`. The portable folder can be on any supported drive; separation does not make a slow physical drive faster.

## Ordinary Python/UI updates

Close AR normally first. From PowerShell, use the updated installation's helper:

```powershell
& .\packaging\windows\update_application_source.ps1 -Action Prepare -SourceRoot 'X:\path\to\AR-source'
```

The helper prints a Linux bundle path and an exact manifest hash. Review that result, then use those values:

```powershell
& .\packaging\windows\update_application_source.ps1 -Action Apply -Bundle '<printed Linux bundle path>' -ManifestSha256 '<printed SHA-256>'
```

Start AR normally. This path updates the installed application and its integrity inventory without a distro export, dependency installation or model transfer. It is a stopped-app update, not hot reload of an active task.

The candidate source must share the installed baseline's dependency, bootstrap and native inputs. Ordinary existing Python packages, UI assets, API contracts and the two supported API/example configuration files can change. A changed dependency definition, native/bootstrap source, optional-component catalog or new top-level Python package is refused with a build-path explanation. Do not bypass that refusal.

The frozen Linux source baseline for this delivery is in `artifacts/maintenance/portable-models-source-repair-20261016/source`. Treat that evidence snapshot as read-only: stage edits in a separate development copy. The Windows launcher received a separately tested one-line process-wait fix after the image was built. For an application-only update, retain the frozen baseline's `native`, `packaging`, dependency definitions and component catalogs, and overlay only the intended application files. A whole working tree containing other bootstrap/dependency changes will correctly be refused; do not bypass that check or silently claim those changes were installed.

If an update is interrupted after it publishes its pending marker, startup refuses the incomplete state. With AR stopped, restore the saved original bytes using:

```powershell
& .\packaging\windows\update_application_source.ps1 -Action Recover
```

Recovery restores the interrupted transaction, rather than guessing which files should be kept. If interruption happened earlier, while preparing backups and before the pending marker, retry Apply with the exact saved bundle and manifest hash. The updater checks that installed files still match that bundle's baseline before archiving the incomplete preparation and retrying. A changed baseline is refused. To revert a completed source update, prepare and apply the desired previous source as another ordinary update.

Source updates also refuse while a runtime replacement, recovery or safe-mode operation is pending, or when the guardian and Linux runtime identify different builds. Linux bootstrap, dependency and native changes require their corresponding build/delivery path. Windows maintenance-helper changes require separate Windows qualification and delivery; this application-source updater does not install them.

## Model disk lifecycle and moving the app

Normal startup verifies the model disk's identity, attaches it and binds its directories to the existing Linux model paths. A missing or mismatched configured disk refuses startup; AR must not quietly create a replacement model collection in the runtime image.

Windows requires elevation for WSL disk attachment/detachment. A narrow helper requests it for the disk operation; the app and its models do not need to run elevated. The elevated operation must use the same Windows user. Normal attach/detach passed on this machine; the real standard-user UAC interaction remains unqualified.

Close AR normally and wait for shutdown/detachment and the AR distro to stop before moving, copying or unplugging its folder. WSL may take a short idle interval after the final disk helper exits. Keep `storage/models.vhdx`, `storage/models.guard` and user state with the installation. Do not move an attached VHD. Existing WSL ownership checks still apply when relocating or registering the app on another machine.

If first-time model-disk setup is interrupted after initialization but before activation, keep `storage/models.pending.json` with the disk and retry normal startup. Recovery accepts only the exact prepared volume and filesystem identities; it never reformats an existing disk. An older disk missing that metadata, a disk whose initialization did not finish, or a mismatched disk requires inspection before recovery. Do not delete or recreate it merely to clear the refusal.

If shutdown cannot inspect or detach the model volume, it reports that detachment is unconfirmed. That is not permission to unplug the drive; resolve the failure and confirm detachment first.

## Builds, backups and cleanup

- Runtime builds reject downloaded model payloads. Runtime replacement backups exclude the model stores and their temporary retained migration originals.
- A runtime-only backup deliberately does **not** contain `storage/models.vhdx`. A full portable backup must include that disk separately, after clean shutdown.
- The initial migration copies and verifies contents before activation. Originals are removed only through the explicit verified cleanup step. Its journal allows an interrupted copy or cleanup to be inspected and resumed.
- Existing cleanup removes eligible stale partial downloads while holding the download lock. Installed models and reusable prepared model data are not automatically evicted merely because they are called caches.
- Deleting Linux files and shrinking the Windows VHD file are different operations. Any physical compaction must happen offline after verified cleanup; it is not a reason to rebuild the application or redownload models.

Source patching does not update inference engines. Optional engine upgrades continue through their existing qualified component mechanisms.
