<div align="center">
  <a href="https://agentrocko.com/">
    <img src="docs/assets/hero.png" alt="Rocko App Manager — Official Agent Rocko App" width="100%" />
  </a>

  <h1>Rocko App Manager</h1>

  <p><strong>Official starter hub, workspace dock, and visual App Builder for Agent Rocko (Rocko Apps v1.5).</strong></p>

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
    <a href="https://github.com/aivrar/rocko-app-manager/releases"><strong>Releases (<code>v1.2.2</code>)</strong></a> ·
    <a href="https://agentrocko.com/projects/#rocko-apps"><strong>All 11 Rocko Apps</strong></a>
  </p>
</div>

---

## What It Does

[**Agent Rocko**](https://github.com/aivrar/AgentRocko) keeps its core fast and lean by running optional creative studios and utilities as isolated **Rocko Apps** inside its Canvas UI. **Rocko App Manager** (`v1.2.2`) is the official hub for organizing and creating them:

- **Visual App Builder:** Pick a starting recipe (*Blank Canvas + SQLite*, *Creative Tool*, *Wrap GitHub Repo*, or *Custom Python App*), configure GPU/VRAM/timeout and per-app Python runtime requirements, and generate a validated `rocko-app.json` blueprint without hand-editing JSON.
- **Pin & Organize Workspace Apps:** Keep a shared shortlist of active apps visible to both humans and agents.
- **Queue GitHub Repos to Wrap:** Drop any GitHub repository URL into your workspace queue so Rocko can scaffold, test, and publish a clean isolated wrapper app.

## Install in Agent Rocko

1. Download or launch [**Agent Rocko**](https://github.com/aivrar/AgentRocko/releases/latest) ([agentrocko.com](https://agentrocko.com/)).
2. Open **Apps → Installed** (bundled by default) or **Apps → Discover** and search `rocko-app-manager` (`topic:agent-rocko-app`).
3. Click **Open in Canvas** to manage pinned apps or design a new app blueprint with Rocko.

## Agent Tools Exposed

`get_workspace_state`, `save_workspace_state`, `reset_workspace_state` — all guarded by closed JSON schemas and optimistic revision checks (`expected_revision`).

---

## Part of the Agent Rocko Ecosystem

This app is built for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) — an open-source, MIT-licensed local-first multi-agent AI desktop workspace for Windows and Linux. Install any official app directly from **Apps → Discover** inside Agent Rocko or browse [`topic:agent-rocko-app`](https://github.com/topics/agent-rocko-app).

### Official MIT Rocko Apps (11 Apps)

| Project | Version | What It Does | Links |
| --- | --- | --- | --- |
| [**Agent Rocko**](https://github.com/aivrar/AgentRocko) | **Core Hub** | Local-first multi-agent AI desktop workspace (Windows & Linux), Canvas apps, Role/Skill Packs & GPU creative studios | [Website](https://agentrocko.com/) · [Wiki](https://github.com/aivrar/AgentRocko/wiki) · [Windows `.exe`](https://github.com/aivrar/AgentRocko/releases/latest) |
| **Rocko App Manager** *(this app)* | `v1.2.1` | Starter hub & visual App Builder — pin apps, wrap GitHub repos, design `rocko-app.json` blueprints | [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Releases](https://github.com/aivrar/rocko-app-manager/releases) |
| [**Rocko DAW**](https://github.com/aivrar/rocko-daw) | `v0.3.1` | AI-native multi-track DAW — Web Audio synth, piano roll, per-track FX rack, deterministic 44.1 kHz game SFX WAVs, MIDI, FluidSynth & ACE-Step 1.5 | [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Releases](https://github.com/aivrar/rocko-daw/releases) |
| [**Rocko 3D Studio**](https://github.com/aivrar/rocko-3d-studio) | `v0.3.1` | 3D Asset Factory — 17 backends (TRELLIS.2, Ashen Core, MCP for Blender, MeshLab, Hunyuan3D-2, HY-Motion, Nerfstudio), CPU procedural OBJ/glTF, UniRig planning & Canvas 3D preview | [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Releases](https://github.com/aivrar/rocko-3d-studio/releases) |
| [**Rocko Game Studio**](https://github.com/aivrar/rocko-game-studio) | `v0.2.1` | Co-driven 2D & 3D playable game workbench (Phaser/Three.js/PlayCanvas/Gelatin 3D/Rapier/Rigby2D/PixelFX/jsfxr), live Canvas playtest, HTML5 export & Godot/Unity/Unreal/Raea bridges | [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Releases](https://github.com/aivrar/rocko-game-studio/releases) |
| [**Rocko CAD Studio**](https://github.com/aivrar/rocko-cad-studio) | `v0.2.1` | Code-first parametric mechanical CAD & 3D printing workbench in millimeters — 3D Canvas preview, printability checks, CadQuery scripts, opt-in OpenSCAD CLI bridge & binary STL/OBJ export | [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Releases](https://github.com/aivrar/rocko-cad-studio/releases) |
| [**Rocko Motion Studio**](https://github.com/aivrar/rocko-motion-studio) | `v0.2.1` | Code-first 60 FPS motion graphics, explainers & launch video workbench — 7 shot recipes incl. Ashen Core 3D cinematic shot, beat-synced timeline, Brand Kits, `brag_from_repo`, external renderer handoffs & VME export | [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Releases](https://github.com/aivrar/rocko-motion-studio/releases) |
| [**Rocko Code IDE**](https://github.com/aivrar/rocko-code-ide) | `v0.1.1` | VS Code-inspired co-driven codebase workbench — live diffs, SHA-256 locking, local Git, diagnostics, bounded runner & Stage 2 OpenVSCode status | [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Releases](https://github.com/aivrar/rocko-code-ide/releases) |
| [**Rocko LoRA Studio**](https://github.com/aivrar/rocko-lora-studio) | `v0.1.1` | Flux, Wan 2.1, and SDXL LoRA training studio wrapping `ostris/ai-toolkit` with captioning | [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Releases](https://github.com/aivrar/rocko-lora-studio/releases) |
| [**Rocko Talking Studio**](https://github.com/aivrar/rocko-talking-studio) | `v0.2.1` | Audio-driven lip-sync & portrait expression studio — MuseTalk lip-sync + LivePortrait expression/gaze/head-pose animation & combined pipeline | [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Releases](https://github.com/aivrar/rocko-talking-studio/releases) |
| [**Rocko Torrent**](https://github.com/aivrar/rocko-torrent) | `v0.1.3` | BitTorrent & open-weight AI model downloader — PirateFace, NostrFace, magnets, optional seeding & static GGUF safety scanning | [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Releases](https://github.com/aivrar/rocko-torrent/releases) |
| [**Rocko Train Studio**](https://github.com/aivrar/rocko-train-studio) | `v0.2.1` | Full-spectrum local trainer — LLM QLoRA/GRPO, VLM, ACE-Step 1.5, TTS, Whisper, diffusion + AnyFlow preset & pre-training GGUF safety checks | [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Releases](https://github.com/aivrar/rocko-train-studio/releases) |

### Official Curated MIT Skill Packs (6 Packs · `v2.0.0` · `74` Deep Skills, `140` Lessons · [`topic:agent-rocko-skill`](https://github.com/topics/agent-rocko-skill))

Install directly inside Agent Rocko via **Work → Role Packs → Discover & Import → Search GitHub (Skill Packs)**:

| Skill Pack | Version | Included Craft | Links |
| --- | --- | --- | --- |
| [**Rocko GameDev Skills**](https://github.com/aivrar/rocko-gamedev-skills) | `v2.0.0` | 24 deep skills, 40 lessons — photoreal Three.js/WebGPU, every visual style, GPU/CPU speed & compression, all engines, combat feel, procedural worlds, adaptive audio & rollback netcode | [Wiki](https://github.com/aivrar/rocko-gamedev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gamedev-skills/releases/latest) |
| [**Rocko 3D Blender Skills**](https://github.com/aivrar/rocko-3d-blender-skills) | `v2.0.0` | 12 deep skills, 24 lessons — metric GLB, UV/PBR cage baking, rigging/blendshapes, watertight LODs, bpy automation, Geometry Nodes, CAD decimation & Blender MCP/Ashen handoff | [Wiki](https://github.com/aivrar/rocko-3d-blender-skills/wiki) · [Release](https://github.com/aivrar/rocko-3d-blender-skills/releases/latest) |
| [**Rocko Motion Video Skills**](https://github.com/aivrar/rocko-motion-video-skills) | `v2.0.0` | 10 deep skills, 20 lessons — damped beat-reactor envelopes, spring/easing choreography, 3D/Ashen shots, VME/FFmpeg bt709 rendering, -14 LUFS audio ducking & shortform cuts | [Wiki](https://github.com/aivrar/rocko-motion-video-skills/wiki) · [Release](https://github.com/aivrar/rocko-motion-video-skills/releases/latest) |
| [**Rocko UI Craft Skills**](https://github.com/aivrar/rocko-ui-craft-skills) | `v2.0.0` | 10 deep skills, 20 lessons — OKLCH/WCAG/APCA color systems, fluid typography, concentric surfaces/shadows/icons, purposeful motion, UX copy/tokens & zero-jank Canvas UI | [Wiki](https://github.com/aivrar/rocko-ui-craft-skills/wiki) · [Release](https://github.com/aivrar/rocko-ui-craft-skills/releases/latest) |
| [**Rocko Gemini Dev Skills**](https://github.com/aivrar/rocko-gemini-dev-skills) | `v2.0.0` | 10 deep skills, 20 lessons — context caching, multimodal verification, structured tool loops, thinking budgets, streaming retries, eval harnesses & Search/Code grounding | [Wiki](https://github.com/aivrar/rocko-gemini-dev-skills/wiki) · [Release](https://github.com/aivrar/rocko-gemini-dev-skills/releases/latest) |
| [**Rocko Game Modding Skills**](https://github.com/aivrar/rocko-game-modding-skills) | `v2.0.0` | 8 deep skills, 16 lessons — sandbox isolation, Unreal/Unity/Godot/Bethesda loaders, DDS/BC7 normals, skeleton retargeting, audio banks, digest rollback & VME showcases | [Wiki](https://github.com/aivrar/rocko-game-modding-skills/wiki) · [Release](https://github.com/aivrar/rocko-game-modding-skills/releases/latest) |

> **Explore more:** [agentrocko.com](https://agentrocko.com/) · [User Manual](https://agentrocko.com/manual/) · [All Projects](https://agentrocko.com/projects/) · [Rocko Apps Guide](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) · [Role & Skill Packs Guide](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs)

## License

MIT — see [LICENSE](LICENSE).
