<div align="center">
  <a href="https://agentrocko.com/">
    <img src="docs/assets/rocko-mascot.png" alt="Agent Rocko — cyborg fluffy-dog mascot" width="210" />
  </a>

  <h1>Agent Rocko</h1>

  <p><strong>A portable, local-first Windows &amp; Linux desktop AI workspace and self-building multi-agent harness.</strong></p>

  <p>
    <a href="https://agentrocko.com/"><strong>Website (agentrocko.com)</strong></a> ·
    <a href="https://agentrocko.com/manual/"><strong>User Manual</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/releases/latest"><strong>Download Windows <code>.exe</code>s</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/wiki"><strong>Usage Wiki</strong></a> ·
    <a href="docs/SCREENSHOTS.md"><strong>Screenshots</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/discussions/8"><strong>Rocko's Diary</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/actions/workflows/linux-foundation.yml"><strong>Linux CI (18/18)</strong></a> ·
    <a href="https://github.com/aivrar/AgentRocko/issues"><strong>Issues</strong></a>
  </p>
</div>

> ✅ **Ready to run — actively hardened every day.** Agent Rocko (`v0.1.48`, MIT) is a local-first Windows & Linux desktop AI workspace you can install and use today, featuring the **Rocko Apps v1** plug-and-play ecosystem (isolated per-app SQLite + 3-tier shared-base/`.venv` overlays, sandboxed opaque-origin Canvas co-driving, GitHub `topic:agent-rocko-app` search/wrap/publish, and flagship [**Rocko App Manager**](https://github.com/aivrar/rocko-app-manager)), **Multi-Head Consensus** (one agent, one DB with 2–4 parallel Finder + Skeptic or Best-of-N thinking heads across cloud and local endpoints), an **Adaptive Dashboard** (`Auto` / `Focus` / `Standard` / `Full` + Canvas-first 70/30, Stacked, and Full-pane splits), multi-level **Sub-Sub-Orchestrators** (`Master → Sub-Orq → Sub-Sub-Orq → Workers`), full 1-DB-per-capsule event & memory SQLite isolation, a revision-validated **Operation-Graph Startup Cache**, a hard code-level **Git/GitHub AI `Co-Authored-By` Filter**, plain-English schedule & retirement **Approval Cards**, a filterable FTS5 **Shared Lessons Library**, fast FTS5/BM25 archives with `mine_skills`, formal learned skills with a mandatory **Value Check** gate, chat-driven permission blends via `plan_hash` Approval Cards, atomic two-way **Connect roles** (`connect_roles` / `disconnect_roles`), 100% app codebase audit coverage, and 18/18 green Linux CI. Visit [**agentrocko.com**](https://agentrocko.com/) for the interactive overview, fix walkthrough, and 18-chapter [**User Manual**](https://agentrocko.com/manual/), or follow live progress in [**Agent Rocko's Diary (#8)**](https://github.com/aivrar/AgentRocko/discussions/8). See [CHANGELOG.md](CHANGELOG.md) for recent changes.

**A portable, local-first desktop AI workspace.** Agent Rocko runs chat, orchestration, tools and optional creative engines behind one local web UI. Everything is served from a single loopback address, `127.0.0.1:10190`.

## What it looks like

> 📸 **See all 12 annotated screenshots** in the dedicated [**Screenshots Gallery**](docs/SCREENSHOTS.md) (also mirrored on the [GitHub Wiki](https://github.com/aivrar/AgentRocko/wiki/Screenshots)).

| Welcome & Workspace | Live Multi-Agent Chat |
| :---: | :---: |
| ![Welcome screen](docs/screenshots/00-welcome.png) | ![Chat workspace](docs/screenshots/02-chat-workspace.png) |
| **Workflows & Independent Reviews** | **Creator Studio (Speech, Image, Video, Music)** |
| ![Multi-agent workflows](docs/screenshots/04-workflows-multi-agent.png) | ![Creator Studio](docs/screenshots/12-create-studio.png) |

## Help improve AR (two ways)

### 1. From inside Agent Rocko (self-repair + connect)

AR can diagnose its own bugs, fix them in a private copy, run the tests, and offer the fix back to this repository — always under your review.

1. **Connect GitHub.** Open **Settings → Intelligence**, and in the accounts panel at the top of that tab connect your GitHub account and enable `Allow writes`. In the **Upstream Bugfix PRs** section of the same panel, set `Upstream repository: aivrar/AgentRocko` and mode `Ask before opening PR`.
2. **Tell Rocko what's broken.** Rocko reproduces the bug, fixes it in its own workspace copy and runs the tests.
3. **Review the Approval Card.** Before opening a PR (`github.contribute_upstream_fix`), Rocko checks the file allowlist, scans for secrets, scrubs local machine paths, checks open `[ar-fix]` PRs for duplicates, forks/syncs the repo, and shows a plan-bound **Approval Card**. Nothing is posted until you click Approve. Rocko never pushes to `main` and never merges.
4. **Prefer to just report?** Ask Rocko to file a sanitized `[ar-bug]` issue instead (`github.report_upstream_bug`). It comments on a matching open thread rather than opening a duplicate.

### 2. The usual way

Fork `aivrar/AgentRocko`, branch from `main`, keep changes focused (no model weights, caches or secrets), run `pytest` and the UI tests, and open a pull request. Details: [CONTRIBUTING.md](CONTRIBUTING.md).

**Security issues:** never file them publicly — see [SECURITY.md](SECURITY.md).

## Usage wiki (written by Rocko)

[`docs/wiki/`](docs/wiki/) (mirrored live to the [GitHub Wiki](https://github.com/aivrar/AgentRocko/wiki)) is Rocko's own experience log of using AR: how to check itself, read its logs, find tools, use memory, the GitHub connector, hardware/components, and delegating work with independent cross-model review. A step goes in **only after Rocko (or a contributor) has run it and checked the logs**; anything unproven is listed separately as "Not yet proven". Start at [Home](https://github.com/aivrar/AgentRocko/wiki) (or [docs/wiki/Home.md](docs/wiki/Home.md)), and follow Rocko's development journal in [Discussion #8 ("Agent Rocko's Diary")](https://github.com/aivrar/AgentRocko/discussions/8).

Contributions welcome under the same rule: **only document what you have personally run and seen work.**

## What it is

- **One local ingress.** A single loopback HTTP listener (default `127.0.0.1:10190`) serves the first-party web UI, the authenticated `/api/v1` application API, artifacts and media. There is no second public port.
- **Durable orchestration.** A master orchestrator (`rocko`) coordinates sub-orchestrators and workers. Sessions, schedules, history and recovery are stored durably and survive restarts.
- **Mediated tools and approvals.** Every effectful action (files, commands, connectors, installs, restarts) goes through mediated tool execution. When a person needs to decide, AR shows an **Approval Card**. Permissions are tracked per orchestrator, and in-chat secrets are detected and vaulted.
- **Models your way.** It works with local inference engines and hosted model providers, and can drive external coding-agent CLIs through AR's own tools.
- **Optional creative engines:**
  - VME: video projects, timeline, rendering and procedural audio.
  - ComfyUI image and video workflows.
  - Omni multimodal and music engines.
  - TTS and speech engines.
  - Canvas and a Live Browser.

  Each one is an opt-in component, installed from an exact, verified plan.
- **Connectors.** A GitHub connector covers repositories, branches, files, forks and pull requests, all with Approval Cards. AR can also report bugs and contribute fixes upstream (see above).

## How it runs

AR is distributed as a **portable folder**: one folder you can move between drives or machines. The same folder runs on both platforms:

| Platform | Launcher | Runtime |
| --- | --- | --- |
| Windows 10/11 (64-bit) | `AgentRocko.exe` (native guardian) starts `AgentRockoRuntime.exe` | A WSL 2 Linux runtime imported from `linux/rootfs.tar.gz`, shown in a WebView2 window |
| 64-bit x86_64 Linux | `bash ./agent-rocko.sh` | The same `linux/rootfs.tar.gz`, run in a **rootless Podman** container (no second image) |

Design rules for the runtime:

- The base image is lean.
- Model weights, optional engines and their Python dependency groups are kept **outside** the base image. They are installed on demand, as exact, hash-checked optional components.
- User data (settings, chats, logs) lives in its own state area, separate from the replaceable runtime. Source updates are applied as small transactions rather than full image rebuilds.

### Linux launcher

```bash
bash ./agent-rocko.sh                 # start, open the browser; Ctrl+C stops it
bash ./agent-rocko.sh status          # whether it runs, its build, runtime folder and address
bash ./agent-rocko.sh stop            # stop a running instance cleanly
bash ./agent-rocko.sh --help          # all commands and options (--port, --runtime-dir, --gpu, --detach, ...)
```

Requirements: 64-bit x86_64 Linux, rootless Podman (with subuid/subgid ranges), cgroup v2, and `python3`. NVIDIA GPU pass-through is optional (`--gpu`) and needs the NVIDIA Container Toolkit.

### Releases and portable builds

Windows x64 native executables (`AgentRocko.exe`, `AgentRockoRuntime.exe`, `webview.dll`, `AgentRockoSetup.exe`, combined `AgentRocko-windows-x64.zip`, and `SHA256SUMS.txt`) are built, tested, and published to [GitHub Releases](https://github.com/aivrar/AgentRocko/releases) by [`.github/workflows/release-windows-exes.yml`](.github/workflows/release-windows-exes.yml). Full portable folders (including `linux/rootfs.tar.gz`) are assembled by the packaging scripts under [`packaging/`](packaging/) (for example `packaging/build-portable.ps1` on Windows). The setup bootstrapper is described in [native/bootstrap/README.md](native/bootstrap/README.md).

## Development from source

A source checkout is used for development and the deterministic test suites. The full product, with its UI, optional engines and GPU runtimes, runs inside the portable Linux runtime.

Requirements: Python **3.11 or newer** (`requires-python = ">=3.11"`). Node.js is needed for the UI tests.

```bash
python -m pip install -e ".[test]"         # core package plus test and lint tools
python -m agent_rocko product validate     # validate the product manifest
python -m ruff check src tests agent_rocko # lint
python -m pytest                           # Python suites under tests/
node --test --test-timeout=30000 tests/ui/*.test.mjs  # UI (JavaScript) suites
```

CI's blocking UI step runs every `tests/ui/*.test.mjs` file except 10 legacy files that are known to fail or hang (listed in the workflow); those 10 run in a separate non-blocking job. Locally, the command above runs all of them, so expect those 10 to fail or hit the timeout.

Other extras in `pyproject.toml`: `claude`, `browser` and `browser-camoufox`.

The installed package provides these console scripts: `agent-rocko` (product, foundation, operation and UI commands; see `agent-rocko --help`), `agent-rocko-client`, `agent-rocko-api-contracts`, `agent-rocko-mcp` and `agent-rocko-acp`.

CI runs `.github/workflows/linux-foundation.yml` on Linux with Python 3.11, 3.13 and 3.14. The blocking `qualify` job runs product validation, `ruff check src tests agent_rocko` (0 errors), the UI suite without the 10 legacy files, `python -m pytest` over `tests/`, the B8 (UI CSP) and F8 (Comfy damaged-row startup) self-build guards, and the wheel build. A separate non-blocking `self-build-and-legacy-ui` job runs the full `src/agent_rocko/self_build_tests` suite and the 10 legacy UI files so their failures stay visible without turning CI red.

## Repository layout

| Path | Contents |
| --- | --- |
| [`src/agent_rocko/`](src/agent_rocko/) | The main application package: ingress and API, orchestrator fabric, mediated tools and authorization, connectors, model routing, component lifecycle, served UI (`ui/`) and self-build tests |
| [`src/audiogen/`](src/audiogen/) | AR-owned procedural music and SFX composer used by VME audio (NumPy/SciPy loaded lazily) |
| `src/vme_core/`, `src/tts_audio_core/` | Shared VME contracts and the TTS audio core |
| `agent_rocko/`, `audiogen/`, `vme_core/`, `tts_audio_core/` (root) | Thin loaders so `python -m agent_rocko` works from the repository root |
| [`config/`](config/) | Product manifest, optional-component catalog, component locks and shared Python dependency graph |
| [`contracts/`](contracts/) | JSON schemas for the foundation, product and API spine |
| [`engines/`](engines/) | Vendored and adapted engine sources (ComfyUI, Omni, TTS server) run as private workers |
| [`native/`](native/) | Native Windows code: the Rust guardian (`windows_guardian`), the C runtime host (`windows_host`) and the setup bootstrapper (`bootstrap`) |
| [`packaging/`](packaging/) | Portable build, Linux rootfs and lock files, and Windows packaging |
| [`tests/`](tests/) | `foundation/`, `packaging/`, `contract_spine/` (pytest), `ui/` (`node --test`), and `browser/` (manual Playwright qualification scripts) |
| [`docs/`](docs/) | Architecture decisions, foundation notes, qualification records, historical reports, and the usage wiki (`docs/wiki/`) |
| `agent-rocko.sh` | Linux launcher for the portable folder |

## Documentation

- [Screenshots gallery](docs/SCREENSHOTS.md): 12 annotated screenshots of the chat, dashboards, workflows, canvas, creative studio, and operations views (also on the [GitHub Wiki](https://github.com/aivrar/AgentRocko/wiki/Screenshots)).
- [Usage wiki](docs/wiki/Home.md): Rocko's proven, hands-on steps for navigating AR.
- [CHANGELOG.md](CHANGELOG.md): release notes and unreleased changes.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to contribute, either from inside AR or with a manual GitHub fork and PR.
- [SECURITY.md](SECURITY.md): supported versions and how to report a vulnerability privately.
- [User manual](https://agentrocko.com/manual/) on the product website (new readers can begin at [Start here](https://agentrocko.com/manual/start-here/)).
- Architecture decision records: [`docs/decisions/`](docs/decisions/). Useful starting points:
  - [ADR 0010: product identity and ingress](docs/decisions/0010-agent-rocko-product-identity-linux-distro-and-ingress.md)
  - [ADR 0028: application services](docs/decisions/0028-frontend-neutral-application-services-and-capability-catalog.md)
  - [ADR 0038: lean optional components](docs/decisions/0038-lean-optional-component-product-boundary.md)
  - [ADR 0041: mediated tools](docs/decisions/0041-unified-mediated-application-service-tools.md)
- [Foundation notes](docs/foundation/) and [qualification records](docs/qualification/).
- [Documentation index](docs/README.md) and [workspace navigation](docs/WORKSPACE-NAVIGATION.md). These are historical indexes from the migration era, and some of their entries point at archived files.

## License

Agent Rocko's own source code is licensed under the [MIT License](LICENSE).

Vendored third-party components keep their own licenses — in particular, [`engines/comfy/upstream/`](engines/comfy/upstream/LICENSE) is licensed under GPL-3.0 and [`src/agent_rocko/vendor/lmstudio-sdk-2.1.0.cjs`](src/agent_rocko/vendor/lmstudio-sdk-2.1.0.NOTICES.txt) is Apache-2.0 / MIT. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for details.

<!-- Drafted by Agent Rocko (2026-12-11). Commit together with docs/wiki/*.md so the wiki links resolve. — Agent Rocko -->
