# Strata Linux re-entry: report review and bounded next plan

2026-10-16 UTC. C1219. This is read-only investigation plus saved research records: no app/source/engine edit, model copy/load, build, download of model/binary, VHD creation/mount, WSL start, priority change, pagefile change or cleanup action. Only the three user-named audit reports were read; no mailbox discovery, outgoing auditor message or archive move occurred.

## Decision

Do not discard Strata. The old runs do not establish model incompetence or impossibility in WSL. Current Strata explicitly documents WSL Ubuntu 24.04, with weaker pinned-memory behavior and slower prompt transfers. For the user's preference, pursue **Strata inside the existing AR distro with an SSD-backed Linux model-data volume**, after a cheap compatibility/capacity preflight. Keep native Windows plus AR's existing endpoint bridge as a separate fallback, not the only plan. XeStrata remains secondary until the shared storage/memory path produces an answer.

Portability and drive speed are different concerns. The runtime can remain in AR while optional model storage is attached at a stable Linux mountpoint. A portable setup must retain the volume identity, detect when it is missing, remap it on a new host and include it deliberately in backup/export. A host-specific C: path must not silently become a universal default. This proposed attachment is not already qualified product capability.

## What the reports establish, and what they overstate

- The strongest new diagnosis is storage: the recorded native logs show 23-27 MB/s expert fills and continuing file-tier reads. The registered AR image is on E:, a WD Elements USB HDD. Long cold Qwen27B reads are consistent with this too. C1218 separately established that plan-time verification is reused at load; there were not two full integrity hashes. Engine reads and integrity hashing are different work.
- Eleven preparations included two prelaunch refusals, nine launched trials, three READY outcomes and no qualified answer. This is not eleven failed model-quality responses. The newer audit corrects the older launch count and duration claims.
- CUDA pinned allocation failed for the 16.31 GiB complement. Upstream reports about 1 GB pinning in its tested WSL path; NVIDIA documents limited pinned memory without a universal 1 GB ceiling. Linux memlock, CUDA pinning and Windows large-page privileges are different. Do not fix one by assuming another changed.
- AR derives affinity from the admitted CPU claim; two CPUs was the old experiment configuration, not a global constant. An empty printed worker CPU list is suspicious but does not measure zero CPU time. `nice -n 10` is real, but the Windows priority anecdote does not prove a Linux 24x slowdown. Preserve admission and control-plane headroom.
- 68.026 GB on disk is 63.354 GiB, not necessarily resident RAM. The actual expert mode, GPU share, CPU complement, PLE reads, draft/KV buffers, file cache and Windows commit determine fit. A full PLE RAM copy is not the default remedy on this 64 GB host.
- The newer audit is the more reliable starting point. Its native-Windows recommendation is credible, but does not invalidate a deliberate SSD-backed WSL test.

## Current upstream, pinned during this review

| Project | Main checked | Published release | What matters |
|---|---|---|---|
| Strata | `296b59d2f73c8f04a805df29c2fa97655adace78` | `v0.1.44.1` | Release has Windows CUDA/CUDA12/HIP ZIPs and checksums. No Linux archive in that release asset list; inspect the supported Linux setup/build path instead of installing a Windows asset in WSL. |
| XeStrata | `33e3ad5eb36960d85334bf71f675fbd8c2d3fb87` | `xe0.1.43.1` | Release has Ubuntu CUDA12.4/13.1 debs and Fedora CUDA13.4 rpm, not a Windows archive. Main now describes Windows support; the Oct 14 Linux-only claim is stale. Main's build guide also removed contrib-icpx on Oct 15. |

These match the newer auditor's pins. They are newer than the old private Strata `61b3fb5`/0.1.42 and XeStrata `e32b8b0` experiments, but there is no evidence of an additional upstream update beyond the newer audit at this check. Selected docs, public release metadata and memory-reader source are retained; no full repository clone was made.

**Important current-source finding:** both pinned `src/core/expert_source.cpp` files still resolve unified membership from `root / line.substr(4)`, set a `v2` flag, and read legacy memory limits only under `!v2`. They do not recognize the old host's `unified` sub-mount the way the private C976/C70 correction did. Strata lines 329-418 and XeStrata lines 301-390 preserve these assumptions. Therefore upgrading blindly can lose the existing hybrid/root/strict-counter fixes. Rebase the smallest necessary correction against the selected build and run the existing host-memory regression before any large load. This is source inspection, not a current-binary execution or a claim that every Linux host is affected.

## Fresh host observations

Read-only Windows inventory in this review: WSL 2.0.14.0, kernel 5.15.133.1-1, Windows 10 build 19045.7807. `wsl --help` exposes `--mount --vhd`; the current shell is elevated. No distro was listed as running. No distro was started to check model presence or current Linux mount topology.

- C: free space: **128,692,879,360 bytes**, about **119.86 GiB**, on a Kingston SUV400 SATA SSD.
- AR's registry BasePath remains `E:/AgentRocko/guardian-state/wsl-generations/generation-1790555747849700800`.
- That folder's `ext4.vhdx` has file length **965,483,692,032 bytes**. This is file length, not an occupied-block/sparse-allocation measurement. Moving the entire current image to C: is not the proposed solution.
- The retained source-model identities total **68,026,093,024 bytes**. One raw-model copy would leave about **56.50 GiB** of C: free before filesystem/setup/draft/derived files and later growth. Model files were not rehashed or recopied in this review. Existing 64 GiB pagefile allocation was established by the named newer audit; this review did not change or remeasure it.

Microsoft documents Store-WSL VHD attachment independently of mirrored networking. Windows 10's lack of mirrored mode is not a blanket prohibition on attaching an ext4 VHD. Do not attempt to attach the physical C: system disk. The plan concerns a new bounded VHD file on its SSD, mounted inside the existing AR distro. Startup, missing-volume handling and cleanup still need qualification.

## Next execution, in order

1. **Pin and preflight without loading.** Retain the selected upstream commit/build identity and the old working private memory-test source. Check dependencies and compiler compatibility, actual hybrid mounts, resource guard freshness and model/sidecar inventory. Run the focused memory-reader regression; do not repeat the whole harness suite. Use available compatible artifacts before compiling only the needed inference library. No app distro build.
2. **Establish fast Linux storage.** Recheck C: headroom, then size a single optional ext4 data VHD with explicit OS free-space reserve and room for actual setup artifacts. Copy the existing two shards once, preserve E: originals, verify copied identities and prevent setup from silently downloading a second model. Put active derived files and I/O-sensitive logs there too. Avoid assuming `/mnt/c` DrvFS provides native ext4 random-read performance. Do not copy AR's whole image or create a second OS distro merely to obtain fast storage.
3. **Use an honest WSL profile.** Start with one 3090 sequence, modest 8K/16K declared context, no vision, default INT8 KV, no KV streaming, and explicit pageable resident complement when measured capacity permits. `STRATA_RESIDENT_PIN=0` avoids repeating the known giant pin request; it does not guarantee resident fit. Use `--ple-io direct` only on the qualified SSD path. Capture the actual active mode and reject unexpected fallback as a resident qualification. Mapped experts on SSD are a separately labelled fallback, not a silent success.
4. **Give it a measured CPU allocation.** Resolve physical-core/thread topology and select an admitted worker budget, likely four physical cores/four pool workers initially on this six-core host, leaving interactive capacity. Verify actual affinity and CPU progress. Consider normal priority only for the owned admitted engine profile if evidence warrants it; do not globally remove niceness, fences, RAM guards or CPU limits, and do not assume all-core saturation improves responsiveness.
5. **First answer before a harness marathon.** Use finite startup and inner READY deadlines with progress, memory and I/O observation. Begin with a very short deterministic prompt and small output limit. If storage progress stalls, mode falls back, telemetry becomes stale or the deadline expires, stop the owned attempt and retain the first cause. Do not automatically reload unchanged settings. Measure returned text, actual first-token/total time and stop reason; READY is not a pass.
6. **Use AR's UI for the real qualification.** Once one answer exists, configure/use the existing local OpenAI-compatible route and verify a plain answer followed by one read-only tool/result/final-answer round. Record actual context and request size. Only then try a bounded coding worker. High-context/concurrent/multi-GPU claims need their own short measurements after a baseline works; keep XeStrata and performance-tuning variants out of the first pass.
7. **Close and decide.** Verify owned process, memory, GPU and leases clear; preserve model storage and old evidence. Advertise only passed capabilities. Native Windows on the same SSD, through AR's bridge, remains the fallback if a specific WSL limit prevents dependable operation; external native-process ownership must be disclosed and managed separately.

## Sources and fast references

- User-named reports: `shadow_auditor/CLAUDE_STRATA_DIAGNOSIS_AND_FIX_20261014.md`; `shadow_auditor/CLAUDE_XESTRATA_HOW_TO_RUN_20261014.md`; `shadow_auditor/2026-10-16_private_strata_read_only_audit_041700/STRATA_READ_ONLY_AUDIT_AND_QUALIFICATION_PLAN_20261016.md`.
- Prior exact trials/private corrections: `2026-10-12-STRATA-METHODS-REPORT.md`, `artifacts/maintenance/strata-methods-20261012/`; current AR CPU policy: `src/agent_rocko/runtime_limits.py`.
- [Strata pinned details](https://github.com/Niko1221/Strata/blob/296b59d2f73c8f04a805df29c2fa97655adace78/docs/DETAILS.md), [installation](https://github.com/Niko1221/Strata/blob/296b59d2f73c8f04a805df29c2fa97655adace78/docs/INSTALL.md), [release](https://github.com/Niko1221/Strata/releases/tag/v0.1.44.1).
- [XeStrata pinned build guide](https://github.com/MistVVK/XeStrata/blob/33e3ad5eb36960d85334bf71f675fbd8c2d3fb87/docs/BUILD.md), [release](https://github.com/MistVVK/XeStrata/releases/tag/xe0.1.43.1).
- [NVIDIA WSL limitations](https://docs.nvidia.com/cuda/wsl-user-guide/index.html#known-limitations-for-linux-cuda-applications), [Microsoft VHD attachment](https://learn.microsoft.com/en-us/windows/wsl/wsl2-mount-disk#mount-a-vhd-in-wsl).
- Captured metadata/docs/source: `artifacts/maintenance/strata-linux-reentry-review-20261016/upstream.json` and its pinned files. This planning review does not change harness ratings or qualify Strata.
