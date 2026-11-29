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

**B1. Harness settings can no longer be saved after revision 1024.** PARTLY FIXED in source 2026-11-24 (38b4cd0): a backup that fails after its notice is saved and before the model starts (context does not fit, ceiling, admission) is saved as `model.execution.failed` and the chain goes on; a Stop wins over a backup and closes a never-started turn for good. Design notes: `.team/out/backup-chain/DESIGN.md`. OPEN, not to be worked on without the user's word: (a) a backup that fails in `fabric.notify` before anything of it is saved (route resolution, executor check, system context) is still not followed (strict-xfail test `test_a_backup_that_fails_before_its_turn_is_saved_is_followed_by_the_next_candidate`); (b) the same failure on the FIRST model gets no backup: `_prepare` skips it as `limits_used` because only the turn runner saves the limits; (c) no backup after a restart between a failure and the backup decision, for ordinary failures too (`after_failure` is called only from the failing turn's own except blocks, `orchestrator_fabric.py` about :5471 and :5738); (d) a Stop accepted in the instant the next backup request is being saved does not stop that backup (the person can stop the backup turn itself); (e) a stopped notice that could not be closed because the next turn held the chat is refused through an in-memory set only (`_stopped_notices`); a restart before its next attempt leaves it resumable; (f) pre-existing: after a backup runs, `_left('chat-one')` reads `max_turns` 7 while the backup was given 8; (g) side effect to know: a workflow-completion notice stopped before its start now settles as `cancelled` instead of `blocked`. Live check: `.team/out/backup-chain/DESIGN.md` gives the steps (needs a route with a very small context size; undo afterwards).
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

**F8. More services stop the start on one bad record.** Survey in `.team/out/startup-robust/START-SURVEY.md`: lease and journal reconciles (comfy workflow runtime and catalog, beat and audio leases), whole-store opens (workspace, git, creative leases, vme application, observability, canvas, control receipts, team adoption), runtime updates and component setup scans, and the local model fleet's deliberate stop at `cli.py:2068-2072` (the user's call). The render, on-demand store, the shared restore helper (six services), hosted media and comfy extension jobs are fixed in source. 2026-11-24 (bad-row commit): P6 done as `DurableJobDocumentStore.enumerate_current_checked` plus `discard_damaged` (quarantine file under `damaged/` beside the database); P2 done for runtime updates. STILL OPEN: Comfy workflow runtime start loops and catalog journal (P3, `comfy_workflow_runtime.py` about :1880, :1914, :2063); whole-store opens (P4); the fleet's deliberate stop (P5, the user's call); `component_setup_jobs.py` start loop and `status()` (a damaged setup row stops the start and makes every setup notice retry for ever; left because its rows gate a later installer run: needs its own careful piece); request paths where a damaged row fails only that request (table in the worker's report: catalog pages, creator production, speech, tts history, release scopes).

**F9. Skill publishing is not stale** (corrects O13): it backs the live capabilities `skills.routes.read` and `skills.routes.manage`; only the publish-side methods have no caller. (stale-code trace)

**F10. Leftover temporary render files.** A render ended as failed for an unknown phase leaves `temporary/vme-render-<sha>.mp4` and `.work` in the artifact store; nothing sweeps that folder, and reusing the operation id then fails with `vme.render.preexisting_temporary_state`. 2026-11-24: still open and now more visible: an unknown phase ends `indeterminate` (not failed) and a refused Recover or a Cancel of an inactive indeterminate render keeps `temporary/vme-render-<sha>.mp4` and `.work` for good; nothing sweeps them. Right home: a storage cleanup category for the kept temporaries of ended render records, with the person's say. FIXED in source 2026-11-24 (render-leftovers commit): storage category `vme-render-temporaries` ("Kept files of ended video renders"), chosen by the person only; the Video page says why a Recover was refused. Behaviour change with it: imported media, CLI job copies and kept render files start unticked in the Storage panel and are not in Rocko's plan unless the request names them (job copies used to be included). Open question noted: the job-copies apply step identifies a copy by device and inode (`storage_cleanup.py` about :653); on Linux a replaced entry can get the same inode back; the render category re-measures instead. Check whether job copies need the same re-measure.

**F11. Recover may import a cut-short render.** `vme_render_runtime.py` about `:2469`: Recover probes whatever file sits at the operation's temporary output path and imports it when it is playable; it does not check that the encode finished or that the length is what was asked. An interrupted encode can leave a shorter playable MP4. Applies to every interrupted render, old behaviour. (Codex review of the start-up piece, 2026-11-23) FIXED in source 2026-11-24 (render-recover commit): Recover needs the last saved encoding attempt to be `completed` and refuses a file more than max(0.5 s, one frame) shorter than the plan; refusal keeps the file, code `vme.render.output_not_recoverable`, reason in `result.diagnostic` (the page shows only the code: a plain sentence on the Video page is still owed). Renders saved before this change have no completed mark and are refused. Not fixed, declined as rare: when saving the encoding attempt fails after ffmpeg finished, the finished temporary file is cleaned up and the render fails.

**F12. A fix to a start script takes about six hours to install.** Changes under `packaging/linux` are not installed at a normal start (`update_application_source.py:501-519`); the lightest existing path is `build-portable.ps1 -SourceRefresh` plus the guardian's Linux replacement, which is not usable today (no `rootfs-component-build-receipt.json` in the build folder or the root; newest qualification evidence 2026-10-16), so only a full build (about 2 h) plus the switch (4 h 03 min on 11-16 by `guardian-state/operations.jsonl`: state save 62 min, recovery export 164 min) works. Against the user's intent that updates go live at restart. Proposed: the guardian's embedded updater gets a narrow allowlist of start-time-only scripts it may copy from the checkout with its usual journal and rollback (guardian design, section 1.8). (guardian piece, by reading, 2026-11-23)

**F13. The window program at the root matches no current source.** `AgentRockoRuntime.exe` contains `X-Agent-Rocko-Runtime`, which no host source has today; its build receipt certified a stale 10-19 exe. There is no host-only install path (`prepare_runtime_replacement.py:239`). Rebuilding the host is therefore a behaviour change. (guardian piece, 2026-11-23)

**B6 settled 2026-11-23:** source and manifest agree; the root `AgentRocko.exe` (`41bb944f`, installed 11-15) is the old one. The 11-16 build's guardian (`1aa6bbfc`, in `build/portable/AgentRocko-0.1.0-20261116-194045/`) was never installed because the envelope switch does not carry the guardian. Fix without code: install it with `packaging/windows/qualify_guardian.py` and `update_stopped_guardian.py` (note: `qualify_guardian.py` ignores `CARGO_TARGET_DIR`). **O10 settled by reading:** stop should run the installed `stop.sh` like start (`main.rs:2293`, host `main.c:2116`).

**F14. Any edit to `pyproject.toml` outside package-data refuses the start.** Seen live 2026-11-23: the stale-code removal shortened `[tool.agent-rocko.verification] focused` (a stored test command, not a build setting) and the guardian stopped with "Source changes could not be prepared ... Dependency/build input changed: pyproject.toml; use a runtime build". The rule (`packaging/linux/update_application_source.py:523-540`) compares the whole file except `tool.setuptools.package-data`. Worked around by restoring the file byte for byte (e44735c); `tests/foundation/test_repository_import_coherence.py` names the six removed test files as retired. Fix: compare only what a build reads (`build-system`, `project`, `tool.setuptools`), which needs a guardian build because the guardian embeds this script. Rule for workers meanwhile: do not edit `pyproject.toml` or `config/product/shared-python-graph.json`.

**F6 fixed and proven live 2026-11-23:** Settings > System > Storage cleanup preview ran 287 s and ended "complete": 1,139 unreferenced evidence items (12.4 MiB, an upper bound), 13 folders listed as not read, three `fence-probe-*` test leftovers named as safe to remove, and a "What each folder is" section. No errors. The preview is read-only; there is still no cleanup action (storage design).

**Second wave live check 2026-11-23 (after 4b373b2 and e44735c):** AR started (212 s to ready), all 11 pages loaded with 0 console errors and 0 failed API calls, API > Server shows `http://127.0.0.1:10190` from the running address. Not exercised live: the free-space refusal, the rate-limit wait, harness settings past 1,024 saves, the Windows scripts.

**Guardian installed 2026-11-23 19:12 (source commit 9a15bb7).** Root `AgentRocko.exe` is now sha256 `fa89b123d3537e6c2b2e228e3923ea1578bcc2c2f6f57c723a6915ff41d8baeb` (was `41bb944f...`, kept as `guardian-state/guardian-updates/84b045d1.../prior.exe`). Built and qualified with `packaging/windows/qualify_guardian.py` (85 s, 146 tests; cargo is in the user profile's `.cargo/bin`, not on the Git Bash path) and installed with `update_stopped_guardian.py`. Rollback: AR stopped, copy `prior.exe` over `AgentRocko.exe`. Proven live: start 132 s, source update accepted, 11 pages 0 errors, clean stop through the installed `stop.sh` (exit 0, cleanup 4.2 s, distro stopped). It carries: reproducible build (`/Brepro`), ownership before terminate/unregister/apply/rollback (item D), O10, F14. **B6 is not closed by it:** the manifest still names `1aa6bbfc...`; closing needs the manifest/start-time hash work (design H2/H3). Second review declined: check-to-use window before `wsl --unregister`; `wsl_owner.ps1` does not resolve junctions (identity record will cover it). Out of step: `packaging/windows/prepare_runtime_replacement.py:176` still has the old whole-file pyproject rule.

**From the test map (`.team/out/safety-net/TEST-MAP.md`, 2026-11-23), broken on every OS:**
- T1. `CapabilityInvocation(**payload)` with a cyclic payload raises `RecursionError` in `_clone_payload` (`src/agent_rocko/contract_spine/capability_invocation.py:222`) before the cycle check; documented behaviour is `ValueError`. Real bug. FIXED earlier (338a044); confirmed 2026-11-24: a cyclic payload gives `ValueError ... cyclic reference`.
- T2. `tests/test_cli.py` three `test_top_level_serve_*` tests exit 1 with "artifact_store must be ProductArtifactStore or null". FIXED 2026-11-24 (e6f4b70): the tests were strict-xfail with stale stand-ins; they now use stand-ins of the real classes and run in a scratch folder (before, they wrote `state/`, `cache/`, `logs/` into the working directory). 31 pass on Windows; Linux not run.
- T3. Stale expectations: `test_omni_source_transfer.py:120` (11 engines, now 13 with `yue2`); `test_omni_comfy_lock_inventory.py` 3 of 8 (pins on `omni-engines.json` and this ledger); `test_portable_contract.py` two tests (capability id list, "RESERVED FOUNDATION SLOT"). 2026-11-24: source-transfer and portable-contract tests already pass (338a044). STILL RED: `test_omni_comfy_lock_inventory.py` 3 strict xfail, and the fault is the ledger `config/product/omni-comfy-lock-inventory.json`, not the test: five evidence pins are behind the files (`omni-engines.json`, `omni-source-transfer.json`, `engines/omni/server/config.py`, `ace_step_loaders.py`, `audio_lab_loaders.py`), no family record for `yue2` (its `dependency_policy: shared_native` is not allowed by `contracts/product/omni-comfy-lock-inventory.schema.json:447-451`), no conflict record for `optimum` (donor `>=1.17,<2.0` vs lock `2.0.0+agentrocko.1`), and three evidence files live under git-ignored `artifacts/maintenance/port19-comfy-source/`. Regenerating the ledger needs a contract change and decisions; this belongs to answer 5 (things that must match).
- T4. 2026-11-24: 68 tests in the six CLI job files (`test_job_end_table` 32, `test_job_stop_keeps_work` 12, `test_login_copy_and_patch_stay` 8, `test_step5_audit_review_fixes` 8, `test_job_record_whole_bounded_and_truthful` 5, `test_login_back_after_restart` 3) fail in the distro when run from `/mnt/e` with the test venv, identically on a clean extract of HEAD (f77fb65) and on the working tree: `KeyError: 'job_root'` / `'records'`, `OwnToolsError ... a program folder overlaps a protected place: /mnt...`, `cli_sandbox_unavailable`. Looks like the "real child" tests need the sandbox and a non-/mnt program folder; not looked into. Until then these six files give no signal on Linux here. Lists: `.team/out/storage-engine/linux/compare-head.txt`, `compare-work.txt`. Also: stopping AR shuts the distro down and kills a test run in it; run the Linux tests only with AR stopped and staying stopped. Tried 2026-11-24: run from a copy of the committed tree on the distro's own disk (`/var/tmp/ar-tree`, script `.team/out/storage-engine/linux/native-run.sh`): the `/mnt` refusal goes away, but the real-child tests still fail, now mostly with "The worker's own-tools job on codex ended without a result" (`cli_job_fabric.py:4265`) and timeouts waiting for a capture. So the mounted folder was only the first obstacle; the stand-in CLI child does not produce a result in my test environment (sandbox or child set-up, not looked into further). Needs someone who can run inside the distro to trace one test.
- T5. 2026-11-24: `tests/packaging/test_catalog_source_adoption.py` gives 12 errors (1 passed) on the committed tree, on Windows and in the distro alike: `ValueError: Engine source update: invalid immutable identities` (`src/agent_rocko/engine_source_updates.py:16`) raised in the test set-up. Not looked into; it is the test for catalog adoption at a source update, so that path has no working test. FIXED 2026-11-24 (e6f4b70): the fixture request lacked `dependency_identities`, which every real writer includes; 13 pass.
- T6. 2026-11-24: the distro's Python has no `PIL`, so `test_hosted_media_runtime.py`, `test_hosted_media_application_services.py` and `test_creative_hosted_billing_boundary.py` cannot be collected on Linux with my test venv (one such file in a run stops the whole run at collection: check the run really ran). They run on Windows only.
- T7. 2026-11-24: `tests/foundation/test_vme_audio_generation.py` has 15 failures on Linux at main (and the same 15 with the render-recover piece); reason not looked into. List: `.team/out/storage-engine/linux/c2-render2-main.failed`.
- T8. 2026-11-24: `test_vme_beat_analysis.py::test_shutdown_fences_submissions_cancels_active_work_and_is_idempotent` failed once on Windows and once on Linux in loaded multi-file runs of the bad-row piece; passes alone (5 of 5 on both trees), as a file (3 of 3) and in the original file order. Taken as a timing flake under load; watch it.

**Scope rule from the user, 2026-11-24:** "do not go any further out of scope, finish what you started now. New bugs you find that out of scope put th the bugs file." Everything listed as open above stays here until the user picks it. Also recorded and not started: the component-setup start loop on a damaged row (see F8), the job-copies identity check (see F10), AR's own tool loop writing activity rows as a blocking write (see SN6), T3 ledger, T4, T6, T7, T8.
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
- SN4. Card grammar "1 items"; the category ticks have no label element (not reachable by label). 2026-11-24: the job-copies title is short now, note under the tick (a9f799c); not live-checked.
- SN5. The panel does not show the last run from before a restart; some keep settings are editable in two places (Storage and Connections).
- SN6. The turn footer shows "0 tools" on turns that used tools, and "no file changed" after a cleanup (older behaviour, not from this piece). 2026-11-24 (a9f799c): the footer counts live activity rows of kind `tool` (`ui/app.js` about :8789); the own-tools turn on a CLI login sent none and now does. Unproven that this was the path of the live turn: check at the next start on both paths (own tools on a CLI login in Full auto, and AR's own loop). "no file changed" is right by its own rule (`owner_turn_record.py:326` counts workflows and project-file tools); the wording can still mislead after a cleanup. AR's own loop sends its tool rows as a blocking write on the chat thread (`mediated_model_tools.py` about :5251, :5414): a page that stops reading can delay that loop; not changed.

**F15. Every start asks the person for a Windows approval (UAC) to attach the models disk.** `guardian-state/operations.jsonl` shows `guardian.model-storage.elevation` `requested` then `answered` at each of the seven starts on 2026-11-23 (7 s to 220 s), and `cancelled` (code 1223, about 2 minutes) at the 23:27 start when nobody answered; the guardian then leaves an "Agent Rocko" window open and AR does not serve. The approve-once option that avoids the prompt is off here. Consequences: I cannot start AR unattended; a portable release prompts at every start. Belongs with the guardian piece (attach without elevation, or approve-once as the guided default). Not live-checked because of it: 46b14b0 (keeper, fast Check storage, Rocko's wording).

**F16. A start whose server cannot load hangs silently; and a start installs whatever is in the tree.** 2026-11-24 00:00: the user approved a start while two workers were mid-edit (my mistake: I asked for it). The source update installed a `tts_application_services.py` with one NUL byte (a worker's transient state); `agent_rocko.cli` could not import, no server process existed, and the window sat at "starting the configured app server directly..." for about ten minutes with no error and no automatic rollback. Closing the window made the guardian record `application-source.result rolled_back` and restart on the previous installed source (7b7b8f4), which served. So the rollback works but only after a person closes the window. Fixes wanted: the host or guardian notices that the server process exited or never listened, says so, and rolls back by itself; the source update compiles (`py_compile`) every changed `.py` before applying. Rule for me: ask for or make a start only when the tree is committed and no worker is running; the pending source is retried at the next start.

**F17. The guardian can never see that the server is gone while the distro runs.** Found 2026-11-24 by the worker on F16. The guest probe (`native/windows_guardian/src/backend_check.py`, run as `python -c <script>`) reads every `/proc/<pid>/cmdline` including its own, and its own script text holds the three names it looks for, so `procs` is always `serve,start,stop`; `judge` (`backend_check.rs:153`) then holds with "stop-running" before any "Gone" condition. Evidence: `guardian-state/backend-check.sample` from a healthy start says `procs=serve,start,stop`. This is why F16 hung, and the same holds for the monitor after ready (`Episode::round`). In work (worktree `updater-compile`): a new `others=` token that leaves the probe out, used only by a new rule during a source update's trial start (dead server on two rounds: roll back and restart on the previous source). Deliberately not changed yet: `procs` itself and the after-ready monitor, because that would switch on "backend lost" paths that have never run; decide after `others=` has been seen live.

**Guardian installed 2026-11-24 02:25 (source commit 042046e).** Root `AgentRocko.exe` is now sha256 `07a950caa1610ea858b9d0618c7deb6641865923e4feb795a13edab77f286b6a` (was `fa89b123...`, kept as `guardian-state/guardian-updates/1a8c8595.../prior.exe`). Qualified in 68 s (`.team/out/guardian/qualify-1124/qual.json`, status passed, clippy clean, 156 tests). It carries the compile check in the embedded updater (F16) and the trial-start rule for a dead server (F16/F17). Rollback: AR stopped, copy that `prior.exe` over `AgentRocko.exe`. NOT live-checked yet. To check at the next starts: (1) normal start: `guardian-state/backend-check.sample` ends with `others=...` showing `start` or `serve`, never fires; (2) the first start does a full source check (helper hash changed); (3) forced failure: a change that compiles but fails at import (a module-level `raise SystemExit(1)` in a module `agent_rocko.cli` imports): expect within about a minute `backend-lost` / `source-update-server-gone`, `application-source.server-gone`, a new `last-error.log`, `rolled_back`, then ready on the old source; revert the edit; (4) a shutdown during a trial start ends as the person's stop. Known behaviour change: a checkout with a file that does not compile stops every start at the "could not be prepared" dialog naming the file (before: started on the installed source after an earlier rollback). Changing that to "start on installed source with a notice" needs a distinct exit code in the updater and `application_source.rs:302-305`.

**F17 general fix committed a743946 (2026-11-24), guardian NOT yet installed.** Candidate built and qualified: `.team/out/guardian/qual-target/release/agent-rocko-guardian.exe` sha256 `148929ca9718168cf6d1840575c60cdb3cb689128497dbb36f22c8c9e17e160a`, qualification `.team/out/guardian/qualify-1124b/qual.json` (sha256 `0db6b2115a3fdcdb10d5552404c8a1e68a89e67921d266ba686684ddd5199434`, status passed, 169 tests). Install needs AR stopped (prior sha `07a950ca...`). The new probe run by hand against the live distro printed a valid line (`others=serve`, `tail_span_ms` a number). What it changes: a dead server at any start ends in about 15-30 s (was 7 min); a dead server after ready is stopped cleanly and restarted on the same source, at most 3 times in an hour, then safe mode with the reason and the error box; a live but silent server is only recorded (`guardian.backend.silent`). Judge table: `.team/out/guardian-lost/JUDGE-TABLE.md`. Live checks owed after install: normal start has no lost row; `kill -KILL` of the pid in `/run/agent-rocko/supervisor.pid` once AR is ready and idle gives `guardian.backend.lost` (`server-exited`), `guardian.runtime.server-gone`, stop, restart, ready on the same source in about a minute, and I must see whether the restart raises a second UAC prompt (code says no while the disk stays attached); a Shut down gives no lost row. Known limits, accepted: the one-hour loss count lives in the guardian process only; children that keep `run_service.py` in their command line after the main process is killed read as alive. USER DECISION OPEN: should AR ever restart a server that is alive but silent for 7 minutes (now: never, row only).

**Guardian installed 2026-11-24 10:15 (source commit a743946).** Root `AgentRocko.exe` is now sha256 `148929ca9718168cf6d1840575c60cdb3cb689128497dbb36f22c8c9e17e160a` (was `07a950ca...`, kept as `guardian-state/guardian-updates/4ea122a64a8c.../prior.exe`). Rollback: AR stopped, copy that `prior.exe` over `AgentRocko.exe`.

**Live check 2026-11-24 10:16-10:40 (one start, user present, source up to 38b4cd0).** Start ready in 90 s, source update applied, 0 ERROR rows, `backend-check.sample` has `others=serve`. PROVEN LIVE: (1) F17: `kill -KILL` of the server pid (script `.team/out/live-2/kill-server.sh`) gave `guardian.backend.unavailable`, 13 s later `guardian.backend.lost` (`server-exited`) and `guardian.runtime.server-gone`, stop at 17 s, start at 30 s, `runtime.ready` at 132 s, same guardian process, no elevation row (no second Windows prompt); `last-error.log` has the plain reason and the end of the service log from a whole line. (2) Settings live: changing the network wait and saving says "Harness settings saved. They apply now; no restart needed." (value restored to blank). (3) Storage panel: imported media, CLI job copies and kept render files start unticked; job copies has its short title, the note and plain keep reasons; the render row is there (0 items); keep-work-days label names all three. (4) Chat footer reads "43.6 s · 1 tool" after a turn with one tool call on the Claude login route (was "0 tools"). (5) Models page 0 problems. NOT PROVEN LIVE, recorded, not chased: learned watch limits (23c8c7a): the operations log has no `model_call.watched` row at all after a turn on the Claude login route, so either that route does not write the row or something is off; needs one turn on a hosted API route and a look. Backup floor and backup chain (10968d3, 38b4cd0): need a failing route. Render Recover refusal and kept-file cleanup (c104619, dfffa43): need an interrupted render. Damaged-row handling (a9cd68a): needs a damaged row. Refused-reply label in saved activity: needs a 413 reply.

**SL1. Stale words on the harness settings section.** Models > Saved connections > Harness startup still says "Changes apply on restart after active work ends." above the fields, although most fields now apply at once and the save says so. Seen live 2026-11-24. Small page-text fix (`ui/endpoint-settings.js`); not started (scope rule).

**SL2. "Save harness settings" stays disabled until a field changes**, and the page gives no hint why; found while testing, harmless. Not started.

**B1. A chat backup that fails before it starts is not followed by the next candidate.** Confirmed by a strict-xfail test (`tests/foundation/test_chat_model_backup.py`, in the small-fixes piece). A failure before `model.execution.started` (for example the context projection, `model_harness_runtime.py` about :4049) writes no `model.execution.failed`; `_prepare` skips it as `never_started` (`chat_model_backup.py` about :394-397); the person's message is answered by nobody although other backups exist. Not a small fix: every backup must name a saved failed event of the turn it replaces and there is exactly one backup per failed request. Two ways: (a) write a durable `model.execution.failed` for a pre-start failure of a backup turn (a durable-event change in the harness; the chain then works unchanged); (b) allow sibling backups of the same failed request with a per-attempt token and "tried" read from earlier notices. My recommendation: (a), because it also makes the failure visible in the record, as its own reviewed piece.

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

## Storage keep rules (storage-keep, 2026-11-24): recorded, not fixed

**SK1. A recoverable video render does not hold its input media.** Render admission records input ids without taking a reference (`vme_render_runtime.py:1810`, `:2605`). With the 30-day default the keeper can clean a clip older than 30 days that the person removed from the project while a render that used it still waits for Recover; Recover then fails on the missing source. Narrow. Fix: the render takes a reference at admission and drops it at its end.

**SK2. An old "Forever" choice becomes 30 days.** The old panel saved Forever by removing `keep_media_days`, which now means the default; the first idle keeper pass after the update can clean old finished media without the person having opened Storage. Moot on this installation (owner chose 30 days and the one-time clean removes everything). For a release: a one-time note on the Storage panel, or a migration that writes 0 where the old panel had been saved.

**SK3. The media player can still say "could not decode"** for media cleaned after its metadata loaded (`ui/app.js:7011` redraws before the cleaned-note lookup answers). Rare.

**SK4. A cleaned item can still answer 404 instead of 410** when the clean lands between the first check and the first streamed chunk (`served_ui.py:2256`). Rare.

**SK5. Download links to cleaned media** open the raw 410 words, and the "Media cleaned" note has no styling of its own. Browser screenshots may have no operation reference and so may never be cleaned (not verified).

## Automatic shrink (guardian-shrink, 2026-11-24): recorded, not fixed

**SH1. The guest measurement of a data disk is not bound to the host file.** Between the detach and the compaction a different same-user VHDX could be put at `storage\models.vhdx`; the handles held cover the folders, not the file. Same user, no elevation; low.

**SH2. Exclusion in the gap before `OpenVirtualDisk` rests on Windows' sharing rules,** not on `shrink.lock`: the approve-once task or a direct `wsl -d` start does not take the lock. Expected result of a collision is `in-use` for the shrink or a failed attach, not damage; not proven. A lock-file error other than a sharing violation reads as "no shrink running".

**SH3. The safety copy is removed at the first ready, also when that ready is on a newer generation** installed in between (the old disk is then no longer the one in use).

**SH4. A running compaction cannot be cancelled** (no documented way); a start waits for it. Time on this drive unmeasured. The model and runtime disks get no safety copy (too large); Microsoft documents that an interrupted compaction can be re-run safely.

**SH5. Unproven until the first live run:** that unelevated compaction gives back space trimmed in Linux (Microsoft: file-system-agnostic compaction looks for zero-filled blocks); `fstrim`/`findmnt`/`df --output` present in the image; that Windows lets this user compact the Administrators-made `models.vhdx`; the status window's layout.

## Permission levels (perm-levels, 2026-11-24): recorded, not fixed

**PL1. A card approved after the orchestrator was dropped to Read only still runs** (`mediated_tool_execution.py:630`, `:765`): the person's own approval is not checked against the level. Also not stopped by Read only: a CLI job already running, work prepared before the drop, tools declared read-only that write (B12).

**PL2. On Ask before actions, coordination tools run without a card** (for example `application.orchestrators.create`, `mediated_application_services.py:1559`, `:2013`), as they did in guided mode before levels. "Every action asks" is therefore not literally true for creating a child orchestrator or giving work.

**PL3. A sub-orchestrator above its master** gets the per-call Full auto table but not the message-wide Full auto features (new projects, start_change, switched repo copies, self-build candidates, Full auto context text).

**PL4. A sub-orchestrator cannot change levels from chat** unless its capability list has `models.fleet` (parity work). An orchestrator is not told its level in its context; it learns from refusals and cards.

**PL5. Rollback:** older code rejects the new guided grants that carry an action limit.

**T9. `tests/foundation/test_service_actions_before_card.py` fails 6 tests at main** on Windows and Linux (`:345`, `'Name' object has no attribute 'value'`): the test's own source scan does not handle a call whose first argument is a name. Seen 2026-11-24 during perm-levels; not caused by it (the worker saw the same 6 on the before-code).

## Sitting 2026-11-24 14:20-15:20 (user present): what the running app showed

Proven live:
- Clean: `clean.sh apply` moved 14.8 GB of test and build data aside, AR started on it (0 ERROR rows, all 11 pages open, 0 console errors), one chat turn answered on the Claude Sonnet route after I chose Rocko's model for the user (their word), then `purge` (manifest 8f21937d...). Main disk used 58.46 GB afterwards.
- Guardian 4d6feae9 installed (prior 148929ca).
- Approve once: turned on from the page, "On, confirmed by the Windows guardian"; the two later starts logged `guardian.model-storage.approve-once used` and showed no Windows prompt (ready in about 65 s and 60 s). The user reports the turn-on prompt was "a different window" than the usual one.
- Permission level: the chat select shows the four levels; picking Ask and Full auto wrote `orchestrator.permission_level.changed` rows (asked_by person, from not_set to ask, ask to full_auto).
- Shrinker: `shrink.request` on/off is taken within seconds; trim and measure at close took 15.2 s; the runtime disk was compacted WITHOUT elevation: 154,321,027,072 to 153,851,265,024 bytes (0.4 GB) in 565 s, about 273 MB of file per second, whatever comes back; a cancel request before the model disk was honoured (`cancelled`); the next start was not blocked.

**SH6 (being fixed, `guardian-shrink-2`). The main disk was not shrunk:** 3 s after the close the safety copy failed with "file in use" (os error 32): Windows still holds `ext4.vhdx` for a while after `wsl --terminate`. Skipped safely, `copy-failed`. Ten minutes later an exclusive open worked.

**SH7 (being fixed). The status window did not show** during the 565 s; the user was at the screen and saw nothing.

**SH8 (decided by the user, being built). The estimate was wrong and "always" is too dear:** the runtime disk's estimate was 1.59 GB, 0.47 GB came back; a shrink costs about 1 minute per 16 GB of file, so the 1 TB model disk is about an hour (not measured). User 2026-11-24: shrinking becomes an option in the app; after deletes the app and Rocko say what can come back and offer it; nothing shrinks by itself unless the automatic switch is on (off by default). Automatic is switched OFF on this machine since 15:41.

Not yet seen live: the main disk's first shrink with its safety copy, the removal of that copy at the next ready, the status window, the model disk (Administrators-made file), the `artifacts.cleaned` note, the Storage panel's 30-day default (panel not opened), the two new level settings on the Models page.

## Parity-1 (2026-11-24): recorded, not fixed

**PA1. A model on an older tool catalog (below 130) can call the newly opened actions** (`server.manage` `network.configure`, `settings.manage` on `user:user`, `authorize_workflow_builds`) after the normal approval; the version only gates the descriptions (review-1 finding 5).

**PA2. A model with `settings.manage` can write the four look settings at the app-wide scope `app:agent-rocko`,** changing the default for users without their own choice; older than parity-1 (review-1 finding 6).

**PA3. A wide sub-orchestrator cannot give capabilities to the agents it creates** (`create_capsule` wants a child's list inside the parent's SAVED list, which is empty): it can make tool-less workers or an empty-list (wide) sub-orchestrator only. Open decision.

## Guardian shrink 2 (2026-11-24 evening): recorded, not fixed

SH6, SH7, SH8 are built (commit after 803921d): wait up to 3 minutes for the disk file, topmost status window with a `guardian.shrink.window` log row, shrink on request. Candidate 602670f8f1b451ce75b5cde972707a715767dc4c83ce592f9b505156fb54fd86, qualification `.team/out/guardian/qualify-1124d/qual.json` sha256 43a44925d3380e51f154a89a14cf8582a92dc361b8e5fd66a7ded3294be5bb1f, passed; NOT installed. Why the window stayed hidden was not proven; the next live close shows it from the log row.

**SH9. The app's "can come back" figure uses the disk file size from the last ready,** so after a session in which a disk file grew and its files were deleted again the page understates it and may refuse a disk the guardian would shrink. For a data disk the app trusts whatever filesystem is mounted at the expected path.

**SH10. The request file also carries `automatic on|off`,** which clears a pending one-time request (by design; review finding 5).

**SH11. A guardian rolled back to the older build while a schema-2 `shrink.status` is left** makes the app accept a one-time request the old guardian discards; "Close and shrink now" then just closes.

**SH12. A status read racing the guardian's take can show a request that was just withdrawn;** the open Storage section does not poll.

**T10. Guardian tests `restart_tests`, `startup_wait_tests`, `startup_progress`, `source_fingerprint` name temp folders by process id plus a counter and never remove them;** when Windows reuses a process id about 13 fail together (seen once in 6 runs). Inside the Codex sandbox the scratch-VHDX test and two startup-monitor tests fail; they pass outside it (qualification passed).

**No "remove a downloaded model" action exists in AR** (page or tool): the shrink offer after deletes covers storage cleanup and bulk media delete only, both on the main disk. **Rocko has no tool to close AR:** a shrink he requests runs at the person's next close.

## Shrink app side and parity 2 (2026-11-24 night): recorded, not fixed

**SA1. `shrink.status` with an absurdly long integer (thousands of digits) is rejected whole by the JSON reader,** so the section reads "not known" and refuses requests, cancel included; quoted timestamps are not bounded. Needs a deliberately damaged file.

**PB1. A save that mixes a stop switch or never-asks with other fields goes to the ordinary card** (the person's approval) without the "turn started by the person" check.

**PB2. Four settings stay card-only for a model** (`safety_self_install`, `windows_python`, `payload_folder`, `payload_address`): changeable from chat, always with the card. Asked the user whether they should follow the optional switch; no answer yet.

**PB3. Catalog 130's `application.models.fleet.effects` description passes 4096 characters with the `contracts.read` hint;** 130 never shipped and 131 (4087) is current.

**PB4. Before parity 2 an API client with `models:manage` could turn the confirm switch off and loosen the stop switches;** now refused with 403 (behaviour change for such clients).

## Sitting 2026-11-24 17:35 (user present): seen live, not fixed

**AO1. Installing a new guardian breaks approve once.** After the update to 602670f8 the start said "Approve once is on, but its Windows task is missing, changed or failed: Windows was asked instead" (`guardian.model-storage.approve-once changed {"detail":"program"}`): the helper lives in `C:\Program Files\Agent Rockottach-<id>` and the task names the old one. Repaired by turning it on again (one more Windows prompt). Every guardian update costs two prompts until this is fixed.

**AO2. The start window clips that message:** two lines show, the second cut through the middle (user's screenshot).

**SU1. "Close Agent Rocko and shrink now" is not on the page;** only "Shrink at the next close" shows in Settings > System > Storage.

**SU2. The model disk is pre-ticked for 1.6 GB at 64 minutes.** Pre-ticking should follow the worth-its-time rule, not the 1 GB floor.

**SU3. The confirmation is the browser's native confirm box,** and sizes are GiB values labelled "GB" in the list ("Disk file 79 GB" for an 84.66 GB file) while the confirm box says GiB.

Seen working: the section's figures (main disk about 24 GB, 6 minutes), the request reaching the guardian (`guardian.shrink.options once`, `shrink.once`), schema-2 status at ready.

### Result of the main disk's first shrink (2026-11-24 17:41 to 19:49)

Proven: request from the page, `guardian.shrink.window shown` (visible true, topmost FALSE; the user confirmed seeing it), wait-for-release worked (no copy-failed), safety copy made and SHA-256 verified, compaction unelevated, 84,662,026,240 to 62,800,265,216 bytes ("Gave back 21.8 GB"; the page had said about 24 GB), `once-done`, next start ready in about 70 s with approve once used, `guardian.shrink.safety-copy removed` at ready, all 11 pages open, E: free 1251.8 GB.

**SH13. The safety copy took 4796 s (80 minutes) for 85 GB,** about 18 MB/s: copy plus verify on the same USB drive. The page's "about 6 minutes" did not count it. Needs a faster copy and an honest estimate that includes it.

**SH14. The main disk's compaction took 2759 s (46 minutes), not 6:** about 31 MB of file per second against the runtime disk's 273 MB/s. The speed model (file size / one measured speed) is wrong when much space comes back; the status file now records this slower speed for every disk.

**SH15. The window said "Main disk: shrinking, 100% done" for a long time before the end** (user's screenshot at 38m 30s).

**SH16. The window was not topmost** (`topmost false`, error 0) although built to be.

**OB1. One ERROR row at 02:51:26Z after the start:** `capability.invoke.failed observability.internal_error` in `observability.py:480 _connection` (via `storage`, line 1065) while I swept the pages. Not seen at the two starts after the clean this afternoon. Not chased.

### Fixed in source 2026-11-24 night (guardian candidate 3a46e3a7394dd86dbf8f67b7b98cdeb59133e6baf81a8e613f670cb7f6d0c69d, qualification `.team/out/guardian/qualify-1124e/qual.json` sha256 510862a41d47ba49fb0b5e10e4a04ac06aafc4a44069a8bbea5445e9c6d59174, passed 207; NOT installed; prior 602670f8)

AO1 (cause: the helper's bytes differed per build because the build folder path was embedded; now the approved helper is pinned in the task), SH13 (64 MiB sequential transfers; speed on the real disk unverified), SH14 (per-disk speeds, schema 3; page counts the copy, c192c08), SH15 ("finishing"), SU1, SU2, SU3 sizes (c192c08). Still open from the sitting: AO2, SH16 (its test is now `#[ignore]`d with that name), OB1, the native confirm box.

**SH17. A very deeply nested installation can fail to publish its safety copy** (path over MAX_PATH at the rename); the shrink then never runs.

**AO3. A helper installed by an earlier build other than the two known ones** is not recognised and costs one prompt.

### Live 2026-11-24 21:00, guardian 3a46e3a7 installed (prior 602670f8)

Proven: the start after the guardian update logged `guardian.model-storage.approve-once used`, no Windows prompt (AO1 fixed live); ready in about 100 s with a source install; `shrink.status` schema 3; the Storage section shows decimal sizes (63, 154, 1046 GB), "Expected time is about N minutes and it can take longer", both buttons, the model disk not pre-ticked; 0 ERROR rows, 0 console errors.

**SH18. The model disk now reads "about 568 minutes":** never measured itself, it takes the slowest speed seen (the main disk's 31 MB/s). Probably far too high; only a real shrink of that disk will tell.

Not seen live yet: copy speed (SH13), "finishing" wording, the button's close-and-restart path, Rocko changing a level or stop switch from chat, a sub-orchestrator's tools, Rocko's shrink tools, the give-back note after a delete.

## Foundation leftovers (2026-11-24 night): recorded, not fixed

**O10 closed:** the guardian stops with the installed script (`main.rs:2347`); the three copies of `stop.sh` are byte-identical (looked inside the distro).

**F2 partly:** the refusal for a moved folder now names the repair steps (in source; shows with the next guardian build). `repair_wsl_registration.ps1` has never been run on a really moved folder. The error box cuts its text at 600 characters (`options.rs` `readable`), so with long paths the end of the new sentence may be cut; `last-error.log` has all of it. `/opt/app` is re-made only when it does not exist (`native/windows_host/src/main.c:827`), so after a COPY (old folder still there) it keeps pointing at the old folder.

**F1 in source, not delivered:** `packaging/linux/configure_resources.py` is sealed in the image; a normal start never installs it. Needs a source-refresh image (or a guardian updater exception for that file). Until then the old budget stays. Also open from the review: the legacy one-chat migration path observes capacity before the fallback and exits on an unreadable cgroup (`global_resource_configuration.py:343`); SQLite is committed before the JSON file, so a crash between them leaves them disagreeing until the next good start; the new `host_capacity` field in `config.json` needs the new reader, so rolling `src` back past this commit after an image refresh would need care.

## Model removal (2026-11-25, two review rounds): recorded, not fixed

**MR1. A swap by another local process in the instant between the last identity check and the unlink** deletes the replacement; a moved parent directory in that gap takes the unlink with it (review-2 finding 1). Needs a hostile or very unlucky local process.

**MR2. One repository revision that publishes two quantizations under the same numbered shard stem** is grouped as one set (review-2 finding 3).

**MR3. Numbered direct-URL shards are refused** (no common repository to prove the set). **A Comfy binding whose target was replaced blocks removal** (the supervisor has no record-only unbind). **Rocko cannot unload a model as part of removal;** the refusal says to unload first.

**T11. `tests/ui/model-workspaces.test.mjs` has 32 failing tests at main** (the same 32 before and after model removal; checked by me on both trees).

Not seen live: model removal on the page and from chat (catalog 132).

## Live pass 2026-11-24 23:00 (start on 2472da9, guardian 3a46e3a7)

Seen working: start with approve once (no Windows prompt), all pages, 0 console errors; Rocko lowered his own level from chat (Full auto -> Ask only for risky, no card, revision 70) and raised it back (revision 71), four `orchestrator.permission_level.changed` rows; Rocko's shrink status tool (63 / 154 / 1046 GB, 1.8 GB on the model disk, automatic off); a request to turn on "never asks" showed the person's approval card, I declined it, nothing was saved; Models -> Library -> "Downloaded local models (146)" -> Remove opens the review, lists the file, names a blocker and keeps Confirm disabled.

Not seen live: a sub-orchestrator's tools; Rocko's shrink action itself; "Close Agent Rocko and shrink now" end to end; the give-back note after a delete; a real model removal and its chat card; `full_auto_skip_stops` from chat.

**LP1. The approval card for a settings save shows the whole settings document as raw JSON,** not "turn on: never asks". The person cannot see which one value changes.

**LP2. A waiting approval is easy to miss:** the chat shows "Preparing the next step..." with only a thin "Approval needed / Review request" bar; the turn sat 9 minutes.

**LP3. The downloaded-models list shows every file of a repository as its own model** (README.md of ACE-Step with its own Remove button); non-GGUF repositories are not grouped, so removing one means file by file.

**LP4. Rocko took "skip the remaining stops" to mean `full_auto_never_asks`,** not `full_auto_skip_stops`; the two names are not told apart in what he reads.

OB1 again: one observability ERROR row during the pass (known). Two turns ended with "1 issue" in the footer; not looked into.

## Live pass 2, 2026-11-25 00:00 (same start; the user allowed deleting models)

Seen working: model removal from the page (qwen2.5-3b-instruct-q4_k_m.gguf, 1.96 GiB, "Removed ... Freed 1.96 GiB on the model disk", list 146 -> 145, `model.hub` log row); model removal by Rocko with the person's card (Qwen3.8-27B-DFlash2-Q4_K_M.gguf, 1.14 GB; the card lists the file, bytes, total and "No references will be removed"); a removal blocked by references (Qwen3-8B, two on-demand setups: the card lists them and the approve box is disabled; declined, setups kept); `full_auto_skip_stops` turned on from chat with the card and off again (revisions 72, 73); Rocko's shrink action up to the card (plain words, model disk 5.0 GB, "about 568 minutes"; declined); a second orchestrator (LivePassHelper, a test agent, may be deleted) read shrink status with the app tools.

Not seen live: a shrink started by Rocko and "Close Agent Rocko and shrink now" end to end (only the model disk is choosable: about 9.5 hours, cannot be cancelled; left for the user's word); the give-back note (3.1 GB deleted, under the 5 GB offer).

**LP5. A second orchestrator cannot find how to set its own permission level:** it searched the catalog for "permission", "approval level", "autonomy" and found no tool (Rocko found `endpoints.harness_save` through `application.models.fleet.effects`). The tool's words do not say it holds the level.

**LP6. Turning `full_auto_skip_stops` OFF also asks for a card,** although it tightens. The save is "restart_required": the switch does nothing until the next start, which the card does not say.

**LP7. After a removal the main disk is "not choosable: shrunk" and the runtime disk has nothing to give,** so the only shrink that can be asked for is the 9.5 hour model disk one (SH18 estimate). A person who deletes 5 GB of models is offered a 9.5 hour wait.

**LP8. Rocko's turn footer says "1 issue" or "2 issues" on turns that ended well;** not looked into.

## Image refresh, 2026-11-25 (built and half qualified; NOT switched in)

State: a full image from main b718582 is at `build/portable/AgentRocko-0.1.0-20261125-010909` (11 GB, build id `build-e7f10b71...`, rootfs 2,147,143,680 bytes). It carries the new `configure_resources.py` (sha256 8bf9954c..., read out of the archive). Fresh qualification passed (`docs/qualification/AgentRocko-0.1.0-20261125-010909-fresh.json`). Relocated failed (same name, `-relocated.json`, status failed). The live installation is unchanged: still `build-c716ceb6...`, guardian 3a46e3a7. Plan and file:line for every step: `.team/out/image-refresh/plan.md` (Astra, read-only).

The switch is the user's word: `prepare_runtime_replacement.py --build <folder>` then `--apply`, then a start that archives the Linux data, unregisters the main distro and imports a new one. Last time 4 h 03 min. Rollback: `AgentRocko.exe --guardian-rollback runtime-replacement-<first 16 of the rootfs sha>` while unaccepted. Keep `build/portable/AgentRocko-0.1.0-20261116-194045`: the six live envelope files are hard links into it.

**IR1. A source refresh cannot be made from the 16 Nov image:** it was built without `rootfs-component-{build-request,graph-receipt,build-receipt}.json`, has no Relocated evidence, and no command issues a source-qualification receipt for a checkout. Only a full build works today.

**IR2. Two defects in the refresh path itself** (plan.md step 5): the export removes `/etc/agent-rocko-build-id` and the refresh's setup demands it before writing it; the after-check hashes manifest rows that setup leaves out of the installed source.

**IR3. `build-portable.ps1 -BaseRootfs <path>` never works:** line 60 `$baseRootfs = $null` clears the parameter (PowerShell names ignore case), so line 78 sees it empty. `AR_BASE_ROOTFS` works.

**IR4. Relocated qualification cannot pass on a lean image:** `qualify_relocated_backend.py:433` imports `triton`, which only an image with the GPU Python groups has ("ModuleNotFoundError: No module named 'triton'" after one minute). Its first-start resource step ran the new script and reached `configuration_ready` before that. The 16 Nov image has no Relocated evidence either.

**IR5. The full build needs the internet and luck:** run 2 died on a gcc "internal compiler error: Segmentation fault" in the CPython LTO link (no memory shortage), run 3 on "Connection reset by peer" fetching Node from nodejs.org; run 4 passed in 34 minutes. No retry inside the builder; a failed run leaves its stage folder (moved to `build/tmp/failed-build-*`, may be deleted).

**IR6. The full builder reads the guardian from `native/windows_guardian/target/release` whatever `CARGO_TARGET_DIR` says,** so a redirected cargo output would stage an old exe. The new folder's `AgentRocko.exe` (fcd8c303...) is a build of main, not the installed 3a46e3a7; the switch does not replace the installed guardian.


## Image switch, read end to end (2026-11-25)

Full read: `.team/out/image-refresh/deep.md` (Astra, file:line), checked against my own read of `main.rs:2035-2239`, `live_source_recovery.py`, `storage_archive.py`, `main.c:150-166` and the live disk. Adds to F12.

**IS1. The switch always takes the slow path on a used installation.** `live_source_recovery.py:62`: a source receipt whose base is the installed build means a full `wsl --export` of the old distro (`main.rs:1772`), then both tars are read again for hashes (`wsl_recovery.rs:30`). One applied source update is enough, so every real installation qualifies. 16 Nov: state save 62 min (36.46 GB, one uncompressed tar through `wsl.exe` stdout, 9.8 MB/s), recovery export and hashing 164 min, import 2 min, restore 15 min.

**IS2. 32.5 GB of old test data sits on the main disk:** `/var/tmp/ar-s99-local` (17 to 23 Nov, source tree copies, native-artifact copies, scale databases), plus small `a318`, `ar-tree`, `aw*`, `tmp*` folders. `/var/tmp` is 32.7 GB of the 55.8 GB used. The recovery export copies it, a switch drops it, the shrink could not return it. My test runner uses only `/var/tmp/ar-test-venv`. Not deleted; the user's word.

**IS3. Main disk today:** `/usr` 2.1 GB; `/var/lib/agent-rocko` 17.8 GB (artifacts/blobs 15.5 GB, application-updates 1.3 GB with 585 bundles, harness 0.7 GB); `/var/cache/agent-rocko` 3.0 GB; logs 0.1 GB. So the state archive would be about 21 GB today.

**IS4. Exactly one live file waits on a switch.** Installed against checkout under `packaging/linux`: `configure_resources.py` (run at every start), three `qualify_*` files (never run live), `update_application_source.py` (travels in the guardian). `start.sh`, `setup.sh` and the helpers run from the installed copy (`main.c:150-166`); the host's exit path runs `/opt/app/packaging/linux/stop.sh` from the checkout (`main.c:2116`).

**IS5. Ways out, none built:** (a) guardian delivers a short list of start-time scripts at a normal start, design in `.team/out/guardian/GUARDIAN-DESIGN.md` 1.8, medium, no image switch needed to deliver it; (b) sealed scripts become one-line shims onto `src` modules, small, but the first shim needs a switch or (a); (c) state on its own disk, large migration, and the export gate in IS1 still applies; (d) a smaller recovery artifact, larger than it looks. No check today would notice a changed installed `configure_resources.py` (`installed_runtime.py:90-154` hashes wheel members only), so (a) must add one.

## Fresh start (2026-11-25)

The owner chose a clean first-time installation. Old installation state is set aside, not connected, in `E:\AgentRocko-setaside-20261125` (`installation\storage\models.vhdx` 1 TB kept on the owner's word; runtimes disk, old guardian-state, old envelope, keys file unopened, Windows profile folders). The old main Linux disk was discarded on the owner's word. Scripts: `.team/out/fresh-start/02-cutover.ps1`, `03-reset.ps1`; plan `.team/out/fresh-start/plan.md`. Installed build `build-e7f10b71...`, guardian fcd8c303. Still on the machine: the old approve-once task and `C:\Program Files\Agent Rocko\attach-63fc2929` (needs administrator rights to remove).

**FS1 (fixed, b204797). A new installation could not start:** the prepare script and the Linux helper wrote the model disk's roots in different orders, so the bind check refused every new disk.

**FS2. The shared folder is 11 GB and 9 GB of it is optional installers.** Full read: `.team/out/fresh-start/lean.md`. The build copies all of `config\product` (`build-portable.ps1:295`); no lean option exists. About 2.1 GB would remain without them.

**FS3. A fresh AR builds a Python environment before anyone picks an engine** (`omni.core` and `tts.core` count as installed in empty state; `python_environment_use.py:624`). Likely the 649 MB under `/var/lib/agent-rocko` minutes after first start. Not confirmed by measurement.

**FS4. The Install button loses the download address:** the native worker's environment drops `AR_PAYLOAD_FOLDER`, `AR_PAYLOAD_ADDRESS`, `AR_PAYLOAD_HOME` (`native_runtime_update.py:132`). Several engine setup readers only look beside the app (`tabby_release_preparation.py:35` and others).

**FS5. No payload host exists,** the downloader has no resume, retry or byte progress (`payload_home.py:335-470`), and one advertised archive (stock CUDA llama.cpp) is not in the folder at all.

**FS6. First-start notice "Engine changes found: SGLang, vLLM..." on an installation with no engines.** Seen, not looked into.

## Found while reviewing the Codex SDK change (2026-11-25)

- CS1. `tests/ui/model-workspaces.test.mjs` fails on main, all cases: `startEditor.prepend is not a function` (the test's stand-in page lacks `prepend`). Not caused by the SDK change; not fixed.
- CS2. Codex chat: the SDK has no documented switch that removes every built-in tool. AR switches off shell, web, subagents and apps one by one, runs read-only, and rejects a turn that reports native activity (same approach as the CLI adapter before). Waits on the owner's decision about own tools plus AR's tools in chat and jobs.
- CS3. `tests/foundation/test_native_cli_compatibility.py::test_saved_grok_help_advertises_the_current_adapter_options` reads a file under the git-ignored `artifacts/` folder, so it fails in any working copy other than the main checkout.

## Image switch as the normal path (2026-11-25, the user's decisions)

- SW1. Later: "How many old copies to keep ought to be in the user/AR settings option." After an accepted switch the old six image files stay in `guardian-state\backups`; the number kept should be a setting, and AR should remove the rest itself.
- SW2. Later: a start whose checkout holds an image-level change should run the installed version and say what waits, not stop with an error (seen today: "Source changes could not be prepared ... dependency changes require a runtime build").
- SW3. Later: a catalog edit for a part that is not installed should not need a new image; on a fresh install the adoption check also fails on the missing `components/installed-state.json` ("Invalid update metadata").
- SW4. Later: a user has no way to start an image switch; today only `packaging\windows\prepare_runtime_replacement.py` does it.

## Build receipt copy in the folder (2026-11-25)

- BR1. `config/product/native-host-build-receipt.json` is a tracked file, but the build takes the real receipt from `build\windows-host\native-host-build.json` and stages that into the image. When the native host is rebuilt the tracked copy goes stale and AR shows "1 file in your Agent Rocko folder differs from the installed app". Brought up to date by hand on 2026-11-25. Proper fix later: the native host build writes the folder copy too, or the file stops being tracked. Does not affect a shared copy (the build output has the matching file).

## Session stream audit (2026-11-26, Astra and me; notes in `.team/out/session-audit/astra-audit.md`)

Being fixed now in working copies (not listed again here): reply size and the turn failing at the output limit or over 48 KiB (`reply-fit`), the 256-message limit (`history-count`), streaming refusal / comma window / learned-window key (`refusals`), own-tools chat reply cut to 20,000 characters (`own-tools-reply`).

Outside the session stream of AR and its sub-orchestrators, recorded only:
- SA1. Local API for other apps: a model reply that is only a tool call (`content: null`) is rejected. `runtime.infer` calls `_bounded_output(result.content)` on the empty text (`model_harness_runtime.py:3496`), so `/v1/chat/completions` with tools fails on the first tool call. The managed-fleet direct branch is not affected.
- SA2. First connection needs a restart: "Save and use for chat" also saves `primary_route_ref`, which is built only at start (`harness_settings_live.py:39-47`). The new hosted route itself is live at once and could be chosen for the chat without a restart. Editing a saved connection or replacing its key also waits for a restart (`endpoint_configuration_service.py:155-180`).
- SA3. AR killed in the middle of a turn: the request is not replayed ("no terminal receipt", `model_harness_runtime.py:3649-3657`), Stop closes it, and a reply the provider already produced is lost. Not seen live yet.
- SA4. A backup turn that fails before its own notice is saved is skipped as `never_started` even when another route could take it (matches B1).
- SA5. A tool result whose whole envelope is over 96 KiB (or over the tool's own 64 KiB cap) is refused after the tool ran; the model gets an error, not a paged reference. Session-stream scope; planned as the next piece after `reply-fit` (same file).
- SA6. The connection check passes on a tiny request while real chat needs about 5,500 tokens of fixed instructions plus tool definitions, so a model with an 8k window is saved as working and then cannot chat. The form's default context is 16,384 (first connection) and 8,192 (advanced form).

Decisions for the user (not defects; nothing changed):
- SD1. History sent to a model is capped at 256 KiB (working target 192 KiB, up to 768 KiB when recent input is large) and a request at 1 MiB, whatever the window. A 200k or 1M model gets no more. Raising it raises what every message costs.
- SD2. Tool calls and results of earlier messages are not sent again; the next message sees the final answer and a short saved-work line. Sending them would cost more on every message.
- SD3. Hosted token counts are an estimate (request bytes / 3), not a real count.

Merged 2026-11-26 (source only, live at the next start): `refusals` 4679cf4, `history-count` 52bfebe, `own-tools-reply` 8d5918a. Still in work: `reply-fit`, `token-calibration`; planned: history follows the window (SD1, with SA6), earlier tool results as references (SD2), oversized tool result (SA5).

Noticed while reviewing those pieces, recorded only:
- SA7. Tokens-per-minute ceilings, cooldowns, the JSON-with-tools refusal and the prompt-count memo are still keyed by origin, so two deployments on one host can share them (`model_route_cooling.py:406,551`, `model_request_context.py` `_NO_JSON_WITH_TOOLS`).
- SA8. ACP clients do not receive the host line added after a cut or over-long reply (`acp_server.py:738`).
- SA9. The connection check always asks for 512 reply tokens; the advanced endpoint form's help still describes a 4,096 automatic ceiling and gives conflicting restart guidance.
- SA10. Tests that fail on unchanged main in the `ar-dev-tests` distro: five in `tests/foundation/test_chat_own_tools_5a.py`, three `test_real_child_a_whole_job...` cases in `test_log_detail_341a.py`, and `test_context_result_numbering.py::test_a_v41_run_saves_the_same_policy_bytes_as_before`. Not looked into.
- SA11. Grok's balance ran out on 2026-11-26 ("402 Payment Required: Grok Build usage balance exhausted").

Merged 2026-11-26: `reply-fit` d8152e7 (source only, live at the next start). In work: `token-calibration` (second half), `history-window` (SD1 with SA6). Briefed, waiting for those: `tool-overflow` (SA5). After that: earlier tool results as references (SD2).
- SA12. An over-long answer is archived whole, but the chat page has no link to open the full copy; it needs a session-authorized artifact link. (Corrected 2026-11-27: no model tool could read it either; fixed for models in `history-pages`. The page link is still missing.)
- SA13. `owner_turn_record.py:328`: adding the effects line to a reply already at the one-million-character provider-result limit can push out the end of the reply.

Merged 2026-11-26: `token-calibration` 14a8806 (source only, live at the next start). In work: `history-window` (fix round), `tool-overflow` (SA5). Last: earlier tool results as references (SD2).
- SA14. On a turn saved before the history setting, main resumes with the shared 256 KiB projector even when the first send used the adaptive larger cap; the routing comparison can then refuse the resume. Seen in review, not reproduced.

Merged 2026-11-26/27: `history-window` 4500ec7 and `tool-overflow` (SA5; source only, live at the next start). Last piece in work: earlier tool results as references (SD2).
- SA15. A window that changes while a mediated turn is paused changes the rebuilt tool catalog, so the request hash differs and the resume is refused (`mediated_model_tools.py` about :4989). Seen in review, not from these pieces.
- SA16. A full evidence store fails the in-turn rollover itself, so the turn ends indeterminate (`mediated_context_rollover.py` about :1101).
- SA17. A resumed v41 run with more than 64 tool results is refused by the rollover's old numbering limit. A fresh install has no such runs.
- SA18. The ordinary rollover archive keeps opaque provider fields of a tool call (for example Gemini's `thought_signature`), and the pager returns them as text. The new oversized-result archive leaves them out.
- SA19. An existing chat model that is too small is still inherited at restart; the turn then fails with the two-number message.

Merged 2026-11-27: caller fixes 500568e and earlier tool results as references 24f6c6c (SD2; source only, live at the next start). All eight session-stream pieces are on main. Settings: `chat_history_budget` (auto, economy or a token number) and `chat_earlier_tool_results` (references or off). None of it has run against a real endpoint yet.
- SA20. Earlier tool results in full (`recent`) is not built. Sending result text inside the old assistant answer puts untrusted text in the assistant's voice. It needs the matched assistant tool-call and tool-role messages saved and replayed, their origin kept through compaction, and a check on real endpoints per adapter.
- SA21. A tool call a CLI ran itself, with no completed mediated outcome, gets no reference line on later turns.
- SA10 again, after one broad Linux run (2026-11-27, 296 test files that import the changed modules, 5,365 tests): 167 tests fail in the `ar-dev-tests` distro on the code from before this session too (8011096), so they are not from these pieces. List: `.team/out/session-audit/baseline.out`. About 100 are the job sandbox refusing a program folder under `/mnt` or a missing `job_root` (the distro reads the tree from the Windows disk), so they say more about the test machine than about AR; the rest (own-tools chat, failure facts, job limits, log rows) were not looked into. Until that distro can run them, those areas have no working Linux tests.
- The same run found 52 tests that passed before this session and failed after it. Fixed in 3b7fad0 (51 were tests behind the new behaviour, one a real fault in tool room); the 15 files pass on Linux (179 tests).
- SA22. Request sizing reserves a few bytes for fields added on the wire (42; 448 more for local grammar providers, 80 more for DeepSeek). The tool loop reserves them only once a route has a learned bytes-per-token value; the workflow preview and the summary request always do. On a route with nothing learned yet the preview can therefore be stricter than the run by 14 to about 180 tokens. Safe direction, but two rules.

## Archived history and its query tools (2026-11-27, Astra read-only; report `.team/out/history-audit/astra-audit.md`)

What a model has: `application_history_read` (conversation `search`/`recall`/`refresh`; execution `search_execution`/`recall_execution`/`refresh_execution`), `context_read_tool_result` inside one mediated run, `application_orchestrators_read` (`transcript`, `operation`, `output`, `assignment`), automatic same-chat recall, note search. Events are never trimmed; the search index (`state/awareness/history.sqlite3`) is rebuildable.

Being fixed (`history-pages`, `history-exec`): a kept over-long reply could not be read whole by any model tool; conversation `recall` had no paging and `search`/`transcript` could answer 413 with default arguments; a lost or broken index could fail a finished turn and make search look empty; the tool description lacked the recall recipe; execution search never found a new worker or reviewer output (plan version 2 against a reader wanting 1); own-tools chat still reported a large result as failed.

Recorded only:
- HA1. A grant taken away during a conversation search or recall still applies until that call returns (execution recall re-checks before answering). A page delivered before the grant was removed stays in the reader's own tool evidence. Decision for the user, not a defect.
- HA2. A reference line may say `[refused]` for a read the service refused as too large while the execution record says `succeeded`; searching by status `refused` is rejected. The line's own coordinates work.
- HA3. Reading a very large saved result is bounded by the turn's tool-call allowance (1 MiB at 16,000 bytes a page is about 66 calls). Conversation search sees message text only: not tool results, attachments or the cut tail of a reply.
- HA4. Outside the session stream: history `status`, `verify` and an unfiltered `refresh` show installation-wide counts to a caller with limited history access (`orchestrator_application_services.py:3056-3061`).
- HA5. Outside: the external MCP schema offers 1,000 history hits, the archive accepts 200 (`mcp_server.py:295-309`).
- HA6. `config/product/api-examples-v1.json` (about :2543, :2577) says execution search cannot match body text; it can.
- HA7. A large application-service result is still shortened before it is saved: an effect whose answer is over 64 KiB keeps a summary with its lists replaced by "(N items, left out)" (`mediated_application_services.py` about :2769, :3102), and a read is answered 413. The new archive of oversized results never sees these, so the left-out part cannot be read back. Most of AR's tools are application services.
- HA8. If saving an oversized result fails and `refresh_execution` runs between the tool's receipt and the record of what was delivered, the index holds the earlier hash and later searches reaching that row fail verification. Needs a full store and that timing.
- HA9. Own-tools chat: a retry of the same JSON-RPC call id on the live tool server gets a new invocation id and can run an effect twice; after a restart, retrying the second of two identical calls returns the first one's receipt (`chat_tool_server.py` about :316, :360). Predates this work.
- HA10. Every tool catalog or policy version bump (2.157.0 to 2.158.0 in `history-pages`, and each earlier one) leaves a chat turn that was paused under the old version unable to resume: the resume compares the saved policy receipt with the current one (`model_harness_runtime.py` about :3827, :3936). A turn waiting for an approval across an update is lost.
- HA11. Old failures seen in the history run (same on 8011096): `test_graph_directory_readiness.py::test_long_chat_compacts_and_recalls_exact_archive_without_repeating_work` at 8,192 tokens no longer fits AR's instructions (20,895 bytes; stale test), and at 16,384 it passes compaction, search and exact recall, then fails where a finished request is replayed after a restart: "The original request model changed or is unavailable" (`model_route_switching.py:119`). The second may be a real fault in replay after restart, not looked into. `test_imgnodes1_workspace_image_nodes.py::test_rocko_s_chat_catalog_leaves_the_node_read_out` times out refreshing the implementation graph on the test machine.

Merged 2026-11-27: `history-pages` and `history-exec` as one commit (source only, live at the next start; policy 2.158.0, discovery 133). One Linux run of 84 test files: 1,221 passed; 15 old failures (SA10), 3 old ones of HA11, 5 from this work, fixed and re-run (64 passed). Not run against a real endpoint.

## Self-awareness audit (2026-11-27, Astra read-only and my timings; report `.team/out/self-audit/astra-audit.md`)

Measured on the installed layout (2,722 files, 87 MB; AR's own code is 657 Python files / 384,577 lines and 118 UI scripts / 82,963 lines; ComfyUI and donor source are more than half of the indexed lines): first index build 21.8 s, refresh with nothing changed 4.5 s, index file 244 MB, a search 0.01-0.06 s. Reading all of AR's own Python needs at least 1,856 range reads; a turn allows 128 tool calls. A targeted question takes 5-6 calls and fits a 32k model.

Being fixed (`self-index`, `self-gap`): the index is not built at start and never refreshed by itself, and answers from old code without saying so; search mixes ComfyUI and donor code with AR's own; `describe` of a large file and some default answers exceed what a tool answer may carry, with no paging; there is no map of AR's code and no read of a function by name; a sub-orchestrator can search the index but cannot read AR's source text; the self-build gap assessment treats an empty or stale index as "capability missing"; the first-page boost for the self-inspection tool stopped at policy 2.77; three wrong examples in `api-examples-v1.json` (also HA6).

Recorded only:
- SW-A1. No tool answers "what changed between the previous and the current installed revision" for an ordinary update at start; only a retained self-build candidate has a diff. The update writer is under `packaging/linux` (image-bound), so this waits for a rebuild window.
- SW-A2. `application_implementation_read` `self_model` assembles the whole self-model even for the compact view, and its tool inventory is always the master's.
- SW-A3. Listing every visible tool takes 9 to 19 calls (152 tools, about 135 KB), more than the default 8 model steps of a non-owner turn.
- SW-A4. My roadmap, file index and 19 chapters (`docs/my_notes`) are not installed; AR has no written architecture guide. The generated map of `self-index` replaces the navigation part, not the explanations.
- SW-A5. No test asks a real model a question about AR and checks the answer.

Merged 2026-11-27: `self-index` and `self-gap` as one commit (source only, live at the next start; policy 2.159.0, discovery 134; new setting `self_index` auto | on_demand). One Linux run of 129 test files: 2,878 passed; 16 failures from this work fixed and re-run (269 passed, 4 known old); 59 others fail on the code from before this session too (sandbox and missing `python` on the test machine, graph refresh timing out on the USB disk, a few stale tests). Timed on the installed layout with the new code: first build 27 s, refresh with nothing changed 5 s, a search 0.01-0.13 s with AR's own file first, map overview 3.2 KB, `describe` of `orchestrator_fabric.py` in 17 pages, a function by name 1.8 KB. Not run against a real endpoint or in a started AR.
- SW-A6. A default source search still answers up to about 60 KB (20 hits, about 20,000 tokens). On a 32k model one search fills most of the window. A smaller default for small windows would help.
- SW-A7. The map's line for a folder without a description is only "Contains <three file names>" (config, contracts, engines). Honest but thin.
- SW-A8. Seen on the test machine again: full-tree index refresh times out at 120 s when the source sits on the USB disk through `/mnt/e`; the installed copy is on the distro's own disk (27 s there).

## First start of a new copy (read of the code 2026-11-27, not a live run)

Full trace with file:line: `.team/out/first-start/trace.md` (Astra, read-only, main b5caf21).
- FS1. No time limit before the server starts: the Linux import, the model-disk preparation and the source check wait without a guardian timeout (import errors from WSL are discarded); only the last part (host start to ready) has the 300 s limit. A stuck drive or helper leaves the starting indicator up for good. Suspected consequence, confirmed code (`main.rs:1792`, `manage_model_storage.ps1:135`).
- FS2. Missing prerequisites are not explained: no WSL2 gives a raw launch error or "could not import the Agent Rocko WSL distro"; a missing WebView2 is found only after the import and disk work ("WebView2 Required"), and the guardian may retry. Nothing installs either. `native/bootstrap` (the checker) is not part of the start.
- FS3. Even a person who only wants an API must approve the model disk; the one approval also installs the attach helper in Program Files and a scheduled task. Cancel ends the start with "Prepare/migrate portable model storage before startup; no existing models were removed", which talks about migration on a machine that never had a model (`model_volume.rs:95-112`).
- FS4. The window says "Installing…" during `setup.sh` although on a healthy copy it only verifies what the image already has (`main.c:885`).
- FS5. The page can show ready while the disk is still busy: the source index builds right after the listener opens (27 s measured on the installed layout).

## Local engine has no install path (2026-11-27)

- LE1. `config/product/optional-components.json:437` still lists `inference.llama-cpp.stock-cuda` as `native_archive` with a 480 MB ready-made archive. Those archives were set aside on 2026-11-25 (`E:\AgentRocko-setaside-20261125\engine-install-files`), so Install for the local engine has nothing to install from (what the page shows then: not checked). The `build-on-demand` work (build from source on Install, 650 MB) was dropped on 2026-11-27 on the owner's word: "no engine is at all to be built automatically"; its diff is kept as `.team/out/build-on-demand/work.patch` with brief and review. How a person gets the local engine is undecided; changing this catalog entry needs an image rebuild.

## Guardian 2026-11-27: start-up guard (installed 11-27 on the owner's word; previous exe kept at `.team/out/start-guard/prior-guardian/prior.exe`)

Source: main 474cbbe (f212543 + 18fe6dd + 474cbbe). Candidate `.team/out/start-guard/qualify-1127/target/release/agent-rocko-guardian.exe`, sha256 `27fb2ef36e61cbc669cc25fcd1e6569c3281caf6bab71f3fedc950d153970620`; qualification `.team/out/start-guard/qualify-1127/qual.json` sha256 `ac909e0c5a934d8ba910e11a34e9904c7a9b1b611180f4286925881456733447`, status passed in 125 s (227 tests, clippy clean). Installed now: `297780cb58866503e9467f434e35cef8e0bb7d88fa5119566b125bfb11fcf4b4`. Install with AR closed: `packaging/windows/update_stopped_guardian.py --installation E:\AgentRocko --candidate <exe> --prior-sha256 297780cb... --candidate-sha256 27fb2ef3... --qualification <qual.json> --qualification-sha256 ac909e0c...`; rollback: AR closed, copy the kept `prior.exe` over `AgentRocko.exe`.
What it carries: WSL-installed check from service and package facts at every start (plain message, `wsl --install`), feature / Virtual Machine Platform / firmware virtualization / kernel messages on a new or moved copy, WebView2 notice before the import, progress-watched waits for work that had no limit (keep waiting or stop; `--auto` ends with exit 79), stop acts like a power cut, final notices stay until closed. Approve-once helper and task, and every wait that already had a limit, unchanged.
Not proven: nothing ran on a PC without WSL or WebView2; live WSL cancellation and the Windows prompt path are untested. To watch at the first starts with it: a normal start shows no new box and no new delay; `operations.jsonl` has no `guardian.prerequisite` row.
- SG1. Two short waits still read the disk on the watchdog thread (the ready-runtime control-file poll `main.rs` about :3011 and the handoff receipt read about :3096): a completely frozen drive can hold them.
- SG2. The window program gives exit code 1 for every failure, so the guardian recognises "WebView2 Required" by the dialog of that process; a distinct exit code needs a host build.
- SG3. Three guardian tests fail only inside the worker's sandbox (scratch VHDX, two close-during-read races) and two import tests were timing-sensitive under four threads there; all pass in the qualification. The workers must run `cargo clippy --all-targets -- -D warnings` and the full unskipped `cargo test` before I merge guardian work: I merged before the lint gate ran.
- SG4. The "WSL is not installed" message uses plain `wsl --install`, which also installs Ubuntu (the switch that skips it is missing on older Windows 10).
- SG5. Power cut during a Linux replacement after the fence is written: automatic rollback needs a matching live-backup receipt; the prior-image-only path can need a person (true on main before this work; not changed).

## Fresh state before the first real start (2026-11-27)

On the owner's word the copy was put back to downloaded-never-started with `.team/out/fresh-reset/reset.ps1`: AR's Linux registration, `storage`, `guardian-state` and `cache` removed, then the guardian bootstrap wrote the five shipped records. Left on this PC outside the folder: the approve-once helper `C:\Program Files\Agent Rocko\attach-63fc2929` and its task (same folder id; the first start asks Windows once and sets it up again).

## Birth record and chat starters (merged 504aee6, 2026-11-27; no live start yet)

One review round (Astra), two fix rounds (Sol), Linux: 372 passed with the 3 known old failures. Astra's read of the start order: nothing writes to `harness/events.sqlite3` before the birth on a new copy. Not proven live: a real model answering a starter, the provider's prompt cache, the page on a real first start.
- BS1. A starter button left open in a second tab can still send after the first message was sent elsewhere: it goes out as an ordinary second message.
- BS2. "Tell me what's next" and "Run a resource check" rely on the setup and resource tools being found; on a small model's first tool page they can be missing until it searches.
- BS3. When the Windows counter helper is not available the resource answer holds Linux-side numbers and Windows headroom is unknown; Rocko must not present them as the PC's capacity.
- BS4. The birth time carries the Linux side's UTC offset, labelled as such; the person's Windows clock zone is not known to Rocko until a browser reports it.
- BS5. A database restored from before the birth, or a crash before the first commit, gives a later birth (accepted; no second copy is kept).

## First real start of the fresh copy, 2026-11-27 (new guardian, main 92c7a91)

Launched with `tests/browser/launch_native_ui_profile.ps1 -Profile default` (debug port 9229). Page answered 186.7 s after launch (306 s on 11-25). Guardian's own total 180.9 s. Steps from launch: 18.5 s import starts; 77.6 s import done (59 s); about 25 s for the one Windows approval; 119.6 s model disk made (17 s of work); 162.1 s source check done (45.8 s); 166.7 s window program started; 186.5 s ready (19.9 s). Evidence: `.team/out/first-real-start/` (watch.log, first-look.png/json).
Clean: no guardian error file, no `guardian.prerequisite` row, 0 warning or error lines in the install's logs, no page console errors, no failed requests, approve once set up by the first approval. Birth record is the first row: `first_start` 2026-11-27T18:12:58Z, before the master capsule.
- RS1 (notice fixed in source 11-27, live at the next restart; the file difference itself stays until an image rebuild). App notice on the first page: "1 file in your Agent Rocko folder differs from the installed app and was not applied". It is `config/product/harness-library/recursive-phase-dispositions.json` (a protected file; the folder says routing policy 2.159.0, the image holds its older line) plus one optional 16 MiB+ browser archive that is never compared. No running code reads that file by name. It goes away only when the image is rebuilt; a shipped folder that matches its image would not show it.
- RS2. On this PC the Linux side's clock zone is one hour ahead of Windows (Linux `America/Chihuahua` CST -0600, Windows "Mountain Standard Time (Mexico)" -07:00): WSL maps the Windows zone to a name whose rules changed. The birth record carries the Linux offset; the page shows Windows time. Anything Rocko calls local time from the Linux side is an hour off here.
- RS3. The first 18.5 s before the import starts are not broken down (the guardian's timing has no row for them).
Restart on 11-27 with main 3b7fb08: stop by the Shut down button about 14 s; second start ready in 54 s (guardian total 51.3 s: disk attach 5.3 s through approve once with no Windows prompt, source check 18.2 s, runtime ready 24.8 s). Top bar clean; the kept-file fact shows in Operations > Rules & approvals under "What Rocko knows about itself" with the file name; birth record unchanged; 0 warning or error lines; no page errors. Evidence: `.team/out/first-real-start/` (stop.log, watch-second.log, second-start-*.png).

## Agents: own tools plus AR's tools (merged 60588d5, 2026-11-27; no live account proof)

Owner's decision of 11-25, restated 11-27; this settles CS2. Built by Astra, reviewed by Sol (four serious findings, fixed), Linux: the 27 branch-only failures fixed and rerun clean; the remaining failures in those files fail on main too (sandbox tests with the tree under /mnt). Setting `cli_tools`; routing policy 2.161.0, discovery 136. Not proven: any signed-in agent, vendor acceptance of AR's tool server, containment on the installed layout.
- AT1. An agent with a shell can read its own account token (the live login bind); as before this work.
- AT2. Grok has no no-save switch (a transcript can stay until AR's delete succeeds); Codex and Grok have no switch for their own compaction.
- AT3. The second-agent stop samples processes: a short-lived or renamed agent program can be missed.
- AT4. An agent program or AR launcher installed on a Windows drive makes the sandbox refuse; AR then uses its own tools only and says so in route status.
- AT5. During the build Astra reported one mistyped read-only search that ran outside its working copy before it was stopped; what it read is not known. Nothing could be written outside the copy.
- AT6. Many sandbox tests fail on Linux when the tree is under /mnt (43 on main in these files): the test distro runs them from the Windows drive.

## First real chat and account setup (2026-11-27 to 11-28; main 8f14b9c; live with Claude Opus 5.5 at High)

Done and seen live: sign-in form (code kept, time left, plain endings), a model choice applies with no restart, account agents run the saved model and level (before: Sonnet at Medium), model line in the chat header and on a running reply, every listed Claude model in the pool with "Recommended for master", live Linux system name, one turn holds one slot, fallback said in a plain line with its cause, one tool result no longer read back in dozens of pages.
The first reply after a start fell back to AR's own tool loop: AR's fixed 20 s wait for the agent's tool list also counted the worker's cold start. Fixed in 8f14b9c (wait starts at the runtime's start; idle warm-up). Live: first reply after a start 37 s, 1 tool, no fallback. My error on the way: I tested only the first message after each restart and chased a cold start as a code break through four merges; a second message showed it at once. After a restart, send two messages before judging.
Measured on 8f14b9c: warm-up cold 12.9 s (importing the Claude SDK cold 10.8 s); in a warm turn the worker starts the runtime at 2.0 s and the runtime needs about 10 s more before it lists tools (12.2 s), every reply.
- FC1. About 10 s of every reply is the Claude runtime starting in a fresh sandbox home; not looked into.
- FC2. Three replies ran on 70ca36c before the cold start crossed 20 s; what made it slower was not found.
- FC3. Start to "page answers" varied 44 to 81 s over twelve starts on 11-27/28; inside Linux 7.2 to 9.7 s; the rest (guardian, source install after a merge) is not broken down (see RS3).
- FC4. The running line of a native reply showed "Agent Rocko · Responding" without the model on 8f14b9c (it showed the model on the fallback path); seen once.
- FC5. Automatic context budget from the model's reported window was taken out (it could break approval resume and grow an old saved 32768): a safe version needs the turn to keep its starting budget, a bounded default and old numbers left fixed.
- FC6. Codex and Grok setup, sign-in, pool and own-session start are tested offline only; not run live (need their software installed and the owner's sign-in).
- FC7. The first sign-in made before the sign-in record existed still shows "Sign in" once in the form.
- FC8. Old failures on Linux seen again: test_cli.py (2), test_chat_own_tools_5a.py (7, tree under /mnt), test_native_cli_automatic_updates.py (1), test_orchestrator_fabric.py self-build (2).

## Live diagnostic after launch (2026-11-28; main d34478a + 5650ced; seen live with Claude Opus 5.5 at High)

Launched AR on `4479866`, ran a 3-turn live diagnostic & self-ID check over Playwright CDP (`9229`), proved root causes before editing, landed two reviewed `src/`-only commits (`d34478a` UI + `5650ced` backend; cross-reviewed by Gemini 4 Hydrogen High), restarted AR once cleanly, and verified all fixes live across 2 post-restart turns with 0 warnings, 0 errors, 0 fallbacks, and 0 issues (`verify-turn1-table.png`, `verify-turn2-settled.png`).
- LD1 (FIXED in `5650ced`, seen live 11-28). Post-turn `Preserving conversation decisions` (`compact-...`) failed with `native_cli.response_error` (`output_budget_exhausted`, `stop_reason=max_tokens`) after 25.3 s on Turn 2, causing `1 issue` in the turn footer (also explains part of LP8). Cause: `context_semantic_memory.py` capped `max_output_tokens` at 2048 while `claude_sdk_provider.py` passed `--effort high`, so thinking tokens (~1300) exhausted the cap before JSON finished. Fix: added 6144 thinking-token headroom for routes with unknown or >=32768 context (keeping JSON byte bounds and small-route guards intact) plus a host-only `ModelRequest.internal_effort="low"` override used by `ClaudeSdkModelAdapter`. Seen live: decision preservation succeeded in 11.4 s (`Conversation quotes verified`, 0 issues).
- LD2 (FIXED in `5650ced`, seen live 11-28; also resolves the `capabilities.discover` case of SA5). `application.capabilities.discover` returned all 72 capabilities (~71,831 bytes > 65,536 mediated tool cap) and was refused (`tool.result_replaced`, `replaced_by=refused`). Fix: added `MODEL_READ_BOUNDS[("capabilities.discover", None)]` compact paging (`capability_id`, `summary`, `status.{state,accepts_requests}`, `authorized`) and `bounded_read` for mediated/capsule callers in `application_services.py` (HTTP and first-party callers unchanged). Seen live: returned all 72 capabilities in 16,237 bytes (41 ms service call, 0 refusals).
- LD3 (FIXED in `5650ced`, seen live 11-28). Startup emitted a false `WARNING` `chat_approval_answer.left_cards_failed` (`left_cards_unreadable`, 1 of 8 turns) whenever a historical completed turn predated a routing policy version bump (`orchestrator_fabric.py:3861-3862` raised plain `ModelHarnessRuntimeError` on recorded-authority mismatch). Fix: introduced `ExpiredTurnAuthorityChanged(ModelHarnessRuntimeError)` and skipped it cleanly in `chat_approval_answer.py:settle_left_cards` while keeping approve paths strictly enforcing the check. Seen live: 0 startup warnings/errors on restart.
- LD4 (FIXED in `d34478a`, seen live 11-28). Chat Markdown renderer (`src/agent_rocko/ui/chat-markdown.js`) did not parse pipe tables (`| ... |`) or single-asterisk italics (`*...*`), leaving them as raw text. Fix: added CSP-safe (`style-src 'self'`, zero inline styles, zero `innerHTML`) pipe-table parsing (12 col / 100 row cap with literal fallback) and word-edge `*italics*` (`<em>`) plus table CSS in `app.css`. Seen live: 2 tables (7 `<th>`, 80 `<td>`) and 14 `<em>` elements rendered cleanly with 0 inline styles and 0 overflow.
- LD5 (FIXED in `d34478a`, seen live 11-28). Typing into `#conversation-prompt` shortly after a turn finished lost focus and truncated input at 128 chars: `refreshCapsuleDirectoryWorkspace` (`app.js:10688`) only soft-refreshed `.orchestrator-bar` on `tabId==="process"`, causing `tabId==="conversation"` to full-rerender on post-turn graph-watermark updates while async `conversationClient.open` remounted the composer. Fix: extended soft selector-only refresh to `conversation` for same-capsule updates, guarded `refreshCapsuleNames` redraws on display-signature changes, and hardened async focus restoration. Seen live: 215/215 chars typed immediately after Turn 1 (`delay: 6`) with `nodeRemovals=0`, `nodeRecreations=0`, `focusLosses=0`.
- LD6 (HARDENED in `5650ced`, seen live 11-28). `resources.read {action:hardware}` hit a transient host stall on Turn 2 (`windows_prepare_timeout` / `resources.host_headroom_unreadable`, ~10.9 s sequential after `nvidia-smi` 5 s + Windows counter 4 s). Idle timings (0.3 s GPU, 1.3 s cold Windows counter) showed the timeouts themselves are adequate; parallelized `observe_setup_gpus` and `observe_planning_headroom` in `observability.py` to cut worst-case latency from ~9 s to ~5 s while keeping timeouts and GPU-first error precedence intact. Seen live: succeeded in 2.0 s with live RTX 3090, RTX 3060, Windows RAM, and Linux RAM readings.
- LD7 (OPEN, out of scope — waits for next planned policy bump). `application.models.fleet` tool description examples (`mediated_application_services.py:2396-2422`) still show bare `{"action":...}` instead of whole-call `{"payload":{...}}` (unlike `logs.read` L384-388), contributing to a Turn 1 `invalid_arguments` schema retry (`1 issue`, self-corrected; also explains Turn 1's LP8 footer). Skipped now because tool descriptions are hashed into `catalog_sha256` and changing them requires a routing policy/discovery bump touching `config/product/harness-library/recursive-phase-dispositions.json` (image-bound / RS1).
- LD8 (FIXED BY ROCKO SELF-BUILD in WSL installed source `de4190aa...` during Overwatch Cycle 1, seen live 11-28; not yet synced back to Windows `E:\AgentRocko`). `models.fleet -> endpoints.status` already reports `primary.loaded_reasoning_effort` (`"high"`), while `implementation.read -> self_model` omitted reasoning level at `orchestrator_fabric.py:9555-9570`. Rocko autonomously authored `route_reasoning_effort` + `self_build_tests/test_self_model_route_reasoning_effort.py`, qualified (`122` candidate + `6` host PASS via `deepseek-flash`), cross-model reviewed (`approved` via `deepseek-v4-pro`), applied via Windows guardian (`source-update-84eeea15...guard`, `status: completed`, `50.5 s` restart), auto-woke, and live-verified `worker_route.reasoning_effort == "high"`.
- LD9 (OPEN, minor/out of scope). Invalid request arguments inside `application.implementation.read` (e.g. unsupported `prefix` arg on Turn 2, `operations.jsonl` L5989-5992) log `ERROR harness.tool.failed (handler_failed)` instead of `WARNING harness.tool.rejected (invalid_arguments)`, surfacing `1 issue` in the footer even when Rocko self-corrects cleanly on the next call.
- Existing items observed again (no new ID): `RS2` / `BS4` (Linux clock UTC-6 vs Windows host UTC-7 on birth/restart local time); `LP8` ("1 issue" footer on Turns 1–2 before fixes traced to `invalid_arguments` retry and LD1 `output_budget_exhausted`, and on Turn 2 of the self-repair check traced to LD9).

## Live Codex CLI install & sign-in prep (2026-11-28; main c66980b; seen live)

First live Codex CLI install through Rocko in Chat (`application.components.update_cli`, `cli.codex`) downloaded `openai-codex 0.172.0` (latest unpinned from PyPI) and failed at post-install `--probe`. Proved three blockers plus silent upgrade-error logging, landed `c66980b` (cross-reviewed by Gemini 4 Hydrogen High; 161 pytest passed in `ar-dev-tests`), restarted AR cleanly once, and verified live Codex `0.172.0` install succeeding in 39.7 s with 11 models (`gpt-6.2-sol`..`gpt-5.5`, reasoning `low`..`ultra`) ready for owner sign-in (`codex-models-ready.png`).
- CX1 (FIXED in `c66980b`, seen live 11-28). `codex_sdk_worker.py:verify_overrides` failed on `openai-codex 0.172.0` because `config/read` omits `tools.update_plan` from its `tools` echo even though it parses `tools.update_plan.enabled=false`. Fix: keep sending the override while excluding `tools.update_plan` from echo comparison (`UNECHOED_OVERRIDES`).
- CX2 (FIXED in `c66980b`, seen live 11-28). `codex_sdk_worker.py:verify_overrides` enforced strict `type(value) is type(expected)`, rejecting `0.172.0`'s float-echoed MCP timeouts (`20.0`/`30.0`/`60.0`) against TOML ints — breaking both `--probe` and every real non-mediated MCP SDK turn (`cli_config_refused`). Fix: accept equal `float` echo for expected `int` while keeping `bool` strictly distinct and rejecting unequal floats.
- CX3 (FIXED in `c66980b`, seen live 11-28). `claude_sdk_upgrade_worker.py:install()` put `CODEX_HOME` inside the release tree (`probe-home/.codex`), so `0.172.0`'s `app-server` left short-lived `arg0-linux` symlinks inside the release tree that tripped `check_storage()` (`unexpected link`). Fix: place probe `CODEX_HOME` in `tempfile.TemporaryDirectory(dir=tree.parent, prefix="probe-codex-home-")` spanning `--probe` and `--version`, guaranteed removed on ok and fail. Seen live: 0 leftover `probe-codex-home-*` dirs.
- CX4 (FIXED in `c66980b`, seen live 11-28). `claude_sdk_upgrade_worker.py:run()` dropped `returncode` and subprocess output on failure for every SDK upgrade step (both Codex and Claude), and `codex_sdk_worker.py` hid `--probe` exceptions behind a generic `turn.failed`. Fix: include exit code and a 2048-byte sanitized output tail in `run()` errors (staying in worker logs, not user `status.json`) and print `Type: msg` to stderr in `--probe` mode only.
- CX5 (OPEN, latent/out of scope). `openai-codex 0.172.0` accepts `model_reasoning_effort="none"`, which is absent from AR's Codex allowlists (`native_cli_provider.py:2671`, `harness_settings.py:285-287`, `account_model_pool.py:10`); no current Codex model lists `none`.
- CX6 (FIXED in `260c2f8`, seen live 11-28). After a retried Codex install succeeded, the top header `App notices` ticker kept showing the earlier failed-update notice because `app.js:recordFeedback` (`keepAction`) blocked a `needsAction=false` completion notice from replacing an unread `needsAction=true` failure notice. Fix: tag runtime-update notices with `<action>:<component>` subjects so a newer outcome covering the same subject(s) replaces the superseded topbar notice while keeping history and leaving unrelated action notices intact. Seen live on cold load: topbar shows `Codex's software is installed (version 0.172.0). Nothing else is needed.` with stale failure notice gone.
- CX7 (FIXED in `1ac06a7`, seen live 11-28). `account_model_pool.py:recommended_models` stripped release digits so `gpt-5.5` (`('gpt',)`) marked all 10 newer `gpt-6.2-*`/`gpt-6.1-*`/`gpt-6-*`/`gpt-5.6-*` models as editions and labeled `GPT-5.5` as `Recommended for master`. Fix: require matching release number for edition detection. Seen live: `GPT-5.5` no longer labeled `Recommended for master` in `Change model` or `Connect AI`. *(Tiny cosmetic nit: `API > Server` shows double period `No recommendation data from Codex..`.)*
- CX8 (FIXED in `1ac06a7`, seen live 11-28). Pool status omitted per-model `reasoning_efforts` and `gateway_cli_routes.py` did not validate edited reasoning levels against a model's supported catalog efforts (allowing invalid values like `ultra` on `gpt-5.5`). Fix: expose catalog `reasoning_efforts` in `project()` metadata / `settings_page()` and reject unlisted changed values in `configure_setting` / `configure()`. Seen live: saving `ultra` on `gpt-5.5` returned HTTP 400 with `"gpt-5.5 supports reasoning effort low, medium, high, xhigh or default, not ultra"` and preserved the existing value.
- CX9 (FIXED in `1ac06a7`, seen live 11-28). Saved Codex chat replies rendered `Agent Rocko · Reasoning: Low` (dropping provider and model because Codex SDK streams omit `observed_model`). Fix: kept `observed_model` honestly `None`, added optional nullable `requested_model` to `contracts/product/orchestrator-chat-transcript.schema.json` + `orchestrator_fabric.py` + `conversation-client.js`, and fell back to `observedModel || requestedModel` in `saved-chat-activity.js`. Seen live: both the prior Low reply and new live High reply render `Agent Rocko · Codex · gpt-6.2-sol · Reasoning: Low/High`.
- CX10 (FIXED in `1ac06a7`, seen live 11-28). Own-tools CLI jobs (`cli_job_runner.py:run_cli_job`) never called `record_cli_reply`, leaving `cli-sign-in.json` `verified: false` after successful live Codex turns. Fix: added `_note_sign_in` calling `record_cli_reply` on `outcome.ok` or `stopped_by=="signed_out"` across Codex, Claude, and Grok jobs. Seen live: `cli-sign-in.json` flipped to `codex_cli.worker.verified: true` after the live Codex High turn. *(Minor UI note: `Models > Connect AI` → `Codex` still displays `"A sign-in was completed earlier; the first chat reply confirms it still works."` even when `verified: true`.)*
- Existing items observed again (no new ID): `LP1` (approval card displays raw tool name + raw JSON arguments); `FC6` (Codex CLI install, device-code sign-in, 11-model pool, live Low & High turns, reasoning validation, and startup prewarm all **seen live 11-28**; Grok remains offline-only).

## Multi-model subagent delegation: Codex `gpt-6.1-terra` + Claude Sonnet reviewer (2026-11-28; main 260c2f8; seen live)

Rocko (Claude Opus 5.5 High) delegated a read-only self-check workflow to Codex `gpt-6.1-terra` plus an independent Claude Sonnet 5.5 reviewer (`selfcheck-terra-20261128`). On the first run, Terra succeeded (12 MCP calls) while `sonnet-review` crashed 115 ms after start with `executor_error:ValueError`. Proved root cause, landed `260c2f8` (cross-reviewed by Gemini 4 Hydrogen High; Node 8/8, WSL pytest 73/74 with 1 pre-existing failure verified on `HEAD`), restarted AR cleanly once, and verified `selfcheck-terra-20261128b` completing end-to-end (`accepted`, Terra 67.1 s / 7 MCP calls, Sonnet reviewer 14.7 s / `approved`, auto-woken Rocko summary 35.9 s; 0 console/page/HTTP errors).
- WF1 (FIXED in `260c2f8`, seen live 11-28). Any own-tools worker followed by an independent reviewer crashed the reviewer before calling its model (`executor_error:ValueError`): `orchestrator_fabric.py:7322` wrote `mediated_model_turn.context_policy` and `budget_started` markers then returned `native` without writing `mediated_model_turn.completed`, tripping `_require(not rows)` in `workflow_observation_evidence.py`, `workflow_public_source_evidence.py`, and `nested_workflow_evidence.py`. Fix: shared `workflow_evidence_verification.py` (`mediated_turn` returns `own_tools_job_unattested` strictly for unique startup markers, still failing closed on anything else via typed `WorkflowEvidenceUnverifiable(ValueError)`). Seen live: `sonnet-review` completed in 14.7 s with verdict `approved` (`0` crashes).
- WF2 (FIXED in `260c2f8`, seen live 11-28). Workflow run records in `recorded_model_identity.py` showed blank `observed_model` for Codex workers without a unified display/basis field. Fix: added `model` (`observed or requested`, excluding `configured-default`) and `model_basis` (`observed` | `requested` | `null`) while keeping `observed_model` honestly `null`. Seen live: Terra recorded `model: "gpt-6.1-terra", model_basis: "requested", observed_model: null`; Sonnet recorded `model: "claude-sonnet-5-5", model_basis: "observed"`.
- WF3 (OPEN, minor/out of scope). When an independent reviewer attaches a non-blocking suggestion (`"Flag capability count discrepancy in final summary"`), if Rocko does not call the suggestion-disposition tool before ending its summary turn, the host logs `ERROR orchestrator.workflow.suggestions_closed_by_host` and displays `Rejected: Rocko's turn ended with no room left to decide`.
- WF4 (OPEN, minor/out of scope). During workflow dispatch, probing phase `operation.application-service.reviewer` returned `409 orchestrators.read.conflict` (`no qualified route exists`, recovered cleanly to `operation.repository-analysis.reviewer`); earlier follow-up turn also saw Rocko try bare tool name `application.logs.read` before `mcp__ar__application_logs_read`, and a brief auto-recovered `ui.session_expired` 401 burst before the first workflow turn.
- WF5 (OPEN, minor UI polish). Narrow 1st column in 3-column Chat Markdown tables can wrap short headers/words awkwardly (e.g. `"Models"` → `"Mo\ndel\ns"`).

## Self-repair readiness blockers (2026-11-28; main ce5cc0d; seen live)

Audited AR's self-build pipeline end-to-end inside `linbox-Agent_Rocko` before handing AR the bug list; found 3 hard blockers, fixed all 3 (`ce5cc0d`, Gemini 4 Hydrogen High authored, Gemini 4 Argon High reviewed, 22/22 pytest passed in `ar-dev-tests`), restarted AR cleanly once, and verified 100% live qualification on installed `/usr/local/share/agent-rocko/source/` (`check-product-contract` PASS, `check-python-static` PASS, `check-harness-behavior` host 6/6 + candidate 121/121 PASS, 0 failures/errors; 0 startup warnings/errors).
- SB1 (FIXED in `ce5cc0d`, seen live 11-28). Three stale files in `src/agent_rocko/self_build_tests/` caused 6 failures in `check-harness-behavior` (115/121), blocking every self-build candidate: `test_chat_markdown.py` (expected `# unsupported` literal after heading support landed), `test_codex_reasoning_effort.py` (expected old 3-token command tail before `--config features.goals=false`), and `media_integration.mjs` (`artifactBareMediaType` missing from VM context). Fix: updated all 3 stdlib `unittest`/Node tests. Seen live: candidate 121/121 PASS, 0 FAIL.
- SB2 (FIXED in `ce5cc0d`, verified in `ar-dev-tests` 11-28). `cli_route_spread.py:165-191` bailed out with `default_not_a_cli_login` when `role=="reviewer"` and `cli.reviewer` was unset (`default is None`), blocking automatic independent Codex reviewer selection from the published CLI pool. Fix: allow `role=="reviewer"` (`among is None`) to spread across published `CLI_PROVIDERS` pool routes even when `default is None`, still avoiding sibling worker providers.
- SB3 (FIXED in `ce5cc0d`, verified in `ar-dev-tests` 11-28). `cli_job_fabric.py:granted_effects()` (`:3586-3614`) short-circuited `reviewer.*` to `frozenset()` (stripping `application.self_build.review` from every CLI reviewer) and excluded `application.self_build.qualify`/`.baseline` from `operation.repository-validation.worker` on new candidates (`max_candidates > 0`). Fix: grant `.review` to authorized `operation.repository-*.reviewer.*` and `.qualify`/`.baseline` to `operation.repository-validation.worker` under `Full auto` while keeping `read_only`/`ask` strictly at `frozenset()`.
- SB4 (OPEN, operational note — not a bug). Inside `linbox-Agent_Rocko`'s `JobSandbox` (`bwrap`), Claude SDK native `Bash` fails (`socat` absent, nested `bwrap --unshare-net` returns `Operation not permitted`); `Read`/`Write`/`Edit`/`Glob`/`Grep` work, Codex `0.172.0` `workspace-write` works cleanly, and `.qualify` runs tests on the host. Also `docs/my_notes/bugs.md` is not copied into `/usr/local/share/agent-rocko/source/`, and autonomous self-build requires `Full auto` (applied changes update WSL installed source only, not `E:\AgentRocko`).

## Held approval card visibility & live DeepSeek API-key setup (2026-11-28; main d6544e0; seen live)

Live DeepSeek chat key intake (`DEEPSEEK_API_KEY=...`) cleanly vaulted `deepseek:chat` before model dispatch (zero raw secret in UI/DB/logs), then hit a hidden approval card for `endpoints.check` that timed out after 840 s because the approval bar scrolled off-screen and disappeared on reload/second tabs. Fixed in `d6544e0` (Gemini 4 Hydrogen High authored, Gemini 4 Argon High reviewed, all 25 new UI tests + both `test_5b_held_card.py` UI tests passed), restarted AR once, verified sticky + post-reload approval cards live, and completed DeepSeek live check (`$9.16 USD` balance, `deepseek-flash` 0.9 s, `deepseek-v4-pro` 1.6 s) + saved both connections (`provider_limits.deepseek: 2`).
- DS1 (FIXED in `d6544e0`, seen live 11-28; also resolves the easy-to-miss part of LP2). Held approval cards (`chat_tools.card held`) scrolled off-screen at the top of `.conversation-panel` while every bottom indicator claimed `Responding`/`Preparing the next step…`, and `conversation-client.js` gated `heldCard` on `activeTurn !== null` (making held cards unreachable on reload or in second tabs). Fix: made `.conversation-approval-panel` sticky (`position: sticky; top: 0; z-index: 2;`) with opaque surface background, updated status chip/banner/footer to `Approval needed` (`warning` tone, `busy: false`), and surfaced `row.card === "held"` from `_pollActivity`/`_snapshot`/`_heldRequest` when `activeTurn === null`. Seen live: sticky bar stayed pinned at bottom scroll and recovered cleanly after `page.reload()`, approving all 6 DeepSeek cards.
- DS2 (OPEN, minor UX). In post-reload polling mode (`activeTurn === null`), after approving a held card, the sticky `Approval needed` bar can briefly linger (~1–2 s) until the next poll; clicking `Review request` during that gap shows `"the held call does not have one exact pending invocation"` with a working `Retry exact review` button.
- DS3 (OPEN, minor UX/copy). Rocko's chat onboarding answer incorrectly stated DeepSeek's balance shows as unknown (live `account.balance_read` read `$9.16 USD`), named the tab `Models > Connect` instead of `Models > Connect AI`, and the raw internal `[Connection intake: ...]` system instruction block renders inside the visible user chat bubble (safe/scrubbed, just noisy).
- Existing items observed again (no new ID): `SA2` (first saved hosted DeepSeek connections + `provider_limits.deepseek: 2` require a restart to appear in `Change model`).

## Live LM Studio battery: bridge, 4-wide concurrency, load/unload, on-demand JIT (2026-11-28; main 68569e2; seen live)

Wired Windows loopback bridge (`http://127.0.0.1:1234` + Windows `python.exe`) via Rocko, restarted AR cleanly, and ran full Phase A + Phase B live tests on RTX 3090 (`thinkingmachines/inkling-2-mini`) + RTX 3060 (`lfm3-1.7b`). Verified live with 0 UI/console/HTTP errors: boot-time auto-detection (`45,312` ctx, `8` slots, `tools_probed=yes`, `thinking_probed: low_form=effort_low, off_form=null`), pinned memory recipe (`inkling-2-mini-speed-recipe`, auto-recalled), true 4-wide simultaneous concurrency (`91.4 s` overlap, `3.1x` speedup, Codex `gpt-6.1-terra` caught prototype-pollution bug in `groupBy` → Round 1 fix → `accepted`), explicit `lmstudio.load` (100% param readback match on RTX 3060), explicit `lmstudio.unload`, `on_demand.save` (`lfm3-1p7b-3060`), live **JIT cold load (`5.63 s`)** from unloaded state, and **120 s idle auto-unload** (`models.on_demand.idle_unloaded`).
- LMS1 (OPEN, real functional friction on small-slot on-demand models). `orchestration_workflow.py:897-900` rejects `reasoning_effort` on an on-demand route until a thinking probe has run on a loaded instance, leaving first-call JIT thinking unthrottled; combined with AR's ~3,200-token workflow prompt wrapper leaving only `~911` tokens (`768` output cap) in a `4,096`-token per-slot window (`8192 / 2`), `lfm3-1.7b`'s JIT call hit `output_budget_exhausted` in 9 s while still in `state="thinking"`.
- LMS2 (OPEN, playbook speed/feature gap — queued for AR self-repair later). AR's `on_demand_models.py` schema has no per-model `notes`/`instructions` field (advisory notes work via pinned `memory_save`), no custom syntactic `assistant` prefill strings (needed for 0-thinking on `inkling-2-mini`, which ignores empty thinking-tag prefill), and no `stop` sequences; AR's ~3,300-token workflow wrapper also inflated 4-wide `inkling-2-mini` TTFT to ~29 s (plus 40–86 s `effort_low` thinking).
- LMS3 (OPEN, operational note). `on_demand_models.py:474-479` always triggers its own AR-owned load rather than reusing a manually loaded LM Studio instance (Rocko caught this itself and safely avoided OOMing the 3090 with a second 18 GB `inkling-2-mini` copy).
- LMS4 (OPEN, priority focus — dynamic context evaluation & paginated tool budgeting). All models across the pool (hosted, CLI, and tight-context local LM Studio slots of 4k–5.6k tokens) should have context length dynamically evaluated and tool/instruction budgets sized & presented via pagination so small-context local models aren't starved of output room by ~3.2k-token fixed wrappers.

## Long-range Overwatch Cycle 1: pre-dispatch checkpoint fix + Rocko's first autonomous self-apply (2026-11-28; main 5672788 + WSL self-build de4190aa; seen live)

Switched live AR Chat (77-message session) to `Full auto` and hit a pre-dispatch `ContextCapacityError` blocker (`CK1`). Proved root cause, landed reviewed fix `5672788` (Gemini 4 Hydrogen High authored, Gemini 4 Argon High reviewed; 36/36 pytest passed in `ar-dev-tests`), restarted AR cleanly once, and verified `5672788` auto-checkpointed the 77-message tail cleanly (`#1916`, `history_ceiling_bytes=9921`, 0 errors). Rocko then ran Cycle 1 autonomously: scanned its own native logs 5 times (`application.logs.read`), dispatched multi-endpoint workers (Codex `gpt-6.2-sol`, DeepSeek `deepseek-flash` & `deepseek-v4-pro` with native tool calling), autonomously diagnosed a reviewer evidence-SHA crash (`OW8`), retried cleanly, applied **LD8** via Windows guardian (`50.5 s` restart, `status: completed`), auto-woke, and live-verified `self_model` `reasoning_effort: "high"` (`overwatch-cycle1.png`).
- CK1 (FIXED in `5672788`, seen live 11-28). Switching a long Chat session to `Full auto` expanded `system_context` by `+14.7 KB` and shrank `projector.max_bytes` from `22,981 B` to `9,921 B`; `_project_automatic_checkpoint()` in `context_checkpoint.py` clamped its ceiling to `7,440 B` (`3/4`) and unconditionally pinned `1,320 B` of optional `extra` historical work/notification rows, causing mandatory compaction to fail with `ContextCapacityError` before dispatch. Fix: fall back to `hard_ceiling = max_bytes - max(1024, max_bytes // 16)` and then drop optional `extra` pins (preserving required/recent events and fail-closed rejection on irreducible turns). Seen live: `#1916`, `#2353`, `#2383` committed cleanly with zero `ContextCapacityError`.
- OW1 / Rocko `NEW-1` (OPEN, surfaced by Rocko log scan). Deterministic first-call-after-schema-load `invalid_arguments` where model passes stringified JSON (`payload`/`workloads` must be object/array, not string).
- OW3 / Rocko `NEW-3` (OPEN, surfaced by Rocko log scan). Manually loaded LM Studio route (`thinkingmachines/inkling-2-mini`) rejects `reasoning_effort` on dispatch (related to `LMS1`).
- OW6 / Rocko `NEW-6` (OPEN, surfaced by Rocko log scan). `chat_approval_answer.left_cards_failed` recurred on startup (needs audit of why a second cause persists beyond `LD3`).
- OW7 / Rocko `NEW-7` (OPEN, surfaced by Rocko log scan; queued for Rocko Cycle 2). Reviewer/worker `executor_error:ValueError` drops the exception message in workflow records/logs.
- OW8 / Rocko `NEW-8` (OPEN, hit live & diagnosed by Rocko in Cycle 1; queued for Rocko Cycle 2). Workflow evidence/verdict verification crashes with `ValueError` on duplicate upstream evidence SHAs when a downstream validator echoes an upstream worker's JSON verbatim.
- OW9 / Rocko `NEW-9` (OPEN, surfaced by Rocko log scan). `application.self_build.baseline` flags a candidate's newly added test file (which imports a symbol added by the candidate) as a baseline load failure.
- OW10 / Rocko `NEW-10` (OPEN, surfaced by Rocko in Cycle 1). Worker auto-recovery after a failed Codex round fell back to Claude Opus despite operator preference to conserve Claude quota.
- OW11 (OPEN, observed live in Cycle 1). Codex `gpt-6.2-sol` Round 0 author exited `-15` (`OwnToolsError` / `cli_tool_boundary`) after 159 s and 3 `WorkspacePathMissing` reads; needs inspection (timeout vs workspace path).
