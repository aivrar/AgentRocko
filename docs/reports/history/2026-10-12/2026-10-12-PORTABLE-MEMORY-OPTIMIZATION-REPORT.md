# Portable memory and CPU optimization — C975

The authorized source slice is complete. This follows C974's optional inference-engine integration; it does not rebuild or activate the installed distro. Planning reference: [portable optimization plan](2026-10-12-PORTABLE-MEMORY-OPTIMIZATION-PLAN.md).

## What changed

1. **Cheaper pressure sampling.** Frequent admission checks use CPU and memory counters without enumerating processes, disks, network interfaces or GPUs unnecessarily. Full observations remain available for monitoring. Custom counter sources retain their compatible fallback.
2. **Physical RAM, commit and swap stay separate.** Windows uses actual system CommitTotal/CommitLimit from GetPerformanceInfo, including through the WSL host observer. A large pagefile never increases the RAM budget. Linux swap/cache are diagnostics; available RAM already includes the kernel's reclaimable-cache estimate. New heavy work must fit physical and commit ceilings independently. Resident effects do not reserve their whole allocation twice; cleanup and recovery remain available.
3. **Current Linux allocation limits.** Bounded cgroup-v2 membership/mount reads check up to 64 visible ancestors, their finite memory limits/current usage, CPU quotas and affinity. Current cgroup room can defer a load despite ample host RAM. First-start configuration now sees nested limits too. Malformed, unreadable or changing applicable observations refuse rather than report healthy capacity. No cgroup settings are changed.
4. **CPU pools follow the reviewed budget.** llama.cpp generation and prefill use the reserved whole-core share when threads are automatic; an explicit thread choice is preserved. Common OpenMP/MKL/OpenBLAS pools follow the reservation. NumExpr has matching pool/maximum settings, capped at 64; runtime compiler pools use the reservation up to four jobs. Kernel process limits remain the enforcement boundary. This prevents automatic library defaults from selecting the whole host; it is not a promise that all engines honor every environment hint.
5. **Concurrent, fresh verification-cache retention.** At most one verification scope in an AR process can retain from the initially observed spare headroom. Competing verifications still hash concurrently and retire their own consumed ranges. Retention expires three seconds from the original observation, including during a long file hash. Every byte and the file identities remain checked. Exceptions and nested scopes release ownership correctly. File-specific retirement advice never purges the global cache.
6. **Clear planning and UI accounting.** Models → Connect → Local models / GPU → Check hardware shows Windows/Linux physical headroom, commit, swap, AR's configured total, interactive/recovery pools and remaining batch reservations. A finite cgroup appears separately. Load plans explain context × sequence capacity, CPU threading, cache/offload tradeoffs and unknown peak memory. They never silently lower context, alter precision or increase a user ceiling. Dynamic dispatch reduction under pressure was already present and remains in place.

Saved/default resource budgets, Windows pagefile settings and `.wslconfig` were left unchanged. Reserves are scheduling ceilings, not allocated memory. A new load must fit the minimum of remaining batch room and fresh allocation headroom; the reserve pools must not be subtracted a second time from live headroom.

## Verification and measured effect

Evidence directory: [portable-memory-optimization-20261012](artifacts/maintenance/portable-memory-optimization-20261012/). Runs overlap; **do not add these counts into a unique-test total**.

| Evidence | Result / scope |
| --- | --- |
| `pressure-tests.txt` | 58 passed: initial cheap-counter, host/commit, planning and observation checks |
| `planning-cache-tests.txt` | 124 passed: cache, fleet plans, launch contracts, policy and accounting integration |
| `final-resource-tests.txt` | 125 passed: completed pressure/cache/thread slice before cgroup addition |
| `cgroup-tests.txt` | 63 passed: cgroup plus host/planning/first-start integration |
| `engine-integration-tests.txt` | 177 passed, 2 skipped: related engine/compiler-option callers; skips require POSIX change-time proof |
| `final-regressions.txt` | 28 passed: cache ownership/expiry, failed-verification release, original observation lifetime, constrained and large hosts |
| `final-cgroup-tests.txt` | 15 passed: final cgroup tests, including non-root mounts and Unicode mount records |
| `final-cpu-cache-tests.txt` | 72 passed: final CPU/cache/launch-contract regression run, including 128-core settings |
| `ui-tests.txt` | 145 passed: setup and model-workspace UI |
| `final-setup-ui-tests.txt` | 58 passed after cgroup display addition |

The final line-ending pass changed no code semantics: normalized text was equal, and Python ASTs were equal. Exact before/after formatting identities are in `format-only-corrections.json`. `line-ending-review.json` reports zero changed endings on unchanged lines and no inconsistent added endings. The source index lists all 20 changed/new source and test files with originals and hashes; the checkpoint retains final copies. No full-suite rerun was needed.

Actual read-only Windows and WSL observations succeeded (`host-win32.json`, `host-linux.json`). Five small timing samples showed the raw counter reader falling from a median **19.4 ms to 7.5 ms on Windows**, and approximately **0.41 ms to 0.14 ms in Linux**. These are this host's reader costs, not entire admission latency or model throughput. The fixed CPU sampling interval, WSL host query and cgroup checks remain. This host's visible cgroup had no finite RAM limit and a 12-core affinity/quota ceiling.

The real source app was opened visibly in Edge through AR's BrowserControlRuntime/Playwright. The hardware inputs, refresh, rendered values and screenshot were checked, with no page/console errors. `operator-ui-memory/hardware-final.png` is the inspected screenshot. This visible check precedes the later cgroup-specific display addition; that addition has the final 58-case UI run and live Linux counter evidence, not a second screenshot. The load-plan advice has UI and backend integration tests; no large model was rehashed just to photograph that text. Source shutdown exited successfully and the browser reported zero remaining workers/resources/cleanup.

Two initial UI launch attempts reused stale isolated catalog state and stopped before serving. The successful check used a fresh isolated state. One operator UI command named a tab as a link and timed out without an action; using its observed tab role succeeded. These setup mistakes are retained in the packet and are not product failures. An optional online documentation lookup was abandoned when it stalled; the installed PyTorch source confirmed the compiler environment controls instead.

## Shadow review and self-review

The C66 integration audit and C67 memory audit were read completely, acknowledged by exact hashes and archived. C67 confirmed the pressure/commit design and same-process retention correction. Its two actionable findings are addressed: effective cgroup headroom is checked, and retention carries the original sample time. New focused tests cover both. Follow-up review was requested through the existing mailbox; no unreceived review is claimed as approval.

Self-review covered the changed call sites, actual Windows native structure layout, WSL output, physical/cache/commit separation, reservation partitions, no duplicate retention allowance, expiry during both integrity readers, cleanup exemptions, Unicode/nested cgroups, thread counts on small and 128-core fixtures, older response compatibility, exact source fingerprints and unchanged-line preservation. No permission, routing policy, tool catalog, dependency, model file or API contract definition was changed.

## Boundaries and future qualification

- This is tested **source**, not installed-app delivery. Full packaging/activation still needs separate authorization.
- No model generation or large-model throughput benchmark was repeated. Smaller CPU pools can trade single-job peak speed for concurrency and desktop responsiveness; tune explicit reservations with measured workloads. Runtime compiler concurrency is conservatively capped at four.
- No claim of support for every OS, accelerator or home datacenter follows from fixtures. Real observations were on Windows/WSL here. Cgroup v1 resource controllers fail closed; ancestors hidden outside a container's namespace cannot be inspected.
- Retention coordination is process-local, not a cross-process cache reservation. Completed cached files are not globally revisited; the OS owns reclamation. `posix_fadvise` is best-effort and unavailable on some platforms. Production verification is synchronous within its scope; copied asynchronous execution contexts are not qualified.
- Exact KV/peak-memory estimation remains unknown without compatible model metadata and engine measurements. The advice reports this explicitly rather than fabricate a fit.
- Strata is still experimental/unqualified. Its earlier trial stopped at the product margin **plus a separate private 6 GiB floor**, not a proven OOM. Future trials should use current product admission and record any additional test cushion explicitly; do not silently stack it again. This slice does not prove Strata will fit or become fast, and does not change its status.

No app build, activation, model download, global cache purge, unrelated process termination or global WSL shutdown occurred. GPUs were not loaded; final 3090 usage was 0 MiB. The desktop's 3060 use was left alone.
