# Backend import diagnosis: C883

**The authorized retry reached a concrete incompatibility.** GPTQModel 4.2.5 imports `no_init_weights` from `transformers.modeling_utils`; AR's installed Transformers 5.15.1 does not expose that name there. The final diagnostic exited with ImportError, not a timeout. The C882 package-declaration match remains true, but this candidate is not drop-in compatible with the current runtime.

## Why the earlier checks timed out

The first instrumented check had a 75-second cutoff. Torch alone took 67.473 seconds to import, with sampled stacks in its native extension loader and Python module reads. Torch's explicit numerical-thread setup then returned in about 0.010 seconds. That left little time for GPTQModel; the earlier C882 marker was too coarse to distinguish thread setup from the candidate import, which this check now separates.

One follow-up used the measured startup information and a 300-second outer bound. It completed in 276.921 seconds including setup/cleanup, exiting 1 with the missing-name ImportError. Torch import took 36.884 seconds in this run. At 45, 90 and 135 seconds, stack samples showed Transformers' module-level `importlib.metadata.packages_distributions()` scanning distribution records and checking file existence. Later samples moved to safetensors and SciPy native imports. These changing stacks demonstrate progress, not a confirmed deadlock. They do not provide an exact per-function timing breakdown or establish the storage/hardware cause of every delay.

A separate metadata-only inventory found 159 installed distributions without a nonempty top_level.txt and 49,627 lines across their RECORD/SOURCES metadata. It completed in 0.271 seconds because it only read/counts records; it did not call distribution.files or check each path. That explains why a broad package-mapping scan is a useful startup optimization target, but it is not an exact count of this probe's filesystem calls or a measured speedup.

## Scope and result

- Inputs were the same sealed C882 candidate source and six helper archives. No new package/model download, pip install, dependency change, application build, activation, app launch or model load occurred.
- Probe children used disposable Linux copies/home/cache folders, disabled CUDA/HIP visibility, two-CPU affinity and bounded numerical threads. The timed-out trace child was killed in its own process group and waited for; the final child exited with the real exception. Both temporary folders were removed. The final process inventory showed no Python process remaining.
- No GPTQ kernel, Optimum import or full Qwen model was qualified. The final failure happened before the Optimum stage. Increasing a timer again will not fix the missing interface.
- No production/test source changed, and no successful old suites were rerun. Six active optional mode gates remain; Moshi remains user-deferred. Existing content, products, resource admission and historical qualifications are unchanged.
- A separate production environment still has not been established as necessary. Any compatibility adaptation of the older backend must first identify the supported current initialization interface and verify its semantics; changing a minimum version or hiding this exception is insufficient. The already-installed bitsandbytes/NF4 path remains a distinct, not-yet-full-model-qualified alternative.

## Handoff

The next useful work is a focused compatibility decision using this exact import failure, together with a narrow investigation of the repeated metadata scan. Do not repeat blind imports or downgrade AR's shared audio/CUDA stack. Preserve C882 as the historical declaration-only candidate result.

Evidence: `artifacts/maintenance/creative-backend-import-trace-20261010/manifest.json`. `trace-result.json` includes the first two stack samples and precise stage markers. `complete-result.json`, `complete-stdout.txt` and `complete-stderr.txt` contain the completed failure and periodic traces. `metadata-inventory.json` contains the bounded metadata census. The exact 75-second probe source is retained separately.

The full C882 shadow audit and letter 010530 were read and the letter archived byte-for-byte; see auditor/read-archive.json. Its declared-fit-versus-runtime distinction is retained. This receipt supplies the previously missing blocked-stack and eventual-error evidence.
