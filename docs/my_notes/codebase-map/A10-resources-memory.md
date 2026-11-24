# A10 Resources: memory, GPU, scheduling

Scope: 24 files under `src/agent_rocko`, about 14,500 lines. Mapped from the checkout, not the installed copy. Read-only job; nothing was run.

Vocabulary the code uses without explaining. `H1`, `H2`, `H3` are internal generation names that appear in docstrings and error text. From the code: `H2` is the global resource broker and its leases (this whole area), `H3` is the durable operation graph (`durable_operation_graph.py`), and `H1` is the operation-level execution lease held by the caller (see the docstring of `recover_stopped_local_requests`, `global_resource_broker.py:2011`). A "lease" here is a row in the broker's database that says "this piece of work holds this much CPU, RAM, GPU memory, process slots and provider slots until it is released or expires". "Admission" means the broker deciding whether a request fits. "Batch", "interactive" and "recovery" are the three admission classes.

## In one paragraph

This area decides what may run at the same time on one machine. Every model call, every native process (builds, tests, tools), every creative job (speech, ComfyUI, video) and every local model load first asks one durable broker for a lease. The broker is a SQLite file that all AR processes share. It checks the request against a configured budget (CPU millicores, RAM bytes, process slots, per-GPU VRAM, disk and network rates, and per-provider slots), against a fresh measurement of the real host (Windows and WSL RAM, CPU, commit charge, GPU memory), against provider token and cost quotas, and against exclusive-workspace claims. If there is room it hands back a fenced lease. If there is not, the caller either waits for a release (chat turns), polls for a short time (native processes, model loads) or is refused. When the work ends the lease is released; a holder that dies stops renewing and the lease expires. The area also holds three unrelated "memory" files that are about the agent's note-keeping memory, not RAM (see the file table).

## How it works

The main path, from a model call to a released lease.

1. Who asks. A chat turn reaches `ModelHarnessRuntime._execute_model` (`model_harness_runtime.py:1183`), which calls `HarnessResourceGovernor.execute` (`resource_governed_execution.py:505`). Mediated chats (an agent's chat through the orchestrator) are admitted through the operation graph (`orchestrator_fabric.py:2914`, `durable_operation_graph.py:957`, `admit_ready_frontier` in `global_work_scheduler.py:547`) using a request built by `HarnessResourceGovernor.resource_request` (`:422`). Workflow and review steps are admitted by supervisors I did not trace (`recursive_operation_supervisor.py`, `orchestration_workflow.py`); a step that already holds a lease runs under it via `execute_borrowed` (`:543`) so it is not admitted twice.
2. What is asked for. `resource_request` (`resource_governed_execution.py:422`) takes the phase's fixed vector from the saved configuration (`chat`, `worker`, `reviewer`; phase table at `:159`), adds one provider slot for the route's provider (`_provider_slots`, `:482`), and adds a token and cost budget estimated from the message bytes (`_estimated_token_ceiling`, `:185`). The phase decides the admission class: chat is `interactive`, worker and reviewer are `batch`.
3. The decision. `GlobalResourceBroker.admit` (`global_resource_broker.py:500`):
   - Before taking the database lock it asks the host pressure guard for a fresh reading (`:521-550`), unless the same `request_id` is already stored (a replay never re-checks pressure).
   - It opens `BEGIN IMMEDIATE` (`:551`), which is the only cross-process lock, and first expires any overdue leases (`_expire_locked`, `:558`, defined `:2929`).
   - It refuses if the pressure reading is older than 3.0 s by now (`:591`), if another model load is pending and this request is heavy (`:594`), if a chat is waiting for one of the same provider slots and this request is batch (`:598`, "interactive_first"), if an exclusive workspace is already claimed (`:608`), or if a provider token or cost quota window would be exceeded (`:624`).
   - Then the pure kernel `reserve()` in `resource_authority.py:112` (outside this area) checks the fixed budget. It computes what the class may still reserve as "total minus everything held minus the other classes' unused reserves" (`_class_available`, `resource_authority.py:884`). VRAM and provider slots stay partitioned per class (`_partition_limit`, `:841`).
   - On success it writes the workload row, issues the lease (`issue_lease`, `:679`), writes quota reservations and an event, and commits (`:698-750`). The lease expires at `now + request.lease_duration_ns`.
4. The host pressure guard (`host_resource_pressure.py:512`, `_check` at `:612`) applies only to batch work (a chat is only checked once it asks for more than its guaranteed room, `_takes_pressure_check`, `global_resource_broker.py:2295`). It refuses on CPU busy at or above 85 percent (`:653`), on RAM headroom below a margin of the larger of 512 MiB or 10 percent of total (`:370`, `:674`), on Windows commit charge (`_commit_refusal`, `:464`), and on free VRAM from `nvidia-smi` (`:678`). Small requests (under 1000 millicores, at most 512 MiB, no VRAM) skip the check (`:618`). A refusal is remembered for 3.0 s so a burst of callers does not trigger many samples (`_REFUSAL_HOLD`, `:28`, `:630`). A healthy sample is never reused.
5. When there is no room.
   - Chat turns wait: `admit_when_free` (`admission_wait.py:35`) repeats the attempt each time the broker signals a release (`wait_for_release`, `global_resource_broker.py:783`), with a 0.25 s tick so Stop is prompt and a 5 s fallback retry. It waits only for `insufficient_resources` or `host_pressure_*` refusals and only if the request could ever fit an empty broker (`can_ever_admit`, `:766`; `_curable`, `admission_wait.py:19`). The wait has no clock of its own: it ends on release, Stop, shutdown or a deadline on the cancellation signal. While a chat waits only for a provider slot it marks that provider so batch work yields (`interactive_waiter`, `:792`).
   - Native processes poll: `ResourceGovernedNativeProcessRunner._run` retries `admit` about once a second for up to `pressure_wait_seconds` (default 30.0 s), only on `host_pressure_*` refusals unless the caller asked to wait for shortage too (`resource_governed_native_process.py:553-582`). Otherwise it raises `NativeProcessAdmissionRejected`.
   - Creative jobs and orchestrator frontier admission do not wait inside this area: `CreativeResourceLeaseAuthority.admit` raises `CreativeResourceAdmissionRejected` at once (`creative_resource_leases.py:413-418`), and `admit_ready_frontier` returns the refused items as `backpressured` for its caller to retry (`global_work_scheduler.py:601-613`).
   - Preemption exists only as a planner: `plan_global_resource_preemption` and `dispatch_global_resource_preemption` (`global_resource_preemption.py:298`, `:409`) pick lower-priority preemptible batch leases and ask their owners to cancel. No production code calls them (see "Things that looked off").
6. Running under the lease. `_execute_bound_model` (`resource_governed_execution.py:677`) records a `provider_request` activity on the lease (`:709`), binds the step lease (`step_lease.py`, outside this area; it renews the lease to cover a later step deadline), and for a native CLI binds the exact child process by PID and start token (`GlobalResourceNativeProcessObserver`, `:56`, calling `bind_process`, `global_resource_broker.py:1346`). Local model loads additionally take a database-wide "cold load" phase so only one heavy load starts at a time (`acquire_model_load`, `:1202`).
7. Release and cleanup. The `finally` block (`resource_governed_execution.py:782-831`) confirms the activity stopped, then releases the lease (`release`, `global_resource_broker.py:1042`). `release` refuses while the lease still owns a live process, activity or unresolved model load (`:1080-1091`). An expired lease with live owned processes becomes `cleanup_required`, not free (`_expire_locked`, `:2978-2983`), and frees only after exact owner exit is proven (`_finalize_expired_after_cleanup_locked`, `:3020`; `recover_stopped_local_requests`, `:2011`). There is no background sweeper in this area: expiry is done lazily inside every `admit`, `renew`, `release` and `bind_*` call. At shutdown `GlobalResourceShutdownParticipant.stop` (`resource_shutdown.py:28`, outside this area) stops contained processes, proves them gone, then releases every remaining lease with reason `whole_distro_shutdown`.

A second path: creative jobs (speech, ComfyUI, video audio and beats). `creative_resource_request` (`creative_resource_leases.py:90`) builds a batch request. `CreativeResourceLeaseAuthority.admit` (`:329`) stores a "prepared" row, calls `broker.admit`, saves the receipt, then binds an activity (`tts_job`, `comfy_workflow` or `media_job`) to the lease and marks the row "active". These engines keep private worker processes alive between jobs, so the lease owns a job, not a process. A monitor thread (`CreativeResourceLifecycleMonitor`, `creative_resource_monitor.py:73`) wakes every 2.0 s, reads one page of 16 active records per engine, asks the engine whether each job is finished, and releases the lease when it is (`observe_external_status`, `creative_resource_leases.py:857`), or renews it in the second half of its life (`renew_if_due`, `:762`).

A third path: the scheduler. `project_ready_frontier` (`global_work_scheduler.py:498`) takes a dependency graph of work items and returns those whose dependencies are done, ordered by class rank, priority, longest remaining path, submission time, round-robin across operations (`_ready_key`, `_fair_ready_order`, `:628-663`). `admit_ready_frontier` (`:547`) then calls `broker.admit` for each in order, up to a per-pass limit. Callers: `durable_operation_graph.py:996` (limit 16, `MAX_OPERATION_ADMISSIONS_PER_PASS`, `:44`) and `self_build_qualification.py:621` (limit `self.max_parallel`).

## Where to start reading

- `src/agent_rocko/global_resource_broker.py:500` `GlobalResourceBroker.admit`. The single decision point; everything else in the area feeds it or reacts to it.
- `src/agent_rocko/resource_governed_execution.py:386` `HarnessResourceGovernor`. How a model call turns into a request, a lease, a bound process and a release (`:677` `_execute_bound_model` is the lifecycle).
- `src/agent_rocko/host_resource_pressure.py:612` `HostResourcePressureGuard._check`. What "the machine is too busy" means in numbers.
- `src/agent_rocko/admission_wait.py:35` `admit_when_free`. How a chat waits for room (92 lines, read all of it).
- `src/agent_rocko/resource_authority.py:112` `reserve` (outside this area's 24 files, but it is the budget arithmetic the broker calls).
- `src/agent_rocko/product_resource_policy.py:178` `_default_configuration` (also outside the 24; it produces the default budget numbers).
- `src/agent_rocko/global_resource_configuration.py:313` `with_phase_provider_routes`. How the saved provider limits and background slots turn into the budget.

## Every file

All paths under `src/agent_rocko/`.

### The broker and its contracts

| File | Lines | What it does |
|---|---|---|
| `global_resource_broker.py` | 3325 | `GlobalResourceBroker`: the durable SQLite broker (10 tables, journal mode DELETE, `synchronous=FULL`). `admit`, `renew`, `release`, process and activity bindings, model-load phase, `effect_headroom`, expiry and recovery, `snapshot`, `batch_room`, event log with hash check, `integrity_check`. Read in the main paths (`admit`, `release`, `renew`, load phase, bindings, recovery, expiry, quota check); the migration code and `integrity_check` were not read. |
| `global_resource_contracts.py` | 1011 | Strict typed value objects: `GlobalResourceRequest`, `GlobalResourceLeaseReceipt`, `GlobalResourceLeaseView`, process and activity bindings, provider quota limit and usage, admission outcome. Also the closed lists of workload kinds and activity kinds and the size caps (`:17-54`). Read the constants and class list; validation bodies not read. |
| `global_resource_configuration.py` | 474 | `GlobalResourceConfiguration`: the validated saved policy (budget, per-phase vectors, optional download/probe/release activity vectors, provider quotas and prices). `with_server_provider_routes` and `with_phase_provider_routes` rewrite provider slot counts from the saved settings. Read in full. |
| `resource_contracts.py` | 1129 | Pure typed contracts: `ResourceVector` (CPU, RAM, process slots, IO and network rates, per-GPU VRAM, per-provider slots), `ResourceBudget` (total, interactive reserve, recovery reserve), `AdmissionClass`, reservation and decision records, `ResourceObservation`, `ResourcePressureAssessment`. Read the header and class list (from docstring for the rest). |
| `resource_lease_contracts.py` | 695 | Immutable lease value objects (`IssuedResourceLease`, transition input and outcome, cleanup attribution and reason). Structural validation only. Read the header and class list. |

### Scheduling, waiting, preemption

| File | Lines | What it does |
|---|---|---|
| `admission_wait.py` | 92 | `admit_when_free`: holds a refused chat turn until a release can admit it, with a Stop-aware wait. Read in full. |
| `global_work_scheduler.py` | 743 | Dependency graph of scheduled work (`GlobalWorkGraph`), ready frontier projection, fair ordering, critical path, and `admit_ready_frontier` which admits a bounded prefix through the broker. Optionally limited by an `AdaptiveResourceConcurrencyController` that no caller passes. Read `:498-725` and the constants. |
| `global_resource_preemption.py` | 557 | Plans which lower-priority preemptible batch leases to cancel so an incoming request fits, and dispatches cancellation requests to their owners through a callback. Deterministic and cooperative. No production caller found. Read the planner and dispatcher. |
| `global_scheduler_waiting_projection.py` | 370 | `GlobalSchedulerWaitingProjection`: a read-only, paged count of pending, ready-but-unadmitted, dependency-waiting and failed-dependency work across operations, read from the operation directory. States in its own output that it performs no admission and has no broker queue (`broker_queue_available=False`, `:355`). Used by `component_application_services.py:967` and `inference_fleet_status.py:15`. Read `:260-360`. |
| `resource_concurrency_tuning.py` | 589 | Two different things. (a) Live: `ResourceAdmissionRecovery` (`:352`), a halve-on-pressure, add-one-per-10-s limiter used by the local model fleet (`inference_model_fleet.py:2874`). (b) Not wired: benchmark trials, `select_resource_concurrency` and `AdaptiveResourceConcurrencyController` (`:395`), which pick a concurrency from measured cold and warm trials. Read in full. |

### Governed execution

| File | Lines | What it does |
|---|---|---|
| `resource_governed_execution.py` | 841 | `HarnessResourceGovernor` (phase-aware lease for model calls), `ResourceGovernedModelExecutor`, `GlobalResourceLeaseGuard` (a `with` guard for non-model work), `GlobalResourceNativeProcessObserver` (binds a CLI child to its lease), and the lifecycle `_execute_bound_model`. Read in full. |
| `resource_governed_native_process.py` | 902 | `ResourceGovernedNativeProcessRunner`: runs one explicit argv (no shell) under a lease: admission wait, launch guard, exact PID binding, containment, timeout and output limit, log file with hash, process-tree termination, lease release. Read `:35-70` and `:355-890`. |
| `creative_resource_leases.py` | 1053 | `CreativeResourceLeaseAuthority`: durable per-job activity leases for speech, ComfyUI and video audio jobs, with exact worker PID observations kept beside them. Own SQLite file. Read `admit`, `renew`, `release`, `shutdown`; the schema and worker-binding code only skimmed. |
| `creative_resource_monitor.py` | 406 | `CreativeResourceLifecycleMonitor`: one daemon thread that polls the TTS private API and the Comfy runtime and reconciles creative leases with the engines' real job state. Read in full. |

### Observing the host

| File | Lines | What it does |
|---|---|---|
| `host_resource_pressure.py` | 712 | The admission-time host check: fresh CPU, RAM, Windows commit and GPU free-memory samples, 3 s refusal hold, shared sampling lock, shared "cohort" observation for resident effects, planning-headroom probe for the hardware page, and the PowerShell script that reads Windows counters. Read in full. |
| `system_resource_observer.py` | 377 | Host counter sources (`ProcResourceCounterSource` on Linux/WSL, `PsutilResourceCounterSource` elsewhere) and `SystemResourceObserver` which turns two reads into one rate observation. Read in full. |
| `windows_resource_counter.py` | 195 | `WindowsCounterProcess`: one owned long-lived `powershell.exe` child on the Windows side, spoken to over pipes with numbered requests, bounded output, recycle before its own idle exit. Read in full. |
| `memory_pressure_counters.py` | 97 | Small cheap counters: CPU time, RAM, swap, cache, Windows commit. Swap and cache are labelled diagnostics, never extra RAM. Read in full. |
| `linux_allocation_limits.py` | 195 | Effective memory and CPU ceilings from cgroup v1 and v2 (including every ancestor group) and CPU affinity, with change-during-read checks. Read in full. |
| `verification_read_cache.py` | 252 | Page-cache hygiene for big sequential hash reads (model and runtime verification): decides per file whether to keep or drop pages (`posix_fadvise` DONTNEED) based on the headroom the admission check just measured. Not admission. Read in full. |
| `resource_planning_advice.py` | 48 | Read-only advice: `reservation_accounting` (budget versus reserved, shown on the hardware page) and `inference_resource_advice` (notes for a local model, no peak estimate). Read in full. |

### Agent-memory notes (not RAM)

These three files belong to the agent's note-keeping memory (the "capsule memory" store), not to resource management. They sit in this share because of the word "memory".

| File | Lines | What it does |
|---|---|---|
| `memory_cleanup.py` | 119 | Preview and archive of up to 32 memory notes chosen by policy (expired, invalidated, or low confidence). Never deletes; archival adds a revision. Read in full. |
| `memory_maintenance.py` | 251 | Opt-in scheduled archival: per-capsule cleanup policy with interval (60 s to 1 day, default 3600 s) and batch size (1 to 8, default 4), one policy per tick, capacity reserve for the stop revision. Called at the end of the orchestrator's schedule-dispatch pass (`orchestrator_fabric.py:2586`). Read in full. |
| `memory_usage.py` | 89 | Read-only count of how often a note was included in accepted chat or worker inputs, scanned at most 8 streams and 64 inputs per page. Read in full. |

## Connections

- Called by:
  - `model_harness_runtime.py` (chat and step calls: `:1183`, `:1630`, `:1872`; waiting: `capacity_wait`, `:1084`).
  - `harness_bootstrap.py:461-574` builds the broker, its governor and the pressure guard from environment and `config.json`.
  - `distro_runtime.py:183-188` creates the one broker for the distro and adds the shutdown participants (`:231-245`).
  - `orchestrator_fabric.py` (`:2914`, `:2935` chat-step admission; `:1141` startup `reconcile`; `:6589` background routing pass waits on `wait_for_release`; `:2586` runs memory cleanup on the schedule tick).
  - `durable_operation_graph.py:996` and `self_build_qualification.py:621` (scheduler admission).
  - `cli.py` builds the native process runners (`:310`, `:1699`, `:1719`, `:1816`) and the creative lease authority and monitor (`:1782`, `:2407`).
  - Local model, speech, omni, comfy supervisors call the broker's model-load and headroom methods (`inference_model_worker.py:990`, `speech_worker_resources.py:465`, `omni_runtime_supervisor.py:659`, `comfy_workflow_runtime.py:1706`).
  - Creative runtimes build their requests with `creative_resource_request` (`comfy_workflow_runtime.py:1655`, `tts_application_services.py:772`, `vme_audio_generation.py:685`, `vme_beat_analysis.py:1164`).
  - `observability.py:2286-2292` (hardware page) uses `observe_planning_headroom`, `reservation_accounting` and the counter source.
  - `legacy_api.py` re-exports most of these names (a compatibility surface, not a real caller).
    *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
- Calls:
  - Outside the 24 files but part of the same machinery: `resource_authority.py` (budget arithmetic), `resource_lease_authority.py` (lease state machine), `product_resource_policy.py` (default budget numbers), `resource_shutdown.py`, `step_lease.py`, `route_call_line.py`, `process_identity.py`, `distro_containment.py`, `operation_debug_log.py`, `gpu_inventory.py`.
  - `psutil` on non-Linux hosts, `nvidia-smi`, `powershell.exe`, `/proc`, `/sys/fs/cgroup`, `sqlite3` (3.37 or newer is required, `global_resource_broker.py:55`).
  - The memory files call `capsule_memory` and `harness_context`.
- Runs as: in the main server process (the broker object is created in `distro_runtime.py:183`), and by design in every other AR process too. The SQLite file is the lock, so private workers (speech, omni, local model workers, native update worker) open their own broker object on the same file (for example `speech_worker_resources.py:54-56`; `native_runtime_update.py:142` hands the database path to its worker process). The creative monitor is a daemon thread in the server. The Windows counter is a child `powershell.exe` started from inside the distro (WSL interop), found by `shutil.which` or the `AR_WINDOWS_RESOURCE_POWERSHELL` variable (`host_resource_pressure.py:291`).
- Hand-over to other areas:
  - Local model loading (A04): this area stops at the broker calls in `inference_model_worker.py` (`admit`, `acquire_model_load`, `bind_process`, `renew`, `release`), the pressure guard use in `inference_model_fleet.py:1098`, and `ResourceAdmissionRecovery` used at `inference_model_fleet.py:2874`. The fit rules per engine are theirs.
  - Creative engines: this area gives them `creative_resource_request`, `CreativeResourceLeaseAuthority` and the monitor. The engines' own supervisors, job stores and preflights (`tts_capacity_preflight.py`, `tts_resource_admission.py`, `tts_global_resource_lifecycle.py`, `speech_worker_resources.py`, `comfy_private_supervisor.py`) are theirs.
    *removed 2026-11-23 (commit 4b373b2): `tts_global_resource_lifecycle.py`, `tts_resource_admission.py`*
  - Model-call layer (A03): this area starts where `HarnessResourceGovernor.execute` is called and ends when the model result comes back. The call line, cooling, backups, step deadlines (`route_call_line.py`, `step_lease.py`, `model_route_*`) are theirs.

## How a piece of work gets resources

Written as a timeline for a worker step (batch) and a chat turn (interactive). File:line refers to the files above.

1. Request is built. `HarnessResourceGovernor.resource_request` (`resource_governed_execution.py:422`). The request id is `resource/<phase>/<model request id>`, so a repeat of the same request is recognised and returns the same lease. Fixed per-phase vector from `config.json`: for the default policy a chat reserves a tenth of the CPU budget and a twentieth of the RAM budget; a worker or reviewer reserves 500 millicores and 512 MiB (`product_resource_policy.py:220-239`). Lease length is the configured `lease_duration_seconds` (default 1800 s, `product_resource_policy.py:21`), and startup refuses a config whose lease is not at least 5 s longer than the model timeout (`harness_bootstrap.py:670-674`).
2. Optional wait gate. Chat turns carry `capacity_wait` (`model_harness_runtime.py:1192`, enabled at `:4204`), which wraps the attempt in `admit_when_free`. Workers do not wait here; a refused worker call raises `resource_not_admitted` (`resource_governed_execution.py:656-660`) and the caller's own retry logic decides.
3. Atomic admission. `GlobalResourceBroker.admit` (`global_resource_broker.py:500`), as listed in "How it works". Result is either a receipt (lease id, fencing token, expiry) or a reason string. Reasons are normalised to a short code plus up to 480 characters of "dimension requested=N available=M" pairs (`_admission_reason`, `:3175`). Known reason families: `insufficient_resources`, `host_pressure_{cpu,ram,vram,commit,stale,sampling,loading,unknown,interrupted}`, `host_capacity_exceeded`, `interactive_first`, `exclusive_workspace_conflict:<id>`, `provider_{token,cost}_quota_exceeded:<id>`, `provider_quota_not_configured:<id>`, `unknown_vram_device`, `unknown_provider_slot`, `request_id_is_terminal`.
4. No room. (a) Chat: wait for a release signal (`wait_for_release`, in-process condition variable at `global_resource_broker.py:223`), retry every release, and at the latest every 5 s (`admission_wait.py:16`). While it waits, batch work on the same provider yields (`interactive_first`). (b) Worker via the orchestrator: refused, reported as `backpressured`, retried on the next pass (`global_work_scheduler.py:611`). (c) Native process: poll up to 30 s. (d) Creative: refused at once. (e) Cooperative preemption: planner only, not wired.
5. Work runs. A `provider_request` activity is bound to the lease (`resource_governed_execution.py:709`), the step lease keeps the expiry ahead of the step's deadline (`step_lease.py:48`, renewing by `broker.renew`, `:959`), and for a CLI the exact child is bound by PID and start token (`:92`). Local model load additionally holds the one-at-a-time cold-load phase (`global_resource_broker.py:1202`).
6. Release. On normal end, error or cancel, `_execute_bound_model`'s `finally` confirms the activity stopped and releases the lease, retrying a locked or busy database once (`_retry_resource_cleanup`, `resource_governed_execution.py:37`). Release is refused while owned processes, activities or a load phase are unresolved, so those must be confirmed first. A provider quota reservation is replaced by the real token count (`settle_provider_quota`, `global_resource_broker.py:817`). Every release increments a counter and wakes waiting chats (`:1152-1154`).
7. Holder dies or hangs. The lease expires at its deadline. Because there is no sweeper, the next broker call of any kind marks it `expired`, or `cleanup_required` if processes, activities or a load phase are still bound to it (`_expire_locked`, `:2929`). Capacity of a `cleanup_required` lease stays reserved until exact owner exit is proven (`recover_stopped_local_requests`, `:2011`; `recover_missing_local_processes`, `:1979`). These two are called at startup by `OrchestratorFabric.reconcile` (`:1141`) and `runtime_supervisor._reconcile_embedded_resource_leases` (`:402`), and by supervisors on their paths.
8. Whole shutdown. `GlobalResourceShutdownParticipant.stop` (`resource_shutdown.py:28`) then `CreativeResourceShutdownParticipant` (`creative_resource_leases.py:1030`) and `WindowsHostCounterShutdownParticipant` (`host_resource_pressure.py:238`). Shutdown fails with `DistroShutdownIncomplete` if any process, activity or lease cannot be proven stopped.

## Fixed numbers

Numbers that are constants in code, not measured and not set at run time. "User setting" is marked where a setting can change it. Grouped by how much they shape behaviour. Everything is in `src/agent_rocko/` and in one of the 24 files unless the file name says it is outside.

### Admission budget (set once from the machine, then fixed in `config.json`)

These are in `product_resource_policy.py` (outside the 24 files, but they are the budget the broker enforces). The numbers are computed once from the observed machine and written to the saved policy. The only re-measure I found is `upgrade_generated_chat_concurrency` (`product_resource_policy.py:280-327`), which re-reads the machine only when the saved policy exactly matches the old generated default shape. The caller that first writes the file was not found in `src/agent_rocko` (not verified).

| Value | Where | Meaning |
|---|---|---|
| 90 percent of CPU | `product_resource_policy.py:189` | Total CPU in the budget |
| 75 percent of RAM | `:190` | Total RAM in the budget (of the cgroup or physical limit) |
| at most 256 process slots | `:110`, `:191` | Total process slots |
| 512 MiB subtracted from each GPU | `:22`, `:192-196` | VRAM safety reserve |
| 2 chats at once | `:175`, `:178` | `concurrent_chats=2`; interactive reserve is two chats' worth |
| `reserve_cpu` = max(100 millicores, total CPU/10); `reserve_ram` = max(128 MiB, total RAM/10). Interactive reserve = 2 x `reserve_cpu` and 1 x `reserve_ram`; recovery reserve = 1 x each. One chat reserves `reserve_cpu` and `reserve_ram`/2 | `:197-208`, `:233-239` | Guaranteed room for chats and for recovery work |
| worker and reviewer: 500 millicores, 512 MiB RAM, 1 process | `:220-232` | What one worker or reviewer call reserves |
| IO 256 MiB/s read and write, network 128 MiB/s in, 8 MiB/s out | `:213-217` | Budget totals for IO and network |
| download activity 64 MiB RAM and 64 MiB/s; probe 250 millicores and 256 MiB; release 64 MiB | `:257-275` | Fixed per-activity vectors |
| lease 1800 s | `:21`, `:244` | Default lease length |
| minimums: 1 CPU, 2 GiB RAM, 8 process slots | `:18-20` | The machine must have at least this |
| 8 provider slots per server provider | `global_resource_configuration.py:30` | `DEFAULT_PROVIDER_SLOTS`, for the four server providers listed at `:26` (Codex CLI, Grok CLI, Claude SDK, LM Studio). A saved provider limit replaces it. |
| background worker slots default 1; limit 1 to 63 | `harness_settings.py:751`, `global_resource_configuration.py:349` | User setting `AR_HARNESS_BACKGROUND_SLOTS` |
| provider limit 1 to 64, at most 64 providers | `harness_settings.py:228-230`, `global_resource_configuration.py:303-307` | User setting; applied at the next startup |
| route declared capacity default 1, range 1 to 64 | `harness_bootstrap.py:168-173` | `AR_HARNESS_WORKER_DECLARED_CAPACITY`, `AR_HARNESS_REVIEWER_DECLARED_CAPACITY` |
| request priority and preemptible flag: chat 900 (not preemptible), worker 500 (preemptible), reviewer 600 (not preemptible) | `resource_governed_execution.py:159-163` | Fixed per phase |
| model call lease 1 hour | `resource_governed_execution.py:300`, `:395` | Only when built directly; the product passes the configured 1800 s |
| creative lease 30 min; priority 100; not preemptible | `creative_resource_leases.py:41`, `:99-100` | Creative job defaults |

### Host pressure guard (decide "too busy")

| Value | Where | Meaning |
|---|---|---|
| CPU busy at or above 0.85 | `host_resource_pressure.py:31` | `BATCH_CPU_BUSY_LIMIT`, refuse new batch work |
| RAM margin max(512 MiB, 10 percent of total) | `:370`, `:378` | Per domain (guest, Windows, cgroup); headroom is available minus margin |
| GPU margin 512 MiB | `:493` | Subtracted from `nvidia-smi` free memory |
| sample freshness 3.0 s | `:30` | A sample older than this is refused |
| refusal hold 3.0 s | `:29` | Refusals are reused for this long |
| second freshness check in the broker 3.0 s | `global_resource_broker.py:592` | After waiting for the lock |
| small request skips the check: under 1000 millicores, at most 512 MiB, no VRAM | `host_resource_pressure.py:32`, `:618` | |
| CPU sample interval 50 ms (Linux) and 100 ms (Windows) | `:341`, `:114` | Length of each CPU reading |
| heavy-load fence: 1000 millicores, any VRAM, or RAM at least min(1 GiB, total/50) | `global_resource_broker.py:1187-1190` | Which requests count as "competing with a model load" |
| one model load at a time | `global_resource_broker.py:1226`, table `global_resource_model_load` (singleton) | Not a number, but a hard cap of 1 |
| nvidia-smi timeout 3 s; one-shot Windows timeout 4 s; output cap 16,384 bytes | `host_resource_pressure.py:481-484`, `:311`, `:276-279` | |
| preparation wait 7.0 s; at most 64 followers on a shared observation | `:509`, `:508` | |
| planning probe needs at least 5 s left (11 s on WSL) | `:415-420` | Else "insufficient probe time" |
| Windows counter: start limit 60 s, request timeout 4 s, recycle at 110 s idle, child exits itself at 120 s idle | `windows_resource_counter.py:12`, `:27`, `:89`; `host_resource_pressure.py:163` | |

### Waiting and retry

| Value | Where | Meaning |
|---|---|---|
| chat wait tick 0.25 s, fallback retry 5.0 s | `admission_wait.py:15-16` | |
| native process wait for headroom 30.0 s, poll about 1 s | `resource_governed_native_process.py:399`, `:511`, `:570`, `:627` | |
| native process: kill waits 3 s, 5 s, 5 s, 5 s; poll 0.05 s; args at most 128 of 32,768 chars; timeout at most 86,400 s; lease at least timeout plus 5 s; log at most 64 MiB | `:189-208`, `:739-744`, `:52-55`, `:530` | |
| model cold-load wait 30 s, recheck 1 s | `inference_model_worker.py:61-62` (A04 area) | |
| workspace run: wait for room up to 1800 s polling 1 s; smallest run 500 millicores and 384 MiB; pressure wait 120 s | `workspace_commands.py:39-48` (outside) | |
| routing background pass recheck 30 s | `orchestrator_fabric.py:546` (outside) | |
| adaptive recovery: halve on pressure, add one per 10 s | `resource_concurrency_tuning.py:374-381` | The only live adaptive limiter; used by the local model fleet |
| lease close margin 60 s | `step_lease.py:16` (outside) | |
| broker database busy timeout 5000 ms, at most 60,000 | `global_resource_broker.py:185`, `:215` | |
| creative database timeout 30 s | `creative_resource_leases.py:215` | |
| single retry of a stop or release write | `resource_governed_execution.py:37-49` | |

### Counts and size limits

| Value | Where |
|---|---|
| active leases 4,096; page 100; event page 1,000; quota reservations 100,000 | `global_resource_broker.py:57-60` |
| JSON per record 262,144 bytes; lease at most 7 days; quota window at most 31 days; at most 64 exclusive workspaces per request | `global_resource_contracts.py:18-22` |
| lease seconds 1 to 604,800; config file at most 64 KiB | `global_resource_configuration.py:114`, `:24` |
| work graph 2,048 items, 256 dependencies, 256 acceptance checks, duration at most 7 days; frontier admissions 512 per call | `global_work_scheduler.py:25-30` |
| preemption victims 64 | `global_resource_preemption.py:22` |
| admissions per operation pass 16 | `durable_operation_graph.py:44` (outside) |
| concurrency trials: concurrency 512, items 1,000,000; controller halves at pressure and at throughput below 0.8, falls to 1 below 0.5 or over budget | `resource_concurrency_tuning.py:18-19`, `:434-444` (unwired) |
| creative records 20,000; worker bindings 512; monitor interval 2.0 s (0.1 to 60); page 16 (1 to 100) | `creative_resource_leases.py:39-40`; `creative_resource_monitor.py:34-35`, `:62`, `:68` |
| counter sample 0.05 to 60 s; counter file at most 4 MiB; cgroup depth 63 | `system_resource_observer.py:19-20`, `:201`; `linux_allocation_limits.py:80` |
| verification cache: 8 MiB chunk, retention freshness 3.0 s, 4,096 runtime files | `verification_read_cache.py:20-21`, `:223` |
| memory cleanup: 32 notes per batch; policies 128; policy interval 60 to 86,400 s (default 3600); batch 1 to 8 (default 4); stop reserve 2,048 bytes; usage scan 8 streams and 64 inputs | `memory_cleanup.py:8`; `memory_maintenance.py:16-18`, `:71-72`; `memory_usage.py:12-13` |
| native build jobs: at most 128, planning 2 GiB and 1.5 GiB per job, 512 MiB spare, 4 process slots spare | `native_runtime_update.py:17-33` (outside; this one is computed from the budget room, so it adapts to the saved budget) |

What is already derived from measurement at run time (for contrast): `batch_room()` (`global_resource_broker.py:2310`) is used by `workspace_commands.py:378` to size a run to half the free CPU and a quarter of the free RAM, and by `native_runtime_update.py` to size build jobs; the pressure guard's numbers are fresh every time but the thresholds they are compared to are the constants above.

## What is observed

What AR measures about the host, with what, and how often.

| What | With what | How often | Where |
|---|---|---|---|
| CPU busy fraction (Linux or WSL guest) | Two reads of `/proc/stat`, 50 ms apart | At every heavy batch admission, every model-load phase, every resident effect check, and each planning probe; never on a timer | `host_resource_pressure.py:333-359`; `system_resource_observer.py:210-213`; `memory_pressure_counters.py:79-96` |
| RAM total and available, swap, page cache (guest) | `/proc/meminfo` (same read) | Same | `memory_pressure_counters.py:84-94` |
| Windows CPU busy, RAM, commit charge and limit, cache | A long-lived `powershell.exe` child doing `GetSystemTimes` 100 ms apart, `GlobalMemoryStatusEx`, `GetPerformanceInfo`; one numbered request per sample | Same, only on WSL or native Windows; a fresh sample per request | `host_resource_pressure.py:77-180`, `:187-221`; `windows_resource_counter.py` |
| Cgroup memory limit, used and remaining, CPU quota, CPU affinity | `/proc/self/cgroup`, `/proc/self/mountinfo`, `memory.max`, `memory.current`, `cpu.max`, `os.sched_getaffinity`; v1 equivalents; checks every ancestor group | Same (part of each pressure sample) | `linux_allocation_limits.py:127-194`; `system_resource_observer.py:206` |
| GPU free memory per device | `nvidia-smi --query-gpu=uuid,memory.free`, run on a one-thread pool overlapping the host sample, only when the request names VRAM | Same, only for requests with VRAM | `host_resource_pressure.py:480-494`, `:644-645` |
| Machine capacity at first start: CPU, RAM, process limit, GPU totals | `os.sched_getaffinity`, `sysconf`, cgroup `cpu.max` `memory.max` `pids.max`, `RLIMIT_NPROC`, `observe_nvidia_devices` | Once, when the default policy is built | `product_resource_policy.py:67-145` |
| Disk read and write bytes, network bytes, process count | `/proc/diskstats` (whole devices only), `/proc/net/dev`, directory listing of `/proc` | Only when the observability page asks for a host snapshot (and in the unwired `SystemResourceObserver.sample`) | `system_resource_observer.py:215-256`; `observability.py:2050-2067`, `:2275`, `:2293` |
| VRAM in use | Counter sources have a hook for it but `default_resource_counter_source()` passes none, so it reports empty | Never in this area | `system_resource_observer.py:259-262` |
| What AR has reserved (not measured use) | The broker's own tables | On demand: `snapshot()`, `batch_room()`, `reservation_accounting` | `global_resource_broker.py:2310`, `:2334`; `resource_planning_advice.py:4` |
| Exact process identity (PID plus start token), process group | `observe_process_identity` (`process_identity.py`, outside) | At bind, at every reconcile and recovery, at shutdown | `global_resource_broker.py:1370`, `:1956`, `:2067` |
| Whether a creative job is finished | HTTP to the TTS private API (`/api/jobs/<id>/resource-lifecycle`), direct call to the Comfy runtime | Every 2.0 s, one page of 16 records per engine | `creative_resource_monitor.py:216-221`, `:293`, `:346` |
| Free disk space | Not observed anywhere in this area (no `statvfs` or `disk_usage` in the broker, guard or observer) | | confirmed by search |

The guard keeps no history. Each admission asks fresh; the only reuse is the 3.0 s refusal hold and a shared in-flight observation (`_ResidentObservation`, `:497`) that concurrent resident-effect checks may join but never reuse once it completes.

## Where its data lives at run time

- Broker database: `<state root>/resources/global.sqlite3` (`harness_bootstrap.py:497-499`, `:553-558`). State root is `AR_STATE_ROOT`, default `/var/lib/agent-rocko` on Linux. Override the file with `AR_GLOBAL_RESOURCE_DATABASE`. Tables `global_resource_meta`, `_workloads`, `_model_load`, `_events`, `_processes`, `_activities`, `global_provider_quota_*` (`global_resource_broker.py:295-407`). This is the live truth of who holds what; it is restart-critical state, not a cache. Deleting it while work is running would lose lease ownership.
- Saved policy: `/var/lib/agent-rocko/resources/config.json`, or the path in `AR_GLOBAL_RESOURCE_CONFIG` (`harness_bootstrap.py:45-47`, `:542-552`). User-affecting configuration, written by install and by saving settings.
- Broker debug log: `<log root>/resources` (`harness_bootstrap.py:566`); log root is `AR_LOG_ROOT`, default `/var/log/agent-rocko`. Disposable diagnostics.
- Creative leases: `<state root>/jobs/creative-resource-leases.sqlite3` (`cli.py:1782-1786`). Tables `creative_resource_operations` and `creative_resource_worker_bindings`. Restart-critical for creative leases.
- Native process logs: one folder per runner under `<log root>` (for example `workspace-commands`, `publication-native`, `vme-midi-native`; `cli.py:310`, `:1699`, `:1719`). Each log is hashed and capped (default 64 MiB; workspace runner 256 KiB). Disposable.
- Memory notes and cleanup policy: inside the capsule memory store (`capsule_memory.py`, another area); tables `cleanup_policies`, `cleanup_policy_revisions`, `cleanup_runs` (`memory_maintenance.py:35-58`). User data (notes history is retained, never physically deleted).
- Host files read, not written: `/proc/stat`, `/proc/meminfo`, `/proc/diskstats`, `/proc/net/dev`, `/proc/self/cgroup`, `/proc/self/mountinfo`, `/proc/sys/kernel/osrelease` (to detect WSL), cgroup control files under `/sys/fs/cgroup`.

## Settings and switches

- `AR_ENABLE_GLOBAL_RESOURCE_BROKER` (`harness_bootstrap.py:44`, read at `:149-157`). If unset the broker is on only inside an installed distro (posix, `/etc/agent-rocko-release` present, and a `config.json` present). With it off the harness builds no governor, so model calls run without a lease: `_resource_configuration` returns `None, None` (`harness_bootstrap.py:462-464`).
- `AR_GLOBAL_RESOURCE_CONFIG`, `AR_GLOBAL_RESOURCE_DATABASE`, `AR_STATE_ROOT`, `AR_LOG_ROOT` (paths, above).
- `AR_HARNESS_MODEL_TIMEOUT_SECONDS` (default 120): the lease must exceed it by 5 s (`harness_bootstrap.py:608`, `:670`).
- `AR_HARNESS_BACKGROUND_SLOTS`, `AR_HARNESS_POOL_PROVIDER_SLOTS` (`harness_settings.py:731-752`): turned into the provider slot budget. Saved through the harness settings (`provider_limits`, `background_slots`, per-role CLI `capacity`; `harness_settings.py:181`, `:227-265`). Applied at startup only: the endpoint configuration manager says saving settings never reloads the pool (`endpoint_configuration_service.py:100-101`), and a live broker with a changed budget is fenced (`global_resource_broker.py:555-557`).
- `AR_WINDOWS_RESOURCE_POWERSHELL`: absolute path to the `powershell.exe` used for Windows counters (`host_resource_pressure.py:291`).
- Constructor options, not environment: broker `busy_timeout_ms`, `pressure_guard`; runner `max_log_bytes`; monitor `interval_seconds`, `page_size`; scheduler `max_admissions`; `HostResourcePressureGuard(host_observer, gpu_observer, host_preparer)`.
- Per-request switches in code: `wait_for_shortage`, `pressure_wait_seconds`, `steps_down` on native runs (`resource_governed_native_process.py:399-402`), `wait_for_capacity` on model execution (`model_harness_runtime.py:1125`).
- Memory cleanup is off by default (`DEFAULT_POLICY`, `memory_maintenance.py:16`, `enabled=False`).

## Tests

- `tests/foundation/` has 1,749 entries. About 33 files target this area directly by name (not opened): `test_global_resource_broker.py`, `test_global_resource_contract_schema.py`, `test_global_resource_preemption.py`, `test_global_scheduler_waiting_projection.py`, `test_global_work_scheduler.py`, `test_global_work_scheduler_schema.py`, `test_resource_concurrency_tuning.py`, `test_resource_governed_execution.py`, `test_resource_governed_native_process.py`, `test_resource_authority.py`, `test_resource_lease_authority.py`, `test_resource_shutdown.py`, `test_product_resource_policy.py`, `test_host_pressure_admission.py`, `test_resident_pressure_cohort.py`, `test_resource_observation_diagnostics.py`, `test_resource_refusal_details.py`, `test_system_resource_observer.py`, `test_windows_resource_counter.py`, `test_windows_host_counters.py`, `test_windows_resource_session.py`, `test_linux_allocation_limits.py`, `test_legacy_allocation_limits.py`, `test_memory_pressure_counters.py`, `test_memory_cleanup.py`, `test_memory_maintenance.py`, `test_memory_usage.py`, `test_creative_resource_leases.py`, `test_creative_resource_monitor.py`, `test_creative_resource_backpressure.py`, `test_verification_read_cache.py`, `test_chat_admission_wait.py`, `test_admission_cancel_and_backoff.py`.
- Many more consume the broker by name pattern: `test_*_admission*.py` (inference, speech, omni, comfy, native CLI, workspace run, VME), `test_*pressure*.py`, `test_*concurrency*.py`, `test_*model_load*.py`.
- `src/agent_rocko/self_build_tests/test_provider_slot_pool.py` builds a real `HarnessResourceGovernor` over a broker (`:69-70`).
- Contract schemas for the resource payloads live in `contracts/foundation/resource-*.schema.json` (four files, shown as modified in the working tree).
- No node UI test targets this area.

## Things that looked off

1. Preemption is built but not used (confirmed). `global_resource_preemption.py` (557 lines) has no caller in `src/agent_rocko` other than the re-export in `legacy_api.py:749-758`, `:2299-2300`; only tests call it. The `preemptible` flag and the priorities (`resource_governed_execution.py:159-163`) are recorded on every lease but nothing acts on them. In production, "no room" means wait, poll, or refuse, never "cancel something lower".
   *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
2. The measured-concurrency tuner is not wired (confirmed). `AdaptiveResourceConcurrencyController`, `select_resource_concurrency` and `build_resource_concurrency_trial` (`resource_concurrency_tuning.py:395`, `:449`, `:528`) are reachable only through `admit_ready_frontier(admission_controller=...)` (`global_work_scheduler.py:556`), and neither caller passes it (`durable_operation_graph.py:996`, `self_build_qualification.py:621`). Only `ResourceAdmissionRecovery` in the same file is live. The cut-offs inside the controller (0.5, 0.8) are fixed numbers.
3. The observe-and-assess pipeline is not wired (confirmed for the observer, suspected for assess). `SystemResourceObserver.sample` (`system_resource_observer.py:281`) and `resource_authority.assess` / `ResourcePressureAssessment` have no caller outside the `legacy_api.py:703-712` re-export and tests. What is live is the separate guard in `host_resource_pressure.py`. So there are two designs for "measure the host and decide", and only the simpler one runs.
   *removed 2026-11-23 (commit 4b373b2): `legacy_api.py`*
4. The budget is a fixed ceiling, the guard is the only live measurement. `product_resource_policy.py:189-191` sets 90 percent CPU, 75 percent RAM and at most 256 processes once; the broker reads those from `config.json` (`harness_bootstrap.py:552`) and compares reservations to them. If the machine's RAM or CPU changes (a different `.wslconfig` memory limit, a moved install), I found no code that re-derives the budget on a normal start (not verified: the caller that writes `config.json` is outside `src/agent_rocko`, and searches of `packaging/` and `tools/` were refused by the search guard).
5. Waits are all different fixed numbers, and only one is event-driven. Chat waits on a release signal (`admission_wait.py`), native processes poll 1 s for 30 s, model loads poll 1 s for 30 s (`inference_model_worker.py:61`), workspace runs poll 1 s for 30 minutes (`workspace_commands.py:42-43`), routing recheck 30 s. A release wakes waiters only in the same process: the signal is a `threading.Condition` on the broker object (`global_resource_broker.py:223`, `:1152-1154`), so a release by another AR process is noticed only at the next 5 s fallback (`admission_wait.py:16`, comment at `:16` says so).
6. `interactive_first` refusals are not waited out (confirmed). A batch request refused with `interactive_first` (`global_resource_broker.py:598-599`) does not match `_curable` (`admission_wait.py:19-22` accepts only `insufficient_resources` and `host_pressure_` prefixes), so a batch caller that uses `admit_when_free` would not wait for it. Chat turns, which are the callers of `admit_when_free`, are never refused this way. Worker calls rely on caller retry. Probably intended, worth a look.
7. The model-load fence uses a hidden threshold (confirmed). `_competes_with_model_load` (`global_resource_broker.py:1183-1190`) decides which requests wait behind a pending cold load by `cpu >= 1000` millicores, any VRAM, or RAM at least `min(1 GiB, total/50)`. These are not in config.
8. One cold model load at a time across the whole machine (confirmed, `global_resource_model_load` singleton, `:321`, `:1226`). A 30 s wait in the callers is the only mitigation. This is a hard cap of 1 that does not scale with hardware.
9. Small requests bypass the host check (confirmed). `host_resource_pressure.py:618-620`: under 1000 millicores and at most 512 MiB and no VRAM returns healthy without sampling. Every default worker call (500 millicores, 512 MiB) is exactly at the edge of this rule (`product_resource_policy.py:220-221`), so a 513 MiB worker would be checked and a 512 MiB one would not.
10. Disk free space is not part of admission (confirmed by search of the broker, guard and observer). IO and network are budget numbers only, never measured at admission. Model downloads and builds can fill the disk without this area noticing.
11. Lease default lengths contradict each other (confirmed). `ResourceGovernedModelExecutor` and `HarnessResourceGovernor` default to 1 hour (`resource_governed_execution.py:300`, `:395`); the product policy and `GlobalResourceConfiguration` default to 1800 s (`product_resource_policy.py:21`); creative leases default to 30 minutes (`creative_resource_leases.py:41`). Only the configured one is used in production, so the 1 hour numbers are test-only defaults.
12. Size and repetition. `global_resource_broker.py` is 3,325 lines with the same `BEGIN IMMEDIATE ... COMMIT / ROLLBACK / close` block repeated in each method. `_canonical_json`, `_identifier`, `_positive_int` and `_non_negative_int` are copied in about eight files of the area (skeleton lists them in broker, configuration, contracts, preemption, scheduler, tuning, creative). Maintenance hazard, not a bug (suspected: the copies may have drifted apart; I did not compare them line by line).
13. Three of the 24 files are not about resources at all (confirmed). `memory_cleanup.py`, `memory_maintenance.py` and `memory_usage.py` manage the agent's note memory. They are in this share because of the word "memory". They belong with the capsule memory area.
14. Search guard refused two searches of `packaging/` and `tools/` even though the brief names `packaging` as allowed. I did not retry them. That is why the writer of `config.json` is unknown.
