# Local workers: accepted bounded code review in serial and parallel

C1094 follows C1093. Two Qwen3.8 dense 27B workers answered ten Boolean claims about exact Codex/Grok execution-boundary source excerpts. Both variants matched the hidden frozen oracle exactly. Independent Sol 6.1 low-effort review read both excerpts completely and approved each pair. No worker tools, repairs or model retries were used.

| Observation | Serial | Parallel |
|---|---:|---:|
| Correct claims | 10/10 | 10/10 |
| Local-worker envelope | 13.881 s | 7.189 s |
| Worker overlap | 0 s | 7.180 s |
| Observed full workflow | 186.200 s | 56.780 s |
| Reviewer model calls | 4 | 4 |
| Total reported input tokens | 72,794 | 72,740 |

This is one accepted matched pair, not a general causal speedup. Serial ran first, the reviewer took different tool paths, and one serial reviewer call lasted about 114 seconds. The 1.93 worker-envelope ratio describes this observation only. Four engine observations reported zero cached prompt tokens; that does not exclude other warm-state effects. Cold model planning/loading is separate from these warm workflow measurements.

## Exact scope

The operator supplied the excerpts, claims, fixed graph, routes, limits and normal public Run requests. The workers had no tools and were given source rather than discovering it. This proves a useful bounded classification role, not autonomous planning, complex independent coding, general local reviewing or a competitor ranking. The reviewer used repository reads in serial and workspace reads in parallel. Both yielded exact full content and matching hashes. The frozen prompt called them Python files; they are Python method excerpts in two text files, not complete application files.

The model profile remained stock Q4_K_M, two 32K slots, q8 KV, reasoning off, four CPU threads and the existing 3090/3060 split. No model or dependency download, app build, installation, resource-limit increase or credential copy occurred. The isolated source launcher retains its previously disclosed development dependency reconciliation; this is not immutable installed-app qualification.

## UI, history and cleanup

AR's governed visible Edge browser was used to view the workflow, release the exact owned model route and shut down the source app. An explicit View refresh showed the accepted parallel workflow. Earlier terminal screenshots were stale; this does not qualify continuous live UI refresh. The browser and source helpers exited normally. The final Linux check found no owned source/model processes, no listener and zero active resource/process/activity/quota records; the resource configuration hash is unchanged. Other distros were not shut down.

All 11,007 earlier events across 687 streams remain exact prefixes. The compact export adds 172 events and verifies 29 artifacts with no unresolved references. Production source pins are unchanged from before the trial. No application tests were repeated for this evidence-only slice.

## Setup mistakes and self-audit

The first helper expected a dependent review preview to report an immediate fit; it correctly reports pending evidence instead. The corrected version resumed setup before Run. One UI fill was refused by focus protection before any run request; a fresh observed reference resolved it. A baseline export was accidentally invoked twice after losing its process handle; the second refused overwrite. All are retained, not counted as model failures or retries.

The initial answer classifier mishandled nonfinite JSON; eight offline assertions qualified the version used before runs. The first post-run classifier recognized only workspace reads, so it missed the serial reviewer's complete repository reads. Version 3 adds that exact shape, still requiring line 1, EOF, identical content and hash. It does not relax the oracle or rerun any model.

## Auditor findings and next work

C152 and C153 were read in full, acknowledged by exact hash and archived. Their linked supporting probes are not claimed read. Buffered native CLI output timestamps must not be described as actual provider first-token timing; that reporting correction is next. Optional bounded native usage observations may clarify future calls without altering canonical usage or rerunning a comparison. The old Grok total-count discrepancy remains unexplained.

Camoufox remains explicitly unqualified: absent in the Linux test environment; the available Windows 0.4.11 is outside AR's qualified 0.5 range. No browser was installed or qualification gate bypassed. The availability observations are recorded separately in `artifacts/maintenance/harness-camoufox-modal-20261013/`.

Evidence: `artifacts/maintenance/harness-local-boundary-review-20261013/`. Earlier failed comparisons remain failed and unchanged. Broader autonomy, unknown-source quality, learning benefit, cross-machine delivery and consistent quality per minute remain open.
