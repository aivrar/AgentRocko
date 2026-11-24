# A02 Components, optional installs, runtimes and the model hub

## In one paragraph

This area is how Agent Rocko (AR) finds, downloads, installs, verifies, updates and removes its optional parts without rebuilding the Linux image. The parts are listed in one catalog (`config/product/optional-components.json`: 87 components and 14 shared Python dependency groups). A component is one of: a model or content pack (voices, creative engines, source packs), a native engine build (llama.cpp family, NInfer and similar), an isolated Python engine (vLLM, SGLang, ExLlamaV3, HyperQwen, Strata, ComfyUI with its own CPython), or a built-in. Every install is reviewed first (a plan with a digest, sizes and licences), then confirmed, then run as a transaction with a journal, so a crash can be recovered or rolled back. The area also holds the Model Hub (search Hugging Face, download model files into the one shared model folder), the "latest upstream" path that prepares a newer engine release in staging and switches to it only when it is verified and idle, and the app's own Python environment builder (built beside the running one, used after a restart). All of it runs inside the Linux distro, mostly in the main server process, with separate child processes for downloads, builds and assembly.

## How it works

Three paths matter most. All three start at the application services in `src/agent_rocko/component_application_services.py`, which `src/agent_rocko/cli.py` composes at server start.

**Path 1: a general pack (model or content pack, or an isolated Python engine) from the catalog.**
1. The catalog is loaded and validated by `load_optional_component_catalog` (`src/agent_rocko/optional_components.py:436`, validation at `:259`). Installed state is kept by `OptionalComponentStateAuthority` (`optional_components.py:584`) in `<state>/components/installed-state.json`, written atomically with a revision check (`apply_install_transaction`, `:1226`).
2. The page or an agent calls `components.manage` with action `pack_review` (`component_application_services.py:2144`). `OptionalComponentPlanner.plan` (`optional_components.py:1917`) resolves dependencies, conflicts, shared groups and cost, and returns a plan with a `plan_digest` (`:2099-2106`). `QualifiedComponentPackManager.review` (`src/agent_rocko/component_packs.py:2259`) adds the exact file list from the pack lock, the licences to accept and a storage estimate, and seals it with `review_sha256`.
3. Action `pack_acquire` (`component_application_services.py:2205`) calls `QualifiedComponentPackManager.acquire` (`component_packs.py:2507`), which hands the reviewed locks to `QualifiedComponentPackAcquirer.acquire` (`src/agent_rocko/component_pack_acquisition.py:1322`). It downloads each missing blob over HTTPS only, under one resource-broker lease, into `<cache>/component-packs/sha256/<aa>/<sha256>`, checking size and SHA-256. Files marked `ar-bundled://product/...` are not downloaded; they are found in the image or in the payload home (`QualifiedPackCacheProvider.resolve`, `component_packs.py:993`).
4. Action `pack_install` (`component_application_services.py:2305`) calls `QualifiedComponentPackManager.install` (`component_packs.py:2639`). It re-checks the review, then runs `ComponentTransactionExecutor.execute` (`src/agent_rocko/component_transaction.py:1038`). The executor re-plans and refuses if the digest changed, writes a journal, then drives each step through an install driver: prepare, verify, commit, verify again, then one atomic state write, then cleanup. On any failure it rolls back (`:1186-1196`).
5. For a content pack the driver is `SharedBlobPackInstallDriver` (`component_packs.py:1068`): `prepare` (`:1650`) copies each blob into a content-addressed store (CAS), builds read-only hard-linked views in a stage folder and writes `pack-manifest.json`; `commit` (`:1802`) renames the stage into `components/<id>`. For an isolated Python engine the driver is `python_pack_driver` (`src/agent_rocko/isolated_python_runtime.py:485`): after the rename it runs `ResourceGovernedPythonAssembler.assemble` (`:414`), which starts `src/agent_rocko/isolated_python_runtime_worker.py` to unpack the locked CPython and wheels and run an offline `uv pip sync`.
6. After a successful install, if the app's Python lock is present, `Activation.run` (`src/agent_rocko/python_environment_use.py:574`) builds and selects the app's own Python environment for the installed groups (`component_packs.py:2709-2720`).
7. A background version of steps 3 and 5 exists: `ComponentSetupJobs.submit` (`src/agent_rocko/component_setup_jobs.py:194`) starts a thread that runs acquire then install, so chat can continue (`_run`, `:257`). One setup at a time; one-hour deadline.

**Path 2: a native engine build.**
1. `native_review` (`component_application_services.py:2423`). With `release_target` "bundled" it returns `NativeComponentProductService.plan` (`src/agent_rocko/native_component_product.py:299`). With "latest" it calls `OptionalNativeReleases.review` (`src/agent_rocko/optional_native_releases.py:72`): `OptionalComponentReleaseResolver.resolve` (`src/agent_rocko/upstream_component_releases.py:158`) reads GitHub, PyPI or npm metadata once and freezes one exact release; a preparer (`native_release_preparation.py:456` and the engine-specific `*_release_preparation.py` files) turns it into a reviewable recipe. The result is saved so a retry never follows "latest" again.
2. `native_install` (`component_application_services.py:2462`). Bundled: `NativeComponentProductService.install` (`native_component_product.py:349`) takes a resource lease, builds `QualifiedNativeArtifactAcquirer` (`src/agent_rocko/native_artifact_acquisition.py`, `acquire` at `:496`) and `QualifiedNativeComponentInstaller.install` (`src/agent_rocko/native_component_installation.py:225`), which runs the transaction with `QualifiedNativeArchiveInstallDriver` (`src/agent_rocko/qualified_native_component.py:562`). That driver extracts only the files named in the lock, runs the engine's own `--version` probe before and after commit, and records an immutable "installed authority" file (`src/agent_rocko/native_installed_authority.py:67`).
3. Latest (review `schema_version` 3): `handle_runtime_update(... "runtime_native_install")` (`component_application_services.py:2508`, defined outside this area) queues a job. `NativeRuntimeUpdate.__call__` (`src/agent_rocko/native_runtime_update.py:64`) takes a batch lease, sizes it (compile jobs from the budget, `:17`) and starts `python -I -B -m agent_rocko.native_runtime_update_worker` (`:42`). The worker (`src/agent_rocko/native_runtime_update_worker.py:46`) calls `install_current_native` (`src/agent_rocko/optional_native_installation.py:102`) or, for Python engines, `install_current_python` (`src/agent_rocko/optional_python_installation.py:39`). Both prepare in a staging folder, save the result as a "release scope" (`OptionalReleaseScopes.prepare`, `src/agent_rocko/optional_release_scopes.py:137`), install it into that scope's own runtime folder with its own state file, and finally call `activate` (`:436`) which switches the selection only if no model route is using the old copy. If the engine is busy the result is "deferred".
4. Release: `native_release` (`component_application_services.py:2532`) uses `NativeComponentReleaser` (`src/agent_rocko/native_component_release.py:503`). Removal is blocked while a model route holds a use claim (`native_component_mutation_guard`, `src/agent_rocko/native_component_usage.py:280`).

**Path 3: a model from the Model Hub.**
1. `models.hub.read` actions `search`, `info`, `model_card`, `download_review` (`src/agent_rocko/model_hub_application_services.py:63-160`) call Hugging Face directly (`search_models`, `model_info` in `src/agent_rocko/model_hub.py:192,252`).
2. `ModelHubDownloadManager.review` (`model_hub.py:431`) pins one 40-character commit and makes a plan with a `plan_sha256` that lives in memory for 30 minutes (`PLAN_TTL_SECONDS`, `:54`). `models.hub.manage` action `download` (`model_hub_application_services.py:189`) calls `start` (`model_hub.py:597`), which queues one entry per file for a small worker-thread pool.
3. Each file runs in its own child process, `python -m agent_rocko.model_hub_download_worker` (`model_hub.py:737-741`, worker `download` at `src/agent_rocko/model_hub_download_worker.py:289`). It tries the Xet transport first (`src/agent_rocko/model_hub_xet.py:29`), else resumable HTTPS with a public-address check, writes `<file>.part`, verifies SHA-256 against the reviewed Hugging Face digest, renames atomically, and the manager writes a `<file>.agent-rocko-model.json` receipt (`model_hub.py:898`).
4. The local model fleet later reads the file back through `resolve_downloaded_file` (`model_hub.py:1066`). Downloading never loads a model or installs an engine (`automatic_load: False`, `automatic_engine_install: False`).

## Where to start reading

1. `src/agent_rocko/component_application_services.py:848` `build_component_application_service_bindings`: the one door the page, agents and the CLI use (`components.read`, `components.manage`, `models.fleet`, bound at `:2604-2611`). Read `manage_handle` (`:2110`) first.
2. `src/agent_rocko/optional_components.py:584` `OptionalComponentStateAuthority` and `:1841` `OptionalComponentPlanner`: what "installed" means and how a plan is made.
3. `src/agent_rocko/component_transaction.py:721` `ComponentTransactionExecutor` (and `ComponentInstallDriver` at `:117`): the install, rollback and recovery engine every install kind goes through.
4. `src/agent_rocko/component_packs.py:2001` `QualifiedComponentPackManager`: review, acquire, install, verify, disable, release for packs.
5. `src/agent_rocko/native_component_product.py:152` `NativeComponentProductService`: the bundled native engine path, with its resource-lease wiring.
6. `src/agent_rocko/optional_release_scopes.py:119` `OptionalReleaseScopes` plus `optional_native_releases.py:31`: how a "latest upstream" release is kept beside the base one and selected.
7. `src/agent_rocko/model_hub.py:337` `ModelHubDownloadManager`: the model download queue.
8. `src/agent_rocko/cli.py:1917-2023` (and `_build_component_pack_service` at `:327`): where all of the above are built and wired at server start.

## Every file

All paths are under `src/agent_rocko/`. Line counts are from the skeleton.

### Catalog, state, transactions, services

| File | Lines | What it does |
|---|---|---|
| `optional_components.py` | 2146 | Loads and validates the optional-component catalog; owns the durable installed-state file (CAS by revision, atomic write, process lock); makes no-side-effect install plans with a digest; handles catalog transitions after a source update and the startup projection of image-contained components. Not an installer. |
| `component_transaction.py` | 1217 | The transaction executor: re-plans, writes a journal, runs a driver per step (prepare, verify, commit, verify, state commit, cleanup), rolls back on failure, recovers unfinished transactions. Also `ManagedTreeInstallDriver` (copy a reviewed tree into place with a backup), the execution lock and the safe folder removal helper. |
| `component_application_services.py` | 2633 | The service layer: `components.read`, `components.manage` (plans, pack and native review/acquire/install/verify/disable/release, background setup, runtime updates) and `models.fleet` (presets, load, routes, teams; also forwards endpoint, CLI-login, LM Studio and on-demand actions). Validates input and maps errors. Also builds the first-run and installability projections. |
| `component_setup_jobs.py` | 344 | Background "download then install" job for one reviewed pack bundle: one at a time, durable record in a job store, cancel and shutdown aware, never replayed after a crash, can notify the chat that started it. |

### General packs (models, content, isolated Python engines)

| File | Lines | What it does |
|---|---|---|
| `component_packs.py` | 3147 | Pack lock validation and loading; `QualifiedPackCacheProvider` (find a blob in the image, payload home or download cache); `SharedBlobPackInstallDriver` (CAS import, hard-linked views, manifest, tree fingerprint); `QualifiedComponentPackManager` (review, acquire, install, recover, verify, enable/disable, quarantined release, local-file import). |
| `component_pack_acquisition.py` | 1978 | Fills the download cache for a reviewed bundle: HTTPS-only downloader with a redirect host allowlist, one resource-broker lease per bundle, size and SHA-256 checks, partial-file sweep, progress counters, import of an uploaded file. Does not install or run anything. |
| `isolated_python_runtime.py` | 586 | Assembly and verification of an isolated engine runtime: spec validation, safe archive extraction, tree manifest and proof, the resource-governed assembler that starts the worker, and the pack driver that assembles after commit. |
| `isolated_python_runtime_worker.py` | 178 | The child process: checks every locked input, unpacks CPython, support archive and installer, runs an offline hash-checked `uv pip sync`, probes imports, writes console wrappers and a manifest. |
| `optional_pack_releases.py` | 101 | Builds a pack manager for one "release scope" (own state file, own runtime folder, shared CAS) and an assembler that reuses the updater's process group. |
| `optional_pack_reviews.py` | 82 | Saves and checks the licence review of a prepared isolated Python closure in the job store. |

### Native engine builds (bundled)

| File | Lines | What it does |
|---|---|---|
| `qualified_native_component.py` | 897 | The native lock format and checks; resolves a lock from the catalog source path; `QualifiedNativeArchiveInstallDriver` extracts only declared files from a tar.gz or gzip, verifies the tree and runs the engine probe. No downloader and no shell. |
| `native_artifact_acquisition.py` | 788 | Gets the one reviewed archive into `<cache>/artifacts/sha256/<sha>/<file>`: cache hit, bundled copy, payload home, or bounded HTTPS with a redirect allowlist, under a resource lease. |
| `native_component_installation.py` | 334 | Joins acquisition and the transaction for one native component, and returns an install receipt. Refuses a stale or edited plan. |
| `native_component_product.py` | 622 | Composes the above for the installed product: lock lookup, resource profiles (`component_download`, `component_probe`, `component_release`), approved download hosts (GitHub, x.ai), review bundle validation, install and release entry points. Refuses outside Linux. |
| `native_component_release.py` | 898 | Journaled removal of one native component: plan with reclaimable bytes, move the tree and extracted source to a backup, commit state "absent", then delete; recovers after a crash. |
| `native_component_usage.py` | 298 | Durable "this engine is in use" claim files, and the guard that blocks update or removal while a claim or unfinished maintenance exists. |
| `native_installed_authority.py` | 233 | Immutable per-install record (catalog entry plus lock) so later catalog changes do not change what an installed engine is; also the legacy-capture helper. |
| `native_install_limits.py` | 32 | Time ceilings for preparation and install (1800 s, 7200 s, 10800 s by recipe). |

### "Latest upstream" preparation and installation

| File | Lines | What it does |
|---|---|---|
| `upstream_component_releases.py` | 336 | Resolves one component to one exact upstream release (GitHub, PyPI or npm), saves it so the choice is frozen per operation, validates saved resolutions. |
| `optional_native_releases.py` | 286 | Saved, owner-bound current-source reviews; bundles them for install; links a review to its prepared scope; checks the selection did not change. |
| `optional_release_scopes.py` | 461 | The release-scope store (`prepared.json`, `inputs/`, `state/`, `runtime/` per scope), the selection record per engine, verify, activate, release, and a merged read view for the page. |
| `optional_native_installation.py` | 170 | Runs inside the update worker: prepare, install and select one native release; also the parent-owned preparation runner (fixed list of allowed build and probe phases). |
| `optional_python_installation.py` | 190 | Same for an isolated Python engine: prepare wheels, licence review step, install, verify, select. |
| `optional_preparation_retention.py` | 253 | Cache cleanup: removes unreferenced prepared releases and (setting-driven) older superseded engine copies, with the same fences as install. Never an uninstall. |
| `native_runtime_update.py` | 199 | Parent side of a background native install: resource sizing, admission with retry, starts the worker in a contained process, validates its result file. |
| `native_runtime_update_worker.py` | 112 | The worker child: checks its request and lease binding, then installs. Includes a parent-owned binary probe. |
| `native_release_preparation.py` | 753 | Downloads, unpacks and (if needed) compiles a llama-family release: review, official binary preference, CMake build, library staging, probes, payload snapshot, qualified lock. |
| `python_release_preparation.py` | 561 | Resolves a hashed wheel closure with uv (no source builds), downloads the wheels, and writes a pack lock for an isolated Python runtime. |
| `native_pack_release_preparation.py` | 237 | Freezes a publisher's headless runtime (Magnitude, tqLLM) into the pack installer; owns the review for those two. |
| `ninfer_release_preparation.py` | 258 | Normalizes the published Linux NInfer release into the native installer format. |
| `beellama_release_assets.py` | 128 | Exact checks for the official BeeLlama CUDA 12.4 package (URL, driver, notices, dependencies). |
| `strata_release_preparation.py` | 307 | Chooses and checks the Strata engine and control package pair from one release. |
| `tabby_release_preparation.py` | 142 | Prepares ExLlamaV3/Tabby: its declared wheel pairing and the shared compiler support. |
| `tqllm_release_preparation.py` | 165 | Builds the reviewed tqLLM source with owned CMake and CUDA staging. |
| `hyperqwen_release_preparation.py` | 164 | HyperQwen dependencies and exact offline vLLM patches. |
| `python_engine_jit_support.py` | 94 | Reuses the qualified portable JIT compiler support for managed vLLM and SGLang. |
| `optional_native_build_tools.py` | 173 | Fixed build tools for compiling: a pinned CMake wheel and CUDA compiler wheels from PyPI, unpacked into staging; no apt, no global pip. |

### The app's own Python environment (baby step 8)

| File | Lines | What it does |
|---|---|---|
| `python_environment.py` | 762 | Builds one environment folder per selection of groups from the hashed set lock with uv hard-linking from its cache, checks it against package records, writes a receipt, selects it, collects unused ones. Standard library only. |
| `python_environment_use.py` | 1209 | Where environments live; the activation run after a group install; launch-time wrapping of the image's Python; repair once; uv acquisition (payload home, pack cache, or locked address); server start-attempt marks and the restart notice; `StartupFollow`. |
| `shared_dependency_graph.py` | 568 | Strict one-Python dependency graph: loads the graph config and requirements lock, plans groups, finds AR-built wheels (image or payload home), observes the running environment. |
| `python_set/python-set-cp314.lock.json` | 10889 | The hashed Python 3.14 package set (groups, packages, hashes, `index_url` https://pypi.org/simple). Its presence switches the environment builder on. |

### Model Hub and models

| File | Lines | What it does |
|---|---|---|
| `model_hub.py` | 1284 | Hugging Face search, repository info and model card; the download manager (reviewed plans, worker threads, child process per file, status, cancel, stale part cleanup, exact shutdown, inventory, resolve a finished file for the fleet). |
| `model_hub_application_services.py` | 237 | The `models.hub.read` and `models.hub.manage` services (search, info, review, download, cancel, token save and clear). |
| `model_hub_download_worker.py` | 439 | Child process: one public HTTPS transfer with resume, retries, byte cap, SHA-256 check and atomic publish; runs at low priority on two CPUs. |
| `model_hub_xet.py` | 147 | Optional Xet transport for a reviewed Hugging Face file; falls back to HTTPS when not applicable or packages are absent. |
| `hugging_face_access.py` | 108 | The saved Hugging Face token (kept in the credential vault under `huggingface:models`), auth headers only for huggingface.co, a redirect handler that strips them, and the "local app only" check for token changes. |
| `on_demand_models.py` | 594 | Saved, reviewed load recipes for local-engine and LM Studio models that load on first use and unload when idle. Stores recipes only; loading is done by the fleet or LM Studio owners. |

### Image and start-up boundary glue (see the hand-over note under Connections)

| File | Lines | What it does |
|---|---|---|
| `catalog_overlay.py` | 87 | Data-only checks that a catalog with added entries is the immutable image catalog plus a proven addition. The guardian embeds these exact bytes (from its docstring). |
| `engine_source_updates.py` | 134 | Data-only ownership and receipt checks for source updates that may change an image-owned engine source tree. |
| `first_use_qualification.py` | 196 | Sidecar that delivers independently qualified proof for a new component state of a freshly built image. |
| `portable_qualification_profile.py` | 218 | Isolated test profile for qualifying a core start; `reconcile_component_startup` (called at `cli.py:1922`) is the startup bridge to the image's component lifecycle. |

### Product-wide plumbing the skeleton placed in this area

| File | Lines | What it does |
|---|---|---|
| `product_artifacts.py` | 3828 | The immutable content-addressed artifact store (blobs by SHA-256, sqlite manifests, references, curation, media pages, retention). Used for generated media, direct-URL model downloads, and (as a second instance with read-only blobs) the pack CAS. |
| `product_application_services.py` | 1262 | Always-present services: `system.health`, `system.shutdown`, `operations.read`, `product.state`, `product.state.supplemental`, `artifacts.read`, `artifacts.content`, `artifacts.manage`. |
| `product_operation_contracts.py` | 1434 | Read-only projections (job, operation, event, error shapes) of the durable graph and other lifecycles, plus the directory used by many services. |
| `product_operation_identity.py` | 433 | Durable registry that keeps one public operation id unique; owns no lifecycle. |
| `product_operations.py` | 932 | Product doctor, update projection and diagnostic bundle builder. |
| `product_registry.py` | 435 | Loads and validates the product manifest `config/product/agent-rocko.json`. |
| `product_resource_policy.py` | 382 | Builds the first-start resource-broker configuration from the host (cgroup limits, GPUs), including the `component_download`, `component_probe` and `component_release` activity profiles (`:256-270`). |
| `hardware_setup.py` | 126 | One bounded `nvidia-smi` query for GPU memory; used by the observability service. |
| `javascript_runtime.py` | 60 | Verifies the pinned Node interpreter (v24.21.0) already in the image by size and SHA-256 and builds a locked-down test command. Does not install it. |
| `candidate_qualification_authority.py` | 344 | Pure state rules for self-build candidate qualification (create, evaluate, review, activate, disable, supersede, roll back). Belongs to self-build, not to installs. |
| `optional_summary_retry.py` | 53 | In-memory limit on retrying optional chat summary memory. Belongs to the harness, not to installs. |

### Vendored files

| File | Lines | What it does |
|---|---|---|
| `vendor/lmstudio-sdk-2.1.0.cjs` | 433 | Bundled LM Studio JavaScript SDK (one 519 KB minified file), run with the pinned Node by `lm_studio_js_sdk.py`. |
| `vendor/lmstudio-sdk-2.1.0.json` | 97 | Its lock: version, commit, size, SHA-256 and package list. |
| `vendor/lmstudio-sdk-2.1.0.NOTICES.txt` | 388 | Licence notices for the bundle. |

## Connections

- **Called by:**
  - `cli.py` builds and starts everything: model hub manager (`:1737`), `ProductArtifactStore` (`:1686`), component state and startup reconcile (`:1917-1928`), native service (`:1967`), update jobs (`:1974-1993`), pack service (`:1997-2003`), setup jobs and Python environment follow (`:2007-2023`), on-demand models (`:2527`), service bindings (`:2882-2908`).
  - `legacy_api.py` and `served_ui.py` import many of these modules for the HTTP and page layer (`served_ui.py:887` uses `catalog_overlay`).
    *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
  - The model fleet (`inference_model_fleet.py`, `inference_model_resolution.py`, `inference_model_worker.py`) uses `native_component_usage`, `native_installed_authority` and the Model Hub files; creative modules (`comfy_*`, `omni_*`) use `model_hub`; most creative and media modules use `product_artifacts` and `product_operation_*`.
  - `rootfs_component_lifecycle.py`, `rootfs_component_replacement.py`, `mixed_rootfs_runtime.py` and `application_source_update.py` use `optional_components`, `catalog_overlay` and `engine_source_updates`.
  - `harness_routing.py`, `lm_studio_js_sdk.py` use `javascript_runtime`; `observability.py` uses `hardware_setup`; `model_harness_runtime.py:1032` uses `optional_summary_retry`; `production_self_build.py` and `legacy_api.py` use `candidate_qualification_authority`.
    *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
- **Calls:** the resource broker and process containment (`global_resource_broker`, `global_resource_contracts`, `resource_contracts`, `resource_governed_execution`, `resource_governed_native_process`, `process_identity`, `group_launch`); `bounded_json`; `operation_debug_log` (event types `components.*`, `model.hub.*`); the durable job store (`job_document_store`, `contract_spine`); `harness_settings` and `harness_bootstrap`; the credential vault (`provider_credentials`); `payload_home` (outside this skeleton); `native_cli_updates` and `runtime_update_inventory` (where upstream sources are listed); the model fleet and LM Studio owners (for `on_demand_models`); `product_source` (finds the source root for lock files); `verification_read_cache`; `vme_media_upload` (reused for local pack file import, `component_packs.py:2158`).
- **Runs as:** inside the Linux distro. The services, state authority, pack manager, Model Hub manager (threads) and setup jobs run in the main server process. Separate child processes: the native update worker (`native_runtime_update_worker`, started under a resource lease), the Python assembly worker (`isolated_python_runtime_worker.py`, or run inside the update worker when parent-owned), one `model_hub_download_worker` per file, uv, and compilers during source builds. Native installs refuse to run outside Linux (`native_component_product.py:412,568`).
- **Hand-over to the other mappers:**
  - *Image build (`packaging/`)*: packs whose lock says `activation: immutable_rootfs_replacement` and the shared `python.*` groups are build-only here (`component_packs.py:1114-1117` refuses to install them at run time). `rootfs_component_lifecycle.py` and `rootfs_component_replacement.py` (not in this skeleton) own that side; `first_use_qualification.py`, `portable_qualification_profile.py` and `catalog_overlay.py` are the glue. I did not read `packaging/` (a search guard blocked it); where the image build places the Node interpreter at `/usr/local/lib/agent-rocko/javascript/v24.21.0` is not verified.
  - *Start and update chain*: `catalog_overlay.py` and `engine_source_updates.py` are data-only so the guardian's stopped-app updater can embed them (docstring). The runtime update jobs (`runtime_update_jobs.py`, `runtime_update_service.py`, `runtime_update_inventory.py`) and the frontier CLI installers (`native_cli_updates.py`, `native_cli_runtime.py`; catalog entries `cli.codex` and `cli.grok` also have native locks) sit next to this area but were not mapped here. `payload_home.py` (the shared place for built payload files) is read by this area but not part of the skeleton.
  - *Model fleet*: `native_inference_runtime.py` and its worker (verify and launch for packs with `activation: native_inference_runtime`) are outside this skeleton.

## What gets installed where

Defaults are the in-distro paths; the code takes them from `AR_STATE_ROOT` (default `/var/lib/agent-rocko`), `AR_CACHE_ROOT` (default `/var/cache/agent-rocko`), `AR_COMPONENT_ROOT` (default `<state>/components/runtime`) and `AR_LOG_ROOT`. `runtime_storage.py` (outside the skeleton) lists which of these folders may be moved together to a separate runtime disk (`TARGETS`, `MODEL_STORAGE_TARGETS`). Where those folders physically sit is decided by the start chain, not here.

### A component pack (model, content, source pack)
- **Downloaded to:** `<cache>/component-packs/sha256/<aa>/<sha256>`, staging in `<cache>/component-packs/.downloads/` (`component_pack_acquisition.py:1083,1125`). Bundled files are read in place from the image (`/usr/local/share/agent-rocko/source` or the checkout) or the payload home. A user-uploaded file goes through `<cache>/component-packs/.uploads` (`component_packs.py:2158`).
- **Ends up:** blob copied into the pack CAS at `<state>/component-pack-views/.component-pack-cas/` (`component_packs.py:643-650`, a second `ProductArtifactStore` with read-only blobs); the view at `<state>/component-pack-views/components/<id>/` made of hard links through `<state>/component-pack-views/.component-pack-blobs/sha256/<aa>/<sha>-r|x`; `pack-manifest.json` read-only inside it. Executable files and anything on a different device get a real copy ("isolated-copy").
- **Recorded by:** `<state>/components/installed-state.json` (revision-checked), journals `<state>/components/transactions/tx-*.json` (terminal ones pruned to 64, `component_transaction.py:35,349`), and `components.*` operation-log events. Setup jobs: `<state>/jobs/component-setup/`.
- **Removed or rolled back:** install failure rolls back inside the transaction (`SharedBlobPackInstallDriver.rollback`, `component_packs.py:1847`) and `recover()` finishes unfinished work at start (`cli.py:2003`). Removal is `release` (`component_packs.py:3022`): exact confirmation string, quarantine rename, state set to "absent", drop references, delete unshared CAS blobs and projections; journal in `<state>/component-pack-views/.component-releases/<operation>.json`. `set_enabled` (`:2809`) only flips the state to "disabled" or "installed". The download cache copy is not removed.

### A native runtime (llama.cpp family, NInfer, codex and grok CLIs and similar, bundled)
- **Downloaded to:** `<cache>/artifacts/sha256/<sha256>/<file>` with staging in `<cache>/artifacts/.downloads/` (`native_artifact_acquisition.py:368,523,619`); hosts limited to GitHub and x.ai families (`native_component_product.py:52-59,336`). A bundled archive comes from `config/product/native-artifacts/` in the image or the payload home instead of the network.
- **Ends up:** `<components>/components/<id>/` where `<components>` is `AR_COMPONENT_ROOT`; an extracted copy stays at `<components>/.qualified-component-sources/<lock_sha256>/`; staging in `<components>/.component-transactions/<tx>/`.
- **Recorded by:** installed-state.json (with `installed_native_authority_sha256`), the authority file `<components>/.native-installed-authorities/<sha>.json` (`native_installed_authority.py:70`), transaction journals, release journals in `<state>/components/release-journals/` (`native_component_release.py:363`). Use claims in `<components>/.component-runtime-use/<id>/uses/` (`native_component_usage.py:244`).
- **Removed or rolled back:** transaction rollback restores the backup tree (`ManagedTreeInstallDriver._rollback`, `component_transaction.py:675`). Removal is `native_release` with a reviewed plan (`NativeComponentReleaser.release`); it moves tree and extracted source to `<components>/.component-releases/<component>--<release id>/`, commits "absent", then deletes; recovery on restart. The cached archive is not removed.
- **"Latest upstream" variant:** each prepared release is a scope under `<state>/component-updates/releases/<scope id>/` with `prepared.json`, `inputs/`, its own `state/` and `runtime/`; the chosen one is a row in `<state>/component-updates/releases/selections.sqlite3` (`optional_release_scopes.py:121-125`). Build staging is `<state>/jobs/runtime-updates/<operation>.preparing`. Cleanup is `optional_preparation_retention.py`, driven by the "older engine copies kept" setting (`AR_OLD_ENGINE_COPIES`, range 0 to 16, `harness_settings.py:39-40`).

### A Python environment
- **Isolated engine runtime** (vLLM, SGLang, ExLlamaV3, HyperQwen, Strata, ComfyUI): wheels, CPython archive and uv archive are pack files, downloaded like any pack (hosts `files.pythonhosted.org`, `download.pytorch.org`, `github.com` and a few more; `python_release_preparation.py:32`). Assembled at `<state>/component-pack-views/components/<id>/runtime/` by the worker with `UV_CACHE_DIR` set to `<target>/.assembly-cache` (`isolated_python_runtime_worker.py:125`), which is deleted afterwards (`:159`). Recorded like a pack plus an assembly proof (`read_assembly_proof`). Removed like a pack (`release`). Packs prepared from "latest" live in a scope (above).
- **The app's own Python environment:** built by `python_environment.build` (`python_environment.py:462`) into `<components>/.python-env/<selection>/` (selection name is a hash of the lock and the groups), with uv's cache at `<components>/.python-env-cache/` and the uv program unpacked to `<components>/.python-env-tools/uv-<sha>/uv` (`python_environment_use.py:43-45,313`). Packages come from PyPI (`index_url` in the lock) with hashes required, plus AR-built wheels from the image or the payload home. Recorded by `.python-env/selected.json` and each folder's `receipt.json`. Removed by `Activation._collect` (`python_environment_use.py:603`) when unselected and unused; uv's cache is not pruned. The environment builder refuses to run if the cache and environments are on different disks (`python_environment.py:478`). Takes effect at the next server start.

### A model (Model Hub)
- **Downloaded to:** `<cache>/inference/vllm/huggingface/hub/models--<owner>--<repo>/snapshots/<commit>/<file>` (root set at `cli.py:1730-1735`) with `<file>.part` while running and a `<file>.agent-rocko-model.json` receipt; Xet cache folder `.agent-rocko-xet` beside it (`model_hub_xet.py:71`).
- **Direct-URL downloads:** staged at `<hub root>/direct/<plan>/transfer.bin(.part)` then copied into the product artifact store `<state>/artifacts` with reference id `model-hub/<sha256>` and the staging file deleted (`model_hub.py:551-560,873-896`). The plan reserves up to twice the file size (`maximum_disk_bytes`, `:536`).
- **Recorded by:** the receipt file or the artifact reference; the live queue is memory only and lost on restart (status entries expire after 30 minutes).
- **Removed or rolled back:** a failed or cancelled transfer leaves the `.part` file for resume; `cleanup_stale_parts` (`model_hub.py:1173`) deletes parts older than 30 days when the manager is created. There is no model removal action in this area (`model_hub_application_services.py:176-207` offers only token save, token clear, download and cancel).
- **Catalog model packs** (TTS, omni, creative) are packs, see the first section, not Model Hub downloads.

### The JavaScript runtime and the LM Studio SDK
- Nothing is downloaded. `javascript_runtime.py:17` expects the pinned Node at `/usr/local/lib/agent-rocko/javascript/v24.21.0`, put there by the image. It is hash-checked on every use. The LM Studio SDK is a vendored file in the source tree. There is no install, update or removal code in this area for either; they change only with the image or a source update.

### Hugging Face token
- Saved and cleared through `HuggingFaceAccess` into the credential vault (`ProviderCredentialAuthority`, key `huggingface:models`); only the local first-party page may change it (`require_local_ui`, `hugging_face_access.py:95`). I did not open the vault.

### Large writes outside the installation's own folder
- I found none that go to `C:` in the files of this area. A search of the install, download, build and model files for `C:`, `USERPROFILE`, `APPDATA`, `expanduser`, `HF_HOME`, `TMPDIR` and `gettempdir` found only one hit: `payload_home.py:116-128` turns a Windows payload folder setting into `/mnt/<drive>/...`, and that folder is only read from; copies go into `<cache>/artifacts`.
- All uv runs set their own cache folder (`python_environment.py:530`, `isolated_python_runtime_worker.py:125`, `python_release_preparation.py:480`).
- Two small probe outputs use `tempfile.TemporaryFile()` with no folder (`hardware_setup.py:76`, `native_runtime_update_worker.py:22`); each is capped at 64 KiB and lands in the distro's `/tmp`.
- When the code runs on Windows instead of Linux (tests, tools), its default roots are relative to the current folder: `Path.cwd() / "state"`, `"cache"`, `"logs"` (`optional_components.py:619-621`, `native_component_product.py:231-241`, `cli.py:1725-1729`) and `state_root.parent / "cache"` for the pack cache (`cli.py:335-339`). Whether that lands on `C:` depends on where the process is started. Native installs refuse on Windows, so only pack and Model Hub code could write there.
- Library code I did not read (the `huggingface_hub` package in the Xet path, uv itself) may use home-folder defaults inside the distro for small metadata; not verified.
- Disk growth inside the distro (which sits on a virtual disk): see "Things that looked off" items 2 and 3.

## Where its data lives at run time

| Place | What | Kind |
|---|---|---|
| `<state>/components/installed-state.json`, `installed-state.lock`, `rootfs-projection.json` | installed state of components and groups | user data (what is installed); small |
| `<state>/components/transactions/` | install journals | recovery data, pruned |
| `<state>/components/release-journals/` | native removal journals | recovery data |
| `<components>/components/<id>/`, `.qualified-component-sources/`, `.native-installed-authorities/`, `.component-runtime-use/`, `.component-transactions/`, `.component-releases/` | native engines and their bookkeeping (`AR_COMPONENT_ROOT`) | installed software, not a cache; large |
| `<components>/.python-env/`, `.python-env-cache/`, `.python-env-tools/` | the app's Python environments, uv cache, uv program | installed software; the cache is disposable but must stay on the same disk |
| `<state>/component-pack-views/` (`components/`, `dependency-groups/`, `.component-pack-cas/`, `.component-pack-blobs/`, `.component-transactions/`, `.component-releases/`) | pack views, shared blob store, projections, journals | installed content; large |
| `<cache>/component-packs/` (`sha256/`, `.downloads/`, `.uploads/`) | verified pack downloads | disposable in principle (re-downloadable); large |
| `<cache>/artifacts/` (`sha256/`, `.downloads/`, `acquisition.lock`) | verified native archives; also the payload home's store | disposable in principle |
| `<state>/component-updates/releases/<scope>/` and `selections.sqlite3` | prepared "latest" releases with their own state and runtime | installed software; large |
| `<state>/jobs/runtime-updates/`, `<state>/jobs/component-setup/` | job records, request and result files, progress, build staging | job records; staging is disposable |
| `<cache>/inference/vllm/huggingface/hub/` | downloaded models and receipts | user data (models); very large |
| `<state>/artifacts/` | product artifact store: media, direct-URL model downloads | user data; large |
| `<state>/settings/on-demand.sqlite3` | saved on-demand model recipes | user data; small |
| `<log>/components/` | operation log for the native product service | disposable logs |

## Settings and switches

- `AR_STATE_ROOT`, `AR_CACHE_ROOT`, `AR_LOG_ROOT`, `AR_COMPONENT_ROOT`: where everything lives (`optional_components.py:619-626`; `native_component_product.py:242-251`; `cli.py:341,1730`; `python_environment_use.py:138-141`).
- `AR_PAYLOAD_HOME`: on unless set to `0` (`payload_home.py:38,110-112`). `AR_PAYLOAD_FOLDER` and `AR_PAYLOAD_ADDRESS` (set from the settings `payload_folder`, `payload_address`, `harness_settings.py:91-92,670-671`) and `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (`payload_home.py:135`) say where built payload files may be found.
- `AR_MODEL_HUB_WORKERS` (default 2, 1 to 8) and `AR_MODEL_HUB_QUEUE_MAX` (default 64, up to 512) (`model_hub.py:366-376`).
- `AR_OLD_ENGINE_COPIES` / setting `old_engine_copies`: how many superseded engine releases to keep (`harness_settings.py:39-40,94,402`; used at `optional_preparation_retention.py:95`).
- Full auto settings (`FULL_AUTO_NEVER_ASKS_ENV`, `FULL_AUTO_SKIP_STOPS_ENV` with `runtime_stops`): decide whether a restart for a new Python environment is requested automatically (`python_environment_use.py:925-929`, used at `:762`).
- `AR_PYTHON_ENVIRONMENT_START` (set by the start script when the server starts through the wrapper) and `AR_PYTHON_ENVIRONMENT` (set by the wrapper) (`python_environment_use.py:59,935-941`). The Python set lock's presence turns environment building on (`:152-156`).
- `AR_INSTALLED_SOURCE` (`cli.py:1679`); `AR_BUILD_ID` (`cli.py:1926`); `AR_FRESH_CORE_PROFILE`, `AR_FRESH_CORE_PROFILE_SHA256` (`portable_qualification_profile.py:29-30`).
- Resource profile names `component_download`, `component_probe`, `component_release` in the broker configuration (`product_resource_policy.py:256-270`); the update worker is passed `AR_COMPONENT_ROOT`, `AR_CACHE_ROOT`, `AR_GLOBAL_RESOURCE_CONFIG`, `AGENT_ROCKO_SOURCE_UPDATE_ROOT`, `AR_ENABLE_GLOBAL_RESOURCE_BROKER`, `AR_GLOBAL_RESOURCE_DATABASE` (`native_runtime_update.py:135-142`).
- Per-request choices: `confirm_expensive`, `release_target` ("latest" or "bundled"), `release_ref`, `timeout_seconds` (1 to 1800, or higher by recipe), `confirmed`, `repair_components` (`component_application_services.py:2423-2531`).

## Tests

Counts are test files whose names match, by file name only (I did not read them).
- `tests/foundation/` (1749 files in all): `component_transaction` 1, `component_pack*` 6, `component_setup*` 5, `component_application*` 1, `optional_component*` 1, `optional_native/release/pack/python/preparation*` 11, `native_component/artifact/installed/runtime_update/install*` 11, `qualified_native*` 1, `model_hub*` 7, `hugging_face*` 1, `python_environment*` 4, `python_release*` and `isolated_python*` 2, `payload_home*` 2, `on_demand*` 1, `upstream_component*` 1, `shared_dependency*` 2, `product_registry/operation/artifact/application/resource*` 10, `*release_prep*` and `*release_assets*` 9, `native_release_prep*` and `native_pack_release*` 2, `catalog_overlay*` 1, `engine_source*` 1, `javascript_runtime*` 1, `first_use_qualification*` 1, `candidate_qualification*` 2, `optional_summary*` 1.
- No test file name matches `hardware_setup`, `portable_qualification_profile` or `foundation_registry`.
  *removed 2026-11-23 (commit 4b373b2): `foundation_registry.py`*
- `src/agent_rocko/self_build_tests/` (36 files): relevant names are `test_catalog_source_adoption.py`, `test_rootfs_component_selection.py`, `test_native_release_publication.py`, `test_self_build_payload.py`.
- `tests/packaging/` (42 files) covers the image build side; not mapped here.

## Things that looked off

1. **Stale comments about build-only Python packs** (confirmed). `component_packs.py:1-7` and `:84` say Python and rootfs packs "remain build-only", but packs with `activation` `isolated_python_runtime` and `native_inference_runtime` are installed at run time (`:2186-2191`, `:2295-2299`); only `immutable_rootfs_replacement` is refused (`:1114-1117`). Likewise `optional_components.py:3-7` still speaks of "one direct AR-owned Python environment" while `python_environment_use` now builds separate environments after group installs.
2. **No free-disk check before downloading** (confirmed by search for `disk_usage` in the area). `component_pack_acquisition.py`, `native_artifact_acquisition.py`, `model_hub.py` and `model_hub_download_worker.py` start large downloads with no free-space test. The Model Hub allows a single file up to 256 GiB (`model_hub.py:51`) and pack acquisition up to 1 TiB (`component_pack_acquisition.py:44`). Space is checked only at pack install `prepare` (`component_packs.py:1431-1443`, `:1585`) and in two Python preparation steps (`python_release_preparation.py:350,494`). On a distro living on a virtual disk on a slow external drive this matters.
3. **Large duplicates are never trimmed** (confirmed by reading). A pack blob stays in `<cache>/component-packs` after install (the acquirer only unlinks partial files, `component_pack_acquisition.py:1123,1179`), and `put_file` (`component_packs.py:1464`) copies it again into the pack CAS, so a model pack costs about two full copies (the view is hard-linked to the CAS copy for non-executable files on one device). A native engine keeps its archive in the cache, an extracted copy in `.qualified-component-sources` and the installed tree; the removal plan counts the tree and source (`native_component_release.py:191-193`) but the archive is never removed. Whether something outside these files prunes the caches is not verified.
4. **Model Hub cannot remove a model** (confirmed for this area). `models.hub.manage` offers only token save and clear, download and cancel (`model_hub_application_services.py:176-207`); the only deletion is stale `.part` files after a fixed 30 days (`model_hub.py:1173`). Within this area, downloaded models are tracked only by their per-file receipts (`inventory` scans them, `model_hub.py:1000-1003`) or by the artifact reference.
5. **Two different download policies** (confirmed). The pack downloader accepts only the hosts named in the lock plus one hard-coded Hugging Face CDN host `us.aws.cdn.hf.co` (`component_pack_acquisition.py:855-858`); a redirect to any other host fails as `untrusted_redirect` (suspected fragile if Hugging Face changes CDN hosts). The Model Hub worker accepts any public HTTPS address (`model_hub_download_worker.py:67-82`).
6. **Special case in a general guard** (confirmed). `native_component_usage.py:293` checks for `tts.audiocpp` by name to change an error message inside the generic mutation guard.
7. **Mixed responsibilities in one file** (confirmed). `component_application_services.py:1379-1418` (`fleet_handle`) forwards `endpoints.*`, `cli.auth.*`, `lmstudio.*` and `on_demand.*` actions under the `models.fleet` capability, inside the components file.
8. **Dead or misplaced files.** `foundation_registry.py` is imported by nothing in `src/agent_rocko` or `tests` (confirmed by search). `optional_summary_retry.py` (used only at `model_harness_runtime.py:1032`) and `candidate_qualification_authority.py` (used by `production_self_build.py`, `legacy_api.py`, `application_source_update.py` name list) belong to the harness and self-build, not here (confirmed by importers). `hardware_setup.py` is used only by `observability.py`.
   *removed 2026-11-23 (commit 4b373b2): `foundation_registry.py`, `legacy_api.py`*
9. **Fixed numbers** (confirmed; relevant to the "no baked-in limits" preference). Isolated runtime Python `3.12.14` (`python_release_preparation.py:28`) next to the image Python `3.14` (`python_environment_use.py:51`); Node `v24.21.0` and its hashes (`javascript_runtime.py:13-21`); pinned CMake and CUDA wheel URLs and hashes (`optional_native_build_tools.py:13-19`); uv archive digest (`python_environment_use.py:53`); Model Hub 2 workers, queue 64 (`model_hub.py:366,372`); one active setup (`component_setup_jobs.py:166`) with a 1-hour deadline (`:233`) and 32 records (`:26`); 64 saved release reviews (`optional_native_releases.py:87`); managed tree cap 2 GiB (`component_transaction.py:40`) against 8 GiB for native (`qualified_native_component.py:44`); install timeouts 1800/7200/10800 s (`native_install_limits.py`).
10. **Python groups have no pack lock** (suspected, not fully traced). All 63 pack locks in `config/product/component-packs` are `entry_category: component`, yet the planner can put a `python.*` group into a plan, and `_driver_for` (`component_transaction.py:763-775`) would refuse a group step with no driver. Group state appears to come from the image through `reconcile_rootfs_projection` (`optional_components.py:1376`) and the startup reconcile (`cli.py:1922`).
11. **Same fsync helper written six times** (confirmed): `component_transaction.py:171`, `optional_components.py:574`, `native_component_release.py:111`, `python_environment.py:210`, plus `native_component_usage.py:188` and `native_cli_runtime.py:32`.
12. **Cross-area reuse** (confirmed): `component_packs.py:60,2158` imports `VmeMediaUploadStore` from the video editor's upload module for local pack file import.
13. **GitHub metadata calls use a 3-second timeout and one retry** (`upstream_component_releases.py:178`); rate limits stay failures by design (`:200-212`). Whether the fetcher sends a token is not verified (`native_cli_updates.py` not read).
14. **Two Windows-side fallbacks disagree** (suspected harmless): pack cache falls back to `state_root.parent / "cache"` (`cli.py:338`), the Model Hub to `Path.cwd() / "cache"` (`cli.py:1728`).
