# Rocko Apps (Plug-and-Play Ecosystem)

Rocko Apps keeps **Core Agent Rocko lean** while letting you build, install, wrap, run, share, and cleanly remove specialized tools (DAWs, dashboards, editors, wrappers around external GitHub repos) as self-contained apps under `<AR_STATE_ROOT>/apps/<app-id>/`.

Every Rocko App is:
- **Self-contained & 1-click removable:** code, private SQLite database (`data/app.sqlite3`), and any app-only `.venv` live strictly inside `apps/<app-id>/`. Removing an app deletes its folder atomically and leaves Core Rocko, shared optional components, and sibling apps untouched.
- **Dual-controlled (Human + Agent):** renders inside a sandboxed **Canvas** iframe you can click manually AND exposes typed tools that Master Rocko, sub-orchestrators, sub-sub-orchestrators, and workers can drive through the exact same `apps.actions` handler with verified actor labels (`You` vs `Rocko`) and monotonic `state_revision` conflict protection (`409 apps.revision_conflict`).
- **GitHub-native:** discover community apps tagged `agent-rocko-app`, paste any HTTPS GitHub URL for a pre-flight preview before any code runs, wrap external open-source repos, or publish your own app straight out of Rocko with automatic secret scanning and clean commit attribution (zero `Co-Authored-By:` trailers).

Flagship starter app: **[`aivrar/rocko-app-manager`](https://github.com/aivrar/rocko-app-manager)** (MIT, tagged `agent-rocko-app`, also bundled locally so it is ready on first launch).

---

## Official Rocko Apps Catalog (12 MIT Apps)

Browse the visual showcase at [**agentrocko.com/projects/#rocko-apps**](https://agentrocko.com/projects/#rocko-apps) or install any app directly from **Apps → Discover** inside Agent Rocko:

| App | Version | Tier | What it does | Links |
|---|---|---|---|---|
| **Rocko App Manager** | `v1.2.3` | Tier 0 · Canvas | Official starter hub & visual App Builder — pin apps, wrap GitHub repos, and author `rocko-app.json` blueprints | [Repo](https://github.com/aivrar/rocko-app-manager) · [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Release](https://github.com/aivrar/rocko-app-manager/releases/latest) |
| **Rocko DAW** | `v0.4.2` | Tier 2 · Full Isolation | Pro hardware-style AI & MIDI multi-track workstation with 1-click FluidSynth + `GeneralUser-GS.sf2` WAV synthesis, Overtone 48 kHz mastering (auto-reusing Core's pack), ACE-Step 1.5 render bridge, tactile piano roll, live stereo oscilloscope & FFT, and per-track FX rack | [Repo](https://github.com/aivrar/rocko-daw) · [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Release](https://github.com/aivrar/rocko-daw/releases/latest) |
| **Rocko 3D Studio** | `v0.4.3` | Tier 2 · Full Isolation | 3D Asset Factory — WebGL2 Cook-Torrance PBR viewport, 1-click shared `ashen_core` offscreen 3D rendering (`ashen_render_execute`), opt-in isolated installers for `TRELLIS.2`, `TripoSR`, `UniRig`, `Hunyuan3D-2`, `HY-Motion-1.0`, and `nerfstudio`, plus procedural multi-PBR meshes (incl. 7,588-tri *Valkyrie MK-IV Recon Drone*) | [Repo](https://github.com/aivrar/rocko-3d-studio) · [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Release](https://github.com/aivrar/rocko-3d-studio/releases/latest) |
| **Rocko Game Studio** | `v0.3.4` | Tier 2 · Full Isolation | Co-driven 2D & 3D playable game workbench — 1-click opt-in installs for JS engine packs (`three`, `playcanvas`, `phaser`, `@dimforge/rapier3d-compat`, `@gelatin/engine`, `@rigby2d/pixi-js` — zero `npm` required via SRI SHA-512 tarballs), Godot 4 (`4.8-stable` SHA-512 verified + headless verification), and shared Raea (`v0.2.0` live TSX GPU MP4 render), plus portable HTML5 export | [Repo](https://github.com/aivrar/rocko-game-studio) · [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Release](https://github.com/aivrar/rocko-game-studio/releases/latest) |
| **Rocko CAD Studio** | `v0.3.3` | Tier 2 · Full Isolation | Code-first parametric mechanical CAD & 3D printing workbench in millimeters — anodized CNC 3D viewport with ASME dimensions, watertight manifold assemblies (incl. `planetary_flange`), 1-click CadQuery `2.8.0` (`cadquery_execute`), OpenSCAD `2021.01` AppImage (`openscad_render`), and FreeCAD installers, plus binary STL/OBJ export | [Repo](https://github.com/aivrar/rocko-cad-studio) · [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Release](https://github.com/aivrar/rocko-cad-studio/releases/latest) |
| **Rocko Motion Studio** | `v0.3.5` | Tier 2 · Full Isolation | Code-first 60 FPS motion graphics, explainers & launch video workbench — 1-click opt-in external renderers & live `render_execute` for shared `raea` (`v0.2.0`) and `ashen_core`, `openmontage`, and `bloodshot` (with private LGPL FFmpeg 8.1 libs), beat-synced timeline, Brand Kits, standalone HTML export, and VME handoff | [Repo](https://github.com/aivrar/rocko-motion-studio) · [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Release](https://github.com/aivrar/rocko-motion-studio/releases/latest) |
| **Rocko Code IDE** | `v0.1.4` | Tier 2 · Full Isolation | VS Code-inspired co-driven codebase workbench for humans and orchestrators/workers — live unified & split diffs, SHA-256 locking, local Git, diagnostics, allow-listed runner, and Stage 2 MIT OpenVSCode Server status | [Repo](https://github.com/aivrar/rocko-code-ide) · [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Release](https://github.com/aivrar/rocko-code-ide/releases/latest) |
| **Rocko LoRA Studio** | `v0.2.3` | Tier 2 · Full Isolation | Dataset curation and LoRA trainer (`FLUX.2`, `Wan 2.2`, `Qwen-Image`, `LTX-Video`, `HunyuanVideo`, `Z-Image Turbo`, `Flux`, `Wan 2.1`, `SDXL`) with 1-click isolated `ostris/ai-toolkit` installer & removal | [Repo](https://github.com/aivrar/rocko-lora-studio) · [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Release](https://github.com/aivrar/rocko-lora-studio/releases/latest) |
| **Rocko Model Arena** | `v0.1.1` | Tier 2 · Zero-Dep Isolation | Blind side-by-side AI evaluation lab with shuffled response cards, unique-word diff highlights, deterministic local Elo leaderboard (base 1500, K=32), latency & tok/s tracking, and 1-click Markdown/JSON scorecard exports — pure stdlib Python 3.14.7 & SQLite (`requirements: []`) | [Repo](https://github.com/aivrar/rocko-model-arena) · [Wiki](https://github.com/aivrar/rocko-model-arena/wiki) · [Release](https://github.com/aivrar/rocko-model-arena/releases/latest) |
| **Rocko Talking Studio** | `v0.3.2` | Tier 2 · Full Isolation | Audio-driven lip-sync & portrait expression studio with 1-click isolated `MuseTalk` & `LivePortrait` runtime installers, TTS integration, and VME handoff | [Repo](https://github.com/aivrar/rocko-talking-studio) · [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Release](https://github.com/aivrar/rocko-talking-studio/releases/latest) |
| **Rocko Torrent** | `v0.1.5` | Tier 2 · Full Isolation | BitTorrent & open-weight AI model downloader with multi-source search (PirateFace, NostrFace, AcademicTorrents, Internet Archive, Torznab), magnet/`.torrent` support, optional seeding, SHA-256 verification, and post-download static GGUF safety scanning | [Repo](https://github.com/aivrar/rocko-torrent) · [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Release](https://github.com/aivrar/rocko-torrent/releases/latest) |
| **Rocko Train Studio** | `v0.2.4` | Tier 2 · Overlay | Full-spectrum local model & adapter trainer (live GPU-proven LLM LoRA plus starter catalog recipes for VLM, `FLUX.2`, `Wan 2.2`, `LTX-Video`, `Kokoro-82M`, `ACE-Step 1.5`, `Whisper`, embeddings, and `AnyFlow` distillation) with pre-training static GGUF safety checks & GGUF LoRA export | [Repo](https://github.com/aivrar/rocko-train-studio) · [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Release](https://github.com/aivrar/rocko-train-studio/releases/latest) |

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
  - `{"app_id": "rocko-app-manager"}` — returns manifest, permissions, missing components, tool schemas (`161/161` tools documented across `docs/SKILL.md`), launch URL, `state_revision`, active jobs, recent co-drive activity, and current state.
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

### Not yet proven on live hardware

- End-to-end Tier 1/Tier 2 live `pip` wheel install of a third-party Python package inside a real GitHub-installed app (covered by automated foundation tests in `tests/foundation/test_rocko_apps_v1.py`, not yet exercised against live PyPI).

See [ROCKO-APPS-V1.md](https://github.com/aivrar/AgentRocko/blob/main/docs/ROCKO-APPS-V1.md) for the full manifest schema and security specification.
