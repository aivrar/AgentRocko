# C829: shared resource headroom for planning, and idle-counter correction

Rocko's explicit resources.read hardware action now reports the same Windows/Linux CPU and RAM headroom used by batch admission. Models and the Connect > Local models / GPU > Check hardware screen can see which system is limiting work, RAM remaining after the existing reserve, and whether current pressure means new heavy jobs should wait. The normal host/snapshot/events polling paths stay unchanged and do not run this extra query.

The probe is advisory, not a reservation or an exact concurrency/ETA calculator. Each actual workload still passes the existing atomic broker, dependency, provider/process-slot, host-pressure and GPU checks. The optional throughput autotuner remains disabled in the durable graph. No model/engine/tool permission, catalog, routing policy, budget or approval was widened. Older hardware fields are retained; headroom is an additive result field and old responses display unknown headroom safely.

## Changes

- host_resource_pressure.py: explicit planning probe shares the existing sampling lock and host margins. It does not update the admission refusal cache or reuse a healthy observation. Busy, unknown, stale and insufficient-time results stay unavailable. Cancellation/deadline is checked before and after observation, and the lock is released on each path. Requests with less than five seconds remaining do not start the bounded four-second host subprocess.
- observability.py: only explicit hardware reads request the extra observation, after the existing GPU probe. Routine dashboard reads remain inexpensive. Each component carries its own observation time; the combined response is not an atomic hardware snapshot or permission to allocate.
- setup-options.js: distinguishes app-environment RAM from limiting-system headroom, displays wait/reservation guidance and useful unavailable-state wording. It starts no work or automatic polling.
- Shared observer correction: real idle WSL samples exposed float subtraction error. The idle delta could be 0.6100000000005821 while total was 0.6099999999996726; the old strict comparison rejected this valid idle sample. The fix permits only the sum of the four floating-point ULP bounds, capped at one microsecond, then clamps within that tolerance. Zero elapsed CPU time and substantive counter reversals/excess idle remain refused. Thresholds and reserves are unchanged. This is an additional reproduced source of false refusal; it does not diagnose every older unknown counter failure or the original desktop freeze.

## Verification and self-audit

67 distinct targeted Python cases passed across the recorded runs, plus 57 final UI tests and Ruff. The first 64-case run covered planning, hardware setup, observability and existing admission. The later roundoff run had 37 passes and one incorrect new fixture; the fixture used equal rather than unequal deltas. After correcting only that fixture, all 11 cases in its final file passed. The existing 27 pressure cases already passed on the roundoff implementation. Do not add overlapping runs. The final UI run follows the final unavailable-reason wording and tests both pressure/healthy display and unavailable diagnostics. No full suite, heavy stress, model call or build.

The saved predecessor hardware handler was executed with temporary state and no native probes: it omitted headroom, so the new integration assertion would fail. Ten tiny real WSL CPU samples reproduced three false strict-comparison refusals. Separate three host observations succeeded; this was not evidence that every reading succeeded. Initial browser responses correctly showed unavailable, and the captured network response confirms that came from the backend rather than a frontend parser defect. The final app restart uses the counter correction.

The actual final UI hardware click returned and visibly displayed:

- App environment: 12 logical CPUs, about 50.0 GiB free of 51.0 GiB.
- Limiting system: Windows, about 37.6 GiB after reserve, CPU 27% busy.
- RTX 3060: about 8.2 GiB VRAM free; RTX 3090: about 23.8 GiB free.
- A clear statement that each job still needs a fresh resource check/reservation and capacity determines concurrency.

These are timestamped observations, not permanent capacities. Screenshot c829-final-headroom.png was visually inspected; text is readable and the existing controls remain usable. No local model, download, creative generation or deliberate saturation was started. The difference between WSL and Windows demonstrates why the planning view needs both.

Self-audit checked the shared lock and refusal-cache boundaries, fresh/unknown semantics, unchanged lightweight read actions, legacy UI fallback, cancellation/deadline behavior, and the distinction between read-only guidance and actual admission. No additional limiter, speculative autotuner, background polling thread or hard-memory-limit claim was added. Source line-ending proof preserves every unchanged line. All 78 final loaded fingerprint entries match 77 unique source paths. C828's 77 loaded entries represented 76 unique paths; the prior integrity result stands, but those entries should not be described as 77 distinct files.

## Cleanup, evidence and limitations

Both source instances exited zero after ordinary UI shutdown. Both successive sole visible Edge controllers closed their own sessions cleanly. The final source broker has zero active leases, activities, processes and cleanup obligations. No global WSL shutdown or action on unrelated workloads. The first launcher mistakenly named /usr/bin/python3, which this portable distro does not provide; it failed before Python ran. The corrected launcher used the documented python3 entry point. A read-only view command timed out while the first cold source startup was pending and later completed; it was not resubmitted as an effect. Cold-start duration is not diagnosed by this receipt.

The UI assets were cached by the running source app, so the final wording and observer correction were qualified after normal source restart. This is source-app acceptance, not a package rebuild, installation, activation, fresh-machine or cross-platform qualification. Admission remains estimate-based rather than a hard RAM ceiling or fractional CPU quota. All heavy concurrent combinations remain unqualified.

Shadow audit requests were written while work proceeded. No new incoming root mail was present at the last check. The original creative checklist remains open; this is the user's resource-priority correction inside that operation, not completion of every creative qualification.

Evidence: artifacts/maintenance/creative-planning-headroom-20261009/manifest.json.

