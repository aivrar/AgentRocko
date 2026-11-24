# C801: pressure check efficiency, freshness and existing-lease execution

Resource checking now briefly reuses only recent universal refusals, never healthy approvals. A CPU/unknown hold lasts three seconds; GPU-unknown holds apply only to the same selected GPUs, and a large memory request's refusal does not block a smaller request. Native waits retry admission once per second and retain responsive cancellation and the original timeout. This reduces repeated Windows probes and broker writes while pressure persists without a new background poller.

Host snapshots retain Linux/Windows domain facts, margins and the limiting CPU/RAM domain. Refusals name the domain or GPU and show required/available bytes where applicable. Collection age includes the Windows/GPU calls. Broker commit now measures age from before the callback and refuses at three seconds, instead of timestamping old counters anew after it. Counter stdout is captured to a temporary file and read into Python with a16KiB bound; subprocess deadlines remain4s/3s. This bounds in-memory capture, not all possible disk writes or cross-WSL process lifetime.

An exact existing lease can now receive a separate pre-effect headroom check without renewal, rebooking or release. Native admitted/borrowed execution checks inside its cleanup boundary before Popen. Borrowed/resident memory isn't booked again; CPU pressure and exhausted host margin can still hold it. Dedicated unallocated native work checks its full request. Cancellation releases owned admissions and preserves borrowed owner leases. Generic Omni checks before loading and before invoking; a pressure refusal leaves its ready/loaded worker healthy and creates no active invocation. Replay semantics remain unchanged.

## Verification

The final affected pressure/native/broker/Omni run passed78cases. After tightening broker age to include callback time, the final pressure/broker selection passed52cases; other source was unchanged. Ruff is clean. Earlier31/23-case runs are overlapping development checks, not additional unique coverage. Tests cover refusal reuse and expiry, fresh healthy checks, GPU hold scope, smaller-job progress, output bounds, stale data after a slow GPU query, scheduler retry, post-probe cancellation, borrowed ownership and a real no-weight Omni worker load/invoke refusal-and-retry lifecycle. No model weights, real generation, GPU stress, render, full suite, build or installation.

A read-only Windows+WSL/GPU probe on an earlier C801 draft succeeded in1.74s, retaining each domain: Windows13% versus Linux~1.6%, with Windows limiting RAM. The observation functions did not change afterward; later guard/pre-effect changes are tested offline. An initial real query returned failure and correctly did not authorize work. Bounded diagnostics with the same command/options subsequently succeeded; no cause is asserted for that first transient failure. Its original traceback is retained in the work transcript, with subsequent diagnostics in this packet. No name-based termination or foreign process action.

## Remaining resource work

C801 is not a hard memory quota or a complete adaptive scheduler. Simultaneous pending model-load demand still needs a safe phase gate/accounting; point-in-time free memory cannot be spent by multiple not-yet-materialized loads. Other direct engine queues and Comfy/Speech resident effects still need their specific integration. Windows formatted-counter interval semantics and exact cross-interop timeout cleanup remain unqualified. CPU affinity has the previously documented fractional/Windows limits. The earlier CPU100% incident remains unattributed.

Parent app still serves C799. The owned visible browser was stopped cleanly with zero remaining worker/resource/cleanup records after checking that restart. C800/C801 will be served together after the next resource slice. The full creative operation stays active, but heavy tests remain paused. Existing normalization203, MiniCPM speech quality, Last Beacon correction and the26-row creative checklist remain open.

Evidence: artifacts/maintenance/creative-pressure-sampling-20261009/manifest.json. Shadow auditor has the specific pending-load integration question in for_shadow_auditor_20261009_042900.md; work does not wait on mail.

