# A14-S The server, the API, browser control and ingress

## In one paragraph

This is the front door of Agent Rocko (AR). One Python HTTP listener, built on the standard library's `ThreadingHTTPServer`, runs inside the distro on `127.0.0.1:10190` by default. It serves the web page to the Windows host's window, and it serves a versioned JSON and event-stream API under `/api/v1/` plus an OpenAI-compatible pair of routes (`/v1/models`, `/v1/chat/completions`). Every API route is one of 71 "capabilities" that are declared in one catalog file, `config/product/application-services.json`, and bound to code that lives in the other areas (settings, orchestrators, TTS, VME, ComfyUI and so on). The local page signs in with a same-origin session cookie; outside programs sign in with a scoped bearer token. Optionally the same registry is published on a second HTTPS listener on the LAN. This area also holds three things that plug into that registry: browser control (a headless Chromium or Camoufox that models can drive through bounded, owner-scoped sessions), external-account connectors (GitHub, Gmail, Outlook, Discord, Telegram, X), and a dependency-free reference client that people can download from the server and run elsewhere.

Not mine, but needed to read this: `src/agent_rocko/served_ui.py` (the actual `make_server` and its request handler) and `src/agent_rocko/first_party_ui.py` (the local page's session rules) belong to the pages worker. I describe how they use my files below.

## How it works

### Path 1: how the server is built at start-up

1. The `serve` sub-command is declared at `src/agent_rocko/cli.py:600` with `--host` (default `127.0.0.1`), `--port` (default 10190, from `src/agent_rocko/product_registry.py:19-20`), `--tls-cert`, `--tls-key` and `--trusted-reverse-proxy`. How the Windows guardian launches it was not traced here.
2. `cli.py:1252` `_remote_ingress_transport` chooses one of three bind policies (`loopback_http`, `direct_tls`, `trusted_reverse_proxy`) from those flags. `cli.py:738` `_configured_remote_ingress_authority` builds the `RemoteIngressAuthority` on `<state_root>/ingress/remote-clients.sqlite3` (`cli.py:2129`).
3. `cli.py:2829` calls `build_core_product_application_services(...)` (`src/agent_rocko/product_application_services.py:126`). It binds the core services (health, shutdown, operations, product state, artifacts) and appends `additional_bindings`: one `build_*_application_service_binding(s)` call per area (`cli.py:2836-2958`). That ends in `build_application_service_registry` (`src/agent_rocko/application_services.py:1769`), which (a) loads every definition from the catalog JSON (`load_application_service_catalog`, line 1701), (b) binds each supplied binding (an `ApplicationServiceBinding`, line 172: the handler function, a status function, optional stream handler, optional action list), (c) binds `capabilities.discover` itself (line 1819), and (d) freezes the registry. A declared capability with no binding stays "unavailable / not installed" (`_status`, line 1504).
4. `cli.py:2992` calls `make_server_from_checkpoint` (`served_ui.py:3305`), which calls `make_server` (`served_ui.py:833`). That creates the two HTTP adapters, the request `Handler` class (`served_ui.py:991`) and the listener `_BoundedThreadingHTTPServer((host, port), Handler)` (`served_ui.py:3250`). `cli.py:3070` runs `server.serve_forever()`.
5. If the primary listener is plain loopback, `cli.py:2993-3004` hands a factory to `ServerAccessManager` (`src/agent_rocko/server_access.py:197`). When the user turns on network access, that manager builds a second listener from the same registry on one chosen LAN address and the same port, with direct TLS.

### Path 2: one request, from socket to handler

1. `Handler.do_GET/do_POST/do_PUT/do_DELETE/do_PATCH` (`served_ui.py:2751-3239`) look only at the path prefix and send the request to one of five places: `/api/ui/session` and `/api/ui/v1/*` to the local page's adapter; `/api/v1/*` to the bearer-token adapter; `/v1/models` and `/v1/chat/completions` to the OpenAI adapter; `/api/connectors/oauth/callback` to the connector callback; everything else (the page itself, `/api/health`, the TTS proxy, and so on) only when running in plain loopback mode.
2. `/api/v1/*` goes to `Handler._remote_api` (`served_ui.py:1793`), which reads the bounded body and calls `ApplicationServiceHttpAdapter.handle` (`src/agent_rocko/application_service_http.py:488`) or `.handle_stream` (line 651) when the client sent `Accept: text/event-stream`. The local page's `/api/ui/v1/*` goes through `FirstPartyUiHttpAdapter.handle` (`first_party_ui.py:1283`), which checks the browser rules, rewrites the path to `/api/v1/...` (`first_party_ui.py:1801`) and then does the same registry steps.
3. The adapter checks the API version prefix, checks that the transport is protected (`RemoteIngressBindPolicy.request_is_secure`, `remote_ingress.py:355`), and resolves the route with `ApplicationServiceRegistry.resolve_route` (`application_services.py:1023`): an exact `(method, path)` lookup first, then single-segment templates such as `/api/v1/operations/{operation_id}`. It checks the body against that capability's `request_max_bytes`.
4. It builds the payload (`application_service_http_payload`, `application_service_http.py:864`) from path parameters, the query string and the JSON body. A query string has no types, so an explicit table (`APPLICATION_SERVICE_QUERY_PARAMETER_TYPES`, lines 59-109) says which fields are integers, booleans, arrays or objects; anything else stays text.
5. It authenticates (see "Outside access" for the bearer path), producing an `ApplicationPrincipal` (id, transport `http`, scopes, authenticated, remote; `application_services.py:502`) and a deadline and a cancel event.
6. `ApplicationServiceRegistry.invoke` (`application_services.py:1118`) runs `_maintenance_invoke` (answers 503 while a checked update is restarting AR; line 1103), then `_invoke` (line 1126): find the registration, ask its status function whether it accepts requests, run `_preflight` (line 1456: payload is an object, capability available, not cancelled, not past deadline, remote policy, authentication, every required scope present, size limit), write an audit row, call `handler(context, frozen_payload)`, check the reply is an object under `response_max_bytes`, write a second audit row, return an `ApplicationServiceResult` (line 682).
7. The adapter wraps that in the JSON envelope `{request_id, capability_id, ok, status, result | error}` (`ApplicationServiceResult.as_dict`, line 734) with `Cache-Control: no-store` and `X-Agent-Rocko-API-Version: v1` (`application_service_http.py:1002`). Errors from the transport itself use `{schema_version, request_id, ok:false, status, error:{code,message}}` (line 1025).
8. `Handler._send_application_response` (`served_ui.py:1267`) writes the bytes with `Connection: close`. Only then does it call `complete_transport()`, which releases the credential's concurrency slot. The `defer_completion` flag exists so a client that vanishes mid-write is counted as `disconnected`, not `completed`.

### Path 3: a streaming request

`registry.stream` (`application_services.py:1122`, `_stream` line 1259) requires the capability to list `streaming` in its operation modes and to have a bound stream handler. Events must carry contiguous sequence numbers; the registry stops at 100,000 events or `response_max_bytes`, and stops if the receiver stops accepting (`bounded_emit`, line 1343). The HTTP side writes `id: <n>`, `event: <type>`, `data: <json>` frames, sends a `: keepalive` comment every 15 seconds (`_StreamHeartbeat`, `served_ui.py:93`, interval `served_ui.py:152`), and ends with a terminal frame `event: response.completed` or `event: response.failed` (`served_ui.py:1609-1620`). A closed connection sets the request's cancel event, except for `HOST_OWNED_STREAMS = {"orchestrators.chat"}` (`application_services.py:93`): a chat turn keeps running after its page goes away; only Stop, shutdown or session end stops it.

### Path 4: a browser action

See "Browser control" below. In short: a model's tool call is turned by `mediated_application_services.py` into an in-process `registry.invoke("browser.control", ...)` (no HTTP involved; the page and outside clients reach the same handler as `POST /api/v1/browser/actions`). It reaches `handle` at `browser_control.py:3578`, which calls `BrowserControlRuntime`, which queues work for one thread that owns one Playwright page.

## Where to start reading

1. `config/product/application-services.json`: the catalog. All 71 capabilities, their routes, scopes, modes and size limits in one 60 KB file. Read a few entries first.
2. `src/agent_rocko/application_services.py:882` `ApplicationServiceRegistry` (then `_invoke` at 1126, `_preflight` at 1456, `build_application_service_registry` at 1769): the one place that every transport and every in-process caller goes through.
3. `src/agent_rocko/cli.py:2829`: where the registry is assembled from all the areas' bindings. This is the table of contents of the whole product.
4. `src/agent_rocko/application_service_http.py:488` `ApplicationServiceHttpAdapter.handle`: the bearer-token request path, step by step.
5. `src/agent_rocko/served_ui.py:833` `make_server` and `:2751` `do_GET`: the real HTTP server and its routing (pages worker's file).
6. `src/agent_rocko/remote_ingress.py:564` `RemoteIngressAuthority.authorize`: what a remote bearer token must pass.
7. `src/agent_rocko/browser_control.py:3565` `build_browser_control_application_service_binding`, then `:2130` `BrowserControlRuntime` and `:855` `_PlaywrightSessionDriver`.
8. `src/agent_rocko/connector_application_services.py:219` and `:254`: model-callable versus operator-only connector actions.

## Every file

Files of the pages worker, not listed here: `src/agent_rocko/served_ui.py`, `first_party_ui.py`, `first_party_ui_probe.py` and all 119 files under `src/agent_rocko/ui/`.

### The registry, the HTTP projection, the contracts

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/application_services.py` | 2021 | The registry every transport and in-process caller goes through. Defines the catalog loader, the definition, route, principal, context, result and binding types, route resolution, preflight checks (availability, scopes, deadline, size), the audit rows, streaming with bounds, and the maintenance gate used during an application restart. |
| `src/agent_rocko/application_service_http.py` | 1062 | The bearer-token HTTP adapter: request and response types, header and query validation, query typing table, `handle`, `handle_stream`, and `admit_native_response` for binary streaming. |
| `src/agent_rocko/api_contracts.py` | 1341 | Generates the OpenAPI document and manifest from the catalog and examples (`write_api_contract_package`, `main`), checks the examples, and binds `contracts.read` (manifest, openapi, examples, schema, guide). The generated files are in `contracts/product/`. |
| `src/agent_rocko/server_application_services.py` | 108 | Binds the five `server.*` capabilities: status, local-only network configuration, local-only client-token issue/list/revoke, CLI route configuration, and the reference-client download (reads `reference_client.py`, 128 KB cap). |
| `src/agent_rocko/control_application_services.py` | 1042 | Binds `operations.control` (cancel one caller-owned operation, only through a registered per-source adapter) and `resources.control` (release one fenced resource lease). Idempotent commands are kept in a SQLite receipt ledger (`DurableControlReceiptStore`). |
| `src/agent_rocko/reference_client.py` | 934 | Standard-library-only Python client and command line for the API (`discover`, `contracts`, `invoke`, `stream`, `operation`, `cancel`, `download`): sets the bearer, request-id, timestamp and timeout headers, parses event streams, downloads artifacts in verified ranges with resume. Default URL `http://127.0.0.1:10190` or `AR_PORT`. |
| `src/agent_rocko/legacy_api.py` | 3472 | A re-export module with no code of its own: about 160 imports from across the product and one `__all__` (from line 1888). Used by tests and one self-build test; no live module imports it. |

### Outside access

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/remote_ingress.py` | 1236 | Client credentials (SQLite, token hash only), bind and transport policy, per-request admission (replay fence, clock skew, rate, byte and concurrency quotas, deadlines, cancellation), configuration loader for `config/product/remote-ingress.json`. |
| `src/agent_rocko/shared_ingress.py` | 557 | A persisted gateway model: a stable local endpoint plus a registry of backend listener leases, with crash recovery, checkpoint written by temp file, fsync and rename. |
| `src/agent_rocko/ingress_route_planner.py` | 154 | A pure function that picks one live backend listener for a service and capability deterministically from a key. |
| `src/agent_rocko/notification_route_recovery.py` | 15 | Two helpers: whether a "route unavailable" error is worth waiting out, and the wait ladder (2, 4, 8, 15, 30, 60 s). |

### Browser control

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/browser_control.py` | 3932 | Whole runtime: error types, navigation policy, DNS check, snapshot script, the Playwright and Camoufox session driver, backend discovery, the session registry with one worker thread per session, resource leases, every action, and the `browser.control` binding. |
| `src/agent_rocko/browser_connection_proxy.py` | 328 | Per-browser SOCKS5 listener on loopback that re-validates each target address before connecting. |
| `src/agent_rocko/browser_vision.py` | 195 | Describe or locate things in a screenshot with a loaded vision model, and issue single-use screen-bound click points. |
| `src/agent_rocko/browser_codegen.py` | 232 | Action journal records and script generators (Playwright Python, Playwright JavaScript, Gherkin), with secret-field redaction. |
| `src/agent_rocko/browser_capture.py` | 119 | HAR 1.2 export and redacted Playwright trace archive; no bodies, cookies or header values. |
| `src/agent_rocko/browser_recipes.py` | 158 | Immutable, owner-scoped request recipes derived from HAR artifacts; derive, list, get, preview. |
| `src/agent_rocko/browser_snapshots.py` | 82 | Saves and loads page snapshots as owner-scoped, non-interactive artifacts. |
| `src/agent_rocko/browser_download.py` | 110 | One explicit Chromium download via the DevTools protocol into a temporary folder, size-capped. |
| `src/agent_rocko/browser_modal.py` | 143 | Finds Chromium's active modal dialog through the accessibility tree instead of guessing. |
| `src/agent_rocko/browser_layout.py` | 33 | Validates selectors for the read-only layout inspection (and holds its script). |
| `src/agent_rocko/browser_startup.py` | 60 | In-memory timing of the browser start stages (proxy, launch, context, page, and so on). |

### Connectors (what each connects to is in "Connectors and adapters" below)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/connector_application_services.py` | 330 | Binds `connectors.invoke` and `connectors.manage`; builds the manager, the vault wrapper and the OAuth callback address. |
| `src/agent_rocko/connectors/__init__.py` | 11 | Exports `ConnectorManager`. |
| `src/agent_rocko/connectors/access_rules.py` | 177 | Host-enforced per-account, task and destination rules. |
| `src/agent_rocko/connectors/core.py` | 625 | Store, policy, errors and the bounded HTTPS client. |
| `src/agent_rocko/connectors/providers.py` | 3082 | The six provider adapters and their result summarisers. |
| `src/agent_rocko/connectors/runtime.py` | 781 | The connection lifecycle manager. |
| `src/agent_rocko/connectors/sdk.py` | 43 | Explicit provider registration. |

### Adapters

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/adapters/__init__.py` | 57 | Re-exports the adapter names. |
| `src/agent_rocko/adapters/base.py` | 47 | Transport protocols. |
| `src/agent_rocko/adapters/tts.py` | 1408 | Typed TTS gateway adapters (discovery, devices, schema, artifact metadata and bytes, dry run, submit, cancel, job status). |

## Connections

- Called by:
  - `cli.py` assembles the registry and starts the server (`cli.py:2829-3070`).
  - Every `*_application_services.py` module imports the binding types from `application_services.py` and returns `ApplicationServiceBinding` values.
  - `served_ui.py`, `first_party_ui.py` and `openai_compatibility.py` call the registry through the adapters.
  - In-process callers (`mediated_application_services.py`, `cli_job_fabric.py`, `chat_approval_answer.py`, `canvas_preview.py`, `comfy_bridge.py`, `web_page_reader.py`, `web_search.py`, `creator_production.py`, `task_*` authorization modules) call `registry.invoke` with an internal principal.
  - Browser control: the runtime object is built at `cli.py:1745` and handed to `comfy_application_services` (`cli.py:2651`) and `canvas_preview.py` (managed preview, line 312). `canvas_application_services.py`, `mediated_application_services.py`, `task_browser_permissions.py` and `task_execution_authorization.py` import its error mapping, validators or origin checks. `web_research.py` and `comfy_template_export.py` work with it in both directions: `browser_control.py` calls them (`research` at line 3587; the ComfyUI template export on the worker at line 1983) and they import its error types.
  - `workflow_completion_delivery.py` and `application_source_update.py` use `notification_route_recovery.py`.
  - Tests and `self_build_tests/test_chat_activity.py` import `legacy_api.py`.
- Calls:
  - `bounded_json`, `model_provider` and `model_cancellation` from the registry.
  - `global_resource_broker` and `resource_contracts` for browser leases.
  - `product_artifacts` for screenshots and saved evidence; `web_research`, `comfy_template_export`, `typed_artifact_plans`, `python_environment_use` and `distro_containment` from browser control.
  - `inference_model_fleet` and `model_images` for browser vision.
  - `provider_credentials` for the connector vault.
  - `operation_debug_log` for audit rows.
  - Many modules for contract generation in `api_contracts.py`.
  - `contract_spine` and `internal_listener_authority` for shared ingress.
- Runs as: all in the main AR server process inside the distro, except the browser itself (a child process started by Playwright from the session thread), and `reference_client.py` (runs wherever the user runs it, standard library only). `api_contracts.main` is an offline generator.

## The server

- Which process: the single AR Python process started by `serve` inside the distro (`cli.py:3070`). There is no separate web server. The class is `_BoundedThreadingHTTPServer` (`served_ui.py:492`), a `ThreadingHTTPServer` with daemon threads, a cap of 64 handler threads (`MAX_INGRESS_HANDLER_THREADS`, `served_ui.py:151`; two are kept back for short control requests, lines 527-529), a listen queue of 128 (line 154), a 30 second idle socket timeout (line 153), and optional TLS wrapping of each accepted socket (`get_request`, line 538). When all 64 threads are busy a new connection is closed at once (`process_request`, line 550). `protocol_version` is `HTTP/1.1` but every response sends `Connection: close` (`served_ui.py:1056`, `:1278`).
- Address and port: host and port come from `--host` and `--port` (defaults `127.0.0.1` and 10190, `product_registry.py:19-20`). Other AR code reads the port back from the `AR_PORT` environment variable, default 10190 (`cli.py:1755`, `reference_client.py:29`, `runtime_supervisor.py:193`); who sets it in a given launch was not traced. `make_server` refuses any non-loopback host unless a `RemoteIngressAuthority` was supplied (`served_ui.py:865`), and `RemoteIngressBindPolicy.validate_server` (`remote_ingress.py:344`) refuses a non-loopback bind without direct TLS.
- Second listener: `ServerAccessManager` (`server_access.py`) can start another `make_server` on one concrete LAN IPv4 address and the same port, with a self-made CA and a one-year server certificate (`_tls`, line 148), using the same registry and a fresh `RemoteIngressAuthority` on the same database file (`cli.py:2996-3002`). The two authority objects share their in-flight request counts by database path (`remote_ingress.py:85-98`). This second listener never serves the page or the legacy routes (`legacy_projection_enabled` is false, `served_ui.py:905`, and `ui_adapter` stays unset).
- Routing to an application service: a capability's routes are fixed in the catalog, indexed at declare time (`ApplicationServiceRegistry.declare`, line 914: a duplicate route is an error). A route must start with `/api/v1/` (`ApplicationServiceRoute`, line 224). There is no per-area web handler; the area only supplies a binding. To add an API route: add a catalog entry, add a binding in the owning module, and add it to the `additional_bindings` tuple at `cli.py:2836` (inferred from the code, not tried).
- Access checks on the three kinds of caller:
  - Local page: `FirstPartyUiHttpAdapter._validate_browser_request` (`first_party_ui.py:1655`) requires a loopback peer, an exact `Host`, the marker header `x-agent-rocko-ui-request: 1`, `Sec-Fetch-Site: same-origin`, no `Authorization` header, a matching `Origin` on writes, then the session cookie and CSRF header (`first_party_ui.py:1319-1340`). The principal's scopes are exactly `FIRST_PARTY_UI_INITIAL_SCOPES` (45 scopes, `first_party_ui.py:96-142`); its id is `first-party-ui:owner-<hex>` once the owner id is known.
  - Remote client: bearer token; see "Outside access".
  - In-process callers (model tools, workflows): an internal principal made with `ApplicationPrincipal.internal(...)` (`application_services.py:532`) calling `registry.invoke` directly. Found in `mediated_application_services.py`, `cli_job_fabric.py`, `chat_approval_answer.py`, `canvas_preview.py`, `comfy_bridge.py`, `web_page_reader.py`, `web_search.py`, `creator_production.py`, `task_*` modules.
  - `server_access` is used by `server_application_services.py`: `server.read` returns `manager.snapshot()`; `server.manage` calls `manager.configure`, `windows_addresses`, `apply_windows_forwarding`; the `cli.py` start-up attaches the listener factory. Those write actions refuse any principal that is not the local page (`_local_operator`, `server_application_services.py:11`).
- Local-only legacy routes: when in loopback mode the same handler still serves older paths (the page at `/`, `/api/health`, `/api/ready`, `/api/runtime-identity`, `/api/product`, `/api/state`, `/api/events`, `/api/project/*`, `/api/minimax_music3/*`, `/api/harness/*`, and a proxy to the TTS engine for `/api/tts/`, `/api/voices`, `/api/jobs` and similar prefixes). They are guarded by `_allow_legacy_request` (`served_ui.py:1128`): loopback peer, `Host`, same-origin, and a marker header `X-Agent-Rocko-Legacy-Request: 1` on writes. `/api/runtime-identity` is what the Windows guardian probes (`served_ui.py:2836`, host special case at 1183-1188).
- Streaming and downloads: see Path 3. Binary artifact bytes (`GET .../artifacts/{id}/content` with `Range` or `Accept: application/octet-stream`) bypass the JSON envelope and are streamed by `_send_product_artifact` (`served_ui.py:2014`) after the same admission step (`admit_native_response`, `application_service_http.py:330`).

## The API surface

All routes are under `/api/v1/` and all 71 are `remote_policy: authenticated`. The local page reaches the same capabilities at `/api/ui/v1/` (same path after the prefix).

| Route group (under `/api/v1`) | Binding lives in | What it is for |
|---|---|---|
| `GET /capabilities` | `application_services.py:1819` | Lists the capabilities the caller may see, with live status. |
| `GET /contracts` | `api_contracts.py:1149` | OpenAPI document, manifest, examples, schemas, short guides. |
| `/server` (`read`, `actions`, `clients`, `cli`, `client`) | `server_application_services.py` | Network publication, client tokens, CLI model routes, download of the reference client. |
| `/system/health`, `/system/shutdown` | `product_application_services.py` | Liveness; coordinated whole-product shutdown. |
| `/product/state`, `/product/state/supplemental`, `/operations/{id}`, `/artifacts*` | `product_application_services.py` | Product-state snapshot, durable operation reads, artifact metadata and bytes. |
| `/operations/{id}/actions`, `/resources/actions` | `control_application_services.py` | Cancel one operation; release one resource lease. |
| `/resources`, `/observability`, `/logs` | `observability.py`, `log_application_services.py` | Host and GPU state, operational events, redacted log search. |
| `/settings`, `/settings/actions` | `settings_application_services.py` | Read and change settings with revision checks. |
| `/orchestrators*`, `/implementation`, `/history`, `/self-build/*` | `orchestrator_application_services.py` | Agent graph, chat, plans, history recall, self-build and application update. |
| `/harness/chat`, `/harness/operations`, `/models/inference`, `/models/catalog`, `/models/actions` | `harness_application_services.py` | Ordinary chat turns, durable operations, model inference. |
| `/models/fleet`, `/components*` | `component_application_services.py` | Local model routes and optional-component lifecycle. |
| `/models/hub*` | `model_hub_application_services.py` | Hugging Face search and reviewed downloads. |
| `/workspaces*`, `/publications*`, `/skills/routes*`, `/canvases*` | `workspace_experiment_application_services.py`, `git_publication_application_services.py`, `published_skill_route_application_services.py`, `canvas_application_services.py` | Workspace checkpoints, Git publication plans, skill routes, Canvas workspaces. |
| `POST /browser/actions` | `browser_control.py:3565` | Browser control (this area). |
| `POST /connectors`, `POST /connectors/actions` | `connector_application_services.py` | Model-callable provider calls; operator-only account management. |
| `/tts/*`, `/omni/*`, `/comfy/*` | `tts_application_services.py`, `omni_application_services.py`, `comfy_application_services.py`, `comfy_bridge.py` | Speech, Omni generation, ComfyUI. |
| `/media/*`, `/vme/*` | `finished_media_application_services.py`, `media_audio_application_services.py`, `hosted_media_application_services.py`, `vme_*.py`, `creator_production.py` | Media finishing, hosted images and video, the video project engine (9 routes). |

Other routes on the same listener (not under `/api/v1`):

| Path | Handled by | What it is for |
|---|---|---|
| `/` and the page assets | `served_ui.py` (`ui_assets`) | The web page (pages worker). |
| `/api/ui/session`, `/api/ui/session/cancel` | `first_party_ui.py` | Open or close the local page's session; cancel a request. |
| `/v1/models`, `/v1/chat/completions` | `openai_compatibility.py` | OpenAI-style projection over `models.catalog` and `models.inference`; same bearer tokens. |
| `/api/connectors/oauth/callback` | `served_ui.py:2715` then `ConnectorManager.oauth_callback` | Browser return for provider sign-in; trusted only by its single-use `state`. |
| `/api/health`, `/api/ready`, `/api/runtime-identity`, legacy `/api/...` | `served_ui.py` | Loopback-only compatibility routes (listed under "The server"). |

## Outside access

- Which file does what:
  - `remote_ingress.py` owns client credentials and the admission checks (not capability behaviour).
  - `application_service_http.py` is the HTTP projection that uses it.
  - `server_access.py` (mapped elsewhere) owns the optional LAN HTTPS listener and its certificates.
  - `shared_ingress.py` and `ingress_route_planner.py` are an older, separate design, described below.
- What is exposed beyond the machine: nothing by default. The listener binds `127.0.0.1`. The user turns on LAN access with `server.manage` `network.configure` (local page only); then one HTTPS listener starts on the chosen interface and the same port. On WSL the snapshot reports `windows_forwarding_required` (`server_access.py:130`); `apply_windows_forwarding` (`server_access.py:290`) sets that up by running a bundled script (`packaging/windows/configure_network_access.ps1`, not read) in an elevated PowerShell.
- Transport protection modes (`REMOTE_INGRESS_TRANSPORT_MODES`, `remote_ingress.py:40`): `loopback_http` (default; plain HTTP, peer must be loopback), `direct_tls` (AR terminates TLS 1.2 or newer), `trusted_reverse_proxy` (peer must be loopback, `X-Forwarded-Proto: https`, and `X-Agent-Rocko-Proxy-Authorization: Bearer <token>` whose SHA-256 matches the token set in `AR_TRUSTED_PROXY_TOKEN`, 32 bytes or more; `cli.py:1264`). Direct TLS and proxy mode cannot be combined (`cli.py:1255`).
- Tokens: `ar1.<credential_id>.<43-character secret>`. Only the SHA-256 is stored (`issue_credential`, `remote_ingress.py:448-450`). The secret is shown once. Issued by the local page (`server.clients`, `server_application_services.py:59`) or `agent-rocko remote-client issue` (`cli.py:609`). Each credential has scopes, an optional expiry, and limits: 120 requests a minute, 64 MiB of request bytes a minute, 8 concurrent (`remote_ingress.py:125-128`, `config/product/remote-ingress.json`).
- Per request (`authorize`, `remote_ingress.py:564`): bearer parse, constant-time hash compare, revoked or expired check, timestamp within 5 minutes (`X-Agent-Rocko-Timestamp-Ns`), concurrency cap, replay fence (the pair credential id and `X-Agent-Rocko-Request-Id` may be used once for 24 hours, stored in SQLite), rate and byte quotas, and a deadline from `X-Agent-Rocko-Timeout-Ms` (default 120 s, max 15 min). Everything is audited through the operation log (`cli.py:755`). Revoking a credential cancels its in-flight requests.
- What a remote caller can do: only what the token's scopes allow, through the 71 capabilities. The catalog has 52 distinct scopes. Network publication and client-token management are local-page-only (`_local_operator`). Connector account management is local-page-only (`_require_local_ui`, `connector_application_services.py:123`).
- Shared ingress and route planner (`shared_ingress.py`, `ingress_route_planner.py`): a pure-Python "stable local address in front of independent backend listeners" model. `SharedIngressGateway` (`shared_ingress.py:336`) keeps a persisted registry of backend listener leases (reserve, renew, commit, release), recovers it after a restart, and answers `route(service_id, capability_id, now, selection_key)`. `plan_ingress_route` (`ingress_route_planner.py:93`) picks one live listener deterministically by a SHA-256 of the key, or reports "missing" or "invalid input". It opens no sockets itself. Only the old TTS foundation modules use it (see "Things that looked off"); the running server does not.
- `notification_route_recovery.py` is unrelated to network ingress despite the name: two tiny helpers that decide whether a model route that was unavailable before a request started is worth waiting for (`retryable_route_unavailable`) and how long to wait (`notification_retry_delay`: 2, 4, 8, 15, 30, 60 seconds). Used by `workflow_completion_delivery.py` and `application_source_update.py`.

## Browser control

- What drives the browser: the Python Playwright synchronous API (`playwright.sync_api`) driving Chromium (headless shell) for the stock backend, or Camoufox (`camoufox.sync_api`, a patched Firefox) for the other. Both are optional and imported lazily inside `_PlaywrightSessionDriver.__init__` (`browser_control.py:899-948`). `AR_BROWSER_BACKEND` is `auto` (default), `camoufox` or `playwright`; `auto` tries Camoufox first and takes the first one that verifies (`browser_control.py:1762-1780`). Supported ranges: Camoufox 0.5.4 up to but not including 0.6.0; Playwright 1.55.0 up to but not including 1.61.0 (`browser_control.py:155-158`). The packaged Chromium is a headless shell archive for Playwright 1.60.0, revision 1223, 107 MB, kept in `config/product/browser-runtime/` with a JSON description. Chromium's DevTools protocol is used for downloads (`browser_download.py`) and for finding the active modal dialog (`browser_modal.py`).
- Where it runs: inside the distro, in the AR server process's tree. Each session has one daemon thread named `ar-browser-<id>` that owns the Playwright objects (`_session_worker`, `browser_control.py:2501`; started at 2735-2740). The browser is a child process started through Playwright's own driver. Production always uses headless mode: `DefaultBrowserDriverFactory()` is built with its default `headless=True` (`browser_control.py:2164`) and no caller in `src/agent_rocko` passes `headless=False`; a test file named `test_browser_visible_launch.py` exists for the other mode.
- Containment: each session starts its own SOCKS5 listener on a random loopback port (`BrowserConnectionProxy`, `browser_connection_proxy.py:65-95`), and the browser is told to use it for everything (`browser_control.py:907`, `:938`). The proxy accepts only CONNECT, re-checks the target address at connect time and never lets the browser resolve names itself. The default policy `public` accepts only http(s) URLs whose addresses are all globally routable and rejects credentials in URLs (`BrowserNavigationPolicy.validate`, `browser_control.py:597`). Policy `private_exact` plus `confirm_private: true` reaches only origins listed in `AR_BROWSER_PRIVATE_ORIGINS` (at most 32). The context blocks service workers and downloads, auto-dismisses dialogs, closes extra pages, disables QUIC and non-proxied WebRTC. A local preview session (used by Canvas, `canvas_preview.py:312`) is limited to 1-4 loopback origins and read-only HTTP methods.
- Limits (fixed numbers): 8 sessions in all, 2 per owner, 16 queued commands per session, 300 s idle lifetime, 20 s default and 30 s maximum per command, 500 snapshot nodes (`browser_control.py:82-103`). Each session takes a lease from the global resource broker (1 CPU core, 1 GiB RAM, 8 process slots, class `batch`, preemptible; `browser_control.py:2299-2335`), so the browser competes fairly with models and workers. Sessions belong to the caller's principal; another caller cannot see or use them.
- What a model can do (the actions of `browser.control`, dispatched at `browser_control.py:3578-3866`): `status`, `devices` (six Playwright device presets), `session.open`, `session.close`, `session.list`; `navigate`; `snapshot` (a list of up to 500 visible, semantic elements with short-lived `ref` handles that go stale after any change); `interact` (`click`, `fill`, `select_option`, `check`, `uncheck`, `hover`, `press` from an allowlist of keys); `screenshot` (PNG stored as an artifact); `extract_html` (scripts, styles and event attributes stripped); `journal`, `journal.clear`; `route.set` (block hosts); `layout.inspect`; `upload` (artifacts to a file input, needs `confirm`); `download` (needs `confirm`, at most 32 MiB); `har.start/export` and `trace.start/export` (redacted evidence); `codegen.export` (Playwright Python, Playwright JavaScript or Gherkin script from the action journal, password-shaped fills redacted); `snapshot.save/load/list`; `recipe.derive/list/get/preview` (derive reusable request recipes from a HAR; preview only); `plan.compile/preview`; `research` (search and read pages, `web_research.py`); `vision.routes/describe/locate/click` (ask a loaded vision model about a screenshot; `vision.click` uses a single-use point bound to the exact screenshot, expires in 120 s). Every script the page evaluates is a fixed AR script (`browser_control.py:1145-1493`); model-supplied text reaches the page only as data (for example the CSS selectors of `layout.inspect`), and no action takes script text.
- How the model reaches it: through the mediated tool layer. A read-only tool `application.browser.control.observe` (only `devices`, `journal`, `session.list`, `status`) and an effects tool `application.browser.control.effects` for everything else, which needs an approval card; `confirm: true` does not replace approval (`mediated_application_services.py:180-210`, `:599-606`, `:1110-1131`). The routing policy has a `worker.browser-control` role with the `browser.control` skill (`harness_routing.py:1328`). The local page can also call the capability directly.

## Connectors and adapters

### `connectors/` (external accounts)

Everything here was transferred from an earlier project (called the "TQ donor" in the code). Two capabilities share one `ConnectorManager`: `connectors.manage` (local page only: register OAuth client, connect by OAuth or pasted token, set policy, disconnect, audit) and `connectors.invoke` (model-callable provider operations, named `provider.operation`; writes need AR approval and the account's own write permission; reading is on by default, writing and destructive actions are off by default, `connectors/core.py:386-393`).

| File | Connects to / does |
|---|---|
| `connectors/core.py` | SQLite store `connectors.sqlite3` (registrations, connections, audit; `ConnectorStore`, line 120), the per-account policy (`default_policy`, `enforce_policy`), and `BoundedHttpClient` (HTTPS only, per-provider host allow-list, no redirects, size limit; outbound `User-Agent` is `TQ-Connector/1.0`). |
| `connectors/providers.py` | Six adapters. GitHub (`api.github.com`, device-flow sign-in, repositories, issues, pull requests, checks, releases, Actions, alerts, discussions). Gmail (`gmail.googleapis.com`, `oauth2.googleapis.com`; OAuth code with PKCE). Microsoft Outlook (`graph.microsoft.com`, `login.microsoftonline.com`; PKCE). Discord (`discord.com/api/v10`; bot token). Telegram (`api.telegram.org`; bot token). X (`api.x.com/2`; PKCE). Remote text is labelled untrusted. |
| `connectors/runtime.py` | `ConnectorManager`: registration, the OAuth and device flows (`begin_authorization` line 165, `oauth_callback` line 478), token refresh, policy, health, `execute` (line 350). |
| `connectors/access_rules.py` | Per-account rules from the host, never from the model: allowed principals, task ids, email recipients, GitHub repositories, Discord channels, Telegram chats; `ConnectorCaller`. |
| `connectors/sdk.py` | `register_connector_provider`; deliberately no auto-discovery of provider code. |
| `connectors/__init__.py` | Exports `ConnectorManager`. |
| `connector_application_services.py` | The two bindings. Tokens go to an encrypted vault under `<state_root>/connectors/vault` through `ProviderCredentialAuthority`; OAuth redirects come back on AR's own ingress at `/api/connectors/oauth/callback`. |

### `adapters/` (the TTS gateway client)

| File | Connects to / does |
|---|---|
| `adapters/base.py` | Protocols for injected HTTP transports (`GetTransport`, `BinaryGetTransport`), so the adapters hold no HTTP library. |
| `adapters/tts.py` | Typed adapters for the TTS gateway's HTTP surface: `/api/live`, `/api/ready`, `/api/models`, `/api/models/status`, `/api/capabilities`, `/api/devices`, `/api/schema/tts`, `/api/jobs/{id}`, `/api/jobs/{id}/output[/info]`, `/api/tts/{model}/dryrun`, `/submit`, `/cancel` (lines 283-1242). |
| `adapters/__init__.py` | Re-exports both. |

These are used by the older TTS foundation modules (`shared_ingress_tts.py`, `tts_job_lifecycle.py`, `tts_operation_bridge.py` and relatives), not by the live `tts_application_services.py` (checked by its import list).

## Where its data lives at run time

- `<state_root>/ingress/remote-clients.sqlite3` (`cli.py:2129`): client credentials (token hashes), replay and usage records. User data. State root is `AR_STATE_ROOT`, default `/var/lib/agent-rocko` on Linux (`DistroRuntimeComposition.from_environment`, `distro_runtime.py:99-110`, called by `serve` at `cli.py:1672`).
- `<state_root>/gateway/` (`server_access.py:74-76`): `network.json` (enabled, listen address, public host), `network-ca.pem` and `network-ca-key.pem`, `network-server.pem` and `network-server-key.pem`, Windows forwarding markers. User data; the CA key is a secret.
- `<state_root>/connectors/connectors.sqlite3` and `<state_root>/connectors/vault/` (`connector_application_services.py:110-120`): accounts, policies, audit; encrypted tokens. User data.
- `<state_root>/controls/control-receipts.sqlite3` (`cli.py:2793`): idempotency receipts for operation and lease control.
- Browser: temporary folders `ar-browser-capture-*` and `ar-browser-download-*` (`browser_control.py:887`, `browser_download.py:64`), disposable. Screenshots, HAR and trace files, saved snapshots, recipes and generated scripts become artifacts in the product artifact store (owned by another area). Browser executables are looked for in `/usr/local/share/agent-rocko/browsers`, `PLAYWRIGHT_BROWSERS_PATH` and the usual Playwright cache (`browser_control.py:1597`).
- Read-only static data: `config/product/application-services.json`, `config/product/remote-ingress.json`, `config/product/api-examples-v1.json` (364 KB), `contracts/product/agent-rocko-openapi-v1.json`, `contracts/product/agent-rocko-api-manifest-v1.json` and the schema files beside them (122 files in the folder). They are found from the source tree first, then the installed data folders (`application_services.py:1673`, `api_contracts.py:604`).
- Shared ingress checkpoint: wherever the caller names it (`shared_ingress.py:339`); only the foundation TTS code and tests do.

## Settings and switches

- Command line (`cli.py:600-608`): `--host`, `--port`, `--tls-cert`, `--tls-key`, `--trusted-reverse-proxy`; `remote-client issue|revoke|list` (`cli.py:609-631`).
- Environment: `AR_PORT` (`cli.py:1755`, `reference_client.py:29`); `AGENT_ROCKO_PUBLIC_INGRESS` (`reference_client.py:34`); `AR_TRUSTED_PROXY_TOKEN` (`cli.py:1265`); `AR_STATE_ROOT` (`distro_runtime.py:109`); `AR_BUILD_ID` (`cli.py:2988`); `AGENT_ROCKO_SOURCE_UPDATE_ROOT` and `AGENT_ROCKO_COPY_DISTRO` (`served_ui.py:894`, `:950`).
- Browser: `AR_BROWSER_BACKEND` (`browser_control.py:1676`), `AR_BROWSER_PRIVATE_ORIGINS` (`:552`), `AR_PLAYWRIGHT_EXECUTABLE` (`:1641`), `PLAYWRIGHT_BROWSERS_PATH` (`:1599`).
- Network publication: `server.manage` writes `network.json` (`server_access.py:225`).
- Connector per-account policy: `allow_read`, `allow_write`, `allow_destructive`, `allowed_tools`, `agent_access` (`connectors/core.py:386`).
- Limits in code, not settings: ingress threads, queue and timeouts (`served_ui.py:151-154`); browser session limits (`browser_control.py:82-103`); credential defaults (`remote_ingress.py:125-128`).

## Tests

Mostly in `tests/foundation/`:
- Registry and HTTP: `test_application_services.py`, `test_application_service_http.py`, `test_api_contracts.py`, `test_reference_client.py`, `test_control_application_services.py`.
- Server access and ingress: `test_remote_ingress.py`, `test_server_access.py`, `test_served_ui.py`, `test_first_party_ui*.py` (several), `test_openai_compatibility.py`.
- Browser: 35 files named `test_browser_*.py` (control, vision, proxy, capture, recipes, snapshots, startup, modal, and others).
- Connectors: `test_connector_application_services.py`, `test_connector_access_safeguards.py`.
- Shared ingress: `test_shared_ingress.py`, `test_ingress_route_planner.py` and 6 `test_shared_ingress_tts*.py` files.
- Adapters: 7 files in `tests/adapters/` plus `tests/test_tts_adapter.py`, `tests/test_tts_cancel_router.py`, `tests/test_tts_dry_run_router.py`.
- `legacy_api` is imported by about 104 test files.
- No test names `server_application_services` except `test_server_access.py`; none names `notification_route_recovery`. Nothing in `src/agent_rocko/self_build_tests/` is named for this area.

## Things that looked off

1. `legacy_api.py:1` says "Minimal import surface for the Agent-Rocko foundation registry loader" but it is a 3,472-line aggregate of about 160 modules with a long `__all__` (from line 1888). Importing it loads most of the product. No live module imports it; tests and one self-build test do. Confirmed.
2. The shared-ingress group is not on the live path. `shared_ingress.py`, `ingress_route_planner.py` and the whole `adapters/` package are imported only by the older TTS foundation modules (`shared_ingress_tts*.py`, `tts_job_lifecycle*.py`, `tts_operation_bridge*.py`, `tts_restart_dispatcher.py`, `tts_artifact_workflow.py` and relatives), by `legacy_api.py` and by tests. `cli.py`, `served_ui.py` and `tts_application_services.py` do not import them. Confirmed by import search; the live TTS route is `tts_application_services.py` plus the loopback proxy at `served_ui.py:2627`.
3. `adapters/tts.py:1` calls itself a "GET-only discovery adapter", but the file has POST adapters (`PostTransport` at line 17, submit, cancel, dry run). Confirmed.
4. Repeated code. `application_service_http.py` repeats the same version, security, route, size, header and `authorize` block in `admit_native_response` (344-411), `handle` (505-564) and `handle_stream` (678-733). `served_ui.py` repeats the same event-stream write closure in `_ui_api` (1508-1549) and `_remote_api` (1858-1901). Confirmed.
5. `APPLICATION_SERVICE_QUERY_PARAMETER_TYPES` (`application_service_http.py:59-109`) is a hand-kept list; a new GET query field that is not text will silently arrive as text if nobody adds it (default at line 893). Suspected risk; the code is confirmed.
6. Fixed numbers that the user's notes say should adapt: 64 handler threads with 2 reserved, queue 128, 30 s socket timeout (`served_ui.py:151-154`); every streamed chat holds one of the 64 threads; browser caps 8, 2 and 16 and a 300 s lifetime (`browser_control.py:82-90`); remote credential defaults 120 per minute and 8 concurrent; wait ladder in `notification_route_recovery.py:13`. Confirmed that they are fixed.
7. Every response sends `Connection: close` (`served_ui.py:1056`, `:1278`), so each page poll opens a new connection although `protocol_version` is `HTTP/1.1`. Confirmed.
8. The local page's 45 scopes (`first_party_ui.py:96-142`) lack the scopes for 8 catalog capabilities: `harness.chat`, `harness.operations`, `resources.control`, `skills.routes.read/manage`, `publications.read/manage`, `comfy.bridge` (checked by comparing the catalog with that list). That may be deliberate (the page chats through `orchestrators.chat`); a reviewer should confirm. The page also holds `media:hosted:manage-all`, which no catalog capability requires (suspected to be checked inside the handler; not verified).
9. Two sources for credential defaults: the dataclass `RemoteIngressLimits` (`remote_ingress.py:125-128`) and `credential_defaults` in `config/product/remote-ingress.json`. `remote-client issue` uses the JSON (`cli.py:1366-1378`); the page's token issue path (`server_application_services.py:80-82`) uses the dataclass for the window and byte limits. Equal today. Confirmed.
10. `application_services.py:1094-1111`: `_active_invocations` and `_application_maintenance` are created on first use with `getattr(..., default)` instead of in `__init__`. Confirmed.
11. `notification_route_recovery.py` has no test that names it. Confirmed by search of `tests/`.
12. Donor leftovers: outbound connector requests send `User-Agent: TQ-Connector/1.0` (`connectors/core.py:460`). Confirmed.
13. `make_server` (`served_ui.py:833-3271`, about 2,440 lines) holds the whole request handler as nested functions in one closure, and the module docstring calls it a "small, bounded HTTP projection of repository connection state". Confirmed; belongs to the pages worker's file.
