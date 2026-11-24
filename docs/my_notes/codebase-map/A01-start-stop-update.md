# A01 Start, stop, restart and installing a source change

## In one paragraph

This area is the chain that turns a double-click on `AgentRocko.exe` into a running AR window, keeps AR running, restarts it when it fails or when AR itself asks, stops it cleanly, and installs a change to AR's own Python source into the live installation without rebuilding the Linux image. Three programs share the work: the Windows guardian (`AgentRocko.exe`, Rust) owns the installation, the WSL distro, the disks, health checks, restarts, rollback and "safe mode"; the Windows runtime host (`AgentRockoRuntime.exe`, C, WebView2) starts the server inside the distro and shows the UI window; the Python server inside the distro (`python -m agent_rocko.cli serve`) answers health and identity probes, and talks back to the guardian only through small files in one shared folder (`guardian-state/application-source`). A source change (an edit in this checkout, or a reviewed self-build candidate) is installed by a stopped-app transaction run by the guardian through a fixed Python helper, checked byte by byte, accepted only when the restarted server reports the new "source revision", and rolled back otherwise.

## How it works

Start (person double-clicks `AgentRocko.exe`):
1. `native/windows_guardian/src/main.rs:3436` `main_result` derives `install_root` from the exe's own folder and `state_root = install_root/guardian-state` (3437-3442), takes the per-installation lock `guardian-state/instance.lock` plus a named mutex (`GuardianMutex::acquire`, 239) and calls `run_guardian` (2809).
2. `run_guardian` runs the read-only WSL ownership check `wsl_owner.ps1` (2814-2821): the registered distro's `BasePath` must be this folder or one of its `guardian-state/wsl-generations/generation-*` folders.
3. `run_guardian_inner` (2901): consumes `clean-exit.guard` (`application_source::take_clean_exit`, 2904), recovers an interrupted envelope switch (`recover_incomplete`, 2905), handles safe mode (2908-2939), checks the port (`prepare_instance_port`, 2872), and recovers an interrupted source update (`application_source::recover`, 2944).
4. Loop per launch (2959): apply an armed envelope plan `guardian-state/pending.guard` (`apply_plan`, 2963-2968); make sure the WSL distro holds the active build (`ensure_wsl_generation`, 1981: first import from `linux/rootfs.tar.gz`, or a full Linux replacement with data archive and recovery backup); attach the model and runtime disks (`model_volume::prepare/attach`, `runtime_volume::attach`, 3031-3036).
5. Source check: `application_source::stage_startup` (`application_source.rs:262`) once per launch, then `apply_pending` (368). See the source-update section.
6. `launch_runtime` (2212) verifies the envelope hashes, writes `runtime-launch.guard` with a new launch id `launch-<ns>-<pid>`, sets the environment (build id, port, ready-file path, `AGENT_ROCKO_SOURCE_UPDATE_ROOT`, WSLENV) and spawns `AgentRockoRuntime.exe` with stdout/stderr to `guardian-state/runtime-launch.log`, inside a Windows job object (`runtime_job.rs`).
7. The runtime host (`native/windows_host/src/main.c:1955` `main`) reads `app.json` (402), starts WSL, checks the imported image's build id and first-use qualification (`initialize_guardian_image`, 171), opens the WebView2 window (`run_app_json`, 1424), runs `setup.sh` (which, for an existing install, runs `python -m agent_rocko.installed_runtime` and prints the installed `source_revision`), then `start.sh` (`guarded_start_command`, 155).
8. `packaging/linux/start.sh` (owned by the packaging map) refuses on an interrupted update (`pending.json`), checks the build id against the guardian's, takes `/run/agent-rocko/supervisor.lock`, writes `/run/agent-rocko/supervisor.pid`, then execs `run_service.py serve` → `agent_rocko.cli.main` (`src/agent_rocko/cli.py:1346`), which composes the distro runtime (`DistroRuntimeComposition.from_environment`, `cli.py:1672`), serves, and writes the state word "serving <launch>" (`cli.py:3067-3069`) before `serve_forever` (3070).
9. The guardian's `watch_readiness` (`main.rs:2437`) polls `GET /api/runtime-identity` (`health_ready`, 1522; answered at `src/agent_rocko/served_ui.py:2836`) until `build_id`, `instance_id` (this launch) and, when an update is in flight, `source_revision` all match. Then it writes `runtime-ready.guard` (2461); the host's `check_thread` (`main.c:1036`) waits for that file before it navigates the window to the app.
10. Ready: `application_source::accept` (3159) completes any source update, timings are logged (3164), and `monitor_ready_runtime` (2595) watches until exit, a pending replacement, a restart request, or a lost backend.

Stop: closing the window ends `run_app_json`; the host runs `bash /opt/app/packaging/linux/stop.sh` (`main.c:2116`), which SIGTERMs the supervisor and runs `python -m agent_rocko.cli distro shutdown` (`cli.py:1413`: writes "stopping" first, then `DistroRuntimeComposition.shutdown`). The host exits 0; the guardian records a clean exit (`record_exit`, 2786, which writes `clean-exit.guard`), detaches disks and terminates the distro (2831-2845).

Restart asked by AR: `src/agent_rocko/application_restart.py:71` `ApplicationRestart.request` waits for idle, closes admission, and writes `restart.request` ("restart <launch>" or "restart-check <launch>") into `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (`scan_page`, 103). The guardian's `take_restart_request` (`main.rs:2569`) takes it by rename, stops the runtime in place (disks stay attached) and loops (3248-3262).

## Where to start reading

- `native/windows_guardian/src/main.rs:2901` `run_guardian_inner` — the whole launch/restart/rollback/safe-mode loop in one function.
- `native/windows_guardian/src/application_source.rs:262` `stage_startup` and `:368` `apply_pending` — the guardian side of a source update.
- `packaging/linux/update_application_source.py:757` `Installation.prepare_startup`, `:882` `apply`, `:1026` `rollback` — the in-distro transaction (packaging map owns the file; this area depends on it).
- `src/agent_rocko/application_source_update.py:395` `ApplicationSourceUpdates.request` and `:619` `scan_page` — how a reviewed self-build candidate becomes a guardian request.
- `src/agent_rocko/installed_runtime.py:113` `verify_source_update` / `:137` `running_source_revision` — what "installed source revision" means at run time.
- `native/windows_host/src/main.c:1955` `main` and `:1424` `run_app_json` — the window, setup/start commands and the ready gate.
- `src/agent_rocko/application_restart.py:71` — AR asking for its own restart.
- `src/agent_rocko/distro_runtime.py:99` `DistroRuntimeComposition.from_environment` — the in-distro lifecycle composition used by serve and shutdown.

## Every file

### Python, in-distro lifecycle and identity (`src/agent_rocko`)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/__init__.py` | 12 | Package marker; deliberately exports nothing so importing the package does not build the product graph (from docstring). |
| `src/agent_rocko/__main__.py` | 8 | `python -m agent_rocko` → `cli.main` (from docstring). |
| `src/agent_rocko/cli.py` | 3177 | The server's command line: `serve` composes every service and serves HTTP (1668 onward, `serve_forever` 3070); `distro shutdown` (1413) is the in-distro stop used by `stop.sh`; also `product`, `operation`, `ui`, `remote-client` commands. Writes the "serving"/"stopping" state words. |
| `src/agent_rocko/distro_runtime.py` | 307 | `DistroRuntimeComposition`: builds the distro's state/run/log roots, instance id, cgroup and shutdown coordinator from `AR_*` environment (99); `shutdown`/`shutdown_with_retry` (247, 260). |
| `src/agent_rocko/distro_containment.py` | 1520 | Process containment registry over cgroup v2 and the `DistroShutdownCoordinator` (1256) that stops all participants in order (from docstring and class names). |
| `src/agent_rocko/resource_shutdown.py` | 102 | Shutdown participant that finalizes the global resource broker (from docstring). |
| `src/agent_rocko/private_worker_lifecycle.py` | 2348 | Registry for private worker processes and their internal listener leases (TTS gateway, MiniMax music, ComfyUI definitions) (from docstring). |
| `src/agent_rocko/process_identity.py` | 471 | Observes exact process incarnations (pid plus start time) on Linux and Windows, and signals only owned process groups (from docstring and names). |
| `src/agent_rocko/runtime_supervisor.py` | 1347 | Owns private engine processes (TTS etc.) for the single Linux runtime; reads `AR_PORT`, `AR_*_ROOT` (193-216) (from docstring, partly read). |
| `src/agent_rocko/runtime_limits.py` | 294 | Open-file limit, workload cgroup placement and CPU pinning for native engine processes (from docstring and names). |
| `src/agent_rocko/application_readiness.py` | 162 | Projects whole-product readiness (listener vs capability completeness) for `system.health` without calling handlers (from docstring). |
| `src/agent_rocko/harness_bootstrap.py` | 755 | Builds the model harness and global resource broker from environment at serve time; not really start/stop, it belongs with the model harness (from docstring and names). |
| `src/agent_rocko/server_access.py` | 329 | Optional HTTPS LAN listener next to the loopback UI/guardian port; reports whether Windows port forwarding is needed (`WSL_DISTRO_NAME`, 130) (from docstring, partly read). |
| `src/agent_rocko/product_source.py` | 55 | Resolves the canonical source tree; default `/usr/local/share/agent-rocko/source` (9, 29). |
| `src/agent_rocko/windows_loopback_relay.py` | 186 | Small TCP relay run by Windows Python (launched from `lm_studio_transport.py:96` via `wslpath -w`) so the distro can reach a Windows-loopback service such as LM Studio. Not part of start/stop. |
| `src/agent_rocko/host_network_wait.py` | 215 | Waits out a host network outage instead of failing over model routes (from docstring). Not part of start/stop; misgrouped. |
| `src/agent_rocko/start_change.py` | 959 | The "one-editor change" model tool (copy in, owner, worker, reviewers, workflow, run) (from docstring). Not part of start/stop; misgrouped by its name. |

### Python, talking to the Windows guardian

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/runtime_state_word.py` | 90 | Writes `runtime-state` ("serving <launch>" / "stopping <launch>") into `AGENT_ROCKO_SOURCE_UPDATE_ROOT` so the guardian can tell a crash from a Shut down without booting the distro. |
| `src/agent_rocko/application_restart.py` | 361 | AR-initiated plain restart: waits for idle (up to `WANT_SECONDS` 3600), closes admission, writes `restart.request`; withdraws it after `HONOUR_SECONDS` 60 if untaken (34-41). |
| `src/agent_rocko/guardian_options.py` | 96 | Reads `options.status` and writes `options.request` for the guardian's two options (approve once, start with Windows) (38, 75). |
| `src/agent_rocko/application_source_update.py` | 843 | Turns a reviewed self-build candidate into one exact source update: prepares the bundle through the guardian-supplied helper (`_helper` 258, `request` 395), writes `pending.guard` when AR is idle (`scan_page` 619-701), reads the guardian's result and notifies the asking task. Holds the G1 "safety paths" list (31-43). |
| `src/agent_rocko/installed_runtime.py` | 200 | Inside the distro: verifies the installed package RECORD byte by byte and the active source receipt (`main` 155, run by `setup.sh`); `running_source_revision` (137) supplies the revision for `/api/runtime-identity`. |
| `src/agent_rocko/source_tree_identity.py` | 184 | Dependency-free tree digest shared with the stopped source updater; the guardian embeds this file at compile time (`application_source.rs:27`). |
| `src/agent_rocko/startup_database_prefetch.py` | 109 | Best-effort page-cache warming of startup databases after `installed_runtime` passes (79). |
| `src/agent_rocko/installed_product_replacement.py` | 778 | Prepares a full portable-envelope replacement plan under `guardian-state/requests` and arms it as `guardian-state/pending.guard` (499-500, 692); the guardian applies it (`main.rs:1255`). Used by `production_self_build.py` and `rootfs_component_lifecycle.py`. |
| `src/agent_rocko/guardian_runtime.py` | 587 | Contained runtime restart controller for "independent self-build guardians" (from docstring). Only imported by `legacy_api.py`. |
| `src/agent_rocko/runtime_storage.py` | 291 | Identity, admission and bind-mounting of the separate runtime disk (`/var/lib/agent-rocko/runtime-storage.json`, mount under `/mnt/wsl/agent-rocko-runtimes-<id>`; 19, 118); `startup_status` (171) is called by `installed_runtime`. |
| `src/agent_rocko/runtime_migration_guard.py` | 105 | Quiesces component/SDK owners during a runtime-disk migration (from docstring). No importer in `src/agent_rocko`; covered by `tests/packaging/test_runtime_migration_guard.py`. Caller not found (packaging searches were blocked by the search hook). |
| `src/agent_rocko/payload_home.py` | 612 | One store for large built files (runtime packages, wheels, pack assets) outside the image; default folder derived from `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (131-140); `AR_PAYLOAD_HOME=0` turns it off (38, 110). |

### Python, rootfs and runtime component updates (hand over to the component installer map)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/rootfs_component_replacement.py` | 1585 | Plans a reviewed optional-component change that needs a new immutable rootfs (from docstring). |
| `src/agent_rocko/rootfs_component_lifecycle.py` | 2068 | Joins that plan to the portable builder contract, qualification evidence and the guardian envelope replacement; reconciles state after activation (from docstring). |
| `src/agent_rocko/rootfs_dependency_identity.py` | 181 | Byte identities of reviewed dependency lock files (from docstring). |
| `src/agent_rocko/mixed_rootfs_runtime.py` | 336 | Checks mixed-runtime dependency requirements; its `BUNDLED_SOURCE_RECEIPT_SCHEMA` line is required by engine source updates (`update_application_source.py:267-274`) (from docstring). |
| `src/agent_rocko/runtime_update_jobs.py` | 499 | One durable runtime check/update job for components (from docstring). |
| `src/agent_rocko/runtime_update_service.py` | 63 | Adds runtime-update actions to the components service (from docstring). |
| `src/agent_rocko/runtime_update_delivery.py` | 161 | Delivers runtime-update receipts to tasks through the delivery loop (from docstring). |
| `src/agent_rocko/runtime_update_inventory.py` | 263 | Cached upstream release metadata (from docstring). |

### `native/windows_guardian` (Rust, builds `AgentRocko.exe` and `agent-rocko-attach.exe`)

| File | Lines | What it does |
|---|---|---|
| `native/windows_guardian/Cargo.toml` | 32 | Crate `agent-rocko-guardian` (std only, no dependencies), extra bin `agent-rocko-attach`. |
| `native/windows_guardian/Cargo.lock` | 7 | Lock file. |
| `native/windows_guardian/build.rs` | 88 | Compiles the icon from `../windows_host/resources` and `resources/startup.rc` with the Windows SDK `rc.exe`. |
| `native/windows_guardian/resources/startup.rc` | 11 | Startup progress dialog resource. |
| `native/windows_guardian/src/main.rs` | 4089 | The guardian: argument dispatch (3436), envelope verification and replacement plans (1067-1457), WSL import/replacement (1981), launch (2212), readiness (2437), monitoring (2595), restart request (2569), safe mode (2734), status JSON (3310), bootstrap (3399). |
| `native/windows_guardian/src/application_source.rs` | 683 | Guardian side of source updates: startup check, apply, rollback, accept, results, skip fingerprint; embeds the Python helper (17-29). |
| `native/windows_guardian/src/source_fingerprint.rs` | 315 | Size+mtime fingerprint of checkout roots `src`, `contracts`, `engines`, `config/product` (13) so an unchanged start skips the source check. |
| `native/windows_guardian/src/startup_progress.rs` | 478 | "Stopped when it stops moving": quiet window 7 min, sampling every 15 s (33-40), helper ceiling 15 min (22); samples guest logs into `startup-progress.sample`. |
| `native/windows_guardian/src/backend_check.rs` | 517 | After health fails: `wsl --list --verbose`, then one read-only guest script, plus the state word, to decide "gone" vs "busy"; writes `backend-check.sample` (201). |
| `native/windows_guardian/src/backend_check.py` | 113 | The read-only guest script for that check (run/log files, /proc). |
| `native/windows_guardian/src/startup_status.rs` | 473 | Small modeless "Starting Agent Rocko" indicator and message boxes. |
| `native/windows_guardian/src/runtime_job.rs` | 84 | Windows job object so the runtime host's process tree dies with the guardian. |
| `native/windows_guardian/src/first_import.rs` | 177 | Resume receipt for a first WSL import, then identity initialisation; checks the Lxss `BasePath` equals the import folder (35). |
| `native/windows_guardian/src/initialize_import.py` | 79 | Embedded: validates extraction before giving a fresh image its build id. |
| `native/windows_guardian/src/wsl_recovery.rs` | 216 | Keeps a live Linux backup until a replacement passes health. |
| `native/windows_guardian/src/live_source_recovery.py` | 85 | Embedded: decides whether the live distro has source updates a pristine image lacks (so a full export is needed). |
| `native/windows_guardian/src/recovered_image.py` | 43 | Embedded: writes `/etc/agent-rocko-build-id` after a verified prior image is restored. |
| `native/windows_guardian/src/recover_catalog.py` | 278 | Embedded: data-only rollback of a component catalog transition (reads `rootfs-lifecycle/qualified`, 122). |
| `native/windows_guardian/src/archive_tail.rs` | 118 | Reads TAR headers only (never extracts). |
| `native/windows_guardian/src/model_volume.rs` | 179 | Optional `storage/models.vhdx` attach/detach via `packaging/windows/manage_model_storage.ps1` (63-113). |
| `native/windows_guardian/src/runtime_volume.rs` | 99 | Optional `storage/runtimes.vhdx`; refuses an app-disk fallback (11-18). |
| `native/windows_guardian/src/elevation.rs` | 502 | The Windows permission prompt for the disks, with Retry/Cancel and no time limit. |
| `native/windows_guardian/src/instance.rs` | 70 | Optional `instance.ini` next to the exe (name, distro suffix, port) for a second copy. |
| `native/windows_guardian/src/diagnostics.rs` | 136 | Log rotation and pruning of old rootfs backup links. |
| `native/windows_guardian/src/options.rs` | 334 | Approve-once and start-with-Windows options, `options.request` handling, the `--auto` loop and error box. |
| `native/windows_guardian/src/approve_once.rs` | 379 | Registers an elevated scheduled task and attach program under `Program Files\Agent Rocko` (317). |
| `native/windows_guardian/src/attach_core.rs` | 431 | The attach program's checks and work (reads only its admin-owned `attach.cfg`). |
| `native/windows_guardian/src/bin/attach.rs` | 11 | Entry for `agent-rocko-attach.exe`. |
| `native/windows_guardian/src/windows_seam.rs` | 249 | The one seam to Windows (schtasks, Program Files, prompts) for testability. |
| `native/windows_guardian/src/wsl_owner.ps1` | 17 | Read-only ownership preflight over HKCU Lxss. |
| `native/windows_guardian/src/replacement_tests.rs` | 470 | Tests: envelope replacement and rollback. |
| `native/windows_guardian/src/ownership_tests.rs` | 92 | Tests: installation lock / ownership. |
| `native/windows_guardian/src/startup_wait_tests.rs` | 441 | Tests: readiness loop end to end with a fake child. |
| `native/windows_guardian/src/restart_tests.rs` | 134 | Tests: AR-requested restart and the safe-mode notice. |
| `native/windows_guardian/src/options_tests.rs` | 522 | Tests: options against a stand-in Windows. |
| `native/windows_guardian/src/__pycache__/recover_catalog.cpython-313.pyc` | binary | Stray bytecode in the source tree. |

### `native/windows_host` (C, builds `AgentRockoRuntime.exe`; imported "Portable Linux in a Box" template)

| File | Lines | What it does |
|---|---|---|
| `native/windows_host/CMakeLists.txt` | 182 | Target `linux_template`, `OUTPUT_NAME AgentRockoRuntime` (125); fetches `webview/webview` at a pinned commit (60-64) and links it statically with `WebView2LoaderStatic`. |
| `native/windows_host/AGENT-ROCKO-BUILD.md` | 23 | Build via `packaging/windows/build_native_host.ps1`; output `build/windows-host/Release/AgentRockoRuntime.exe`. |
| `native/windows_host/README.md` | 503 | Upstream template README. |
| `native/windows_host/UPSTREAM-SOURCE.json` | 126 | Hashes of the imported template snapshot (origin `E:/linux/template`). |
| `native/windows_host/LICENSE` | 21 | MIT licence of the template. |
| `native/windows_host/resources/agent-rocko.rc`, `agent-rocko.ico` | 1, binary | Icon resource (also used by the guardian's build). |
| `native/windows_host/src/main.c` | 2305 | Host entry: single-instance mutex, WebView2 cache in `<exe>\cache` (1977-1986), job object, `app.json`, guardian image check (171), window and setup/start/check bindings (1424), stop on close (2110-2140). |
| `native/windows_host/src/compat.h` | 79 | Thread/mutex portability macros (from name). |
| `native/windows_host/src/gui/webview_gui.c` | 1689 | Template's general GUI (distro picker reads WSL distros from the registry, 1448) (partly from name). |
| `native/windows_host/src/gui/gui.h` | 14 | GUI header. |
| `native/windows_host/src/gui/storage.cpp`, `storage.h` | 86, 13 | WebView2 cache-only maintenance through CDP (`ar_storage_bind`). |
| `native/windows_host/src/bridge/service.c`, `service.h` | 346, 68 | Service manager: runs the start command in the distro and checks its health URL (`svc_register`/`svc_check`). |
| `native/windows_host/src/bridge/runtime_ready.h` | 15 | `ar_runtime_ready_file`: the ready file must name this launch (from name and use at `main.c:1045`). |
| `native/windows_host/src/bridge/imported_image.h` | 56 | Embedded Python that checks `/etc/agent-rocko-build-id` against the manifest (from use at `main.c:186`). |
| `native/windows_host/src/bridge/instance_config.h` | 34 | Parses the instance name/distro/port passed by the guardian (from use at `main.c:2010`). |
| `native/windows_host/src/bridge/http_bridge.c`, `.h` | 427, 37 | HTTP bridge between WebView and distro (from name). |
| `native/windows_host/src/bridge/fs_bridge.c`, `.h` | 496, 61 | File bridge (from name). |
| `native/windows_host/src/bridge/pipe_bridge.c` | 53 | `bridge_exec`: run a command through the backend. |
| `native/windows_host/src/bridge/provision.c`, `.h` | 168, 42 | Runs a provisioning recipe step by step (from code start). |
| `native/windows_host/src/bridge/bridge.h`, `json_escape.h`, `shell_escape.h` | 21, 41, 44 | Small helpers. |
| `native/windows_host/src/linux/wsl_backend.c` | 694 | WSL2 backend: `wsl.exe -d <distro> -- bash` sessions, import (338). The one AR uses. |
| `native/windows_host/src/linux/detect.c`, `.h` | 192, 14 | Backend detection and error strings. |
| `native/windows_host/src/linux/backend.h`, `backend_types.h` | 65, 148 | Backend interface. |
| `native/windows_host/src/linux/qemu_backend.c`, `qemu_backend_posix.c`, `qemu_ssh_capture.h`, `whpx_backend.c`, `tinyemu_backend.c`, `native_backend.c`, `stub_backend.c` | 477, 444, 171, 1617, 528, 176, 74 | Other template backends (QEMU, WHPX, TinyEMU, native, stub); the guardian path requires WSL2 (`main.c:175`). |
| `native/windows_host/tests/*` (5 files) | 18-119 | CTest programs: instance config, QEMU capture, service readiness, HTTP health probe. |

### `native/bootstrap` (C, builds `AgentRockoSetup.exe`, a prototype setup tool)

| File | Lines | What it does |
|---|---|---|
| `native/bootstrap/README.md` | 37 | Describes `check`, `install --source URL`, `verify`; "the product build does not include this yet". |
| `native/bootstrap/CMakeLists.txt` | 41 | Target `agent_rocko_setup`, `OUTPUT_NAME AgentRockoSetup` (29). |
| `native/bootstrap/agent-rocko-setup.manifest` | 25 | UTF-8 code page and long paths. |
| `native/bootstrap/src/setup_main.c` | 374 | Command dispatch (from name). |
| `native/bootstrap/src/setup_checks.c` | 95 | Machine check (Windows build, virtualization, WSL, WebView2, space) (from README). |
| `native/bootstrap/src/setup_http.c` | 177 | HTTPS download with resume (from README). |
| `native/bootstrap/src/setup_index.c` | 178 | Parses `release.index` (from name). |
| `native/bootstrap/src/setup_util.c`, `setup.h` | 184, 82 | Helpers. |
| `native/bootstrap/tests/setup_index_test.c` | 66 | Index parser test. |

### Installed host files at the repo root

| File | What it is |
|---|---|
| `AgentRocko.exe` | The guardian (`native/windows_guardian`). SHA-256 `41BB94...24FE`. Not in the replaceable envelope. |
| `AgentRockoRuntime.exe` | The runtime host (`native/windows_host`). SHA-256 matches `artifact-manifest.json` `windows_runtime_host_sha256` (`bc6009...a607`). |
| `webview.dll` | Listed in the envelope. CMake links webview statically (`CMakeLists.txt` 60-94), so this DLL may be an upstream template leftover (not verified). |
| `app.json` | Host config: name/title "Agent Rocko", distro `linbox-Agent_Rocko`, `setup`/`start` commands under `/opt/app/packaging/linux/` (overridden by `guarded_setup_command`/`guarded_start_command` once the image is verified), port and bridge port 10190, 1440x900, `snapshot: true`. |
| `artifact-manifest.json` | Release manifest (schema 1.0.0, release 0.1.0, created 2026-11-17): distro, ingress `127.0.0.1:10190`, Python `direct-ar-owned-cpython-3.14.7`, `rootfs_sha256` (the build id is `build-<rootfs_sha256>`), 64-row `import_tail`, guardian id and hash, runtime host hash, host build receipt hash, and the 6-file `replaceable_envelope` (`AgentRockoRuntime.exe`, `app.json`, `artifact-manifest.json`, `linux/rootfs.setup_hash`, `linux/rootfs.tar.gz`, `webview.dll`, same as `main.rs:61-68`). |

## Connections

- Called by: the person (double-click, `--guardian-*` arguments); `--auto` sign-in start (`options.rs`). Inside AR: `orchestrator_application_services.py:468` creates `ApplicationRestart`; `mediated_application_services.py`, `mediated_tool_builtin.py`, `task_execution_authorization.py`, `workflow_completion_delivery.py` reach the restart; `orchestrator_fabric.py`, `model_harness_runtime.py`, `orchestrator_application_services.py`, `owner_turn_record.py` reach `application_source_update`; `endpoint_configuration_service.py` reaches `guardian_options`; `served_ui.py:948` reaches `installed_runtime`; `production_self_build.py` reaches `installed_product_replacement`.
- Calls: self-build authority (`fabric.self_build`: candidate lease, promotion admission, assembler) from `application_source_update.py:425-446`; the event store and workflow delivery for notices; `packaging/linux/update_application_source.py` (embedded in the guardian, loaded by AR from `worker.py`); `packaging/linux/start.sh`, `stop.sh`, `setup.sh`; `packaging/windows/manage_model_storage.ps1`.
- Runs as: guardian and runtime host on Windows (two processes, the host a child in a job object); `windows_loopback_relay.py` on Windows Python; everything else in the distro, in the main `serve` process; the source helper as a separate root Python process in the distro started by the guardian with `wsl.exe -u root`.
- Hand-over: image build, `setup.sh`/`start.sh`/`stop.sh`, `update_application_source.py` and the envelope build belong to the packaging map; component installs (`runtime_update_*`, `rootfs_component_*`) continue in the component installer map.

## The start sequence, end to end

| Step | Program | Where |
|---|---|---|
| 1. Exe folder becomes the install root; `guardian-state` is created; `--guardian-status`, register/unregister, `--auto` are handled before any lock | guardian | `main.rs:3436-3473` |
| 2. Installation lock `instance.lock` (exclusive open) and mutex `Global\AgentRockoGuardian_<sha256(path)>` | guardian | `main.rs:239-280` |
| 3. "Starting Agent Rocko" indicator; WSL ownership preflight | guardian | `main.rs:2811-2822`, `wsl_owner.ps1` |
| 4. Clean-exit marker taken; interrupted envelope switch recovered | guardian | `main.rs:2904-2905`, `1466` |
| 5. Safe mode: if `safe-mode.guard` exists, a person's launch gets one fresh try (limit 1 failure); an `--auto` launch stops with exit 78 | guardian | `main.rs:2908-2939`, `3284` |
| 6. Port check; an orphaned last launch on the port is stopped only if it answers as this installation's last launch | guardian | `main.rs:2872-2898` |
| 7. Interrupted source update rolled back or finished | guardian | `application_source.rs:345` |
| 8. Armed envelope plan applied (`pending.guard`) | guardian | `main.rs:2963`, `1255` |
| 9. Distro: first import, same build, or full replacement with data archive and recovery backup | guardian | `main.rs:1981-2185` |
| 10. Model and runtime disks attached (may show a Windows prompt) | guardian | `main.rs:3031-3036` |
| 11. Source check and apply | guardian + distro helper | `main.rs:3040-3053` |
| 12. Envelope hashes verified; launch id; `AgentRockoRuntime.exe` spawned | guardian | `main.rs:2212-2289` |
| 13. Host: `app.json`, WSL backend start, image id + first-use qualification check (fail → exit 86) | host | `main.c:2050-2085`, `171` |
| 14. Window opened with the setup page; `setup.sh` (verifies installed package, prints `source_revision`), then `start.sh` registered as service "app" with health `http://127.0.0.1:10190/` | host | `main.c:1424`, `753`, `999` |
| 15. `start.sh` → `run_service.py serve` → `cli.main`; "serving" word written | distro | `start.sh`, `cli.py:3067` |
| 16. Guardian polls `/api/runtime-identity` every 200 ms; on match writes `runtime-ready.guard` | guardian | `main.rs:2437-2497` |
| 17. Host's `appCheck` sees the service up and the ready file naming its launch; page navigates to the app | host | `main.c:1036-1052` |
| 18. Source update accepted; timings row; monitoring begins | guardian | `main.rs:3158-3231` |

What the guardian watches during a start: the child process exiting, a new `pending.guard` or source `pending.guard`, the identity endpoint, and progress in guest logs (`startup_progress::Watch`). A start fails when nothing moved for the quiet window (7 min) or the ceiling (`health_timeout_ms`, default 900 000 ms, `main.rs:56`) passes; when a backend check finds the service that started in this launch gone (`check_start`, 2396); or when the host exits. Exit 86 from the host means setup failed: one retry on the restored base source if a source update was in flight, else rollback of an activation, else a final error (3118-3135).

Running: every 10 s a health probe (2605); after 3 misses (2517) `backend_round` asks the backend; "lost" or "silent" stops the runtime (2654). A ready run that ended sooner than its own start took counts as a short run (`run_ended`, 2686); a longer run resets the count.

Safe mode: when the count reaches `max_restart_attempts` (default 3, capped at 5; `main.rs:3413-3419`, 53), `enter_safe_mode` (2734) writes `safe-mode.guard` and the guardian exits 78. The next person-started launch gets one fresh try; success removes the guard (3216-3228); `--guardian-clear-safe-mode <build>` clears it by hand (3508).

Restart and auto-restart: the loop at 2959 is the auto-restart, with a pause of 1, 2, 4 or 8 s (3303-3306). A restart AR asks for (`restart.request`) stops the runtime in place with disks attached; "restart-check" also re-arms the full source check (3248-3262). A request left as the run ended some other way is honoured on the next pass (2973-2986).

Stop: window close → host runs `stop.sh` (`main.c:2112-2120`) → `cli distro shutdown`; guardian sees a clean exit and returns 0 after detaching disks and `wsl --terminate`. A user Shut down during a start is recognised by the "stopping" word (2488-2492). The guardian's own stop path (`stop_runtime`, 2303) runs the same `stop.sh` with a 45 s limit, kills the host, then terminates the distro.

## How a source change is installed without a rebuild

There are two routes into the same transaction.

Route A, an edit in this checkout (operator edit), at each start:
1. `stage_startup` (`application_source.rs:262`) runs only when no update is pending, the install folder has `src/agent_rocko/__init__.py` and `pyproject.toml` (the checkout must sit beside the exe), and a distro is configured. If a clean exit vouches for the last launch and the fingerprint (`source_fingerprint.rs`, roots `src`, `contracts`, `engines`, `config/product`) plus build id and helper hash match `startup-fingerprint`, it skips (274-278).
2. Otherwise it writes the helper to `guardian-state/application-source/worker.py` and runs, as root in the distro, `python3.14 -I -B` → `update_application_source.py prepare-startup` with `AGENT_ROCKO_STARTUP_SOURCE=<install folder>` (via WSLENV path translation, so `/mnt/e/...`).
3. `Installation.prepare_startup` (`update_application_source.py:757`) diffs the checkout against the installed tree (`plan`, 496). Changes under `packaging/linux`, `packaging/windows`, `native`, `pyproject.toml`, `optional-components.json`, `shared-python-graph.json` are refused ("use its runtime/component build path", 503-519); a new top-level package is refused (334-337). It stages a bundle in `/var/lib/agent-rocko/application-updates/bundles/startup-<sha>-<ns>/` (`prepare`, 647; manifest written last), records `startup.json` and publishes `pending.guard` in the control folder.

Route B, a reviewed self-build candidate:
1. `ApplicationSourceUpdates.request` (`application_source_update.py:395`) accepts only the user, the first-party UI or main Rocko on an original user task; refuses G1 safety-path changes from a task unless the setting allows it (432-440); checks the candidate's base tree and the serving build; loads `worker.py` after checking its SHA-256 against `AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256` (258-273); prepares bundle `source-update-<40 hex>` (361); saves `request.json` as "queued".
2. `scan_page` (619) waits for idle (`_safe`, 463), then writes `pending.guard` into `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (699) and marks "restarting". A queued request older than 1 h is cancelled (664-673).
3. The guardian's `monitor_ready_runtime` sees `application_source::pending` (2611) and stops the runtime with reason `planned-replacement`; `stop_runtime` first runs the helper's `stop` action (2310-2312; `Installation.stop`, 289, SIGTERM to the supervisor pid only if its cmdline is `run_service.py serve`).

Both routes then:
4. `apply_pending` (`application_source.rs:368`) copies `pending.guard` to `active.guard` (the recovery intent) before any byte changes, then runs the helper `apply --bundle ... --manifest-sha256 <revision>`. On failure it runs `rollback` and writes result `rolled_back`.
5. `Installation.apply` (`update_application_source.py:882`) holds `/run/agent-rocko/supervisor.lock` (`stopped`, 314), runs `preflight` (826: manifest hash, base build, RECORD hash, dependency hashes, every before/after hash, byte bounds 16 MiB per file / 256 MiB total / 20 000 files, lines 28-30), backs up every target into `/var/lib/agent-rocko/application-updates/<revision>/`, writes `journal.json` and the interruption fence `pending.json`, writes the files (installed source under `/usr/local/share/agent-rocko/source` and the package copy in site-packages, contracts in `/usr/local/agent_rocko_contracts`, two editable configs in `/usr/local/agent_rocko_config`; `targets`, 326), discards bytecode, rewrites the package RECORD, re-verifies, writes the receipt `active.json` and `complete.json`, removes `pending.json`. Any exception runs `recover`.
6. The guardian launches again with `expected_revision` set; readiness requires `"source_revision":"<revision>"` in `/api/runtime-identity` (`main.rs:1564-1567`). The server gets that value from `installed_runtime.running_source_revision` → `verify_source_update` (`installed_runtime.py:113`), which re-hashes the RECORD against `active.json`.
7. Ready → `application_source::accept` (`application_source.rs:384`) writes `results/<request>.guard` with status `completed` and removes `active.guard`; `settle_accepted` saves the fingerprint so the next unchanged start skips. Health failure, exit, or setup failure (86) → `recover` (345) runs `rollback` and writes `rolled_back`, then one more start on the restored source (`main.rs:3103-3107`, 3140-3146).
8. AR's `scan_page` reads `results/<id>.guard` (675-694), updates `request.json` and sends the result notice to the task that asked.

The "source revision" is the SHA-256 of the bundle's `manifest.json` (`manifest_sha256` in the request; `preflight` 828). It is recorded in the distro at `/var/lib/agent-rocko/application-updates/active.json` (`source_revision`, `base_build_id`, `record_sha256`; `source_receipt`, 276) and on Windows in `guardian-state/application-source/startup-source-revision` (`record_launched_revision`, `application_source.rs:219`, read from the `verified_existing` line in `runtime-launch.log`) and in each `results/*.guard`. A full Linux replacement later sees these live edits (`live_source_recovery.py`) and takes a full export backup instead of trusting the pristine image (`main.rs:2035-2038`).

## What is on the Windows side and what is inside the distro

| Piece | Runs where | Talks to others by |
|---|---|---|
| Guardian `AgentRocko.exe` | Windows | Spawns the host (env vars, job object); `wsl.exe` commands for import, stop, helper runs; TCP `127.0.0.1:<port>/api/runtime-identity`; files in `guardian-state` |
| Runtime host `AgentRockoRuntime.exe` | Windows | `wsl.exe -d <distro> -- bash` sessions; HTTP to the server; reads `runtime-ready.guard`; WebView2 window |
| `agent-rocko-attach.exe` | Windows, elevated scheduled task (optional) | Its own `attach.cfg` |
| `windows_loopback_relay.py` | Windows Python, started from the distro via interop | stdin lifetime, TCP |
| `start.sh` / `stop.sh` / `setup.sh` | distro, root | Environment from host/guardian; `/run/agent-rocko` files |
| `agent_rocko.cli serve` | distro | HTTP on `AR_PORT` (10190); writes `runtime-state`, `restart.request`, `options.request`, `pending.guard` into `AGENT_ROCKO_SOURCE_UPDATE_ROOT` (`/mnt/<drive>/.../guardian-state/application-source`) |
| `update_application_source.py` (as `worker.py`) | distro, root, separate process | Guardian arguments; `/var/lib/agent-rocko/application-updates`; result via exit code and `transaction.log` / `startup-check.log` |

## What makes the installation portable

- The guardian derives everything from its own exe location: `install_root = current_exe().parent`, `state_root = install_root/guardian-state` (`main.rs:3437-3442`); the host does the same for `app.json` and its WebView2 cache `<exe>\cache` (`main.c:413-416`, `1977-1986`).
- The shared folder reaches the distro as a translated path (`AGENT_ROCKO_SOURCE_UPDATE_ROOT/pu` in WSLENV, `main.rs:2257-2259`); `payload_home.default_folder` derives the payload folder from it (`payload_home.py:131-140`).
- Model and runtime disks are files in `<install>/storage` (`model_volume.rs:74-94`, `runtime_volume.rs:12-18`); WSL generations live in `guardian-state/wsl-generations`.
- `instance.ini` lets a second copy use its own distro suffix and port (`instance.rs:37`).

Tied to a machine, drive or profile:
- The WSL registration (HKCU `Lxss`, a per-user registry key) records the folder; a moved folder is refused until the registration is repaired (`wsl_owner.ps1:13-17`, confirmed). I found no automatic re-registration in the guardian (not found in my share).
- Fixed distro name `linbox-Agent_Rocko` (`main.rs:60`, `app.json`, `artifact-manifest.json`); copies must use `linbox-Agent_Rocko_<suffix>` (`main.rs:506-513`).
- The host's image check needs a drive-letter path (`exe_dir[1] == ':'`, `main.c:175`) and builds `/mnt/<letter>/...` (`main.c:180`); a UNC or network path fails (confirmed in code, not tested). `payload_home.py:128` makes the same `/mnt/<drive>` mapping.
- Approve once installs into `Program Files\Agent Rocko` and a scheduled task (`approve_once.rs:317`); start with Windows uses schtasks/startup entries (`windows_seam.rs`). Both are opt-in and machine-bound by design.
- Fixed in-distro paths `/usr/local/share/agent-rocko/source`, `/var/lib/agent-rocko`, `/etc/agent-rocko-build-id`, `/usr/local/bin/python3.14` (`start.sh`, `application_source.rs:115`, `main.rs:1854`). These are inside the image, so they move with it.
- Guardian tests use `std::env::temp_dir()` (user profile Temp on C:) (`application_source.rs:407`, `diagnostics.rs:79`, others). Test-only; the shipped paths do not use it.

## Where its data lives at run time

`guardian-state/` (one level listed; I also listed the names inside `application-source` and `guardian-updates` by mistake, contents not read):

| Entry | Purpose (from guardian code) | Kind |
|---|---|---|
| `active.guard` | Active build id, health port/timeout, restart limit, envelope file hashes (`active_content`, `main.rs:613`) | install state, keep |
| `wsl-distro.guard` | Configured distro name (`main.rs:3423`) | install state |
| `instance.lock` | Exclusive installation lock (`main.rs:253`) | lock |
| `operations.jsonl` | Guardian event log, one JSON row per event (`append_event`, 952) | log |
| `last-error.log`, `.1-.3` | Last guardian failure text, rotated (`main.rs:3552`) | log |
| `runtime-launch.log`, `.1-.3` | Runtime host stdout/stderr per launch (`main.rs:2236`) | log |
| `runtime-launch.guard` | This launch's id (2232) | run state |
| `runtime-ready.guard` | Written at ready; the host waits for it (2461) | run state |
| `startup-progress.sample`, `backend-check.sample` | Last guest samples (`startup_progress.rs:163`, `backend_check.rs:201`) | disposable |
| `application-source/` | Shared folder with AR: helper `worker.py`, `pending.guard`/`active.guard`, `results/`, `startup.json`, fingerprints, `runtime-state`, `restart.request`, `options.request`/`options.status`, `clean-exit.guard`, logs | update state, keep while an update is open |
| `transactions/`, `last-transaction.guard` | Envelope activation journals (`write_journal`, 1237; 2778) | recovery state |
| `staging/`, `backups/` | Staged new envelope files and the prior files per transaction (1174-1175) | recovery state |
| `handoffs/` | `<transaction>.ack` from `start.sh` (2262-2264) | recovery state |
| `requests/` | Replacement requests and plans written by `installed_product_replacement.py:500` | update state |
| `wsl-generations/` | WSL `BasePath` folders `generation-<ns>` (2007, 2113) | the live distro disk, never delete |
| `wsl-replacement/` | Data archive, prior backup and `pending.guard` fence during a Linux replacement (2025-2108) | recovery archives |
| `rootfs-lifecycle/` | Component rootfs journals (`rootfs_component_lifecycle.py:2025`, read by `recover_catalog.py:122`) | component state |
| `model-storage.log`, `.1` | Not written by the guardian source; presumably by `packaging/windows/manage_model_storage.ps1` (not verified) | log |
| `guardian-updates/` | Folders named by 64-hex hashes; no writer found in my share (not verified) | unknown |
| `safe-mode.guard`, `pending.guard`, `options.guard` | Absent now; written when in safe mode, when an envelope plan is armed, when an option is set | state |

Inside the distro: `/var/lib/agent-rocko` (user data and `application-updates/`: `request.json`, `bundles/`, `<revision>/` transactions, `history/`, `active.json`, `pending.json`), `/run/agent-rocko` (`supervisor.lock`, `supervisor.pid`, `distro-instance-id`), `/var/log/agent-rocko`, `/var/cache/agent-rocko` (disposable).

## Settings and switches

- Guardian arguments: `--guardian-bootstrap <build> [--wsl-distro N] [--health-port P] [--health-timeout-ms T] [--max-restart-attempts K]` (`main.rs:3399-3419`; defaults 10190, 900 000, 3, cap 5); `--guardian-status`, `--guardian-apply <plan>`, `--guardian-rollback <txn>`, `--guardian-clear-safe-mode <build>`, `--guardian-options`, `--auto`, `--guardian-auto-child` (3444-3535).
- `instance.ini` next to the exe: `name`, `distro`, `port` (`instance.rs:12-35`).
- Environment set by the guardian for the host and the distro: `AGENT_ROCKO_EXPECTED_BUILD_ID`, `AR_DISTRO_INSTANCE_ID`, `AGENT_ROCKO_GUARDIAN_HEALTH_PORT`, `AGENT_ROCKO_GUARDIAN_HEALTH_TIMEOUT_MS`, `AGENT_ROCKO_GUARDIAN_READY_PATH`, `AGENT_ROCKO_COPY_DISTRO`, `AGENT_ROCKO_INSTANCE_NAME/DISTRO`, `AGENT_ROCKO_SOURCE_UPDATE_ROOT`, `AGENT_ROCKO_SOURCE_UPDATE_HELPER_SHA256`, `AGENT_ROCKO_RECOVERY_HANDOFF_*` (`main.rs:2187-2271`).
- In the distro: `AR_STATE_ROOT`, `AR_RUN_ROOT`, `AR_LOG_ROOT`, `AR_CACHE_ROOT`, `AR_PORT`, `AR_BUILD_ID`, `AR_WORKLOAD_CGROUP`, `AR_REQUIRE_CGROUP_V2` (`start.sh`, `distro_runtime.py:99-172`).
- `AR_HARNESS_SAFETY_SELF_INSTALL=1` lets a task install G1 safety-path changes; "Full auto never asks" (`FULL_AUTO_NEVER_ASKS_ENV`) likewise; both read once at start (`application_source_update.py:54-59`).
- `AR_PAYLOAD_HOME=0` turns the payload home off (`payload_home.py:38`).
- Fixed timings: health probe 10 s, 3 misses (`main.rs:2605`, 2517); quiet window 7 min, sample 15 s (`startup_progress.rs:35-37`); helper ceiling 15 min (22); guest stop 45 s (`main.rs:2295`); restart request 60 s / 600 s / 3600 s (`application_restart.py:37-41`); queued source update 1 h (`application_source_update.py:664`).

## Tests

- Python, by name: `tests/foundation` has `test_application_source_update.py`, `test_application_update_route_recovery.py`, `test_update_preparation_retry.py`, `test_updatesay1.py`, `test_application_restart_gb.py`, `test_restartsay1.py`, `test_runtime_state_word_348a.py`, `test_guardian_options_gc.py`, `test_guardian_runtime.py`, `test_installed_product_replacement.py`, `test_installed_revision_checkout.py`, `test_distro_runtime.py`, `test_distro_containment.py`, `test_distro_shutdown_lifecycle.py`, `test_owned_shutdown.py`, `test_resource_shutdown.py`, `test_process_identity.py`, `test_private_worker_*` (several), `test_runtime_supervisor_lifecycle.py`, `test_runtime_limits.py`, `test_startup_database_prefetch.py`, `test_application_readiness.py`, `test_server_access.py`, `test_windows_loopback_relay.py`, `test_offline_policy_simulator.py`, `test_rootfs_*`, `test_mixed_rootfs_*`, `test_runtime_update_*`, `test_payload_home_w2*.py`, `test_start_change*.py` (8), `test_host_network_wait.py`. `tests/packaging` has `test_application_source_update.py`, `test_installed_runtime.py`, `test_source_updater_embedding.py`, `test_engine_source_update.py`, `test_catalog_source_adoption.py`, `test_runtime_storage*.py`, `test_runtime_migration_guard.py`, `test_portable_contract.py`. About 230 test files mention a module in this area (many only in passing).
  *removed 2026-11-23 (commit 4b373b2): `test_offline_policy_simulator.py`*
- Rust: in-crate tests in `main.rs` (`mod tests`, 3815) and the five `*_tests.rs` files; also `#[cfg(test)]` modules in `application_source.rs`, `instance.rs`, `model_volume.rs`, `runtime_volume.rs`, `startup_progress.rs`, `source_fingerprint.rs`, `diagnostics.rs`.
- C: `native/windows_host/tests` (CTest, 4 programs plus a Python probe), `native/bootstrap/tests/setup_index_test.c`.

## Things that looked off

1. `AgentRocko.exe` SHA-256 is `41BB944F...B624FE`, but `artifact-manifest.json` records `windows_guardian_sha256` `1AA6BBFC...F6F5FD` (confirmed by hashing). The exe is dated 2026-11-15, the manifest 2026-11-17. The guardian is not in the envelope, so nothing checks this at start; which build is "the" guardian is unclear.
2. The guardian compiles Python into itself: `update_application_source.py`, `catalog_overlay.py`, `source_tree_identity.py`, `engine_source_updates.py` (`application_source.rs:17-29`), plus `live_source_recovery.py`, `recovered_image.py`, `backend_check.py` and others (confirmed). A source update can change `catalog_overlay.py`, `source_tree_identity.py` or `engine_source_updates.py` inside the distro while the guardian's helper keeps the old copies until the guardian is rebuilt. The helper itself lives in `packaging/linux`, which the source update refuses to change (`update_application_source.py:503-519`), so a fix to the updater always needs a guardian rebuild (confirmed by reading; the consequence for drift is suspected).
3. Stop uses `/opt/app/packaging/linux/stop.sh` (`main.rs:2293`, `main.c:2116`, `app.json`), while the verified start uses `/usr/local/share/agent-rocko/source/packaging/linux/start.sh` (`main.c:161`). If `/opt/app` is a separate, older copy, a source update to `stop.sh` would not reach the stop path. Suspected; I did not look inside the distro.
4. The "stopping" state word is written only by `cli distro shutdown` (`cli.py:1418`). The in-app `system.shutdown` service (`product_application_services.py:197`, `cli.py:1618`) does not write it. Whether the guardian can then mistake an in-app Shut down for a crash depends on what the UI does next (suspected, not traced).
5. `webview.dll` is in the replaceable envelope and hashed at every start, but CMake links webview statically (`native/windows_host/CMakeLists.txt` 60-94). Possibly an unused template leftover (suspected; I could not inspect the exe's imports because the search hook timed out).
6. Misgrouped or legacy-only files in this skeleton: `start_change.py`, `host_network_wait.py`, `offline_policy_simulator.py`, `harness_bootstrap.py`, `windows_loopback_relay.py` are not start/stop. `guardian_runtime.py` and `offline_policy_simulator.py` are imported only by `legacy_api.py` (confirmed by search; whether they are dead is suspected). `runtime_migration_guard.py` has no importer in `src/agent_rocko` (caller in packaging not checked).
   *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`, `offline_policy_simulator.py`*
7. Stray build output in source: `native/windows_guardian/src/__pycache__/recover_catalog.cpython-313.pyc` (confirmed).
8. The windows host is a full copy of the "Portable Linux in a Box" template with QEMU, WHPX, TinyEMU and native backends (about 3 300 lines) that the guardian path never uses (`main.c:175` requires WSL2). Confirmed for the guardian path.
9. `prepare_instance_port`'s error tells the user to "choose another port in instance.ini" (`main.rs:2897`), but `instance.ini` also needs a distro suffix and a name (`instance.rs:29-33`), so changing only the port is refused. Confirmed in code; minor.
10. Fixed numbers worth a look under the "limits adapt" rule: 10 s probe and 3 misses; 7 min quiet window; 1 h queued update cancel; 45 s guest stop; at most 5 restart attempts (all cited above).
11. `model-storage.log` and `guardian-updates/` in `guardian-state` have no writer in the guardian source (`guardian-updates` has no writer in `src/agent_rocko` either). Origin not found in my share.
