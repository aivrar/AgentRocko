# C816: bounded Speech prelaunch resource waiting

The first C815 source UI Whisper CPU load was safely refused before launch with host_pressure_unknown. The separate actual resource observer also failed once, while later direct diagnostics returned valid Windows counters (39-41% CPU and about45 GiB available RAM). The original counter failure's discarded stderr does not establish a root cause. Nothing was launched, no duplicate ASR was submitted, and the original desktop freeze remains unattributed.

Speech now retries only the broker's explicit host_pressure_* prelaunch refusals for a bounded30-second waiting window, with each observation retaining its existing own bound. It uses the same request identity throughout, fresh healthy observations and existing negative-only sample caching. Other admission/configuration failures remain immediate. Parent cancellation wakes the wait, and a ticket admitted during cancellation is collected and released without Popen.

Final focused tests:26 pass (transient recovery, timeout, cancellation, permanent refusal, late-admission cleanup and resident/worker integration). No successful unrelated suite was rerun. Ruff and original-byte line-ending checks recorded. No weights loaded by this slice, build/install/activation or public protocol change. Final source restart is pending; prior app serves C815.

Next: final source UI load on CPU, inspect actual affinity/reservations, transcribe the existing normalized MiniCPM artifact once, then stop the worker and prove reservations returned. Continue the retained LastBeacon/full26-row creative work after this resource acceptance. Do not infer heavy mixed-job peak guarantees from these checks.

