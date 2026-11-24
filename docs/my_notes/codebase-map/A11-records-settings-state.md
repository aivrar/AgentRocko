# A11 Records, settings and stored state

## In one paragraph

This area is what Agent Rocko (AR) writes down and where it keeps it. It holds the operation log (one JSON line per thing that happened, with secrets removed and a standard "failure" block on failure rows), the disposable search index beside it that the page and Rocko query, the telemetry store (observability), the crash trace file, and the small helper that keeps child-process output files bounded. It holds the two settings systems: the scoped durable Settings authority (theme, density, motion, show-welcome) and the much larger "harness settings" document (routes, limits, logs, Full auto stops, and so on) that a person edits on the Settings page and Rocko edits through a tool. It holds the product-state projection (one read-only picture of operations, artifacts and eight other sources), the saved-media rules (budget, staging cleanup, export bundles, retention preview) and curation contracts, the history and execution archives, and the `contract_spine` package of identity and message value objects with their JSON schemas under `contracts/`. The `config/` folder holds the static catalogs and locks the code loads, plus about 9 GB of build payload. The `state/` folder is a state root; this note says which module owns each folder in it.

## How it works

Three paths matter most: a log row being written and found again, a setting being changed, and saved media being governed.

**A log row (see "The log, end to end" for detail).**
1. Any code calls `OperationDebugLog.emit(...)` (`src/agent_rocko/operation_debug_log.py:710`). It validates the names, cleans every value through `_Sanitizer` (secrets redacted, text cut, depth bounded) at `:824-827`, and builds the row at `:832-852`.
2. `_stamp_failure` (`:738`, called at `:853`) asks `log_failure.failure_of` (`src/agent_rocko/log_failure.py:328`) whether the row is a failure; if so it adds the top-level `failure` block `{kind, code, words, facts}`.
3. The row is appended to `operations.jsonl` under an in-process lock plus a file lock (`:855-878`). Error rows, and rows with `durable=True`, ask a background thread to sync to disk (`:873-876`). The file rotates at 32 MiB into `.pending`, then a thread compresses it to `.gz` (`:1039`, `:1067`, `:1145`).
4. Every record sink then gets the row (`:879-886`): the search index is only woken (`log_index.LogIndex.wake`, `log_index.py:543`), and the telemetry store is fed through a queue (`observability.py:1719`).
5. The index thread reads the log files itself and fills a SQLite file (`log_index.py:580` `run_pass`). `logs.read` (`log_application_services.py:885`) answers from the index when it is caught up and scans the files when it is not, and always says which it did.

**A setting.**
1. Harness settings: the page (`src/agent_rocko/ui/endpoint-settings.js:983`) or Rocko calls `endpoints.harness_save` (`endpoint_configuration_service.py:353`). `normalize_settings` (`harness_settings.py:216`) validates; the save is a revision-checked write to `settings/harness-settings.sqlite3` (`:525-561`) and answers `apply_mode: restart_required` (`endpoint_configuration_service.py:380`).
2. At the next start `packaging/linux/start.sh:108-121` runs `packaging/linux/read_harness_settings.py`, which calls `startup_environment` (`harness_settings.py:593`) and prints allow-listed `NAME=value` pairs; the shell exports them. Code such as `operation_debug_log.log_history_days` (`:397`) then reads the environment variable.
3. Scoped Settings (theme, density, motion, welcome): `settings.read` / `settings.manage` (`settings_application_services.py:152`) over `SettingsAuthority` (`settings_authority.py:115`, database `settings/settings.sqlite3`).

**Saved media.** The store (`product_artifacts.py`, not in this area) is content-addressed and immutable. This area adds the rules around it: an import takes a staging slot and passes a budget check (`artifact_staging.py:69`, `artifact_budget.py:146`), export bundles and retention preview/apply live in `artifact_archive.py`, and nothing is ever deleted automatically (`artifact_budget.py:167`, `artifact_archive.py:218`).

## Where to start reading

| Where | What | Why start here |
|---|---|---|
| `src/agent_rocko/operation_debug_log.py:464` | `OperationDebugLog` | The one writer of AR's log: sanitising, rotation, retention rule, tail reader. |
| `src/agent_rocko/log_failure.py:328` | `failure_of` | The single standard for "what is a failure". Pure, no I/O. |
| `src/agent_rocko/log_index.py:427` | `LogIndex` | The disposable SQLite index and its thread; how searches are fast. |
| `src/agent_rocko/log_application_services.py:885` | `build_log_application_service_binding` | The `logs.read` service the page and Rocko both call. |
| `src/agent_rocko/settings_contracts.py:185` and `src/agent_rocko/harness_settings.py:216` | `SettingDefinition`, `normalize_settings` | The two settings systems: code-defined scoped keys, and the big saved document. |
| `src/agent_rocko/observability.py:423` | `ObservabilityAuthority` | Telemetry store: bounded SQLite segments, collector health. |
| `src/agent_rocko/product_state.py:1195` | `ProductStateProjection` | The one read-only product-state picture and its providers. |
| `src/agent_rocko/contract_spine/__init__.py` | package exports | The identity and message value objects (service, build, instance, capsule, session, operation, job, event, receipt, artifact...). |

## Every file

I read the code of the log, failure, index, observability, settings, artifact, retention and archive files closely. Rows marked "(from docstring)" were not opened beyond their top and the skeleton's name list. All 56 skeleton files appear once.

### Operation log, failures, search index

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/operation_debug_log.py` | 1899 | The durable, secret-safe operation log: `emit`, sanitiser, rotation to `.pending` then `.gz`, retention rule file, age-and-cap expiry, a tail reader that reads in pieces under locks, task-ID context (`task_ids`, `link_ids`), and `OperationLogHandler` that turns Python `logging` lines from `agent_rocko.*` into `python.logging` rows with repeat suppression. |
| `src/agent_rocko/log_failure.py` | 459 | Pure rules: decides whether a row is a failure and what its `{kind, code, words, facts}` are (tables of outcome words, codes, error classes). Also `failure_fields` (a writer declares a failure), `passed_on_fields`, `failure_line`, `failure_summary`. |
| `src/agent_rocko/log_failure_note.py` | 170 | `note_failure()`: the one-line call in an `except` block that writes a WARNING row saying why a place's work failed, with repeat counting (one row per key per minute, at most 32 IDs per code). Never raises. |
| `src/agent_rocko/log_detail.py` | 208 | The log detail level (`normal` or `full`, default `full`, read once from `AR_LOG_DETAIL`): builds typed per-tool-use and per-model-turn rows for CLI jobs and tool loops; keeps only whole, pattern-matching names and numbers. |
| `src/agent_rocko/log_index.py` | 2129 | The disposable search index `<log root>/index/log-index.sqlite3`: one thread, reads log files by identity (hash of first line), tables `rows`, `files`, `row_ids`, `task_links`, query methods with time budgets, retention (age and cap) of its own rows, rebuild on format change. |
| `src/agent_rocko/log_application_services.py` | 1982 | The `logs.read` application service: filters (time, words, level, component, outcome, event type, task ID followed through ties, failure filters), actions `records`, `event_types`, `failures`, stores `main`, `reads`, `guardian`, optional on-demand stores (event store, CLI jobs, artifacts), index-first with scan fallback, and a `searched` block saying what was covered. |
| `src/agent_rocko/runtime_fault_log.py` | 107 | `RuntimeFaultLog`: owns `python-faults/python-fault.log` and three archived tails (2 MiB each) so `faulthandler` traces survive log truncation. Linux only. |
| `src/agent_rocko/bounded_subprocess_output.py` | 240 | `BoundedSubprocessLogFile`: a child process writes straight to a file; a monitor thread trims it to a bounded window (default 64 MiB, 4 archives). Used by the ComfyUI, Omni, inference and runtime supervisors. |

### Observability (telemetry)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/observability.py` | 2412 | Content-free telemetry authority: SQLite history, collector registry and health, sinks for application audit, model executions, context projection and operation-log rows, `OperationLogSinkQueue`, and the `observability.read` and `resources.read` services (snapshot, query, trace, collectors, storage, logs). |
| `src/agent_rocko/observability_segments.py` | 192 | Splits the telemetry store into up to 8 files (main plus 7 segments) under one SQLite transaction; capacity and `storage()` report; never deletes. |
| `src/agent_rocko/observability_maintenance.py` | 104 | Offline command (`python -m`) that replaces full identity indexes with partial ones. Run only while AR is stopped. |
| `src/agent_rocko/telemetry_writer.py` | 115 | `TelemetryWriter`: one thread writes telemetry rows so the caller's thread never waits for the commit; queue of 4096; reports backlog each minute. |

### Settings

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/settings_contracts.py` | 504 | Strict contracts for the scoped Settings authority: scopes (`app`, `user`, `project`, `capsule`, `engine_profile`, `session`), `SettingDefinition` (type, default, bounds, apply mode), `SettingChange`, the four initial definitions (`INITIAL_SETTING_DEFINITIONS`, `:379`), bounds and error classes. |
| `src/agent_rocko/settings_store_home.py` | 387 | Added 2026-11-23. The one home (`<state>/settings/`) for the three small stores that used to sit in `models/` (harness settings, endpoint routes, on-demand setups), and their one-time carry-over: `settings_store_path` (`:50`), decision table `_decide` (`:112`), in-place install with SQLite's backup API, marker `<name>.carry-over.json`, private recovery of a hot journal. The old file under `models/` is never changed. |
| `src/agent_rocko/settings_application_services.py` | 331 | Binds `settings.read` and `settings.manage` (actions `apply`, `migrate_local_preferences`) over `SettingsAuthority`; scope authorisation; refusal text that points harness settings to `endpoints.harness_save`. |

### Product state

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/product_state.py` | 1514 | Read-only projection: watermarks, provider health, operation and artifact sections, supplemental sections, `ProductStateProjection` that composes independent providers and returns one snapshot (or one supplemental page). |
| `src/agent_rocko/product_state_domain_providers.py` | 1783 | Eight least-privilege providers, each choosing safe fields from one owner: orchestrator graph, optional components, private workers, global resources, VME projects, self-build status, telemetry, model routes. |

### Artifacts (saved media)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/artifact_budget.py` | 198 | Saved-media budget policy file `storage-budget.json` (total and per-category bytes, free-space reserve, default 256 MiB), checked at import time; `budget_status`, `budget_update`. Never deletes. |
| `src/agent_rocko/artifact_staging.py` | 259 | `ImportStaging`: per-import owner file with an OS lock and reserved byte count; `staging_preview` and `staging_apply` clear abandoned temporary files only after an exact review hash. |
| `src/agent_rocko/artifact_archive.py` | 259 | Export bundles (a ZIP stored as a new artifact, default 500 MiB cap, 10 GiB max), `retention_plan` (preview) and `apply_retention` (deletes exactly the previewed IDs; referenced or lineage-parent artifacts are kept), `storage_categories`. Adapted from the Omni donor's outputs router. |
| `src/agent_rocko/artifact_curation.py` | 381 | Pure contracts for the mutable overlay on an artifact per principal (tags, collections, notes; limits at `:20-28`): label normalisation, change tokens, batches of at most 64. No storage; `product_artifacts.py` applies it (`preview_curation_batch`, `apply_curation_batch`). Only the top was read. |

### Archives and retained data

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/historical_archive.py` | 1163 | `HistoricalArchiveIndex`: rebuildable SQLite/FTS5 projection of conversation events, permission-filtered search and recall; the canonical events stay in the event store. |
| `src/agent_rocko/execution_archive.py` | 369 | `ExecutionArchiveIndex`: execution metadata (operation, workload, tool, selector, status) beside history; no body text stored; refreshes in bounded steps. Shares `awareness/history.sqlite3`. |
| `src/agent_rocko/execution_archive_sources.py` | 397 | The read side of the execution archive: canonical, permission-separated source records read under a per-request read budget (`ExecutionReadBudget`, `ExecutionSourceReader`); never infers ownership from a session or indexes body text (from docstring and class list). |
| `src/agent_rocko/retained_data_compatibility.py` | 79 | Declares which capsule-memory formats this build reads and writes and judges whether a candidate build is compatible with the active one (self-build gate). |
| `src/agent_rocko/storage_archive.py` | 79 | Builds the guardian's `tar` of `/var/lib/agent-rocko`, `/var/cache/agent-rocko`, `/var/log/agent-rocko`, excluding mounted model and runtime volumes. Embedded in the Windows guardian (`native/windows_guardian/src/main.rs:1674`). |
| `src/agent_rocko/donor_source_archive.py` | 432 | Integrity check of the retained donor source under `config/product/donor-source` (`source-manifests.json`); metadata only; never imports or runs donor code. |
| `src/agent_rocko/donor_feature_dispositions.py` | 322 | Requires an exactly-once disposition (from `feature-dispositions.json`) for every verified donor archive entry (from docstring and constructor). |
| `src/agent_rocko/four_donor_behavior_index.py` | 1316 | Validates `config/product/four-donor-behavior-dispositions.json` against the four donors' source authorities (TQ, TTS, Omni, VME); metadata only. |

### Shared small utilities and registration

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/bounded_json.py` | 88 | `loads_bounded_json`, `read_bounded_json`, `read_bounded_bytes`: size-limited, duplicate-key-refusing, symlink-refusing JSON readers. Imported by about 159 modules. |
| `src/agent_rocko/internal_registration_store.py` | 449 | Persists internal listener registrations as a canonical snapshot and reconciles them at restart (drops expired leases, quarantines unmatched ones, demotes readiness). Used by `shared_ingress.py` and `legacy_api.py`. |
| `src/agent_rocko/work_path.py` | 1017 | `FrozenWorkPath`: one immutable value composing the assignment, cancellation, conversation, evidence, operation, receipt, review, steering, supervision and verification authority states; `to_dict` and `from_dict` replay. Used by `repository_vertical_slice.py` and `single_assignment_operation.py`. |
| `src/agent_rocko/work_path_view.py` | 107 | Duck-typed `render()` of a work path for status text. Used by `checkpoint_status.py`. |

### `contract_spine` package (value objects and validators; each identity class has `as_dict`, `to_json`, `from_json`)

Only `__init__.py`, `identity.py` and `job.py` were opened; the other rows come from module docstrings and the skeleton's import links. The identity chain by import: service, build, instance (`identity.py`), then capsule, session, operation, job; `event`, `receipt` and `artifact` build on job; `endpoint` on artifact; `model_placement` on endpoint; `lease` on session; `checkpoint` and `project_revision` on operation; `error` on identity.

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/contract_spine/__init__.py` | 309 | Re-exports every identity, schema-version constant and validator; also re-exports the ingress route planner from `..ingress_route_planner` (`:165`). |
| `src/agent_rocko/contract_spine/identity.py` | 151 | `ServiceIdentity`, `BuildIdentity`, `InstanceIdentity`; allowed service IDs are `agent_rocko` plus donors `tq`, `omni`, `tts`, `video_maker` (`:10-12`). |
| `src/agent_rocko/contract_spine/capsule.py` | 140 | `CapsuleIdentity` (instance plus capsule). |
| `src/agent_rocko/contract_spine/session.py` | 174 | `SessionIdentity`. |
| `src/agent_rocko/contract_spine/operation.py` | 153 | `OperationIdentity`. |
| `src/agent_rocko/contract_spine/job.py` | 106 | `JobIdentity` (operation plus `job_id`). |
| `src/agent_rocko/contract_spine/lease.py` | 127 | `LeaseIdentity`. |
| `src/agent_rocko/contract_spine/checkpoint.py` | 139 | `CheckpointIdentity`. |
| `src/agent_rocko/contract_spine/project_revision.py` | 142 | `ProjectRevisionIdentity`. |
| `src/agent_rocko/contract_spine/event.py` | 133 | `EventIdentity`. |
| `src/agent_rocko/contract_spine/receipt.py` | 133 | `ReceiptIdentity`. |
| `src/agent_rocko/contract_spine/artifact.py` | 118 | `ArtifactIdentity`. |
| `src/agent_rocko/contract_spine/endpoint.py` | 137 | `EndpointIdentity`. |
| `src/agent_rocko/contract_spine/model_placement.py` | 145 | `ModelPlacementIdentity`. |
| `src/agent_rocko/contract_spine/error.py` | 171 | `ErrorIdentity` (service, error code, context). |
| `src/agent_rocko/contract_spine/json_value.py` | 99 | Shared JSON validation, freezing (`freeze_json_value`) and size helpers used by the message contracts. |
| `src/agent_rocko/contract_spine/connection.py` | 314 | Client connection cursor, snapshot and event contracts (transport neutral). |
| `src/agent_rocko/contract_spine/control_workspace.py` | 352 | Bounded, checkpointable control workspace entries and snapshots. |
| `src/agent_rocko/contract_spine/retained_agent.py` | 643 | Retained-agent handle and bounded mailbox message and snapshot contracts. |
| `src/agent_rocko/contract_spine/candidate_delta.py` | 571 | Self-improvement candidate delta, evaluation, review and qualification contracts. |
| `src/agent_rocko/contract_spine/capability_invocation.py` | 277 | A capability invocation request (payload frozen and size-bounded). |
| `src/agent_rocko/contract_spine/ingress.py` | 606 | Listener leases (loopback only), capability registration, availability and discovery contracts. |
| `src/agent_rocko/contract_spine/supervision.py` | 504 | Process target, lifecycle command and readiness observation contracts. |
| `src/agent_rocko/contract_spine/discovery.py` | 750 | Helpers for "AppHub discovery-v2" records (validate, canonicalise, publish and unpublish a record file). No production importer found (see "Things that looked off"). |

## Connections

- **Called by**
  - `cli.py` (the `serve` command) builds and wires nearly everything here: `OperationDebugLog` via `DistroRuntimeComposition` (`distro_runtime.py:162`), the log index (`cli.py:906`), `ObservabilityAuthority` and `TelemetryWriter` (`cli.py:2086-2098`), `SettingsAuthority` (`:1685`), `ProductArtifactStore` (`:1686`), `ProductStateProjection` (`:2391`), and the `logs.read` binding (`:2872`).
  - Every module that logs imports `OperationDebugLog`; about 15 places construct their own sub-log (for example `harness_bootstrap.py:566,590,635,694,702,723`, `native_component_product.py:170`, `protocol_stdio.py:309,391`).
  - `contract_spine` is imported by about 73 modules (authorities, TTS, VME, self-build, comfy, shared ingress). Outside `src`, `packaging/linux/initialize_state.py` creates the first checkpoint with `SessionIdentity` and `RepositoryVerticalSliceOperation`.
  - `bounded_json` is imported by about 159 modules.
  - `product_application_services.py:1027-1113` calls the artifact budget, staging and archive functions; `orchestrator_application_services.py:2996-3075` calls the two archive indexes.
  - The page: `ui/operations-client.js:204` calls `/logs?...` and `:95` calls `/product/state`; `ui/endpoint-settings.js:983` saves harness settings; `ui/settings-client.js:3-4` calls `/settings`.
  - Rocko: the `application.logs.read` tool (`mediated_application_services.py:377-381`); `orchestrator_fabric.py:989` tells the master capsule to use it for "what failed".
- **Calls**
  - `application_services` (binding classes, errors), `model_call_watch` (`log_detail`, `log_failure_note` fetch the app's log through it), `model_provider` (`operation_debug_log` sanitises provider errors), `harness_event_store` (archives, artifact staging locks), `product_artifacts`, `product_operation_contracts`, `inference_team_specs`, `vme_project_store`, `cli_job_fabric` (log search reads CLI job rows), `model_cancellation`, `host_resource_pressure`, `hardware_setup`, `system_resource_observer`, `runtime_storage` and `source_tree_identity` (`storage_archive`), `internal_listener_authority`.
- **Runs as**
  - In the main server process inside the distro (`python run_service.py serve` then `agent_rocko.cli`), with these threads: `ar-operation-log-sync`, `ar-operation-log-compress`, `ar-log-index`, `ar-telemetry-writer`, an observability sink queue thread.
  - `RuntimeFaultLog` is started by `packaging/linux/run_service.py:15` before the application imports.
  - `storage_archive.py` runs as an isolated Python in the distro as root, started by the Windows guardian (`storage_archive.py:63-74`).
  - `observability_maintenance.py` is an offline command, run by hand with AR stopped.
  - `read_harness_settings.py` runs once per start from `start.sh`, before the server.
  - The Windows guardian writes its own `guardian-state/operations.jsonl`; this area only reads it (`log_application_services.py:754`).

## The log, end to end

**Where the log folders are.** The main log root is `AR_LOG_ROOT` (default `/var/log/agent-rocko` on Linux, `./logs` elsewhere: `distro_runtime.py:103-116`, `start.sh:18`). In it:
- `operations.jsonl` is the live file; `operations.lock` is its process lock (`operation_debug_log.py:479-480`).
- `operations.<UTC stamp>.<8 hex>.jsonl.pending` is a file just rotated; `.jsonl.gz` is the compressed result.
- `retention-rule.json` is the retention rule (`:78`).
- `reads/` is a second log with the same rules, holding successful read-only page requests and sampled page polls (`cli.py:788`, `:892`).
- `index/log-index.sqlite3` is the search index (`log_index.py:123-124`).
- `python-faults/python-fault.log` is the crash trace (`runtime_fault_log.py:45-49`).
- Component sub-logs sit in sibling folders (`harness/`, `resources/`, `components/`, `protocols/mcp`, `protocols/acp`, `workspace-commands`...), each its own `OperationDebugLog` with the count rule only.
- The Windows guardian's log is `guardian-state/operations.jsonl` (outside this folder tree; found through `AGENT_ROCKO_SOURCE_UPDATE_ROOT`, `log_application_services.py:754-758`).

**How a row is written.**
1. `emit` (`operation_debug_log.py:710`) takes `level`, `event_type`, `component`, `message`, `correlation` (IDs), `details`, `outcome`, `duration_ms`, `durable`. Names must be lowercase dotted identifiers (`:803-815`). Inside a `task_ids(...)` block the row also carries that task's IDs (`:107-115`).
2. `_Sanitizer` (`:253-367`) redacts values under credential-looking keys and the content keys `prompt`, `content`, `messages`, `text` and similar (`:146-162`), scrubs `Bearer x` and `token=x` text, cuts strings at 4096 characters, collections at 128 items, depth at 8 (`:39-41`).
3. The row has `schema_version 1.0.0`, `event_id log-<32 hex>`, `occurred_at`, `occurred_at_ns`, `process {pid, thread}`, `redactions`, `truncated` (`:832-852`; shape in `contracts/product/operation-debug-event.schema.json`).
4. **The standard failure block.** `_stamp_failure` (`:738`) calls `failure_of` (`log_failure.py:328`). A row is a failure when its outcome is in `FAILURE_OUTCOMES` (`:51`), its level is ERROR or CRITICAL, its details carry `error_code` or `failure_code`, the last word of its event type is `failed`, `failure`, `error`, `timeout`, `refused` or `rejected`, or the writer declared one with `failure_fields(...)` (`:385`). A cancel is not a failure unless declared (`:380-381`). The block is `{kind, code, words, facts}`: `kind` is one of ten (`network, provider, clock, process, input, permission, resource, internal, cancelled, unknown`, `:37`); `code` is the row's own fixed code, else the error class, else `unstated`; `words` is the row's own plain words; `facts` holds only typed values (`http_status, returncode, signal, limit, stopped_by, attempts`). A layer that passes a failure on that a lower layer already wrote marks it with `passed_on_fields` (`:414`) so it is counted once. A place that handles a failure itself calls `note_failure(...)` (`log_failure_note.py:114`).
5. `_encode_record` (`:651`) keeps a row under 64 KiB: drops the failure stamp first if that fits, else replaces details with a size and hash note.
6. Append under `_lock` plus the file lock (`:855-878`); sync on a background thread for errors and `durable=True` rows (`:873-876`, `:969`).
7. A row that cannot be written raises to its caller and is counted; the next row at least a minute later carries one `operation_log.write_failures` row (`:757-788`).
8. Record sinks run last and can never fail the write (`:879-886`): `LogIndex.wake` and the observability queue. Two big writers of rows live in `cli.py`: the first-party UI audit sink (`cli.py:1017`, routes read-only requests and page polls to the `reads/` log) and the application-service audit sink (`cli.py:1052`, one row per service call, with `ERROR`, `WARNING` or `INFO` by outcome).
9. Python `logging` from `agent_rocko.*` is routed in by `OperationLogHandler`, installed at serve start (`cli.py:1676`, `operation_debug_log.py:1830`), at most 8 different messages per source line per minute, repeats counted not written (`:1679-1686`).

**How the index is built and caught up.** `_start_log_index` (`cli.py:906`) first writes `retention-rule.json` into the main and `reads/` folders, emits one `operation_log.settings` row, then starts `LogIndex` on its own thread and registers `index.wake` as a record sink on both logs (`cli.py:953-959`). It is held until AR serves (`index.hold()`, `index.ready()`; or a 600 s fallback, `log_index.py:144`). Each pass (`run_pass`, `:580`) lists the log files, identifies each by the SHA-256 of its first line (`_identity`, `:926`), reads new whole lines from its saved offset in chunks, inserts rows with their failure columns, task IDs and ties, and forgets files that retention deleted (`_forget_gone`, `:1134`). Backfill rests three times as long as it works (`BACKFILL_REST_FACTOR`, `:152`), so a cold start does not slow AR. A search calls `catch_up` (`:659`) to ask for a pass and wait up to 2 s. A wrong-format or unreadable index is deleted and rebuilt from the logs (`_connect`, `:730`). The index is disposable: it holds nothing the logs do not.

**How the page and Rocko query it.** Both end at the `logs.read` service (`log_application_services.py:885`; route `GET /api/v1/logs`, scope `logs:read`, `config/product/application-services.json:575-600`). The page builds a query string in `ui/operations-view-model.js:973` and calls it through `ui/operations-client.js:204`; the debug report does the same (`ui/debug-report.js:74`). Rocko calls the model tool `application.logs.read` with a payload object; its tool text is `mediated_application_services.py:377-381`. Inside `_read` (`:906`): validate every filter (an unknown field is refused and the accepted list named, `:920-926`), expand a task ID through `task_links` and the delivery roots, then ask `_index_ready` (`:1365`). If the index is complete the answer comes from SQL; if it is carried over from an earlier start it answers at once from what it holds and says "lower bound"; if it is still reading old files or missing, the files are scanned with `OperationDebugLog.tail` (`operation_debug_log.py:1364`). Every answer carries `searched` (stores searched and not, span really covered, index or scan, `cut_by_limit`, `cut_by_time`). Actions: `records` (default), `event_types`, `failures` (counts by kind, code, event type, component, with the newest failure rows and a one-sentence `summary`). Stores: `main`, `reads`, `guardian` (read-only, newest 16 MiB, never indexed), plus `include` of `event_store`, `cli_jobs`, `artifacts` by task ID. A separate, older reader `observability.read action=logs` also calls `OperationDebugLog.tail` (`observability.py:2174-2215`).

**How old rows are trimmed.**
- Files: `_rotate_if_needed` (`operation_debug_log.py:1039`) renames at 32 MiB. For a folder with `retention-rule.json`, `_expire_by_rule` (`:1088`) on the compress thread deletes rotated files whose rows are all older than the history days, then the oldest while the folder is over its cap; the newest rotated file always stays; a rule file that cannot be read deletes nothing. A folder without the file keeps the newest 8 rotated files (`:1048-1053`). It is checked on rotation and at least hourly on a write (`:67`, `:861-865`). A removal writes one `operation_log.archives_expired` row.
- Index rows: `_retain` (`log_index.py:1154`) removes rows older than the history days, then the oldest rows while the index is over its cap, in rounds of about one second of work; each store's "floor" rises with what left, and a search below the floor says so.

## Settings

**Two systems, not one.**

| | Scoped durable Settings | Harness settings |
|---|---|---|
| What it holds | Four keys: `general.show_welcome`, `appearance.theme`, `appearance.density`, `appearance.motion` (`settings_contracts.py:379-436`) | About 60 optional fields: routes, limits, logs, Full auto stops, CLI behaviour, payload folder (`harness_settings.py:54-95`) |
| Defined | Code: `SettingDefinition` list `INITIAL_SETTING_DEFINITIONS` | Code: `OPTIONAL_FIELDS` and `normalize_settings` (`:216`) |
| Validated | `SettingDefinition.validate_value` (`settings_contracts.py:260`): type, enum, min, max, length; secrets refused | `normalize_settings`: unknown fields refused with the closest allowed names (`harness_settings.py:193-221`), per-field range checks |
| Stored | `<state>/settings/settings.sqlite3` (`settings_authority.py:132`): scope documents, values, command receipts, events | `<state>/settings/harness-settings.sqlite3`, document `harness-startup` (`harness_settings.py:20,527`), revision-checked |
| Read | `settings.read` (`settings_application_services.py:175`), scopes `app:agent-rocko` and `user:<principal>` only | `HarnessSettingsStore(state_root).snapshot()` from many modules; env variables exported at start |
| Person changes it | Settings page: `ui/settings-client.js:398` sends `settings.manage action apply` | Settings page: `ui/endpoint-settings.js:983` sends `endpoints.harness_save` |
| Rocko changes it | Same `settings.manage` tool | `application.models.fleet.effects {"action":"endpoints.harness_save","settings":<all saved settings with the change>,"expected_revision":<n>,"command_id":<new>}` (text at `settings_application_services.py:34-44`) |
| When it applies | Per definition: `live`, `new_work_only` or `restart_required` | Always on restart (`endpoint_configuration_service.py:380`); `start.sh:108-121` exports it |

**Rules that apply to both paths.**
- Revision check: a save names the revision it started from and is refused as a conflict if another save happened (`settings.revision_conflict`, `endpoints.harness_save` via the store's revision rule).
- A model's request may not change six "person-only" settings under any Full auto grant (`harness_settings.py:46-53`; enforced at `endpoint_configuration_service.py:364-371`): self-install of safety-check builds, which Full auto stops run unasked, "Full auto never asks" (typed `UNLOCK`), Windows Python path, payload folder and address.
- Launch environment wins: a value already set in the process environment shows up as `overridden` and is not replaced (`harness_settings.py:703-708`, status in `AR_SAVED_HARNESS_SETTINGS`).
- Log-related harness fields and their environment names: `log_history_days` to `AR_LOG_HISTORY_DAYS`, `log_disk_cap_mb` to `AR_LOG_DISK_CAP_MB`, `log_detail` to `AR_LOG_DETAIL`, `page_poll_rows` to `AR_LOG_PAGE_POLL_ROWS` (`harness_settings.py:664-668`); validation ranges are imported from `operation_debug_log` (`:377-392`).

## The state root

The real state root is `AR_STATE_ROOT`, default `/var/lib/agent-rocko` inside the distro (`start.sh:11`, `distro_runtime.py:101`); on a non-Linux run the default is `./state` (`distro_runtime.py:105`). The `state/` folder in this checkout has 25 folders and no loose files; I listed names only and opened nothing. Owners below come from the code that builds each path. The disposition column is `FOLDERS` in `harness_retention_preview.py:39-61`, the code's own table of what a read-only cleanup preview may read.

| Folder in `state/` | Owning module (path built at) | What lives there | User data or purgeable |
|---|---|---|---|
| `artifacts` | `product_artifacts.py:436-439` (built `cli.py:1686`) | Saved media: `blobs/sha256`, `artifact-manifests.sqlite3`, `temporary/`, `storage-budget.json` | User data (the media library). Never deleted automatically; preview marks it "a separate store" |
| `awareness` | `orchestrator_fabric.py:723-739` | `history.sqlite3` (historical and execution archives), `implementation.sqlite3` | Rebuildable projections of events and source |
| `canvases` | `CanvasAuthority`, `cli.py:2345` | `canvases.sqlite3` | User data |
| `component-updates` | `native_cli_runtime.py:64`, `claude_sdk_runtime.py:25` | Staged component downloads and CLI runtimes | Installed software, not a cache (`runtime_storage.py:1-6`) |
| `components` | `optional_components.py:595`, `native_component_product.py:170` | Installed optional components and their state | Installed software |
| `connectors` | `connector_application_services.py:111` | Connector (sign-in based) state | User data, sensitive |
| `controls` | `cli.py:2793` | `control-receipts.sqlite3` | Records |
| `creator` | `comfy_private_supervisor.py:1204` | ComfyUI private supervisor files | Mixed; walked by the preview |
| `credentials` | `provider_credentials.py:45` | Provider credentials | Never opened by any preview or by this map |
| `ecosystem` | `agent_skill_packages.py:530` | Imported Agent Skills packages | User-imported content |
| `harness` | `harness_bootstrap.py:343,639-647,716-723`; `orchestrator_fabric.py:740` | Route state, account facts, person clock, model-call record, capsule memory, immutable harness artifacts, CLI homes (`native-cli`, never read) | User data |
| `hosted-media` | `cli.py:1831` | Hosted media job documents | Records |
| `identity` | `first_party_ui.py:365` | `first-party-ui.sqlite3` (page sessions) | Records |
| `inference-fleet` | `cli.py:2797` | Inference team adoption records | Records |
| `ingress` | `cli.py:2129,3000` | `remote-clients.sqlite3` (remote credentials metadata) | Sensitive records |
| `jobs` | `cli.py:1784-2027` | Creative resource leases, VME application, job documents | Records |
| `learning` | `harness_bootstrap.py:716` | Learned artifacts | User data |
| `lifecycle` | `distro_runtime.py:38-39`, `protocol_stdio.py:393` | `distro-containment.sqlite3`, `private-workers.sqlite3` | Records |
| `models` | `harness_settings.py:527`, `endpoint_configuration.py:145`, `comfy_private_supervisor.py:575`, `omni_private_worker.py:1485` | `harness-settings.sqlite3`, `endpoints.sqlite3`, and model weights (`hub/`, `official-diffusers/`) | Mixed: user settings and weights share one folder (see "Things that looked off") |
| `observability` | `cli.py:2087` | `observability.sqlite3` and `.segment-0001..0007.sqlite3` telemetry | History; never trimmed automatically |
| `product` | `cli.py:1757-1761` | `operation-identities.sqlite3` | Records |
| `self-build` | `production_self_build.py:411`, `self_build_workspace.py:865` | Self-build source copies and records | Large (about 140,000 files per the preview text) |
| `settings` | `settings_authority.py:132`, `settings_store_home.py:50` | `settings.sqlite3`; since 2026-11-23 also `harness-settings.sqlite3`, `endpoints.sqlite3`, `on-demand.sqlite3` and their `.carry-over.json` markers | User data |
| `ui-models-smoke-20260831-214034` | none found in `src` or `tests` | unknown (not opened) | Looks like a stray test folder; not in the preview's table |
| `workspaces` | `cli.py:1689-1709` | `workspace-experiments.sqlite3`, `git-publications.sqlite3` | User work records |

Not present in `state/` but created at run time by the code: `cli-jobs` (`cli.py:2877`), `resources` (`start.sh:26-27`), `harness/artifacts`, `recovery-inbox`, `application-updates`, `backups`. The code marks as disposable only: the log index (rebuildable), `awareness` projections (rebuildable), `backups` and `*.sqlite3.retired-*` / `.before-*` copies (migration copies, `harness_retention_preview.py:51,65-66`), and `dev-tests` (test scratch, `:56`). Everything else the app treats as authoritative.

## Retention

| What | Kept how long | Default | Where set |
|---|---|---|---|
| Main log and `reads/` log files | Rotated files by age, then oldest first while over the cap; newest rotated file always stays | 7 days (range 1-365); 2048 MiB in all: main 50 percent, reads 10 percent, index 40 percent (`operation_debug_log.py:60-67`) | Settings `log_history_days` and `log_disk_cap_mb` (range 256 to 1,048,576 MiB) to `AR_LOG_HISTORY_DAYS`, `AR_LOG_DISK_CAP_MB`; rule file written at start (`cli.py:918-920`); applies on restart |
| Other component sub-logs (`harness/`, `components/`, `protocols/...`) | Newest 8 rotated files of 32 MiB each | 8 (max 64) | Constructor argument only (`operation_debug_log.py:38,486`); no setting |
| Log search index rows | Older than the history days, then oldest while over its cap | 7 days; 40 percent of the cap (about 819 MiB at default) | Same two settings (`log_index.py:435-436`) |
| Log detail rows (per tool use and model turn) | Same as the log | `full` | Setting `log_detail` (`normal` or `full`) |
| Telemetry store | Not deleted. It fills bounded segments and then refuses to append | 100,000 events or 128 MiB per segment, 8 files, 2 GiB total (`observability_segments.py:15-18`, `observability.py:49`, `cli.py:2086-2092`) | Constants only |
| Scoped Settings history | Oldest events and command receipts pruned (`settings_authority.py:1014-1060`); scope documents are not pruned, a new one is refused past the cap (`:874`) | 100,000 events, 10,000 receipts, 10,000 scope documents (`settings_contracts.py:24-27`) | Constants |
| Harness settings | Every save is a new revision; saves are refused past revision 1023 | 1024 (`harness_settings.py:22,547`) | Constant |
| Saved media artifacts | Never deleted automatically; explicit preview then apply by `older_than_days` and/or `max_total_gb` | No budget; free-space reserve 256 MiB (`artifact_budget.py:21`) | `storage_budget_update`, `retention_preview`, `retention_apply` actions (`product_application_services.py:1027-1113`) |
| Interrupted import files | Cleared only on request, by exact review hash | none | `staging_preview`, `staging_clear` |
| Export bundles | Are artifacts, so same as above | Cap 500 MiB, max 10 GiB | `max_total_bytes` per request |
| Python crash traces | 1 live file and 3 archived tails of at most 2 MiB each, rotated at each start | 3 | `runtime_fault_log.py:11-12` |
| Private-process output logs | Newest 64 MiB window plus 4 archives | 64 MiB x 4 (max 1 GiB x 16) | `bounded_subprocess_output.py:12-15` |
| Idle project copies | Cleared after idle days | 7 (range 0-365) | Setting `project_copy_days` (`workspace_copy_retirement.py:50-51`; outside this area) |
| Older engine copies | Kept after a newer one is selected | 0 (range 0-16) | Setting `old_engine_copies` (`harness_settings.py:39-40`) |
| History and execution archives | Rebuildable; not trimmed by age | refresh reads at most 100,000 events per pass (`historical_archive.py:28`) | Constants |
| Browser incidents | Last 20 in the page's local storage under `agent-rocko.debug-incidents.v1` | 20 | `ui/debug-report.js:5,34` |

`harness_retention_preview.py` is a read-only preview of what a cleanup could free; it deletes nothing (docstring `:1`).

## `contracts/` (JSON schemas, 164 files)

`pyproject.toml:53-61` ships the three folders into an installed copy as `agent_rocko_contracts/{foundation,product,spine}`. Most schemas describe shapes for people and tests; the Python validators are hand-written in code, not generated from the schemas.

### `contracts/foundation` (5 files)

Resource contracts. Read by tests (for example `tests/foundation/test_resource_lease_authority.py:53-55`), which compare the Python in `resource_contracts.py` and `resource_lease_contracts.py` with the schema. Nothing loads them at run time.

| File | Describes |
|---|---|
| `resource-admission.schema.json` | Resource admission request and result |
| `resource-budget.schema.json` | Total, interactive reserve and recovery reserve budgets |
| `resource-lease.schema.json` | An issued resource lease and its state transitions |
| `resource-observation.schema.json` | One caller-supplied observation of resource usage |
| `resource-pressure-assessment.schema.json` | Pressure and headroom assessment from an observation |

### `contracts/spine` (37 files)

Mirrors of the `contract_spine` Python package; each is read by its test in `tests/contract_spine`. Nothing loads them at run time.

| Schema | Python counterpart |
|---|---|
| `service-identity`, `build-identity` | `contract_spine/identity.py` |
| `capsule-identity`, `session-identity`, `operation-identity`, `job-identity`, `lease-identity`, `checkpoint-identity`, `project-revision-identity`, `event-identity`, `receipt-identity`, `artifact-identity`, `endpoint-identity`, `model-placement-identity`, `error-identity` (`.schema.json` each) | the module of the same name |
| `capability-invocation` | `capability_invocation.py` |
| `capability-registration`, `capability-discovery`, `internal-listener-lease` | `ingress.py` |
| `process-target`, `lifecycle-command`, `readiness-observation` | `supervision.py` |
| `connection-cursor`, `connection-snapshot`, `connection-event` | `connection.py` |
| `control-workspace-entry`, `control-workspace-snapshot` | `control_workspace.py` |
| `retained-agent-handle`, `agent-mailbox-message`, `agent-mailbox-snapshot` | `retained_agent.py` |
| `candidate-delta`, `candidate-evaluation`, `candidate-review`, `candidate-qualification` | `candidate_delta.py` |
| `discovery-v2` | `discovery.py` |
| `repository-vertical-slice` | `repository_vertical_slice.py` (outside this area) |
| `shared-ingress-checkpoint` | `shared_ingress.py` (from name; not opened) |

### `contracts/product` (122 files)

Loaded at run time by `api_contracts.py`: every `*.schema.json` is listed with its size and SHA-256 in the generated manifest (`generate_api_manifest`, `:1066-1106`, glob at `:1074`), and the `contracts.read` service serves one by name (`:1265-1287`). `agent-rocko-openapi-v1.json` (509 KB) and `agent-rocko-api-manifest-v1.json` (22 KB) are generated (`write_api_contract_package`, `:1109`); with them `contracts/product` also gets regenerated `capsule-memory-request`, `self-build-request`, `orchestration-workflow-request`, `contract-read-request` (from `harness_request_schemas.py`) and `comfy-launch` (start options injected from `comfy_start_options`).

| Family | Files (`.schema.json` unless noted) |
|---|---|
| API surface | `acp-server-message`, `mcp-server-message`, `openai-compatibility-v1`, `api-contract-manifest`, `api-examples-v1`, `application-service-catalog`, `application-service-http-response`, `contract-read-request`, `headless-harness`, `first-party-ui-session`, `agent-rocko-product`; generated `agent-rocko-openapi-v1.json`, `agent-rocko-api-manifest-v1.json` |
| Operation and product state | `product-operation-snapshot`, `product-event-page`, `product-state-snapshot`, `product-state-supplemental-snapshot`, `durable-operation-graph`, `job-document-snapshot`, `product-doctor`, `diagnostic-bundle`, `windows-guardian-state`, `installed-product-replacement` |
| Records and settings | `operation-debug-event` (the log row), `observability-event`, `observability-collector`, `settings-command`, `settings-event-page`, `settings-mutation-result`, `settings-snapshot` |
| Artifacts and canvas | `product-artifact-manifest`, `artifact-range`, `artifact-curation`, `canvas-snapshot`, `canvas-directory-page`, `canvas-event-page`, `canvas-mutation-receipt` |
| Agents, harness, tools | `agent-graph`, `agent-skill-package`, `harness-event`, `harness-routing-policy`, `harness-routing-receipt`, `model-execution`, `mediated-tool-definition`, `mediated-tool-invocation`, `mediated-tool-receipt`, `mediated-tool-approval`, `mediated-model-tool-outcome`, `mediated-backend-tool-binding`, `mediated-external-operation`, `mediated-git-publication`, `mediated-web-request`, `orchestration-workflow-request`, `orchestrator-chat-transcript`, `orchestrator-inbox-page`, `capsule-memory-request`, `context-checkpoint`, `execution-archive`, `historical-archive`, `historical-failure-curriculum`, `implementation-graph`, `policy-evaluation`, `learned-artifact`, `learning-trajectory`, `offline-planner-fixture` |
| Self-build and installs | `self-build`, `self-build-request`, `self-build-qualification`, `self-build-promotion`, `reviewed-candidate-command`, `native-artifact-acquisition`, `native-component-installation`, `native-component-release`, `native-component-release-journal`, `native-component-release-plan`, `native-component-review-bundle`, `qualified-native-component-lock`, `component-pack-lock`, `optional-component-catalog`, `optional-component-first-run`, `optional-component-plan`, `optional-component-state`, `optional-component-transaction`, `shared-python-graph`, `tts-engine-lock-status`, `distro-containment` |
| Resources and workers | `global-resource-broker`, `global-resource-configuration`, `global-resource-preemption`, `global-resource-tts-job`, `global-work-scheduler`, `resource-concurrency-tuning`, `resource-governed-native-process`, `private-worker-catalog`, `private-worker-lifecycle`, `inference-fleet-preset-catalog`, `inference-team-adoption`, `inference-team-spec-catalog`, `remote-ingress-configuration`, `remote-ingress-credential`, `remote-node` |
| Creative engines | `comfy-api-workflow`, `comfy-launch`, `comfy-workflow-materialization`, `comfy-workflow-operation`, `finished-media-operation`, `finished-media-plan`, `media-audio-operation`, `omni-application-operation`, `omni-comfy-lock-inventory`, `omni-engine-catalog`, `omni-source-transfer`, `tts-application-operation`, `vme-audio-operation`, `vme-beat-analysis-operation`, `vme-beat-analysis-receipt`, `vme-beat-map`, `vme-optional-dependency-ledger`, `vme-production`, `vme-project-foundation`, `vme-render-operation`, `vme-timeline-command` |

Schemas with their own tests: `test_product_state_contract_schemas.py` (product state), `test_settings_contract_schemas.py` (settings), `test_private_worker_contract_schemas.py` (private workers), `test_harness_contract_schemas.py` (harness requests). `vme-project-foundation.schema.json` is also named in `vme_project_store.py`.

## `config/` (static catalogs, locks and build payload)

`config/foundation` is an empty folder (see "Things that looked off"). Shipped into an installed copy as `agent_rocko_config/product` only for the top-level `*.json`, `component-locks/*.json`, `component-packs/*.json` and `component-pack-assets/*.json` (`pyproject.toml:53-57`); the rest comes from the source tree or the payload home. Code finds each file in order: the source checkout (`Path(__file__).parents[2] / "config" / ...`), then the installed `agent_rocko_config`, then `/usr/local/share/agent-rocko/source/config/...` (for example `application_services.py:1673-1693`, `shared_dependency_graph.py:125-128`).

### `config/product` top-level files (24)

| File | Describes | Loaded by |
|---|---|---|
| `agent-rocko.json` | Installed product manifest (service ID, ingress port 10190, distribution) | `product_registry.py:24,58`, `product_operations.py:326`, `product_source.py:11`, `orchestrator_fabric.py:8873` |
| `application-services.json` | Catalog of 71 application capabilities: routes, scopes, limits | `application_services.py:103-108,1701` |
| `api-examples-v1.json` | 305 request examples used for the OpenAPI document | `api_contracts.py:632` |
| `optional-components.json` | Catalog of 87 optional components and shared dependency groups | `optional_components.py:42,142` |
| `shared-python-graph.json` | Shared direct-Python dependency graph | `shared_dependency_graph.py:30,125` |
| `tts-engine-lock-status.json` | Dependency and pack-lock status for 34 TTS entries | `tts_dependency_locks.py:39,119` |
| `inference-fleet-presets.json` | 20 inference-fleet presets | `inference_fleet_presets.py:44,77` |
| `inference-team-specs.json` | Reusable team specifications (10 role kinds, 4 teams) | `inference_team_specs.py:63,136` |
| `omni-engines.json` | 13 Omni engines | `omni_engine_catalog.py:86,91` |
| `private-workers.json` | Private worker catalog (2 workers) | test only (`test_private_worker_contract_schemas.py`); not found loaded by `src` |
| `remote-ingress.json` | Remote ingress credential defaults and request policy | `remote_ingress.py:71,1072` |
| `published-skill-routes.json` | Published skill routing assignments (empty) | `published_skill_routing.py:37,219` |
| `retained-data-formats.json` | Capsule-memory format versions read and written | `retained_data_compatibility.py:12` (the code also builds the same contract itself, `:18`) |
| `four-donor-behavior-dispositions.json` | Decisions for every named donor behaviour | `four_donor_behavior_index.py:33` |
| `comfy-custom-node-payload.json` | Comfy custom-node payload listing | `comfy_custom_node_payload.py:24` |
| `comfy-source-transfer.json` | Where bundled ComfyUI source came from (commit, hash, files) | `comfy_custom_node_payload.py:31`; `test_comfy_source_layout.py` |
| `comfy-source-sbom.cdx.json` | CycloneDX bill of materials for ComfyUI (817 components) | test only (`test_comfy_source_layout.py`) |
| `omni-comfy-lock-inventory.json` | Static lock evidence for Omni and Comfy | test only |
| `omni-source-transfer.json` | Omni source transfer record | test only |
| `creative-donor-transfer.json` | 45 creative donor features and their status | test only |
| `native-host-build-receipt.json` | Receipt of the Windows host build (35 source files, tests passed) | tests only (`test_portable_source_refresh.py`, `tests/packaging/...`) |
| `offline-planner-heldout-v1.json` | 20 held-out planner cases | test only (`test_h5_benchmarked_learning_qualification.py`) |
| `vme-optional-dependencies.json` | VME optional dependency ledger | test only (`test_vme_optional_dependencies.py`) |
| `vme-ffmpeg-runtime-lock.json` | Pinned ffmpeg runtime for VME | tests only (`test_vme_optional_dependencies.py`, `test_mixed_rootfs_replacement.py`) |

### `config/product` subfolders

| Folder | Content | Loaded by |
|---|---|---|
| `component-locks/` (15 `.json`) | Qualified native component locks (Codex and Grok CLI, llama.cpp variants, ik-llama, beellama, ninfer, audio.cpp, fluidsynth) | `qualified_native_component.py:48` |
| `component-packs/` (63 `.json`) | Component pack locks (inference engines, TTS, Whisper, and others) | `component_packs.py:596-614` (at most 512 files) |
| `component-pack-assets/` (167 files, 1.1 GB: 84 `.blob`, 59 `.json` SBOMs, `tts.kokoro-en` model assets) | Large assets the pack locks name | `payload_home.py:39`, `python_release_preparation.py:372`, `python_environment_use.py` |
| `python-wheels/` (71 `.whl`, 1.0 GB) | Adapted and built Python wheels | `python_environment_use.py:23`, `shared_dependency_graph.py:45`, `payload_home.py:39` |
| `native-artifacts/` (11 `.tar.gz`, 6.8 GB) | Prebuilt engine and tool archives (llama.cpp variants, ik, ninfer, audio.cpp, fluidsynth) | `native_component_product.py:202-222`, `native_artifact_acquisition.py:550`, `payload_home.py:39` |
| `browser-runtime/` (1 `.json`, 1 `.tar.gz`, 102 MB) | Chromium headless shell | Installed by `packaging/linux/install_browser_runtime.py` (from name, not opened). `self_build_workspace.py:59-62` lists this folder and the three other payload folders below as excluded from self-build workspace copies |
| `harness-library/` (195 files: `tq-source`, `tq-tool-source`, `tq-required-tool-source`, 6 manifest and disposition `.json`) | Retained TQ harness source, skills, profiles and tools, with dispositions | `orchestrator_fabric.py:8781` (`HarnessBehaviorLibrary` and the other three ledgers), `skill_catalog.py:21` |
| `donor-source/` (187 files: `omni-backend`, `omni-skills`, `tts-backend`, `tts-installers`, `tts-skills`, `vme-ai-prompts`, `vme-backend`, plus `source-manifests.json`, `feature-dispositions.json`) | Retained donor source, evidence only | `orchestrator_fabric.py:8835`, `four_donor_behavior_index.py:373` |

The wheels, native archives and pack assets are the "payload": `payload_home.py:1-19` says AR looks for them in the file store, then the payload folder (default this installation's `config/product`), then the payload address.

### `config/migration` (2 files)

| File | Describes | Loaded by |
|---|---|---|
| `f0-donor-service-registry.json` | The four donor services (TQ, Omni, TTS, video maker) | `tests/foundation/test_product_registry.py` only |
| `ui-control-transfer-ledger.json` | Inventory of UI controls transferred from the donors (inventory date 2026-08-30) | `tests/foundation/test_ui_control_transfer_ledger.py` only |

## Where its data lives at run time

- **Logs** (disposable apart from audit value): `$AR_LOG_ROOT` (`/var/log/agent-rocko`): `operations.*`, `reads/`, `index/`, `python-faults/`, component sub-logs, private-process logs next to each supervisor.
- **State** (user data and records): `$AR_STATE_ROOT` (`/var/lib/agent-rocko`) as in the table above.
- **Cache** (`/var/cache/agent-rocko`): not owned here, but the guardian archives it together with state and logs (`storage_archive.py:50`).
- **Windows**: `guardian-state/operations.jsonl` (read-only here); browser local storage for incidents.
- **Product source and data files**: `config/` and `contracts/` in the checkout; installed copies under `agent_rocko_config/` and `agent_rocko_contracts/` (`pyproject.toml:53-61`).

## Settings and switches

Environment variables and flags that change this area:

| Name | Effect | File:line |
|---|---|---|
| `AR_LOG_ROOT`, `AR_STATE_ROOT` | Roots of logs and state | `distro_runtime.py:108-116`, `start.sh:11,18` |
| `AR_LOG_HISTORY_DAYS`, `AR_LOG_DISK_CAP_MB` | History days and disk cap (invalid values fall back to the default) | `operation_debug_log.py:60-65,389-405` |
| `AR_LOG_DETAIL` | `normal` or `full`, read once at import | `log_detail.py:36-42` |
| `AR_LOG_PAGE_POLL_ROWS` | Whether page-poll rows are written (default sampled, one per 60 s) | `cli.py:813-815,843` |
| `AR_SAVED_HARNESS_SETTINGS` | Status of the settings applied at start (revision, hash, overridden fields) | `harness_settings.py:28,727` |
| `AGENT_ROCKO_SOURCE_UPDATE_ROOT` | Locates the guardian log | `log_application_services.py:757` |
| `AR_PAYLOAD_HOME`, `AR_PAYLOAD_FOLDER`, `AR_PAYLOAD_ADDRESS` | Where large build payload is found (outside this area, read from `config/product`) | `payload_home.py:38`, `harness_settings.py:91-92` |
| `AR_OLD_ENGINE_COPIES`, `AR_HARNESS_PROJECT_COPY_DAYS` | Retention of engine and project copies | `harness_settings.py:39`, `workspace_copy_retirement.py:52` |

## Tests

- `tests/foundation`: operation log and log search about 31 files (`test_log_*`, `test_operation_debug_log.py`, `test_scan1_log_read.py` to `test_scan3_log_read.py`, `test_guardian_log_347a.py`); observability and telemetry 10 (`test_observability*.py`, `test_telemetry_writer.py`); settings 8 (`test_settings_*.py`, `test_harness_settings.py`, `test_set1_settings_save_names_its_keys.py`); artifacts 4 (`test_artifact_archive/budget/curation/staging.py`); product state 3; archives and donors 9 (`test_historical_archive.py`, `test_execution_archive*.py`, `test_donor_*.py`, `test_four_donor_*.py`); also `test_work_path*.py`, `test_retained_data_compatibility.py`, `test_runtime_fault_log.py`, `test_internal_registration_*.py`, `test_api_contracts.py`.
- `tests/contract_spine`: 24 test files, one per contract; many read `contracts/spine/*.schema.json` (for example `test_lease_identity.py:34`).
- `tests/packaging`: `test_storage_archive.py`, `test_harness_settings_startup.py`.
- `tests/ui`: Node tests such as `operations-client.test.mjs`, `operations-view-model.test.mjs`, `debug-report.test.mjs`, `operation-log-partial.test.mjs`, `settings-client.test.mjs`, `settings-startup-recovery.test.mjs` (175 `.mjs` files in all).
- `src/agent_rocko/self_build_tests`: `test_log_recovery.py`, `test_native_diagnostics.py` (uses the logs binding).

## Things that looked off

1. **Harness settings stop saving after 1,024 revisions.** `MAX_REVISIONS = 1024` (`harness_settings.py:22`) and `save()` requires `expected_revision` between 0 and 1023 (`:547`). Each save adds a revision (`job_document_store.py:739`), and Rocko may save too. Confirmed in code; I did not read the live revision, so I do not know how close it is.
2. **(Fixed in source 2026-11-23, see `bugs.md` B4: the stores moved to `settings/`; the text below describes the state before.) User settings share a folder with model weights.** `harness-settings.sqlite3` and `endpoints.sqlite3` sit in `state/models/` (`harness_settings.py:527`, `endpoint_configuration.py:145`), next to `hub/`. `runtime_storage.py:30` lets `models` be its own volume and `storage_archive.py:20-37` leaves a configured model root out of the guardian's backup. Paths confirmed; the consequence (settings and routes on the model volume and absent from the backup) is suspected, not run. Fits poorly with "keep user data out of disposable caches" in AGENTS.md.
3. **Two settings systems.** The scoped authority holds four UI preferences (`settings_contracts.py:379-436`); about 60 other settings live in the harness document. The refusal text `HARNESS_SETTINGS_ELSEWHERE` (`settings_application_services.py:34-44`) exists because a model was refused about 20 times. Confirmed. Worth a reviewer's look against the "all settings a person can change, Rocko can change" rule.
4. **`contract_spine/discovery.py` (750 lines) has no production importer.** Only `tests/contract_spine/test_discovery_v2.py` imports it; it talks about "AppHub", and it is not re-exported by `contract_spine/__init__.py`. Suspected dead code in this product (grep over `src/agent_rocko`).
5. **`four_donor_behavior_index.py` (1316 lines) is constructed only by its test** (`tests/foundation/test_four_donor_behavior_index.py`); `orchestrator_fabric.py:8835-8846` builds only the archive and ledger. Suspected not wired into the running app.
6. **Stale comment.** `work_path_view.py:3-5` says `work_path` may be "possibly still missing"; `work_path.py` exists and is imported elsewhere. Confirmed.
7. **Empty `config/foundation/`.** The working tree shows `config/foundation/service-registry.json` and `contracts/foundation/service-registry.schema.json` deleted (git status at start), leaving an empty folder. Confirmed by listing.
8. **Absolute build path in a shipped config file.** `config/product/native-host-build-receipt.json` records `source=E:\AgentRocko\native\windows_host`. Confirmed; a portability smell for a receipt that tests read.
9. **Unowned folder in `state/`.** `state/ui-models-smoke-20260831-214034` has no owner in `src` or `tests` and is not in `harness_retention_preview.FOLDERS`; the preview's docstring says an unregistered entry makes a run incomplete (`:13-15`). Suspected stray test scratch.
10. **Telemetry capacity is a hard stop, not a rolling window.** `observability_segments.py:133` raises when all 8 files are full; there is no age trimming. The parameter `max_events` is per segment (`:183`) but named like a total. Confirmed.
11. **Fixed numbers in the log**: 32 MiB per file, 64 KiB per row, 4096-character strings, 8 retained files for sub-logs (`operation_debug_log.py:36-41`) are constants; only history days and the disk cap are settings, and only the main and `reads/` folders get them (`cli.py:918`). Confirmed.
12. **Harmless type slip.** `artifact_budget.py:181` passes the integer `untracked_entries` where `_check` expects the list `unknown`; it only tests truthiness. Confirmed.
13. **Layering.** `contract_spine/__init__.py:165` imports from `..ingress_route_planner`, which in turn imports `contract_spine.identity` and `.ingress`; it works only because those submodules are imported first. Confirmed.
14. **`LOGGING_EXCLUDED`** (`operation_debug_log.py:1670`, `:1798`) names a logger outside the one logger the handler is attached to, so the check can never fire today; it is a safeguard. Suspected redundant.
15. **Log setting changes need a restart.** `log_detail` is read once at import (`log_detail.py:41`) and the retention rule file is written once at start (`cli.py:918`). By design (comments say so), noted because the page's Settings does not change the running logs.
16. **Mismatched `$id`.** `contracts/product/operation-debug-event.schema.json:3` has `$id .../contracts/operation-debug-event.schema.json` (no `/product/`), unlike the generated request schemas (`harness_request_schemas.py:25`). Confirmed, cosmetic.
17. **Not searched:** `packaging` and a few folders were refused by the search guard, so I read `packaging/linux/start.sh`, `run_service.py`, `read_harness_settings.py` and `initialize_state.py` directly and listed other packaging files by name only. Other launchers could also touch these modules.
