# Self-audit of the last 14 hours

Audit requested 2026-10-25. Window: **08:45:35–22:45:35, machine local time, UTC−07:00**. Main Agent Rocko project only.

## Assessment

The session-isolation and conversation-continuity work has substantial supporting evidence. The latest quick-start/on-demand slice was closed too early for the user's practical brief. Its load mechanics and short chats passed, but those checks did not establish that the new assistant could use tools, create its own team, or manage the same saved setups through Rocko and the UI.

This audit found **eight implementation issues**, reproduced by **11 new desired-behavior probes**, plus the already known startup/performance problem. None of those issues was repaired during this audit. Application source, installed code and live configuration were left unchanged. Only audit material, isolated test state and this report/index were written; no new inference, model downloads, app restarts or account operations were performed.

Existing focused checks still pass: **134 Python tests, 18 UI tests and six real Linux retention tests**. The new probes fail on the missing behavior; they are not counted as passing product tests. The initial JavaScript probe import error was a corrected audit-driver mistake and is excluded from findings.

I did not establish a critical permission bypass in the inspected changes. This is a review of this operation, not a whole-product security certification or a claim of perfect readiness.

## Scope and evidence quality

Seven work packets cover private sessions, concurrent workflows, the master/context audit, provider-session architecture, master optimizations, LM Studio/DeepSeek follow-up and quick-start/JIT controls. The audit froze **42 product-source candidates and 20 test files**, examined changed areas and relevant callers, inspected the new modules and compared saved results with their stated claims.

The repository contains extensive older uncommitted/untracked work. Modification times identify candidates, not authorship. Frozen operation baselines were used where available; some quick-start baselines were captured after development had already begun. Accordingly, this report does not represent a clean atomic 14-hour Git patch. One timestamp candidate, `harness_context.py`, had no substantive text difference from its available baseline. No baseline/current file changed between LF-only and CRLF-containing conventions in the reviewed set.

Independent checks during this audit found:

| Evidence | Rechecked result |
|---|---|
| Current files versus frozen audit snapshot | All 62 source/test files unchanged |
| Installed source plus runtime package, 42 product files | All 84 paths match current source |
| Master optimization's ordered, deduplicated XML receipts | 375 passed, zero unresolved; matches its report |
| Shared-model engine log, slot 0/task 35 and slot 1/task 280 | Overlap recomputes to **8.599494 seconds** |
| Follow-up and quick-start report hashes | Match their saved completion receipts |
| Newly run existing regression groups | 134 Python, 18 UI, six Linux retention cases pass |
| New audit acceptance probes | Nine Python and two UI cases expose the findings below |

The historical 375 cases overlap other runs and are not added to the new totals. The successful live tests were not rerun merely to reproduce their prior result.

## Findings, in recommended repair order

### F1 — P2: New agent's permission checks and the supplied profile do not support the promised coordinator behavior

`ui/new-agent-dialog.js:68–70` applies ordinary child permission-subset checks even when the parent is Rocko. Rocko's empty explicit capability/project lists represent its special master authority; the backend correctly exempts the master at `orchestrator_fabric.py:1457–1467`. Consequently, a legitimate saved profile containing `orchestrators.manage` is blocked by the quick-start UI even though the canonical creation API permits the master to assign it. Project-bearing profiles have the same mismatch.

The saved **Local assistant (Qwen27B)** profile has `can_create_children=true` but **an empty capability list**, as recorded in the final quick-start receipt and `finish_state.py:35–39`. A child needs `orchestrators.manage` for management calls (`orchestrator_fabric.py:1232`) and explicit capabilities for its application-tool catalog (`:2428–2434`). The UI's “Can create its own team” label therefore overstates what this profile can do. A `READY` reply did not test that ability.

**Repair:** align the master-specific UI check with the existing backend authority. Offer truthful chat-only versus explicitly equipped assistant/coordinator profiles. Correct the supplied profile under explicit operator authority, without granting every new child unrestricted tools. Workspace edit permission remains separate.

**Acceptance:** choose a legitimate tool-bearing profile from main Chat, create exactly one child, perform a small real read-tool task and one tiny delegated task. Preserve denials for ordinary parents that try to exceed their authority. Two audit probes reproduce the UI rejection and the supplied profile mismatch.

### F2 — P2: Rocko cannot manage the same on-demand setup the user saved manually

`on_demand_models.py:31–32` normalizes UI principals to `user` but leaves `capsule/rocko` separate. Saving the same name through Rocko consequently creates a different route (`:124–147`); removing the UI-owned setup is denied at `:187–188`. This contradicts the requested manual/chat equivalence. The agent-profile catalog already implements the required master/operator mapping, but the model-setup catalog does not.

**Repair:** pass the actual configured master identity into this owner mapping, as AgentProfiles does. Preserve other agents' ownership boundaries and effect-approval checks. Reconcile duplicate names deliberately rather than silently replacing a different owner's setup.

**Acceptance:** UI save → Rocko inspect/update/remove → UI reflects the same setup, with one route identity and correct revision/replay behavior. An unrelated child remains unable to remove it. Two isolated probes reproduce the current denial and duplicate route.

### F3 — P2: On-demand status can advertise readiness or availability that execution will reject

`on_demand_models.py:228–239` derives status from a cached executor pointer and active count. Manually unloading the backing model leaves the logical route reporting `ready`. A failed load enters the 30-second backoff, but the route still publishes `available` capacity. The list handler also projects cached runtime state. Inference checks catch the underlying condition later; the selector/scheduler/user sees misleading information first.

**Repair:** use one truthful status projection incorporating backing-owner state, load errors and retry time. A cold eligible setup can remain “loads when needed”; a known failed/backing-unavailable route should not claim immediately usable capacity. Avoid adding slow SDK health probes to every UI read.

**Acceptance:** manual unload becomes standby without another inference; a failed/stale load shows its reason and backoff instead of available capacity; recovery restores eligibility. Two isolated probes reproduce the stale-ready and failed-but-available cases.

### F4 — P2: The JIT wrapper drops LM Studio's qualified prompt-counting support

`LMStudioModelAdapter` declares prompt-counting support (`lm_studio.py:489`), and `_OwnedExecutor` preserves it with identity/capacity checks (`lm_studio_lifecycle.py:754–766`). `OnDemandExecutor` exposes only route, context and execute (`on_demand_models.py:36–55`). The production wrapper therefore reports counting unsupported even after that JIT model is loaded. The small-context preliminary fallback at `model_harness_runtime.py:2298` cannot use the available counter.

**Repair:** preserve qualified counting for the exact owned loaded instance. Define the cold-path behavior carefully: viewing a recipe must not load it, and counting must retain resource ownership, identity and cancellation checks. Do not simply relax context admission.

**Acceptance:** a resident LM JIT route exposes the same qualified counter as its direct route; idle reads never cold-load a model. The audit's warm fake demonstrates the capability loss. This does **not** establish that fixing it will make every full 8K coordinator prompt fit.

### F5 — P2: Grok retention stops making progress once its inventory is large

`native_cli_retention.py:57–70` raises before selecting any cleanup batch when one workspace exceeds 20,000 entries, the aggregate exceeds 32,768, or workspace count exceeds its bound. Subsequent sweeps see the same inventory and fail again. Thus an owned, eligible old-session accumulation can disable its own automatic cleanup. Inventory enumeration also occurs while the profile is exclusively locked, before the two-second deadline is checked (`:155–175`), so small deletion batches do not bound the cost of that scan.

**Repair:** make these limits bounded page/cursor boundaries that still progress. Bound enumeration as well as deletion, preserve old/recent/link/authentication safeguards and avoid holding an inference-blocking profile lock during a large inventory walk. This is not a request to delete young or protected data to meet a hard quota.

**Acceptance:** synthetic inventories beyond each limit progress across sweeps; active profiles and protected files survive; a slow inventory does not monopolize the profile. The isolated 20,001-unique-session probe fails at the current guard. The six existing real Linux safety tests still pass.

### F6 — P3: Codex's new prefix split rejects a valid system-only mediated request

`native_cli_provider.py:1885–1903` removes all leading system messages, then constructs a replacement `ModelRequest` from the remainder. If every message is a system message, the remainder is empty and the request constructor raises. The former prompt encoder accepts that otherwise valid request. No provider process is needed to reproduce it.

**Repair:** keep the unsplit encoding when splitting would leave an empty message body, preserving roles and byte/context bounds. Do not invent a user message solely to satisfy the constructor.

**Acceptance:** one or several system-only messages serialize successfully; mixed-role order, private instruction files and cleanup remain covered. This is an adapter edge case, not a claim that the normal live master chat failed this way.

### F7 — P3: Editing a setup name during review can save the old name

`ui/on-demand-setup.js:23,41–47` allows editing while the review is pending. Input invalidation is overwritten by the old response, and the final form comparison excludes the name. The user sees the new name but enabling saves the reviewed old name. The model configuration comparison still prevents a changed configuration from slipping through this particular path.

**Repair:** include the name in the review identity and ignore stale review responses, or freeze the relevant controls during review. Keep stable mutation identities for uncertain replies.

**Acceptance:** delayed review + edited name cannot enable an obsolete plan. The isolated UI probe records an actual save request for `Old name` after the field displays `New name`.

### F8 — P3, latent integration defect: a verified model maximum is lost through the external executor wrapper

`_ExternalModelExecutor.__init__` (`model_route_execution.py:141–144`) copies the configured context cap but not `model_context_tokens`. The new shared context helper therefore sees 32K through this wrapper when the supplied delegate independently limits the model to 8K. Direct-adapter final admission still protects the actual limit.

**Repair:** preserve the effective limit and its provenance across production wrappers and request pins, while keeping genuinely unknown maxima unknown.

**Acceptance:** direct and wrapped executors yield the same effective limit and diagnostics; changing a known maximum invalidates the appropriate existing pin. This is reproduced with supplied trusted metadata. Current production discovery does not generally populate that separate maximum; no live context overflow or model-detection claim is made here.

## Known performance and qualification gaps

**Startup/status latency remains a substantial open issue.** Thirteen saved successful launches in the window took **183–271 seconds** each, totaling **45.336 minutes** of startup wall time. That excludes failed launches, permission waits and model loads. Post-start records include reads eventually completing at about 25, 31 and 42 seconds and slow audit-log appends. These observations support an I/O/logging performance investigation; they do not establish the sole root cause. The current diagnostic-read timeout is shorter than some of those completions.

**Real tool-workflow cache efficiency is unresolved.** The controlled Codex prefix experiment's 98.84% warm cache reuse is supported, but the actual five-call master tool workflow reported zero cached input across its calls. Those are different workloads. The optimization did not establish a general latency gain or cost reduction.

**The full native 8K LM Studio conversation still has no completed answer.** The 4K/8K loads and exact two-slot readbacks succeeded; the conversation failed in preparation. The report correctly retains this as unqualified. A repair should record exact instruction/token counts, counter availability and reserves at the failing guard, then perform one bounded retest. The later 16K JIT `READY` replies do not close it.

**Autonomy and scale claims remain bounded.** Two independent coordinators and two shared-engine slots have live evidence. Setup was operator-assisted; arithmetic and numbered-marker tasks are not a full autonomous coding/creative campaign or a large swarm benchmark. One synthetic output shortened a requested sentence and was accepted under narrower reviewer criteria. That limitation was honestly recorded and should remain so.

**Provider coverage is incomplete by design.** Sol, Grok 4.6, Gemini and DeepSeek have live continuity evidence in the reviewed work. Grok 4.7 has role-specific earlier success and a later failed route trial, so these do not form a universal current pass. Claude live use was skipped while unavailable. OpenRouter's 402 was an account/funding failure. All local engines, fresh-PC first install and an unattended Windows authorization flow were not requalified in this window. Normal-user launches with maintenance-assisted disk attachment are correctly documented as such.

## What held up

The private-workspace boundary, sender binding, explicit message grants, project read filtering and prospective task-message approval changes survived the focused regression review. The real offline-command sandbox evidence is scoped to commands; neither code nor UI now promises a separate VM for each agent. Graph mutation waiting preserves real cross-process leases and exact revisions. Concurrent workflow evidence is genuine engine-slot overlap, not merely overlapping HTTP submissions.

AR remains the conversation authority across model switches. Accepted user decisions survive a failed provider call; canonical history is retained when the working projection shrinks. The current file versions are actually installed, so the issues above cannot be dismissed as source-only changes waiting for application. New telemetry kept the older public result format intact. Source line-ending conventions and the two checked report-hash chains were preserved.

## Self-assessment of execution and testing

Testing was **uneven**. Authority, continuity, replay and concurrency received useful focused coverage. The newest layer was under-tested at the feature boundaries: UI-created versus agent-created presets, master implicit authority, child tool availability, manual unload, failure backoff and adapter capability forwarding. A short `READY` reply proved loading and text response; I used it too broadly as practical assistant readiness evidence.

There was also avoidable setup/restart cost. Missing served-module registration happened once for Context and again for the quick-start assets. The recursive import-graph check existed and should have run before each first native launch. Driver mistakes and repeated short-screen/viewport cleanup checks consumed time without increasing model coverage. One overly broad archive search preceded a source-health rollback; the historical report correctly treats its contribution to contention as uncertain. These are process weaknesses, not additional model failures.

The reports generally preserve failures, operator assistance and limits well. The change-provenance process needs improvement: record the source baseline before editing, use a bounded per-operation manifest or clean source checkout, and avoid treating installed-after-development bytes as an original baseline.

## Recommended next repair pass

1. Fix F1 and F2 first: a useful new assistant profile and genuine UI/Rocko setup-management equivalence.
2. Fix F3 and F4 together with F8: truthful route state and consistent adapter/context capabilities.
3. Fix F5–F7 with the isolated acceptance probes, preserving retention/permission/replay safeguards.
4. Run those new cases plus the existing focused regressions, then use **one grouped normal source restart**. In the visible native app, perform one real read-tool/team task through New agent and one bounded JIT task/idle-unload check. Avoid another broad unchanged engine campaign.
5. Treat the failing full 8K preflight and startup/status/cache performance as explicit follow-up qualifications. Instrument before changing budgets or scheduling; preserve required authority instructions and durable effect evidence.

This audit is complete. The implementation issues remain open for repair; it does not supersede the failed native 8K result with a pass or certify the whole app as ready for public release.

## Reproduction packet

`artifacts/maintenance/self-audit-14h-20261025-224535/`

- `SCOPE.json`, `SOURCE-REVIEW-INVENTORY.json`, `snapshot/`, `diffs/`: bounded window, frozen code and available-baseline differences.
- `test_audit_regressions.py`, `new-agent-permissions.test.mjs`, `on-demand-review-race.test.mjs`: ready-to-use failing acceptance probes, outside normal test discovery.
- `new-findings.xml`, `additional-findings.xml`, `preset-finding.xml`, `retention-finding.xml`, their text outputs and UI outputs: failures and corrected-fixture supersession.
- `existing-regressions.xml`, `existing-regressions.txt`, `existing-ui.txt`, `linux-retention.txt`: current passing checks.
- `verify_evidence.py`, `EVIDENCE-VERIFICATION.json`: installed hashes, historical test recount, engine-log overlap and report integrity.
- `FINDINGS.json`, `AUDIT-CLOSURE.json`: machine-readable findings and completion of this audit.
