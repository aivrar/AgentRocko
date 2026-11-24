# A03 One model call: routes, endpoints, providers

Scope: `src/agent_rocko`, 41 files, about 19,000 lines. All paths below are relative to `E:\AgentRocko`. Written by reading the code; anything not opened is marked "(from name)" or "(from docstring)".

## In one paragraph

When AR needs a model to answer, this area picks which route carries the call, sends it, watches it while it runs, decides whether it failed, and what to do about a failure. A "route" is one way to reach one model: a saved hosted endpoint (`endpoint:<name>`, an OpenAI-compatible web API such as DeepSeek, Groq or Gemini), a command-line tool login (`model-route:cli/...`), or a local model (`model-route:lmstudio/...`, an owned llama server). The hard parts live here: the HTTP adapter that talks to hosted APIs (`model_provider.py`), the live watch that ends a stalled call (`model_call_watch.py`), the saved "this login is cooling or out" memory (`model_route_cooling.py`), the retry and backup tables (`model_failure_steps.py`, `backup_order.py`, `chat_model_backup.py`), the per-route line that limits concurrent calls (`route_call_line.py`), what AR has learned about each route's limits (`route_limits.py`, `route_tools.py`, `model_request_context.py`), and the screens' back end for adding hosted endpoints, keys, model lists and connection checks. The CLI-tool and local-model adapters are other workers' areas; they share this area's contracts (`ModelRoute`, `ModelRequest`, `ModelProviderError`, `CallWatch`, the cooling record).

## How it works

Path 1, one hosted call, in the order it happens (details with line numbers in "The life of one call" below):

1. At start, `cli.py:2160` builds `EndpointConfigurationManager`; `load_pool()` (`endpoint_configuration_service.py:100`) builds an `EndpointModelPool` (`endpoint_model_pool.py:179`) from the saved routes in `state/settings/endpoints.sqlite3`. Each route gets an `OpenAICompatibleModelAdapter` (`model_provider.py:1000`) wrapped in a `_PoolExecutor` (`endpoint_model_pool.py:299`). `cli.py:2526` hands the pool to the route resolver.
2. A chat or workflow step names a route reference. `ProductionModelRouteExecutionResolver.resolve` (`model_route_execution.py:332`) turns the reference into an executor by its prefix (`endpoint:`, `model-route:cli/`, `model-route:lmstudio/`, `model-route:on-demand/`, else the local-model fleet).
3. The call passes the resource broker (`resource_governed_execution.py:644`), then the route's own line (`route_call_line.py:87`), then `_PoolExecutor._enter` (`endpoint_model_pool.py:360`), which refuses a route in its 429 cooldown or at capacity.
4. `OpenAICompatibleModelAdapter.execute` (`model_provider.py:1184`) checks the account balance where the provider offers one, forces streaming so the watch can see progress, starts a `CallWatch` and an `HTTPExecutionControl`, fits the request to the route's context window, and sends `POST /chat/completions` (`model_provider.py:1452`).
5. While the answer streams, every stream event tells the watch "thinking" or "writing"; every 20 ms I/O wait asks the watch whether a limit was hit (`model_http_control.py:45`).
6. Whatever happens, the `finally` block (`model_provider.py:1256`) writes the call's records and tells `model_route_cooling.note_call` how it ended.

Path 2, a failure:

1. The error carries a code and, for HTTP, a status. `next_step` (`model_failure_steps.py:62`) is the one table: "retry" the same route, "fallback" to another, or stop.
2. `note_call` (`model_route_cooling.py:550`) marks the login or model cooling or out, and saves the mark.
3. A chat turn with tools may retry once inside the turn (`mediated_model_tools.py:4783`); a failed chat turn gets a backup turn on another route (`chat_model_backup.py:398`); a failed workflow step is re-planned by `workflow_failure_recovery.py` (another area) using this area's `select_model_route`, `backup_order` and `model_failure_steps`.

Path 3, setting up a hosted endpoint:

1. `endpoints.chat_keys` (`endpoint_key_intake.py:11`) takes keys out of a pasted message into the encrypted vault (`provider_credentials.py`); the model never sees the key.
2. `endpoints.models` (`endpoint_model_discovery.py:192`) lists the models the endpoint advertises; `endpoints.check` (`endpoint_connection_check.py:71`) sends up to 3 tiny real calls to prove the key and model work.
3. `endpoints.save` (`endpoint_configuration_service.py:248`, store in `endpoint_configuration.py:141`) saves routes with a revision check. A new remote HTTPS route goes live at once (`_activate_saved_additions`, line 136); anything else waits for a restart.

## Where to start reading

- `src/agent_rocko/model_provider.py:1000`, `OpenAICompatibleModelAdapter` (`execute` at 1184, `_execute` at 1281). The only code that really talks to a hosted API; read first.
- `src/agent_rocko/endpoint_model_pool.py:299`, `_PoolExecutor`. How one saved route holds its slots, its line and its 429 cooldown.
- `src/agent_rocko/model_route_execution.py:332`, `resolve`. Where a route reference becomes an executor; shows the hand-over to CLI, LM Studio and local fleets.
- `src/agent_rocko/model_call_watch.py:215`, `CallWatch`, and the three limit sets at lines 39 to 41. What "stalled" means.
- `src/agent_rocko/model_failure_steps.py:62`, `next_step`. The retry, fallback and stop table for workflows and chats.
- `src/agent_rocko/model_route_cooling.py:550`, `note_call`, and `_mark` at 361. How a failure becomes a saved wait.
- `src/agent_rocko/chat_model_backup.py:218`, `next_route`, and `after_failure` at 398. How a failed chat moves to the next route.
- `src/agent_rocko/endpoint_configuration_service.py:285`, `handle_endpoint_configuration`. Every `endpoints.*` action the Connections page and an agent can ask for.

## Every file

### The call itself

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/model_provider.py` | 2099 | The shared contract for every model call (`ModelRoute`, `ModelRequest`, `ModelExecutionResult`, `ModelProviderError`, size limits) and the one hosted/local HTTP adapter, `OpenAICompatibleModelAdapter`: encoding, streaming read, 429 retry, refusal learning, records after the call. Imported by 79 files. |
| `src/agent_rocko/model_http_control.py` | 202 | One HTTP exchange's deadline, cancellable socket reads in 20 ms steps, DNS and TLS under the deadline. No worker thread, no retry policy. It asks the call watch whether to stop. |
| `src/agent_rocko/model_call_watch.py` | 326 | `CallWatch`: tracks a running call (starting, thinking, writing, quiet), raises `timeout` with a `watch_reason` when a limit is hit; also the helper that writes the `model_call.watched`, `model_route.marked` and other step rows to AR's operation log. |
| `src/agent_rocko/model_request_context.py` | 340 | Builds the exact request body bytes, estimates context use (bytes divided by 3, plus overhead), and keeps what refusals taught: no-stream routes, no-JSON-with-tools routes, learned context windows and token-per-minute ceilings. |
| `src/agent_rocko/model_context_budget.py` | 266 | One place that works out a route's context limit: the smaller of the typed setting, the route's reported window and a refusal-learned window; also the per-turn counted-request budget. |
| `src/agent_rocko/model_thinking.py` | 453 | For local models only: probes which request field turns thinking off, keeps each local route's observed speed and thinking, and derives the call watch's local limits from them. |
| `src/agent_rocko/model_tool_contracts.py` | 271 | Provider-neutral tool definitions and tool calls with size bounds (32 calls, 128 definitions, 64 KiB arguments and schema). |
| `src/agent_rocko/model_reply_budget.py` | 35 | Advisory warning when a reply used 90 percent or more of its token allowance or was cut. Changes nothing. |
| `src/agent_rocko/model_cancellation.py` | 126 | Combines stop signals (a person's Stop, host shutdown, workflow and application deadlines) and keeps the true cause so a shutdown is never recorded as a Stop. |
| `src/agent_rocko/route_call_line.py` | 174 | The line in front of each route: a free slot is used at once, otherwise calls wait in order, interactive before batch. Has no time limit of its own; Stop, shutdown or the lease end a wait. |
| `src/agent_rocko/model_harness_runtime.py` | 5960 | The chat/analysis runtime ("H1"): runs a chat turn (`_chat_locked` 3520, `_run_chat_turn_body` 4134), calls the model through `_execute_model` (1110), saves `model.execution.*` events, sizes replies. Only part of this file is about the call; the rest is session policy, repository analysis and routing rebinds. |

### Choosing and switching routes

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/model_route_execution.py` | 402 | `ProductionModelRouteExecutionResolver`: lists every configured route from every owner, combines their statuses, overlays cooling marks (`overlay`), and resolves a route reference to an executor. |
| `src/agent_rocko/model_route_selection.py` | 200 | `select_model_route`: from an explicit candidate list, picks the first free route, else the shortest line, and keeps why each other one lost. Never executes, loads or probes. Also `require_agent_tool_support`. |
| `src/agent_rocko/model_route_switching.py` | 274 | Saves a chat agent's route choice for its next requests and pins each in-flight request to the exact route it started on (`chat.model_route.selected` event); rules for who may move whom. |
| `src/agent_rocko/backup_order.py` | 362 | The person's one backup order (preset or custom list: cli, paid, unlabelled, free, local, a named route, `wait_cli:N`) read live from settings, and the optional wait for a held CLI login. |
| `src/agent_rocko/chat_model_backup.py` | 500 | When a chat turn's model fails, picks the next route, saves a `chat.model_backup.requested` event and runs a new turn on it that inherits the failed turn's permission and what is left of its limits. Also `steer`, which avoids a route known to be held before the call. |
| `src/agent_rocko/recorded_model_identity.py` | 168 | Reads, from saved events, which route actually authored a finished attempt, for review independence checks in workflows. |

### Failure, cooling, limits and records

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/model_failure_steps.py` | 82 | The one table: which error codes retry the same route, fall back, or stop; the narrower chat list; which failures count against a route; the free-route rule (backup, never retry). |
| `src/agent_rocko/model_route_cooling.py` | 790 | Saved, restart-proof record of which logins or models are cooling or out, until when, with growing waits and provider-given reset times; file-locked across processes. |
| `src/agent_rocko/account_facts.py` | 553 | Saved account facts: DeepSeek balance (read before calls, after a 402), Claude/Codex/Grok rate-limit facts, plain-words notes and the "pace" read used to spread CLI work. |
| `src/agent_rocko/endpoint_quota.py` | 70 | Reads `x-ratelimit-*` and `Retry-After` headers into a small record, and turns them into "seconds until a refused call can pass". |
| `src/agent_rocko/route_limits.py` | 330 | Saved per-route limits in `gateway/route-limits.json`: windows a CLI reported, windows and token-per-minute ceilings a refusal taught, last model that answered (`route-models.json`). Capped at 64 entries. |
| `src/agent_rocko/route_tools.py` | 221 | Saved "does this route's model take tool calls" answers, thinking verdicts and local route facts in `gateway/route-tools.json`. Own cap of 256 entries. |
| `src/agent_rocko/model_call_record.py` | 537 | Background SQLite record of every model call and workflow step (timings, outcome) used to derive learned step and job allowances; the per-call "shadow stop" is stored but not enforced. |
| `src/agent_rocko/failure_mark.py` | 122 | Marks an error object once its failure row is written so outer layers do not count the same failure twice. |
| `src/agent_rocko/provider_failure_receipts.py` | 130 | A closed list of failure codes and the small saved "failure receipt" workflows use to rebuild a failure after a restart. |
| `src/agent_rocko/typed_failure_facts.py` | 152 | Fixed-shape facts a tool refusal carries (next step, stop, argument type), never read from message wording. About tool refusals, not model calls (misfiled, see below). |

### Hosted endpoints, keys and discovery

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/endpoint_model_pool.py` | 385 | `EndpointModelPool`: one adapter and one `_PoolExecutor` per saved route, with capacity, line and 429 cooldown; `EndpointTransportOwner` for the Windows loopback bridge; live append of new HTTPS routes. |
| `src/agent_rocko/endpoint_configuration.py` | 306 | `EndpointConfigurationStore` (SQLite `state/settings/endpoints.sqlite3`, revision check, replayable commands) and route validation (up to 32 routes). |
| `src/agent_rocko/endpoint_configuration_service.py` | 442 | `EndpointConfigurationManager` and `handle_endpoint_configuration`: every `endpoints.*` action (status, save, update, remove, credential save/remove, harness settings, models, check, chat keys, guardian options). |
| `src/agent_rocko/endpoint_connection_check.py` | 258 | Bounded real check of a hosted connection: lists models, reads the balance, sends up to 3 tiny calls, returns a plain diagnosis. Saves nothing. |
| `src/agent_rocko/endpoint_model_discovery.py` | 267 | Reads the model list an endpoint advertises (up to 16 pages, 2 MiB) in four dialects, keeps tool-calling flags and advertised windows. |
| `src/agent_rocko/endpoint_key_intake.py` | 120 | Moves API keys out of a pasted chat message or a named keys file into the vault and rewrites the message so the model never sees them. |
| `src/agent_rocko/endpoint_account_balance.py` | 78 | Reads DeepSeek's `/user/balance` (only that provider, only its official origin, 3 s). |
| `src/agent_rocko/hosted_providers.py` | 147 | The built-in list of 12 hosted providers (base URL, key variable, usage page) and the model-list dialects for Gemini, Cohere and Cloudflare. |
| `src/agent_rocko/provider_credentials.py` | 499 | The encrypted key vault (`provider-vault.enc` with its AES key file beside it), keyed by `provider:nickname`, bound to a base URL; up to 128 keys. |

### Other files in this share

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/openai_compatibility.py` | 1424 | The inbound direction: AR acts as an OpenAI-compatible server (`/v1/models`, `/v1/chat/completions`) for outside apps, through the remote-ingress authority. Wired in `served_ui.py:924`. Not part of AR calling a model. |
| `src/agent_rocko/corrective_tool_schema.py` | 49 | After an effect-free "invalid arguments" refusal of the orchestrator tool, suggests the schema of `create` or `create_workflow`. About tool mediation (misfiled). |
| `src/agent_rocko/minimax_content.py` | 44 | Whether the MiniMax music engine's files are installed. Used by `runtime_supervisor.py` and `omni_runtime_supervisor.py`; creative engine (misfiled). |
| `src/agent_rocko/minimax_memory.py` | 121 | Header-only memory estimate for loading MiniMax. Used by `runtime_supervisor.py`; creative engine (misfiled). |
| `src/agent_rocko/tqllm_tool_ids.py` | 42 | Source patch that gives the bundled tqLLM server unique tool-call ids. Used by `tqllm_release_preparation.py`; local-engine build prep (misfiled). |

## Connections

- Called by:
  - `orchestrator_fabric.py`: chat turns (`resolver.resolve` at 904, `chat_backups.steer` at 5284 and 5570, `pin_request_executor` at 5368 and 5623, `chat_backups.after_failure` at 5464 and 5730).
  - `mediated_model_tools.py`: tool-using turns (`provider.execute` at 4021, cooling at 4762 to 4782, in-turn retry at 4783 to 4807).
  - `workflow_failure_recovery.py`: `select_model_route`, `backup_order`, `model_failure_steps`, `model_route_cooling`, `provider_failure_receipts`, `recorded_model_identity`. `orchestration_workflow.py` and `orchestrator_fabric.py` also read `recorded_model_identity` (`orchestration_workflow.py:1617`, `orchestrator_fabric.py:7478`).
  - `harness_bootstrap.py:635` to `647`: at start hands over the operation log, the cooling file, the limits root, the account-facts file and the call-record file; builds env-configured adapters (`_adapter`, 328).
  - `cli.py:2160` to `2191` and `2526`: builds the endpoint manager and pool and gives it to the resolver.
  - `harness_application_services.py:750` to `818`: the `models.inference` service calls `runtime.infer`; `openai_compatibility.py` calls that service.
  - `harness_settings.py`: imports `ROUTE_WAIT_SETTINGS` and `backup_order.parse`; exports settings to environment variables read here.
  - CLI, local and LM Studio code reuse this area's pieces: `native_cli_provider.py`, `claude_sdk_provider.py`, `cli_job_runner.py`, `cli_job_fabric.py`, `gateway_cli_routes.py`, `cli_route_spread.py`, `cli_usage_read.py` (cooling, account facts, route limits, call watch, call record); `lm_studio_lifecycle.py`, `inference_model_fleet.py`, `inference_model_worker.py`, `on_demand_models.py` (`RouteCallLine`, `route_tools`, `route_limits`, `model_request_context`).
- Calls: `bounded_json`, `log_failure_note` and `log_failure` (every "can't fail the call" write), `harness_settings` (live `backup_order`, local worker thinking), `harness_event_store`, `chat_activity`, `step_lease`, `person_clock`, `operation_debug_log`, `native_cli_runtime.write_document` (used by `route_limits.py`), `native_cli_error_text.save_error_body` (error bodies of refused calls), `model_images`, `lm_studio_transport.LMStudioWindowsBridge` (Windows loopback relay), `resource_governed_execution` and `resource_contracts` (connection check admission), `hugging_face_access.require_local_ui`, `guardian_options`, `task_execution_authorization`.
- Runs as: in the main AR server process inside the distro. File locks use `fcntl`, which exists only on Linux (`model_route_cooling.py:251`, `account_facts.py:177`, `route_limits.py:101`); on Windows source tests they fall back to the process lock or write nothing. Background threads: the call-record writer (`model_call_record.py:177`), route-facts writers (`model_thinking.py:370`), chat backup threads (`chat_model_backup.py:478`), network probe threads (`host_network_wait.py:78`). A Windows-hosted loopback endpoint is reached through an owned Windows helper process (`EndpointTransportOwner`).

### Where this area hands over to the others

- Command-line tools (CLI): `model_route_execution.py:354` hands `model-route:cli/...` to `gateway_cli_routes.py` (its own `RouteCallLine` at line 329; `PREFIX` at 21). The CLI adapters (`native_cli_provider.py`, `claude_sdk_provider.py`) use this area's `CallWatch` (`CLI_LIMITS`, `native_cli_provider.py:2205`), cooling record, account facts and call record. `backup_order.group` (`backup_order.py:144`) names them the `cli` group.
- Local models: `model_route_execution.py:364` (LM Studio via `lm_studio_lifecycle`), `:339` (on-demand models) and `:371` to `385` (owned llama servers via `inference_model_fleet`, executor class `_FleetModelExecutor` at 87). Their HTTP still goes through `OpenAICompatibleModelAdapter` with `privacy` local-only, so `model_provider.py:1196` picks `LOCAL_LIMITS` and `_local_limits` (1093) adapts them from `model_thinking.py`.
- Harness: the resource broker (`global_resource_*`, `resource_governed_execution.py`) admits each call before it reaches the adapter; tool turns, workflow recovery planning and step budgets sit in `mediated_model_tools.py`, `workflow_failure_recovery.py`, `orchestrator_fabric.py` (`step_task_budget` at 480).

## The life of one call

One hosted call on a saved `endpoint:` route, from a chat turn. Workflow steps follow the same steps 3 to 9; they differ in how the route is chosen and in step 8.

1. Setup (once, at start). `cli.py:2160` to `2167` creates the manager and loads the pool; `endpoint_model_pool.py:193` to `216` reads each saved route and its key (`credentials.get_for_endpoint`, line 203) and builds the adapter. A free or trial route gets `max_rate_limit_retries = 0` (lines 208 to 209). The primary route's timeout is capped by the global model timeout (`endpoint_configuration_service.py:109`, `endpoint_model_pool.py:215`).
2. Route selection. The agent's saved `model_route_ref` is applied by `request_capsule` (`model_route_switching.py:44`; a saved pin for this request wins). `chat_backups.steer` (`chat_model_backup.py:293`) swaps in another route first if the agent's route is held now (`cooling_left`, line 313); it picks the next route with `next_route` (218), which uses the backup order (`backup_order.saved`, `backup_order.py:101`) and `select_model_route` (`model_route_selection.py:81`). `resolve` (`model_route_execution.py:332`) returns `_ExternalModelExecutor(endpoint_pool.executor(ref))` for an `endpoint:` reference (line 359). `pin_request_executor` (`model_route_switching.py:94`) saves exactly which route and which context limits this request started with; `verify_request_executor` (87) later refuses to resume it if the route changed or its limit narrowed. A workflow step instead refuses to start on a login marked out (`model_harness_runtime.py:186`, called at 1863) and leaves choice to workflow recovery.
3. Admission. `_run_chat_turn_body` (`model_harness_runtime.py:4134`) calls `_execute_model` (1110), which sends the call to the resource governor (line 1183). The broker admits the call (`resource_governed_execution.py:644`), then `_execute_bound_model` (677) runs `executor.execute` inside `route_call_class` (715 to 732), which tells the line whether the call is interactive or batch. A tool-using turn does the same at `mediated_model_tools.py:4008` to `4023`.
4. The route's line. `_PoolExecutor.execute` (`endpoint_model_pool.py:344`) wraps the call in `call_through_outage` (`host_network_wait.py:153`) and `RouteCallLine.attempt` (`route_call_line.py:87`). The line lets a call in when a slot is free, the route is not cooling, and its turn has come; `_enter` (`endpoint_model_pool.py:360`) rechecks the cooldown and capacity under its lock. A waiting call leaves as "busy" if its resource lease would end before the wait plus the call could finish (`route_call_line.py:149` to `155`).
5. The request. `OpenAICompatibleModelAdapter.execute` (`model_provider.py:1184`): refuse before sending when a DeepSeek balance reads zero (`account_facts.check_before_call`, 1193); send a non-streaming request as streaming (`wire_request`, `model_request_context.py:332`); create `CallWatch(HOSTED_LIMITS)` (1223) and `HTTPExecutionControl(timeout_seconds)` (1229). `_execute` (1281) checks the request against the route's context ceiling (1324 to 1339, using a local token counter when one exists, else bytes divided by 3), connects over HTTPS with the key as a Bearer header (1385 to 1399, 1452). A 429 is retried inside the adapter up to `max_rate_limit_retries` times, with a delay of 0.5 s doubling, or the server's Retry-After if it is 10 s or less and fits the deadline (1450 to 1498).
6. The live watch. `_read_stream` (1707) calls `watch.thinking()` (1897) or `watch.writing()` (1911) as events arrive; response headers call `watch.alive()` (1456), which proves the connection only. Every 20 ms the control calls `CallWatch.check` (`model_http_control.py:45` to `53`, `model_call_watch.py:288`), which raises `ModelProviderError("timeout")` carrying `watch_reason` `no_start` (nothing in 30 s), `gone_quiet` (no event for 120 s) or, where enabled, `thinking_too_long` or `thinking_used_reply`. The route's `timeout_seconds` is only a backstop for a call with no text yet (`past_backstop`, `model_call_watch.py:269`); once text flows, only quiet or the turn's own budget ends the call.
7. What counts as a failure. A non-2xx status: the body goes to the operator file (1502), `learn_refusal` (`model_request_context.py:217`) reads a context-window, stream or JSON-with-tools refusal, and a refusal that names a changed request shape re-sends once (`_SendChanged`, 1510 and 1231); a context refusal becomes `context_budget_exhausted` (1512 to 1526); any other becomes `upstream_status` with the status (1527 to 1537), 429 with the provider's reset time. DNS failure is `name_resolution_failed` (1562), other socket errors `transport_error` (1568), a stream that ends before `[DONE]` is `truncated_response` (1977), bad JSON is `invalid_response`, an unwanted non-JSON reply is `invalid_json_output`, and `finish_reason` of `length` is `output_budget_exhausted` (`model_harness_runtime.py:1262`).
8. Retry. Four layers, from inside out. (a) In the adapter: 429 only (step 5). (b) Network outage: if nothing arrived and the host cannot reach the network, wait and re-send the same request for up to the person's wait (default 180 s, maximum 900) instead of failing over (`host_network_wait.py:153` to `214`). (c) In a tool turn: one retry of the exact failed exchange for the codes in `chat_may_retry` (`model_failure_steps.py:79`) and up to 4 waits for a rate limit (`mediated_model_tools.py:102`, `4783` to `4807`), plus one response-format correction (4812). A route that lost more time failing than working is cooled as "unreliable" and the step leaves it (4764 to 4782). (d) In a workflow: `next_step` returns "retry" for the codes in `RETRY` and for HTTP 408, 429, 500, 502, 503, 504, 529 (`model_failure_steps.py:9` and `46`); recovery retries the same route once unless it is free or trial (`workflow_failure_recovery.py:1129` to `1132`), and after a timeout or on a free route tries every other route first (`try_next_route_first`, line 73).
9. Cooling. `note_call` runs after every call (`model_provider.py:1273` to `1279`; a 402 first reads the balance, 1276). `model_route_cooling.py:550`: a 429 marks that endpoint's model cooling until the provider's reset, else a wait that starts at 30 s and doubles up to 3600 s (lines 573 to 578, `cool` at 449); 401, 402, 403 or `provider_account_unavailable` marks the login out for an hour, doubling to a day (583 to 586); two failures within 300 s mark it cooling for 300 s (587 to 596). A mark ends when its time passes or a call that started after it works (`_clear_since`, 538). Marks are saved to `state/harness/route-state.json` and shown on route rows (`overlay`, 771), which makes `select_model_route` skip the route as `rate_limited` (`model_route_selection.py:165`). The pool also keeps its own in-memory cooldown per route after a 429 (`endpoint_model_pool.py:370` to `380`).
10. Backup. A failed chat turn reaches `chat_backups.after_failure` (`chat_model_backup.py:398`). `_prepare` (330) skips if the error code is a stop code, the turn was cancelled, a newer message exists, the backup chain reached 16, or too little of the turn's time, turns or tool calls is left. Otherwise it saves a `chat.model_backup.requested` event naming the next route and `_start` (444) runs a new turn on that route in a thread (`fabric.notify`, 458). Workflow steps are re-planned in `workflow_failure_recovery.py:1067` to `1280`: candidates are the same route once, named backups, then the pool in backup-order, narrowed to 8, then `select_model_route`.
11. The record. For the call: `model_call.watched` row (`model_call_watch.py:63`, not durable), a row in `state/harness/model-call-record.sqlite3` (`model_call_record.note`, 376), `model_route.marked` rows when a mark is set or cleared (durable, `model_call_watch.py:133`), and for chat the saved events `model.execution.started` (`model_harness_runtime.py:3670`), `model.execution.completed` or `.failed` (4242 and 4359), `.resource-admitted` (1167) and `.output-exhausted` (1288), plus the pin `chat.model_route.selected` (`model_route_switching.py:14`). A refused non-2xx body goes to `native-cli-errors.jsonl` in the log root (`native_cli_error_text.py:15`, from a call at `model_provider.py:1502`).

## Limits and where they come from

Kind: **fixed** means a number in the code; **setting** means the person can change it (or an environment variable exports it); **run time** means AR finds or learns it while running.

### Time limits

| Limit | Value | Where | Kind |
|---|---|---|---|
| Hosted call: nothing started | 30 s | `model_call_watch.py:40` (`HOSTED_LIMITS.first_event`) | fixed |
| Hosted call: quiet gap | 120 s | `model_call_watch.py:40` | fixed |
| Hosted call: thinking limit | 200 s; only lengthens the backstop, `stop_thinking` is off | `model_call_watch.py:40`, `:269` | fixed |
| CLI call limits | 120 s start, 120 s quiet, 200 s thinking | `model_call_watch.py:39` | fixed |
| Local call limits | no start limit, 120 s quiet; then adapted per route | `model_call_watch.py:41`, `model_thinking.py:404` | fixed start, then run time |
| Local start limit once a route is known | 3 times its longest first event, scaled by prompt size, never under 30 s | `model_thinking.py:417` | run time |
| Local quiet limit once known | 10 times its longest pause, at least the time to write the reply at its learned rate, never under 30 s, never above 120 s | `model_thinking.py:421` | run time |
| Route call timeout (backstop while no text) | 120 s default, 0.1 to 3600 | `model_provider.py:1011`, `:1028`; per route `endpoint_configuration.py:75`, `:81` | setting |
| Global model timeout | 120 s default, 1 to 3600; caps the primary route and every role | `harness_bootstrap.py:608`, `:446`, `harness_settings.py:487`; `endpoint_model_pool.py:215` | setting |
| Resource lease must exceed timeout | by at least 5 s | `harness_bootstrap.py:670` | fixed |
| Provider 429 retry delay | 0.5 s doubling; Retry-After used only if 10 s or less | `model_provider.py:1462`, `:1475` | fixed |
| Pool 429 cooldown with no Retry-After | 30 s | `endpoint_model_pool.py:373` | fixed |
| Rate-limit mark: first wait, cap | 30 s, 3600 s | `model_route_cooling.py:44`, `:45`, `:53`, `:54` | setting |
| Out mark: first wait, cap | 3600 s, 86400 s | `model_route_cooling.py:43`, `:46`, `:55`, `:56` | setting |
| Longest provider reset honoured | 7 days (1 to 31) | `model_route_cooling.py:47`, `:57` | setting |
| Two failures in a row | flat 300 s wait; window 300 s | `model_route_cooling.py:42`, `:62` | fixed |
| Route lost more than it worked | leave when lost time exceeds 100 percent of worked time (0 means never) | `model_route_cooling.py:59` | setting |
| Balance recheck | 600 s (60 to 86400); one try per period; check itself 3 s | `model_route_cooling.py:52`, `account_facts.py:30`, `endpoint_account_balance.py:27` | setting; 3 s fixed |
| Network outage wait | 180 s default, 0 to 900; probe 4 s; back-off 2, 4, 8, 15 s | `host_network_wait.py:20` to `24`, `harness_settings.py:359` | setting; rest fixed |
| Backup order wait for a CLI login | 10 minutes in presets, 1 to 60 | `backup_order.py:40`, `:41` | setting |
| A wait whose call never came ends | 60 s after its end | `backup_order.py:245` | fixed |
| Chat backup waiting in line | polls every 10 s until the failed turn's budget runs out | `chat_model_backup.py:31`, `:455` | fixed poll |
| Minimum a backup turn needs left | 120 s, 2 turns, 1 tool call | `chat_model_backup.py:29` | fixed |
| Connection check | 15 s per call, 45 s in all, 3 attempts | `endpoint_connection_check.py:17` to `19` | fixed |
| Model list read | 10 s, 16 pages | `endpoint_model_discovery.py:22`, `:233` | fixed |
| Local prompt token count | 5 s | `model_provider.py:1178`, `:1330`; `model_context_budget.py:128` | fixed |
| File lock wait (cooling, account facts) | 2 s | `model_route_cooling.py:98`, `account_facts.py:48` | fixed |
| Chat send waits for its session | 30 s | `model_harness_runtime.py:147` | fixed |
| Workflow step allowance | 600 s start; after 30 samples, 90th percentile times 1.25; day cap | `orchestrator_fabric.py:456`, `:457`, `model_call_record.py:456` | start fixed, then run time |
| Learned job windows | start value, then 5 jobs times 3, then learned from 30 | `model_call_record.py:44`, `:45`, `:43`, `:129` | run time |
| Chat turn budget ceiling | 1740 s (outside this area) | `mediated_model_tools.py:96` | fixed |

### Context windows and sizes

| Limit | Value | Where | Kind |
|---|---|---|---|
| Route context window (hosted) | typed per route, 512 to 2,097,152; required when saving | `endpoint_configuration.py:76` | setting |
| Adapter default context | 32,768 | `model_provider.py:1012` | fixed |
| Env-configured role default context | 32,768 | `harness_bootstrap.py:179` | fixed (setting) |
| Window learned from a refusal | lowers the ceiling for that route and model; saved | `model_request_context.py:200`, `:238`; `route_limits.py:212` | run time |
| Window from a provider's model list | replaces a refusal-learned one | `endpoint_model_discovery.py:157`, `model_request_context.py:152` | run time |
| Tokens-per-minute ceiling | taken from a 413 refusal text; saved | `model_request_context.py:224` to `237` | run time |
| Context estimate | bytes divided by 3, plus reply, plus 512 overhead | `model_request_context.py:14`, `:329` | fixed |
| Minimum context for a backup route | 32,768 | `chat_model_backup.py:30`, `workflow_failure_recovery.py:27` | fixed (workflow plan can set it) |
| Reply size default and fit | 4096 tokens; at most 12,288 (48 KiB divided by 4); request cap 32,768 | `model_harness_runtime.py:153`, `:156`, `:157` | fixed |
| DeepSeek thinking reserve | 12,288 tokens added to the reply | `model_provider.py:1083` | fixed |
| Chat reply ceiling | optional, 1 to 32,768 | `harness_settings.py:482` | setting |
| Request, response, content, message, line, events | 1 MiB, 8 MiB, 1 MiB chars, 256 KiB chars, 256 KiB, 100,000 | `model_provider.py:41` to `47` | fixed |
| Messages, images, output tokens per request | 256, 2, 32,768 | `model_provider.py:308`, `:310`, `:316` | fixed |
| Tool limits | 32 calls, 128 definitions, 64 KiB arguments and schema | `model_tool_contracts.py:15` to `20` | fixed |
| Counted-request memo | 256 counts per turn, 64 live counts | `model_context_budget.py:97`, `:137` | fixed |

### Retry and count limits

| Limit | Value | Where | Kind |
|---|---|---|---|
| In-adapter 429 retries | 2 default, 0 to 3; 0 for free and trial routes | `model_provider.py:1013`, `:1041`, `endpoint_model_pool.py:208` | fixed default; per-route label |
| Tool turn: transient retry, format correction, empty-reply retry | 1 each | `mediated_model_tools.py:1341` to `1343` | fixed |
| Tool turn: rate-limit waits in a row | 4 | `mediated_model_tools.py:102` | fixed |
| Workflow retry on the same route | once, if `retry_once` (default true) and not free or trial | `workflow_failure_recovery.py:27`, `:1129` | plan setting |
| Workflow repair rounds | no cap by default; storage guard 16 | `orchestration_workflow_journal.py:17`, `:53` | setting, fixed guard |
| Workflow pool routes tried | 8 (plus a chosen wait: 9); 16 candidates | `workflow_failure_recovery.py:992` to `994`, `:1209` | fixed |
| Chat backup chain | 16 | `chat_model_backup.py:28` | fixed |
| Route selection | 16 candidates, 128 inventory rows, capacity up to 128 | `model_route_selection.py:15`, `:90`, `:141` | fixed |
| Backup order | 16 entries, one wait; remembers 1024 waits | `backup_order.py:51`, `:96`, `:259` | fixed |
| Connection check attempts | 3 | `endpoint_connection_check.py:17` | fixed |
| Cooling strike count | 32 | `model_route_cooling.py:61` | fixed |

### Concurrency

| Limit | Value | Where | Kind |
|---|---|---|---|
| Per-route capacity (calls at once) | 1 default, 1 to 64 | `endpoint_configuration.py:74`, `:78`; env role `harness_bootstrap.py:167` | setting |
| Provider slots (resource broker) | per provider; a route needs at least 1 | `endpoint_model_pool.py:196`, `harness_settings.py:639` | setting |
| Background slots | 1 default, 1 to 63 | `harness_settings.py:263`, `:640` | setting |
| Saved routes | 32; transports 33 (32 plus one discovery) | `endpoint_configuration.py:22`, `endpoint_model_pool.py:111` | fixed |
| One connection check, one discovery at a time | 1 | `endpoint_configuration_service.py:39` and `endpoint_connection_check.py:99` (`_connection_check_lock`), `endpoint_model_pool.py:127` | fixed |
| Line wake-up tick | 0.25 s | `route_call_line.py:24` | fixed |
| Saved route file; keys; vault | 128 KiB; 128 keys, 16 KiB each; 4 MiB | `endpoint_configuration.py:23`, `provider_credentials.py:31` to `33` | fixed |
| Saved limit entries | 64 windows and ceilings; 256 tool answers | `route_limits.py:24`, `route_tools.py:25` | fixed |
| Call record | 200 rows per route key, 20,000 in all, queue of 256 | `model_call_record.py:46` to `48` | fixed |
| Inbound compatibility server | body 1 MiB, 1024 models, per-request timeout header | `openai_compatibility.py:49` to `51`, `:319` | fixed; header |

## Where its data lives at run time

State root is `AR_STATE_ROOT` (default `/var/lib/agent-rocko`), log root `AR_LOG_ROOT` (default `/var/log/agent-rocko`) (`harness_bootstrap.py:614` to `625`).

- `state/settings/endpoints.sqlite3`: saved hosted routes with revisions and command receipts (`endpoint_configuration.py:145`). User data.
- `state/credentials/provider-vault.enc`, `provider-vault.key`, `provider-vault.lock` (or `AR_PROVIDER_CREDENTIAL_ROOT`): encrypted API keys and the key that decrypts them, in one folder (`provider_credentials.py:42` to `44`, `157` to `159`). User data. Not opened for this map.
- `state/harness/route-state.json` (+ `.lock`): cooling and out marks (`harness_bootstrap.py:639`). Disposable: expired marks are dropped on read.
- `state/harness/account-facts.json` (+ `.lock`): balances and limit facts (`harness_bootstrap.py:643`). Disposable.
- `state/harness/model-call-record.sqlite3`: per-call and per-step timings (`harness_bootstrap.py:647`). Tuning data; deleting it only resets learned allowances.
- `state/gateway/route-limits.json`, `route-limits.lock`, `route-models.json`, `route-tools.json`: reported and learned windows, ceilings, tool answers, thinking verdicts and local route facts (`route_limits.py:22`, `:23`, `:257`; `route_tools.py:24`). Disposable per their docstrings ("deleting it only means the next call reports it again").
- Harness event store (chat): `model.execution.*` (started, completed, failed, resource-admitted, output-exhausted), `chat.model_route.selected`, `chat.model_backup.requested` events. User data, durable.
- Operation log under the log root: `model_call.watched`, `model_route.marked`, `backup_order.wait`, `account.*`, `route_limits.learned` rows (via `model_call_watch.record_step`); `native-cli-errors.jsonl` (+ `.old`) for refused call bodies.
- Environment: `AR_HARNESS_*` exported from saved settings at start (see below).

## Settings and switches

- `AR_HARNESS_MODEL_TIMEOUT_SECONDS` (`model_timeout_seconds`, 1 to 3600): `harness_bootstrap.py:608`, `harness_settings.py:487`, `:641`.
- `AR_HARNESS_NETWORK_WAIT_SECONDS` (`network_wait_seconds`, 0 to 900): `host_network_wait.py:19`, `harness_settings.py:359`, `:660`.
- `AR_HARNESS_BACKUP_ORDER` (`backup_order`: `as_today`, `strongest_first`, `free_first`, `no_spending` or a custom list), read live from saved settings: `backup_order.py:37` to `47`, `:101`, `harness_settings.py:371`.
- `AR_HARNESS_BACKUP_HELD_PROVIDERS` (`backup_held_providers`): logins kept out of backups: `chat_model_backup.py:34`, `harness_settings.py:286`.
- `AR_HARNESS_PAID_REVIEWER_BACKUPS` (default on; paid routes right after the CLI logins for reviewers): `workflow_failure_recovery.py:22`, `:933`.
- Route wait settings: `AR_HARNESS_BALANCE_RECHECK_SECONDS`, `_RATE_WAIT_FIRST_SECONDS`, `_RATE_WAIT_CAP_SECONDS`, `_OUT_WAIT_FIRST_SECONDS`, `_OUT_WAIT_CAP_SECONDS`, `_RESET_CAP_DAYS`, `_UNRELIABLE_LOST_PERCENT`: `model_route_cooling.py:51` to `60`, exported at `harness_settings.py:655`.
- `AR_HARNESS_POOL_PROVIDER_SLOTS` (per-provider slots), `AR_HARNESS_BACKGROUND_SLOTS`, `AR_HARNESS_CHAT_MAX_OUTPUT_TOKENS`, `AR_HARNESS_MODEL_TEMPERATURE`: `harness_settings.py:639` to `643`.
- Primary route: `AR_HARNESS_PRIMARY_ROUTE_REF` and the `AR_HARNESS_WORKER_*` set, exported from `primary_route_ref` (`harness_settings.py:597` to `628`); read by `harness_bootstrap._adapter` (328).
- `AR_ENDPOINT_MODEL_POOL`: startup override file for the whole pool (`endpoint_configuration_service.py:104`, `cli.py:2164`); makes saves restart-only.
- `AR_PROVIDER_CREDENTIAL_ROOT`: where the vault lives (`provider_credentials.py:44`).
- Per saved route (`endpoint_configuration.py:25`): `context_tokens`, `capacity`, `timeout_seconds`, `credential_ref`, `usage_policy` (`unknown`, `free_tier`, `trial`, `metered`), `reasoning_effort` (DeepSeek official API only: `none`, `low`, `high`, `max`), `transport` (Windows loopback bridge, local-only).
- "Local worker thinking" setting `local_worker_thinking` (`off`, `low`, `model_default`): `model_thinking.py:428`.
- Person-only changes: key save and remove, Windows bridge choice, guardian options need the local UI (`require_local_ui`, `endpoint_configuration_service.py:261`, `:321`, `:383`); a model's request cannot make them.

## Tests

- `tests/foundation`: 49 files whose names match this area, among them `test_model_provider`, `test_model_provider_deadlines`, `test_model_provider_tool_failures`, `test_model_call_watch`, `test_model_call_record`, `test_model_failure_steps`, `test_model_route_cooling`, `test_model_route_selection`, `test_model_route_switching`, `test_model_route_execution`, `test_model_request_context`, `test_route_call_line`, `test_route_limits_reported`, `test_backup_order`, `test_chat_model_backup`, `test_endpoint_account_balance`, `test_endpoint_configuration`, `test_endpoint_configuration_service`, `test_endpoint_connection_check`, `test_endpoint_model_discovery`, `test_endpoint_model_pool`, `test_endpoint_live_additions`, `test_endpoint_credentials`, `test_provider_credentials`, `test_provider_failure_receipts`, `test_provider_failure_kinds`, `test_host_network_wait`, `test_thinkfit1_local_thinking`, `test_ctxfit1_local_windows`, `test_ctxfit2_wire_give_way`, `test_openai_compatibility`, `test_recorded_model_identity`, `test_corrective_tool_schema`, `test_tqllm_tool_ids`, and four `test_minimax_*` files. No file named for `account_facts`, `route_tools`, `failure_mark` or `typed_failure_facts` was found by name; they may be tested inside other files (not checked).
- `src/agent_rocko/self_build_tests`: 2 files, `test_model_route_cooling_docstring.py` and `test_model_route_cooling_expiry.py`.
- Not run, not read.

## Things that looked off

1. Two separate 429 cooldowns that disagree. The pool keeps an in-memory cooldown per route after a 429 with a fixed 30 s fallback (`endpoint_model_pool.py:373`, text at 340 to 341), while `model_route_cooling` keeps a saved one that grows from a setting and honours reset headers. The pool's ignores `rate_wait_first_seconds` and every reset header except Retry-After. Confirmed.
2. Hosted and CLI watch limits are fixed numbers, and the comment says they are tuned: `model_call_watch.py:36` to `38` ("The watcher's records tune these"). Only local routes adapt (`model_provider.py:1216`). The call record's "learned stop" is stored but never enforced for HTTP; `stop_thinking` is off for hosted, and nothing in `src/agent_rocko` sets `enforce=False`, so the record-only mode (`model_call_watch.py:29`, `:272`, `:318`) looks unused in production. Confirmed.
3. Hosted `first_event=30 s` (`model_call_watch.py:40`) can end a call that is slow to send its response headers; only a route that has not proven streaming is exempt (`model_provider.py:1218` to `1222`). A fixed number the user wants dynamic. Suspected risk.
4. Fixed backup floors and caps: minimum context 32,768 for backups (`chat_model_backup.py:30`, `workflow_failure_recovery.py:27`), pool narrowed to 8 (`workflow_failure_recovery.py:992` to `994`), chat backup chain 16, minimum turn budget 120 s. Confirmed.
5. Duplicate route-ordering logic: `tier()` in `chat_model_backup.py:238` and in `workflow_failure_recovery.py:934` (the second adds `paid_first`). The workflow docstring says it follows "the chat backup's order". Confirmed.
6. Dead constant: `RECHECK_SECONDS = 600` in `account_facts.py:29` is read nowhere (only the setting is used; grep over `src/agent_rocko`). Confirmed.
7. Misfiled files in this share: `minimax_content.py` and `minimax_memory.py` (creative engine), `tqllm_tool_ids.py` (local-engine release prep), `corrective_tool_schema.py` and `typed_failure_facts.py` (tool mediation), and `openai_compatibility.py` (inbound server, the other direction). Confirmed by their importers.
8. Cross-area dependency: `route_limits.py` imports `native_cli_runtime.write_document` (lines 167, 193, 222, 315, 326) for hosted-endpoint limits too, and `route_tools.py` shares `route_limits`' `_writer` and `_load`. Confirmed.
9. The key vault's decryption key sits next to the encrypted vault in the same folder (`provider_credentials.py:157` to `159`). Reads as a design choice (portable install), but anyone with the folder has both. Confirmed code; the risk judgment is the reviewer's.
10. `model_harness_runtime.py` is 5960 lines and mixes chat, repository analysis, borrowed roles and routing-policy rebinds; only about a sixth is the model call path. Suspected sizing issue, not a defect.
11. Route-count literals are repeated: 32 in `endpoint_configuration.py:22`, 33 in `endpoint_model_pool.py:111`, 64 in `endpoint_configuration.py:78`. Minor; confirmed.
12. Two error vocabularies meet in `model_failure_steps.py`: `provider_server_error` and `provider_rate_limited` come only from the Claude SDK adapter (`claude_sdk_provider.py:257`), while the HTTP adapter uses `upstream_status` plus a status. Handled by `next_step`, but easy to misread. Confirmed.
