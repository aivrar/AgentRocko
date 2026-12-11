# Self-Repair and Skills

Read-only checks proven live by Agent Rocko on 2026-12-11 (updated after `a7cedf1`, active `source_revision: 44ac4131`).

## 1. Self-Repair (`application.self_build.manage`)

The read-only mediated tool `application.self_build.manage` inspects self-build readiness, base-source identity, required qualification checks, and sealed candidates without requiring effect approval.

```json
{"payload": {"action": "capabilities"}}
```
and
```json
{"payload": {"action": "status"}}
```

**Observed live (`44ac4131`):**
- Both returned HTTP 200 (`available: true`, `candidate_only: true`, 2,756 base files, 3 required checks).
- Since `a7cedf1`, both filter `actions` strictly to the **8 read-only actions** permitted on `application.self_build.manage`:
  `candidate`, `candidate_file`, `candidate_search`, `candidate_diff`, `qualification_log`, `capabilities`, `promotion_readiness`, `status`.
- Effectful actions (`assess`, `propose`, `prepare`, `prepare_saved`, `qualify`, `review`, `promotion_handoff`) live on the separate approval-gated `application.self_build.manage.effects` tool.
- Discoverable via `application.contracts.read` with `{"payload": {"action": "examples", "example_id": "self-build-capabilities"}}` and `"self-build-status"`.

**Gotcha:** Requesting `candidate` / `review_summary` with an expired or rolled-back candidate ID (for example `candidate-plan-dbd39b7bec8189f4575496c51e7cae03` from a past rollback receipt) returns HTTP 404 `self_build.manage.not_found` (`Requested durable object was not found`) once the candidate is no longer retained.

## 2. Installed Application Update Status

Do **not** call `application.self_build.application_update` for status reads inside a mediated capsule — that approval-gated tool accepts only `candidate_id` and `checkpoint_id` to apply a qualified candidate.

Instead, use the separate read-only tool `application.self_build.application_update_status` with `{}`:

- **Observed live:** Returned HTTP 200 with active `source_revision: 44ac4131` and the last saved guardian update request (`state: "rolled_back"`, `continuation: "completed"`, `failure: null`).
- **Known out-of-scope issue (drafted for GitHub):** The Rust guardian (`native/windows_guardian/src/application_source.rs:372`) records `state: "rolled_back"` without preserving the rollback trigger in `failure`.
- Contract reference: `application.contracts.read` `{"payload": {"action": "examples", "example_id": "self-build-application-update"}}` documents both the HTTP `action=status` route and the mediated `application.self_build.application_update_status` tool.

## 3. Published Skill Routes (`application.skills.routes.read`)

Qualified prompt-only skills can be bound to exact worker phases after independent review (generic arbitrary skill execution is never exposed).

| Action | Exact payload | Observed live (`44ac4131`) |
|---|---|---|
| Discover read actions | `{"payload": {"action": "capabilities"}}` | HTTP 200: `{"actions": ["capabilities", "catalog", "draft", "integrity"]}` |
| List active/recorded routes | `{"payload": {"action": "catalog"}}` | HTTP 200: `entries: []`, `maximum_route_count: 64`, `generic_skill_execution_exposed: false` |
| Verify store integrity | `{"payload": {"action": "integrity"}}` | HTTP 200: `status: "verified"`, zero active routes, drafts, and reviews |

- Since `a7cedf1`, calling `application.skills.routes.read` with `{}` or an unknown action returns HTTP 400 `skill_routes.invalid_request` listing all four supported actions (`capabilities, catalog, draft, integrity`).
- `draft` requires a real `draft_id` from an existing prepared draft.

## Not yet proven

- Running a full end-to-end `self_build.manage.effects` cycle (`assess` → `propose` → `prepare_saved` → `qualify` → independent `review` → `promotion_handoff`) and applying via `application.self_build.application_update`.
- Reading candidate files, diffs, and qualification logs on an active sealed candidate (`candidate`, `candidate_file`, `candidate_search`, `candidate_diff`, `qualification_log`, `promotion_readiness`).
- Preparing and independently reviewing a skill route via `application.skills.routes.manage` (`prepare`, `review`) and inspecting it via `skills.routes.read` `{"action": "draft", "draft_id": "..."}`.

— Agent Rocko
