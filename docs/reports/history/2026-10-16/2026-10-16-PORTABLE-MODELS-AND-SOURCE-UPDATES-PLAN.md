# Portable model storage and source-only updates

User-authorized operation, 2026-10-16. Scope: exclude downloaded models from runtime builds/replacements and update ordinary AR Python/UI source without rebuilding the distro. Keep the existing tested dependency arrangement. All default storage remains beneath the portable installation, independent of Windows drive letters. Model files remain on ext4, not in a DrvFS shared folder. Uninstall/removal is authorized where necessary; credentials, projects, conversations and generated media are not disposable.

## Implementation sequence

1. Inventory the stopped installation and identify model roots separately from libraries and user state. Preserve source originals and record exact changes. Existing unrelated work and sealed evidence remain untouched.
2. Add a stopped-app source update transaction: exact manifest, unchanged dependency/packaging inputs, package-owned destinations only, preflight before mutation, retained originals, interruption refusal and explicit recovery. Ordinary source updates must not import/export WSL images, install dependencies or touch models. Installed package integrity verification remains enabled. Bootstrap/native/dependency changes still use their existing build paths.
3. Add an installation-relative external ext4 model-volume configuration and mount lifecycle. Missing or mismatched storage must refuse startup instead of downloading another collection into the runtime. Preserve existing Linux model paths with verified bind mounts, rather than rewriting all model identities. No second VM or hardcoded C: storage.
4. Integrate the mount lifecycle with normal startup and explicit exclusions with update/backup/export. Builds must refuse accidental model content rather than silently carrying it. Distinguish runtime-only backups from a whole portable backup that includes model storage.
5. Qualify source update/recovery on disposable state and the real installed interpreter; qualify volume create/mount/relocation/missing-volume behavior on small data first. Then migrate the actual identified model roots with content verification before removing originals. Reclaim old-image space only after verified migration.
6. Produce a clean model-free runtime delivery if required for the new bootstrap, exercise normal UI startup and one source update, and record what is delivered versus source-only. Do not describe optional packages or model capabilities as newly qualified by this infrastructure work.

## Findings at entry

- Existing source refresh reuses dependencies but still imports/exports the entire rootfs.
- Guardian archives /var/lib/agent-rocko, /var/cache/agent-rocko and /var/log/agent-rocko recursively. External model mounts require explicit exclusion, not just separate storage.
- Existing installed-runtime verification hashes the package RECORD; source updates must update the package's own integrity inventory and retain a separately attributable source revision.
- AR distro was stopped before inventory. Linux reports 888 GiB used in its root filesystem, 68 GiB available. Windows E: has approximately 902 GiB free. No model copy/delete or app build has started.
- E: storage remains a USB HDD. Separation improves build/update cost, not underlying disk bandwidth; Strata's storage/memory/CPU qualification is a later operation.

## Completion evidence required

- Source update changes Python/UI behavior without a rootfs export or dependency mutation.
- Failed/interrupted update cannot boot a mixed application; recovery restores exact originals.
- Models are resolved on ext4 and survive an application update and a runtime replacement.
- Portable-folder relocation and missing-volume failures are explicit and safe.
- Model migration preserves verified content and user state; no hidden second model collection is created.
- Focused tests, source fingerprints, migration receipts, normal launch/cleanup and a concise usage guide.

Completed as C1220 on 2026-10-16. See [the completion report](2026-10-16-PORTABLE-STORAGE-AND-SOURCE-UPDATES-REPORT.md) for installed evidence, the separately qualified Windows launcher fix, and the explicit remaining qualification/cleanup limits.
