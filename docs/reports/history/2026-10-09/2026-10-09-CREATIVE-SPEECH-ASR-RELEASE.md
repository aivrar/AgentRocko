# C815: final ASR reservation release preserves wait ownership

Shadow reply 070054 and its full integration report were read and the mail archived unchanged. C811 and the retained-child mechanism were accepted in that source audit; the auditor correctly found one integration omission: WorkerRegistry.release_exact_reservation still used Popen.poll.

The registry now uses the same non-reaping exit observer, preserving every exact worker, request, PID and birth check under its lock. A worker that dies between the gateway ASR check and reservation release stays waitable for canonical group cleanup. A focused end-to-end ASR-release/registry/manager fixture proves the original group remains signalable; a surviving group retains its reservation, port, log and registry entry until verified cleanup.

Final tests: 12 passed (new death-race cases plus complete ASR gateway test file), Ruff clean. An explicit caller search across manager, registry and gateway found no remaining Speech-worker polls; remaining gateway poll/wait uses are separate installer subprocesses. The two manager waits occur only in terminal cleanup. Existing C812 tiny real Linux wait/signal proof remains applicable; it was not rerun for this one call-site change.

C814 source app was started after coordinated old-writer shutdown and shows ready UI; it has no loaded creative worker. C815 needs a short source restart before the first live Speech request. No build/install/activation or model call. Original freeze remains unattributed; no absolute hardware guarantee.

