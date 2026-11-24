# C825: bounded Speech audio finishing

Speech's CPU audio finishing no longer scales with the number of inference workers. Parallel inference remains available; completed chunks share one finishing lane per pipeline. Waiting is cancellation-aware, and the pipeline owns its lock so no global lock map accumulates. New TTS activity bookings reserve at least 1000 millicores for this lane using the existing outer creative lease; inference workers retain their separate claims.

The gateway caps native library pools before importing audio libraries. During audio post-processing only, Linux narrows the calling thread to one selected CPU and restores its previous affinity afterward, including on failure. The gateway/control threads and worker-launch paths retain the full parent CPU set. Shared CPU assignment/pool preparation is reused by native launch and thread scopes without changing existing launch limits.

An infrastructure/finishing error after synthesis is now reported as `postprocessing_unavailable`, without spending the model-generation retry allowance. Existing cancellation and genuine synthesis/verification retry behavior are retained.

## Verification and self-audit

- 99 distinct targeted Python cases passed; two Linux cases skipped on Windows. The initial final-source group passed 85 cases with two skips. After adding the finishing-error guard, the final dependent group passed 28 with one skip, covering the six new Windows cases, backpressure and Speech effect handling. Totals exclude repeated cases. A transitional test run exposed two AST fixture imports that needed the new exception; final fixtures are corrected and pass. Ruff passes.
- The real Linux probe observed one CPU only in the finishing thread, all twelve original CPUs still available to the gateway and a concurrently spawned tiny child, and full restoration after finishing. All probe threads joined.
- The tiny governed Linux CLI probe was repeated because the shared CPU helper changed. It still starts inside its one-core/nice-10/pool-1 envelope and releases exact children and leases. Neither probe called a model, generated audio, loaded weights or stressed the machine.
- Reviewed parallel inference versus finishing, cancelled lock waiters, finally-based affinity restoration, post-processing failures without regeneration, fresh-job CPU admission and the supervisor's pre-import environment. Existing stored receipts are not rewritten. No new duplicate job lease, policy/tool version, API contract or dependency.

## Limits and next work

This qualifies the selected post-processing path, not every CPU operation in the gateway. It does not impose a fractional CPU quota or a hard RAM ceiling. Older saved lower-CPU receipts remain unchanged; their old reservation is not retrospectively upgraded. The code runs one conservative finishing lane per job; the shared broker controls how many jobs can be admitted concurrently. This is not a measured-throughput autotuner.

No cause of the earlier desktop freeze is established. The already-running C823 source app has not loaded this change; no app build, install or activation occurred. A controlled source restart is needed before live use of C824/C825. Resource and creative work continue from the original checklist, including Orbit Radio's saved output measurement/playback and remaining scenario reconciliation.

