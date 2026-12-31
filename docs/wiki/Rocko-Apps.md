# Rocko Apps (Plug-and-Play Ecosystem)

Rocko Apps keeps **Core Agent Rocko lean** while letting you build, install, wrap, run, share, and cleanly remove specialized tools (DAWs, dashboards, editors, wrappers around external GitHub repos) as self-contained apps under `<AR_STATE_ROOT>/apps/<app-id>/`.

Every Rocko App is:
- **Self-contained & 1-click removable:** code, private SQLite database (`data/app.sqlite3`), and any app-only `.venv` live strictly inside `apps/<app-id>/`. Removing an app deletes its folder atomically and leaves Core Rocko, shared optional components, and sibling apps untouched.
- **Dual-controlled (Human + Agent):** renders inside a sandboxed **Canvas** iframe you can click manually AND exposes typed tools that Master Rocko, sub-orchestrators, sub-sub-orchestrators, and workers can drive through the exact same `apps.actions` handler with verified actor labels (`You` vs `Rocko`) and monotonic `state_revision` conflict protection (`409 apps.revision_conflict`).
- **GitHub-native:** discover community apps tagged `agent-rocko-app`, paste any HTTPS GitHub URL for a pre-flight preview before any code runs, wrap external open-source repos, or publish your own app straight out of Rocko with automatic secret scanning and clean commit attribution (zero `Co-Authored-By:` trailers).

Flagship starter app: **[`aivrar/rocko-app-manager`](https://github.com/aivrar/rocko-app-manager)** (MIT, tagged `agent-rocko-app`, also bundled locally so it is ready on first launch).

---

## Official Rocko Apps Catalog (22 MIT Apps · `317` Typed Tools)

Browse the visual showcase at [**agentrocko.com/projects/#rocko-apps**](https://agentrocko.com/projects/#rocko-apps) or install any app directly from **Apps → Discover** inside Agent Rocko. All **22/22 Official Rocko Apps** have interlinked GitHub Wikis with Getting Started walkthroughs and complete Tool References.

> **Zero-Bloat Portable Architecture & Live `22/22` Canvas QA:** `19/22` official apps (`1` Tier 0 Canvas hub + `18` Tier 2 Zero-Dep pure-stdlib Python `3.14.7` backends with `requirements: []`) ship with **zero external npm/pip/CDN downloads**, private WAL SQLite persistence under `apps/<app-id>/data/app.sqlite3`, strict CSP `rocko-app-bridge` v1 sandboxing, and atomic 1-click removal leaving Core Rocko untouched (while heavy external runtimes like `ostris/ai-toolkit`, `MuseTalk`, `CadQuery`, `Godot 4`, or `TRELLIS.2` remain strictly opt-in). All **`22/22` apps (`317` typed tools)** are verified live inside Agent Rocko's sandboxed Canvas via Playwright with **`0` console errors**, **`0` page errors**, **`0` bad requests**, and **`0 px` horizontal overflow**.

### Creative & Media (`8` apps · `130` tools)

| App | Version | Tools | Tier | What it does | Links |
|---|---|---|---|---|---|
| **Rocko Image Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Local AI image workbench, prompt recipe book, `FLUX.2`/ComfyUI batch planner, WCAG palette extractor, frame light-table comparison, and standalone HTML contact sheets | [Repo](https://github.com/aivrar/rocko-image-studio) · [Wiki](https://github.com/aivrar/rocko-image-studio/wiki) · [Release](https://github.com/aivrar/rocko-image-studio/releases/latest) |
| **Rocko Video Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Multi-track video editor, storyboard pacing audit, SRT/VTT subtitle studio, audio mix planner, and Agent Rocko VME + FFmpeg recipe compiler | [Repo](https://github.com/aivrar/rocko-video-studio) · [Wiki](https://github.com/aivrar/rocko-video-studio/wiki) · [Release](https://github.com/aivrar/rocko-video-studio/releases/latest) |
| **Rocko DAW** | `v0.4.4` | `20` | Tier 2 · Zero-Dep Isolation | Hardware-style AI & MIDI multi-track DAW with chord progression generator, PCM WAV loudness/headroom meter (`audio_meter`), 1-click FluidSynth + `GeneralUser-GS.sf2` synthesis, Overtone 48 kHz mastering, ACE-Step 1.5 render bridge, piano roll, live stereo oscilloscope/FFT, and per-track FX rack | [Repo](https://github.com/aivrar/rocko-daw) · [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Release](https://github.com/aivrar/rocko-daw/releases/latest) |
| **Rocko 3D Studio** | `v0.4.5` | `19` | Tier 2 · Full Isolation | 3D Asset Factory — WebGL2 Cook-Torrance PBR viewport, `mesh_budget_analyze` (STL/OBJ/GLTF/GLB LOD & engine budget analyzer), 1-click shared `ashen_core` offscreen 3D rendering, RaySynapse WebGPU viewer, opt-in isolated installers for `TRELLIS.2`, `TripoSR`, `UniRig`, `Hunyuan3D-2`, `HY-Motion-1.0`, and `nerfstudio`, plus procedural multi-PBR meshes | [Repo](https://github.com/aivrar/rocko-3d-studio) · [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Release](https://github.com/aivrar/rocko-3d-studio/releases/latest) |
| **Rocko Game Studio** | `v0.3.6` | `18` | Tier 2 · Zero-Dep Isolation | Co-driven 2D & 3D playable game workbench — `build_audit` 6-pillar HTML5/Canvas ship-readiness auditor, 1-click opt-in JS engine packs (`three`, `playcanvas`, `phaser`, `@dimforge/rapier3d-compat`, `@gelatin/engine`, `@rigby2d/pixi-js`), Godot 4 (`4.8-stable` SHA-512 verified), shared Raea GPU MP4 render, and portable HTML5 export | [Repo](https://github.com/aivrar/rocko-game-studio) · [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Release](https://github.com/aivrar/rocko-game-studio/releases/latest) |
| **Rocko CAD Studio** | `v0.3.5` | `16` | Tier 2 · Zero-Dep Isolation | Code-first parametric mechanical CAD & 3D printing workbench in mm — `bom_estimate` (7-material weight/cost, 4-layer print time, M2–M8 tolerance tables), anodized CNC 3D viewport with ASME dimensions, watertight manifold assemblies, 1-click CadQuery/OpenSCAD/FreeCAD installers, and binary STL/OBJ export | [Repo](https://github.com/aivrar/rocko-cad-studio) · [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Release](https://github.com/aivrar/rocko-cad-studio/releases/latest) |
| **Rocko Motion Studio** | `v0.3.7` | `16` | Tier 2 · Zero-Dep Isolation | Code-first 60 FPS motion graphics, explainers & launch video workbench — `pacing_audit` (WPM, static holds, transition overflow, SRT/beat sync drift) with 1-click timing fixes, opt-in renderers (`raea`, `ashen_core`, `openmontage`, `bloodshot`), beat-synced timeline, Brand Kits, standalone HTML export, and VME handoff | [Repo](https://github.com/aivrar/rocko-motion-studio) · [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Release](https://github.com/aivrar/rocko-motion-studio/releases/latest) |
| **Rocko Talking Studio** | `v0.3.4` | `13` | Tier 2 · Zero-Dep Isolation | Audio-driven lip-sync & portrait expression studio — `audio_inspect` (8/16/24/32-bit PCM WAV silence/RMS/clipping check), `batch_plan` multi-shot script queue, 1-click isolated `MuseTalk` & `LivePortrait` runtime installers, TTS integration, and VME handoff | [Repo](https://github.com/aivrar/rocko-talking-studio) · [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Release](https://github.com/aivrar/rocko-talking-studio/releases/latest) |

### Knowledge & Docs (`3` apps · `42` tools)

| App | Version | Tools | Tier | What it does | Links |
|---|---|---|---|---|---|
| **Rocko Deck Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Editorial slide deck & pitch authoring studio with Swiss typography, deterministic SVG chart embedding, readability auditing, speaker notes, and standalone HTML5 presenter export | [Repo](https://github.com/aivrar/rocko-deck-studio) · [Wiki](https://github.com/aivrar/rocko-deck-studio/wiki) · [Release](https://github.com/aivrar/rocko-deck-studio/releases/latest) |
| **Rocko Web Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Visual static site, section library, design-token, SEO & WCAG 2.2 accessibility workbench with zero-dependency multi-page HTML/CSS/sitemap export | [Repo](https://github.com/aivrar/rocko-web-studio) · [Wiki](https://github.com/aivrar/rocko-web-studio/wiki) · [Release](https://github.com/aivrar/rocko-web-studio/releases/latest) |
| **Rocko Board Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Infinite architecture whiteboard, flowchart & mindmap studio with layered auto-layout, bidirectional Mermaid import/export, graph auditing, and standalone SVG export | [Repo](https://github.com/aivrar/rocko-board-studio) · [Wiki](https://github.com/aivrar/rocko-board-studio/wiki) · [Release](https://github.com/aivrar/rocko-board-studio/releases/latest) |

### Data & Research (`2` apps · `28` tools)

| App | Version | Tools | Tier | What it does | Links |
|---|---|---|---|---|---|
| **Rocko Research Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Local knowledge vault, SQLite FTS5 note graph, evidence-backed claim tracker, contradiction auditor, comparison matrix builder, BibTeX generator, and research dossier exporter | [Repo](https://github.com/aivrar/rocko-research-studio) · [Wiki](https://github.com/aivrar/rocko-research-studio/wiki) · [Release](https://github.com/aivrar/rocko-research-studio/releases/latest) |
| **Rocko Data Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Profile local CSV and JSON datasets in SQLite, run safe read-only SQL queries, detect anomalies, and render pure SVG charts | [Repo](https://github.com/aivrar/rocko-data-studio) · [Wiki](https://github.com/aivrar/rocko-data-studio/wiki) · [Release](https://github.com/aivrar/rocko-data-studio/releases/latest) |

### Dev & Ops (`6` apps · `76` tools)

| App | Version | Tools | Tier | What it does | Links |
|---|---|---|---|---|---|
| **Rocko App Manager** | `v1.3.1` | `3` | Tier 0 · Canvas | Official bundled Tier 0 starter hub, 22-App MIT Ecosystem Catalog with category filter & `rocko-ops-efficiency-skills` card, pin/bookmark manager, GitHub repo wrapper queue, and visual `rocko-app.json` App Builder | [Repo](https://github.com/aivrar/rocko-app-manager) · [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Release](https://github.com/aivrar/rocko-app-manager/releases/latest) |
| **Rocko Code IDE** | `v0.1.6` | `16` | Tier 2 · Zero-Dep Isolation | VS Code-inspired co-driven codebase workbench for humans and orchestrators/workers — live unified & split diffs, `symbol_outline`, read-only `refactor_preview`, SHA-256 locking, local Git, diagnostics, allow-listed runner, and Stage 2 MIT OpenVSCode Server status | [Repo](https://github.com/aivrar/rocko-code-ide) · [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Release](https://github.com/aivrar/rocko-code-ide/releases/latest) |
| **Rocko Flow Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | DAG workflow, pipeline & runbook automation studio with topological validation, deterministic dry-run simulator, and Agent Rocko workflow compiler | [Repo](https://github.com/aivrar/rocko-flow-studio) · [Wiki](https://github.com/aivrar/rocko-flow-studio/wiki) · [Release](https://github.com/aivrar/rocko-flow-studio/releases/latest) |
| **Rocko Command Center** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Keyboard-first daily operations HQ: projects, Kanban boards, sprints, OKRs, focus timeboxes, dependency audits, and standup digests | [Repo](https://github.com/aivrar/rocko-command-center) · [Wiki](https://github.com/aivrar/rocko-command-center/wiki) · [Release](https://github.com/aivrar/rocko-command-center/releases/latest) |
| **Rocko API Studio** | `v0.1.1` | `14` | Tier 2 · Zero-Dep Isolation | Local API client, OpenAPI 3.x contract inspector, breaking-change differ, assertion test runner, and `curl` converter with SSRF guardrails and secret-safe environments | [Repo](https://github.com/aivrar/rocko-api-studio) · [Wiki](https://github.com/aivrar/rocko-api-studio/wiki) · [Release](https://github.com/aivrar/rocko-api-studio/releases/latest) |
| **Rocko Torrent** | `v0.1.7` | `15` | Tier 2 · Full Isolation | BitTorrent & open-weight AI model downloader — multi-source catalog search, magnet/`.torrent` support, optional seeding, `bundle_verify` (multi-shard GGUF/safetensors completeness, header integrity, SHA-256 & off-`C:` guardrails), and post-download static GGUF safety scanning | [Repo](https://github.com/aivrar/rocko-torrent) · [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Release](https://github.com/aivrar/rocko-torrent/releases/latest) |

### AI & Training (`3` apps · `41` tools)

| App | Version | Tools | Tier | What it does | Links |
|---|---|---|---|---|---|
| **Rocko Train Studio** | `v0.2.6` | `17` | Tier 2 · Overlay | Full-spectrum local model & adapter trainer (`dataset_split_audit` leakage/token percentiles/GPU batch advisor, `run_compare` side-by-side diff, live GPU-proven LLM LoRA plus catalog recipes for VLM, `FLUX.2`, `Wan 2.2`, `LTX-Video`, `Kokoro-82M`, `ACE-Step 1.5`, `Whisper`, embeddings, and `AnyFlow`) with static GGUF safety checks & GGUF LoRA export | [Repo](https://github.com/aivrar/rocko-train-studio) · [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Release](https://github.com/aivrar/rocko-train-studio/releases/latest) |
| **Rocko LoRA Studio** | `v0.3.1` | `13` | Tier 2 · Zero-Dep Isolation | Dataset curation, `dataset_audit` (binary image headers, aspect buckets, caption/trigger audit, SHA-256 duplicate scan, GPU VRAM matrix), and LoRA trainer (`FLUX.2`, `Wan 2.2`, `Qwen-Image`, `LTX-Video`, `HunyuanVideo`, `Z-Image Turbo`, `Flux`, `Wan 2.1`, `SDXL`) with 1-click isolated `ostris/ai-toolkit` installer | [Repo](https://github.com/aivrar/rocko-lora-studio) · [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Release](https://github.com/aivrar/rocko-lora-studio/releases/latest) |
| **Rocko Model Arena** | `v0.2.1` | `11` | Tier 2 · Zero-Dep Isolation | Blind side-by-side AI evaluation lab with shuffled response cards, rubric voting, deterministic Elo + 95% Wilson CI leaderboards, `head_to_head` matrix, `batch_import`, keyboard shortcuts (`1`/`2`/`T`), latency/tok/s tracking, and Markdown/JSON scorecard exports | [Repo](https://github.com/aivrar/rocko-model-arena) · [Wiki](https://github.com/aivrar/rocko-model-arena/wiki) · [Release](https://github.com/aivrar/rocko-model-arena/releases/latest) |

---

## How the 3-tier runtime works (zero nesting, zero gigabyte duplication)

"3-tier" does **not** mean nested virtual environments — each app simply picks the lightest of 3 levels (at most **zero or one** `.venv`):

| Tier | `.venv` created? | How it runs | Best for |
|---|---|---|---|
| **Tier 0** | **None (`0` bytes)** | Pure Canvas HTML/JS + host-managed isolated SQLite (`state.get` / `state.put` / `state.delete`). | Instant lightweight apps like `Rocko App Manager`, note pads, trackers, WebAudio/WebGL canvases. |
| **Tier 1** | **None (`0` bytes)** | Reuses Python & heavy optional components Rocko already installed on `E:` (PyTorch/CUDA, audio, TTS, Omni, FFmpeg) via a host-generated, data-only `.rocko/shared.pth`. If a required component isn't installed yet, pre-flight prompts once to install it into Rocko's shared store so future apps reuse it too. | AI/audio/media apps built on Rocko's shared runtime without duplicating multi-GB weights or libraries. |
| **Tier 2** | **One isolated `.venv`** (`apps/<app-id>/.venv`) | Reuses matching packages from Rocko's shared store and installs **only** the extra pinned packages Rocko doesn't provide — or sets `isolate_from_shared: true` for a 100% separate `.venv` when wrapping an external repo with conflicting package versions. Supports **per-app Python versions** (`3.11.x` / `3.12.x` / `3.14.x` managed under `<state_root>/apps/.runtimes/python` on `E:`), optional `allow_source_builds: true`, **long-running concurrent background jobs** (`start_job` / `jobs` / `cancel_job` with streaming progress), and **GPU reservation leases** (`gpu.use` + `resources: {gpu, min_vram_mb, max_timeout_seconds}`). | Apps needing extra PyPI packages, older Python/PyTorch versions, GPU training/inference, or isolated wrappers around external GitHub repos. |

---

## Using Rocko Apps in the UI

Open **Apps** in the left sidebar (under **Create**). It works across all Adaptive Dashboard levels (`Auto`, `Focus`, `Standard`, and `Full`).

### 1. Installed Apps (`#/apps/installed`)
- View installed apps, runtime tier badge (`Tier 0 · Canvas`, `Tier 1 · Shared`, `Tier 2 · Overlay` / `Full Isolation`), version, and readiness status.
- Click **Open in Canvas** to launch the app in an opaque-origin sandboxed iframe (`sandbox="allow-scripts allow-forms allow-downloads"`, never `allow-same-origin`).
- Click **Publish** to jump straight to secret-scanned GitHub publishing.
- Click **Remove** to open the confirmation dialog showing the app's data size (`data/app.sqlite3`) and delete `apps/<app-id>/` cleanly without touching shared Rocko components.

### 2. Discover, Install & Wrap (`#/apps/discover`)
- **Community search:** Search GitHub repositories tagged `topic:agent-rocko-app` (uses your connected GitHub account when signed in, with unauthenticated public search fallback).
- **Paste GitHub URL:** Paste `https://github.com/<owner>/<repo>` (or `.../tree/<ref>`) and click **Check app**.
- **Mandatory Pre-Flight Preview:** Before any app code or `pip` command runs, Rocko resolves the exact 40-character commit SHA, validates `rocko-app.json` and archive safety (rejecting symlinks, hardlinks, path traversal, and private folders), and shows you:
  - App ID, version, schema version, verified commit SHA, and download size
  - Runtime tier and declared permissions
  - Any missing Rocko optional components (with a 1-click **Install component** link to **Models → Install**)
- **Create New App or Wrap an External GitHub Repo:**
  - Leave the external repo URL blank to scaffold a new local starter app under `apps/<app-id>/`.
  - Provide an external GitHub URL to generate an isolated wrapper app (`source.kind: "wrapped"`, `upstream/UPSTREAM.json` recorded, optional `isolate_from_shared: true`).

### 3. Publish to GitHub (`#/apps/publish`)
1. Select an installed app, repository name, and visibility (`Public` or `Private`).
2. Click **Preview files & secret scan**: Rocko collects **only distributable files** (`rocko-app.json`, `ui/`, `src/`, `LICENSE`, `README.md` — automatically excluding `data/`, `.venv/`, and `.rocko/`) and scans them for leaked tokens/keys (blocking publication if any secret is found).
3. Click **Publish to GitHub**: creates/updates the repository under your connected GitHub account, uploads every distributable file with clean commit attribution (zero `Co-Authored-By:` trailers), and applies topic `agent-rocko-app`.

---

## Driving Rocko Apps from Chat / Sub-Orchestrators

Agents discover and drive installed apps through the unified application-service API (Discovery `145`, policy `2.170.0`, 49,152-byte structured `apps.actions` payloads):

- **Read (`application.apps.read` / `GET /api/v1/apps`):**
  - `{}` — lists installed and bundled apps.
  - `{"app_id": "rocko-app-manager"}` — returns manifest, permissions, missing components, tool schemas (`317/317` tools documented across `docs/SKILL.md`), launch URL, `state_revision`, active jobs, recent co-drive activity, and current state.
- **Actions (`application.apps.actions` / `POST /api/v1/apps/actions`):**
  - `invoke`: `{"action": "invoke", "app_id": "rocko-app-manager", "tool": "save_workspace_state", "arguments": {"workspace_note": "..."}, "expected_revision": 2}`
  - `start_job` / `cancel_job`: `{"action": "start_job", "app_id": "rocko-motion-studio", "tool": "render_execute", "arguments": {...}}` — durable background execution with GPU reservation leases and streaming progress.
  - `promote_artifact`: `{"action": "promote_artifact", "app_id": "rocko-daw", "relative_path": "data/renders/master.wav", "media_type": "audio/wav", "label": "Master WAV"}` — promotes verified files under `<app_dir>/data/` (`<= 512 MiB`, per-segment `lstat` symlink-checked) straight into Core's SHA-256 content-addressed artifact store (`ProductArtifactStore`) for immediate reuse in VME, Media Library, and Canvas.
  - `search_github`: `{"action": "search_github", "query": "rocko-app-manager", "topic": "agent-rocko-app"}`
  - `preflight` + `install`, `update`, `scaffold`, `wrap_github`, `publish_preview` + `publish`, `enable` / `disable`, `remove`.

---

## Live Proven Receipts (2026-12-23)

All steps below were executed end-to-end against a live Agent Rocko instance (`http://127.0.0.1:10190/`, commit `987290d0`):

1. **Publish preview & live publish out of Rocko:**
   - `publish_preview` on `rocko-app-manager` → `200`, `5` distributable files (`LICENSE`, `README.md`, `rocko-app.json`, `ui/app.js`, `ui/index.html`), `publish_blocked: false`.
   - `publish` → `200`, created **[`aivrar/rocko-app-manager`](https://github.com/aivrar/rocko-app-manager)** (`default_branch: main`, `commit_sha: 8cb6cc7929ba5acfa60695234227d8d182e31220`, `topics: ["agent-rocko-app"]`, `attribution_clean: true`).
2. **1-click local deletion:**
   - `remove` on `rocko-app-manager` → `200`, `deleted_data_bytes: 12288`, `deleted_total_bytes: 33345`, `shared_components_untouched: true`; confirmed `/var/lib/agent-rocko/apps/rocko-app-manager` removed and `GET /api/ui/v1/apps` returned `installed: []`.
3. **Live GitHub discovery (`topic:agent-rocko-app`):**
   - `search_github` (`query: "rocko-app-manager"`, `topic: "agent-rocko-app"`) → found `aivrar/rocko-app-manager` (`license: MIT`, `topics: ["agent-rocko-app"]`) on attempt 1.
4. **Pre-flight & reinstall straight from GitHub:**
   - `preflight` (`source_kind: "github"`, `repo_url: "https://github.com/aivrar/rocko-app-manager"`) → `200`, `plan_id: plan-203ac987fd2d4990`, verified `commit: 8cb6cc7929ba5acfa60695234227d8d182e31220`, `download_bytes: 6244`, `tier: 0`, `permissions: ["data.read", "data.write"]`.
   - `install` (`plan_id`) → `200`, `status: ready`, `revision: 1`.
5. **Canvas sandbox, isolated SQLite & conflict guard:**
   - `GET /apps/rocko-app-manager/` → `200` (`6,749` bytes, `X-Frame-Options: SAMEORIGIN`, app-scoped dynamic-origin CSP); main UI `/ui/apps-panel.js` kept strict `X-Frame-Options: DENY`.
   - `invoke` `save_workspace_state` → `200` (`rev 1 → 2`, `actor: You`), stale `expected_revision` returned `409 apps.revision_conflict`.
6. **Live Tier 2 Full-Isolation Co-Drive Apps & 11/11 Complete `docs/SKILL.md` Coverage (2026-12-26):**
   - All **11/11** installed official MIT apps verified `ready` live inside `RockoAppsHost` (`rocko-app-manager v1.2.1`, `rocko-daw v0.3.1`, `rocko-3d-studio v0.3.1`, `rocko-game-studio v0.2.1`, `rocko-cad-studio v0.2.1`, `rocko-motion-studio v0.2.2`, `rocko-code-ide v0.1.1`, `rocko-lora-studio v0.1.1`, `rocko-talking-studio v0.2.1`, `rocko-torrent v0.1.3`, `rocko-train-studio v0.2.1`), with **100% tool-complete agent `docs/SKILL.md` manuals** verified against every app's `rocko-app.json` tool schema.
   - Verified every new & upgraded app live across all tools (`14/14` Code IDE, `14/14` Game Studio, `11/11` CAD Studio, `12/12` Motion Studio), green GitHub Actions CI, and live Playwright Canvas screenshots with `0` console, page, or HTTP errors.
7. **Live Wave 4–5 Hardening & 12/12 Embedded Canvas Iframe Verification (2026-12-30):**
   - All **12/12** official MIT apps updated to Wave 4 releases (`rocko-app-manager v1.2.3`, `rocko-daw v0.4.2`, `rocko-3d-studio v0.4.3`, `rocko-game-studio v0.3.4`, `rocko-cad-studio v0.3.3`, `rocko-motion-studio v0.3.5`, `rocko-code-ide v0.1.4`, `rocko-lora-studio v0.2.3`, `rocko-model-arena v0.1.1`, `rocko-talking-studio v0.3.2`, `rocko-torrent v0.1.5`, `rocko-train-studio v0.2.4`) and crawled live via Playwright across all **11/11** first-party routes and all **12/12** embedded Canvas iframes with `0` console errors, `0` page errors, `0` HTTP 4xx/5xx responses, and `0` broken images.
8. **Live Wave 9 22-App Expansion, Atomic `start_job` Concurrency Fix & `22/22` Canvas Playwright QA (2026-12-31, commit `e3d997e6`):**
   - Expanded the official catalog to **22/22 MIT Rocko Apps (`317` typed tools)**: **10 brand-new zero-bloat Super-Apps** (`v0.1.0`, `140` tools, `731` passing tests, `10/10` local RTX 3090 `FLUX.2 Klein 4B` `1280×640` hero banners) plus **12 upgraded existing apps** (`177` tools, `560+` tests + `600+` subtests; `1,300+` total passing app tests across all 22 repos).
   - Fixed the core `RockoAppsHost.start_job` TOCTOU `MAX_CONCURRENT_APP_JOBS=8` concurrency race and hardened `invoke` pipe cleanup (`e3d997e6`, `20/20` core host tests) while syncing bundled `rocko-app-manager v1.3.0`.
   - Verified **`22/22`** installed live on `http://127.0.0.1:10190/` (`0` secret findings, `22/22` valid manifests `< 65,536 B`, `22/22` tool-complete `docs/SKILL.md`), **`22/22`** live host-bridge tool invokes (`17.6–794.9 ms`), and **`22/22`** live sandboxed Canvas Playwright QA (`0` console errors, `0` page errors, `0` bad requests, `0 px` horizontal overflow).

### Not yet proven on live hardware

- End-to-end Tier 1/Tier 2 live `pip` wheel install of a third-party Python package inside a real GitHub-installed app (covered by automated foundation tests in `tests/foundation/test_rocko_apps_v1.py`, not yet exercised against live PyPI).

See [ROCKO-APPS-V1.md](https://github.com/aivrar/AgentRocko/blob/main/docs/ROCKO-APPS-V1.md) for the full manifest schema and security specification.
