# Orchestration smoke: restart checkpoint

Historical pause record. Chris resumed this work. Read
`docs/reports/harness/2026-09-04-ORCHESTRATION-SMOKE-REPAIRS.md` for installed repairs, native results,
the subsequent UI layout directive, remaining gaps and current runtime state.

Paused at the user's request on 2026-09-04, approximately 23:52 UTC, so Chris can restart after updating Codex CLI. This is an unfinished smoke-and-repair pass. Resume this scope rather than repeating reconnaissance.

## Authorization and intended behavior

Chris wants connected manual and conversational workflows: discover models, install optional creative libraries, plan suitable work, create and run sub-orchestrators, return completion/results to the main orchestrator, inspect/revise, and finish the accepted task. Check searchable durable history beside bounded working context. Use only Grok CLI, OpenRouter, and Codex CLI for model execution; no local models in this pass. Full creative package/model qualification is eventual work, not permission to start every large download now. Fix actual defects. Preserve concise useful feedback and avoid toast popups.

The user then requested a pause for a session restart. The underlying scope remains active. No persistent goal was created and no assistant sub-agents were spawned.

## Live observations

Native launch used `tests/browser/launch_native_ui_profile.ps1 -Profile openrouter-gpt-32k`, launcher PID 16352. Testing attached to the actual WebView2 through CDP 9229. Worker: OpenRouter `openai/gpt-4.1-mini`; reviewer profile: `google/gemini-2.5-flash-lite`. Existing credential reference used without logging its value. This pass has not yet executed Grok, Codex, a child workload, or a reviewer workload.

- A simple arithmetic turn answered 391 correctly in about four seconds, one model step and no tools. Its prompt explicitly prohibited agents/tools, so this does not establish unprompted simple-task routing. Code shows direct chat does not automatically create children.
- The natural request to check speech-library installability and search Kokoro models failed operationally. Rocko called `application.tts.manage` with unsupported `action=list`, then `application.models.hub.read` with query/limit but omitted `action=search`. Both required existing exact tool approvals. These observational requests were reviewed/approved; no installation occurred. The answer incorrectly generalized malformed requests into unavailable functionality. This is failed behavioral evidence.
- The natural delegation request also selected the wrong tools. It read `application.models.catalog`, then proposed a fabricated `application.skills.routes.manage` prepare payload for `orchestration.delegate`. That skill mutation was **not approved**. The exact turn was stopped normally and its canonical transcript confirms cancellation.
- Snapshot comparison proves zero new capsules and zero new goals across these checks. Parent/child execution and result return remain unproven in this pass.
- Live `/history?action=status` returned `historical stream cursor differs from canonical head`. Legitimate unindexed events were being treated as corruption by the lightweight status method.
- Archive caller resolution incorrectly reused user grants for other callers, including model capsules. Chat/Canvas already have stricter identity semantics.
- Context explicitly said search/recall was not mounted.
- Live optional offers show all 20 TTS entries blocked in this runtime. Whisper has qualification data but shared-dependency activation is blocked. Omni entries are also blocked. `vme.audio.soundfont` is absent and installation-ready, suitable for a prospective small package smoke. No component or model download/install started.

The archive indexes declared text from canonical session events, primarily user/assistant conversations and system context. It is lexical FTS, not semantic memory. This does not establish a searchable archive of every tool payload, worker output, operation, or mailbox; those have separate evidence stores. The recursive supervisor returns operation outputs synchronously. Automatic background completion-to-parent wakeup and a revise-until-finished loop are not established. A mailbox assignment or new capsule alone does not execute a workload. Recursive effect approval/resume remains an existing limitation; do not claim child installers are fully supported.

## Prepared changes: source only, live verification pending

Seven implementation files changed:

1. `src/agent_rocko/historical_archive.py`: status verifies indexed boundaries and reports ordinary lag with `ok: true`, `stale`, and `pending_events`. Real indexed-head drift still fails. One SQLite read transaction and bounded canonical boundary reads. Full `verify()` retains strict behavior.
2. `src/agent_rocko/orchestrator_fabric.py`: recall distinguishes first-party user identity, external users, capsule identity, own history, and explicit grants. Permissions are computed once per snapshot. System context now describes direct simple answers, suitable task lists/delegation, actual operation execution, evidence, and correcting invalid requests before claiming unavailability. No new scheduler, background loop, automatic goal, or permission widening.
3. `src/agent_rocko/orchestrator_application_services.py`: history search accepts optional `capsule_id`, restricted through the existing recall authority.
4. `src/agent_rocko/ui/orchestrator-workspaces.js`: Context now has working-context explanation and bounded archive search/recall. It refreshes before a new query, shows 20 hits per page, preserves query/cursor while paging, recalls exact messages with matching receipts, and renders text. Navigation owns cancellation. Identity/scope/routing move into details. Opening a message does not add it to model context. Native layout/interaction checks are pending.
5. `src/agent_rocko/component_application_services.py`: read-only `availability` action supports query/limit and compact installed-state/installability/blocker projections, without effects.
6. `src/agent_rocko/mediated_application_services.py`: focused exact examples for component availability, model search, history, and operations; filtered contract lookup guidance. Failed service responses now raise their real safe error instead of becoming successful tool-handler returns. Exact effect approvals remain intact.
7. `src/agent_rocko/api_contracts.py`: `action=examples` supports optional `capability_id` to avoid dumping every example into model context.

Six public examples added, 78 total: child creation, operation task list, operation execution, component availability, install impact, selected history search. OpenAPI and manifest regenerated and checked. `mediated_model_tools.py` was backed up but not modified; selection-term improvements were considered but not implemented.

Before copies: `.recovery/20260904-orchestration-smoke-before/`. Pre-existing dirty-tree work preserved. No commit, push, rootfs rebuild, portable release, or promotion.

## Checkpoint verification and closing state

- 43 Python checks passed across historical archive, mediated application services, components, and API contracts: `checkpoint-tests-final.log`.
- Two focused fabric checks passed, including history isolation and explicit grant/revocation: `checkpoint-authority-tests.log`.
- Twelve JavaScript checks passed, including all six orchestrator renderers and scoped history search/recall with plain-text rendering: `checkpoint-ui-tests.log`.
- Ruff passed for changed Python implementation/test files.

Total: **45 Python and 12 JavaScript checks**, not whole-product qualification. Superseded failing logs remain. Preparation fixture/count errors were corrected. Completed transport is not evidence that the failed natural-language requests succeeded.

AR was stopped through native Shut down. Independent host checks found no AgentRocko/AgentRockoRuntime process, no listener on 10190 or 9229, and no running WSL distribution. All test processes completed. The installed Linux package still contains the previous feedback-repair source: these new edits were made after startup. The next normal launcher setup must install them before live testing. Reloading the page alone does not refresh server-cached UI assets.

Evidence: `artifacts/qa/orchestration-smoke-20260904/`. Read `baseline.json`, `baseline-smoke-transcript.json`, `baseline-graph-delta.json`, `delegation-misdirected.json`, the final test logs, `checkpoint-source-manifest.json`, and `checkpoint-exit-state.json`.

`native_smoke.py` drives the actual running WebView and real first-party client. POST arguments use `body`. Original per-turn JSON captures may contain the previous assistant answer while the current turn awaits approval; use the canonical transcript for actual outcomes. It never auto-approves arbitrary tools. The original probe used the wrong `/models/fleet` path; obtain the correct fleet route from the catalog. No local model route was invoked.

## Resume order

1. Normal remote-profile launch, installed-source/data comparison, then actual native Context search/paging/recall/errors/isolation/layout. Recheck archive status after cancelled or unfinished turns.
2. Retry ordinary component/model discovery. Require valid real calls and truthful blockers; confirm service rejections appear as activity failures. Tool paging currently advertises 16 schemas at 32K context. Other tools remain discoverable with `tool.catalog_page` and `tool.schema`. Investigate selection/discovery if Rocko still guesses unrelated tools.
3. Retry natural delegation with a small read-only child plus independent reviewer. Manually exercise the equivalent operation if needed to separate chat/tool-selection defects from backend defects. Public examples now provide exact payloads. Keep concurrency bounded, no local models, no goal. Verify task states, artifacts, review acceptance, result return, and cleanup.
4. Check updated Codex CLI and Grok CLI. Their native tools/compaction remain their own. Codex has optional MCP configuration in its adapter; verify actual AR service access rather than inventing a second protocol or assuming parity from simple chat.
5. Compare manual and orchestrator model search/install review. Consider the small ready soundfont pack for actual installation after inspecting its exact review. Preserve TTS/Omni blockers; no donor environment installs or fabricated locks.
6. Continue history/compaction and parent/child completion-loop checks. Broader creative library/model/use qualification and workflow coverage remain unfinished.

Earlier completed baseline: `docs/reports/ui/2026-09-04-FEEDBACK-AND-EFFICIENCY-REPAIRS.md`. Initial donor audit: `docs/reports/audits/2026-09-04-INITIAL-RECON-AUDIT.md`.
