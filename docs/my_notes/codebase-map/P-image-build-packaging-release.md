# P. Image build, portable packaging and release

## In one paragraph

This area makes the thing a person actually runs: one portable Windows folder holding a small Windows launcher and guardian, a Linux root filesystem archive (`linux/rootfs.tar.gz`) that the guardian imports as a WSL distro, the application source, and two separate virtual disks for installed runtimes and for models. It also holds the Linux scripts that set up, start and stop AR inside that distro, the in-place source updater that lets AR (and its self-build) change its own code without any image build, the storage tools that create and move the model and runtime disks, and the qualification and publication scripts that turn a fresh build into a release folder someone else can copy. The design aim is: ordinary code changes never rebuild anything; heavy libraries, engine runtimes and model weights live outside the image; and when the image must change, only the Linux archive is rebuilt and swapped by the guardian while user data is carried across. The code delivers most of that; the gaps are listed under "What needs a rebuild" and "Things that looked off".

## How it works

Full build of a portable folder (Windows, run by hand):

1. `packaging/build-portable.ps1:223-229` builds the Windows web-view host with `packaging/windows/build_native_host.ps1` (CMake + Visual Studio + ctest, writes a hash receipt), unless `-ReuseNativeHost` is given and the receipt still matches the sources (`:246-256`).
2. `packaging/build-portable.ps1:238-243` builds the Rust guardian with `cargo build --release --locked`.
3. `:258-320` stages a new folder `build/portable/AgentRocko-0.1.0-<stamp>` with the guardian (as `AgentRocko.exe`), the host exe, `webview.dll`, `app.json`, and copies of `src`, `config/product`, `contracts`, `engines`, `packaging/*`, `native/*` sources; `:324-338` strips byte code.
4. `:393-412` imports a throw-away WSL distro `linbox-Agent_Rocko-build-<pid>-<stamp>` from the Ubuntu base archive `E:\linux\template\app\linux\ubuntu-base.tar.gz` (`:41`, `:48`) into `build/portable-work`.
5. `:421-466` runs `packaging/linux/setup.sh` as root inside it, pinned to at most 8 CPUs (`:378-390`). `setup.sh` installs locked apt packages (`setup.sh:79-175`), builds CPython 3.14.7 from python.org with LTO if missing (`:194-217`), copies the source to `/usr/local/share/agent-rocko/source` (`:221-241`, leaving installer payloads out at `:232-237`), pip-installs AR against `qualified-core-cp314.lock` (`:263-268`), installs the pinned Node (`:272-277`), optionally assembles shared Python groups (`:279-292`), installs Chromium (`:294-298`), writes the first checkpoint (`:300-305`), purges build-only packages (`:315-323`) and verifies the install (`:345-357`).
6. `build-portable.ps1:476-495` re-verifies the installed package, wipes machine identity and temp folders, and refuses any image that contains model stores (`packaging/linux/assert_model_free_image.py`).
7. `:508-519` exports the distro to `linux/rootfs.tar.gz` (via a `.partial` file), records the import-tail evidence (`:545`), and writes `artifact-manifest.json` with the rootfs SHA-256 and the six-file `replaceable_envelope` (`:548-587`).
8. `:611-626` runs `AgentRocko.exe --guardian-bootstrap build-<rootfs sha>` so the new folder has `guardian-state/active.guard`; `finally` (`:631-676`) unregisters the build distro and removes its import folder.

Moving an installation to a new build: `packaging/windows/prepare_runtime_replacement.py:212` (`prepare`) checks the build folder, the matching `pyproject.toml` (`:241-243`) and disk space, saves a plan, and with `--apply` runs `AgentRocko.exe --guardian-apply <plan>` (`:295-303`), which switches the six envelope files; at the next start the guardian archives the Linux data, imports the new archive into a new `guardian-state/wsl-generations/generation-N`, and restores the data (docstring `:1-17`; guardian side `native/windows_guardian/src/main.rs:1933-2024`).

Source update without any build (every start, and every self-build install):

1. The guardian embeds `packaging/linux/update_application_source.py` into its exe (`native/windows_guardian/src/application_source.rs:17`, together with `catalog_overlay.py`, `source_tree_identity.py`, `engine_source_updates.py` at `:21-28`) and on start runs its `prepare-startup` action with the installation folder as the checkout (`application_source.rs:262-296`).
2. `update_application_source.py:496` (`Installation.plan`) compares the checkout with the installed source. `src/` and `contracts/` changes, a few editable `config/product` files, and engine source trees are allowed (`targets`, `:326-345`); any change under `packaging/linux`, `packaging/windows`, `native`, or a dependency field of `pyproject.toml` or `config/product/shared-python-graph.json` is refused with "use a runtime build" (`:501-546`).
3. `:882` (`apply`) writes a durable `pending.json`, copies files into site-packages, updates the wheel's `RECORD`, and `:1091` (`recover`) restores the old files after an interruption. `setup.sh:19-22` and `start.sh:12-15` refuse to start while `pending.json` exists.
4. In-app self-build drives the same helper through `src/agent_rocko/application_source_update.py:38` and `src/agent_rocko/production_self_build.py:685-688`. A manual path from Windows is `packaging/windows/update_application_source.ps1` (Prepare / Apply / Recover).

## Where to start reading

- `packaging/build-portable.ps1:1` — the only full image builder; three modes (full, `-SourceRefresh`, `-DependencyUpdate`).
- `packaging/linux/setup.sh:1` — what goes into the image and what the image refuses to change after it is built.
- `packaging/linux/start.sh:1` — the normal start sequence inside the distro (checks, settings, resource config, Python environment selection, serve).
- `packaging/linux/update_application_source.py:192` — `Installation`, the no-build source updater; `plan` at `:496` holds the rules for what needs a build.
- `packaging/windows/prepare_runtime_replacement.py:1` — how a finished build is switched into an existing installation.
- `packaging/windows/prepare_model_storage.ps1:1` and `packaging/linux/model_volume.py:1` — creation and verification of the `models.vhdx` / `runtimes.vhdx` disks.
- `packaging/publish_first_use_qualification.py:34` and `packaging/portable_inventory.py:7` — the release publication step.

## Every file

### packaging/ (top level)

| File | Lines | What it does |
|---|---|---|
| `packaging/build-portable.ps1` | 676 | Full portable build: native host + guardian, staging, throw-away WSL distro, `setup.sh`, export of `linux/rootfs.tar.gz`, `artifact-manifest.json`, guardian bootstrap. Also the source-refresh and dependency-update modes. |
| `packaging/refresh-portable-source.ps1` | 23 | Wrapper: passes its reviewed, hash-bound inputs to `build-portable.ps1 -SourceRefresh` (rebuild an image from a qualified base rootfs with new source, no new dependencies). |
| `packaging/prune-build-artifacts.ps1` | 302 | Dry-run-by-default cleanup of `build/portable` (keeps 2 generations) and visible-envelope rollbacks (keeps 1); reads the WSL registry (`:51`) to avoid removing folders a distro still uses (not fully read). |
| `packaging/prune-developer-caches.ps1` | 91 | Dry-run-by-default removal of `__pycache__`, `.pytest_cache`, `.ruff_cache` under the repo and of `native/windows_guardian/target`. |
| `packaging/finalize_portable_release.py` | 41 | `finalize_native_release`: after a fresh, non-elevated native first start passed on a tested copy, checks four envelope file hashes, writes `release-info/native-first-start.json` and removes `PREPARING.txt`. |
| `packaging/portable_inventory.py` | 59 | `publish_copy_inventory`: writes `release-info/distribution.json` and `release-info/package-files.json` (every public file with size and SHA-256), refusing links and known private file names. |
| `packaging/publish_first_use_qualification.py` | 65 | Adds the `rootfs-component-first-use.json` proof sidecar to a qualified portable folder through `RootfsComponentLifecycleAuthority`, then calls `publish_copy_inventory`. Image unchanged. |
| `packaging/generate_curation_unicode.py` | 32 | Developer tool: regenerates `src/agent_rocko/ui/curation-unicode.js` (casefold and whitespace tables) from Python's Unicode database. |

### packaging/linbox/ (copied into every portable folder)

| File | Lines | What it does |
|---|---|---|
| `packaging/linbox/app.json` | 15 | Host/guardian app description: distro `linbox-Agent_Rocko`, setup and start commands under `/opt/app/packaging/linux/`, port 10190, window size. |
| `packaging/linbox/instance.ini` | 4 | Per-copy identity (name, port, distro `linbox-Agent_Rocko_Release`). |
| `packaging/linbox/Create another copy.cmd` | 3 | Double-click entry that runs `packaging/windows/copy_portable_instance.ps1` on the folder it sits in. |

### packaging/distribution/ (draft one-file-setup tools; README says not used by `build-portable.ps1`)

| File | Lines | What it does |
|---|---|---|
| `packaging/distribution/README.md` | 30 | Explains the draft "small setup file + layers downloaded later" plan and the tools below. |
| `packaging/distribution/rootfs_inventory.py` | 179 | Read-only scan of a rootfs tar: bytes per Python distribution / system area, licences, sampled compression ratios (from docstring). |
| `packaging/distribution/layer_plan.py` | 68 | Applies `layer-plan.json` to an inventory and reports layer sizes and estimated downloads (from docstring). |
| `packaging/distribution/layer-plan.json` | 84 | Draft assignment of packages to layers (base, gpu-core, vllm, comfy, speech, music, browser); marked "draft". |
| `packaging/distribution/rootfs_slim.py` | 170 | Hard-links byte-identical files in a rootfs tar and applies opt-in removal rules; optional gz/xz/zst output (from docstring). |
| `packaging/distribution/slim-rules.json` | 30 | Opt-in removal rules (static libpython, package test suites, ...) each with the qualification it needs. |
| `packaging/distribution/release_manifest.py` | 230 | Splits layers into parts under 2 GiB with SHA-256, writes `release.json` / `release.index`, verifies, joins, embeds the app layer into `AgentRockoSetup.exe` (from docstring). |
| `packaging/distribution/e2e_setup_check.py` | 184 | Windows-only end-to-end test of `AgentRockoSetup.exe` against a synthetic local release served on 127.0.0.1 (from docstring). |

### packaging/linux/ — install, start, stop (run inside the distro)

| File | Lines | What it does |
|---|---|---|
| `packaging/linux/setup.sh` | 392 | Image setup (full install when `AR_SOURCE`/`AR_IMAGE_BUILD=1`), or verify-only on a normal launch of an existing installation (`:11-15`, `:184-192`). Writes `/etc/agent-rocko-build-id` from the envelope's rootfs hash (`:363-392`). |
| `packaging/linux/start.sh` | 244 | Normal start: refuses on pending update/migration, checks build identity against the guardian, takes the supervisor lock, verifies the model volume, loads saved settings, writes resource config, creates the workload cgroup, picks the Python environment, then `exec`s `run_service.py serve`. |
| `packaging/linux/stop.sh` | 99 | Stops the supervisor and its workloads (from code head; invoked by guardian `main.rs:2293`). |
| `packaging/linux/run_service.py` | 37 | Turns on retained fatal traces, then imports and runs the service (from docstring). |
| `packaging/linux/initialize_state.py` | 39 | Creates the first durable checkpoint `/var/lib/agent-rocko/repository-slice.json` (from docstring). |
| `packaging/linux/read_harness_settings.py` | 24 | Prints allowlisted saved settings as NUL-separated name/value pairs for `start.sh`. |
| `packaging/linux/configure_resources.py` | 342 | Creates or validates the first-start global resource configuration and database (from docstring). |
| `packaging/linux/distro-build.json` | 86 | Declarative description of the base (Ubuntu 24.04, CPython 3.14.7, runtime vs build-only packages, content policy "lean core only"). Not read by `setup.sh` (it carries its own lists). |
| `packaging/linux/install_javascript_runtime.py` | 115 | Installs the checksum-pinned Node interpreter without npm; downloads only with `--download` (image build). |
| `packaging/linux/install_browser_runtime.py` | 91 | Installs one hash-bound Chromium payload from `config/product/browser-runtime` into `/usr/local/share/agent-rocko/browsers`. |
| `packaging/linux/assemble_shared_python_graph.py` | 182 | During an image build, pip-installs selected qualified shared Python groups (explicit verified wheels first) and writes the graph receipt. |
| `packaging/linux/assert_model_free_image.py` | 37 | Refuses an image that contains model / content / Hugging Face / component-pack stores. |
| `packaging/linux/import_completeness.py` | 110 | Metadata-only check that a freshly imported filesystem is complete; compiled into the guardian (`first_import.rs:107`). |
| `packaging/linux/record_import_tail.py` | 12 | Prints the archive tail evidence that `artifact-manifest.json` binds (`import_tail`). |
| `packaging/linux/update_application_source.py` | 1172 | The no-build source updater: prepare / prepare-startup / apply / rollback / recover / stop, with durable pending journal and RECORD integrity. Compiled into the guardian. |
| `packaging/linux/verify_source_refresh.py` | 137 | Before/after checks for a source-only image refresh (no dependency change). |
| `packaging/linux/verify_dependency_update.py` | 216 | Proves an additive graph build kept its qualified base Python exactly (from docstring). |
| `packaging/linux/verify_source_coherence.py` | 89 | Checks a native component's source set against its accepted receipt (from docstring). |
| `packaging/linux/create_rootfs_component_build_receipt.py` | 92 | Writes `rootfs-component-build-receipt.json` for a request-bound build (from docstring). |
| `packaging/linux/register_rootfs_handoff.py` | 59 | Retains a qualified Windows replacement proof on Linux before guardian arming (from docstring). |
| `packaging/linux/register_first_use_qualification.py` | 31 | Delivers the first-use proof before the guarded normal launch (from docstring). |
| `packaging/linux/register_preinstalled_vllm.py` | 45 | Maintenance: review/confirm registration of an already present qualified vLLM wheel (from docstring). |
| `packaging/linux/compile_python_set_lock.py` | 332 | Authors the single hashed Python set lock (`src/agent_rocko/python_set/python-set-cp314.lock.json`) with uv from the foundation pins (from docstring). |
| `packaging/linux/build_adapted_wheel.py` | 101 | Builds a deterministic `+agentrocko` pure-Python wheel from an adapted source tree and a spec (from docstring). |
| `packaging/linux/rebuild_metadata_wheel.py` | 70 | Reproduces a hash-locked metadata-only wheel adaptation (from docstring). |

### packaging/linux/ — storage volumes

| File | Lines | What it does |
|---|---|---|
| `packaging/linux/model_volume.py` | 225 | Verifies and binds the external ext4 model volume; never formats or deletes (from docstring). Run by `start.sh:105` and guardian `model_volume.rs:57`. |
| `packaging/linux/initialize_model_volume.py` | 94 | Initialises only a newly attached empty disk identified against a prior inventory (from docstring). |
| `packaging/linux/migrate_model_storage.py` | 1027 | Resumable copy-and-verify of model stores onto their volume; never removes originals (from docstring). |
| `packaging/linux/runtime_volume.py` | 5 | Entry point that calls `agent_rocko.runtime_storage` `runtime_storage_main()`. |

### packaging/linux/ — engine launchers and content preparation

| File | Lines | What it does |
|---|---|---|
| `packaging/linux/native-inference-launcher.py` | 424 | AR-owned tqLLM / Magnitude ICN launcher (from docstring). |
| `packaging/linux/exllamav3-launcher.py` | 80 | Launch bridge for the pinned Tabby/ExLlamaV3 component (from docstring). |
| `packaging/linux/hyperqwen-launcher.py` | 194 | Prepares a private verified HyperQwen view before vLLM start (from docstring). |
| `packaging/linux/strata-launcher.py` | 232 | Strata preparation and loopback serving; never downloads or builds (from docstring). |
| `packaging/linux/prepare_hf_component_pack.py` | 179 | Writes a managed-content component pack spec from pinned Hugging Face files (metadata, no weights) (from docstring). |
| `packaging/linux/prepare_speecht5_content.py` | 107 | Downloads pinned SpeechT5 content under a caller-chosen model root (from docstring). |
| `packaging/linux/prepare_minimax_music3_content.py` | 107 | Downloads pinned MiniMax Music 3 content (from docstring). |
| `packaging/linux/prepare_whisper_variant_packs.py` | 91 | Prepares optional Whisper pack metadata from OpenAI's pinned manifest (from docstring). |
| `packaging/linux/generate_asr_ui_choices.py` | 28 | Generates `src/agent_rocko/ui/asr-choices.js` from the Python support list. |
| `packaging/linux/native/audio_cpp_probe.c` | 26 | ABI/version probe for the audio.cpp library; no weights or GPU. |

### packaging/linux/ — qualification harnesses (all "from docstring")

| File | Lines | What it does |
|---|---|---|
| `packaging/linux/qualify_fresh_portable.py` | 866 | Qualifies a freshly exported rootfs after relocated WSL import, using its own start/stop scripts. |
| `packaging/linux/qualify_relocated_backend.py` | 583 | Qualifies a relocated rootfs backend without the UI, no network or installs. |
| `packaging/linux/qualify_rootfs_component_candidate.py` | 269 | Qualifies one request-bound optional-rootfs candidate. |
| `packaging/linux/qualify_runtime.py` | 680 | Real probes inside the AR-owned interpreter. |
| `packaging/linux/qualify_runtime_limits.py` | 51 | Records workload-limit behaviour. |
| `packaging/linux/qualify_cgroup_containment.sh` | 60 | cgroup-v2 containment check (root). |
| `packaging/linux/qualify_h2_global_resources.py` | 205 | CPU-only cold/warm check of resource-broker concurrency. |
| `packaging/linux/qualify_mediated_codex_cli.py` | 1072 | CPU-only Codex CLI check through the mediated path. |
| `packaging/linux/qualify_native_cli_harness.py` | 253 | One optional native CLI through the routed chat path. |
| `packaging/linux/qualify_native_component_product.py` | 168 | Codex acquisition/install/probes without login. |
| `packaging/linux/qualify_reviewed_candidate_commands.py` | 812 | Reviewed candidate command tools without UI, network, models or GPU. |
| `packaging/linux/qualify_product_lifecycle.py` | 180 | Installed CLI, ingress, UI shutdown and cleanup. |
| `packaging/linux/qualify_wheel_target.py` | 190 | AR wheel installed into a plain target directory. |
| `packaging/linux/qualify_tts_engine.py` | 173 | TTS gateway under the runtime supervisor. |
| `packaging/linux/qualify_speecht5_engine.py` | 212 | SpeechT5 worker end to end. |
| `packaging/linux/qualify_minimax_music3_engine.py` | 180 | MiniMax Music 3 load/generate/unload. |
| `packaging/linux/qualify_minimax_music3_public_ingress.py` | 265 | MiniMax generation through the public ingress. |
| `packaging/linux/qualify_minimax_music3_runtime.py` | 83 | MiniMax runtime APIs on shared Python. |
| `packaging/linux/qualify_omni_placement.py` | 176 | Omni placement planning against live GPUs. |
| `packaging/linux/qualify_vme_project_ingress.py` | 277 | VME project persistence through the ingress. |

### packaging/linux/ — data folders

| File | Lines | What it does |
|---|---|---|
| `packaging/linux/requirements/` (21 files) | 1-538 each | Exact pin locks `qualified-*-cp314.lock` (core 29, foundation 538, creative-libraries 92, comfy-stack 56, ...) and older `*-candidates.txt` lists. `qualified-core-cp314.lock` is the constraint for the AR install in `setup.sh:266`; locks are also shipped as package data (`pyproject.toml` data-files). |
| `packaging/linux/adapted-wheel-specs/` (15 files) | 17-616 each | Specs and patches for AR-adapted wheels (breeze-tts, qwen-tts, zipvoice, hume-tada, linacodec, audex) and metadata-only fixes (vllm-omni, moshi, ace-step, stable-audio-tools). |
| `packaging/linux/component-pack-specs/` (14 files) | 17-81 each | `tts.*.json` inputs for `prepare_hf_component_pack.py`. |
| `packaging/linux/__pycache__/` (16 files) | binary | Stale byte code (cpython-313 and -314); stripped from staged builds by `build-portable.ps1:324-338`. |

### packaging/windows/ (run on Windows)

| File | Lines | What it does |
|---|---|---|
| `packaging/windows/build_native_host.ps1` | 77 | CMake/VS 2022 build and ctest of `native/windows_host`, pinned webview commit, writes `build/windows-host/native-host-build.json` with source and output hashes. |
| `packaging/windows/native_source_identity.ps1` | 71 | Shared helpers: plain-path (no reparse point) checks, file hashes, `Assert-NativeBuildIdentity` against the host build receipt. |
| `packaging/windows/portable_source_refresh.ps1` | 394 | Validates the reviewed, hash-bound inputs of a source refresh or dependency update (`Read-PortableQualifiedBaseInputs`, `Copy-PortableRefreshSource`); no WSL work. |
| `packaging/windows/portable_dependency_update.ps1` | 33 | `Read-PortableDependencyUpdate`: maps dependency-update parameters onto the shared reader. |
| `packaging/windows/update_application_source.ps1` | 91 | Manual Prepare/Apply/Recover of a source update into the stopped app's distro via `update_application_source.py`. |
| `packaging/windows/prepare_runtime_replacement.py` | 390 | Prepares (and with `--apply` triggers) the guardian plan that moves an installation to a finished build folder. |
| `packaging/windows/promote_qualified_generation.ps1` | 177 | Promotes a qualified generation from `build/portable` with evidence from `docs/qualification`, keeping a rollback copy (header read only). |
| `packaging/windows/qualify_portable_candidate.ps1` | 754 | Imports a candidate rootfs into a temporary distro and runs the Relocated / Fresh / Mixed qualifiers (`qualify_relocated_backend.py`, `qualify_fresh_portable.py`, `qualify_rootfs_component_candidate.py`), then unregisters it. |
| `packaging/windows/qualify_guardian.py` | 569 | No-UI qualification of the compiled guardian and replacement path. |
| `packaging/windows/qualify_real_envelope_replacement.py` | 348 | Switches the six-file envelope between two real generations and rolls back, in a confined fixture. |
| `packaging/windows/guardian_fixture.rs` | 115 | Test-only fake runtime used by guardian qualification. |
| `packaging/windows/update_stopped_guardian.py` | 241 | Maintenance replacement of `AgentRocko.exe` (outside the six-file envelope) on a stopped installation, with journal and backup. |
| `packaging/windows/copy_portable_instance.ps1` | 119 | Makes an independent copy from the published inventory (`release-info/package-files.json`) with a new name, port and distro; never copies accounts, models or state. |
| `packaging/windows/configure_network_access.ps1` | 185 | Adds/removes a `netsh portproxy` rule for LAN access; called from `src/agent_rocko/server_access.py:262`. |
| `packaging/windows/prepare_model_storage.ps1` | 200 | Creates an empty `storage/models.vhdx` or `storage/runtimes.vhdx` (default max 1024 GiB) inside the installation. |
| `packaging/windows/manage_model_storage.ps1` | 304 | Elevated Prepare / PrepareRuntime / Attach / Detach of the storage disks; called by the guardian (`elevation.rs:90`, `model_volume.rs:63`). |
| `packaging/windows/migrate_model_storage.ps1` | 203 | Inspect / Preflight / Copy / Verify / Activate / Abort / CleanupOriginals for moving model or runtime data onto its disk. |
| `packaging/windows/model_storage_instance.ps1` | 18 | Reads this copy's distro name from `guardian-state/wsl-distro.guard`, else `app.json`. |
| `packaging/windows/runtime_storage_guardian.ps1` | 88 | Read-only admission check (guardian status) before moving runtimes. |
| `packaging/windows/runtime_backup.ps1` | 254 | Offline Backup / Verify / StageRestore of the distro image (tar or vhd). |
| `packaging/windows/__pycache__/` (2 files) | binary | Stale byte code. |

### .github/workflows/ and root files

| File | Lines | What it does |
|---|---|---|
| `.github/workflows/linux-foundation.yml` | 44 | CI on push/PR: Python 3.10 and 3.13 on ubuntu-latest, `pip install -e .[test]`, product validate, ruff, full pytest, build a wheel. Does not build the image. |
| `pyproject.toml` | 73 | Package `agent-rocko` 0.1.0, 5 pinned core dependencies, extras (claude, browser, test), console scripts, package data and data-files (config, contracts, locks). Its dependency fields are a guard: a change forces a runtime build (`update_application_source.py:501`). |
| `.gitattributes` | 1 | `*.md whitespace=-blank-at-eol`. |
| `.ignore` | 9 | Search-only exclusions (artifacts/qa, cache, guardian-state, state, ...). |

### One-level listings of the data folders

| Entry | What it is | Produced by |
|---|---|---|
| `build/portable/AgentRocko-0.1.0-20261116-194045/` | The one retained build generation (full portable folder) | `build-portable.ps1:51` |
| `build/portable-work/` (empty) | Temporary WSL import roots of build distros | `build-portable.ps1:52-53`, removed in `finally` |
| `build/qualification/`, `build/qualification-work/` (empty) | Qualification outputs and work folders | `prune-build-artifacts.ps1:16`; writers not traced (not verified) |
| `build/windows-host/` | CMake build of the native host, holds `Release/AgentRockoRuntime.exe`, `_deps/.../webview.dll`, receipt | `build_native_host.ps1` |
| `build/test-wheels/`, `build/tmp/` (empty) | Not traced (not verified) | — |
| `linux/rootfs.tar.gz` (2,141,798,400 bytes, 16 Nov) and `linux/rootfs.setup_hash` | This installation's installed Linux archive; link count 2, so it is hard-linked with another copy, most likely the build generation above (partner not verified) | `build-portable.ps1:508-519` then the guardian switch |
| `storage/models.vhdx` (1,045,660,958,720 bytes), `models.guard`, `models.pending.json` | Model disk (user data: downloaded weights) and its guard/pending files | `prepare_model_storage.ps1` |
| `storage/runtimes.vhdx` (154,388,135,936 bytes), `runtimes.guard`, `runtimes.pending.json` | Runtime disk (installed software, not a cache per `runtime_storage.py:3-4`) | `prepare_model_storage.ps1 -VolumeKind runtimes` |
| `storage/create-*.diskpart` (4 files) | diskpart scripts left from disk creation | `prepare_model_storage.ps1` / `manage_model_storage.ps1` (not verified which) |
| `storage/working-volumes/` (empty) | Working volumes folder | Not traced (not verified) |
| `releases/` (empty) | Intended release output | No writer found in `packaging/` |
| `cache/EBWebView`, `cache/cargo`, `cache/inference/vllm` | WebView2 browser profile of the host, Cargo cache, an old vLLM cache | Host / cargo / inference (writers not traced) |

## Connections

- Called by: the Rust guardian (`native/windows_guardian`) compiles in `update_application_source.py`, `import_completeness.py`, and the Python modules `catalog_overlay.py`, `source_tree_identity.py`, `engine_source_updates.py`, `runtime_storage.py`, `storage_archive.py` (`application_source.rs:17-28`, `first_import.rs:107`, `main.rs:1672-1674`, `runtime_volume.rs:37-38`) and calls `manage_model_storage.ps1`, `model_volume.py`, `stop.sh`. The native host runs `setup.sh` and `start.sh` through `app.json`. In the app, `application_source_update.py` and `production_self_build.py` use the source updater; `server_access.py` calls `configure_network_access.ps1`; `rootfs_component_lifecycle.py:53` names `packaging/build-portable.ps1` as the builder of optional-rootfs requests.
- Calls: `agent_rocko.product_registry`, `installed_runtime`, `python_environment_use` (from `start.sh`), `shared_dependency_graph` and `rootfs_component_lifecycle` (from `assemble_shared_python_graph.py`, `publish_first_use_qualification.py`), `installed_product_replacement` (from `prepare_runtime_replacement.py`, `qualify_guardian.py`), `first_use_qualification`, `optional_components`. Those modules belong to other chapters: the optional component and rootfs lifecycle chapter, the guardian chapter, and the Python environment / payload home chapter.
- Runs as: PowerShell scripts and `prepare_runtime_replacement.py` on Windows; `setup.sh`, `start.sh`, `stop.sh` and the helpers as root inside the distro with `/usr/local/bin/python3.14 -I`; `/opt/app` inside the distro is a symlink to the Windows installation folder made by the native host (`native/windows_host/src/main.c:827-839`).

## How the image is built

Steps, in order (all in `packaging/build-portable.ps1` unless noted):

1. Input checks for the refresh/dependency modes and the optional exact `RootfsBuildRequest` (`:21-40`, `:67-168`): request shape, builder id, lock hashes, at most 32 Python groups.
2. Native host build `windows/build_native_host.ps1` (`:223-229`), skippable with `-ReuseNativeHost`. Uses CMake FetchContent for webview unless offline sources are given; runs ctest.
3. Guardian build with `cargo build --release --locked` (`:238-243`).
4. Staging copy of the source tree (`:258-338`).
5. `wsl --import` of the Ubuntu base archive (`:409`).
6. `setup.sh` in the build distro (`:421-466`): apt packages with pinned FFmpeg and checksum-checked binaries; CPython 3.14.7 compiled from source with `--enable-optimizations --with-lto` and `make -j` up to 8 (`setup.sh:194-217`); AR wheel install against the core lock; Node; optional shared groups; Chromium; first checkpoint; build packages purged.
7. Verification and cleanup (`:476-495`), including the model-free check.
8. `wsl --export` to `linux/rootfs.tar.gz` (`:508-516`), refused if under 10 MB.
9. Manifest, receipts and guardian bootstrap (`:518-626`), with a 300-second health wait (`:617`).

What goes in the base image: Ubuntu 24.04 base, the runtime apt packages (`setup.sh:79-113`), AR's own CPython 3.14.7, AR and its core pinned dependencies, Node, Chromium headless, the installed source copy under `/usr/local/share/agent-rocko/source`, and (only when a build request names them) shared Python groups.

What is kept out: model weights and model stores (`assert_model_free_image.py`, `distro-build.json` content policy); installer payloads `config/product/native-artifacts/*.tar.gz`, `python-wheels/*.whl`, `component-pack-assets/*.blob|*.npy` (`setup.sh:232-237`, served later by `src/agent_rocko/payload_home.py`); build toolchain (purged and checked, `setup.sh:315-323`); engine Python environments (built later by uv on the runtimes disk, `python_environment_use.py` docstring); optional components (installed later under `/var/lib/agent-rocko/components/runtime`, on the runtimes disk per `runtime_storage.py:21-28`).

Size and time: the scripts give no durations. The only figures are the CPU cap (half the host's logical processors, between 2 and 8, `:378-390`), the 10 MB lower bound on the export, and the current archive size of about 2.14 GB compressed (from the `linux/` listing). Compiling Python with LTO and the apt/pip downloads are the slow parts by inspection (not measured).

## The layers and volumes

| Piece | Where | Kind | Created by |
|---|---|---|---|
| Six-file envelope: `AgentRockoRuntime.exe`, `webview.dll`, `app.json`, `artifact-manifest.json`, `linux/rootfs.tar.gz`, `linux/rootfs.setup_hash` | installation root | Replaceable product files; old ones kept in `guardian-state/backups/<transaction>` on a switch | `build-portable.ps1:565-572`, switched by the guardian |
| Guardian `AgentRocko.exe` | installation root | Product file outside the envelope | `build-portable.ps1:265`; replaced by `update_stopped_guardian.py` |
| Running distro disk | `guardian-state/wsl-generations/generation-N` (per `update_application_source.ps1:33-38`) | Holds the installed system and `/var/lib/agent-rocko` state: user data (conversations, settings, accounts) unless moved to a volume | Guardian import (`main.rs:2008`) |
| Installed application source | `/usr/local/share/agent-rocko/source` and site-packages in the distro | Product code; changed in place by the source updater | `setup.sh:221-267`, `update_application_source.py` |
| Application checkout | installation folder `src/`, `config/`, `contracts/`, `engines/`, `packaging/`, `native/` | Source the startup sync reads | Copied by the build (`build-portable.ps1:283-306`) |
| Runtimes disk | `storage/runtimes.vhdx` | Installed software: components, component releases, SDK runtimes, managed tools, TTS cache, native artifacts, Python environments (`runtime_storage.py:21-28`). Docstring: "never a disposable cache" | `prepare_model_storage.ps1 -VolumeKind runtimes`, data moved by `migrate_model_storage.ps1` |
| Models disk | `storage/models.vhdx` | User data: models, content, Hugging Face cache, pack downloads and views (`runtime_storage.py:29-33`) | `prepare_model_storage.ps1`, attached by `manage_model_storage.ps1`, verified by `model_volume.py` |
| State on Windows | `guardian-state/` | Guardian state, plans, backups, logs | Guardian |
| Build output | `build/` | Disposable (git-ignored); pruned by `prune-build-artifacts.ps1` | `build-portable.ps1`, `build_native_host.ps1` |

## What can be changed without any rebuild

- Application source under `src/`, `contracts/`, engine source trees, and the editable or catalog config files (`api-examples-v1.json`, `application-services.json`, `optional-components.json`, `inference-fleet-presets.json`): synced on every start by the guardian (`application_source.rs:262`) through `update_application_source.py` (`plan` `:496`, `apply` `:882`), or installed by self-build through `application_source_update.py`. Changes to `pyproject.toml` package data only are allowed (`:523-536`). A new top-level package under `src/` is refused (`:336-337`).
- Python dependencies for engines: built and selected as uv environments on the runtimes disk from the one set lock, with no image change (`src/agent_rocko/python_environment_use.py:511` `Activation`, wired at `cli.py:2010-2022`).
- Optional components, CLIs, runtimes: installed under the runtimes-disk roots (`runtime_storage.py:21-28`); installer payloads come from the payload home (`payload_home.py`). The install code is mapped in another chapter.
- Models: managed content on the models disk (`prepare_*_content.py`, component packs, `migrate_model_storage.py`).
- Guardian exe: `packaging/windows/update_stopped_guardian.py`, no image build (but a cargo build of the guardian).
- Native host exe: a new host can be built and switched as part of the envelope; the switch itself needs no image build, but `build-portable.ps1` only produces an envelope together with a rootfs export (not verified whether another path switches only the host).

## What needs a rebuild, and how much

- Any change under `packaging/linux`, `packaging/windows` or `native/`, or to dependency fields of `pyproject.toml` or `config/product/shared-python-graph.json`: refused by the source updater with "use a runtime build" (`update_application_source.py:507-546`). For `packaging/linux` that means a new rootfs, because the installed copies of `setup.sh`, `start.sh` and the helpers live in the image.
  - Smallest path, source only: `refresh-portable-source.ps1` → `build-portable.ps1 -SourceRefresh`. It imports the previous qualified `linux/rootfs.tar.gz` instead of the Ubuntu base (`:60`), reuses the qualified native binaries (`:61-64`), and runs `setup.sh` offline with `--no-index --no-deps` (`setup.sh:59-64`, `:256-262`). No Python compile, no downloads, but still a full import, export and re-compression of the whole archive.
  - Dependency change: `build-portable.ps1 -DependencyUpdate` imports the qualified base and reuses its Python (`AR_REUSE_QUALIFIED_PYTHON=1`, `:437-440`), adding the requested groups. Also a full export.
  - Both modes need many reviewed hash inputs (`refresh-portable-source.ps1:3-18`); there is no in-app caller (`prepare_builder_handoff` at `rootfs_component_lifecycle.py:879` has no caller in `src/agent_rocko`).
- Change to the Python version, apt package list or base OS: full build from the Ubuntu base (`build-portable.ps1` with no mode); `setup.sh` refuses to change these on an existing install (`:147-150`, `:167-171`).
- Change to `update_application_source.py`, `import_completeness.py`, or the `src` modules compiled into the guardian (`catalog_overlay.py`, `source_tree_identity.py`, `engine_source_updates.py`, `runtime_storage.py`, `storage_archive.py`): a guardian rebuild (cargo) and guardian replacement, because the guardian carries its own copy (`application_source.rs:17-28`, `main.rs:1672-1674`). The source sync would deliver the new `src` copy into the distro while the guardian still runs the old embedded one.
- Change to `native/windows_host`: host rebuild (`build_native_host.ps1`); today it is shipped only through a full `build-portable.ps1` run.
- No path rebuilds only a layer of the archive: every rebuild ends in one whole `wsl --export` of the full filesystem. The layered download plan in `packaging/distribution/` is a draft not used by the build (`distribution/README.md`).

## Making a release

1. Build: `build-portable.ps1` → `build/portable/AgentRocko-0.1.0-<stamp>`.
2. Qualify: `windows/qualify_portable_candidate.ps1 -Mode Relocated|Fresh|Mixed` imports the archive into a temporary distro and runs the Linux qualifiers; evidence goes under `docs/qualification` (`:147`). `qualify_guardian.py` and `qualify_real_envelope_replacement.py` test the guardian and envelope switch.
3. Promote / publish: `windows/promote_qualified_generation.ps1`; `publish_first_use_qualification.py` adds `rootfs-component-first-use.json` and the public inventory `release-info/package-files.json` (`portable_inventory.py`); `finalize_portable_release.py` clears `PREPARING.txt` after a fresh native first start.
4. Prune: `prune-build-artifacts.ps1 -Apply` (keeps 2 generations); `prune-developer-caches.ps1 -Apply`.
5. Copies: `Create another copy.cmd` → `copy_portable_instance.ps1` copies only inventoried files and gives the copy its own name, port and distro.
6. A clean machine needs 64-bit Windows with WSL2, the WebView2 runtime, and a GPU driver for GPU features (`distro-build.json` `host_prerequisites`). Creating storage disks needs one elevated step (`manage_model_storage.ps1`). The one-file setup (`AgentRockoSetup.exe`, `distribution/release_manifest.py`) is draft; `releases/` is empty.

## Portability

- Paths derived from the installation: almost every Windows script resolves its root from `$PSScriptRoot` (`build-portable.ps1:16`, `update_application_source.ps1:12`, `prepare_model_storage.ps1:14`, `migrate_model_storage.ps1:9`, `runtime_backup.ps1:16`, `copy_portable_instance.ps1:13`); Linux paths are fixed inside the distro (`/usr/local/...`, `/var/lib/agent-rocko`), which moves with it; `/opt/app` is a symlink to wherever the folder is; the build converts the stage path to `/mnt/<drive>/...` from the actual drive (`build-portable.ps1:414-416`); per-copy distro names come from `guardian-state/wsl-distro.guard`.
- Confirmed hard-wired: `packaging/build-portable.ps1:41` `$templateRoot = 'E:\linux\template\app'`. The Ubuntu base archive is read from a fixed E: path outside the installation; a build on another drive or machine fails at `:232`.
- Confirmed: build defaults `distro = 'linbox-Agent_Rocko'` in `artifact-manifest.json` (`:553`) and the guardian bootstrap (`:603`) unless `instance.ini` is present.
- Suspected C: use: `build-portable.ps1:239` runs `cargo` without setting `CARGO_HOME`, so crate downloads go to the user profile unless the environment sets it (a `cache/cargo` folder exists, so it may be set elsewhere; not verified). `build_native_host.ps1` relies on CMake FetchContent into `build/windows-host/_deps` (on E:), fine. `publish_first_use_qualification.py:43` uses the default temp folder (small JSON only).
- Large data placement: build distro import roots, staging and export all go under the repository's `build/` (`Assert-UnderBuild`, `:199-205`). The Python compile happens in `/tmp` inside the build distro, whose disk is in `build/portable-work`.
- `HKCU:\...\Lxss` registry reads (`update_application_source.ps1:31`, storage scripts) find the distro's folder; that is per user, not a path.

## Where its data lives at run time

- In the distro: `/usr/local/share/agent-rocko/source` (installed source), `/usr/local/share/agent-rocko/rootfs-component-build-request.json` and `shared-python-graph-build.json` (image identity), `/etc/agent-rocko-build-id`, `/etc/agent-rocko-release`, `/var/lib/agent-rocko` (state; user data), `/var/lib/agent-rocko/application-updates/{pending.json,active.json,bundles/}` (update journal), `/var/lib/agent-rocko/model-storage.json`, `runtime-storage.json`, `resources/config.json`, `resources/global.sqlite3`, `repository-slice.json`, `/var/cache/agent-rocko` (cache), `/run/agent-rocko` (pid, lock, instance id; disposable), `/var/log/agent-rocko`.
- On Windows: `guardian-state/` (`active.guard`, `pending.guard`, `safe-mode.guard`, `instance.lock`, `wsl-distro.guard`, `wsl-generations/`, `backups/`, `requests/`), `storage/*.vhdx` and their guard and pending files, `release-info/`.

## Settings and switches

- `build-portable.ps1` parameters: `-StageOnly`, `-KeepBuildDistro`, `-ReuseNativeHost`, `-PythonGroups`, `-RootfsBuildRequest` + `-RootfsBuildRequestFileSha256`, `-SourceRefresh`, `-DependencyUpdate` (`:2-13`).
- `setup.sh` environment: `AR_SOURCE`, `AR_IMAGE_BUILD`, `AR_SOURCE_REFRESH`, `AR_REUSE_QUALIFIED_PYTHON`, `AR_PYTHON_GROUPS`, `AR_ROOTFS_COMPONENT_BUILD_REQUEST`, `AR_PYTHON_VERSION` (must be 3.14.7) (`:11-48`, `:137-140`).
- `start.sh` environment: `AR_STATE_ROOT`, `AR_CACHE_ROOT`, `AR_RUN_ROOT`, `AR_LOG_ROOT`, `AR_CHECKPOINT`, `AR_HOST`, `AR_PORT`, `AR_BUILD_ID`, `AGENT_ROCKO_EXPECTED_BUILD_ID`, recovery handoff variables, `AR_ENABLE_MODEL_HARNESS`, `AR_HARNESS_*_TRANSPORT`, `AR_HARNESS_POOL_PROVIDER_SLOTS`, `AR_ENABLE_EMBEDDED_ENGINES` (default 0), `AR_DISTRO_INSTANCE_ID` (`:11-27`, `:125-158`, `:220`).
- Update limits: `MAX_FILE` 16 MiB, `MAX_TOTAL` 256 MiB, `MAX_FILES` 20000 (`update_application_source.py:27-29`).
- Prune: `-KeepPortable` (default 2), `-KeepVisibleRollbacks` (default 1), `-Apply`.
- Storage: `prepare_model_storage.ps1 -MaximumGiB` (default 1024), `-VolumeKind models|runtimes`.
- `AR_PAYLOAD_HOME` (0 turns the payload home off; `payload_home.py` docstring).

## Tests

- `tests/packaging/`: about 38 files reference this area (storage helpers and migration, application source update and its Windows wrapper, source updater embedding in the guardian, first import, instance copy and inventory, native release publication, prune, runtime backup, harness settings start-up, resource configuration, rootfs component selection, source refresh envelope).
- `tests/foundation/`: about 34 files reference it (build-portable host reuse, small base build files, prepare runtime replacement, portable source refresh and dependency update, fresh/mixed qualifiers, Python set lock, distribution tools, JavaScript runtime, wheel adaptation).
- One UI test (`tests/ui/components-client.test.mjs`) mentions packaging. Counts from a filename search of `tests` for packaging script names; tests not read.

## Things that looked off

1. Confirmed: `packaging/build-portable.ps1:41` hard-wires the Ubuntu base at `E:\linux\template\app\linux\ubuntu-base.tar.gz`, outside the installation. This goes against the portable design.
2. Confirmed: the guardian compiles in `packaging/linux/update_application_source.py` and five `src/agent_rocko` modules (`application_source.rs:17-28`, `main.rs:1672-1674`, `runtime_volume.rs:37-38`). Editing those files in the checkout changes nothing at run time until the guardian is rebuilt and replaced. The source updater still syncs the `src` copies into the distro, so the two copies can drift. `application_source_update.py:38` puts the updater on the self-build safety list, but the build step is not mentioned there.
3. Confirmed: there is no partial image rebuild. Source-refresh and dependency-update modes reuse the old rootfs and Python, but always import, run setup and export the whole archive (`build-portable.ps1:409`, `:508`). The layered plan in `packaging/distribution/` is unused, and its README cites `2026-09-27-PORTABLE-DISTRIBUTION-PLAN.md` at the repository root, which is not there.
4. Confirmed: `.github/workflows/linux-foundation.yml:20` tests Python 3.10, but `pyproject.toml:9` says `requires-python = ">=3.11"`, so the 3.10 job's `pip install -e` should fail. CI also uses 3.13 while the product is pinned to 3.14.7.
5. Suspected: `packaging/windows/update_application_source.ps1:29-38` requires `app.json` distro `linbox-Agent_Rocko` and looks that name up in the registry. A second copy (distro from `wsl-distro.guard`, for example `linbox-Agent_Rocko_Release` from `packaging/linbox/instance.ini:4`) would be refused or would match the other installation. `model_storage_instance.ps1` handles per-copy names; this script does not.
6. Confirmed: `packaging/linux/distro-build.json` duplicates the package lists in `setup.sh:79-135` and is not read by it. They already differ: `libdb5.3`/`libgdbm6`/`libreadline8` there, versus `libdb5.3t64`/`libgdbm6t64`/`libreadline8t64` in `setup.sh`, and `bubblewrap` is only in `setup.sh`.
7. Confirmed: the release number `0.1.0` is fixed in `build-portable.ps1:51`, `:551`, `setup.sh:309`, and `start.sh:38` (`release-0.1.0` fallback build id); port 10190 is fixed in `build-portable.ps1:476`, `:554` and `setup.sh:353`.
8. Confirmed: `packaging/linux/__pycache__` (16 files) and `packaging/windows/__pycache__` (2 files) sit in the source tree. They are git-ignored and stripped by the build.
9. Suspected: `build-portable.ps1:239` runs cargo without a `CARGO_HOME` under E:, so crate downloads may land on C:.
10. Observed: the root envelope files (`AgentRockoRuntime.exe`, `app.json`, `artifact-manifest.json`, `webview.dll`, `linux/rootfs.tar.gz`) have link count 2, so they are hard-linked to another copy, most likely `build/portable/AgentRocko-0.1.0-20261116-194045`. Pruning that generation would not free the 2.1 GB. Partner not verified.
