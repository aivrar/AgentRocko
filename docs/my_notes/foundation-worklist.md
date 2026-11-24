# Foundation work list

Started 2026-11-23. The user's decisions for each group are quoted in my memory note `user-intent-2026-11-23`. Bug ids refer to `bugs.md`. Status words: todo, briefed (worker running), review, done, waiting (needs the user).

How each piece runs: a worker does it, I review, the Codex reviewer reviews, then a Playwright check in the running app where the change can be seen. Before-copies and reviews for each piece go under `.team/out/<piece>/`. Changes under `src` go live at the next AR start; changes under `packaging/` or `native/` need their build path.

## 1. Generated data: clean out, and stop one bad item breaking a page or the start
- 1a. Media Library blank on `text/plain; charset=utf-8` (L1). Fix the page check and make one bad item not blank the page. — source accepted 2026-11-23 after three rounds (my review, one Codex review, 43 Node tests pass); proven live 2026-11-23
- 1b. One unreconcilable saved render stops the start (B3); an unreadable on-demand store stops the server. A bad record must disable its feature loudly, not the app. — source accepted 2026-11-23 after four rounds (my review, two Codex reviews; I ran 84 tests in five touched files: pass); a broken hosted row writes a failure note on every listing (nit, not fixed); AR starts with it (no bad record on this installation, so the skip paths ran only in tests)
- 1c. Clean all generated media and other generated data out of this installation. Needs the safe procedure from 4a first (what references what). — todo

## 2. Permissions
- 2a. A refused permission ends the turn under Full auto (B2). — source accepted 2026-11-23 after three rounds (grant refusals only; integrity checks still end the turn); 240 tests; not reached live in three tries
- 2b. Map the permission levels as they are (per-agent mode, five per-stop switches, master switch), how a person sets them and how AR sets them when told to; list gaps against "levels from guarded to full auto, set by the person or by AR on request, per orchestrator". Includes B12 and O11. — map back 2026-11-23 (`.team/out/permissions/PERMISSION-MAP.md`); five gaps listed; needs the user on the shape of the levels
- 2c. Build what 2b shows is missing. — waiting on 2b

## 3. Safety net
- 3a. Local git baseline of the active tree (no push): ignore-file audit, size and secret-name check, then one commit. — done 2026-11-23: commit 6674440, tag `baseline-2026-11-23`, 6,570 files, byte-for-byte check passed; plan and undo steps in `.team/out/git-baseline/PLAN.md`
- 3b. CI runs Python 3.10, project needs 3.11 (B11). — todo
- 3c. Test that cannot pass: stale hashes in `config/product/omni-source-transfer.json` (B7). — todo
- 3d. Six test files do not load on Windows (`cli_job_runner.py:686`, `os.O_NOFOLLOW`); 65 tests fail on Windows for environment reasons (symlinks, `os.geteuid`, temp folder inside the repo). Decide which should run where; one command that runs what can run. — todo
- 3e. Direct edits to `src` go live with no review by AR (O15). — waiting (the user's call; not raised again yet)

## 4. Storage
- 4a. Map every place generated data and leftovers pile up, what AR's own cleanup and retention already do, and what is safe to delete in what order. — map and design back 2026-11-23 (`.team/out/storage/STORAGE-MAP.md`, `STORAGE-DESIGN.md`); measuring inside the distro; seven decisions for the user
- 4b. A setting for how much to keep; cleanup easy from the page; AR can do it when asked. — waiting on 4a
- 4c. Leftovers never cleaned: self-build, cli-jobs (O3). — waiting on 4a
- 4d. Free-disk check before large downloads (O5); removing a downloaded model (O6). — waiting on 4a
- 4e. Automatic shrink of the distro's disk file after deletions (O16). Guardian work: needs a guardian build. — waiting on 4a

## 5. Things that must match
- 5a. Guardian on disk differs from its manifest (B6). — todo (goes with the guardian build in 4e)
- 5b. Stop and start may use scripts from different places (O10). — todo

## 6. Portability
- 6a. Audit everything that ties AR to this machine or drive (fixed `E:\` path in the build, default distro name in the update script, hand repair of the WSL registration after a move, any other absolute path) (B9). — audit back 2026-11-23 (`.team/out/portability/PORTABILITY-AUDIT.md`); top two findings checked by me; fixes grouped: scripts, src, guardian build, host build
- 6b. Fix what 6a finds. — waiting on 6a

## 7. Limits that should adapt
- 7a. Audit every fixed limit and whether the adaptive code is connected (B1, B10, O7, O8, O9). — audit back 2026-11-23 (`.team/out/limits/LIMITS-AUDIT.md`); my review pending; ten proposed pieces, five decisions for the user
- 7b. Fix by group. — waiting on 7a

## 8. Stale code
- 8a. Trace what is really unused: the `legacy_api.py` layer (O14), skill publishing (O13), dead MIDI renderer (B13), the start-up CLI update class (B14); and how CLI updates work now (O2). Removal plan. — trace back 2026-11-23 (`.team/out/stale-code/STALE-CODE.md`): 40 modules, about 14,750 lines plus `legacy_api.py` (3,471) removable; skill publishing is NOT stale (backs two live capabilities); my spot-check pending
- 8b. Remove it, after the git baseline (3a) so every removal can be seen and undone. — waiting on 3a and 8a

## Second wave, started 2026-11-23 (after the baseline commit)
- Stale code removal (8b): done, committed 4b373b2 and proven live 2026-11-23 (AR starts, 11 pages, 0 errors). 41 source modules and 52 test files gone. Kept: skill publishing, adaptive controller, preemption, resource observer, the Python promotion guardian (a packaging qualifier imports it). Its edit to `pyproject.toml` refused the start (F14); restored in e44735c.
- Limits pieces 1 to 4 (7b): pieces 1 to 3 accepted in source 2026-11-23 (settings ceiling, one rate-limit clock, single copies; no Codex pass yet; restart needed). Piece 4 (budget follows the machine, F1): helper and tests in `src`, NOT connected; the running server has no path that changes the budget, so it needs the ready patch `.team/out/limits/configure_resources-follow-host.patch` to `packaging/linux`, which a normal start does not install. Waiting on the build path from the guardian piece.
- Portability without a native build (6b): source accepted and committed 2026-11-23 (981d52d): distro name from the installation, `-BaseRootfs`, running port in three places, launcher paths; two person-run scripts written, dry-run by default, UNVERIFIED on a real machine. Left for the guardian and host builds: repair in the guardian, carried disk, port-only `instance.ini`, unregister ownership, host path handling. Still hard-coded 10190 in `ui/comfy-client.js:210` and some qualification scripts.
- Storage without a decision: committed 867ffb0. The System page preview is proven live 2026-11-23 (287 s, "complete", folders explained; F6 fixed). The free-disk check before large downloads (O5) is in source, not exercised live. No Codex pass yet.
- Guardian (4e, 5a, 5b, 6b): design and proof builds back 2026-11-23 (`.team/out/guardian/GUARDIAN-DESIGN.md`). A guardian-only build and install path exists (`packaging/windows/qualify_guardian.py`, `update_stopped_guardian.py`). B6 settled: the root exe is the old one (11-15); source and manifest agree. O10 settled by reading: stop should run the installed script. Build order of 13 small guardian steps; six decisions for the user; answer on the `packaging/linux` install path still to come. **First guardian build installed 2026-11-23 (9a15bb7, exe fa89b123): /Brepro, ownership before terminate/unregister (D), O10, F14, qualifier fix; proven live (start, pages, clean stop).** Next guardian steps wait for the user: identity files, moved folder, carried disk, hand copy, shrink, start-script allowlist (F12), manifest match (B6).
- Waiting for the user: how far to clean (media only or the whole history), agent memory, the 59 GB of guardian archives; the permission ladder (three questions); preemption, hosted route concurrency, chat limits, a Grok two-job test.
- Safety net (3b, 3c, 3d): CI on 3.11 and the omni ledger committed baa69b2; test map written (`.team/out/safety-net/TEST-MAP.md`); file index cleaned. Next: apply the Windows skip hook, fix T1 to T3 in `bugs.md`.

## Third wave, started 2026-11-23 evening
- F14 proven live: AR started with `pyproject.toml` differing from the installed copy (56092a5). Corrected leftover label proven live (30ba8b3).
- Tests (3d): Windows skip hook applied, 82 collection errors to 0; T1 fixed (338a044). Part 3 briefed: xfail(strict) with reasons for the three serve tests and the lock inventory, real checks for three UI assertions.
- Storage (4a to 4c): engine 637d294, panel and capability 7b7b8f4, both proven live 2026-11-23 (one real cleanup from the page, one from Rocko through the card). Three review passes. Linux tests run in the distro. Open: SN1 to SN6 and S1 to S4 in `bugs.md`; part 3 (automatic keeper); the disk-file shrink (guardian, waits for the user); the rest of "clean all media out" (project-used, lineage, unrecorded, uploads).
- Storage part 3 (keeper, fast check, live nits): committed 46b14b0 after a fourth review pass; NOT live-checked (the 23:27 start was not approved, F15). One start needed: time Check storage, keeper first pass at +10 min, Rocko wording, last run shown on open, the off switch.
- Storage part 4 briefed (same Opus worker): `cli-jobs` and `self-build` owners state "finished", readers for the unknown owners, the 50 unrecorded items, three source-pin gaps.
- Live bugs L3 (fleet status too large, receipt says succeeded) and L5 (routing check errors at start): briefed (Opus), piece folder `.team/out/live-bugs`.
- 2026-11-24: Storage part 4 committed 6888cb5 (two review passes): `cli-job-copies` cleanable by page and Rocko only, never by the keeper (`NEVER_AUTOMATIC`); `self-build` still measured only (no terminal state on a candidate, promotion state lives in the guardian); `browser_vision` has no durable record. Declined: ignored files go with the copy (AR already says they are not kept); two servers on one state root. Untested anywhere: the audio-edit source hold (`soundfile` missing). Open decision: classing of existing library items from `browser.control`, `artifacts.export_bundle`, `agent-rocko.tts`.
- 2026-11-24: Live bugs committed 4768290: L3 fleet status views, L5 routing check not-ready. Left: the chat activity view still says "Tool succeeded" for a reply refused for size (durable event unchanged); other growing read actions listed by the worker (`presets`, `routes` planning view, `team_catalog`, `team_status`, `load_presets`, `on_demand.list`, `endpoints.status`).
- One clean start needed for the live check of 46b14b0, 4768290 and 6888cb5 together.
- 2026-11-24 02:30: committed af7b8e2 (model tool read answers bounded: short rows, paging, item, exact field read) and 042046e (compile check in the updater; guardian rolls back by itself on a dead server during a trial start); guardian rebuilt and installed. Workers now edit in git worktrees under `.team/wt`; `main` changes only by my commits.
- One start now carries five unchecked commits: 46b14b0, 4768290, 6888cb5, af7b8e2, 042046e plus the new guardian. Scripts: `.team/out/live-2/round3.mjs`, `round3-log.sh`.
- 2026-11-24 morning: live check of the five commits and the new guardian passed (details in `bugs.md`); F16 rollback proven live.
- Limits (7b) continued: committed 10968d3 (backup model floor follows the request; workflows at once from the budget, never below 2) and 23c8c7a (hosted and CLI watch limits learned per configured route: raise only, probing after a stop, ceiling = route timeout). Both not live-checked. Left by the workers: the model-load fence stays machine-wide (it guards a machine-wide RAM reading); 30 s resource waits and pressure thresholds listed, unchanged; a chosen chat backup that fails its own context projection is not followed by the next candidate (`chat_model_backup.py` about :400, `orchestrator_fabric.py:5464`); `model_temperature` cannot be live because the recursive request hash includes it (`model_harness_runtime.py:1774-1789`).
- Limits piece 5 (settings live without restart): in review, worktree `limits-live-settings`; rule decided by me: a switch that loosens what AR does without a person applies at the next start, tightening applies at once.
- Test debt seen on Linux at main: 18 to 19 failures in the ctx/backup/workflow-runtime group, 6 in the model-call group (same ids before and after the pieces; lists in `.team/out/storage-engine/linux/c2-*-main.failed`).
- Limits piece 5 committed 85b48ba (settings live without restart; field table in `.team/out/limits-live-settings/FIELDS.md`). Still restart-only with reasons: provider_limits, background_slots (broker budget set at start), cli, primary_route_ref, primary_local_setup, lm_studio, model_timeout_seconds (adapters built at start), model_temperature (recursive request hash), the Full auto switches, cli_prewarm, routing_update_recent_days, payload_folder/address. Live check owed (next start): save "network wait" (message says applies now), save a provider limit (message names it), log detail to Normal, log days rewrite the rule files; raise the chat output limit and see the next reply use it.
- Three commits wait for the next start: 10968d3, 23c8c7a, 85b48ba.
- Guardian F17 general fix committed a743946; candidate qualified, install waits for AR to be stopped (see bugs.md F17). Four commits wait for the next start: 10968d3, 23c8c7a, 85b48ba, and the small-fixes piece when committed.
- Small fixes committed a9f799c (footer tool rows on the own-tools path, refused reply label in saved activity, storage title and note, Comfy port check). Hard-coded 10190 left on purpose: `product_operations.py:392,405,505`, `self_build_static_qualification.py:160` (they check what the shipped manifest says), `api_contracts.py:951` (OpenAPI servers URL). Live checks owed: footer count on both chat paths; Storage tick, row, confirm text; a saved turn with a 413 reply.
- Render-recover piece committed (F11, hosted media unreadable-vs-status, lease release refusal at start). Reviewer finding 4 of `.team/out/startup-robust/review-2.md` (start releases leases of unlisted records) deliberately not changed: releasing a dead activity's lease touches no record; holding it would leak capacity. Live checks owed: Recover of a kept render (refused with the code; a normal recover still completes); hosted media job with a broken progress file keeps its real state.
- Test debt: T1, T2, T5 closed (e6f4b70); T3 is a stale ledger (answer 5).
- Render-leftovers committed (F10). Live checks owed: Storage panel shows the new row with its note, unticked, with job copies and imported media also unticked; ask Rocko to clean up storage without naming categories: the card must not list job copies or render files; Video page words for a refused Recover.
- Bad-row piece committed (F8: P6 and part of P2). Nothing to check live without a damaged row; a start with the new source is the check that nothing regressed (hosted media list, Comfy extension list, a render, runtime updates page).
- Backup-chain committed 38b4cd0 (B1 partly; open gaps in bugs.md B1).
- 2026-11-24, user: no further scope; finish what is started; out-of-scope bugs go to bugs.md only. Nothing is in progress now. No worktrees. OWED: one restart with the user present: install the qualified guardian (bugs.md F17 has the hashes), then one live pass over the nine source commits since 05:43 (10968d3, 23c8c7a, 85b48ba, a9f799c, c104619, dfffa43, a9cd68a, 38b4cd0, plus a743946 through the guardian). After that, the big foundation items wait on the user's decisions: permission ladder (answer 2), shrinker thresholds and safety copy (answer 4), portability/guardian decisions (answer 6).
- 2026-11-24 10:15: guardian 148929ca installed; live pass done (bugs.md, "Live check 2026-11-24 10:16-10:40"). Nothing is in progress. Reviewer is now Codex `gpt-6.2-sol` (user, 2026-11-24). NEXT, all waiting on the user's decisions: permission ladder (answer 2), shrinker thresholds and safety copy (answer 4), portability/guardian decisions (answer 6).

## Done
- Settings stores moved off the models disk (B4): done and proven live 2026-11-23.
