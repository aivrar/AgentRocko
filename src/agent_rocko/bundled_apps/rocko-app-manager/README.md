# Rocko App Manager

**Rocko App Manager** (`v1.1.0`) is the official starter app, workspace hub, and visual **App Builder** helper for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) (**Rocko Apps v1**).

## What it is for

Agent Rocko keeps its core lean by moving optional workspaces, tools, and creative studios into plug-and-play **Rocko Apps** — isolated, removable apps that live in `apps/<app-id>/` and run inside Agent Rocko's Canvas while Master Rocko and sub-orchestrators co-drive them alongside you.

**Rocko App Manager** is your day-one hub and builder for that ecosystem:

- **Visual App Builder Helper:** Pick a starting recipe (*Blank Canvas + SQLite*, *Creative Tool using Rocko's shared TTS/Omni/Comfy/VME*, *Wrap External GitHub Repo*, or *Custom Python App*), choose permissions and tools, generate a live-validated `rocko-app.json` v1 manifest without hand-editing JSON, run through a Pre-Publish Readiness Checklist, and save the blueprint so **Master Rocko** can read it via `get_workspace_state` and scaffold, build, test, and publish the app for you.
- **Pin favorite workspace apps** so you and your agents share a clear shortlist of active apps.
- **Track a GitHub & Wrap Queue** — bookmark community `agent-rocko-app` repositories to install, or external GitHub repositories (DAWs, utilities, studios, tools) with a 1-click **Design wrapper** button that pre-fills the App Builder.
- **Share live workspace notes (You + Rocko)** — keep notes, ideas, and instructions in one place that both you (in Canvas) and Master Rocko / sub-orchestrators (via mediated tools) can read and update in real time with conflict-safe revision checks.

## How to install in Agent Rocko

You can install **Rocko App Manager** in two ways inside [**Agent Rocko**](https://agentrocko.com/):

1. **In the UI:** Open **Canvas → Apps**, search GitHub for `agent-rocko-app` (or paste `https://github.com/aivrar/rocko-app-manager`), review the Pre-flight summary, and click **Install**.
2. **In Chat:** Tell Master Rocko: *"Install `rocko-app-manager` from GitHub."*

To remove it later, click **Remove** in **Canvas → Apps** (or ask Rocko) — its folder and isolated SQLite database are deleted cleanly without touching Agent Rocko's core or shared libraries.

## How it works under the hood

| Property | Value |
| --- | --- |
| **Runtime Tier** | **Tier 0** — pure HTML/JS + isolated SQLite; **zero `.venv`** and instant install |
| **Isolation** | Runs in an opaque-origin Canvas sandbox (`allow-scripts allow-forms allow-downloads`, no `allow-same-origin`) with its own `data/app.sqlite3` |
| **Permissions** | `data.read`, `data.write` (scoped strictly to this app's own database — hands blueprints to Master Rocko instead of requesting filesystem writes) |
| **Agent & UI Tools** | `get_workspace_state`, `save_workspace_state` (pins, bookmarks, notes, and saved `blueprints`), `reset_workspace_state` |
| **License** | MIT |

## Files in this repo

- `rocko-app.json` — Closed v1 app manifest declaring runtime tier, permissions, UI entrypoint, and schema-validated tools.
- `ui/index.html` & `ui/app.js` — Sandboxed Canvas UI (Pinned & Notes, App Builder, GitHub & Wrap Queue, and Co-Drive Log) communicating over Agent Rocko's `postMessage` app bridge.
- `LICENSE` — MIT License.

## Learn more

- [**Rocko App Manager Wiki**](https://github.com/aivrar/rocko-app-manager/wiki) — Tab-by-tab guide to using the workspace hub and App Builder.
- [**Rocko Apps Guide (Agent Rocko Wiki)**](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) — How to install, wrap external GitHub repos, build custom apps, and publish to GitHub (`topic: agent-rocko-app`).
- [**Agent Rocko**](https://github.com/aivrar/AgentRocko) · [**agentrocko.com**](https://agentrocko.com/)
