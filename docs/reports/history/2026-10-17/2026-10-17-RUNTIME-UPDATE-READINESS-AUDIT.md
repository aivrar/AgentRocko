# Runtime and SDK update readiness

2026-10-17. Source inspection requested after C1226. No product edits, installations, update execution, builds, model calls or test reruns. This checks what AR implements, not whether every upstream has a newer release today. Installed delivery can differ from current source.

## Answer

**Partly ready; there is no universal updater yet.** The three frontier CLI paths have automatic background startup updates and visible status. LM Studio SDKs and most local inference engines remain pinned to AR-reviewed versions. Their current catalog/update screens do not discover arbitrary newer upstream releases.

| Runtime family | Detect/notify about upstream releases | Update while AR runs | Work during update |
|---|---|---|---|
| Codex and Grok CLI | Each startup checks official stable sources. Settings > System shows installed/latest versions, phase, details and last check. | Background updater stages and verifies a release; activation uses a separate execution lock. No exposed mid-session `Update now` control was found. Busy activation is deferred until a later startup. | Existing calls retain their version. Downloads can coexist with calls; active calls can prevent cleanup/activation. |
| Claude Agent SDK and bundled Claude CLI | Startup checks official PyPI SDK metadata; same Settings status projection. The bundled CLI travels with its SDK. | Candidate is installed/validated separately. Final publication requires an idle execution boundary; busy publication is deferred. No exposed mid-session retry action found. | Current SDK remains usable while candidate staging/validation runs. First installation cannot serve Claude calls before a usable release exists. |
| LM Studio Python SDK 1.5.0 | Pinned Python dependency; no dedicated upstream-release check/notification. | Requires a reviewed dependency delivery; not a user/chat SDK hot-upgrade. Existing dependency-update tooling does not permit arbitrary migration of retained pins. | Existing calls keep working if nothing replaces their runtime. No managed live SDK-swap feature is provided. |
| LM Studio JS SDK 2.1.0 | Vendored hash-locked bundle; no dedicated upstream-release check/notification. | Updated in source with lock, licenses, packaging and compatibility checks. C1226 did this; it did not add a self-updater or installed-app upgrade. | Existing runtime continues using its installed bundle. New management bundle deployment/activation is a separate delivery concern. |
| External LM Studio application and its backend engines | AR can discover downloaded/loaded models, but has no public app/backend upgrade action wired into its management service. | Update through LM Studio's own supported lifecycle, then reconnect/reconcile AR. | Do not assume an external application/backend upgrade preserves active inference. |
| All 19 catalogued local LLM inference components | Targets say `explicit_check`, but `components.read:updates` compares installed state to AR's shipped catalog. It does not query each engine's upstream. | User/Rocko can review and install an available qualified catalog package, within existing permissions. They cannot currently request arbitrary latest-upstream fetch/build/qualification as a unified supported update job. | Same-engine runtime-use guards refuse replacement until its routes are released. Other routes can continue if resources permit. |
| Other shared Python SDK/library groups and packaged Node | Locked dependency/runtime identities, not independent self-updaters. | Reviewed runtime/dependency delivery; no blanket `pip/npm upgrade everything` path. | Do not mutate libraries underneath active work. Shared-runtime changes may need application/runtime replacement. |
| Generic OpenAI-compatible connections | HTTP adapter, rather than a separately managed provider SDK. | No SDK package update is required simply to select another compatible endpoint/model. API/protocol changes can still need AR adapter changes. | Independent endpoint calls can continue subject to their provider/resource limits. |

## Local engine coverage

The catalog contains 19 entries: 11 native archives, five isolated Python runtimes, two managed-content runtimes, and one shared-Python vLLM entry. `engine-update-matrix.json` records every exact ID, offered version/ref, method and estimate.

Covered: stock CPU/CUDA/stock-next llama.cpp; Buun, Rotor, Prism, expert-cache, IK, llamampere, BeeLlama and Ninfer; isolated/shared vLLM; SGLang; ExLlamaV3; HyperQwen; Strata; tqllm; Magnitude. Experimental engines outside this catalog, such as XeStrata, have no additional managed updater implied by this audit.

All 19 current offers declare `requires_build=false` and `build_seconds=0`: the supported installation path consumes already prepared qualified artifacts/wheels. Building upstream source to produce a new qualified offer is currently maintenance work, not a complete UI/chat rebuild feature. A newer upstream release does not automatically become an installable AR offer.

## Time warnings, feedback and concurrency

- Models > Install already displays download size, estimated installation/build duration, expensive-work confirmation and unknown estimates. Current catalog install estimates range from 30 to 900 seconds where known; downloads and hardware can add time. These are estimates, not countdowns.
- Pack installation offers **Download and install in background**, a one-hour independent job limit, saved job IDs, phase messages, indeterminate progress, cancellation and 15-second refresh while that panel is active. It survives leaving the page/chat turn. Only one such setup runs at a time.
- This background controller is for reviewed component packs; the native-archive installation boundary is still request-bound. Do not present it as a universal durable updater/rebuilder.
- Settings > System refreshes active CLI update phases every three seconds while visible, up to 150 reads. It is status visibility, not a global release alert or guaranteed completion delivery. There is no all-engine/SDK release-notification feed, and the background package tool explicitly promises no completion notification to the model.
- Package/native operations use resource admission and owned process boundaries. Runtime-use claims block replacing/removing an engine that has active model routes. This preserves existing work rather than forcibly unloading it.
- Other chat, hosted/CLI calls and unaffected engines can continue when resources permit. Background execution alone cannot guarantee zero CPU/RAM/disk contention, especially on slow portable storage. Shared Python/runtime replacement is a different, potentially restart-requiring operation.

## Smallest useful next implementation

1. Add a common read-only update inventory: installed version, AR-qualified offered version, upstream version if reliably known, last check/error, and whether the offered update needs download, installation, build, route drain or restart. Keep “upstream newer” distinct from “ready to install.” Cache/bound checks; never build just to discover versions.
2. Reuse the existing owned job/resource machinery for explicit update requests and mid-session CLI retry. Show duration/disk estimates before admission, real phase/log feedback, cancellation/cleanup and a durable completion result. Prefer verified wheels/binaries; compilation is an explicit fallback.
3. Stage separately, keep the working version, then activate at an idle boundary for that engine. Defer a busy engine without stopping unrelated work. Shared dependency updates require their own reviewed delivery, not in-place arbitrary upgrades.
4. Add a small general notification and Rocko completion delivery so leaving Settings/Install does not hide the result. Avoid adding another orchestration stack or automatically switching active models to unqualified upstream code.

## Source anchors

- `native_cli_startup.py:121` — background startup controller; sequential bounded owned update processes.
- `native_cli_upgrade_worker.py:204` — Codex/Grok staging, package/probe checks, nonblocking publication/defer.
- `claude_sdk_upgrade_worker.py:236` and `claude_sdk_runtime.py:94` — candidate staging, execution lease and idle publication.
- `ui/settings-workspaces.js:404,578` — status panel and bounded visible polling.
- `component_application_services.py:1201` — catalog comparison returned as component updates.
- `ui/model-workspaces.js:3590` — engine page explicitly performs no upstream check.
- `ui/app.js:3676,3792,4130,4359` — estimates, background setup UI and pack-only submission.
- `component_setup_jobs.py:211,240` — one active durable setup; phase messages and cancellation.
- `native_component_usage.py:250` — refuse mutation while component routes/cleanup claims exist.
- `isolated_python_runtime.py:480` — same guard for isolated Python pack installation.
- `lm_studio_application_service.py:29` — supported management actions contain no SDK/app updater.
- `pyproject.toml`, `vendor/lmstudio-sdk-2.1.0.json`, `javascript_runtime.py` — pinned SDK/runtime identities.
- `packaging/linux/verify_dependency_update.py:87,111` — additive qualification constraints, not arbitrary retained-pin upgrades.

Existing tests for CLI staging/active readers, background setup outliving its submitter, cancellation, restart inspection and runtime-use guards were inspected. No new test result or live update qualification is claimed.

Evidence: `artifacts/maintenance/runtime-update-readiness-audit-20261017/`. No production source or ledger changed for this audit.
