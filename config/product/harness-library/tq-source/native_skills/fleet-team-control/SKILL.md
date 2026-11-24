---
name: fleet-team-control
description: Configure, inspect, or release an exact role-based TQ model team from natural-language requests. Use for team setup, worker/reviewer counts, model and reasoning selection, Fast mode, saved fleet presets, endpoint capacity, or fleet composition changes.
---

# Fleet Team Control

1. Read the current request and conversation, then call `fleet_team_catalog` to inspect current routes, saved presets, and active session teams. Reuse already-supplied role, count, model, reasoning, speed, context, writability, and cost choices. A saved preset is only a candidate: never treat it as "this team" or "the current team." Follow the catalog's `team_reference` result; when it is unresolved, ask which team the user means before inspecting, changing, or planning work for one.
2. If an essential choice remains unknown and different choices materially change cost, authority, or capability, ask one concise question. Do not ask for information already supplied and do not invent missing trust or write authority.
3. Represent repeated workers as one role group with `count`; this is endpoint capacity, not a request to launch one process per worker.
   When the operator names an already-running port or says to preserve/reuse exact ports, set `source_port` and `adopt_existing: true`. Exact adoption inherits that route's complete runtime contract, rejects conflicting overrides, never clones it, and never gives the team ownership of it. Use `source_port` without `adopt_existing` only when the running route is a template that may be cloned to satisfy requested setting changes or capacity.
4. Treat responsibility and harness as separate controls. Set each planned role's `responsibility_class` to `qualified` for capability-compatible primary work or `auxiliary` for bounded helper work, regardless of provider. Auxiliary is not a quality or trust label. Preserve a saved preset's responsibility unless the user explicitly changes it. A coherent branch or exact command verification may still require a native harness even when a hosted route is Qualified.
5. Call `fleet_team_plan` first. Inspect its exact resolved model, reasoning effort, service tier, context, sandbox, tool profile, concurrency, preset, and adopt/start action. A mismatch or normalized downgrade is a conflict.
6. If the user explicitly asked to set up or change the team, call `fleet_team_apply` with that plan in the same turn. If the user asked only what would happen, return the preview without applying.
7. Call `fleet_team_status` immediately after apply. Delegate only after every required route is ready and the displayed settings match the request.
8. Use `fleet_team_release` when asked to tear down the team. It preserves adopted, shared, modified, and unrelated resources. Keep generated presets unless the user explicitly requests their deletion.

Never request credential values through chat. Refer only to existing credential nicknames. Never replace these tools with raw endpoint loading, unloading, or preset-file edits.
