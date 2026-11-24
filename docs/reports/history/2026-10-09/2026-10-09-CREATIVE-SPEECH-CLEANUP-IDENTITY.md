# C812: exact Speech child cleanup and gateway integration

The resource-controls operation continues. Heavy creative qualification remains deferred until the coordinated source restart; the original desktop freeze is still unattributed. Serving app is C809, not this code.

## Changes
- Speech startup/health/ASR observe original child exit without reaping it. Group signals retain the waitable child with Linux WNOWAIT and CPython Popen's wait lock; exact birth, original PID/group/session and SIGCHLD ownership are required. A reaped or unowned child is never numerically signalled.
- Timeout, health and gateway shutdown share the manager's synchronous verified cleanup. Failure retains registry, port, log monitor and resource ownership; a later shutdown can retry. Per-worker nonblocking cleanup locking prevents competing cleanup owners without blocking unrelated workers.
- Proven reuse of the original session-leader number means its old group is gone. Cleanup does not probe or signal the replacement group; broker reconciliation applies the same invariant. Missing identity still refuses.
- No permissions, model routing, tool catalogs, dependencies, packaging or installed files changed.

## Verification
- First combined selection: 45 passed, 7 failed (the new POSIX stand-in omitted SIGCHLD on Windows). Corrected only the stand-in.
- New cleanup tests then 10 passed. Final formatting and removal of an unused test import were followed by the 15-case new cleanup/prior-audit selection: all passed. Earlier successful unchanged files were not rerun.
- Tiny real Linux check: both running and exited-but-unreaped owned children were safely signalled, reaped and their groups proven absent; attempts to signal already-reaped children refused. No model, GPU, render or heavyweight process used.
- Final Ruff and original-byte line-ending checks recorded in this packet. See process-identity-tests.txt for shared identity regression coverage.

## Scope / remaining
C812 closes the registered child signal race and legacy gateway cleanup bypass. Legacy orphan scanning is not changed or newly qualified here. Next: exact gateway-loss handling, phase settlement fault marker, allocation recheck after physical observation, and conservative retained-memory accounting from fully-read shadow mail 063249. Do not call cached memory reclaim safe based on current RSS against another model's future peak; that correction is pending. C810 estimates remain conservative estimates, not OS hard ceilings.

Linux wait semantics: https://man7.org/linux/man-pages/man2/waitid.2.html (WNOWAIT retains wait status until a later reap). Source also requires the process handle's wait lock and no external reaper. Standalone non-POSIX observation does not gain group signalling.

