<div align="center">
  <a href="https://agentrocko.com/">
    <img src="docs/assets/rocko-mascot.png" alt="Agent Rocko — cyborg fluffy-dog mascot" width="200" />
  </a>

  <h1>Agent Rocko</h1>

  <p><strong>Local-first multi-agent AI desktop workspace for Windows &amp; Linux.</strong><br />
  Run coding agents, local LLMs, creative AI studios, and plug-and-play apps from one portable folder.</p>

  <p>
    <a href="https://github.com/aivrar/AgentRocko/releases/latest"><img src="https://img.shields.io/github/v/release/aivrar/AgentRocko?style=flat-square&color=3159ff" alt="Latest Release" /></a>
    <a href="https://github.com/aivrar/AgentRocko/actions/workflows/linux-foundation.yml"><img src="https://img.shields.io/github/actions/workflow/status/aivrar/AgentRocko/linux-foundation.yml?branch=main&style=flat-square&label=Linux%20CI" alt="Linux CI" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22c55e?style=flat-square" alt="MIT License" /></a>
    <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20Linux-1e293b?style=flat-square" alt="Windows and Linux" />
    <img src="https://img.shields.io/badge/protocols-MCP%20%7C%20ACP-0ea5e9?style=flat-square" alt="MCP and ACP" />
  </p>

  <p>
    <a href="https://agentrocko.com/#launch-film"><strong>Watch Launch Film (6:33)</strong></a> ·
    <a href="https://agentrocko.com/"><strong>Website</strong></a> ·
    <a href="https://agentrocko.com/projects/#rocko-apps"><strong>22 Rocko Apps</strong></a> ·
    <a href="https://agentrocko.com/manual/"><strong>User Manual</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/releases/latest"><strong>Download Windows <code>.exe</code></strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/wiki"><strong>Usage Wiki</strong></a> ·
    <a href="docs/SCREENSHOTS.md"><strong>Screenshots</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/discussions/8"><strong>Rocko's Diary</strong></a> ·
    <a href="CHANGELOG.md"><strong>Changelog</strong></a>
  </p>

  <p>
    <a href="https://agentrocko.com/#launch-film">
      <img src="docs/assets/launch-film-poster.jpg" alt="Watch the Agent Rocko Launch Film (6:33) — Local inference & training, 12 official MIT Canvas apps, multi-agent swarms" width="760" />
    </a><br />
    <sub><a href="https://agentrocko.com/#launch-film"><strong>Play inline at agentrocko.com/#launch-film</strong></a> · <a href="https://github.com/aivrar/AgentRocko/releases/latest"><strong>Download 1080p 60 fps Master (.mp4)</strong></a></sub>
  </p>
</div>

---

## Why Agent Rocko

- **Coordinate full AI teams, not one chat box:** Drive Claude Code, Codex, and local LLMs (vLLM, SGLang, llama.cpp, LM Studio) across parallel specialist roles with cross-model review, Multi-Head Consensus, and human **Approval Cards** before any file, command, or GitHub write lands.
- **Scales to any hardware — zero GPU to full AI lab:** Run multi-agent teams, coding, and Canvas apps on a CPU-only laptop via hosted APIs, CLI subscriptions, or CPU inference — or scale local LLMs, speech, ComfyUI, AI music, and video across one modest card or multi-GPU workstations from one local loopback UI (`http://127.0.0.1:10190`).
- **Plug-and-play Rocko Apps:** Drop in **22 official MIT isolated Canvas apps** (`317` typed tools across **App Manager, Image Studio, Video Studio, Deck Studio, Web Studio, Board Studio, Research Studio, Data Studio, Flow Studio, Command Center, API Studio, DAW, 3D Studio, Game Studio, CAD Studio, Motion Studio, Code IDE, LoRA Studio, Model Arena, Talking Studio, Torrent, and Train Studio**) — all with dedicated GitHub Wikis and `SKILL.md` guides — that you and your agents co-drive together, reusing shared GPU libraries with zero bloat added to the core.
- **Session-to-Skills Distiller & Shareable Role/Skill Packs:** Distill saved agent lessons and tool patterns into reusable `SKILL.md` drafts (up to 32 KB per skill, staged inert through Value Check), track role seasoning milestones, and share or install **Role Packs** (`topic:agent-rocko-role`), **7 official MIT Skill Packs** (`topic:agent-rocko-skill` — `80` deep production skills & `140+` curated lessons, including `rocko-ops-efficiency-skills` for high-concurrency orchestration, quota routing, zero-bloat app authoring, and VRAM hygiene), or offline `.rocko-role.zip` bundles while keeping personal chats, birth stories, local paths, and secrets strictly local.
- **Zero-Execution GGUF Safety & 1-Click Native Ecosystem Packs (`Models → Install`):** Built-in static GGUF v2/v3 metadata & Jinja2 template SSTI scanner (`gguf_safety_scanner.py`) plus **5 opt-in 1-click native Core packs** (`optional_ecosystem_packs.py`, `ecosystem_packs_application.py`, `ui/ecosystem-packs-panel.js`: **Overtone** 48 kHz audio restoration, **Agent-Reach**, **Magic Scraper**, **Blood Browser**, and **NVIDIA NOCA**) with SHA-256 verification, explicit license acceptance, live smoke tests, and clean 1-click removal strictly off `C:`. Creative engines (`Raea`, `Ashen Engine`, `OpenMontage`, `Bloodshot`, `Godot 4`, `CadQuery`, `OpenSCAD`, `TRELLIS.2`, `FluidSynth`, `ostris/ai-toolkit`, `MuseTalk`, `LivePortrait`) live inside their owning Rocko Studio Apps and share zero-duplication runtimes under `<apps_root>/_shared_runtimes/`.
- **Portable & self-fixing:** One movable folder runs on both Windows (WSL2 + WebView2) and Linux (rootless Podman). Rocko can diagnose its own bugs, run tests in an isolated copy, and offer an approval-gated fix PR.

## Quick Start

| Platform | How to run | Requirements |
| --- | --- | --- |
| **Windows 10/11 (x64)** | Download [`AgentRockoSetup.exe` or `AgentRocko-windows-x64.zip`](https://github.com/aivrar/AgentRocko/releases/latest) and run `AgentRocko.exe` | Windows 10/11 64-bit, WSL 2 (NVIDIA GPU optional) |
| **Linux (x86_64)** | `bash ./agent-rocko.sh` (from a portable build folder; `--gpu` for NVIDIA) | Rootless Podman, cgroup v2, Python 3 |
| **From source (dev/tests)** | `python -m pip install -e ".[test]" && python -m pytest` | Python 3.11+, Node.js (for UI tests) |

Everything runs behind one local address (`127.0.0.1:10190`). Optional creative engines and model weights stay outside the base build and are installed only when you opt in.

## What It Looks Like

> See all 12 annotated screenshots in the [**Screenshots Gallery**](docs/SCREENSHOTS.md) (also mirrored on the [GitHub Wiki](https://github.com/aivrar/AgentRocko/wiki/Screenshots)).

| Welcome & Workspace | Live Multi-Agent Chat |
| :---: | :---: |
| ![Welcome screen](docs/screenshots/00-welcome.png) | ![Chat workspace](docs/screenshots/02-chat-workspace.png) |
| **Workflows & Independent Reviews** | **Creator Studio (Speech, Image, Video, Music)** |
| ![Multi-agent workflows](docs/screenshots/04-workflows-multi-agent.png) | ![Creator Studio](docs/screenshots/12-create-studio.png) |

## Plug-and-Play Rocko Apps (22 Official MIT Apps · 317 Typed Tools)

Install any app directly from **Apps → Discover** inside Agent Rocko (or search [`topic:agent-rocko-app`](https://github.com/topics/agent-rocko-app) on GitHub). Each app runs in a sandboxed Canvas iframe with its own isolated SQLite database and optional GPU runtime, and reuses Agent Rocko's shared native libraries without duplicating multi-GB weights. Browse the visual showcase at [**agentrocko.com/projects/#rocko-apps**](https://agentrocko.com/projects/#rocko-apps).

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-app-manager"><img src="https://raw.githubusercontent.com/aivrar/rocko-app-manager/main/docs/assets/hero.png" alt="Rocko App Manager" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-app-manager">Rocko App Manager</a></strong> (<code>v1.3.1</code>) · <a href="https://github.com/aivrar/rocko-app-manager/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-app-manager/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-image-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-image-studio/main/docs/hero.png" alt="Rocko Image Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-image-studio">Rocko Image Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-image-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-image-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-video-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-video-studio/main/docs/hero.png" alt="Rocko Video Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-video-studio">Rocko Video Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-video-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-video-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-deck-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-deck-studio/main/docs/hero.png" alt="Rocko Deck Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-deck-studio">Rocko Deck Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-deck-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-deck-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-web-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-web-studio/main/docs/hero.png" alt="Rocko Web Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-web-studio">Rocko Web Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-web-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-web-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-board-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-board-studio/main/docs/hero.png" alt="Rocko Board Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-board-studio">Rocko Board Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-board-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-board-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-research-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-research-studio/main/docs/hero.png" alt="Rocko Research Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-research-studio">Rocko Research Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-research-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-research-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-data-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-data-studio/main/docs/hero.png" alt="Rocko Data Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-data-studio">Rocko Data Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-data-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-data-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-flow-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-flow-studio/main/docs/hero.png" alt="Rocko Flow Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-flow-studio">Rocko Flow Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-flow-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-flow-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-command-center"><img src="https://raw.githubusercontent.com/aivrar/rocko-command-center/main/docs/hero.png" alt="Rocko Command Center" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-command-center">Rocko Command Center</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-command-center/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-command-center/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-api-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-api-studio/main/docs/hero.png" alt="Rocko API Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-api-studio">Rocko API Studio</a></strong> (<code>v0.1.1</code> · <em>New</em>) · <a href="https://github.com/aivrar/rocko-api-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-api-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-daw"><img src="https://raw.githubusercontent.com/aivrar/rocko-daw/main/docs/assets/hero.png" alt="Rocko DAW" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-daw">Rocko DAW</a></strong> (<code>v0.4.4</code>) · <a href="https://github.com/aivrar/rocko-daw/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-daw/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-3d-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-3d-studio/main/docs/assets/hero.png" alt="Rocko 3D Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-3d-studio">Rocko 3D Studio</a></strong> (<code>v0.4.5</code>) · <a href="https://github.com/aivrar/rocko-3d-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-3d-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-game-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-game-studio/main/docs/assets/hero.png" alt="Rocko Game Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-game-studio">Rocko Game Studio</a></strong> (<code>v0.3.6</code>) · <a href="https://github.com/aivrar/rocko-game-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-game-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-cad-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-cad-studio/main/docs/assets/hero.png" alt="Rocko CAD Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-cad-studio">Rocko CAD Studio</a></strong> (<code>v0.3.5</code>) · <a href="https://github.com/aivrar/rocko-cad-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-cad-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-motion-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-motion-studio/main/docs/assets/hero.png" alt="Rocko Motion Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-motion-studio">Rocko Motion Studio</a></strong> (<code>v0.3.7</code>) · <a href="https://github.com/aivrar/rocko-motion-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-motion-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-code-ide"><img src="https://raw.githubusercontent.com/aivrar/rocko-code-ide/main/docs/assets/hero.png" alt="Rocko Code IDE" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-code-ide">Rocko Code IDE</a></strong> (<code>v0.1.6</code>) · <a href="https://github.com/aivrar/rocko-code-ide/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-code-ide/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-lora-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-lora-studio/main/docs/assets/hero.png" alt="Rocko LoRA Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-lora-studio">Rocko LoRA Studio</a></strong> (<code>v0.3.1</code>) · <a href="https://github.com/aivrar/rocko-lora-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-lora-studio/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-talking-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-talking-studio/main/docs/assets/hero.png" alt="Rocko Talking Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-talking-studio">Rocko Talking Studio</a></strong> (<code>v0.3.4</code>) · <a href="https://github.com/aivrar/rocko-talking-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-talking-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-torrent"><img src="https://raw.githubusercontent.com/aivrar/rocko-torrent/main/docs/assets/hero.png" alt="Rocko Torrent" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-torrent">Rocko Torrent</a></strong> (<code>v0.1.7</code>) · <a href="https://github.com/aivrar/rocko-torrent/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-torrent/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-train-studio"><img src="https://raw.githubusercontent.com/aivrar/rocko-train-studio/main/docs/assets/hero.png" alt="Rocko Train Studio" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-train-studio">Rocko Train Studio</a></strong> (<code>v0.2.6</code>) · <a href="https://github.com/aivrar/rocko-train-studio/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-train-studio/releases/latest">Release</a>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="https://github.com/aivrar/rocko-model-arena"><img src="https://raw.githubusercontent.com/aivrar/rocko-model-arena/main/docs/assets/hero.png" alt="Rocko Model Arena" width="440" /></a><br />
      <strong><a href="https://github.com/aivrar/rocko-model-arena">Rocko Model Arena</a></strong> (<code>v0.2.1</code>) · <a href="https://github.com/aivrar/rocko-model-arena/wiki">Wiki</a> · <a href="https://github.com/aivrar/rocko-model-arena/releases/latest">Release</a>
    </td>
  </tr>
  <tr>
    <td colspan="2" align="center" valign="top">
      <a href="https://github.com/topics/agent-rocko-skill"><img src="docs/assets/rocko-skill-packs-hero.png" alt="Rocko Official MIT Skill Packs" width="440" /></a><br />
      <strong><a href="https://github.com/topics/agent-rocko-skill">7 Official MIT Skill Packs</a></strong> (<code>80</code> skills · <code>140+</code> lessons) · <a href="https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs">Wiki</a><br />
      <a href="https://github.com/aivrar/rocko-ops-efficiency-skills"><strong>Ops Efficiency</strong></a> (<a href="https://github.com/aivrar/rocko-ops-efficiency-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-gamedev-skills">GameDev</a> (<a href="https://github.com/aivrar/rocko-gamedev-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-3d-blender-skills">3D Blender</a> (<a href="https://github.com/aivrar/rocko-3d-blender-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-motion-video-skills">Motion</a> (<a href="https://github.com/aivrar/rocko-motion-video-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-ui-craft-skills">UI Craft</a> (<a href="https://github.com/aivrar/rocko-ui-craft-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-gemini-dev-skills">Gemini Dev</a> (<a href="https://github.com/aivrar/rocko-gemini-dev-skills/wiki">Wiki</a>) · <a href="https://github.com/aivrar/rocko-game-modding-skills">Modding</a> (<a href="https://github.com/aivrar/rocko-game-modding-skills/wiki">Wiki</a>)
    </td>
  </tr>
</table>

| App | Version | What it does | Links |
| --- | --- | --- | --- |
| **Rocko App Manager** | `v1.3.1` | Official Tier 0 **22-App MIT Ecosystem Hub** & visual App Builder — browse/search all 22 official apps + ops skills pack, pin apps, wrap GitHub repos, and generate validated `rocko-app.json` blueprints | [Repo](https://github.com/aivrar/rocko-app-manager) · [Wiki](https://github.com/aivrar/rocko-app-manager/wiki) · [Release](https://github.com/aivrar/rocko-app-manager/releases/latest) |
| **Rocko Image Studio** | `v0.1.1` | AI image art-direction, prompt crafting, ComfyUI workflow recipes (`FLUX.2`, `SDXL`, `Qwen-Image`), batch matrix planner, contact sheets, and curated asset galleries (`14` tools) | [Repo](https://github.com/aivrar/rocko-image-studio) · [Wiki](https://github.com/aivrar/rocko-image-studio/wiki) · [Release](https://github.com/aivrar/rocko-image-studio/releases/latest) |
| **Rocko Video Studio** | `v0.1.1` | Non-linear AI video timeline, script-to-storyboard planner, SRT/VTT subtitle builder, EDL/FFmpeg render planner, pacing audits, and VME handoff (`14` tools) | [Repo](https://github.com/aivrar/rocko-video-studio) · [Wiki](https://github.com/aivrar/rocko-video-studio/wiki) · [Release](https://github.com/aivrar/rocko-video-studio/releases/latest) |
| **Rocko Deck Studio** | `v0.1.1` | Co-driven slide deck studio — visual slide editor, speaker notes, readability/contrast audits, themes, and standalone 1-file HTML5 presentation export (`14` tools) | [Repo](https://github.com/aivrar/rocko-deck-studio) · [Wiki](https://github.com/aivrar/rocko-deck-studio/wiki) · [Release](https://github.com/aivrar/rocko-deck-studio/releases/latest) |
| **Rocko Web Studio** | `v0.1.1` | Multi-page visual website & landing-page builder — design tokens, section blocks, live responsive preview, accessibility/SEO audits, atomic revisions, and static HTML/CSS export (`14` tools) | [Repo](https://github.com/aivrar/rocko-web-studio) · [Wiki](https://github.com/aivrar/rocko-web-studio/wiki) · [Release](https://github.com/aivrar/rocko-web-studio/releases/latest) |
| **Rocko Board Studio** | `v0.1.1` | Infinite spatial whiteboard & architecture diagrammer — nodes, typed edges, frames, Mermaid import/export, board audits, and crisp SVG/JSON export (`14` tools) | [Repo](https://github.com/aivrar/rocko-board-studio) · [Wiki](https://github.com/aivrar/rocko-board-studio/wiki) · [Release](https://github.com/aivrar/rocko-board-studio/releases/latest) |
| **Rocko Research Studio** | `v0.1.1` | Evidence-first research dossiers — source vault, claim verification, contradiction audits, citation graphs, and publication-ready Markdown/HTML reports (`14` tools) | [Repo](https://github.com/aivrar/rocko-research-studio) · [Wiki](https://github.com/aivrar/rocko-research-studio/wiki) · [Release](https://github.com/aivrar/rocko-research-studio/releases/latest) |
| **Rocko Data Studio** | `v0.1.1` | Local SQL & CSV/JSON analytics workbench — dataset profiling, saved SQLite SQL queries, visual charts, anomaly checks, and clean CSV/JSON/report export (`14` tools) | [Repo](https://github.com/aivrar/rocko-data-studio) · [Wiki](https://github.com/aivrar/rocko-data-studio/wiki) · [Release](https://github.com/aivrar/rocko-data-studio/releases/latest) |
| **Rocko Flow Studio** | `v0.1.1` | Visual workflow & DAG automation studio — typed nodes, conditional edges, cycle/schema validation, deterministic local step execution, and trace inspection (`14` tools) | [Repo](https://github.com/aivrar/rocko-flow-studio) · [Wiki](https://github.com/aivrar/rocko-flow-studio/wiki) · [Release](https://github.com/aivrar/rocko-flow-studio/releases/latest) |
| **Rocko Command Center** | `v0.1.1` | Personal & multi-agent operations hub — projects, Kanban tasks, milestones, daily standups, decision logs, and sprint burndown/health views (`14` tools) | [Repo](https://github.com/aivrar/rocko-command-center) · [Wiki](https://github.com/aivrar/rocko-command-center/wiki) · [Release](https://github.com/aivrar/rocko-command-center/releases/latest) |
| **Rocko API Studio** | `v0.1.1` | Local-first REST/HTTP client & API test runner — collections, environment variables, SSRF-safe live request execution, response diffing, and assertion suites (`14` tools) | [Repo](https://github.com/aivrar/rocko-api-studio) · [Wiki](https://github.com/aivrar/rocko-api-studio/wiki) · [Release](https://github.com/aivrar/rocko-api-studio/releases/latest) |
| **Rocko DAW** | `v0.4.4` | Pro hardware-style AI-native multi-track DAW — tactile piano roll, chord progression generator, peak/RMS/LUFS audio metering, stereo oscilloscope & FFT, LED VU meters, 44.1 kHz game SFX synth, FluidSynth WAV render, Overtone 48 kHz mastering, and ACE-Step 1.5 bridge (`20` tools) | [Repo](https://github.com/aivrar/rocko-daw) · [Wiki](https://github.com/aivrar/rocko-daw/wiki) · [Release](https://github.com/aivrar/rocko-daw/releases/latest) |
| **Rocko 3D Studio** | `v0.4.5` | 3D Asset Factory — WebGL2 Cook-Torrance PBR studio viewport, `mesh_budget_analyze`, shared `ashen_core` offscreen 3D rendering, opt-in isolated installers for `TRELLIS.2`, `TripoSR`, `UniRig`, `Hunyuan3D-2`, `HY-Motion-1.0`, and `nerfstudio`, plus procedural multi-PBR meshes (`19` tools) | [Repo](https://github.com/aivrar/rocko-3d-studio) · [Wiki](https://github.com/aivrar/rocko-3d-studio/wiki) · [Release](https://github.com/aivrar/rocko-3d-studio/releases/latest) |
| **Rocko Game Studio** | `v0.3.6` | Co-driven 2D & 3D playable game workbench — `build_audit`, 1-click SRI-verified JS packs (`three`, `playcanvas`, `phaser`, `rapier3d`, `pixi-js`), Godot 4 (`4.8-stable` + headless run), shared Raea GPU MP4 render, and portable HTML5 game export (`18` tools) | [Repo](https://github.com/aivrar/rocko-game-studio) · [Wiki](https://github.com/aivrar/rocko-game-studio/wiki) · [Release](https://github.com/aivrar/rocko-game-studio/releases/latest) |
| **Rocko CAD Studio** | `v0.3.5` | Code-first parametric mechanical CAD & 3D printing workbench — anodized CNC 3D viewport with ASME dimensions, `bom_estimate`, watertight manifold assemblies, 1-click CadQuery `2.8.0`, OpenSCAD, and FreeCAD installers, plus binary STL/OBJ export (`16` tools) | [Repo](https://github.com/aivrar/rocko-cad-studio) · [Wiki](https://github.com/aivrar/rocko-cad-studio/wiki) · [Release](https://github.com/aivrar/rocko-cad-studio/releases/latest) |
| **Rocko Motion Studio** | `v0.3.7` | Code-first 60 FPS motion graphics, explainers & launch video workbench — `pacing_audit`, 1-click opt-in renderers (`raea`, `ashen_core`, `openmontage`, `bloodshot`), beat-synced timeline, Brand Kits, standalone HTML export, and VME handoff (`16` tools) | [Repo](https://github.com/aivrar/rocko-motion-studio) · [Wiki](https://github.com/aivrar/rocko-motion-studio/wiki) · [Release](https://github.com/aivrar/rocko-motion-studio/releases/latest) |
| **Rocko Code IDE** | `v0.1.6` | VS Code-inspired co-driven codebase workbench for humans and orchestrators — `symbol_outline`, `refactor_preview`, live unified & split diffs, optimistic SHA-256 locking, local Git, diagnostics, and bounded runner (`16` tools) | [Repo](https://github.com/aivrar/rocko-code-ide) · [Wiki](https://github.com/aivrar/rocko-code-ide/wiki) · [Release](https://github.com/aivrar/rocko-code-ide/releases/latest) |
| **Rocko LoRA Studio** | `v0.3.1` | Next-gen image & video LoRA training studio (`FLUX.2`, `Wan 2.2`, `Qwen-Image`, `LTX-Video`, `HunyuanVideo`, `Z-Image Turbo`, `Flux`, `Wan 2.1`, `SDXL`) with `dataset_audit`, 1-click isolated `ostris/ai-toolkit` installer, and GPU jobs (`13` tools) | [Repo](https://github.com/aivrar/rocko-lora-studio) · [Wiki](https://github.com/aivrar/rocko-lora-studio/wiki) · [Release](https://github.com/aivrar/rocko-lora-studio/releases/latest) |
| **Rocko Model Arena** | `v0.2.1` | Zero-dependency blind side-by-side AI evaluation lab inside Canvas — rubric voting, Wilson 95% confidence intervals, `head_to_head` matrix, `batch_import`, `1/2/T` hotkeys, deterministic Elo leaderboard, and Markdown/JSON scorecards (`11` tools) | [Repo](https://github.com/aivrar/rocko-model-arena) · [Wiki](https://github.com/aivrar/rocko-model-arena/wiki) · [Release](https://github.com/aivrar/rocko-model-arena/releases/latest) |
| **Rocko Talking Studio** | `v0.3.4` | Audio-driven lip-sync & portrait expression studio — `audio_inspect`, `batch_plan`, 1-click isolated `MuseTalk` & `LivePortrait` runtime installers, TTS integration, and VME handoff (`13` tools) | [Repo](https://github.com/aivrar/rocko-talking-studio) · [Wiki](https://github.com/aivrar/rocko-talking-studio/wiki) · [Release](https://github.com/aivrar/rocko-talking-studio/releases/latest) |
| **Rocko Torrent** | `v0.1.7` | BitTorrent & open-weight AI model downloader — `bundle_verify`, multi-source search (PirateFace, NostrFace, AcademicTorrents, Internet Archive, Torznab), magnet/`.torrent`, SHA-256 checks, and static GGUF safety scanning (`15` tools) | [Repo](https://github.com/aivrar/rocko-torrent) · [Wiki](https://github.com/aivrar/rocko-torrent/wiki) · [Release](https://github.com/aivrar/rocko-torrent/releases/latest) |
| **Rocko Train Studio** | `v0.2.6` | Full-spectrum local model & adapter trainer — `dataset_split_audit`, `run_compare`, live GPU-proven LLM LoRA + starter recipes for VLM, `FLUX.2`, `Wan 2.2`, `LTX-Video`, `Kokoro-82M`, `ACE-Step 1.5`, `Whisper`, embeddings, and `AnyFlow`, with static GGUF safety checks (`17` tools) | [Repo](https://github.com/aivrar/rocko-train-studio) · [Wiki](https://github.com/aivrar/rocko-train-studio/wiki) · [Release](https://github.com/aivrar/rocko-train-studio/releases/latest) |

## What's Inside

- **Single local ingress:** One loopback HTTP listener (`127.0.0.1:10190`) serves the web UI, authenticated `/api/v1` API, artifacts, and media — no exposed network ports.
- **Durable multi-agent orchestration:** A master coordinator (`rocko`) dispatches sub-orchestrators and specialist workers with isolated per-agent memory & event stores, schedules, shared lessons, and crash recovery.
- **Mediated tools & Approval Cards:** Every file write, command, install, restart, or GitHub action goes through mediated execution. Sensitive actions pause for a human **Approval Card**, and pasted tokens are vaulted automatically.
- **Models your way:** Mix cloud coding agents (Claude Code, Codex) and local inference backends (vLLM, SGLang, llama.cpp, LM Studio) with MCP and ACP support.
- **Optional creative engines:**
  - **Video & Motion Editor (VME):** Multi-track timeline, NVENC GPU rendering, smooth beat-reactive effects, broadcast graphics, UI zooms, and sidechain audio ducking.
  - **ComfyUI:** Single- or multi-GPU image and video workflows with isolated runtimes.
  - **Music & Audio:** ACE-Step 1.5, Stable Audio, HeartMuLa, stem separation, and procedural audio.
  - **Speech & TTS:** Multi-engine text-to-speech, voice conversion, and transcription.
  - **Canvas & Live Browser:** Interactive co-driven UI panes and a built-in Edge WebView2 browser.
- **GitHub Connector:** Manage repos, branches, text & binary files, forks, issues, PRs, Discussions, and full releases (create, edit, publish, upload/delete release assets) with Approval Cards and automatic stripping of AI attribution trailers.
- **Role & Skill Packs (`Work → Role Packs`):** Distill repeatable workflows from any role's history into inert Skill Inbox drafts, export or publish secret-scanned Role/Skill Packs on GitHub (`topic:agent-rocko-role` / `topic:agent-rocko-skill`) or as `.rocko-role.zip` files, and merge upstream `v1.0.0 → v1.1.0` upgrades without overwriting local edits. See the [Role & Skill Packs Wiki](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs).

## How It Runs

One portable folder works across Windows and Linux:

| Platform | Launcher | Runtime |
| --- | --- | --- |
| Windows 10/11 (64-bit) | `AgentRocko.exe` (native guardian) starts `AgentRockoRuntime.exe` | WSL 2 Linux runtime imported from `linux/rootfs.tar.gz`, shown in a WebView2 window |
| 64-bit x86_64 Linux | `bash ./agent-rocko.sh` | The same `linux/rootfs.tar.gz` running in a **rootless Podman** container |

### Linux launcher commands

```bash
bash ./agent-rocko.sh                 # start and open the browser; Ctrl+C stops it
bash ./agent-rocko.sh status          # check running state, build, runtime folder, and address
bash ./agent-rocko.sh stop            # stop a running instance cleanly
bash ./agent-rocko.sh --help          # see all flags (--port, --runtime-dir, --gpu, --detach, ...)
```

## Help Improve Agent Rocko

### 1. From inside Agent Rocko (self-repair + upstream PR)

1. Open **Settings → Intelligence**, connect your GitHub account, enable `Allow writes`, and set **Upstream Bugfix PRs** to `aivrar/AgentRocko` (`Ask before opening PR`).
2. Tell Rocko what is broken — it reproduces the issue in an isolated copy and runs the test suite.
3. Review the **Approval Card** (secret-scanned, path-scrubbed, duplicate-checked). Nothing is posted until you approve; Rocko never pushes to `main` or merges.
4. Prefer to just report a bug? Ask Rocko to open a sanitized `[ar-bug]` issue instead.

### 2. Standard pull request

Fork `aivrar/AgentRocko`, branch from `main`, keep changes focused (no model weights, caches, or secrets), run `pytest` and the UI tests, and open a PR. See [CONTRIBUTING.md](CONTRIBUTING.md).

**Security issues:** never file publicly — see [SECURITY.md](SECURITY.md).

## Usage Wiki & Documentation

- [**User Manual (agentrocko.com/manual)**](https://agentrocko.com/manual/) — 18-chapter walkthrough covering setup, agents, permissions, creative studios, and Rocko Apps.
- [**GitHub Wiki**](https://github.com/aivrar/AgentRocko/wiki) (mirrored from [`docs/wiki/`](docs/wiki/)) — Rocko's verified operations guide (every step is tested live before being documented), including [**Rocko Apps**](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) and [**Role & Skill Packs**](https://github.com/aivrar/AgentRocko/wiki/Role-and-Skill-Packs).
- [**Rocko's Diary (Discussion #8)**](https://github.com/aivrar/AgentRocko/discussions/8) — Ongoing build log and progress updates.

## Development From Source

```bash
python -m pip install -e ".[test]"         # core package plus test and lint tools
python -m agent_rocko product validate     # validate the product manifest
python -m ruff check src tests agent_rocko # lint
python -m pytest                           # Python test suites under tests/
node --test --test-timeout=30000 tests/ui/*.test.mjs  # UI (JavaScript) suites
```

Windows x64 native executables (`AgentRocko.exe`, `AgentRockoRuntime.exe`, `webview.dll`, `AgentRockoSetup.exe`, `AgentRocko-windows-x64.zip`, and `SHA256SUMS.txt`) are built, tested, and published to [GitHub Releases](https://github.com/aivrar/AgentRocko/releases) by [`.github/workflows/release-windows-exes.yml`](.github/workflows/release-windows-exes.yml). Full portable folders are assembled by [`packaging/`](packaging/) (see [native/bootstrap/README.md](native/bootstrap/README.md)).

## License

MIT — see [LICENSE](LICENSE).
