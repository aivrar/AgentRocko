# Strata as a normal optional AR engine

Started 2026-10-16; source qualification continued into 2026-10-17 UTC. User request: add the proven Strata engine and matching model through normal AR installation and model loading. No application/distro image was built.

Status: complete in source and qualified through AR's normal source-UI component, model-load, request and release flows. The corrected package installed, loaded, answered correctly and released cleanly. Installed/native-app startup and other hardware remain separate qualifications.

## What was added

- Optional component `inference.strata`, fleet preset `local.strata`, and a pinned offline runtime package. Installation/update uses the existing reviewed, transactional component setup flow. Strata owns its Python interpreter and exact dependencies; shared inference/creative Python packages are not replaced.
- A typed Strata model configuration: exact first and second GGUF shard bindings, optional exact MTP draft, one selected GPU, context/reasoning/speculation controls and explicit resource reservations. Raw shell flags, paths and arbitrary launch commands are not exposed.
- Normal readiness, route publication, model identity, resource admission, requests and release through AR's managed inference fleet. Health must say the model is loaded, and the reported context/model must match before the route becomes ready.
- A model recipe and three Model Library buttons pointing at the exact tested commit/file for each shard and the draft. Downloads remain separate reviewed operations; loading cannot silently download or build anything.
- An API example, `inference-strata-load-plan`, available through the existing contract/example tools. Rocko uses the same component/model service actions and existing authorization as the manual UI; this integration adds no permission grant.
- Native preparation under AR's external Linux model cache, using owned staging, per-model locks, atomic publication and file verification before reuse. Source weights remain unchanged. Runtime paths are relative to the installed component; product files contain no personal drive or trial-directory dependency.
- Early rejection of a load that can never fit the configured batch resource budget, before hashing a large model. Real contention, pressure checks and final admission still run normally.
- An actual-interpreter JSON/dependency probe at Strata installation, so a Python-version-specific dependency failure is caught before loading a huge model.

## How to use it

1. Models -> Install -> Strata: review the exact package, accept its notices and install.
2. Models -> Load -> Local Strata GSQ/RCO -> Use tested Strata model recipe.
3. Use the shard/draft buttons to find the pinned files in Model Library. Download the required pair, and the draft if MTP is enabled. Model licenses are handled separately from runtime notices. Retained qualification weights were reused here; no second 68 GB model download was made.
4. Choose affordable resources and one supported GPU; review and confirm the exact load. It becomes a normal local route usable by agents and Playground. Release it through Loaded models when finished.

The initial tested configuration is one 16,384-token sequence, 28 GiB RAM, 22 GiB GPU reservation and four logical CPUs on the RTX 3090. The final qualification uses 24 process slots. Selecting the engine/recipe preserves the user's resource values; it does not silently claim these amounts.

## Exact runtime and model

- Strata v0.1.44.1, commit `296b59d2f73c8f04a805df29c2fa97655adace78`, packaged as `0.1.44.1.ar1`. It retains the previously reviewed Linux memory-probe correction and forwards native diagnostics to AR's bounded process log.
- Native executable SHA-256: `a5df4fbfcf81fab24bd30fd2ab076059f7c8f7741e43a584a7718d817510d091`.
- Runtime lock: `config/product/component-packs/inference.strata-linux-x86_64.json`. Final package: 28 files, 527,927,211 bytes, 20 exact Python packages including the interpreter's bundled pip. Full dependency versions, sources, hashes, notices and SBOM are in that lock and its assets.
- Main model: `ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF`, commit `ed59f92082b1e93c0e96d60a8b11aab089b52f09`, both `IQ2_XS/Qwen3.8-Flash-Next-GSQ-RCO-IQ2_XS-0000{1,2}-of-00002.gguf` files, individually verified. Their combined size is 68,026,093,024 bytes.
- Optional MTP: `SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF`, commit `eec4e10a2c29b440a2ae85591fa11569ce752963`, `mtp-q2_0.gguf`, 889,017,216 bytes. Only this draft comes from that repository; it does not replace the official main weights.

Both target shard identities contribute to AR's recorded target model identity. The draft is separate, so swapping it cannot disguise which target produced work.

## Qualification and corrections

The source UI ran visibly in installed Edge through AR's own governed Playwright tool, using an isolated state folder and retained model files. No real account profiles were copied. The source-only startup fixture checks the installed shared dependencies but deliberately avoids claiming installed-image startup qualification.

The first managed load reached READY, reported the correct 16K context and prepared about 2.37 GB of reusable derived files. Its first JSON request failed before generation: the cross-target wheel selection had omitted `typing-extensions`, required by `referencing` under the package's Python 3.12. The exact missing wheel was added to the lock, all target-version dependency markers were checked, and an actual-owned-ABI import/schema probe was added to installation. Normal UI repair then committed successfully. The runtime was not manually patched.

Earlier setup refusals are retained honestly: one install lacked temporary disk headroom while a duplicate packaging stage existed; another detected an omitted bundled-pip metadata entry; a 32 GiB model request could not fit AR's batch budget after its interactive/recovery reserves. All stopped without publishing a usable route. The package/closure corrections and affordable 28 GiB profile address these; the new early budget check avoids repeating an expensive model hash for an impossible request.

Final corrected-package completion:

- Normal UI component repair committed with canonical lock fingerprint `d68b80f6a1432d447b096a9ca66b59bbdfeebd0daeb6f5a09b58710a2e1e59dd`. The pretty-printed lock file's SHA-256 is `c150d4799155ef25df4ef8438ea731c73b7860db2d8bb4efd1d4480a7593f822`; these are deliberately different encodings of the same lock.
- All three pinned Model Library navigation buttons were exercised without starting duplicate model downloads.
- The exact reviewed load created `local.strata-final`, capacity one, reported context 16,384, and reused the verified prepared cache. The load service completed in 155.37 seconds, including 153.68 seconds from route-record creation to READY.
- Fresh Playground request `playground-5e240b58-3910-4d21-a82c-4606ebe3482d` returned `{"sum":42,"reversed":"tibro"}` with finish reason `stop`, 119 prompt tokens and 16 completion tokens, in 3,504 ms. Replayed: no. The saved response digest is `43d05d873929f8c6e5bc8d591a6086b740305bf042745d30fb8a9d2ce54fd622`. This short request is a pipeline check, not a throughput benchmark.
- Loaded models showed one ready route, correct context and zero active requests before release. Normal reviewed release stopped it without a failure. The final saved fleet records have both qualification instances stopped.
- `qualification-result.json` recomputes the answer, load time, actual installed lock, prepared-cache reuse and cleanup from the saved database, UI snapshot and logs. It re-hashes all 33 files in the final state snapshot. The SQLite copies were made with the backup API and examined read-only.

The operator explicitly selected resources and drove these UI steps. This proves the manual integration path and existing service mechanics; it does not claim that Rocko independently chose or installed this setup in a new autonomous run. A few automation actions initially arrived before a tab finished rendering and were refused with no effect; the observed ready controls were then used. The UI server caches static assets at startup, so the final navigation change was checked after a clean source-app restart.

## Verification

Focused test logs overlap and must not be added together:

- `final-python-tests.txt`: 131 passed, 1 skipped across contracts, resolution, fleet and isolated runtimes, before the later budget/probe additions.
- `budget-preflight-tests.txt`: 37 passed on the budget guard and related fleet/Strata behavior; `existing-preflight-tests.txt`: 8 existing pressure/preflight cases passed.
- `final-installer-tests.txt`: 25 passed after the installation probe change.
- `final-ui-tests.txt`: 91 passed. Later library/profile/navigation changes have separate final checks; `pinned-recipe-ui-tests.txt`: 16 passed.
- API/catalog checks passed; `final-profile-api-tests.txt`: 3 final profile/contract cases passed. Published API files were regenerated in the real contract directory so the existing public schemas remain represented.
- `target-dependency-audit.json`: 20 pinned packages, 13 applicable dependency edges, no missing or incompatible dependencies for Linux CPython 3.12.
- `final-linux-tests.txt`: 21 passed on the final preparation and Strata tests. Existing pure Python test tooling was reused; nothing was installed or downloaded for this run.
- `source-diff-audit.json`: zero unchanged-line ending changes and no unrelated semantic change in the three edited configuration catalogs.
- `package-final-proof.json`: bundled payload hashes and sizes match; the packaged launcher is byte-identical to its source; native executable identity matches the relinked qualification binary.

## Limits and costs

This initial package requires Linux x86_64 with AVX2, one NVIDIA sm86 GPU and driver 580 or newer. One 16K sequence on this 3090 is qualified; other hardware, models, larger contexts and multi-sequence/multi-GPU use are not claimed tested. XeStrata is not included in this change.

Disk-backed experts need suitable storage. The live qualification used the existing private Linux SSD volume. Product code follows AR's model/cache roots and does not require C: or a particular host drive. USB HDDs can work very poorly for this workload. Neither moving the app nor selecting Strata makes a slow drive faster.

Full first-use verification of the retained 68 GB shard pair took approximately 328-423 seconds in these runs. The existing process/stat-keyed verification cache remains in place; integrity was not weakened to reduce test time. Preparation/native cold start adds time; the first managed load took about 202 seconds after its review. Once prepared, the derived files are verified and reused.

The earlier performance/quality comparison remains in `2026-10-16-STRATA-VS-QWEN27B-COMPARISON.md`. Those measurements used a different resource profile and are not re-labelled as results for this managed configuration. This task qualifies integration, not a new benchmark.

Cleanup passed: source UI shut down through its UI, both browser sessions closed cleanly, both model routes stopped, all 46 resource leases released and all 18 bound process records stopped. No owned native executable remains. Ports 10240, 18500 and 18501 are closed. The private qualification volume was detached after checking its filesystem UUID; both it and the main model VHD permit exclusive host opens. The 3090 returned to 6 MiB/0% utilization; the 3060 was not selected or unloaded. There was no global WSL shutdown and no installed-app activation.

Superseded private derived caches and duplicate packaging/build objects were retired after checking ownership/live references. All model weights, the prior UI-downloaded draft, source/toolchain, locked product payload and current managed prepared cache were retained.

## Evidence

`artifacts/maintenance/strata-managed-integration-20261016/` contains saved originals, construction scripts, exact package locks, test logs, dependency/audit proofs, UI action journals, screenshots, live-state snapshots and final closure/manifest. The authoritative final state snapshot is `final-state-1792200455619471460/`; the earlier partial snapshot is retained as history. `qualification-model-import.json` identifies retained-file hardlinks and does not present them as new download receipts. The plan is `2026-10-16-STRATA-MANAGED-INTEGRATION-PLAN.md`.
