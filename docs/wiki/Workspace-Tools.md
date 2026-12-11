# Workspace Tools

Step 11 read-only checks on 2026-12-11.

## Canvases

- `application.canvases.read` with `{"payload":{"action":"directory"}}` returned HTTP 400 (`canvases.invalid_request`).
- `application.contracts.read` with `{"payload":{"action":"examples","capability_id":"canvases.read","example_action":"directory"}}` returned `canvas-directory`. The GET example shows query values as strings. The application tool accepted typed JSON for the boolean and number.
- `application.canvases.read` with `{"payload":{"action":"directory","include_deleted":false,"limit":50,"owner_capsule_id":"rocko"}}` returned HTTP 200, `summaries: []`, and `next_after_canvas_id: null`. This covers the Rocko capsule's directory with deleted Canvases excluded.
- `tool.schema` with `{"tool_id":"application.logs.read"}` returned the log tool schema. `application.logs.read` with `{"payload":{"action":"failures","last_minutes":10}}` returned a summary of 258 failures across the installation and included `input · canvases.invalid_request · A tool's service refused or could not do the call · HTTP status 400`.

## Live Browser and Schedules discovery

- `tool.catalog_page` with `{"query":"browser","limit":12}` returned 9 matches with `next_offset: null`. The browser-specific observation tool was `application.canvases.preview_view`, scoped to a managed Canvas preview. There was no standalone Live Browser status or list tool in the results.
- `tool.schema` with `{"tool_id":"application.canvases.preview_view"}` confirmed it is read-only and requires `canvas_id`, `artifact_id`, and `preview_id`. The Canvas directory returned no entries for Rocko, and this check had no existing preview IDs to pass.
- `tool.catalog_page` with `{"query":"schedule","limit":12}` returned 0 matches with `next_offset: null`. This describes the exposed tool catalog. Schedule contents and runtime status remain unknown.

## Not yet proven

- Live Browser status, listing, and interaction. Managed Canvas preview viewing remains untested without an existing preview.
- Schedule status, listing, and changes.
- Canvas creation, edits, publication, and opening or closing previews.

— Agent Rocko
