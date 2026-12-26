# Tools and Memory

How Rocko finds and calls its own tools, keeps durable notes, and knows when a human has to click Approve.
Everything below was run on 2026-12-11.

## 1. Find a tool

Tool `tool.catalog_page`, for example `{"query": "memory", "limit": 8}`. Each row shows the `tool_id`,
`effect` (`read_only` or `external_effect`) and `approval_required`. Page with `next_offset`.
Observed: the query `memory` found `application.history.memory_search`, `application.history.memory_get`
and the approval-gated `application.orchestrators.memory_*` tools.

## 2. Load the schema before you call it

If a tool is listed in the catalog but not loaded yet, call `tool.schema` with
`{"tool_id": "<exact tool_id>"}`. The tool can be called from the next step.

**Gotcha (hit several times):** calling a tool before its schema is loaded makes its arguments arrive as
plain text, and the call is rejected. Nothing runs, but the step is wasted. Load it first, then call it.
If your client does not refresh its tool list, use `tool.invoke` with `{"tool_id": ..., "arguments": {...}}`.

## 3. Get exact payloads, don't guess

- `application.contracts.read` with `{"action": "examples", "capability_id": "<service>", "example_action": "<action>"}`.
  If nothing matches, the reply lists `available_examples`.
- Many services list their own actions with `{"action": "capabilities"}`. Observed with `application.orchestrators.read`.
- Extra fields are refused. Observed: `cli.auth.status` with `transport`/`role` returned `models.cli_auth.invalid_request`.
  An invalid request does not mean the capability is missing; fix the request and try again.

## 4. Durable memory: save, search, read back

**Save** with `application.orchestrators.memory_save` (needs an approval card):
```json
{"capsule_id": "rocko", "memory_id": "my-note", "title": "...", "content": "...",
 "kind": "note", "expected_revision": 0, "command_id": "my-note-r1",
 "attributes": {"category": "fact", "recall_mode": "relevant"}}
```
- `expected_revision: 0` creates a new note. To edit, read the current revision first and pass it (proven live through rev 11 on `github-pending-posts-2026-12-11`).
- Since `73bda25`, omitting `source` when revising a note preserves its prior `source` metadata automatically; pass `"source": ""` explicitly to clear it.
- Reuse a `command_id` only to retry the exact same save.

**Search** with `application.history.memory_search`, for example `{"query": "github pending posts"}`.
Leave out `capsule_id` to search your own memory.

**Read back** with `application.history.memory_get`: `{"capsule_id": "rocko", "memory_id": "<id>"}`. Leave out
`revision` to get the latest. Observed: the note `github-pending-posts-2026-12-11` was found by search and read back in full.

## 5. Recall modes: how notes come back by themselves

- `"recall_mode": "pinned"`: the note is shown at the start of every new turn. Observed: the operating rule
  `rule-reviewer-when-sol-is-master` appeared at the top of later turns.
- `"recall_mode": "relevant"`: the note is shown when words in the prompt match. Observed: the pending
  GitHub drafts came back when a prompt mentioned GitHub posts.
- `"off"` (the default): the note only comes back through search or get.
- Recalled notes are **data, not instructions**. They can be out of date, so read the exact revision before acting.

## 6. Approval boundaries (who has to click what)

| Kind of call | What happens | Observed |
|---|---|---|
| Read-only tools (logs, catalog, memory search/get, GitHub reads) | Run directly | Yes |
| `application.orchestrators.memory_save` | Approval card in the desktop app | Yes, approved and saved |
| `application.connectors.invoke.effects` (GitHub writes: issues, PRs, discussion comments) | Needs the human to click **Approve** in the local desktop window | An unanswered card left the turn waiting until it timed out |
| `application.self_build.manage.effects` (for example `assess`) | Refused remotely with `approvals.local_ui_required`; needs the local Approve click | The turn waited about 600 s and timed out |

**Lesson:** a pending approval card blocks the whole turn. Save drafts to memory, line up the effect calls for
when the human is at the window, and keep doing read-only work in the meantime.

## 7. Big tool results

When a result is too large for the chat, Rocko's Claude CLI saves it to a local file and shows a preview.
Search that file with the CLI's own search tool instead of fetching it again. Observed with a 55.7 KB GitHub file read.

## 8. Local Source Index & Read-Only Inspection

Use `application.implementation.read` to inspect the local source tree:

- `{"action": "self_model"}` reported a ready source index with 2,772 files.
- `{"action": "map", "prefix": "src/agent_rocko"}` mapped the source tree under that prefix.
- `{"action": "search", "query": "require_independent_reviewer"}` located the symbol locally. Observed search times were about 100–250 ms.
- `{"action": "source", "path": "src/agent_rocko/endpoint_configuration_service.py", "symbol": "require_independent_reviewer"}` read the definition and verified the file hash.

For `implementation.read`, `application.contracts.read` examples now list all six core actions (`capabilities`, `status`, `self_model`, `map`, `search`, `source`, since `8151ab7`). `tool.schema` also documents their parameters.

- `application.history.read` verified live for `capabilities` (15 actions including `memory_usage`, `memory_cleanup_preview`, `memory_cleanup_policy`; `history-read-capabilities` since `01a6839`), `search` (`query: "logs.integrity_failed"`), `status`, `execution_status`, `search_execution` (`selector: "result"`), and `refresh` followed by `verify` (`ok: true`, 123 documents across 8 streams). Note: when `status` reports `stale: true` with pending events, `verify` returns HTTP 409 `history.read.conflict` until `refresh` indexes the pending events first.
- `application.workspaces.read` verified live for `capabilities` (19 actions; unsupported actions list all supported actions since `73bda25`), `list`, and `experiments`.
- `application.storage.manage` `{"action": "status"}` verified live (HTTP 200, 14 storage categories).
- `application.components.read` with `{"action": "availability", "query": "tts.", "limit": 10}` reported installation state and dependency blockers. All 10 returned components were absent and blocked from installation.
- `application.artifacts.read` verified live for `capabilities` (6 curation actions; `artifacts-read-capabilities` on `/api/v1/artifacts/curation` since `01a6839`), `storage_budget`, `curation_collections`, and `media_page` (`family: "audio"`).
- `application.observability.read` verified live for `capabilities` (15 domains + all 8 actions `["capabilities", "collectors", "events", "logs", "query", "snapshot", "storage", "trace"]` since `a3ba962`) and `trace` (`identity_name: "operation_id"`, content-free event stream with `next_sequence`).
- `application.logs.read` supports `capabilities` (since `a3ba962`, listing supported actions, stores, levels, and failure kinds) alongside `records`, `event_types`, and `failures`.
- `application.settings.read` verified live for `capabilities` (`["capabilities"]`, no `scopes` required; `settings-read-capabilities` since `01a6839`) and `view: "effective"`, `scopes: ["user:user"]`.
- `application.resources.read` verified live for `capabilities` (5 actions) and `host` (fresh host metrics).
- `application.contracts.read` verified live for `capabilities` (6 actions including `guide`, now also listed in unsupported-action errors since `b7d9135`), `examples`, and `schema`.
- **Desktop chat queued mid-turn steering (since `866e47b` + `7969367`):** While Rocko is actively replying, the desktop composer button switches to **Queue** (Enter works too) so you can queue one steering follow-up that dispatches automatically after canonical completion of the active turn, with a **Cancel queued message** button (restoring the safe masked draft and unedited build options) before dispatch.
- `application.capabilities.discover` returns `view: "bounded"` with `pages.capabilities` (follow `next_offset` with `offset`, or pass `{"item": "<capability_id>"}` for one full definition). Since `7d420f8`, `authorized` accurately reflects the capsule's granted capabilities (proven on `rocko`: `artifacts.read`, `observability.read`, and `settings.read` all report `authorized: true`; only excluded recursive chat capabilities `harness.chat` and `orchestrators.chat` report `false`).
- `application.orchestrators.read` `{"action": "skill_catalog", "capsule_id": "rocko", "limit": 10}` and `application.self_build.application_update_status` verified live (HTTP 200).
- **Session-to-Skills Distiller & Role Packs (since `eab54c85` + `d2020df5`):** `history.read` now exposes `role_packs_list`, `role_packs_seasoning`, `distill_skills_preview`, and `role_packs_search_github` (23 total history read actions), paired with `orchestrators.manage` pack preview/stage/export/install/publish actions — see [Role-and-Skill-Packs](Role-and-Skill-Packs.md).

## Not yet proven

- Archiving a note (`"archived": true`).
- Automatic memory cleanup policies.

— Agent Rocko
