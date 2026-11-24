# Agent Rocko: the codebase roadmap

Written 2026-11-23 by the orchestrator (Fable) from a read-only mapping of the checkout at `E:\AgentRocko`.

This is the entry page. It gives the whole picture in one read and points to nineteen chapter files in `docs/my_notes/codebase-map/`, one per area, where every source file is listed with what it does. Bugs found on the way are in `docs/my_notes/bugs.md`.

**To find one file fast:** search `docs/my_notes/AR-FILE-INDEX.md` for its name. It has one row per source file (909) with its chapter, line count and one-line description, plus 303 rows for files outside `src/`. It is generated from the chapters by `.team/tools/build_index.py`; regenerate it after changing a chapter, never edit it by hand. Line counts in the chapters and the index are one higher than the real count for files that end with a newline (a quirk of the inventory script).

**How far to trust it.** Nineteen workers each read one area and wrote its chapter; every one of the 892 code files under `src/` is named in a chapter (checked by script). I read the chapters' main claims and checked the ones marked **[checked]** against the code myself. Everything else is a worker's reading: good for finding your way, to be confirmed before acting on it. The chapters mark their own unverified lines "(from docstring)", "(from name)" or "(not verified)". Nothing was run: no tests, no builds, no look inside the live distro.

**Keeping it current.** The split of files into areas is reproducible: `python .team/tools/split_map.py` regenerates the inventory under `.team/out/map/`. When an area changes a lot, re-map that one chapter.

---

## 1. AR in one page

Agent Rocko is a Linux application that runs on Windows inside its own WSL distro, shipped as one portable folder.

- **On Windows** there are two small programs. `AgentRocko.exe` is the **guardian** (Rust): it owns the installation lock, imports and replaces the distro, attaches the two data disks, starts and watches the app, restarts it, rolls back a bad update, and enters safe mode after repeated failed starts. `AgentRockoRuntime.exe` is the **window** (C, WebView2): it runs the start scripts in the distro and shows the page once the guardian says the launch is ready.
- **In the distro** one Python server process (`python -m agent_rocko.cli serve`, listening on `127.0.0.1:10190`) is the whole application. Workflows, chat, the tool loop, the resource broker and the local-model fleet all live in that process as objects and threads. It starts child processes for the heavy things: inference engines, ComfyUI, the speech gateway, music workers, FFmpeg, downloads, builds, command-line tool jobs, the headless browser.
- **The page** is plain JavaScript files served as they are (no build step, no framework): 11 areas, 57 tabs.
- **Everything a caller can do** is one of 71 declared "capabilities" (`config/product/application-services.json`). The page, outside API clients, the OpenAI-compatible routes and the model's own tools all go through the same registry, assembled in `src/agent_rocko/cli.py:2829`. That one line range is the table of contents of the product.
- **Everything durable** about conversations, workflows and operations is append-only, hash-chained event streams in one store (`harness/events.sqlite3` under the state root), plus content-addressed blobs. Work survives a restart by replaying saved steps, never by calling a model or running a tool twice.

Size: about 496,000 lines in 908 source files under `src/` (610 Python modules flat in `src/agent_rocko`, 119 UI files, three small sibling packages), plus three Rust/C crates in `native/`, the build scripts in `packaging/`, and about 2,000 test files.

Two corrections to the picture I started with:
- **The image is not where the bulk lives.** The Linux image is about 2.1 GB compressed. The heavy software (engine runtimes, Python environments, components) is on a separate runtimes disk, and models are on a models disk. Both are outside the image and survive an image replacement.
- **The checkout is the installation.** The guardian reads `src/`, `contracts/`, `engines/` and `config/product` beside its own exe at every start and installs any difference into the distro. An edit in this folder goes live at the next start. There is no separate "install" step for an edit made here.

---

## 2. The folder, top level

| Entry | What it is | Kind |
|---|---|---|
| `AgentRocko.exe` | The guardian. Built from `native/windows_guardian`. | Product file |
| `AgentRockoRuntime.exe`, `webview.dll`, `app.json`, `artifact-manifest.json` | The window program and its files; the manifest lists the replaceable set and their hashes. | Product files (the "envelope") |
| `linux/` | `rootfs.tar.gz` (the Linux image, about 2.1 GB) and its setup hash. | Product file (envelope) |
| `src/` | **The application source.** `agent_rocko` (the app), `audiogen` (rule-based music), `tts_audio_core` (audio editor), `vme_core` (video render rules). | Active code |
| `engines/` | Engine source launched as separate processes: `comfy` (ComfyUI 0.20.1, unmodified, plus AR's bridge nodes), `omni` (adapted music/audio worker), `tts_server` (adapted speech gateway). | Active code |
| `native/` | `windows_guardian` (Rust), `windows_host` (C), `bootstrap` (a setup-tool prototype, not shipped). | Active code |
| `packaging/` | The build script, the Linux setup/start/stop scripts, the in-place source updater, storage and qualification tools. | Active code |
| `config/` | Catalogs and locks the code loads (`config/product`), plus about 9 GB of build payload (wheels, native archives, pack assets). | Active config + payload |
| `contracts/` | JSON schemas for the identity and message objects. Read only by tests; the Python validators are hand-written. | Active (tests) |
| `tests/`, `scripts/` | The test suite and four developer scripts. | Active code |
| `pyproject.toml` | Package definition, dependency pins, pytest settings. | Active config |
| `agent_rocko/`, `audiogen/`, `tts_audio_core/`, `vme_core/` (at the root) | Small stand-ins that load the real packages from `src/`. Not the code. | Shims |
| `storage/` | `runtimes.vhdx` (installed software) and `models.vhdx` (models and content), plus working volumes. | User data and installed software |
| `guardian-state/` | The guardian's state: locks, launch logs, `operations.jsonl` (start timings), backups, the WSL disk generations, and `application-source/` (the mailbox between the app and the guardian). | Installation state |
| `state/` | A state root dated October, from runs outside the distro. The live state is `/var/lib/agent-rocko` inside the distro (not verified which is in use). | Old state (to confirm) |
| `cache/` | WebView cache, cargo cache, inference cache. | Disposable |
| `build/` | Build output and staging. | Disposable |
| `releases/` | Empty. | — |
| `artifacts/`, `logs/`, `.recovery/` | Maintenance evidence, an old log, an old recovery checkpoint. | History |
| `docs/` | Decisions (57), foundation notes, plans, about 1,160 report files, 356 qualification records. `docs/my_notes` is this folder. | Notes |
| `shadow_auditor/`, `archive-2026-11-20-before-fresh-start/` | The earlier auditor's working files and the archive of 11-20. | Notes / archive |
| `website/` | The separate public site and manual for agentrocko.com. | Separate project |
| `README.md`, `01-…05-*.md`, `AGENTS.md` | Root documents. The README and `01`–`04` still link to files moved into the 11-20 archive. | Notes |
| `.claude/`, `.team/`, `.github/` | Agent role files and the search guard; the orchestrator's worker wrappers; one CI workflow. | Tooling |

Git is not a picture of the code: there is one commit, it tracks a few dozen files, and almost everything is untracked or modified.

Detail: `codebase-map/H-top-level-inventory.md`.

---

## 3. The pieces of an installation

| Piece | Where | Holds | Changed by |
|---|---|---|---|
| The envelope (six files) | installation root and `linux/` | Window program, manifest, the Linux image | A full or partial image build, switched by the guardian |
| The guardian | `AgentRocko.exe` | — | A cargo build, then `packaging/windows/update_stopped_guardian.py` |
| The running distro disk | `guardian-state/wsl-generations/generation-N` | The installed system and `/var/lib/agent-rocko` (conversations, settings, accounts, logs) | The guardian (import, replacement with data carried across) |
| Installed application source | `/usr/local/share/agent-rocko/source` and site-packages, in the distro | The code that is actually running | The source updater, in place |
| The checkout | `src/`, `contracts/`, `engines/`, `config/`, `packaging/`, `native/` beside the exe | The source the guardian syncs from | A person, a coder, or a self-build |
| Runtimes disk | `storage/runtimes.vhdx` | Components, engine runtimes, Python environments, CLIs, native builds | The component installers |
| Models disk | `storage/models.vhdx` | Models, content, the Hugging Face cache, pack downloads | The model hub and pack installers |

Inside the distro the paths are fixed (`/usr/local/...`, `/var/lib/agent-rocko`); they move with the image. On Windows every path is derived from the exe's own folder.

---

## 4. Start, stop, restart

The short version (full table with line numbers: `codebase-map/A01-start-stop-update.md`).

1. The guardian takes the installation lock, checks WSL ownership, recovers anything interrupted (an envelope switch, a source update).
2. It imports or replaces the distro if needed, attaches the two disks.
3. It compares the checkout with the installed source and applies any difference (section 5).
4. It starts the window program, which runs `setup.sh` then `start.sh` in the distro; `start.sh` starts the server.
5. The guardian polls `/api/runtime-identity` every 200 ms. When the server answers as this launch (and, after an update, with the expected source revision), the guardian writes `runtime-ready.guard` and the window navigates to the app.

- **A start fails** when nothing has moved for 7 minutes or 15 minutes pass in total, or the service or the window program dies.
- **While running**, a health probe every 10 seconds; three misses and the guardian asks the backend, then restarts.
- **Auto-restart** pauses 1, 2, 4, 8 seconds between tries. Three short runs in a row (configurable up to 5) put the installation in **safe mode**: the guardian stops trying, and the next start by a person gets one fresh try.
- **The app asks for a restart** by writing `restart.request` into `guardian-state/application-source`. The app and the guardian talk only through small files in that folder.
- **Every start is timed** in `guardian-state/operations.jsonl`.

---

## 5. How a change gets in

### No rebuild

| What changes | How it gets in | Code |
|---|---|---|
| Application source: `src/`, `contracts/`, `engines/`, the catalog files in `config/product` | Edited in this folder: installed by the guardian at the next start. Proposed by a self-build: sealed, checked, reviewed, then handed to the same installer. Either way a stopped-app transaction: every file hash checked before and after, old files backed up, a receipt written; the guardian accepts it only when the restarted server reports the new **source revision** (the SHA-256 of the update's manifest), and rolls back otherwise. | `native/windows_guardian/src/application_source.rs:262`, `packaging/linux/update_application_source.py:757` and `:882`, `src/agent_rocko/application_source_update.py:395` |
| A component, an engine runtime, a CLI | Installed on the runtimes disk as a journaled transaction with rollback. | `src/agent_rocko/component_transaction.py:721`, `optional_components.py` |
| Python dependencies for an engine | A new uv environment built beside the running one on the runtimes disk; used after a restart. | `src/agent_rocko/python_environment_use.py:511` |
| A model | Downloaded to the models disk, one process per file, with resume and hash checks. | `src/agent_rocko/model_hub.py` |
| The guardian exe | A cargo build and a replacement while stopped. No image build. | `packaging/windows/update_stopped_guardian.py` |

Limits of one source update: 16 MiB per file, 256 MiB in total, 20,000 files.

### Needs a rebuild

| What changes | What is rebuilt | Reused |
|---|---|---|
| Anything under `packaging/linux` (the scripts live in the image), or the app with nothing else new | The image, by `refresh-portable-source.ps1` → `build-portable.ps1 -SourceRefresh` | Starts from the last qualified image; no Python compile, no downloads |
| Core Python dependencies (`pyproject.toml` dependency fields, `shared-python-graph.json`, the shared `python.*` groups) | The image, by `build-portable.ps1 -DependencyUpdate` | The qualified base and its compiled Python |
| Python version, apt packages, base OS | The image, in full, from the Ubuntu base | Nothing |
| `packaging/windows`, `native/windows_host` | The window program (today only through a full build run) | — |
| `update_application_source.py` itself, or a module the guardian carries its own copy of | The guardian | — |
| A new top-level package under `src/` | Refused by the source updater | — |

Two honest limits of the design as built:
- **Every image rebuild ends in one whole export of the full filesystem.** The two lighter modes skip the slow steps, but nothing rebuilds only a layer. The layered-download tools in `packaging/distribution/` are a draft the build does not use.
- **The guardian has Python compiled into it:** its own copies of `update_application_source.py`, `import_completeness.py`, `catalog_overlay.py`, `source_tree_identity.py`, `engine_source_updates.py`, `runtime_storage.py`, `storage_archive.py`. Editing those files changes the copy in the distro at the next start but not what the guardian runs, until the guardian is rebuilt. The two can drift.

Detail: `codebase-map/P-image-build-packaging-release.md` (the build, the layers, making a release, portability).

---

## 6. The application, area by area

Each row is one chapter in `docs/my_notes/codebase-map/`. "Start at" is the first place to read.

| # | Area | What it does | Files / lines | Start at | Chapter |
|---|---|---|---|---|---|
| A01 | Start, stop, update | The chain in sections 4 and 5; `cli.py` (the composition root that builds every object at start) | 38 / 22,000 + `native/` | `native/windows_guardian/src/main.rs:2901` `run_guardian_inner`; `src/agent_rocko/cli.py:1667` onward | `A01-start-stop-update.md` |
| A02 | Components, installs, model hub | One catalog of 87 optional components; plan, confirm, journaled install with rollback; the model hub | 66 / 37,000 | `component_application_services.py:848`; `component_transaction.py:721` | `A02-components-installs-hub.md` |
| A03 | One model call | Route choice, the HTTP adapter for hosted and local servers, the live watch, retry, cooling, backup, the call record; endpoint setup and keys | 41 / 19,000 | `model_provider.py:1000`; `model_route_execution.py:332`; `model_failure_steps.py:62` | `A03-model-calls-endpoints.md` |
| A04 | Local models | The fleet that starts eight kinds of engine as child processes; LM Studio on the Windows side through its SDK | 29 / 18,000 | `inference_model_fleet.py:484`; `inference_model_worker.py:497` | `A04-local-models.md` |
| A05 | The CLIs | Claude (SDK), Codex and Grok as model routes: short read-only calls by default, or a whole job with their own tools in a sandbox on a private copy | 34 / 21,000 | `cli_job_runner.py:1741` `run_cli_job`; `gateway_cli_routes.py:287` | `A05-clis.md` |
| A06 | Harness, tools, permissions | The loop that runs a model with tools; the tool registry; cards, Full auto, per-stop switches; the event journal; 18 `*_authority` state machines | 71 / 49,000 | `mediated_model_tools.py:4292` `_run_budgeted`; `mediated_tool_execution.py:695`; `task_execution_authorization.py:1740` | `A06-harness-tools-permissions.md` |
| A07 | Chat, context, agents | A chat turn; building the model's context from the saved stream with checkpoints; notes memory; skills; web search and page reading | 33 / 11,000 | `orchestrator_application_services.py:2256` `chat_call`; `context_checkpoint.py:1118` | `A07-chat-context-agents.md` |
| A08 | Workflows | Plan, workers, reviewers, repair rounds, failure recovery, delivery back to the chat; the durable operation and agent graphs underneath | 57 / 37,000 | `orchestration_workflow.py:2923` `_drive`; `orchestrator_fabric.py:7680` | `A08-workflows-orchestration.md` |
| A09 | Self-build, workspaces | AR changing its own source (seal, three checks in a sandbox, review, hand to the installer); private project copies; publishing to git | 69 / 25,000 | `production_self_build.py:268`; `self_build_workspace.py:1139` | `A09-self-build-workspaces.md` |
| A10 | Resources | One broker (a shared database file) that admits every call, process, job and model load against a budget and a live host sample | 24 / 14,500 | `global_resource_broker.py:500` `admit`; `host_resource_pressure.py:612` | `A10-resources-memory.md` |
| A11 | Records, settings, state | The operation log and its search index; the two settings systems; artifacts and retention; the state-root map | 56 / 27,500 | `operation_debug_log.py:464`; `log_failure.py:328`; `harness_settings.py` | `A11-records-settings-state.md` |
| A12 | Pictures and voice | A private ComfyUI process; a speech gateway with one worker per voice model; 34 speech engines; transcription | 72 / 33,500 | `comfy_workflow_runtime.py:1571`; `tts_application_services.py:730`; `tts_engine_registry.py:58` | `A12-pictures-voice.md` |
| A13M | Music and audio | Model-based music through private workers (ACE-Step, Audio Lab, MiniMax, YuE2); rule-based music (`audiogen`, no model); joining audio with FFmpeg | 115 / — | `omni_application_services.py:2931` `handle_generic` | `A13M-music-audio.md` |
| A13V | Video, media, canvas | The video project and its FFmpeg compiler and render job; narrated-video recipe; finish-media tools; hosted image/video services; the canvas | 65 / — | `vme_render_runtime.py:1624`; `vme_ffmpeg_compiler.py:2861`; `creator_production.py:182` | `A13V-video-media-canvas.md` |
| A14U | The pages | The single-page app, how it is served and how the window reaches it | 122 / — | `ui/app.js:75` (`NAVIGATION`) and `:10299`; `ui/application-client.js:644`; `served_ui.py:169` | `A14U-pages-web-ui.md` |
| A14S | Server, API, browser, connectors | The HTTP server and the capability registry; tokens and scopes; optional LAN listener; headless browser control; six account connectors | 32 / — | `config/product/application-services.json`; `application_services.py:882`; `cli.py:2829` | `A14S-server-api-browser.md` |
| T | Tests and scripts | 1,815 Python test files (about 13,000 tests, 1,739 flat in `tests/foundation`), 175 Node tests for the UI, 22 browser replay scripts | about 2,040 | `tests/foundation/conftest.py`; `pyproject.toml:68` | `T-tests-and-scripts.md` |

Files that sit in one area by name but belong to another by what they do:
- `model_harness_runtime.py` (5,960 lines) is listed in A03; it is the spine of a chat turn (A07) and only partly about model calls.
- `orchestrator_fabric.py` (9,321 lines) and `orchestrator_application_services.py` are in A08; they also hold the chat front door, capsule management and the self-build door.
- `cli_job_fabric.py` (5,294 lines) is in A05; it also starts ComfyUI for job tools and carries the self-build author job.
- `production_learning.py` is in A13V by name; it records model-turn learning for the harness.
- `memory_cleanup.py`, `memory_maintenance.py`, `memory_usage.py` are in A10 by name; they are about the agent's notes memory, not RAM.
- `openai_compatibility.py` is in A03; it is AR serving `/v1/chat/completions` to outside programs, not AR calling a model.

---

## 7. What runs where

| Process | Started by | Where |
|---|---|---|
| Guardian `AgentRocko.exe` | A person, or Windows start-up | Windows |
| Window `AgentRockoRuntime.exe` | Guardian | Windows |
| The server (`agent_rocko.cli serve`): HTTP, chat, tool loop, workflows (threads), resource broker, local-model fleet manager | `start.sh` | Distro |
| Inference engines (vLLM, llama.cpp, SGLang, ExLlamaV3, NInfer, Strata, tqLLM, Magnitude), each on a private port 18500–18563 | Server | Distro |
| ComfyUI; the speech gateway and one worker per voice model; music workers; FFmpeg renders | Server | Distro |
| Command-line tool jobs (in a `bwrap` sandbox behind a filtering proxy); the Claude SDK worker | Server | Distro |
| Downloads, builds, environment assembly; the hosted-media worker; headless browser sessions | Server | Distro |
| The source updater `update_application_source.py` | Guardian, with the app stopped | Distro, as root |
| `windows_loopback_relay.py` (makes LM Studio reachable); a long-lived `powershell.exe` that reads Windows memory and CPU | Server, through WSL interop | Windows |
| LM Studio | A person. AR never starts it; it loads and unloads models in it. | Windows |

---

## 8. Where the data is

The state root in the distro is `/var/lib/agent-rocko`. The folders a person would most miss:

| What | Where (under the state root) | Notes |
|---|---|---|
| Conversations, workflows, operations, deliveries | `harness/events.sqlite3`, blobs in `harness/artifacts/` | Append-only, hash-chained |
| Harness settings (about 60 fields) | `settings/harness-settings.sqlite3` | Apply at the next start. Moved out of the models folder on 2026-11-23 (`settings_store_home.py`; `bugs.md` B4). [checked] |
| Saved endpoint routes | under `models/` | **In the models folder.** |
| Keys | an encrypted vault (`credentials`) | Not read for this map |
| The operation log | the log folder, rotated at 32 MiB, kept 7 days / 2,048 MiB by default | The search index beside it is disposable |
| Finished pictures, audio, video | the shared artifact store (`artifacts`) | Also the media library. Never deleted automatically |
| Video projects | `projects/vme` | |
| Resource leases | `resources/global.sqlite3` | Shared by all AR processes |
| Self-build candidates and sealed builds | `self-build/candidates`, `self-build/builds` | |
| The installed-source receipt | `application-updates/active.json` | Holds the source revision |
| Jobs of each engine | one SQLite file per owner under `jobs/` | |

Full table with owning modules: `codebase-map/A11-records-settings-state.md`, section "The state root".

---

## 9. Where to look when…

| Question | Go to |
|---|---|
| AR did not start, or restarted itself | `guardian-state/last-error.log`, `runtime-launch.log`, `operations.jsonl`; then `main.rs:2901` |
| An edit here did not go live | `guardian-state/application-source/` (results, `startup-check.log`); `update_application_source.py:496` `plan` for what is refused |
| A model call failed, stalled or switched route | `model_call_watch.py`, `model_failure_steps.py:62`, `model_route_cooling.py`, `chat_model_backup.py`; workflow steps: `workflow_failure_recovery.py` |
| A route's limits (context, time) | `route_limits.py`, `model_request_context.py`, `model_call_record.py` |
| A CLI job was cut, refused or produced nothing | `cli_job_watch.py` (the state machine and its limits), `cli_job_runner.py:1741`, `cli_job_fabric.py` (taking the result back) |
| A tool call was refused, or asked when it should not have | `mediated_tool_execution.py:695`, `task_execution_authorization.py:1740`, `task_workspace_authorization.py:117` |
| What Full auto covers | `task_execution_authorization.py:331` (the action tables), `:393-449` (the switches) |
| The safety list for self-builds | `application_source_update.py:30-52` |
| A workflow blocked, looped or never delivered | `orchestration_workflow.py:2923`, `workflow_completion_delivery.py:989` |
| Something could not get memory or a GPU | `global_resource_broker.py:500`, `host_resource_pressure.py:612`, `product_resource_policy.py:189` (the budget) |
| A local model would not load | `inference_model_fleet.py:1532` `load`, `inference_model_worker.py:1207`; LM Studio: `lm_studio_lifecycle.py` |
| A setting: where it is defined, saved, applied | `harness_settings.py`, `harness_settings_saved.py`, `packaging/linux/start.sh` (exports it at start) |
| Why a failure has no reason in the log | `log_failure.py:328`, `operation_debug_log.py:464` |
| Which route a page calls | `ui/app.js:10299`, then the route string in that page's module; server side `config/product/application-services.json` |
| A new capability or tool: where it is registered | `config/product/application-services.json`, `cli.py:2829`, `mediated_application_services.py:2710` |
| A picture, a voice clip, music, a video did not come back | A12 / A13M / A13V chapters, sections "…, end to end" |
| An install or download failed | `component_transaction.py:721`, `component_packs.py:2001`, `model_hub.py` |

---

## 10. Patterns that repeat across the code

- **`<area>_application_services.py`** is each area's door: it binds the area's code to its capabilities. Read it first in any area.
- **Plan, hash, confirm.** Installs, model loads, self-builds and git publication all return a plan with a digest and act only on a confirmed call that quotes it.
- **Durable operation, then effect.** A request is recorded as an operation before anything runs; after a possible effect with no saved result, the operation is marked indeterminate and never run again blindly.
- **`*_authority` modules** are pure state machines that own one decision or record. They do no I/O.
- **Version ladders.** Tool catalogs and permission tables are versioned and written out branch by branch, so a saved request keeps the tool texts it started with. Expect long `if version >= N` chains.
- **`legacy_api.py`** (3,472 lines) re-exports about 160 modules as a migration and qualification surface. Several workers found modules whose only importer is this file and tests (the shared-ingress group, `adapters/`, about 20 older `tts_*` modules, the preemption code). Treat "imported only by `legacy_api.py`" as probably unused, not proven: the Codex reviewer found `contract_spine/__init__.py:165` imports the ingress planner, so the full import graph has to be walked before removing anything.
- **Very large files** hold several jobs: `app.js` 11,062 lines, `orchestrator_fabric.py` 9,321, `model_harness_runtime.py` 5,960, `mediated_model_tools.py` 5,496 (one method of about 1,180 lines), `cli_job_fabric.py` 5,294.
- **Fixed numbers.** Most limits in the code are constants, some written twice in different files. Each chapter lists its own with file and line under "Fixed numbers" or "Limits".

---

## 11. Findings

Things the mapping turned up are in `docs/my_notes/bugs.md`, sorted by how sure they are: 6 that two readers confirmed (the Codex reviewer and I each read the code), 8 confirmed by one reader, 13 still open. Each chapter's own "Things that looked off" section has the full lists; most of those items have not been checked by anyone but the worker who wrote them.

The six confirmed twice, in one line each:
1. Harness settings can no longer be saved after revision 1024 (`harness_settings.py:22`, `:547`).
2. Under Full auto, the call after a grant's last allowed action fails the whole turn instead of telling the model (`mediated_tool_execution.py:716`, `task_execution_authorization.py:1993`).
3. One saved video render that cannot be reconciled stops the server from starting (`vme_render_runtime.py:807`, `cli.py:3036`).
4. Settings and endpoint routes sit in the models folder and are left out of the persistent-state backup when models are on their own disk (`storage_archive.py:26`, `runtime_storage.py:29`).
5. The drum kit name is ignored in MIDI music (`src/audiogen/midi/engine.py:143`).
6. `AgentRocko.exe` is not the guardian the manifest names (`artifact-manifest.json:404`).

The reviewer's full verdicts on 28 claims: `.team/out/map/codex-verify.md`.

---

## 12. Working in this repo: practical notes

- **The search guard** (`.claude/hooks/search_guard.py`) allows recursive Grep, Glob and `find` only when rooted at `src/agent_rocko`, `tests`, a crate under `native/`, or `docs/my_notes` (added 2026-11-23 at the user's request), or at one named file. Everything else in the repo is refused, including `packaging/`, `native/` itself, `docs/`, `engines/` and `src/audiogen`. Workers lost time on this; plain listing and reading named files works there.
- **Line endings.** In `src/agent_rocko/ui`, three files mix Windows and Unix endings: `app.js` (one line), `capsule-memory-panel.js`, `vme-beat-tools.js`. `app.css` is pure Windows endings in this checkout.
- **Tests.** `python -m pytest` from the repo root collects `tests/` only. The tests in `src/agent_rocko/self_build_tests` run only inside a self-build's sandbox, under `unittest`. The UI's Node tests have no runner script. No single machine can run every test (some need Linux, some Windows).
- **An installed copy wins.** The root `agent_rocko/__init__.py` prefers an installed package over the checkout, so a test run in the distro may test the installed code.
