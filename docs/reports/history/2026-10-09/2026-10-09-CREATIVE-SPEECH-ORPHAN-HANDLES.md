# C814: legacy Speech orphan handles

Legacy orphan cleanup now signals one verified process through pidfd, never a numeric PID/group. The open handle is checked against the recorded birth around the exact ownership predicate. Unsupported handles, changed identity or unavailable metadata retain ownership.

The predicate requires init parentage, the exact Speech worker script and this gateway's run/state directory. No command-name fallback and no live gateway's child are eligible. Metadata reads, scan count and scan time are bounded. Two short passes allow a stopped legacy parent's children to become eligible; this is not an unlimited reap loop. New managed workers carrying the parent-lifetime guard are excluded: their own watcher terminates the entire original session, and the legacy scan must not kill that watcher first.

Verification: first 24 focused cases passed; after the managed-watcher exclusion and second bounded pass, 15 final affected cases passed. These selections overlap. Tiny real Linux pidfd test refused a foreign predicate and stopped only the exact approved child; no model/GPU/native workload. Final Ruff and unchanged line-byte checks pass. The first edit script stopped at a Windows text-decoding mismatch; no runtime call was involved and the continuation used explicit UTF-8.

No installed app, build, model or published catalog change. App still serves C809. Unknown or escaped legacy descendants remain conservatively unresolved; current managed workers have C813 lifetime cleanup and group ownership. This is not hard whole-machine CPU/RAM enforcement. Next is coordinated schema4 writer shutdown and source restart followed by visible resource/UI acceptance.

