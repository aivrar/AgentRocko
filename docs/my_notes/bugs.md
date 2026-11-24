# Bugs found and not fixed

Kept by the orchestrator (Fable). A bug I find and skip, for whatever reason, gets an entry here so it is never dropped. An entry leaves this file only when it is fixed and checked, or shown to be wrong.

Each entry: what is wrong, where, who it hurts, how sure, why it was skipped.

How sure:
- **Two readers** = I read the code and the Codex reviewer read it independently, and we agree.
- **One reader** = the Codex reviewer or a mapping worker confirmed it in the code; I have not read it myself.
- **Open** = seen, not settled; the entry says what would settle it.

---

## From the codebase mapping, 2026-11-23

All skipped for the same reason: the mapping job was read-only, and none of these was the task. Nothing was run; every entry is from reading code.

### Two readers

**B1. Harness settings can no longer be saved after revision 1024.**
- Where: `src/agent_rocko/harness_settings.py:22` (`MAX_REVISIONS = 1024`) and `:547` (`save` rejects an expected revision above 1023). No reset or compaction of the revision anywhere in this path.
- Hurts: after 1,024 saves on one installation, neither the person nor Rocko can change any harness setting. Even a retry is refused before it reaches the store.
- Live revision on this installation, read 2026-11-23: 63 of 1024 (read-only look at both the old and the new store). Not close; still a real limit, about 960 saves away.

**B2. A refused permission can end the whole turn instead of telling the model.**
- Where: `src/agent_rocko/mediated_tool_execution.py:716-719` catches only `MediatedToolInvalidArguments` and `MediatedToolActionLimitReached` around `authorize`. `src/agent_rocko/task_execution_authorization.py:1993` raises the plain `MediatedToolPermissionDenied` (through `_require`, `:714`) when a Full auto grant's action count is used up by a non-search tool. The loop in `src/agent_rocko/mediated_model_tools.py:5282-5312` does not catch it either.
- Hurts: under Full auto, the call after the grant's last allowed action (1 to 128 per message) fails the turn. Search and page-read tools are handled properly (`:1987`); other tools are not.

**B3. One saved render that cannot be reconciled stops AR from starting.**
- Where: `src/agent_rocko/vme_render_runtime.py:756-810` raises `VmeRenderRuntimeError` from the constructor for an unsupported phase or any exception while reconciling a saved render operation. `src/agent_rocko/cli.py:1844` builds it inside the start-up `try`; `cli.py:3036` catches the error, shuts down and returns 1.
- Hurts: a single bad row in `jobs/vme-render-operations.sqlite3` keeps the whole server down, not just video. How likely such a row is, is not known.

**B4. Settings and endpoint routes are left out of the persistent-state backup when models are on their own disk.**
- Where: `src/agent_rocko/harness_settings.py:527` and `src/agent_rocko/endpoint_configuration.py:145` store them under the state root's `models` folder. `src/agent_rocko/runtime_storage.py:29-30` names `/var/lib/agent-rocko/models` as a model storage root, and `src/agent_rocko/storage_archive.py:26-38` excludes every configured model root from the backup.
- Hurts: someone restoring from that backup alone gets no harness settings and no endpoint routes. The settings also travel with the models disk, not with the installation. They do survive as long as the models disk does.
- The user, asked 2026-11-23 whether the placement was intended: "I dont know about settings in the models folder." So it is not a known design choice; treat it as unintended. Two ways to fix: move the two files out of `models`, or add them to the backup by name.
- **FIXED IN SOURCE 2026-11-23, not yet run live.** The user approved the clean fix (move, not patch). Three stores were affected, not two: `on-demand.sqlite3` too. They now live in `<state_root>/settings/`. New file `src/agent_rocko/settings_store_home.py` does a one-time carry-over from `models/` (old file never changed, kept for a rolled-back build; marker `<name>.carry-over.json` beside each new store); one changed line each in `harness_settings.py`, `endpoint_configuration.py`, `on_demand_models.py`; tests in `tests/foundation/test_settings_store_home.py`. Source-only: no image or guardian rebuild; goes in at the next AR start. Written by the Opus worker, reviewed by me and three times by the Codex reviewer; before-copies and the three reviews are in `.team/out/settings-move/`.
- **Proven live 2026-11-23.** First start after the change: the guardian installed the source, the server came up in about a minute and the new revision was accepted (no rollback). In the distro, `settings/` holds the three stores and three markers (`outcome: copy`, the models disk's ids recorded), no leftovers; the old files under `models/` are untouched (same dates, same sizes); the change tables of old and new are identical row for row (63, 25 and 7 rows). With Playwright on the real window: Models > Saved connections lists the 10 saved connections and picking one fills the form; Harness startup shows the saved provider limits; Models > Capacity lists the endpoint and on-demand routes; no console errors and no failed requests on any of the 11 menu pages. Not exercised live: a save through the page (it would add a revision and ask for a restart), and the rollback path.
- Known limits, accepted on purpose (also in the helper's header):
  - The side copy and the install are two steps. A second AR process saving settings between them would lose that save. The carry-over runs in the start script before the server exists, so there is no such process.
  - The helper trusts the start script's check of the models mount; it does not compare the mounted filesystem's id itself.
  - If a plain `models` folder is later migrated onto its own disk, a later rollback-then-update no longer picks up settings saved by the older build (nothing is overwritten wrongly; they are just not carried forward).
  - If the carry-over cannot read the old store (corrupt file, I/O error), the store does not open and the start stops, as it would have with the old code. For `on-demand.sqlite3` that stops the whole server (same family as B3).
- Later cleanup, not done: once the move is accepted, a future update can delete the old files under `models/` and the carry-over code.

**B5. The drum kit name is ignored in MIDI music.**
- Where: `src/audiogen/midi/engine.py:143-145`. `A or B if C else None` is read by Python as `(A or B) if C else None`, so when a recipe sets `drum_kit_name` and its `voices["drums"]` is not a dictionary, the kit becomes `None`.
- Hurts: the recipes that ask for a brush or orchestra kit play the default kit. (A worker counted 10 such recipes; I did not count.)

**B6. The guardian on disk is not the one the manifest names.**
- Where: `AgentRocko.exe` hashes to `41bb944f…f4b624fe`; `artifact-manifest.json:404` records `windows_guardian_sha256` `1AA6BBFC…1FA6F5FD`. The exe is dated 11-15, the manifest 11-16.
- Hurts: `packaging/windows/portable_source_refresh.ps1:83` checks this hash, so a source-refresh build can refuse this installation. It also means the guardian in use may be older than the image it runs. Whether a normal start checks the guardian's own hash is open.

### One reader

**B7. Two files' recorded hashes no longer match, so a test cannot pass.** `config/product/omni-source-transfer.json` records hashes for `engines/omni/server/config.py` and `omni_worker.py` that differ from the files; `tests/foundation/test_omni_source_transfer.py:53` compares them. (Codex computed both hashes.)

**B8. Two pieces of page styling are blocked by the page's own security policy.** `src/agent_rocko/served_ui.py:477` sets `style-src 'self'`; `ui/governance-workspaces.js:1238` and `ui/model-workspaces.js:2238` set styles with `setAttribute("style", ...)`. Effect: choice text may not wrap, and the model card may lack its size and scrolling. Not seen in a browser.

**B9. The build cannot run from another drive, and a second copy cannot take source updates through the script.** `packaging/build-portable.ps1:41` reads the Ubuntu base from the fixed path `E:\linux\template\app`. `packaging/windows/update_application_source.ps1:30-32` accepts only the distro name `linbox-Agent_Rocko`. Both work against the portable goal.

**B10. Grok can run only one job at a time per login.** `src/agent_rocko/cli_job_sandbox.py:58` and `:192`, `cli_job_runner.py:1805`, `gateway_cli_routes.py:102`: the login is copied into each job, which forces an exclusive lock and a starting capacity of 1. A baked-in limit, not a measured one.

**B11. CI tests a Python the project does not support.** `.github/workflows/linux-foundation.yml:17` runs 3.10; `pyproject.toml:9` requires 3.11 or newer.

**B12. Adding a read view widens what Full auto covers.** `src/agent_rocko/task_execution_authorization.py:328-335` builds the Full auto table from the read-projection table at import. The comments say this is intended; the risk is a future projection that wrongly classes an effect as a read.

**B13. Dead code that imports modules which do not exist.** `src/audiogen/midi/render.py` (530 lines) imports `audiogen.setup.soundfont`, `bridge_core` and others that are not in the tree; nothing imports it. (Worker.)

**B14. An unused class says CLIs are checked for updates at startup.** `src/agent_rocko/native_cli_updates.py:163-495`, `:240` reports `automatic_check_on_startup: True`. Nothing in production builds it; the wired authority (`native_cli_startup.py`) reports false. Harmless today, a trap if wired in, since the rule is no update at startup.

### Open

**O1. Does a schedule start anything?** `src/agent_rocko/orchestrator_fabric.py:2510-2563` only puts an assignment message in the owner agent's mailbox. `workflow_inbox.py:88` can consume queued messages that match its policy. Settle by tracing schedule creation together with the inbox configuration.

**O2. Does Codex update itself when AR launches it?** No switch that prevents it was found. Settle by reading the exact launch arguments and the Codex binary's own behaviour. The rule is: never update automatically.

**O3. Are self-build leftovers ever cleaned up?** `src/agent_rocko/self_build_workspace.py:1231-1299` keeps a full source copy per candidate after sealing. No pruning of `self-build/candidates` or `builds` was found in `src/agent_rocko`; `packaging` was not searched. `harness_retention_preview.py:59` speaks of about 140,000 files.

**O4. Can stray `.pyc` files stop ComfyUI from starting?** `comfy_custom_node_payload.py:233` refuses any file not in the manifest; `engines/comfy/preserved/omni_bridge` holds 13 `.pyc` files in the checkout. The source updater skips `__pycache__` and `.pyc`, and ComfyUI is started with bytecode writing off, so a normal install should be clean. Open for other paths that could leave bytecode there.

**O5. No free-disk check before large downloads.** None found in `model_hub_download_worker.py`, `component_pack_acquisition.py`, `native_artifact_acquisition.py`, and `host_resource_pressure.py` never measures disk. A caller could check first; not traced. The model hub allows single files up to 256 GiB.

**O6. Can a downloaded model be removed?** The model hub has no remove action (`model_hub_application_services.py:57`). Pack removal exists for managed components (`component_packs.py:3035`); whether it covers a hub download is not traced.

**O7. Two rate-limit cooldowns with different clocks.** `endpoint_model_pool.py:356` (in memory, the provider's retry-after or 30 seconds) and `model_route_cooling.py:436` (saved, honours reset headers). Whether a call can reach a route the saved one still holds is not traced.

**O8. Hosted-call watch limits are fixed.** `model_call_watch.py:36` (30 seconds to a first event, 120 seconds quiet). The learned stop in `model_call_record.py:327` is described as shadow data. Whether any HTTP path feeds learned limits in is not traced.

**O9. The adaptive resource code may not be connected.** `global_resource_preemption.py`, the adaptive controller in `resource_concurrency_tuning.py`, and `system_resource_observer.py` have no production caller that was found; the scheduler accepts an optional controller (`global_work_scheduler.py:556`). Settle with a caller trace from `cli.py`.

**O10. Stop and start use different script paths.** Stop: `/opt/app/packaging/linux/stop.sh` (`main.rs:2293`, `main.c:2116`). Start: `/usr/local/share/agent-rocko/source/...` (`main.c:161`). `/opt/app` is said to be a link to the installation folder, so stop would run the checkout's script and start the installed one. Settle by looking inside the distro.

**O11. Permission-deciding files not on the safety list.** `task_workspace_authorization.py`, `task_new_projects.py`, `mediated_tool_contracts.py`, `harness_routing.py`, `mediated_model_tools.py` are not in `application_source_update.py:30-52`. Whether another check holds a self-build change to them is not traced.

**O12. What the page cannot do.** `first_party_ui.py:96` lists the page's scopes; a worker read eight capabilities as left out. Scopes and capabilities are not the same list, so this needs a capability-to-scope map before any conclusion.

**O14. The older layer behind `legacy_api.py` looks stale and is a candidate for removal.** `src/agent_rocko/legacy_api.py` (3,472 lines) re-exports about 160 modules; workers found the shared-ingress group, `adapters/`, about 20 older `tts_*` modules, `single_assignment_runner.py`, `agent_operation_control_router.py` and the preemption code reachable only through it and tests. The user, 2026-11-23: "looks stale to me, not sure what it is." This is NOT the app's API: the live API (`/api/v1`, `/v1/chat/completions`, the 71 capabilities) is separate, intended and in use. Before removing anything: walk the import graph from `cli.py` (the Codex reviewer found `contract_spine/__init__.py:165` imports the ingress planner) and find the tests that would go with it. Nobody has asked for the removal yet.

**O15. A direct edit to `src` goes live at the next start without any review.** The guardian installs whatever differs in the checkout (`native/windows_guardian/src/application_source.rs:262`). Only a self-build goes through AR's sealed checks and reviewer first. The user's intent, 2026-11-23: updates go in at restart, and "i will hope the updates are reviewed before the restart by the review workers in the AR harness". That holds for self-builds; it does not hold for an edit made in the folder by a person or an outside coding session. Not a code bug; a gap between the hope and the mechanism, for the user to decide on.

**O16. Nothing shrinks the distro's disk file.** Looked 2026-11-23 after the user said "i thought AR came with a way to shrink already?": no `compact vdisk`, `Optimize-VHD`, `fstrim`, sparse setting or "shrink" anywhere in `native/windows_guardian`, `src/agent_rocko`, or the scripts directly under `packaging`, `packaging/windows`, `packaging/linux` (name search; deeper `packaging` folders not searched). What exists: Settings > System > Storage cleanup (`ui/app.js:5423-5556`) deletes unreferenced files inside the distro, and replacing the distro puts the restored state into a fresh disk file in a new folder under `guardian-state/wsl-generations` (`native/windows_guardian/src/main.rs:1773`, `:2007`), which comes out small as a side effect. On this installation the file is 78.9 GB; 21 older generation folders are empty. Not a bug in existing code; a missing feature the user expected.

**From the foundation audits, 2026-11-23** (one worker each, by reading; the first two checked by me in the code; full reports under `.team/out/<piece>/`):

**F1. The resource budget is worked out once and never again.** `packaging/linux/configure_resources.py:234-243` reuses `config.json` when it exists; only a first start observes the machine. A different machine, more memory or another GPU keeps the old budget. Also a portability breaker. (limits audit)

**F2. A moved folder refuses to start.** `native/windows_guardian/src/wsl_owner.ps1:11-17` throws when the WSL registration's `BasePath` is not under the installation folder; nothing in the guardian repairs it. (portability audit)

**F3. On a new machine the carried disk is ignored.** `native/windows_guardian/src/main.rs:2001-2017`: an unregistered distro gets a fresh import into a new generation folder; the carried `ext4.vhdx` with all saved state is not adopted and no error is shown. (portability audit)

**F4. Two copies share one models disk.** Copied `storage/*.guard` files carry the same volume id. Not run. (portability audit)

**F5. Codex and Grok jobs may not use an updated CLI.** `cli_job_runner.py:1801` launches `adapter.executable` (the catalog copy), while model calls and Claude jobs use the activated release (`native_cli_runtime.py:122-132`). Against the user's intent that a CLI updated in the app is used at once. Needs a live check. Codex has no switch against updating itself in any path; Grok jobs have none either but run in a read-only sandbox. (stale-code trace; settles O2 in part)

**F6. The System page storage preview cannot finish.** `harness_retention_preview.py:39-61` lacks `cli-jobs`, `cli-job-cache`, `own-tools-source`; any unlisted top-level folder ends the run with no totals (`:185-188`). It also deletes nothing. (storage map)

**F7. Generated media stays protected for ever.** Any reference row protects an artifact (`product_artifacts.py:3179`); generators add an `operation` reference with no end date and only some remove it when the work ends. (storage map)

**F8. More services stop the start on one bad record.** Survey in `.team/out/startup-robust/START-SURVEY.md`: lease and journal reconciles (comfy workflow runtime and catalog, beat and audio leases), whole-store opens (workspace, git, creative leases, vme application, observability, canvas, control receipts, team adoption), runtime updates and component setup scans, and the local model fleet's deliberate stop at `cli.py:2068-2072` (the user's call). The render, on-demand store, the shared restore helper (six services), hosted media and comfy extension jobs are fixed in source.

**F9. Skill publishing is not stale** (corrects O13): it backs the live capabilities `skills.routes.read` and `skills.routes.manage`; only the publish-side methods have no caller. (stale-code trace)

**F10. Leftover temporary render files.** A render ended as failed for an unknown phase leaves `temporary/vme-render-<sha>.mp4` and `.work` in the artifact store; nothing sweeps that folder, and reusing the operation id then fails with `vme.render.preexisting_temporary_state`.

**F11. Recover may import a cut-short render.** `vme_render_runtime.py` about `:2469`: Recover probes whatever file sits at the operation's temporary output path and imports it when it is playable; it does not check that the encode finished or that the length is what was asked. An interrupted encode can leave a shorter playable MP4. Applies to every interrupted render, old behaviour. (Codex review of the start-up piece, 2026-11-23)

**F12. A fix to a start script takes about six hours to install.** Changes under `packaging/linux` are not installed at a normal start (`update_application_source.py:501-519`); the lightest existing path is `build-portable.ps1 -SourceRefresh` plus the guardian's Linux replacement, which is not usable today (no `rootfs-component-build-receipt.json` in the build folder or the root; newest qualification evidence 2026-10-16), so only a full build (about 2 h) plus the switch (4 h 03 min on 11-16 by `guardian-state/operations.jsonl`: state save 62 min, recovery export 164 min) works. Against the user's intent that updates go live at restart. Proposed: the guardian's embedded updater gets a narrow allowlist of start-time-only scripts it may copy from the checkout with its usual journal and rollback (guardian design, section 1.8). (guardian piece, by reading, 2026-11-23)

**F13. The window program at the root matches no current source.** `AgentRockoRuntime.exe` contains `X-Agent-Rocko-Runtime`, which no host source has today; its build receipt certified a stale 10-19 exe. There is no host-only install path (`prepare_runtime_replacement.py:239`). Rebuilding the host is therefore a behaviour change. (guardian piece, 2026-11-23)

**B6 settled 2026-11-23:** source and manifest agree; the root `AgentRocko.exe` (`41bb944f`, installed 11-15) is the old one. The 11-16 build's guardian (`1aa6bbfc`, in `build/portable/AgentRocko-0.1.0-20261116-194045/`) was never installed because the envelope switch does not carry the guardian. Fix without code: install it with `packaging/windows/qualify_guardian.py` and `update_stopped_guardian.py` (note: `qualify_guardian.py` ignores `CARGO_TARGET_DIR`). **O10 settled by reading:** stop should run the installed `stop.sh` like start (`main.rs:2293`, host `main.c:2116`).

**F14. Any edit to `pyproject.toml` outside package-data refuses the start.** Seen live 2026-11-23: the stale-code removal shortened `[tool.agent-rocko.verification] focused` (a stored test command, not a build setting) and the guardian stopped with "Source changes could not be prepared ... Dependency/build input changed: pyproject.toml; use a runtime build". The rule (`packaging/linux/update_application_source.py:523-540`) compares the whole file except `tool.setuptools.package-data`. Worked around by restoring the file byte for byte (e44735c); `tests/foundation/test_repository_import_coherence.py` names the six removed test files as retired. Fix: compare only what a build reads (`build-system`, `project`, `tool.setuptools`), which needs a guardian build because the guardian embeds this script. Rule for workers meanwhile: do not edit `pyproject.toml` or `config/product/shared-python-graph.json`.

**F6 fixed and proven live 2026-11-23:** Settings > System > Storage cleanup preview ran 287 s and ended "complete": 1,139 unreferenced evidence items (12.4 MiB, an upper bound), 13 folders listed as not read, three `fence-probe-*` test leftovers named as safe to remove, and a "What each folder is" section. No errors. The preview is read-only; there is still no cleanup action (storage design).

**Second wave live check 2026-11-23 (after 4b373b2 and e44735c):** AR started (212 s to ready), all 11 pages loaded with 0 console errors and 0 failed API calls, API > Server shows `http://127.0.0.1:10190` from the running address. Not exercised live: the free-space refusal, the rate-limit wait, harness settings past 1,024 saves, the Windows scripts.

**Guardian installed 2026-11-23 19:12 (source commit 9a15bb7).** Root `AgentRocko.exe` is now sha256 `fa89b123d3537e6c2b2e228e3923ea1578bcc2c2f6f57c723a6915ff41d8baeb` (was `41bb944f...`, kept as `guardian-state/guardian-updates/84b045d1.../prior.exe`). Built and qualified with `packaging/windows/qualify_guardian.py` (85 s, 146 tests; cargo is in the user profile's `.cargo/bin`, not on the Git Bash path) and installed with `update_stopped_guardian.py`. Rollback: AR stopped, copy `prior.exe` over `AgentRocko.exe`. Proven live: start 132 s, source update accepted, 11 pages 0 errors, clean stop through the installed `stop.sh` (exit 0, cleanup 4.2 s, distro stopped). It carries: reproducible build (`/Brepro`), ownership before terminate/unregister/apply/rollback (item D), O10, F14. **B6 is not closed by it:** the manifest still names `1aa6bbfc...`; closing needs the manifest/start-time hash work (design H2/H3). Second review declined: check-to-use window before `wsl --unregister`; `wsl_owner.ps1` does not resolve junctions (identity record will cover it). Out of step: `packaging/windows/prepare_runtime_replacement.py:176` still has the old whole-file pyproject rule.

**From the test map (`.team/out/safety-net/TEST-MAP.md`, 2026-11-23), broken on every OS:**
- T1. `CapabilityInvocation(**payload)` with a cyclic payload raises `RecursionError` in `_clone_payload` (`src/agent_rocko/contract_spine/capability_invocation.py:222`) before the cycle check; documented behaviour is `ValueError`. Real bug.
- T2. `tests/test_cli.py` three `test_top_level_serve_*` tests exit 1 with "artifact_store must be ProductArtifactStore or null".
- T3. Stale expectations: `test_omni_source_transfer.py:120` (11 engines, now 13 with `yue2`); `test_omni_comfy_lock_inventory.py` 3 of 8 (pins on `omni-engines.json` and this ledger); `test_portable_contract.py` two tests (capability id list, "RESERVED FOUNDATION SLOT").
- T4. 2026-11-24: 68 tests in the six CLI job files (`test_job_end_table` 32, `test_job_stop_keeps_work` 12, `test_login_copy_and_patch_stay` 8, `test_step5_audit_review_fixes` 8, `test_job_record_whole_bounded_and_truthful` 5, `test_login_back_after_restart` 3) fail in the distro when run from `/mnt/e` with the test venv, identically on a clean extract of HEAD (f77fb65) and on the working tree: `KeyError: 'job_root'` / `'records'`, `OwnToolsError ... a program folder overlaps a protected place: /mnt...`, `cli_sandbox_unavailable`. Looks like the "real child" tests need the sandbox and a non-/mnt program folder; not looked into. Until then these six files give no signal on Linux here. Lists: `.team/out/storage-engine/linux/compare-head.txt`, `compare-work.txt`. Also: stopping AR shuts the distro down and kills a test run in it; run the Linux tests only with AR stopped and staying stopped. Tried 2026-11-24: run from a copy of the committed tree on the distro's own disk (`/var/tmp/ar-tree`, script `.team/out/storage-engine/linux/native-run.sh`): the `/mnt` refusal goes away, but the real-child tests still fail, now mostly with "The worker's own-tools job on codex ended without a result" (`cli_job_fabric.py:4265`) and timeouts waiting for a capture. So the mounted folder was only the first obstacle; the stand-in CLI child does not produce a result in my test environment (sandbox or child set-up, not looked into further). Needs someone who can run inside the distro to trace one test.
- T5. 2026-11-24: `tests/packaging/test_catalog_source_adoption.py` gives 12 errors (1 passed) on the committed tree, on Windows and in the distro alike: `ValueError: Engine source update: invalid immutable identities` (`src/agent_rocko/engine_source_updates.py:16`) raised in the test set-up. Not looked into; it is the test for catalog adoption at a source update, so that path has no working test.
- Windows: 82 collection errors (73 files via `os.O_NOFOLLOW` at `cli_job_runner.py:686`, 8 `fcntl`, 1 `lmstudio` not installed). A proposed `tests/foundation/conftest.py` hook turns exactly these POSIX-only messages into skips on Windows; not applied yet.

**My slip, 2026-11-23:** I told the storage-fix worker the `fence-probe-*` leftovers are folders; they are files (0 B, 0 B, 1 B). The live preview then listed them as "not recognised". Correction sent the same evening.

**Linux test runs are possible now (2026-11-23).** A test-only venv with pytest lives in the distro at `/var/tmp/ar-test-venv` (28 MB, `--system-site-packages`, changes nothing of AR's Python). Run files with `MSYS_NO_PATHCONV=1 wsl.exe -d linbox-Agent_Rocko -u root -- bash /mnt/e/AgentRocko/.team/out/storage-engine/linux/run.sh <test files>` (AR stopped; temp in the distro's `/tmp`). The distro Python has no `PIL`, so tests importing it do not load there. First results: storage engine 60 passed 1 skipped; retention preview, disk space, harness settings, source update, capability invocation: 220 passed.

**Storage engine findings (637d294), still open:**
- S1. Media stays protected as "owner unknown" for producers that never register their work where the engine can read it: `comfy_bridge` parent ids, `creator_production`, `vme_speech_runtime` batches, `browser_vision` requests. Each needs a reader that says "ended".
- S2. `cli-jobs` (about 7 GiB here), `self-build` (4 GiB), `application-updates`, `own-tools-source` are measured only: no owner records that an entry is finished. Each needs its owner to say so.
- S3. A lineage parent is freed only on a later run, after its children went.
- S4. `keep_update_rollbacks` and `min_free_gb` are declared and unused until update bundles and the keeper exist.

**Storage panel and Rocko's cleanup proven live 2026-11-23 (7b7b8f4).** Settings > System > Storage: keep settings shown, Check storage gave a row per category, Preview and Clean now worked, the confirm repeated the numbers, cancelling cleaned nothing. One real cleanup: 58 generated media items (32 MiB), 1 clone cache (11 MiB), 8 test leftovers (3.48 GiB); distro used space 73 to 69 GB. Rocko: read the inventory with no card; in Full auto an apply raised the card "Clean up storage · Remove 1 items (8.0 KB)", approval ran it, `storage-last-run.json` says `requested_by: assistant`. **My slip:** the first cleanup was meant for test leftovers only; my script's tick selector matched nothing (the ticks sit in `li`, not `label`) and I did not verify before clicking, so the default ticks (all but uploads) were applied. Within what the user asked ("clean all media out"), but not what I intended in that step. The script now verifies ticks and stops otherwise.
Left in the library after it: 18 used by a project, 1 on a canvas, 31 lineage parents, 50 with no generation record (never cleaned by the engine), 5 uploads.
Live nits, to fix:
- SN1. Check storage took 436 s (Preview 4 s, Clean 12 s): the size walk of the big measured-only folders. Too slow for a button.
- SN2. Rocko calls the freed counter "a recent shrink". The status wording must say freed by cleanups; the disk file has not been shrunk.
- SN3. The tool description does not say how to ask for "everything that is not protected" (`older_than_days: 0`); Rocko used the keep settings for that request and planned nothing.
- SN4. Card grammar "1 items"; the category ticks have no label element (not reachable by label).
- SN5. The panel does not show the last run from before a restart; some keep settings are editable in two places (Storage and Connections).
- SN6. The turn footer shows "0 tools" on turns that used tools, and "no file changed" after a cleanup (older behaviour, not from this piece).

**F15. Every start asks the person for a Windows approval (UAC) to attach the models disk.** `guardian-state/operations.jsonl` shows `guardian.model-storage.elevation` `requested` then `answered` at each of the seven starts on 2026-11-23 (7 s to 220 s), and `cancelled` (code 1223, about 2 minutes) at the 23:27 start when nobody answered; the guardian then leaves an "Agent Rocko" window open and AR does not serve. The approve-once option that avoids the prompt is off here. Consequences: I cannot start AR unattended; a portable release prompts at every start. Belongs with the guardian piece (attach without elevation, or approve-once as the guided default). Not live-checked because of it: 46b14b0 (keeper, fast Check storage, Rocko's wording).

**F16. A start whose server cannot load hangs silently; and a start installs whatever is in the tree.** 2026-11-24 00:00: the user approved a start while two workers were mid-edit (my mistake: I asked for it). The source update installed a `tts_application_services.py` with one NUL byte (a worker's transient state); `agent_rocko.cli` could not import, no server process existed, and the window sat at "starting the configured app server directly..." for about ten minutes with no error and no automatic rollback. Closing the window made the guardian record `application-source.result rolled_back` and restart on the previous installed source (7b7b8f4), which served. So the rollback works but only after a person closes the window. Fixes wanted: the host or guardian notices that the server process exited or never listened, says so, and rolls back by itself; the source update compiles (`py_compile`) every changed `.py` before applying. Rule for me: ask for or make a start only when the tree is committed and no worker is running; the pending source is retried at the next start.

**F17. The guardian can never see that the server is gone while the distro runs.** Found 2026-11-24 by the worker on F16. The guest probe (`native/windows_guardian/src/backend_check.py`, run as `python -c <script>`) reads every `/proc/<pid>/cmdline` including its own, and its own script text holds the three names it looks for, so `procs` is always `serve,start,stop`; `judge` (`backend_check.rs:153`) then holds with "stop-running" before any "Gone" condition. Evidence: `guardian-state/backend-check.sample` from a healthy start says `procs=serve,start,stop`. This is why F16 hung, and the same holds for the monitor after ready (`Episode::round`). In work (worktree `updater-compile`): a new `others=` token that leaves the probe out, used only by a new rule during a source update's trial start (dead server on two rounds: roll back and restart on the previous source). Deliberately not changed yet: `procs` itself and the after-ready monitor, because that would switch on "backend lost" paths that have never run; decide after `others=` has been seen live.

**Guardian installed 2026-11-24 02:25 (source commit 042046e).** Root `AgentRocko.exe` is now sha256 `07a950caa1610ea858b9d0618c7deb6641865923e4feb795a13edab77f286b6a` (was `fa89b123...`, kept as `guardian-state/guardian-updates/1a8c8595.../prior.exe`). Qualified in 68 s (`.team/out/guardian/qualify-1124/qual.json`, status passed, clippy clean, 156 tests). It carries the compile check in the embedded updater (F16) and the trial-start rule for a dead server (F16/F17). Rollback: AR stopped, copy that `prior.exe` over `AgentRocko.exe`. NOT live-checked yet. To check at the next starts: (1) normal start: `guardian-state/backend-check.sample` ends with `others=...` showing `start` or `serve`, never fires; (2) the first start does a full source check (helper hash changed); (3) forced failure: a change that compiles but fails at import (a module-level `raise SystemExit(1)` in a module `agent_rocko.cli` imports): expect within about a minute `backend-lost` / `source-update-server-gone`, `application-source.server-gone`, a new `last-error.log`, `rolled_back`, then ready on the old source; revert the edit; (4) a shutdown during a trial start ends as the person's stop. Known behaviour change: a checkout with a file that does not compile stops every start at the "could not be prepared" dialog naming the file (before: started on the installed source after an earlier rollback). Changing that to "start on installed source with a notice" needs a distinct exit code in the updater and `application_source.rs:302-305`.

**Live check 2026-11-24 05:26 (one start, new guardian 07a950ca, commits 46b14b0, 4768290, 6888cb5, af7b8e2, 042046e).** Start ready in 85 s, source update applied, `backend-check.sample` says `procs=serve,start,stop others=serve` (F17 confirmed live; the new token is right). Storage panel: last run shown on open, ticks inside labels, keeper switch saves off and on, "Check storage" 75 s (was 436 s; folder sizes keep measuring after it, some sizes lower bounds), new row "Working copies of ended CLI jobs": 6 items, 132.5 MiB, all kept (3 read by next review, 3 work not saved). Models page: 0 problems. Log since start: 0 ERROR rows, no `routing_check_unfinished` (L5 fixed live). Rocko (Claude sonnet route): fleet `status`, `presets`, `load_presets` read with no 413; summary answer with "10 more exist" (L3 fixed live). Keeper: first pass 10 min after start, `storage.keeper.pass`, `requested_by: keeper`, freed 0 bytes, `cli-job-copies` not in its list. Nits: the job-copies tick label is a whole sentence (shorten; put the rest in the note under it); the footer still says "0 tools" after three tool calls (SN6); Rocko reports 84 stopped private workers, ComfyUI ones marked failed (stale worker records, not looked into); 69 route status entries against 20 configured routes. Not yet done: the forced import-failure start for the guardian's rollback.

**F16 proven fixed live 2026-11-24 05:38.** With a deliberate module-level `raise RuntimeError` appended to `src/agent_rocko/cli.py` (uncommitted, removed afterwards): the start applied the update, the server failed at import, and 94 s after launch the guardian recorded `runtime.backend-lost` / `source-update-server-gone`, `application-source.server-gone` / `rollback`, `runtime.stopped` (backend-lost), `application-source.result rolled_back`, then `runtime.started` and `runtime.ready` on the previous source about two minutes later. One Windows approval for the whole sequence, nobody touched the window. `last-error.log` has the reason and the service log's traceback. Nit for the next guardian build: the 1500-character cap on the service log tail keeps the beginning of the 2048-byte tail, so the final line (the actual `RuntimeError: ...`) is cut off; keep the end instead. Still to do with what is now known live (`others=` is right): let the general `procs` reading and the monitor after ready use the corrected process list (F17), as its own reviewed step.

**O13. Skill publishing has no caller.** About 2,600 lines serve qualifying and publishing a skill; nothing in `src/agent_rocko` calls them and `config/product/published-skill-routes.json` ships empty. From a name search; an indirect call would not show.

---

## From the first live check with Playwright, 2026-11-23

**L1. Media > Library shows "The Media Library is unavailable. media_type is invalid" and lists nothing.** The server answers 200 with 24 artifacts (`GET /api/ui/v1/artifacts/curation?action=media_page`). 17 of them, all from producer `workspaces.project_file`, have `media_type` `text/plain; charset=utf-8`. The page's check `artifactMediaFamily` (`src/agent_rocko/ui/artifact-client.js:467-470`) refuses any media type containing whitespace, and one refusal fails the whole page, so the 7 PNG images on the same page are hidden too. Hurts: the Media Library is unusable on this installation as soon as a project text file is in the first page. Two ways to fix (not done, nobody asked): accept a parameter after `;` in the page's check, or have `workspaces.project_file` store the bare type; either way one bad item should not blank the page. Not related to the settings move. One reader (me), seen in the running app; evidence in `.team/out/ui-check/` (`media-2.png`, `media-calls.json`).

**L2. The header showed "Unavailable" and "Reconnecting, showing last known status" once, for a moment, on the Media page** (screenshot `tour-06-media.png`), then "Ready" on every later visit. Not reproduced; cause not looked for.

---

## From the second live check, 2026-11-23 (after the first three foundation fixes)

**Fixed and proven live:** L1 (Media > Library): 24 items listed including the `text/plain; charset=utf-8` files, every family filter loads, no error. B3 and the on-demand store: AR started with the new start-up code, no record was skipped at this start (so the skip paths themselves were not exercised live), the video editor and on-demand list work.

**B2 fixed in source, not exercised live.** Tests cover it (new tests fail on the old code). Three real Full auto messages with an action limit of 1 never reached the limit: reads do not count, and a worker's file writes run inside a CLI job that does not go through the per-call count.

**L3. Fleet `status` is too big for the model.** Rocko's call `application.models.fleet` with `{"action":"status"}` came back `tool.response_too_large` (413); the receipt says succeeded while the service result is a failure. Seen once, 2026-11-23.

**L4. The message's action limit does not bound a workflow's worker.** With limit 1, Rocko's single `orchestrators.start_change` started a workflow whose worker edited and whose reviewer approved; no limit refusal anywhere. May be intended (the worker runs as a CLI job in a sandbox); to settle with the permission levels design.

**L5. `orchestrators.read.routing_check_unfinished` errors at start.** Five ERROR rows in the first minute while the Chat page was "Connecting to Rocko"; the page then loaded. Transient, seen once.

**Storage facts measured live:** library media is 163 items, 74.6 MB (2.0 MB images, 3.1 MB audio, 1.4 MB browser screenshots unreferenced; the rest protected by operation references). The artifact store is 1,561 items, 15.19 GiB, of which 15.11 GiB is 540 installed component pack blobs. Generated and test leftovers elsewhere: `cli-jobs` 7.2 GiB, `self-build` 4.0, `dev-tests` 2.1, `harness` 1.6, `qualification` 1.3, `application-updates` 1.2, `observability` 1.1. The distro uses 77.6 GB of a 78.9 GB disk file; root is mounted with `discard`.

## From the search guard change, 2026-11-23

Found by the Codex reviewer while reviewing the one-line change that lets searches start at `docs/my_notes`. Both were there before the change; skipped because the change was only to add that folder.

**G1. `rg -e <pattern> <folder>` is refused even for an allowed folder.** `.claude/hooks/search_guard.py:104`: the `-e` option's value is skipped, then the folder is taken for the pattern and the search root falls back to `.`. It errs on the safe side (it blocks too much, never too little). Workaround: write `rg <pattern> <folder>` or use the Grep tool. One reader (Codex); I read the lines and agree.

**G2. The guard compares path text and does not follow links.** `.claude/hooks/search_guard.py:21-54`: a link placed inside an allowed folder (`src/agent_rocko`, `tests`, `docs/my_notes`, a crate under `native`) that points at a refused folder would be searched. No such link exists that I know of; it applies to every allowed folder, not only the new one. One reader (Codex); I read the lines and agree.

---

## Not bugs (checked, kept here so they are not raised again)

- **A comment says the safety floor "always waits for the user"; the code returns early under the Full auto master switch** (`application_source_update.py:50-59`, `:185`). With the master switch on, a self-build change to the safety files and to the whole safety list installs without waiting for a person. **Confirmed as intended by the user, 2026-11-23:** "Yes. I want AR to be able to have full autonomy if user says it can be. There are to be levels of permissions from guarded to full auto." So the code is right and the comment at `:50-52` is stale (a one-line comment fix, not done).
- **Rocko's own-tools chat turn is Claude-only and off by default** (`chat_native_turn.py:39`, setting `rocko_cli_own_tools`). An opt-in setting, documented as such.
