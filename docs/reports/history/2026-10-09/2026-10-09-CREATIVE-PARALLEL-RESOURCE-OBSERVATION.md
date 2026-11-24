# C867: collect independent admission counters concurrently

One captured refusal had valid Windows/WSL counters (2.527 seconds) followed by a valid GPU counter (1.118 seconds). Sequential collection made the first observation older than AR's existing three-second freshness limit. New GPU allocation checks now run the fixed GPU query concurrently with the host query. The earliest start is retained; the same freshness, CPU, RAM, reservation and GPU margins remain. One serialized sampler still owns both queries, and every return joins the bounded counter worker. Resident model effects do not query/reserve their VRAM again. No healthy observation is cached.

46 targeted admission and Omni wait tests passed on final code, including event-barrier overlap, stale GPU rejection, failed-query cleanup, and the existing pressure/capacity cases. Ruff passed. The first live final-source observation overlapped the commands, but Windows CIM itself timed out; AR refused correctly. This separate intermittent Windows failure is not claimed fixed. The change removes avoidable serial delay, not the possibility of missing counters or real resource pressure.

No model, build, activation or resource-limit relaxation is part of this change. Actual model peak RAM and sustained UI responsiveness remain separate qualifications.

