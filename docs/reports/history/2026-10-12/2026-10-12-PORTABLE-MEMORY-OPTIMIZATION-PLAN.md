# Portable memory and CPU optimization

User authorization: optimize memory accounting, reserves, cache handling and local-load sizing across small machines and large multi-GPU hosts. Speed and correctness together; preserve portability and explicit user ceilings. No full AR distro build or activation, pagefile/WSL reconfiguration, global cache purge, unrelated process termination or model download is part of this slice.

## Work blocks

1. **Memory observations and cheap pressure checks.** Separate physical available RAM, Windows commit capacity and Linux swap/cache observations. Do not count pagefile/swap as RAM or add reclaimable cache twice. Remove unnecessary full-system I/O/process enumeration from frequent CPU/RAM pressure checks. Preserve freshness, cancellation and bounded subprocess/thread lifetimes.
2. **Transparent resource reserves.** Show effective capacity, desktop headroom, AR interactive/recovery reserves, current reservations and remaining load room distinctly. Review percentage-based defaults on small/large hosts; keep existing saved/user configuration unchanged. Consolidate test guidance so a trial does not unknowingly apply an additional blanket floor after the product margin.
3. **Bounded cache and load sizing.** Improve request-local integrity-cache retention under concurrent verification and changing pressure. Give actionable CPU/RAM/VRAM/context/concurrency guidance through existing planning/manual surfaces. Derive only what known engine/model metadata supports; retain unknowns rather than promise a fit. Disk offload is explicit, not automatic extra RAM. Never evict unrelated workloads or silently increase user ceilings/change quality settings.
4. **Qualification and handoff.** Targeted behavior/regression tests on final bytes, actual read-only Windows/WSL observations, isolated small/large/constrained-host cases and the affected UI. Reuse prior engine quality proof; only a bounded additional live case if needed to validate changed resource behavior. Self-audit and shadow review, exact originals/hashes, update the ledger and retain actionable limitations.

## Status

All four blocks completed in source as C975. See [results, test boundaries and remaining qualification](2026-10-12-PORTABLE-MEMORY-OPTIMIZATION-REPORT.md). Previous option-promotion slice C974 remains sealed and complete. Saved budgets and OS memory settings were preserved; cgroup/commit ceilings and bounded CPU/cache behavior were added. No full app build or activation.

Known starting evidence: this host has 64 GiB physical RAM, a custom Windows pagefile initially 64 GiB/max 128 GiB, WSL cap 52 GiB and swap 8 GiB. These are observations of this host, not portable defaults. Strata's private trial used the product's 10% headroom plus a separate 6 GiB test floor; no proof of an actual OOM. Guest/host discrepancy was not fully attributed. Do not reinterpret that run as proof a smaller margin necessarily succeeds.

Packet: `artifacts/maintenance/portable-memory-optimization-20261012/`. Shadow collaboration uses the existing file mailbox. Archive incoming mail after fully reading and acknowledging exact identities.
