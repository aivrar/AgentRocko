# Strata methods: measured trials and WSL compatibility

This bounded retry is finished. **No Strata method passed the source-tool/answer qualification.** Resident performance, compressed KV concurrency and XeStrata live inference remain unqualified. No preset was promoted.

The user asked to retry Strata after the portable memory work. Packet: `artifacts/maintenance/strata-methods-20261012/`. No AR distribution build, activation, new model download, OS memory-setting change or global cache purge.

## Results so far

| Trial | Result | Meaning |
| --- | --- | --- |
| CUDA Strata, mmap PLE, mmap experts, INT8, 16K; production WSL counter transport | Cancelled before READY after two stale host observations. Clean owned cleanup. | Monitoring/setup failure, not OOM or model quality. |
| Same profile with private Windows native-counter transport | READY in 780.67 seconds; first request timed out at 300 seconds while native log reported pending file reads. No returned answer. GPU peak 21,765 MiB; minimum sampled headroom 14.16 GiB after AR physical margins. Clean owned cleanup. | Loading passed; tool/answer qualification failed on responsiveness. |
| Resident-expert profile, initial attempt | Refused before model launch after the hybrid-cgroup correction exposed this WSL host's actual legacy controllers. | Correct refusal; not a model trial. |
| CUDA resident experts requested, mmap PLE, INT8, 16K | READY in 796.68 seconds, then first request timed out at 300 seconds. Native memory detection failed and silently fell back to mmap. Clean owned cleanup and unchanged imported source identities. | **Resident mode was not activated.** This is another disk-backed failure, not a resident benchmark. |
| Private patched CUDA resident profile, INT8, 16K; per-check Windows process | Guard stopped cold loading after two stale observations. Clean owned cleanup. | No request and no resident-performance result. |
| Same patched profile; persistent Windows sampler publishing to E: | Guard stopped cold loading after stale samples. All owned resources cleared; temporary sampler stopped. Its counter collection peaked at 0.417 s, but publication starts had a 12.302 s gap. | The sampler did not qualify under this storage pressure. A native shutdown wait also reported a five-second timeout, although final containment and broker cleanup were clear. |
| Same patched profile; sampler publishing its tiny record to system SSD | GPU cache fill took 784.8 s. Pinned 16.31 GiB host allocation was refused; native code tried pageable RAM. The Python server then stopped at its own 900-second READY limit. Total trial 953.04 s; zero model calls. Clean owned cleanup. | My 2,100-second outer startup deadline did not override Strata's inner default. This is a failed startup experiment, not a 90-second answer failure or resident-speed result. |

Model: existing Model Hub IQ2_XS Qwen3.8-Flash-Next GGUF, two shards totalling 68,026,093,024 bytes. This is a compatible large MoE, not the dense Qwen27B. Initial trials reuse the pinned Strata 0.1.42 binary/source and pack; later trials use the explicitly recorded private native correction below. Download-checksum metadata plus unchanged weight stat identities are distinguished from a new full 64 GB weight hash. Derived pack and native identities are recorded per trial.

The private observer transport uses this developer machine's Windows Python. It retains AR's current physical, system-commit and cgroup admission checks and three-second freshness requirement, but is not a portable installed transport qualification. The mmap trial had 130 accepted samples (maximum age 2.9805 seconds) and 11 rejected stale collections, up to 14.589 seconds old. Successful sample starts were up to 34.1445 seconds apart. Thus the reported memory/VRAM figures are sampled extrema, not continuous monitoring guarantees. The resident monitor checks physical/cgroup margins, commit exhaustion, sustained CPU pressure, GPU allocation and telemetry availability; it is not identical to all admission predicates. The earlier mmap trial lacks a pre-run product-import identity capture. Subsequent resident helpers record actual imported product source paths/hashes before and after; do not retroactively attribute that capture to the earlier run.

## Resource compatibility fix

Shadow C68 found that C975 inspected legacy memory/CPU memberships only when no unified row existed. Six new regression cases reproduced that omission. An initial conservative refusal fixed the omission (22 tests passed), then actual WSL inspection showed this machine has legacy memory and CPU controllers alongside unified root. The initial resident attempt was refused before launch.

The final source now observes bounded visible v1 memory/memsw and CPU ancestors, alongside existing v2 limits and affinity. Missing or malformed applicable counters, changing limits/membership, invalid paths and excessive depth refuse observation. Combined memory+swap room can tighten admission; it is never added to RAM. The kernel's common 64-bit unlimited memory sentinel is recognized; smaller values stay conservative finite limits. No hierarchy is edited.

Final targeted source verification at this stage: **50 passed** across `test_linux_allocation_limits.py`, `test_legacy_allocation_limits.py` and `test_portable_resource_planning.py`. Earlier post-fix assertions used the wrong existing refusal-code name; their failed log is retained, and the final assertions use `host_pressure_unknown`. C975's sealed packet is unchanged. Its earlier live observation only measured the v2 path and did not prove legacy controllers were absent.

## What remains unqualified

No further cold load was started. A prepared follow-up now sets the documented `STRATA_ENGINE_READY_S=2100` as well as a slightly longer outer startup deadline, retains the 90-second response deadline, uses the corrected timestamp adapter and checks complete build proof. It explicitly requires full resident activation. `run_resident_next_prepared.py` is **not run** and must receive fresh sampler/run IDs and state before use. The earlier 90-second request deadline was never exercised because those starts failed first.

First qualify one actual resident source-tool/answer round with fresh telemetry and a realistic startup budget. Pinning availability is not identical to guest `MemAvailable`: this run's CUDA pinned allocation failed despite guest reclaimable cache. Budgeted/partial residency, multiple GPUs, compressed KV and two-slot throughput remain separate comparisons. XeStrata contains the same original host-memory-reader assumptions and has not been patched or rerun here. No throughput/quality conclusion is drawn about it, dense Qwen27B, or different hardware from these failures.

## Private native compatibility correction

The upstream CUDA reader assumed unified controllers were mounted directly under `/sys/fs/cgroup`, skipped legacy memory limits when a unified membership existed, and mishandled the trailing separator for a root membership. This WSL host uses the hybrid `unified` subdirectory and legacy memory/CPU controllers. The resident attempt therefore fell back despite adequate sampled RAM.

`patch_engine_memory.py` plus `fix_engine_root_path.py` preserve the original source and binary and fix these cases in the private CUDA source. The initial new hybrid fixture failed, exposing the root-separator issue; that failure is retained. The final incremental build and the native host-memory test pass, including pure v2 root, hybrid row order, tighter v2 limit, malformed limit, unlimited root and the actual host probe. The actual host reported 53,823,160,320 available bytes. This is a **private patched CUDA engine**, not a stock-upstream or all-backend claim. No AR distro build occurred.

The user correctly questioned the five-minute no-answer timeout. `run_verified_resident.py` now limits each request to 90 seconds, records the actual activation, and refuses to call the model when resident mode falls back completely. A partial resident budget remains separately identified. This changes the experiment, not global app timeouts.

## Final shadow review and self-review

Shadow C70 was read in full, acknowledged with exact hashes and its letter archived. It found an inherited native legacy-counter failure case, a cached-sample timestamp issue in the private adapter, and a weak build-result predicate. These are corrected in new source/helper versions; the running trial's bytes were preserved.

- Native v1 finite limits now require strict valid counters; unavailable/malformed applicable legacy capacity refuses a fit. Known unlimited limits remain accepted. Pure/hybrid missing usage/limit, malformed/overflowing counters and unavailable mounts are covered by the native host-memory test. The final two-core incremental build and that test passed. Final binary: `d6335a1b6e78a8c939a6c41b737de68bf0da4656e2ef9f06a2f8467aec29c87f`. `engine-c70-final/` contains actual captured final source, distinct from the earlier model trial's `engine-final/` source. The native reader still uses fixed mount assumptions and different cache/hierarchy accounting from AR; it is not advertised as equivalent to AR's guard or qualified on every platform.
- `private_host_ssd_v2.py` rebases the Windows sample's original time into the caller's monotonic clock, retains the earliest origin through the real guard/GPU check, and uses observation-local state for overlapping callers.
- `trial_proof.py` requires the ordered compile/test steps, completed status, zero exit, untruncated logs, no stop/error and clean monitor/owned state. The actual saved final build satisfies it.
- **19 private safety tests passed** for age-plus-delay, future/stale/wrong/oversized records, GPU delay, concurrent observations and invalid build records. The first run took 129.87 s. An attempted stop found it had already exited successfully; a diagnostic rerun then passed in 1.11 s. That rerun was redundant and is not added to totals. Its cause is not claimed to be a product bug. The 50 AR source tests were not repeated.

The final model trial used the pre-C70 timestamp adapter. It is diagnostic, **not qualification of the corrected freshness contract**. It recorded 136 accepted observations, no rejected ones, maximum recorded Windows age 1.1063 s, sampled minimum headroom 3.535 GiB after margins, and GPU peak 21,511 MiB. Sample starts still had a 36.973 s gap, so these are not continuous monitoring guarantees. The corrected adapter was exercised with fixtures and the final native build, not a further model load.

The SSD publisher produced 1,324 samples, maximum counter collection 0.201 s and maximum publication-start gap 1.005 s. Both temporary Windows publishers exited on their explicit stop flags; the SSD scratch directory was copied into evidence then removed. All six launched trials ended with zero owned broker/process counts and zero 3090 allocation. The 3060 desktop was not evicted. Native and AR source originals, failed attempts and prior sealed packets are retained.

## Fast reference

- Packet index: `artifacts/maintenance/strata-methods-20261012/README.md`.
- Measured terminal outcomes: `results-summary.json` and the individual immutable trial records.
- Final AR tests: `legacy-final-tests.txt`; private adapter/proof tests: `private-safety-tests.txt` and the separately labelled diagnostic rerun.
- Native correction/build: `engine-c70-patch.json`, `engine-hybrid-c70-build.json`, `engine-hybrid-c70-memory-test.txt`.
- Sampler closure: `windows-sampler-receipt.json`, `ssd-windows-sampler-receipt.json`, `ssd-sampler-cleanup.json`.
- C976 checkpoint manifest/ledger receipt binds the final source and evidence. No app packaging, installation, activation, new model download or OS memory-setting change occurred.

The slow production WSL host-counter transport under cold disk loading remains an integration limitation. Mixed-controller source behavior is corrected; finite/hybrid cases are fixture-tested and current live host limits are unlimited. This is not all-hardware, installed-app or autonomous-harness qualification.
