<div align="center">
  <a href="https://agentrocko.com/">
    <img src="docs/assets/hero.png" alt="Rocko App Manager — Official Agent Rocko App" width="100%" />
  </a>

  <h1>Rocko App Manager</h1>

  <p><strong>Official Tier 0 22-App MIT Ecosystem Hub, workspace dock, and visual App Builder for Agent Rocko (Rocko Apps v1.5).</strong></p>

  <p>
    <a href="https://github.com/aivrar/rocko-app-manager/releases/latest"><img src="https://img.shields.io/github/v/release/aivrar/rocko-app-manager?style=flat-square&color=3159ff" alt="Latest Release" /></a>
    <a href="https://github.com/aivrar/AgentRocko"><img src="https://img.shields.io/badge/Agent%20Rocko-App%20v1.5-3159ff?style=flat-square" alt="Agent Rocko App" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square" alt="MIT License" /></a>
    <a href="https://github.com/aivrar/rocko-app-manager/wiki"><img src="https://img.shields.io/badge/docs-Wiki-0ea5e9?style=flat-square" alt="App Wiki" /></a>
  </p>

  <p>
    <a href="https://github.com/aivrar/AgentRocko"><strong>Agent Rocko Hub</strong></a> ·
    <a href="https://agentrocko.com/"><strong>Website</strong></a> ·
    <a href="https://agentrocko.com/manual/"><strong>User Manual</strong></a> ·
    <a href="https://github.com/aivrar/rocko-app-manager/wiki"><strong>App Wiki</strong></a> ·
    <a href="https://github.com/aivrar/rocko-app-manager/releases"><strong>Releases (<code>v1.3.0</code>)</strong></a> ·
    <a href="https://agentrocko.com/projects/#rocko-apps"><strong>All 22 Rocko Apps</strong></a>
  </p>
</div>

---

## What's New in `v1.3.0` (22-App Official MIT Ecosystem Hub)

- **Official 22-App MIT Ecosystem Catalog:** Browse all 22 official `aivrar/rocko-*` apps across 5 categories (`Creative & Media`, `Knowledge & Docs`, `Data & Research`, `Dev & Ops`, `AI & Training`) with instant search, category filter pills, 1-click **Copy Install Prompt for Rocko**, **Bookmark Repo**, and **Pin** actions.
- **Official Skills Pack Reference:** Built-in reference card for [`aivrar/rocko-ops-efficiency-skills`](https://github.com/aivrar/rocko-ops-efficiency-skills) (6 MIT operational efficiency skills for Agent Rocko `v0.1.70+`) with 1-click import prompt & repo bookmarking.
- **Zero-Bloat Tier 0 + Strict CSP & Automated Verification:** Stays strictly Tier 0 (`uses_rocko_components: []`, `isolate_from_shared: false`, zero venv), ships external `ui/styles.css` with strict CSP (zero inline JS/styles), and includes both Python (`tests/test_app_manager.py`) and Node (`tests/app.test.mjs`) automated test suites.

## What It Does

[**Agent Rocko**](https://github.com/aivrar/AgentRocko) keeps its core fast and lean by running optional creative studios and utilities as isolated **Rocko Apps** inside its Canvas UI. **Rocko App Manager** (`v1.3.0`) is the official hub for discovering, organizing, and building them:

- **22-App Ecosystem Directory:** Search and filter all 22 official MIT Rocko Apps and hand install prompts directly to Master Rocko.
- **Visual App Builder:** Pick a starting recipe (*Blank Canvas + SQLite*, *Creative Tool*, *Wrap GitHub Repo*, or *Custom Python App*), configure GPU/VRAM/timeout and per-app Python runtime requirements, and generate a validated `rocko-app.json` blueprint without hand-editing JSON.
- **Pin & Organize Workspace Apps:** Keep a shared shortlist of active apps visible to both humans and agents.
- **Queue GitHub Repos to Wrap:** Drop any GitHub repository URL into your workspace queue so Rocko can scaffold, test, and publish a clean isolated wrapper app.

## Install in Agent Rocko

1. Download or launch [**Agent Rocko**](https://github.com/aivrar/AgentRocko/releases/latest) ([agentrocko.com](https://agentrocko.com/)).
2. Open **Apps → Installed** (bundled by default) or **Apps → Discover** and search `rocko-app-manager` (`topic:agent-rocko-app`).
3. Click **Open in Canvas** to browse the 22-App Ecosystem, manage pinned apps, or design a new app blueprint with Rocko.

## Agent Tools Exposed (`3` Tools · Tier 0)

`get_workspace_state` (`state.get`), `save_workspace_state` (`state.put`), `reset_workspace_state` (`state.delete`) — all guarded by closed JSON schemas and optimistic revision checks (`expected_revision`). See [`docs/SKILL.md`](docs/SKILL.md) for the complete Tool Side-Effect Matrix and wire signatures.

---

## Part of the Agent Rocko Ecosystem

This app is built for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) — an open-source, MIT-licensed local-first multi-agent AI desktop workspace for Windows and Linux. Install any official app directly from **Apps → Discover** (`topic:agent-rocko-app`) or any official skill pack from **Work → Role Packs** (`topic:agent-rocko-skill`).

### Official MIT Rocko Apps (22 Apps)

| Project | Category | Version | What It Does | Links |
| --- | --- | --- | --- | --- |
| [**Agent Rocko**](https://github.com/aivrar/AgentRocko) | **Core Hub** | `v0.1.70+` | Local-first multi-agent AI desktop workspace (Windows & Linux), Canvas apps, Role/Skill Packs & GPU creative studios | [Website](https://agentrocko.com/) · [Wiki](https://github.com/aivrar/AgentRocko/wiki) |
| **Rocko App Manager** *(this app)* | Dev & Ops | `v1.3.0` | Tier 0 starter hub, 22-App MIT Ecosystem Catalog & visual `rocko-app.json` App Builder | [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Releases](https://github.com/aivrar/rocko-app-manager/releases) |
| [**Rocko Code IDE**](https://github.com/aivrar/rocko-code-ide) | Dev & Ops | `v0.1.4` | VS Code-inspired co-driven codebase workbench — live diffs, SHA-256 locking, local Git, diagnostics & Stage 2 OpenVSCode | [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Releases](https://github.com/aivrar/rocko-code-ide/releases) |
| [**Rocko DAW**](https://github.com/aivrar/rocko-daw) | Creative & Media | `v0.4.2` | AI-native multi-track DAW — Web Audio synths, piano roll, track FX, FluidSynth, Overtone 48 kHz mastering & ACE-Step 1.5 | [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Releases](https://github.com/aivrar/rocko-daw/releases) |
| [**Rocko 3D Studio**](https://github.com/aivrar/rocko-3d-studio) | Creative & Media | `v0.4.3` | 3D Asset Factory — PBR viewport, Ashen Engine, RaySynapse WebGPU, `TRELLIS.2`, `TripoSR`, `UniRig`, `Hunyuan3D-2` & `NeRFStudio` | [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Releases](https://github.com/aivrar/rocko-3d-studio/releases) |
| [**Rocko CAD Studio**](https://github.com/aivrar/rocko-cad-studio) | Creative & Media | `v0.3.3` | Parametric mechanical CAD & 3D printing workbench in mm — printability checks, OpenSCAD, CadQuery, FreeCAD & STL/OBJ | [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Releases](https://github.com/aivrar/rocko-cad-studio/releases) |
| [**Rocko Game Studio**](https://github.com/aivrar/rocko-game-studio) | Creative & Media | `v0.3.4` | Co-driven 2D & 3D playable game workbench — JS engine packs, Godot 4, Raea MP4 render & portable HTML5 export | [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Releases](https://github.com/aivrar/rocko-game-studio/releases) |
| [**Rocko Motion Studio**](https://github.com/aivrar/rocko-motion-studio) | Creative & Media | `v0.3.5` | Code-first 60 FPS motion graphics, explainers & launch video workbench — beat-synced timelines, Brand Kits & VME handoff | [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Releases](https://github.com/aivrar/rocko-motion-studio/releases) |
| [**Rocko Talking Studio**](https://github.com/aivrar/rocko-talking-studio) | Creative & Media | `v0.3.3` | Talking-head lip-sync, WAV audio pre-check, multi-shot script batch planning & 1-click `MuseTalk` / `LivePortrait` installers | [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Releases](https://github.com/aivrar/rocko-talking-studio/releases) |
| [**Rocko Image Studio**](https://github.com/aivrar/rocko-image-studio) | Creative & Media | `v0.1.0` | Local image recipes, FLUX.2 Klein 4B batch sweeps, ComfyUI graph compiler, WCAG palette inspector & contact sheets | [Repo](https://github.com/aivrar/rocko-image-studio) |
| [**Rocko Video Studio**](https://github.com/aivrar/rocko-video-studio) | Creative & Media | `v0.1.0` | Multitrack cuts, storyboard pacing, SRT subtitles, audio mix planning & Agent Rocko VME / FFmpeg recipe compiler | [Repo](https://github.com/aivrar/rocko-video-studio) |
| [**Rocko Deck Studio**](https://github.com/aivrar/rocko-deck-studio) | Knowledge & Docs | `v0.1.0` | Editorial slide deck & pitch studio — Swiss typography, deterministic SVG charts, readability audit & HTML5 presenter export | [Repo](https://github.com/aivrar/rocko-deck-studio) |
| [**Rocko Web Studio**](https://github.com/aivrar/rocko-web-studio) | Knowledge & Docs | `v0.1.0` | Visual static site, section library, design tokens, SEO & WCAG 2.2 workbench with zero-dep multi-page HTML/CSS export | [Repo](https://github.com/aivrar/rocko-web-studio) |
| [**Rocko Board Studio**](https://github.com/aivrar/rocko-board-studio) | Knowledge & Docs | `v0.1.0` | Infinite architecture whiteboard, flowchart & mindmap studio — layered auto-layout, bidirectional Mermaid & SVG export | [Repo](https://github.com/aivrar/rocko-board-studio) |
| [**Rocko Research Studio**](https://github.com/aivrar/rocko-research-studio) | Data & Research | `v0.1.0` | Local knowledge vault, FTS5 note graph, evidence-backed claim tracker, comparison matrices, BibTeX & research dossiers | [Repo](https://github.com/aivrar/rocko-research-studio) |
| [**Rocko Data Studio**](https://github.com/aivrar/rocko-data-studio) | Data & Research | `v0.1.0` | Profile local CSV & JSON datasets in SQLite, run safe SQL queries, detect anomalies & chart results in SVG | [Repo](https://github.com/aivrar/rocko-data-studio) |
| [**Rocko Flow Studio**](https://github.com/aivrar/rocko-flow-studio) | Dev & Ops | `v0.1.0` | Design DAG workflows & operational runbooks, validate and dry-run graphs, and compile Agent Rocko workflows | [Repo](https://github.com/aivrar/rocko-flow-studio) |
| [**Rocko Command Center**](https://github.com/aivrar/rocko-command-center) | Dev & Ops | `v0.1.0` | Keyboard-first daily operations HQ — projects, Kanban, sprints, OKRs, focus timeboxes, dependency audits & standup digests | [Repo](https://github.com/aivrar/rocko-command-center) |
| [**Rocko API Studio**](https://github.com/aivrar/rocko-api-studio) | Dev & Ops | `v0.1.0` | Inspect OpenAPI contracts, send local HTTP requests, run assertions & convert curl with secret-safe environments | [Repo](https://github.com/aivrar/rocko-api-studio) |
| [**Rocko Torrent**](https://github.com/aivrar/rocko-torrent) | Dev & Ops | `v0.1.5` | BitTorrent & open-weight AI model downloader — catalog search, magnets, optional seeding, SHA-256 & static GGUF safety checks | [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Releases](https://github.com/aivrar/rocko-torrent/releases) |
| [**Rocko LoRA Studio**](https://github.com/aivrar/rocko-lora-studio) | AI & Training | `v0.3.0` | FLUX.2, Wan 2.2, Qwen-Image, LTX-Video, HunyuanVideo, Z-Image, Flux, Wan 2.1 & SDXL LoRA studio wrapping `ostris/ai-toolkit` | [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Releases](https://github.com/aivrar/rocko-lora-studio/releases) |
| [**Rocko Train Studio**](https://github.com/aivrar/rocko-train-studio) | AI & Training | `v0.2.4` | Full-spectrum local model & adapter trainer (LLM QLoRA, VLM, ACE-Step, Kokoro, Whisper, diffusion & embeddings) | [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Releases](https://github.com/aivrar/rocko-train-studio/releases) |
| [**Rocko Model Arena**](https://github.com/aivrar/rocko-model-arena) | AI & Training | `v0.1.1` | Zero-dependency blind side-by-side AI evaluation lab — shuffled cards, diff highlights, local Elo & Markdown/JSON scorecards | [Wiki](https://github.com/aivrar/rocko-model-arena/wiki) · [Releases](https://github.com/aivrar/rocko-model-arena/releases) |

### Official Curated MIT Skill Packs ([`topic:agent-rocko-skill`](https://github.com/topics/agent-rocko-skill))

- [**Rocko Operational Efficiency Skills (`aivrar/rocko-ops-efficiency-skills`)**](https://github.com/aivrar/rocko-ops-efficiency-skills) — 6 production operational skills for Agent Rocko `v0.1.70+`: high-concurrency orchestration, multi-provider quota & model routing, zero-bloat Rocko App authoring, dual-GPU VRAM lease hygiene, portable off-`C:` storage/recovery, and QA role strengthening.
- Plus 6 domain skill packs (`v2.0.0` · `74` Deep Skills, `140` Lessons): [**GameDev**](https://github.com/aivrar/rocko-gamedev-skills), [**3D Blender**](https://github.com/aivrar/rocko-3d-blender-skills), [**Motion Video**](https://github.com/aivrar/rocko-motion-video-skills), [**UI Craft**](https://github.com/aivrar/rocko-ui-craft-skills), [**Gemini Dev**](https://github.com/aivrar/rocko-gemini-dev-skills), and [**Game Modding**](https://github.com/aivrar/rocko-game-modding-skills).

> **Explore more:** [agentrocko.com](https://agentrocko.com/) · [User Manual](https://agentrocko.com/manual/) · [All Projects](https://agentrocko.com/projects/) · [Rocko Apps Guide](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) · [Role & Skill Packs Guide](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs)

## License

MIT — see [LICENSE](LICENSE).
