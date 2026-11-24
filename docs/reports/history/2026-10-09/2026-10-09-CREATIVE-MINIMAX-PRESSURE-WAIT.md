# C839: MiniMax waits for transient host admission, without bypassing capacity

The actual installed MiniMax load was refused before Popen. A separate read-only probe captured a cold Windows CIM timeout, then two healthy checks. The broker replaced the original unknown-pressure refusal with a stale-sample message. A cloned broker also proved that the operator's 32 GiB RAM estimate exceeded the current batch budget; this is a separate, legitimate capacity refusal.

Changes:
- Preserve an existing pressure refusal instead of overwriting it with sample age. A healthy sample that ages still refuses admission.
- MiniMax retries only explicit host_pressure_* refusals before Popen, with one unchanged immutable request, fresh admission, exponential backoff and a 15-second deadline. Shutdown interrupts the wait. Capacity/configuration refusals remain immediate. No post-effect retries, healthy-sample caching or increased resource limits.

Final checks: 54 cases across host-pressure admission, private resource lifecycle, parent supervisor and installation readiness; all pass. Ruff passes. Added cases cover reason preservation, transient recovery, capacity refusal, deadline, cancellation and unchanged request identity. Existing real contained-process ownership/release test remains passing. No application build, model call, paid provider or installed-state change.

Self-review: the same request timestamp is retained on retries; only admission's observation timestamp advances. A cancellation after admission is still caught by the existing pre-Popen guard and cleanup. The retry's maximum duration is 15 seconds plus any already-running bounded probe. Source shutdown sets its event before waiting for the lifecycle lock. CPU/RAM reservations remain admission estimates, not hard quotas or memory caps.

Setup error retained: the first edit script stopped at a mixed-ending test file after applying the two production changes. The follow-up script used the actual LF test block; final tests cover all final changes and unchanged lines retain exact bytes.

Live qualification remains pending in the unsealed full-closure packet. The 26-row operation remains OPEN. No MiniMax generation or load success is claimed here.

