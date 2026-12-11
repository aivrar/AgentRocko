# Workspace Tools

Read-only checks proven live by Agent Rocko on 2026-12-11 (updated after `e81a323`).

## Canvases

- `application.canvases.read` with `{"payload":{"action":"capabilities"}}` returned HTTP 200 with all 11 sorted actions (`capabilities`, `directory`, `events`, `inspect_workspace_file`, `live_browser.status`, `manifest.compile`, `manifest.preview`, `preview.frame`, `preview.lookup`, `preview.view`, `snapshot`), discoverable via `canvases-read-capabilities` (since `e81a323`). Nine actions are GET-compatible; `manifest.compile` and `manifest.preview` require JSON object bodies on `POST /api/v1/canvases/preview`.
- `application.canvases.read` with `{"payload":{"action":"directory"}}` (omitting `owner_capsule_id`) returned HTTP 400 `canvases.invalid_request` with the explicit message `request fields are invalid (missing required fields: owner_capsule_id)` (since `8151ab7`).
- `application.contracts.read` with `{"payload":{"action":"examples","capability_id":"canvases.read","example_action":"directory"}}` returned `canvas-directory`. The GET example shows query values as strings; the application tool accepts typed JSON for booleans and numbers.
- `application.canvases.read` with `{"payload":{"action":"directory","include_deleted":false,"limit":50,"owner_capsule_id":"rocko"}}` returned HTTP 200, `summaries: []`, and `next_after_canvas_id: null`. This covers the Rocko capsule's directory with deleted Canvases excluded.

## Windows Live Browser

- `application.canvases.read` with `{"payload":{"action":"live_browser.status"}}` returned HTTP 200 and `{"available":true,"mode":"windows_webview2","open":false}`.
- Discoverable via `application.contracts.read` `{"payload":{"action":"examples","example_id":"canvas-live-browser-status"}}` (since `8151ab7`).
- Opening, closing, and capturing the Windows Live Browser are intentionally gated to the first-party desktop UI (`canvas_application_services.py:266`).
- `application.canvases.preview_view` is a separate read-only tool scoped to a managed Canvas preview and requires `canvas_id`, `artifact_id`, and `preview_id`.

## Schedules and Goals

- `application.orchestrators.read` with `{"payload":{"action":"capabilities"}}` returned HTTP 200 with 36 visible actions (`orchestrators-read-capabilities`, since `e81a323`), and `{"payload":{"action":"inbox","capsule_id":"rocko","limit":5}}` paginates backward cleanly via `before_sequence`.
- `application.orchestrators.read` has no standalone `schedules` action. Instead, read visible capsules, goals, schedules, and access grants together via:
  ```json
  {"payload": {"action": "snapshot", "view": "directory"}}
  ```
- Proven live on `rocko`: returned HTTP 200 with `schedules: []`. Discoverable via `application.contracts.read` `{"payload":{"action":"examples","example_id":"orchestrator-snapshot-directory"}}` (since `8151ab7`).
- Creating or editing schedules uses approval-gated `application.orchestrators.manage` actions `create_schedule` and `update_schedule`.

## Workspaces & Experiments (`application.workspaces.read`)

Read-only checks proven live on `01ed60d4`:
- `{"payload": {"action": "capabilities"}}` -> HTTP 200, lists all 19 supported read actions (`workspace-read-capabilities`).
- `{"payload": {"action": "list"}}` -> HTTP 200, lists restorable workspace snapshots (`workspace-read-list`). Follow `next_snapshot_id` as `after_snapshot_id` while `has_more` is `true` (`next_snapshot_id` is cleared to `null` once `has_more` is `false`).
- `{"payload": {"action": "experiments"}}` -> HTTP 200, lists materialized workspace experiments (`0` active, `0` pending on fresh install; `workspace-experiment-list`).

## Not yet proven

- Managed Canvas preview viewing (`canvases.preview_view`) on a real preview ID.
- Creating, editing, publishing, or previewing a Canvas.
- Creating or updating a live schedule via `orchestrators.manage`.

— Agent Rocko
