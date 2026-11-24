# Strata and XeStrata after the portable-storage migration

2026-10-16. Requested readiness review, with earlier reports gathered below. No app or WSL startup, model load/copy, install, build, source change, or OS-setting change was performed. This report and its small reference records are new; earlier sealed reports are unchanged.

## Decision

**The new format is a useful foundation, but it has not made either engine ready to run successfully as-is.** Model storage is now independent of the runtime build and remains Linux ext4. However, the model VHD is still on the same E: USB HDD that constrained earlier Strata runs. The storage separation did not change disk bandwidth, WSL pinned-memory behavior, engine compatibility, or CPU allocation.

Keep the Linux-first plan. Establish a small, explicitly selected SSD-backed ext4 working volume for the Strata files, reuse the existing model, then qualify one answer before a tool task. Do not move the whole model collection or repeat the old unchanged HDD experiment. XeStrata follows after this shared storage/resource path is established. Neither engine is currently a qualified managed AR option.

## Earlier reporting and evidence, gathered in one place

Read these in this order. The later corrective review supersedes categorical statements in the two Oct 14 reports; retain the historical documents as evidence.

| Reference | Purpose / interpretation |
| --- | --- |
| [Linux re-entry review and plan](2026-10-16-STRATA-LINUX-REENTRY-REVIEW-AND-PLAN.md) | Latest pre-migration decision: existing AR distro, optional SSD ext4 data, bounded memory/CPU preflight, first answer then AR tools. |
| [Corrective independent Strata audit](shadow_auditor/2026-10-16_private_strata_read_only_audit_041700/STRATA_READ_ONLY_AUDIT_AND_QUALIFICATION_PLAN_20261016.md) | Corrects trial counts, CPU/pinning claims, memory arithmetic and current XeStrata platform claims. |
| [Claude Strata diagnosis](shadow_auditor/CLAUDE_STRATA_DIAGNOSIS_AND_FIX_20261014.md) | Identifies HDD storage and the native-Windows fallback. Read with the corrective audit. |
| [Claude XeStrata how-to](shadow_auditor/CLAUDE_XESTRATA_HOW_TO_RUN_20261014.md) | Historical build failures, memlock, toolchain and model reuse. Its Linux-only claim and blanket two-CPU claim are superseded. A separate OS distro is not a requirement established by this review. |
| [Measured Strata methods report](2026-10-12-STRATA-METHODS-REPORT.md) | Actual outcomes; private native memory-reader and telemetry corrections; what never ran. |
| [Oct 12 evidence index](artifacts/maintenance/strata-methods-20261012/README.md) | Trial records, native logs, originals, final patches and tests. Historical one-time patch scripts must not be blindly rerun. |
| [Initial candidate comparison](2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md) | Original Strata READY result and XeStrata build/kernel smoke boundary. |
| [Initial research](2026-10-11-LOCAL-INFERENCE-NEXT-METHODS-REVIEW.md) | Original shortlist, model-acquisition rules and primary-source references. |
| [Candidate-wave handoff](2026-10-11-LOCAL-INFERENCE-FINITE-WAVE-HANDOFF.md) | Closed wave versus remaining product integration. |
| [Portable-memory results](2026-10-12-PORTABLE-MEMORY-OPTIMIZATION-REPORT.md) | Host/guest limits and resource-management boundaries. |
| [Model-role reassessment](2026-10-13-HARNESS-LOCAL-MODEL-ROLE-ASSESSMENT.md) | Confirms Strata was already using the recommended IQ2_XS family; failed startup is not proof of poor model intelligence. |
| [Storage completion](2026-10-16-PORTABLE-STORAGE-AND-SOURCE-UPDATES-REPORT.md) and [usage](2026-10-16-PORTABLE-MODELS-AND-SOURCE-UPDATES-USAGE.md) | What the new installation actually changed and qualified. |
| [Latest storage/recovery audit](shadow_auditor/2026-10-16_portable_storage_completion_audit/PORTABLE_STORAGE_COMPLETION_AND_RECOVERY_AUDIT_20261016.md) | Four follow-ups; no reason to repeat the completed migration. |

Primary Oct 11 evidence is under `artifacts/maintenance/local-inference-all-candidates-20261011/`: `strata-*`, `xestrata-*`, source acquisitions, build receipts, runtime dependency/help output and synthetic-kernel records. The Oct 12 packet retains C68/C69/C70 audit acknowledgements and exact historical report hashes, as well as the resulting native fixes; those acknowledgements are not a new live qualification.

[Reference index](artifacts/maintenance/strata-storage-readiness-20261016/reference-index.json) records 41 relevant reports/source/evidence inputs with hashes, including related root reports. Indexing a related report does not mean re-auditing every unrelated section or rerunning its tests.

## What the new layout solves, and what remains

| Area | Current evidence | Readiness |
| --- | --- | --- |
| Models excluded from distro rebuild | Model VHD and five ext4 bindings qualified in C1220 | Ready |
| Python/UI iteration | Real source apply and restore passed, without model transfer or distro export | Available, with the new recovery/updater findings to address before relying on more source maintenance |
| Existing Strata weights | Main-model migration preservation completed; two original IQ2_XS shards total 68,026,093,024 bytes | Retained by migration evidence; no new raw-weight hash or mount in this review |
| Prepared Strata data | Receipt contains nine regular files totaling 1,547,978,240 bytes, plus the retained path alias | Retained; compatibility with a newer engine still needs checking |
| Old experimental engine builds | Runtime replacement preserved selected model/prepared/private-state roots, not the whole old `/var/tmp/ar-next-inference-20261011` build tree | Do not assume old Strata/XeStrata executables, compiler paths or venvs remain runnable; exact-path/dependency preflight or fresh engine preparation required |
| Fast model reads | Current `E:\AgentRocko\storage\models.vhdx` is still on the WD Elements USB HDD | Main performance obstacle remains |
| Optional second fast model volume | Guardian currently uses one fixed installation-relative `storage/models.vhdx`; its guard stores identity, not arbitrary disk paths | Not implemented as a managed product feature |
| WSL residency/pinning | Storage changes do not alter driver limits or the engine's hybrid-cgroup assumptions | Still needs explicit mode and measured fit |
| CPU/headroom | Current launcher derives affinity from the admitted CPU claim and retains `nice -n 10`; two CPUs was the old trial choice | Choose and measure a fitting allocation; do not remove global safeguards |
| Strata inference | Eleven historical preparations, nine launches, three READY outcomes, zero qualified answers | Unqualified |
| XeStrata inference | Earlier source build/help and three GPU execution paths; no numerical oracle or model answer | Unqualified |

The 10.52 GB prepared-cache preservation total also includes HyperQwen. It must not be described as 10.52 GB of Strata data. Likewise, retained private application state does not establish preservation or executability of every temporary compiler/build tree.

## Capacity and portability

Read-only Windows inventory during this review found:

- C: Kingston SATA SSD, **125,536,190,464 bytes free** (about 116.9 GiB).
- E: WD Elements USB HDD; the model VHD is **754,240,716,800 bytes** (about 702.4 GiB).
- Windows free physical memory was about **51.6 GiB** at that instant. This is transient and is not a Linux/cgroup/pinning admission result.

The whole model disk cannot fit on the currently available SSD. The raw Strata shards plus retained prepared regular files total about **69.57 GB**, leaving about **55.96 GB** before filesystem overhead, current-engine sidecars, dependencies and OS reserve. This makes a bounded Strata-only working copy worth preflighting; it does not establish its final required size.

For this machine, C: happens to be the SSD. A product implementation must accept a suitable user-selected drive and retain portable defaults. Keep the authoritative model collection in AR's portable folder; an optional fast working copy should have explicit ownership, capacity, missing-drive behavior and cleanup. The engine should still read an ext4 mount inside Linux, not loose model files through `/mnt/c`.

A Windows-hosted VHD file and Linux-native model I/O are compatible: Windows holds the virtual disk file while Linux accesses the filesystem inside it. Physical storage speed still matters. Putting the portable folder on a thumb drive or HDD remains possible within existing filesystem/WSL requirements, but cannot promise SSD-class Strata performance.

## Current upstream recheck

GitHub metadata was checked again. Main commits and latest release tags are unchanged from the earlier Oct 16 review:

- Strata: `296b59d2f73c8f04a805df29c2fa97655adace78`, [v0.1.44.1](https://github.com/Niko1221/Strata/releases/tag/v0.1.44.1). The release assets are Windows archives, so a Linux trial still needs a compatible Linux preparation/build path.
- XeStrata: `33e3ad5eb36960d85334bf71f675fbd8c2d3fb87`, [xe0.1.43.1](https://github.com/MistVVK/XeStrata/releases/tag/xe0.1.43.1). Published packages target Ubuntu 26.04/Fedora 44, not AR's recorded Ubuntu 24.04 baseline. Current-main Windows documentation does not mean a Windows archive is present in this release.

Strata documents WSL Ubuntu 24.04 support with limited pinning and disabled KV streaming there. It also identifies rotational-disk random reads of the PLE table as a stall cause. The migration changes neither constraint. Use explicit pageable residency only if measured capacity supports it; do not count pagefile/swap as RAM. [Strata details](https://github.com/Niko1221/Strata/blob/296b59d2f73c8f04a805df29c2fa97655adace78/docs/DETAILS.md).

XeStrata's current toolchain differs from the old private build. Check exact compiler/runtime/CUDA compatibility instead of reinstalling the old nightly recipe or forcing an incompatible distribution package. [XeStrata build guide](https://github.com/MistVVK/XeStrata/blob/33e3ad5eb36960d85334bf71f675fbd8c2d3fb87/docs/BUILD.md).

Since the upstream commits are unchanged, the earlier pinned-source warning about hybrid/root/legacy memory detection still applies. Preserve/rebase the smallest necessary native correction and run its focused host-memory regression before a large load. No new source-code audit is claimed here.

## Next bounded execution

1. Resolve the newly reported source-maintenance recovery/dispatch defects before using that path for additional application updates. This does not require repeating the data migration. The native CLI exit-status issue needs its own Windows qualification.
2. Check exact surviving engine/venv/compiler paths, dependency compatibility, model/sidecar paths and current Windows/WSL/GPU limits through supported storage attachment. Prefer a compatible package; build only the inference library if needed. No whole-app rebuild is inherently required just to run a private Strata trial.
3. Establish a bounded Strata-only SSD ext4 working copy, with an explicit host-space reserve and verified identities. Keep the existing model disk intact. A managed automatic second-volume lifecycle is separate guardian/bootstrap work with corresponding qualification; it is not an ordinary Python/UI patch already supported by the source updater.
4. Start Strata first on the 3090, one sequence, modest 8K/16K declared context, INT8 KV and no vision. Require the intended memory mode, a measured CPU allocation and fresh monitoring. Keep all resource guards. Match inner and outer startup deadlines, track actual progress, and stop a stalled attempt instead of reloading unchanged settings.
5. Require one short correct answer, then one AR UI read-only tool/result/final-answer round. READY alone is not success. Only after that consider coding, larger contexts or concurrency.
6. Try XeStrata against the same qualified working data after its own compatibility preflight. Do not create a second full model copy or a second OS distro by default. Retain native Windows Strata plus AR's bridge as a fallback if a specific WSL limitation blocks useful execution; disclose its separate process/resource ownership.

This review establishes a practical route forward, not successful inference. No new throughput, model-quality, concurrency or harness-rating claim is made.
