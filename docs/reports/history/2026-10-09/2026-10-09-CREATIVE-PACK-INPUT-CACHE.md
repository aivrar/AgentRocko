# Earlier completed-input cache release: C853

During the original AnyGPT install the source app was copying the verified CAS blob to its separate shared projection. A read-only fd observation showed the copy at 12,067,012,608 of 27,658,978,106 bytes. At another bounded sample Linux reported roughly48.6GiB file cache and less than1GiB anonymous memory, while Windows available memory was about7GiB. This is evidence of substantial cache residency during installation, not proof of what caused an earlier freeze or a memory peak measurement.

The driver previously advised away the finished download only after the subsequent projection copy. It now issues the existing optional per-file hint immediately after import has finished, before beginning that next copy. The active CAS input is still retained until its own copy finishes; final projections are released only after full transaction verification/cleanup. Failed imports also retire their finished input read. No file is removed; all hashes, full-tree verification, fsync, rollback, references and publication boundaries remain unchanged. The hint is advisory and may be unsupported or reclaim nothing.

15 focused cache lifecycle/integrity tests pass; two unchanged POSIX mode/link cases skip on Windows. The new before-next-copy case failed against the old source and passes now; failed import remains explicit and starts no copy. Ruff and unchanged line-byte checks pass. The unchanged fadvise helper already has the saved C83416MiB real Linux residency/content proof; it was not rerun or presented as a new whole-model benchmark.

This source edit does not alter the already-running AnyGPT installer. Any operator cache assistance will be recorded separately, never counted as an autonomous pass. The full creative operation continues; no application build, activation or repeated model run.

Evidence: artifacts/maintenance/creative-pack-input-cache-20261009/manifest.json.

