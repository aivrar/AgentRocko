# Foundation work list

Started 2026-11-23. The user's decisions for each group are quoted in my memory note `user-intent-2026-11-23`. Bug ids refer to `bugs.md`. Status words: todo, briefed (worker running), review, done, waiting (needs the user).

How each piece runs: a worker does it, I review, the Codex reviewer reviews, then a Playwright check in the running app where the change can be seen. Before-copies and reviews for each piece go under `.team/out/<piece>/`. Changes under `src` go live at the next AR start; changes under `packaging/` or `native/` need their build path.

## 1. Generated data: clean out, and stop one bad item breaking a page or the start
- 1a. Media Library blank on `text/plain; charset=utf-8` (L1). Fix the page check and make one bad item not blank the page. — source accepted 2026-11-23 after three rounds (my review, one Codex review, 43 Node tests pass); live check in the app pending
- 1b. One unreconcilable saved render stops the start (B3); an unreadable on-demand store stops the server. A bad record must disable its feature loudly, not the app. — source accepted 2026-11-23 after four rounds (my review, two Codex reviews; I ran 84 tests in five touched files: pass); a broken hosted row writes a failure note on every listing (nit, not fixed); live check pending
- 1c. Clean all generated media and other generated data out of this installation. Needs the safe procedure from 4a first (what references what). — todo

## 2. Permissions
- 2a. A refused permission ends the turn under Full auto (B2). — source back 2026-11-23, small and clean by my reading; Codex review running; live check pending
- 2b. Map the permission levels as they are (per-agent mode, five per-stop switches, master switch), how a person sets them and how AR sets them when told to; list gaps against "levels from guarded to full auto, set by the person or by AR on request, per orchestrator". Includes B12 and O11. — map back 2026-11-23 (`.team/out/permissions/PERMISSION-MAP.md`); five gaps listed; needs the user on the shape of the levels
- 2c. Build what 2b shows is missing. — waiting on 2b

## 3. Safety net
- 3a. Local git baseline of the active tree (no push): ignore-file audit, size and secret-name check, then one commit. — briefed (Sonnet prepares, piece `git-baseline`; I make the commit after review)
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

## Done
- Settings stores moved off the models disk (B4): done and proven live 2026-11-23.
