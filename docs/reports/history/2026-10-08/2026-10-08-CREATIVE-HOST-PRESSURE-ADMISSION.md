# C799: fresh host headroom before batch admission

New heavy batch requests now check current CPU, available RAM and selected GPU free memory before the global broker creates a lease. WSL observes both Windows and Linux, using the worse CPU load and smaller RAM headroom. RAM retains at least 10%/512 MiB host headroom, GPUs retain 512 MiB, and CPU pressure at 85% defers new work. Failed observation is reported as unknown, never healthy. Lightweight requests, interactive control and recovery remain available. Existing committed reservations still independently limit aggregate concurrency.

The bounded probe runs outside SQLite write locks, and concurrent calls cannot fan out host probes within the process. A sample that ages waiting for the write lock is refused. Exact existing lease replay does not resample or acquire more capacity. A temporary refusal burns no request identity or capacity. The existing scheduler reports backpressure and can retry the same work once headroom returns; no queue/history schema changes.

Common native jobs wait at most 30 seconds for pressure, within their original execution timeout, and observe cancellation. Cancellation or deadline reached during a successful observation releases the newly admitted lease before any child starts. Other direct engine-load callers still receive a transient refusal rather than a general durable auto-resume queue; that integration remains open.

## Verification

67 broker/bootstrap/native/pressure cases passed. After test-only lint cleanup, the 14-case pressure file passed. Self-review then added cancellation-during-successful-probe, original-deadline enforcement and real scheduler-pressure recovery: the final affected pressure/native/scheduler selection passes 37 cases, and Ruff is clean. These counts overlap and must not be summed as unique coverage. The unchanged broker/bootstrap code remains covered by the earlier 67-case run. No full suite, model, GPU workload, render or stress test was run.

One real read-only WSL-to-Windows/GPU sample succeeded in 2.15 seconds: Windows checked, CPU 12%, RAM headroom about40.4GiB, both GPUs observed. The first probe caught a PowerShell-string typo in this unshipped implementation; it was fixed and a parser regression check added. The live sample is a snapshot, not proof about the earlier reported freeze. All unchanged source line bytes are preserved.

## Scope and next work

This is a point-in-time admission safeguard plus the existing reservation budget, not hard RAM enforcement or a promise that external programs cannot saturate the host. Concurrent loading peaks and the accuracy of each model's reservation still require attention. It does not dynamically resize a running model, forcibly reclaim unrelated memory, or solve every launcher/queue. C798 supplies CPU envelopes for common native, generic Omni and MiniMax children; other launchers and running-work response remain open in the host responsiveness plan.

Current app still serves C796 at recording time. Source restart/served verification follows; no app build, install or activation. Heavy creative work remains paused. The original full creative checklist, saved speech diagnostic and Last Beacon correction remain active, not replaced by this priority.

Evidence: artifacts/maintenance/creative-host-pressure-admission-20261008/manifest.json.

