# Rocko Apps v1 — Plug-and-Play App Ecosystem Specification

Status: **Approved & Implementing (v1)**  
Design origin: Multi-model parallel design workflow `wf-rocko-apps-v1-design` under Master Rocko (`Astra 6.3`, `Sol 6.2`, `Neon`, `Luna`, cross-provider reviewed by `Helium`) + Chris's confirmed flagship starter app (`Rocko App Manager`).

---

## 1. Purpose & Design Principle

Core Agent Rocko stays lean and focused on orchestration, models, memory, Canvas, and safe execution. Specialized user workflows (DAWs, editors, domain dashboards, wrappers around external open-source GitHub repositories) live outside Core Rocko as self-contained **Rocko Apps** under `<AR_STATE_ROOT>/apps/<app-id>/` (or an explicit `AR_APPS_ROOT` on `E:`).

Every Rocko App is:
1. **Self-contained & 1-click removable:** code, private SQLite database (`data/app.sqlite3`), and any app-only `.venv` overlay live strictly inside `apps/<app-id>/`. Removing an app deletes its folder atomically and leaves Core Rocko, sibling apps, and shared Rocko optional components untouched.
2. **Dual-controlled (Human + Agent first-class):** renders as an interactive UI inside **Canvas** (sandboxed opaque-origin iframe + `postMessage` bridge) AND exposes typed tools callable by Master Rocko, sub-orchestrators, sub-sub-orchestrators, and workers through the exact same action handler and monotonic `state_revision` log.
3. **Storage-smart (3-tier runtime):** never duplicates multi-GB PyTorch/CUDA, TTS, Omni, or FFmpeg packages already managed by Rocko's optional component store on `E:`.
4. **GitHub-native:** discoverable by topic `agent-rocko-app`, installable by topic search or pasted HTTPS GitHub URL with mandatory pre-flight preview, wrappable from external OSS repos, and publishable out of Rocko with secret scanning and clean commit attribution (zero `Co-Authored-By:` trailers).

---

## 2. Portable On-Disk Layout

`AR_APPS_ROOT` defaults to `<AR_STATE_ROOT>/apps` (registered as `NOT_READ` user data in `harness_retention_preview.py` so storage previews remain complete). All staging, pip caches, and temporary downloads stay under `AR_APPS_ROOT` on `E:` (never `C:`).

```text
<AR_APPS_ROOT>/
  .transactions/<operation-id>.json   # atomic install/remove journal
  .staging/<operation-id>/            # same-FS staging before atomic rename
  .trash/<operation-id>/              # logical removal target before handle delete
  <app-id>/
    rocko-app.json                    # closed v1 manifest (<= 64 KiB)
    ui/
      index.html                      # Canvas entrypoint
      ...                             # allowlisted static assets
    src/
      main.py                         # optional; required for Tiers 1-2
    LICENSE                           # optional distributable metadata
    README.md
    data/
      app.sqlite3                     # host-provisioned isolated SQLite DB
    .venv/                            # Tier 2 isolated overlay ONLY
    .rocko/
      install.json                    # verified provenance, digest, install receipt
      runtime.lock.json               # resolved components, interpreter ABI, pins
      shared.pth                      # host-generated data-only read-only paths
      cache/                          # task-local pip/build cache (E: only)
      logs/
```

Distributable files (published to GitHub): `rocko-app.json`, `ui/`, `src/`, `assets/`, `LICENSE`, `README.md`.  
Host-private files (never published, rejected on import): `data/`, `.venv/`, `.rocko/`.

---

## 3. Closed `rocko-app.json` v1 Schema

Strict UTF-8 JSON object (`<= 64 KiB`, max depth `12`, rejects duplicate keys and unknown fields):

| Field | Required | Rules |
|---|---|---|
| `schema_version` | Yes | Integer `1` |
| `app_id` | Yes | `^[a-z0-9][a-z0-9-]{1,63}$`, must match directory name |
| `name` | Yes | Printable string, 1–80 chars |
| `version` | Yes | SemVer 2.0 string, 5–64 chars |
| `description` | No | Printable string, 1–500 chars |
| `tier` | Yes | `0` (Pure Canvas), `1` (Shared Rocko components), `2` (Isolated `.venv` overlay) |
| `uses_rocko_components` | Yes | 0–32 unique catalog component IDs (`^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$`) |
| `isolate_from_shared` | Yes | Boolean (`true` requires `uses_rocko_components: []` and Tier `2`) |
| `python` | Tiers 1–2 | Prohibited for Tier 0. `{ "version": "3.14.7", "entrypoint": "src/main.py", "requirements": ["pkg==1.2.3"] }` (exact `==` pins, no URLs/editables) |
| `ui` | Yes | `{ "entrypoint": "ui/index.html" }` (safe relative `.html` under `ui/`) |
| `tools` | Yes | 1–64 typed tool definitions: `name` (`^[a-z][a-z0-9_]{0,47}$`), `description`, `handler` (`state.get` \| `state.put` \| `state.delete` \| `python`), `input_schema`, `output_schema`, `permissions` (subset of app permissions) |
| `permissions` | Yes | Subset of `data.read`, `data.write`, `workspace.read`, `workspace.write`, `network`, `component.use` |
| `source` | Yes | `{ "kind": "local" \| "bundled" }` or `{ "kind": "github", "repository": "owner/repo", "commit": "<40-hex>" }` or `{ "kind": "wrapped", "repository": ..., "commit": ..., "upstream_repository": ..., "upstream_commit": ... }` |

---

## 4. 3-Tier Shared-Base + Isolated-Overlay Runtime

| Tier | `.venv` created? | Shared Rocko components | Use case |
|---|---|---|---|
| **Tier 0** | None (`0` bytes) | None | Pure Canvas HTML/JS apps + host-managed isolated SQLite state (`state.get` / `state.put` / `state.delete`). Instant install. |
| **Tier 1** | None (`0` bytes) | Linked read-only via host-generated `.rocko/shared.pth` | Python apps reusing Rocko's installed optional components (PyTorch/CUDA, audio, TTS, Omni, FFmpeg) with zero multi-GB duplication. |
| **Tier 2** | `apps/<app-id>/.venv` | Reused when `isolate_from_shared: false`; fully excluded when `isolate_from_shared: true` | Apps needing extra PyPI packages not in Rocko, or wrapped external GitHub repos requiring conflicting library versions. |

### Resolver Flow
1. **Validate before execution:** Parse `rocko-app.json`, validate paths/bounds/permissions, compute content SHA-256 digest. Zero app code runs during pre-flight.
2. **Check Rocko optional components:** Query `OptionalComponentStateAuthority` + `OptionalComponentPlanner` for `uses_rocko_components`.
   - Already installed -> link read-only in `.rocko/shared.pth` (strict data-only lines parsed by bootstrap, never arbitrary `.pth` execution).
   - Missing -> surface `missing_components` in pre-flight preview with component IDs, descriptions, and 1-click handoff to Rocko's existing component installer (`components.manage` / `#/settings/components`) so the component installs once into Rocko's shared store on `E:` and is reused by future apps.
3. **Build Tier 2 overlay (when needed):** Create `apps/<app-id>/.venv` with `TEMP`, `TMP`, and `PIP_CACHE_DIR` bound inside `<app-dir>/.rocko/cache` on `E:`. Install only declared extra pinned wheels not already satisfied by linked shared components (or full closure when `isolate_from_shared: true`).
4. **Launch isolation (Tiers 1–2):** Bounded subprocess with `python -I -B`, clean allowlisted env (`PATH`, `HOME`, `TMPDIR`, `ROCKO_APP_DB_PATH`, `ROCKO_APP_SHARED_PTH`), strict stdin/stdout JSON protocol v1 (`{protocol: 1, job_id, tool, arguments}` -> `{protocol: 1, job_id, ok, result|error}`), 30s default wall timeout, 40 KiB stdout / 16 KiB stderr caps, process-group cleanup on cancel/timeout.
5. **Atomic install & uninstall:** Stage into `.staging/<op-id>`, verify receipt, atomically rename to `apps/<app-id>`. Uninstall fences calls, closes SQLite, renames to `.trash/<op-id>`, deletes cleanly, and never touches shared Rocko components.

---

## 5. API Routes, Canvas Sandbox & Agent Bridge

### Application Service Capabilities
- **`apps.read`** (`GET /api/v1/apps` and first-party `/api/ui/v1/apps`):
  - No query: list installed apps + bundled starter catalog + apps root status.
  - `?app_id=<id>[&since_revision=<n>]`: full app detail, manifest, permissions, resolved/missing components, tool descriptors, launch URL (`/apps/<app-id>/`), `state_revision`, recent co-drive actor, and state snapshot.
- **`apps.actions`** (`POST /api/v1/apps/actions` and first-party `/api/ui/v1/apps/actions`):
  - `preflight` / `install_preview`: validate bundled, local, or HTTPS GitHub repo URL (`https://github.com/<owner>/<repo>[/tree/<ref>]`) without running code; returns `plan_id`, manifest, permissions, `missing_components`, and `download_bytes`.
  - `install`: atomically installs an approved `plan_id` (or bundled app).
  - `scaffold`: creates a clean local starter Rocko App under `apps/<app-id>/`.
  - `wrap_github`: scaffolds a clean isolated wrapper app for an external OSS GitHub repo (preserving upstream repository/commit provenance and optional `isolate_from_shared: true`).
  - `enable`: enables or disables an installed app with revision check.
  - `remove`: removes an installed app and permanently deletes its `apps/<app-id>/` folder (including `data/app.sqlite3` and `.venv`).
  - `invoke`: single execution path for **both** Canvas UI (`postMessage`) and agents (`Master Rocko` / sub-orqs / workers): `{ action: "invoke", app_id, tool, arguments, expected_revision? }`. Stamps server-verified `actor` (`human` vs `agent`), increments monotonic `state_revision`, and returns `409 apps.revision_conflict` with latest state if `expected_revision` is stale.
  - `search_github`: searches GitHub repositories using `topic:agent-rocko-app` (via `GitHubAdapter` `search_repositories` + unauthenticated public search fallback, metadata marked untrusted).
  - `publish_preview` / `publish`: collects distributable files only, scans for secrets (blocking on matches), strips AI `Co-Authored-By:` attribution via `git_attribution_filter.py`, and publishes with topic `agent-rocko-app`.

### Canvas App Host Security (`served_ui.py` + `ui/apps-panel.js`)
- Main UI `_UI_RESPONSE_HEADERS` remains **strictly unchanged** (`script-src 'self'; style-src 'self'; X-Frame-Options: DENY`).
- Installed app UIs load at `GET /apps/<app-id>/...` inside an `<iframe sandbox="allow-scripts allow-forms allow-downloads" referrerPolicy="no-referrer">` (**never** `allow-same-origin`).
- `/apps/<app-id>/*` responses emit dynamic-origin app-scoped CSP:
  `default-src 'none'; script-src <origin>/apps/<app-id>/; style-src <origin>/apps/<app-id>/ 'unsafe-inline'; img-src <origin>/apps/<app-id>/ data: blob:; media-src <origin>/apps/<app-id>/ blob:; font-src <origin>/apps/<app-id>/; connect-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'; form-action 'none'`
  plus `X-Frame-Options: SAMEORIGIN`, `Cross-Origin-Resource-Policy: cross-origin`, `Access-Control-Allow-Origin: *` (static `GET`/`HEAD` only, zero credentials).
- `postMessage` bridge (`protocol: "rocko-app-bridge"`, `version: 1`) validates `event.source === iframe.contentWindow`, `event.origin === "null"`, per-mount 128-bit `session_nonce`, `app_id`, payload size (`<= 262 KiB`), depth (`<= 16`), and concurrency (`<= 4` in-flight).

### Mediated Agent Projections
- `application.apps.read` (read-only discovery & state inspection) and `application.apps.actions` (approval-gated effect capability) give Master Rocko, sub-orchestrators, sub-sub-orchestrators, and workers first-class access to list, inspect, install (with user approval), scaffold, wrap, publish, and co-drive any Rocko App.

---

## 6. Flagship Starter App #1: `Rocko App Manager` (`rocko-app-manager`)

Inspired by ComfyUI Manager, **`Rocko App Manager`** is bundled as a Tier 0 Rocko App (`src/agent_rocko/bundled_apps/rocko-app-manager/`) that dogfoods `rocko-app.json` v1 itself:
- **Zero `.venv`**, instant install into `<AR_APPS_ROOT>/rocko-app-manager/`, isolated `data/app.sqlite3`.
- **Interactive Canvas UI** with:
  - **Installed & Pinned** view (launch, pin/favorite, attach workspace notes, inspect tier & permissions).
  - **Catalog & Quick-Wrap Tracker** (bookmark GitHub repos or community `agent-rocko-app` collections, track wrap ideas, hand off directly to `#/apps/discover` or Rocko).
  - **Live Co-Drive indicator** showing real-time changes from both the user and Rocko/sub-orqs.
- **Typed Tools (callable by Canvas AND agents):**
  - `get_workspace_state` (`state.get`) — reads pinned apps, workspace notes, and saved GitHub catalog bookmarks.
  - `save_workspace_state` (`state.put`) — persists updated pins, notes, and bookmarks atomically to `data/app.sqlite3`.
  - `reset_workspace_state` (`state.delete`) — clears saved state cleanly.
