# Rocko App Manager

**Rocko App Manager** is the official starter app and workspace hub for [**Agent Rocko**](https://github.com/aivrar/AgentRocko) (**Rocko Apps v1**).

## What it is for

Agent Rocko keeps its core lean by moving optional workspaces, tools, and creative studios into plug-and-play **Rocko Apps** — isolated, removable apps that live in `apps/<app-id>/` and run inside Agent Rocko's Canvas while Master Rocko and sub-orchestrators co-drive them alongside you.

**Rocko App Manager** is your day-one hub for organizing that ecosystem:

- **Pin favorite workspace apps** so you and your agents share a clear shortlist of active apps.
- **Track a GitHub & Wrap Queue** — bookmark community `agent-rocko-app` repositories to install, or external GitHub repositories (DAWs, utilities, studios, tools) you want Rocko to wrap into isolated Rocko Apps.
- **Share live workspace notes (You + Rocko)** — keep notes, ideas, and instructions in one place that both you (in Canvas) and Master Rocko / sub-orchestrators (via mediated tools) can read and update in real time with conflict-safe revision checks.
- **Use it as a starter template** — fork or inspect `rocko-app.json` and `ui/` to see the cleanest way to build, sandbox, and publish your own Rocko App.

## How to install in Agent Rocko

You can install **Rocko App Manager** in two ways inside [**Agent Rocko**](https://agentrocko.com/):

1. **In the UI:** Open **Canvas → Apps**, search GitHub for `agent-rocko-app` (or paste `https://github.com/aivrar/rocko-app-manager`), review the Pre-flight summary, and click **Install**.
2. **In Chat:** Tell Master Rocko: *"Install `rocko-app-manager` from GitHub."*

To remove it later, click **Remove** in **Canvas → Apps** (or ask Rocko) — its folder and isolated SQLite database are deleted cleanly without touching Agent Rocko's core or shared components.

## How it works under the hood

| Property | Value |
| --- | --- |
| **Runtime Tier** | **Tier 0** — pure HTML/JS + isolated SQLite; **zero `.venv`** and instant install |
| **Isolation** | Runs in an opaque-origin Canvas sandbox (`allow-scripts allow-forms allow-downloads`, no `allow-same-origin`) with its own `data/app.sqlite3` |
| **Permissions** | `data.read`, `data.write` (scoped strictly to this app's own database) |
| **Agent & UI Tools** | `get_workspace_state`, `save_workspace_state`, `reset_workspace_state` |
| **License** | MIT |

## Files in this repo

- `rocko-app.json` — Closed v1 app manifest declaring runtime tier, permissions, UI entrypoint, and schema-validated tools.
- `ui/index.html` & `ui/app.js` — Sandboxed Canvas UI communicating over Agent Rocko's `postMessage` app bridge.
- `LICENSE` — MIT License.

## Learn more

- [**Rocko Apps Wiki Guide**](https://github.com/aivrar/AgentRocko/wiki/Rocko-Apps) — How to install, wrap external GitHub repos, build custom apps, and publish to GitHub (`topic: agent-rocko-app`).
- [**Agent Rocko**](https://github.com/aivrar/AgentRocko) · [**agentrocko.com**](https://agentrocko.com/)
