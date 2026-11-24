# Top-level inventory

Read-only listing of `E:\AgentRocko`, everything that is not the main application source. Sizes are bytes. Dates are last-modified (local time). "(from name)" means the purpose was inferred from the name only. "unclear" means I could not tell. Not opened on purpose: `free-ai-keys.env`, `docs\.deepseek_env`, `website\.env`, `docs\my_notes`.

Root folders that belong to other workers' shares (`src`, `tests`, `native`, `packaging`, `contracts`, `config`, `scripts`, `engines`, `state`, `guardian-state`, `storage`, `linux`, `build`, `cache`) and dot-folders (`.claude`, `.git`, `.pytest_cache`, `.ruff_cache`, `.team`) are not described here.

## Files at the root

| Name | Kind | Size | Modified | What it is |
| --- | --- | --- | --- | --- |
| `.gitattributes` | file | 30 | 2026-08-22 | One rule: Markdown files get blank-at-end-of-line whitespace handling. |
| `.gitignore` | file | 1074 | 2026-11-23 | Git ignore rules (not read line by line). |
| `.ignore` | file | 259 | 2026-09-19 | Search-only exclusions for ripgrep: `/artifacts/qa/`, `/artifacts/maintenance/`, `/cache/`, `/guardian-state/`, `/state/`, `/side_auditor/.pytest_*/`. Says it does not change Git tracking or packaging. |
| `01-TQ_Server.md` | file | 23481 | 2026-08-13 | Index of the TQ Server sibling app (identity, surfaces, HTTP paths, tests). Says its authoritative source is `E:\linux\template\app\apps\TQ_Server`. Links to `appendices/` (that folder has moved, see MOVED.txt). |
| `02-tts_server.md` | file | 18063 | 2026-08-21 | Index of the TTS Server sibling app (distro `linbox-TTS_Server`, ports 8300 and 9300). Authoritative source `E:\tts_server`. Links to `appendices/`. |
| `03-video-maker-editor.md` | file | 16195 | 2026-08-13 | Index of the video-maker-editor sibling app (offline NLE; product version 1.2.0). Authoritative source `E:\video-maker-editor`. Links to `appendices/`. |
| `04-Omni_Studio.md` | file | 19899 | 2026-08-13 | Index of the Omni Studio sibling app (image, video, audio, ComfyUI workers; distro `linbox-Omni_Studio`). Authoritative source `E:\linux\template\app\apps\Omni_Studio`. Links to `appendices/`. |
| `05-SHARED-DEPENDENCIES-AND-MERGE.md` | file | 19864 | 2026-08-13 | Constraint list for merging the four sibling apps (TQ, TTS, Video Maker, Omni) into one app: what each owns, what can be shared, download plan. Dated 2026-08-13. |
| `AGENTS.md` | file | 3139 | 2026-10-27 | The standing working-preference instructions for the coding assistant (continue active operations; no C: for large data; portable future-release constraints). |
| `AgentRocko.exe` | file | 1342976 | 2026-11-15 | Windows executable. Version resource is empty. Role: unclear; likely the Windows host program (from name). |
| `AgentRockoRuntime.exe` | file | 474112 | 2026-10-19 | Windows executable. Version resource is empty. Role: unclear; likely the guardian/runtime helper (from name). |
| `app.json` | file | 338 | 2026-08-27 | Launcher descriptor: name Agent Rocko, distro `linbox-Agent_Rocko`, port 10190, setup `packaging/linux/setup.sh`, start `packaging/linux/start.sh`, window 1440x900, snapshot true. |
| `artifact-manifest.json` | file | 17501 | 2026-11-16 | Release manifest, schema 1.0.0, product agent-rocko, release 0.1.0, created 2026-11-17 (UTC), distro `linbox-Agent_Rocko`, ingress `127.0.0.1:10190`, Python "direct-ar-owned-cpython-3.14.7", a rootfs SHA-256, and an import-tail file list. |
| `free-ai-keys.env` | file | 1925 | 2026-10-17 | Not opened (rule). Name suggests API keys; treat as secret. |
| `pyproject.toml` | file | 2711 | 2026-11-16 | Python project file for `agent-rocko` 0.1.0, requires Python >=3.11; pinned core dependencies (PyYAML, cryptography, lmstudio, jsonschema, packaging); optional extras `claude`, `browser`, `browser-camoufox`, and others. |
| `README.md` | file | 58826 | 2026-10-18 | Main README. Says Agent Rocko is one Linux distro `agent_rocko`, one installed Python, one ingress at `127.0.0.1:10190`; the separate VME Windows build is out of scope. Names a "current portable baseline" at `build/portable/AgentRocko-0.1.0-20260829-145430`. Links to `DIRECTORY-GUIDE.md`, `HARNESS-MASTER-OVERVIEW.md`, `CURRENT-USER-DIRECTIVES.md`; the first two and `CURRENT-USER-DIRECTIVES.md` are now in the archive folder, not at root. |
| `webview.dll` | file | 98816 | 2026-10-18 | Windows WebView DLL, sits beside the exes (from name; version resource empty). |

Other root files: none. Root folders list is complete in the table of folders below.

## agent_rocko

- Kind: folder. Entries: 3 (`__pycache__` folder, `__init__.py` 1344 bytes, `__main__.py` 291 bytes). Modified 2026-09-19.
- `__init__.py` (modified 2026-10-31): a shim. It loads the canonical package from `src\agent_rocko`. If an installed copy exists under the Python prefix `lib/pythonX.Y/site-packages/agent_rocko`, that installed copy wins. Its docstring says importing as `src.agent_rocko` would create two copies of every contract class.
- `__main__.py` (291 bytes): not opened; (from name) the module entry point.

## audiogen

- Kind: folder. Entries: 2 (`__pycache__` folder, `__init__.py` 632 bytes). Modified 2026-09-19.
- `__init__.py` (modified 2026-08-29): a shim that loads the canonical package from `src\audiogen`; docstring says "the canonical AR-owned VME composer".

## tts_audio_core

- Kind: folder. Entries: 1 (`__init__.py` 647 bytes). Modified 2026-08-29.
- `__init__.py`: a shim that loads the canonical package from `src\tts_audio_core` in source checkouts; docstring "the canonical AR-owned TTS audio core".

## vme_core

- Kind: folder. Entries: 2 (`__pycache__` folder, `__init__.py` 634 bytes). Modified 2026-09-19 (`__pycache__` 2026-09-27).
- `__init__.py` (modified 2026-08-29): a shim that loads the canonical package from `src\vme_core`; docstring "the canonical transferred VME core".

## docs

- Kind: folder. Modified 2026-11-23. Root files: `README.md` 1963 bytes (2026-10-18), `WORKSPACE-NAVIGATION.md` 1453 bytes (2026-09-19), `WORKSPACE-CLEANUP-2026-09-19.md` 2452 bytes (2026-09-19). Also `.deepseek_env` (52 bytes, 2026-11-22) is present and was NOT opened. `my_notes` skipped.
- `decisions\`: 57 files, all numbered ADRs. Titles start `0001-runtime-isolation-and-typed-adapters.md`, `0002-generation-aware-client-connection.md`, ... `0024-canonical-mediated-tools-and-durable-provider-turns.md` (first 10 shown: 0001 to 0010).
- `foundation\`: 31 files. First 10: `bounded-product-browser-control.md`, `content-free-observability-and-resources.md`, `creative-donor-backend-source-preservation-2026-08-30.md`, `creative-donor-behavioral-asset-preservation-2026-08-31.md`, `creative-donor-feature-disposition-ledger-2026-08-30.md`, `creative-donor-preservation-tranche-2026-08-30.md`, `generic-omni-private-workers.md`, `harness-autonomy-gaps.md`, `headless-comfyui-workflows.md`, `headless-omni-engine-catalog-and-placement.md`.
- `legacy\`: 1 file. `2026-08-27-retired-windows-development-venv.md`.
- `migrations\`: 7 files. First 10 (all 7): `2026-08-29-OMNI-UI-DONOR-AUDIT.md`, `2026-08-29-TQ-UI-DONOR-AUDIT.md`, `2026-08-29-TTS-UI-DONOR-AUDIT.md`, `2026-08-29-VME-UI-DONOR-AUDIT.md`, `2026-09-01-AR-FULL-UI-INTEGRATION-AND-QUALIFICATION.md`, `migration-ledger.template.json`, `README.md`.
- `plans\`: 4 files. `NATIVE-CONVERSATION-CONTINUITY.md`, `NEXT-RELEASE-LEAN-PACKAGING-AND-PORTABILITY.md`, `README.md`, `self-update-and-restart.md`.
- `qualification\`: 356 files total (351 direct entries). Mostly dated `2026-08-27-...json` result records (e.g. `2026-08-27-codex-cli-routing.json`, `2026-08-27-fresh-portable-rootfs-cp314.json`, `2026-08-27-minimax-music3-real-generation-cp314.json`). Five subfolders, each holding `operations.jsonl` and `operations.lock`, for the `2026-08-28-reviewed-candidate-commands...` runs (some marked `attempt-N-failed`).
- `reports\`: 1162 files total (8 direct entries). Subfolders: `audits\` (96 files), `creative\` (28), `harness\` (96), `history\` (892, includes `INDEX.md` and `path-index.json`), `runtime\` (27), `ui\` (21). Two top-level files: `2026-09-19-PAUSE-CHECKPOINT.md`, `2026-09-21-PAUSE-RESUME-CHECKPOINT.md`.
- `research\`: 5 files, all in `research\design\`: `AGENT-ROCKO-DESIGN-CONCEPTS.md`, `AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`, `DEEP-DIVE-ASSESSMENT.md`, `README.md`, `TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md`.

## artifacts

- Kind: folder. Modified 2026-10-28 (folder timestamp). Four subfolders, one level only:
  - `deliverables\`: 1 entry (modified 2026-10-01)
  - `maintenance\`: 1807 entries (modified 2026-11-01)
  - `qa\`: 27 entries (modified 2026-09-15)
  - `research\`: 2 entries (modified 2026-10-28)
- Not walked, per brief.

## logs

- Kind: folder. Modified 2026-09-08.
- `components\`: 2 entries (modified 2026-08-28).
- `publication-native\`: 0 entries (modified 2026-09-08). Empty.
- `operations.jsonl`: file, 36122 bytes, modified 2026-08-30. Operation log (name; contents not read).
- `operations.lock`: file, 1 byte, modified 2026-08-29. Lock file (from name).

## .recovery

- Kind: folder. Modified 2026-09-04. Entries: 4.
- `20260904-feedback-fixes-before\`: 3 entries (2026-09-04).
- `20260904-orchestration-smoke-before\`: 11 entries (2026-09-04).
- `agent-rocko-pre-repair-2026-08-27.tar.gz`: file, 2249482 bytes, modified 2026-08-27. Pre-repair archive (from name).
- `README.md`: file, 735 bytes, modified 2026-08-27. Not opened (folder recovery note; name only).

## .github

- Kind: folder. Modified 2026-08-27. One file in total:
  - `.github\workflows\linux-foundation.yml`: 1068 bytes, modified 2026-08-27. A GitHub Actions workflow named for the Linux foundation (contents not read).

## releases

- Kind: folder. Modified 2026-11-15. Entries: 0. Empty.

## website

- Kind: folder. Modified 2026-10-31. The private static site for agentrocko.com (per its README).
- Subfolders (entry counts): `branding\` 2, `deploy\` 3, `design\` 2, `manual\` 17 (modified 2026-10-30), `site\` 6 (2026-10-30), `tests\` 4, `tools\` 2 (2026-10-30).
- Files: `.env` 132 bytes (NOT opened; secret), `AGENTS.md` 3594 bytes (2026-10-30), `README.md` 5088 bytes (2026-10-30), `rockoReal.png` 349015 bytes (2026-10-04), `SESSION_HANDOFF.md` 51478 bytes (2026-10-31), `WEBSITE-CONTENT-AUDIT.md` 12763 bytes (2026-10-26), `WEBSITE-SCREENSHOT-NOTES.md` 1746 bytes (2026-10-26).
- `README.md` first 40 lines say: an independent static product site for agentrocko.com, not the application itself. Only `site\` is the public web root. Hosting is a VPS with Caddy, HTTP Basic auth, a site root at `/var/www/agentrocko`. Local `.env` holds preview credentials and must not be published.

## shadow_auditor

- Kind: folder. Modified 2026-11-23. Entries (one level):
  - `.claude\` folder, 0 entries, 2026-11-22
  - `archive-2026-11-20-before-fresh-start\` folder, 56 entries, 2026-11-20
  - `audits\` folder, 3 entries, 2026-11-20
  - `side_coder\` folder, 1 entry, 2026-11-18
  - `AR-SHAKEOUT-BUGS.md` file, 59475 bytes, 2026-11-23 (bug file; not read)
  - `AR-SHAKEOUT-REFERENCE.md` file, 68866 bytes, 2026-11-23 (reference map; not read)
  - `README.txt` file, 275 bytes, 2026-11-23 (not read)
  - `REVIEW-2026-11-07-WHERE-WE-STAND.md` file, 77991 bytes, 2026-11-20 (working review file; not read)
  - `STATE-2026-11-20-AT-THE-STOP.md` file, 6110 bytes, 2026-11-20 (state note; not read)

## archive-2026-11-20-before-fresh-start

- Kind: folder. Modified 2026-11-20. Entries (one level): 4 folders and 9 files.
  - Folders: `2026-10-21_assistant_tasks_advanced_app_audit\` (177 entries, 2026-10-26), `appendices\` (14, 2026-09-14), `side_auditor\` (45, 2026-10-19), `skills_report\` (1, 2026-09-11).
  - Files: `CURRENT-ACCEPTANCE-PLAN.md` 15076 bytes (2026-10-18); `CURRENT-USER-DIRECTIVES.md` 72025 bytes (2026-10-19); `DIRECTORY-GUIDE.md` 3910 bytes (2026-10-18); `finished.py` 26 bytes (2026-10-28); `FOUR-DISTRO-STATUS.md` 19118 bytes (2026-10-18); `HARNESS-MASTER-OVERVIEW.md` 55534 bytes (2026-10-18); `MOVED.txt` 1890 bytes (2026-11-20); `START-HERE-FULL-BUILD.md` 342843 bytes (2026-10-18); `TQ-BASELINE-AND-AR-ACCEPTANCE.md` 11685 bytes (2026-10-18).
- `MOVED.txt` content (full): moved 2026-11-20 by the shadow auditor on the user's word, renames only, nothing deleted. Lists the old-to-new paths: the nine files above, plus `side_auditor`, `skills_report`, `2026-10-21_assistant_tasks_advanced_app_audit`, and `appendices` moved from `E:\AgentRocko\` into this folder. Says it LEFT IN PLACE at the top level: `01-TQ_Server.md` to `05-SHARED-DEPENDENCIES-AND-MERGE.md` (two config files name them as paths), `README.md`, `AGENTS.md`, and every folder and file the app, its tests, its packaging or the guardian uses.

## Observations for the orchestrator (not judgments)

- The four `0N-*.md` index files and the root `README.md` link to `appendices/`, `DIRECTORY-GUIDE.md`, `HARNESS-MASTER-OVERVIEW.md` and `CURRENT-USER-DIRECTIVES.md`, which MOVED.txt says are now in the archive folder. Links from the root files to those paths are therefore broken unless read through the archive.
- Git status at session start showed `D` (deleted) for many `appendices/` and root `.md` files, consistent with the archive move.
- `docs\.deepseek_env` and root `free-ai-keys.env` and `website\.env` are secret-named files; their contents were not read.
