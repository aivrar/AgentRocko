# Startup audit ordering - September 13, 2026

Codex directly authored this harness startup change. Source203's reusable SQLite
writer was withdrawn after failed native acceptance and no demonstrated startup
gain. Source204 restored the exact source202 backend, verified by hash using its
existing 53-test evidence. Source205 changes only the UI bootstrap order.

STARTUP-AUDIT-FANOUT-205: the UI simultaneously opened Product State, initialized
Settings and discovered the main orchestrator. Each request requires durable audit
writes through the same telemetry writer. Saved traces showed lock waits exceeding
request deadlines, followed by additional rejection audits. Startup now lets the
bounded initial Settings operation settle before starting the two automatic
background clients. It does not add timers or raise any timeout. Model execution,
worker concurrency and database durability are unchanged.

Visibility resume does not issue another automatic Settings read during initial
loading. Settings failure still allows status/discovery and the existing single
bounded recovery path. Disposal before Settings completes prevents background
clients from starting later. Manual navigation and controls remain available.

62 affected UI tests passed in 5.617s with runner overhead, no surviving threads.
Checks include successful and failed initialization order, visibility resume,
disposal, existing Settings migration/recovery, and Product State/client behavior.
Source205 was installed and verified in 25.263s during the same clean shutdown
window as rollback. Native source202 baseline: Ready
178.825s, full acceptance 230.052s. Source203: Ready 180.511s, full acceptance
FAILED at 210.525s when self-model timed out. Host/device caches are uncontrolled,
so these operational runs are not a controlled benchmark.

Source205 full native acceptance FAILED: Ready took 193.639s, and the self-model
read timed out; full check ended at 223.652s, without page errors. It is not a
native acceptance pass. The saved startup trace's worst audit delivery was 4.831s,
versus source202's 16.394s. Settings start audit took 4.831s, including 2.480s lock
wait. These selected diagnostics support reduced contention from the small UI
change, but total startup did not improve. Keep overall startup performance OPEN.
Fabric startup still took 41.541s, including master-capsule initialization 31.071s.

COLD-SELFMODEL-205: a bounded read of late operation-log records found the exact
timed-out request completed server-side at 30.281s, after the client's 30s timeout.
Its start/end audits took only 0.539s / 0.832s. The next investigation should isolate
self-model assembly/read work; this result does not justify more logging changes
alone or a larger deadline. Evidence: selfmodel205-timeout-evidence.json. No retry
of the self-model request was made.

Final separate UI/status check completed in 13.956s: native Chat is Ready, draft
empty, and all four tracked work/process/cleanup counts zero. native205-chat.png
was visually inspected. This confirms a usable idle app and does not override
the failed full-acceptance receipt. The small startup-order change is retained;
the more complex source203 writer change remains withdrawn.

No model calls, database maintenance repetition, hardware changes or broad app
repairs occurred. Graph storage/replay and full-export size findings are retained
in the readiness scorecard and docs/reports/harness/2026-09-13-AUDIT-WRITER-LIFECYCLE.md.
