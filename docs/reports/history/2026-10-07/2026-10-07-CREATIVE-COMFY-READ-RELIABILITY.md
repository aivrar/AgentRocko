# Creative runtime read reliability: C663

C662 exposed a SQLite error killing the TTS heartbeat and an unknown Comfy wait failure. Connection setup now closes its actual handle even if a setup PRAGMA fails. Heartbeats contain SQLite failures inside their existing bounded cadence, including failed degradation writes. They do not renew an unverified process, free resources, report readiness, change ownership, retry generation or enlarge any timeout. Established synchronous=FULL, DELETE journaling, busy timeout and all durability settings are unchanged.

The self-audit removed an initially proposed redundant-PRAGMA optimization: the reserved-writer test also passed on old code, so it did not prove that optimization would cure the live lock. Six old-source regressions fail for the actual close/heartbeat/private-diagnostic defects. A real Linux SQLite probe confirms the early-error handle leak before and closure after. This does not prove contention is eliminated or identify C662's separate wait error.

Unmapped Comfy workflow failures now log only an allowlisted host cause, SHA256 request correlation, bounded dispatch elapsed time, bounded wait-step name and whether the deadline had expired at translation. Raw messages/paths/tracebacks/provider text and arbitrary class names are never logged. Unknown causes remain unknown; diagnostic failure cannot mask the public failure. Public error codes/messages/serialized responses and tool/API definitions are unchanged. Deadline observation is not a causal or overrun claim; dispatch timing starts inside the handler, not at the prepared event. Other service catch-alls remain outside this scoped repair.

The manual Comfy panel now updates the matching saved-run row from the actual returned durable operation, clears stale queue data and terminal selection, and leaves other rows/cursors intact. An upstream completed observation still leaves the row active until outputs are collected; it cannot invent a saved product. Four new mounted-workspace cases cover completed/failed/cancelled and uncollected upstream completion.

Final bytes have 35 distinct passing Python cases and 26 passing UI cases. The final worker-only 23-case run follows the self-audit narrowing; the unchanged Comfy 12 cases remain valid from the earlier combined run. Linux SQLite before/after controls are separate. Ruff has only the preexisting E731 in Comfy; worker/new tests are clean. Unchanged source line bytes and receipt predecessors are exact. No model rerun, live state inspection, app launch, build, install, activation or download in this receipt. The C662 stale-row screenshot is the live before evidence; the repaired row is qualified by the mounted UI, not a new installed browser run.

CL14 gains scoped host diagnosis, not retrospective knowledge of the failed waits. C660 cause-race/throttle and adjacent workflow-delivery follow-ups are next; broader creative/ASR/aspect/learned reuse remain open. CR01–CR10 remain in progress.

Evidence: artifacts/maintenance/creative-comfy-runtime-read-reliability-20261007/manifest.json.

