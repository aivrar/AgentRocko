# Surviving worker accounting: C603

A temporary HTTP health failure no longer abandons a surviving private worker's listener and resource heartbeat. Every renewal requires the original generation, unique registered PID/start token and a matching live OS process. Unhealthy workers become degraded and stay unavailable to new jobs while physical accounting continues. Once the same process is healthy and resource renewal succeeds, it returns to ready. Dead, missing or reused processes cannot renew. Shutdown and terminal/generation exits remain bounded.

Startup reconciliation no longer saves process_live before mark_ready rejects an expired listener. Worker and listener readiness commit together; a rejected restore leaves quarantine intact. This is not a live-inspection API, and no startup authorities should be instantiated against a running application for inspection. C602 records why that operator mistake stopped the original Wan worker. This fix neither renews expired generations nor bypasses quarantine.

Final18 focused lifecycle cases pass (four new behavior cases plus14 existing), with Ruff clean. The new cases cover degraded retention and recovery, actually dead/reused OS identity, and an expired-listener restore's atomic refusal. Red logs are retained; an initial monkeypatch setup error was corrected before the genuine reused-process red reproduction. No models, GPUs or installed app were used by these checks. Unchanged source-line bytes are exact. Source restart/live Linux qualification is still pending.

No build, package, install, activation, dependency, API/tool catalog or routing change. This does not itself import native outputs or deliver chat notifications. CR01â€“CR10 remain in progress.

Evidence: artifacts/maintenance/creative-worker-health-retention-20261006/manifest.json.
