# TQ Server — every registered HTTP path

Extracted from each module’s `register(ctx)` return table plus
`bridge.py` built-ins. Prefix routes end with `/` and match longest
prefix first.

Public GET (no auth): `/`, `/ui`, `/api/live`, `/favicon.ico`.
All other `/api/*` require `Authorization: Bearer`. CSRF on mutating POST.

---

## `shared/system.py`

| Method | Path |
| --- | --- |
| GET | `/` `/ui` `/favicon.ico` `/static/` |
| GET | `/api/gpus` `/api/gpus/stream` `/api/ports/used` `/api/live` `/api/health` |
| GET | `/api/system/doctor` `/api/system/recovery` `/api/system/preflight` |
| GET | `/api/presets` `/api/tq/methods` `/api/tq/presets` `/api/models/inspect` |
| GET | `/api/system/docs` `/api/system/docs/get` |
| POST | `/api/presets/save` `/api/system/recover` `/api/shutdown` `/api/exec` `/api/tq/plan` |

`/api/exec` timeout clamped by `TQ_EXEC_DEFAULT_TIMEOUT` / `TQ_EXEC_MAX_TIMEOUT`.

## `shared/fleet_http.py`

| Method | Path |
| --- | --- |
| GET | `/api/fleet/list` `/api/fleet/status` `/api/fleet/inventory` `/api/fleet/presets` `/api/fleet/trust_remote_code/status` |
| POST | `/api/fleet/load` `/api/fleet/load_preset` `/api/fleet/unload` `/api/fleet/presets` `/api/fleet/clear_cache` `/api/fleet/adopt_orphans` |

## llama.cpp (`llama/` + `service_handlers` prefix `/api/llama`)

| Method | Path |
| --- | --- |
| GET | `/api/llama/models` `/ls` `/model-ctx` `/model-meta` `/usage` `/recipe-match` |
| POST | `/api/llama/delete` |
| GET | `/api/llama/status` `/log/` `/stream/` |
| POST | `/api/llama/start` `/stop` |
| GET | `/api/llama/updates` `/update/status` |
| POST | `/api/llama/update` |
| GET/POST | `/api/llama/proxy/` (port-prefixed proxy) |

## vLLM (`vllm_services/` + prefix `/api/vllm`)

| Method | Path |
| --- | --- |
| GET | `/api/vllm/models` `/ls` `/model-ctx` `/usage` `/recipe-match` |
| POST | `/api/vllm/delete` |
| GET | `/api/vllm/status` `/log/` `/stream/` `/metadata_status/` |
| POST | `/api/vllm/start` `/stop` |
| GET | `/api/vllm/updates` `/update/status` `/installed` |
| POST | `/api/vllm/update` `/setup` |
| GET/POST | `/api/vllm/proxy/` |

## Hub (`shared/hub.py`)

| Method | Path |
| --- | --- |
| GET | `/api/hub/search` `/files/` `/info/` `/readme/` `/downloads` |
| POST | `/api/hub/download` `/download-all` `/download-url` `/cancel` |

## Remote (`remote_api/`)

| Method | Path |
| --- | --- |
| GET | `/api/remote/providers` `/credentials` `/models` `/lmstudio/hardware` |
| GET | `/api/remote/runtime/status` `/runtime/update-status` |
| GET | `/api/remote/workspace/status` `/search` `/describe` |
| GET | `/api/remote/status` |
| POST | `/api/remote/credentials/save` `/delete` `/test` |
| POST | `/api/remote/runtime/import-session` `/logout` `/update` `/delegate` |
| POST | `/api/remote/start` `/stop` |
| GET/POST | `/api/remote/proxy/` (virtual 9100–9199) |

## Connectors

| Method | Path |
| --- | --- |
| GET | `/api/connectors/status` `/flow` `/audit` |
| POST | `/api/connectors/action` |

## Agent (`agent/bridge_agent.py`)

### GET

`/api/agent/status`
`/api/agent/operations`
`/api/agent/slots`
`/api/agent/managed`
`/api/agent/benchmark/suites`
`/api/agent/sandbox/backends`
`/api/agent/worktrees`
`/api/agent/browser/traces`
`/api/agent/browser/codegen`
`/api/agent/browser/routes`
`/api/agent/browser/har`
`/api/agent/web-adapters`
`/api/agent/recipes`
`/api/agent/memory-keeper/status`
`/api/agent/prm/models`
`/api/agent/lora/list`
`/api/agent/skill_forge/skills/list`
`/api/agent/skills/executable/list`
`/api/agent/history`
`/api/agent/sessions`
`/api/agent/session-graph/status`
`/api/agent/session-graph/authority`
`/api/agent/session-graph/sessions`
`/api/agent/session-graph/events`
`/api/agent/session-graph/search`
`/api/agent/session-graph/lineage`
`/api/agent/session-graph/children`
`/api/agent/session-graph/context`
`/api/agent/hindsight/status`
`/api/agent/hindsight/records`
`/api/agent/hindsight/search`
`/api/agent/hindsight/relations`
`/api/agent/hindsight/recall`
`/api/agent/workspaces/status`
`/api/agent/workspaces/checkpoints`
`/api/agent/workspaces/experiments`
`/api/agent/control-plane`
`/api/agent/kill_switches`
`/api/agent/tools`
`/api/agent/slash/list`
`/api/agent/self_improve/status`
`/api/agent/artifact`
`/api/agent/artifact/inspect`
`/api/agent/config`
`/api/agent/embeddings`
`/api/agent/gates`
`/api/agent/gates/stream`
`/api/agent/plugins`
`/api/agent/models`
`/api/agent/feedback`
`/api/agent/profiles` and `/api/agent/profiles/`
`/api/agent/tool-formats`
`/api/agent/tool-format-memory`
`/api/agent/memory/blocks`
`/api/agent/memory/blocks/`
`/api/agent/memory/blocks/export`
`/api/agent/memory/blocks/by_id/`
`/api/agent/memory/compiled`
`/api/agent/memory/knowledge`
`/api/agent/memory/episodes`
`/api/agent/tools/performance`
`/api/events/stream`

### POST

`/api/agent/chat`
`/api/agent/operations`
`/api/agent/cancel`
`/api/agent/skill_forge/skills/quality`
`/api/agent/skill_forge/skills/status`
`/api/agent/skills/executable/status`
`/api/agent/web-adapters/derive`
`/api/agent/web-adapters/status`
`/api/agent/self_improve/run`
`/api/agent/benchmark/seed`
`/api/agent/benchmark/run`
`/api/agent/sessions`
`/api/agent/session-graph/sessions`
`/api/agent/session-graph/authority`
`/api/agent/hindsight`
`/api/agent/workspaces`
`/api/agent/control-plane`
`/api/agent/sessions/delete`
`/api/agent/kill_switches/set`
`/api/agent/config`
`/api/agent/embeddings`
`/api/agent/gate`
`/api/agent/plugins`
`/api/agent/feedback`
`/api/agent/profiles`
`/api/agent/tool/call`
`/api/agent/tool-format-memory/forget`
`/api/agent/memory/blocks`
`/api/agent/memory/blocks/delete`
`/api/agent/memory/knowledge`
`/api/agent/episodes/from_claude_code`
`/api/agent/rag/gc`
`/api/agent/tools/optimize`
`/api/agent/prm/train`
`/api/agent/prm/activate`
`/api/agent/lora/prepare-data`
`/api/agent/lora/register`
`/api/agent/lora/ab-test`
`/api/agent/lora/activate`
`/api/agent/tot/run`
`/api/agent/blackboard/run`
`/api/agent/leadteam/run`
`/api/agent/skill_forge/run`
`/api/agent/dual_system/run`
`/api/agent/triad/run`
`/api/agent/committee/run`
`/api/agent/debate/run`
`/api/agent/skill_library/search`
`/api/agent/skill_library/reindex`

## `bridge.py` itself

`GET /api/capabilities` (peer contract). Also `POST /api/chat` as a
generation alias listed in that contract.

No DELETE/PUT verb on the bridge — delete-style agent ops are POST.

gRPC (`proto/agent.proto`) is a separate transport: Status, streaming Chat,
Cancel, list sessions/profiles/tools. Not HTTP.

MCP: `python -m agent.agent_mcp_server` (stdio, 8 meta-tools);
`python -m agent.native_delegation_mcp_server` (Codex/Grok helper).
