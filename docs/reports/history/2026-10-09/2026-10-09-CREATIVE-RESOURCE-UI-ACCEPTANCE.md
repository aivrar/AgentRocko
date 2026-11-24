# C817: working private host counters and live Speech resource lifecycle

Speech could not make its Windows resource check after its own portable environment removed Windows executables from PATH. C815/C816 refused before launching; a bounded wait alone could not fix this persistent failure. The before reproduction uses the real config.app_environment boundary. New code preserves only the absolute powershell.exe counter executable before PATH restriction; the child inherits it too. Counter arguments/time/output limits, unknown refusal, CPU/RAM/VRAM margins, cancellation, ownership, and concurrency reservations are unchanged. Invalid explicit paths refuse rather than silently falling back. No broad Windows PATH is restored.

Also fixes shadow CL83: failed exact worker cleanup no longer skips the signal handler's discovery/orphan finalization. Failures are logged, uncertain ownership is retained and the handler exits nonzero. Healthy exit remains zero. Worker-Unload documentation now describes retained capacity until health-driven retirement. Actual Uvicorn error-path signal delivery is not newly qualified by the isolated handler tests.

Final tests:45 focused cases pass in8.46s (private environment, malformed observer path, signal error/healthy tails, existing pressure/concurrency/cancellation/cleanup boundaries). Ruff passes. No other suites repeated. All unchanged source line bytes preserved. No tool/routing/API catalog, dependencies, policy, configuration schema or build changes.

Live source acceptance, one visible Edge through AR BrowserControlRuntime:
- C816 stopped through UI; exact namespace owners/listeners absent before C817 restart.
- First standalone corrected counter call returned an unexplained failure; captured follow-ups succeeded. We do not claim that transient source is diagnosed. Final private-environment observation checked Windows+WSL in1.38s, with Windows16% CPU and39.1GiB usable RAM after margin. These are observations, not perpetual guarantees.
- UI loaded CPU Whisper. Linux worker4002 had nice10, affinity CPU1, OMP/MKL/OpenBLAS1. Its interpreter booked1CPU/1GiB. The ASR lazy model added a separate2GiB reservation; the load phase settled. Observed RSS about1.0GiB is not used to release the conservative peak booking.
- UI transcribed only the existing normalized MiniCPM artifact81cf6b58... (original generation unchanged). Result: no speech detected. Normalization does not qualify this voice result; independent listening remains unavailable.
- UI model Unload completed. Final read-only broker/process snapshot has zero active/cleanup-required claims, no process/activity bindings, no cold-load phase, no scoped Speech workers. No global WSL stop or unrelated process action.
- Screenshot inspected: readable responsive form, bounded working state; no new UI production edits. Operator helper initially omitted required unload confirmation and could not click disabled Review; no effect occurred. After entering the displayed exact confirmation, normal Review/Unload completed.

This closes the immediate live Speech environment/lifecycle acceptance, not every resource issue. Original reported CPU freeze remains unattributed. Resource estimates are conservative, not hard RAM/VRAM ceilings; Windows native limits, all simultaneous heavyweight combinations and legacy orphan reparenting remain unqualified. Idle loaded caches retain booked peak capacity until verified retirement. No deliberate host saturation was performed.

Shadow071229 and both linked reports fully read, original mail archived byte-exact; CL82 already coveredC815; CL83 fixed here; optional P4 proposals and CL86 actual legacy-chain qualification remain recorded. No copied credential material. Evidence is scoped to new work; earlier sealed packets unchanged. Resume LastBeacon captions/30fps repair, then remaining creative checklist. No build/install/activation.

Evidence: artifacts/maintenance/creative-resource-ui-acceptance-20261009/manifest.json

