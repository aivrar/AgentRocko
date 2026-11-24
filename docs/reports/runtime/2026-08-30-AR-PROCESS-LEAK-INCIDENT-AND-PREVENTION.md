# Agent Rocko Process-Leak Incident and Prevention

Date: 2026-08-30  
Severity: critical operational incident  
Scope: development/qualification process ownership; no product data deletion

## What happened

An earlier TQ/llama qualification left `linbox-TQ_Server` running after its
actual build process had ended. A shell helper used a command-text polling loop
of the form `while pgrep -f '<build command>'; do ...; done`. The pattern
matched the polling shell's own command line, so the loop could never prove
completion. The otherwise idle WSL VM retained about 24.6 GB through `vmmem`.

After the first stale shell was removed, an older, separate Codex CLI execution
tree was found still running the same TQ research qualification. It restarted
the TQ distro and `vmmem`. The exact stale Codex tree, its Windows
`research_llama` process, its WSL clients, and `linbox-TQ_Server` were then
terminated. `wsl.exe --shutdown` released the VM allocation. The current Agent
Rocko work session was identified separately and was not terminated.

The leaked command was an ad-hoc development helper, not a function present in
the Agent Rocko repository. Therefore the direct source repair is an execution
discipline change plus test cleanup hardening, not a misleading product-code
change.

## Permanent rules

1. Every process started for development, qualification, or testing must have
   an immediately recorded owner, exact PID/process handle, bounded wait, and
   unconditional cleanup path.
2. Never poll process completion with broad command-text matching such as
   `pgrep -f`. Poll the captured process handle/PID and validate process-start
   identity where PID reuse matters.
3. Never launch a background WSL build or qualification without recording the
   exact distro and the Windows parent process. At completion, failure,
   cancellation, or interruption, terminate owned children, terminate the exact
   disposable/owned distro when applicable, and verify it is stopped.
4. Do not use `wsl --shutdown` while another user's distro is running. It was
   safe in this incident only after the inventory showed every distro stopped
   or the sole running distro was the owned stale TQ distro.
5. A successful test result is insufficient. After any test that starts native,
   model, GPU, browser, or WSL processes, verify that the owned process,
   containment, H1 private-worker generation, H2 resource lease, listener, and
   relevant WSL distro have no survivors.
6. Test cleanup must run even when setup or an assertion fails. Use explicit
   `try/finally` or a registered test finalizer; terminate, escalate to kill on
   a bounded timeout, and wait/reap after kill.
7. Before starting resource-expensive work, inspect for an older Agent Rocko/TQ
   execution tree. Never allow a superseded Codex or qualification process to
   continue competing for CPU, RAM, GPU, listeners, or WSL ownership.
8. When an owned survivor is found, stop feature work long enough to identify
   and remove the whole exact ownership tree, then add or strengthen the
   regression coverage. Do not normalize, ignore, or repeatedly work around a
   leak.

These rules are part of **Speed is King; Quality is God** and the prohibition on
precarious voodoo code. Unowned polling, fire-and-forget processes, and cleanup
that only occurs on the success path are prohibited.

## Repairs made

- Terminated the stale TQ polling shell and exact `linbox-TQ_Server` distro.
- Located and terminated the separate stale Codex/TQ qualification tree that
  could relaunch the distro.
- Shut down the now-unused WSL VM and verified `vmmem` was absent.
- Added unconditional bounded cleanup to the new inference model-worker and
  model-fleet tests.
- Added unconditional cleanup to older distro-containment and
  resource-governance process tests that could otherwise strand a child after
  an early assertion failure.
- Added a missing post-kill wait so the killed child is always reaped.

## Focused verification

- Ruff passed for every touched process-lifecycle test and the current service
  integration file.
- The focused process ownership suite passed: **56 passed**.
- No inference fake worker remained after the suite.
- The stale `research_llama` qualification tree was removed.
- `vmmem` was absent after exact cleanup.

## Current operational boundary

No WSL distro is required for the current model-fleet service integration.
Further Windows-native unit tests must not start WSL. A later Linux portable
qualification may start a dedicated Agent Rocko qualification distro only with
the ownership and cleanup rules above.

## Shared-system resource boundary added after the incident

The workstation may be running unrelated CPU-, RAM-, and GPU-intensive work.
Development activity must therefore treat currently free capacity as a shared
budget, not as permission to saturate the machine. The sustained 99% CPU event
was caused by the orphaned development qualification workload described above;
it was not evidence that the normal Agent Rocko service failed under pressure.

Before any process-bearing or potentially expensive command, inspect current
CPU and available memory and account for unrelated workloads. Prefer static
inspection, linting one bounded target, and fake/in-memory qualification while
the system is occupied. Do not start WSL, model loading, compilation, broad
parallel test suites, or GPU qualification without a separate resource check
and a clear need. Every permitted workload must have explicit concurrency and
time bounds, exact process ownership, unconditional cleanup, and a survivor
audit. If resource pressure rises unexpectedly, stop the exact owned workload
instead of competing with the rest of the system.
