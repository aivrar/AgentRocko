> Current execution roadmap (2026-09-30): [HARNESS-ACTIVE-ROADMAP.md](HARNESS-ACTIVE-ROADMAP.md). Canonical progress remains in work-ledger.json; dated findings below are historical inputs.

# Harness-only intake from side_auditor

Updated 2026-09-27 (evidence directory uses September 28 UTC).

[Current scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) and [B11 work/status ledger](WORK-BLOCKS.md#b11) own execution status. This document reconciles the research; it is not a second scorecard.

## Scope and evidence

The user selected the AR harness only: direct assistant implementation, CLI routes, LM Studio and distro-local models. Work from source with isolated state and targeted tests. Do not resume creative porting, model-pack downloads, packaging or activation as part of this intake. No new providers or llama forks are needed.

The [research entry point](../../../../side_auditor/START_HERE.md), [findings map](../../../../side_auditor/FINDINGS_MAP.md) and [report index](../../../../side_auditor/README.md) organize 15 dated reports and a 333-entry donor research inventory. Reports distinguish source inspection, historical trials and live acceptance. Preserve those distinctions. The [donor migration contract](E:/linux/template/app/apps/TQ_Server/docs/adr/0020-tq-to-agent-rocko-migration-contract.md) requires behavioral transfer with tests; it does not authorize copying donor runtime state or weakening AR effect boundaries.

This intake checks the concrete priority claims below against current source. It does not certify every paragraph of the research, every historical trial, live model quality or competitive performance. External experiments are not automatic implementation requirements.

## Reconciled work

| Owner | Finding and current evidence | Bounded acceptance |
|---|---|---|
| B11-01; FM-05/OA-08 | Recursive steering was durable but missing from built-in prompts. Fixed in source in C099. Core runtime interrupt/reprojection already exists separately. C100 now blocks stale completion and preserves direction across repair rounds. Active-call interruption/acknowledgement and live qualification remain incomplete. | Deliver the accepted instruction set at the next decision boundary; bind delivered IDs/hashes; prevent stale review/completion; keep effects and permissions exact. Explicitly define active-work continuation versus interruption. |
| B11-02; FM-07 | `RecursiveOperationSupervisor.settle` waits without a timeout and drains futures on every exit, including the executor context manager. C101 now separates caller waiting from owned drain and pins model/reviewer preparation through completion; targeted source checks pass. | Deadline/cancel becomes observable within a bound. Still-running work remains owned, fenced and counted until it drains; no false clean cancellation or duplicate dispatch. |
| B11-03; FM-05 | `workflow_revisions.py` requires a terminal source workflow, clear resources and a new workflow ID. Reviewer suggestions are advisory to the original fixed graph. B03-08 delivered linked revisions, not one continuing campaign. | A versioned owner-controlled task list can admit/reject in-scope reviewer additions, execute immutable rounds under existing resources, and require current-plan review before campaign completion. |
| B11-04; FM-03/OA-07 | AR already pages/promotes schemas and preserves requested answer room. LM Studio reads loaded context through its SDK; owned llama binds observed per-slot context. Broad mandatory instructions/tools can still crowd a 16K worker. | Exercise a narrow real local coding/tool task at measured 16K; test schema promotion, bounded observations and full final response. Reuse deterministic context tests; add larger windows only when they answer an unresolved question. |
| B11-05; FM-01/FM-07 | Exact route resolution is present. Task-ranked eligible selection and fallback across preapproved routes are absent. Hosted pool context is declared, not provider-catalog inferred. | Keep pinned mode. Add only explicit eligible routing with context/capability/privacy/resource bounds, bounded safe retry/fallback and exact selection receipts. Never replay an uncertain effect. |
| B11-06; FM-04 | Automatic checkpoint text explicitly says it is not a semantic summary. `resume_summary` copies that text. Canonical hash-linked history and archive retrieval already exist; lack of useful carry-forward is not absence of an archive. | Preserve a middle decision through compact/restart/resume with exact permission-scoped provenance. Fail transparently when recovery cannot fit; never delete canonical history or claim a generic omission notice is a semantic summary. |
| B11-07; FM-08 | `LearnedArtifactAuthority.qualify` defaults to empty regression evidence; `AgentSkillPackageAuthority.publish_active` does not enforce historical replay proof. The benchmarked wrapper is stricter. No ordinary-chat exploit or demonstrated skill uplift was observed. | Make the published learned-skill replay requirement consistent at the actual admission boundary; maintain held-out evidence, content identity, independent review, rollback and existing curated-skill semantics. |
| B11-08; FM-01/02/03/06/09, OA-01/07/08/09 | Deterministic/source contracts do not establish current role fitness or the whole user journey. Keep CLI internal tools distinct from AR-mediated effects; distinguish source, installed and live capability. | One small source-served journey using Grok plus LM Studio/distro-local Qwen as available, with simple direct work, useful delegation, independent review of a planted defect, accurate capability diagnosis, visible status and resource cleanup. Exact model/context/reasoning receipts; no blanket 10/10 claim. |

B09-03 retains broader recovery, backup/restore, role-fit and interoperability acceptance. B10-03 retains the installed guardian rollback blocker. These are linked dependencies, not newly duplicated tickets. FM-10/OA-03/04 remain covered there. Generalized non-build task grants (OA-02), hostile-content qualification (OA-05), real protocol/skill utility (OA-10), and lifetime/contended performance remain research-backed acceptance work in those retained scopes; recheck existing coverage before opening implementation changes.

## First source repair: C099

`orchestrator_fabric.py` now appends the dispatch's exact accepted steering in chronological order after assignment/dependency evidence. Later instructions supersede earlier instructions without changing tool authority or the worker/reviewer role. Both ordinary recursive execution and workflow-round execution use this point. Combined steering/evidence exceeding the existing prompt byte bound fails before provider resolution/inference; there is no silent truncation. Output receipts record steering IDs and instruction hashes, not a second copy of private instruction text.

This is **delivery at dispatch**, not proof the model obeyed it, not active-call interruption, and not the missing completion gate. A direction accepted during a worker call reaches a subsequently dispatched reviewer; the worker receipt truthfully records that it did not receive the later direction. This remaining distinction is why B11-01 stays in progress.

Verification, using production fabric/runtime with deterministic provider substitutes and temporary state:

- Three new regression cases fail on the original code: before-run delivery, next-dispatch delivery, and oversized steering. All three pass after the repair.
- Existing mediated worker/independent-review integration passes. The focused selection totals **4 passed, 1 failed** in 7.35 seconds.
- The one failure is `test_recursive_operation_uses_one_h2_lease_and_independent_reviewer`: its unrelated negative self-build setup expects an obsolete rejection. It fails before executing the changed path. Re-running this case against the saved original production module reproduces the exact failure (1.26 seconds). It is not silently counted as a pass and is retained for B11-08 test alignment.
- Ruff F checks pass. No full suite, distro build, install, model download or live inference was run.

[Exact change and verification record](../../../../artifacts/maintenance/harness-side-auditor-20260928/RESULTS.md).

## Current-direction guard and repair continuity: C100

C100 adds a revision-fenced completion guard: every final reviewer must have received the latest accepted steering. A direction arriving during the final review or immediately before completion produces `steering_requires_review`; completed worker/reviewer effects are not replayed. Managed workflows apply the same rule when an operation fails a review and would otherwise start a repair, and when reusing an earlier approved review.

Owner instructions carry into subsequent immutable repair operations in their original order. The inherited ID/hash prefix is verified before dispatch and reconstructed after interruption; a mismatched prefix blocks work. No new scheduler, provider, dependency, permission layer or unbounded retry was added.

**Active-call semantics:** an accepted steer affects the next dispatch. It does not imply that an already running model saw it, nor does it interrupt an in-flight effect. Receipts record the actual dispatch instruction set. When a final review is stale, the current implementation blocks with a durable reason; fresh-review continuation and user-facing acknowledgement remain work for B11-01/B11-03. This is not full live-steering closure.

**Verification:** five fabric steering cases pass (including the final-commit race); the supervisor/workflow selection passed 58 tests before repair-continuity extensions; the final affected workflow suite passed 30 tests in 57.62 seconds, covering approved/rejected late steering, selective repair inheritance, interruption before repair dispatch, and stale reused approval. Ruff F checks pass. These are production-harness tests with deterministic providers and isolated temporary state, not live-model obedience or UI qualification. No full app suite, build, installation, download or activation.

[Exact source changes and checks](../../../../artifacts/maintenance/harness-steering-guard-20260928/RESULTS.md).

## Complete report reading map

All 15 dated reports have been read in full. This records which research informed which existing work item; it does not certify every external claim, historical run or source file cited by a report. Adapt and improve useful mechanisms for AR; success means verified reliability, task quality and efficiency, not copying implementations or accumulating features. Optional research remains optional until an in-scope measured problem warrants it.

| Report | Existing work mapping | Scope |
|---|---|---|
| [2026-09-27-agent-rocko-harness.md](../../../../side_auditor/2026-09-27-agent-rocko-harness.md) | B11-01/02/04/06/07/08 | Current AR architecture, mediated authority and source/installed evidence boundaries. |
| [2026-09-27-tq-server-harness.md](../../../../side_auditor/2026-09-27-tq-server-harness.md) | B11-03/04/05/06 | Donor mechanisms; preserve AR authority and durability rather than TQ runtime defects. |
| [2026-09-27-tq-vs-agent-rocko-harness-audit.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-harness-audit.md) | B11-01 through B11-08 | Cross-harness gap overview; use bounded behavioral acceptance, not feature-count equivalence. |
| [2026-09-27-harness-routing-inventory.md](../../../../side_auditor/2026-09-27-harness-routing-inventory.md) | B11-04/05/08 | Native, CLI, owned runtime and LM Studio routing/context distinctions. |
| [2026-09-27-tq-vs-agent-rocko-live-steering.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-live-steering.md) | B11-01 | Dispatch delivery, late-review completion and safe active-call semantics. |
| [2026-09-27-tq-vs-agent-rocko-planned-tasklist-loop.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-planned-tasklist-loop.md) | B11-03 | Owner-controlled evolving campaign over immutable rounds; reviewer suggestions stay advisory. |
| [2026-09-27-tq-vs-agent-rocko-small-context-tool-visibility.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-small-context-tool-visibility.md) | B11-04/06 | Role-sized tool instructions, promotion and preserved answer room; canonical history remains intact. |
| [2026-09-27-tq-vs-agent-rocko-speed-and-failure.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-speed-and-failure.md) | B11-02/05; B09-03 | Bounded cancellation/recovery, safe fallback and measurable resource ownership. |
| [2026-09-27-tq-vs-agent-rocko-learning-and-skills.md](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-learning-and-skills.md) | B11-07; B09-03 | Consistent replay evidence at learned-skill publication, followed by measured utility. |
| [2026-09-27-self-awareness-and-self-building-comparison.md](../../../../side_auditor/2026-09-27-self-awareness-and-self-building-comparison.md) | B11-08; B09-03 | Truthful capability diagnosis and source/effect/test provenance; source-map coverage is not capability proof. |
| [2026-09-27-harness-competitive-methods-and-readiness.md](../../../../side_auditor/2026-09-27-harness-competitive-methods-and-readiness.md) | B11-01 through B11-08; B09-03 | Prioritize useful measured mechanisms; retain exact authority, replay and recovery contracts. |
| [2026-09-27-overlooked-harness-comparisons-and-ar-handoff.md](../../../../side_auditor/2026-09-27-overlooked-harness-comparisons-and-ar-handoff.md) | B11-08; B09-03/B10-03 | OA-01 through OA-10: review quality, bounded authority, recovery, trust, performance and useful interoperability. |
| [2026-09-27-opencode-v2-harness-claims-audit.md](../../../../side_auditor/2026-09-27-opencode-v2-harness-claims-audit.md) | B11-05/06/08; optional research | Separate verified mechanisms from promotional claims; no new interpreter or comparison campaign by default. |
| [2026-09-27-sol-pi-paper-source-note.md](../../../../side_auditor/2026-09-27-sol-pi-paper-source-note.md) | B11-06/07; optional research | External learning/context mechanisms are hypotheses, not automatic dependencies or implementation requirements. |
| [2026-09-27-tq-research-development-artifact-index.md](../../../../side_auditor/2026-09-27-tq-research-development-artifact-index.md) | B11 and retained B09/B10 evidence navigation | 333-entry reference index; reading the index does not claim re-validation of every underlying artifact. |

[Exact report paths, reading status and SHA-256 fingerprints](../../../../artifacts/maintenance/harness-steering-guard-20260928/report-coverage.json). No duplicate execution backlog was created.

## Owned deadline feedback and live baseline: C101

B11-02 is **source-verified**. Cancellation/deadline/pause feedback returns while unfinished execution remains fenced and counted, including after resource-lease expiry. Existing workflow states report stopping/cleanup-required until drain. A noncooperative Python executor is not forcibly killed or falsely declared clean. The targeted supervisor/workflow suite passed 68 cases; two additional startup/expiry cases passed separately (70 distinct cases total). The saved original workflow still times out at the new two-second response bound. No broad suite or build was needed.

The first live reviewed code task passed through production AR fabric with Grok4.6 high and Codex gpt-6-astra medium:42.177 seconds, exact latest-steering receipts, approved hash-bound review, five generated assertions subsequently executed successfully, and zero final execution leases/activities. Approximate orchestration overhead beyond the two recorded provider calls was0.645 seconds for this small task. This is a bounded baseline, not comprehensive coding/tool/UI/model-quality qualification.

Two LM Studio16K setup attempts did not reach inference:27B load timeout at120s; Flash Next rejected a missing `output_hc_norm.weight` tensor. Exact unload/absence and reservation release succeeded. B11-04/B11-08 retain local qualification. Initial fixture route/budget setup errors and older Grok-profile auth failures are recorded separately from model ability; current desktop login copies in isolated homes enabled the successful CLI run and were removed afterward.

[Complete C101 evidence and precise resume notes](../../../../artifacts/maintenance/harness-owned-deadline-20260928/RESULTS.md). B11 now has one source-verified item, two in progress and five open; source verification is separate from installation.

## Fresh review and late-steering repair: C102

B11-01 is **source-verified**. Managed workflows use their existing round/deadline limits to refresh stale reviews against frozen worker evidence and selectively repair only after fresh rejection. Revision-fenced sealing preserves a racing accepted direction; restart never repeats valid worker calls. UI acknowledgement distinguishes a saved instruction from delivery to active work and stays inline. Active calls still finish at their safe boundary; raw standalone operations keep their guard, and already terminal blocked workflows need a revised plan.

The affected suites passed **48 backend and 56 UI cases**. A live Grok 4.6 high / Codex Astra medium workflow took **77.172s**: old output rejected against a late correction, Grok repair, then independent approval. Three rounds, five calls, five generated assertions subsequently passed, and zero final leases/activities. The initial live hook failure is explicitly retained as failed qualification, not a product failure or a pass.

[Full C102 evidence and resume notes](../../../../artifacts/maintenance/harness-fresh-review-20260928/RESULTS.md). B11 now has two source-verified items, one in progress and five open. Next close the bounded learned-skill replay admission seam, then continue the owner-controlled campaign and context/routing work. No packaging or activation was performed.

## Learned-skill replay admission: C103

B11-07 is **source-verified**. Lower-level skill qualification, package publication and later resolution/search require exact passing historical receipts admitted to the curriculum for the same candidate and independent evaluator. Missing, altered, duplicate, failed and foreign evidence fails closed. Bounded indexed lookup preserves the original proof identity when newer replays appear. Legacy empty-proof publications require requalification; curated skills, absent baselines, other artifact types and rollback stay unchanged.

**24 targeted tests pass**, including the existing benchmarked-learning path. The saved original lower authority accepts omitted replay evidence and fails the regression. No model, build, install or activation was required. [Full C103 evidence](../../../../artifacts/maintenance/harness-skill-replay-20260928/RESULTS.md). B11 has three source-verified items, one in progress and four open. Next: B11-03 owner-controlled campaigns, then context/routing/local qualification and the remaining live journey.

## Continuing campaigns: C104

B11-03 is **source-verified**: bounded parent versions preserve the full plan, reused worker receipts, explicit hash-bound suggestion decisions and original deadline/task lineage. Fresh reviewers cover the current plan; current readable evidence and clear resources are required to finish. API, versioned model tools and workflow UI expose the controls without adding another scheduler.

244 distinct backend and146 distinct UI checks passed across focused runs, with wide/narrow source-browser screenshots. A two-version Codex Sol/Astra live campaign passed in55.869s with four model calls and seven generated assertions; owner decisions came from the deterministic qualification driver, not autonomous owner chat. Failed fixtures and their corrections are retained in [C104 evidence](../../../../artifacts/maintenance/harness-campaign-20260928/RESULTS.md). No build, installation or activation. Four B11 items are source-verified; context, routing/local qualification and the broader live journey remain.

**Current provider steering:** user permits Claude Code SDK and reports Grok quota nearly exhausted. Avoid further Grok inference for now. Claude Code2.1.283 is installed and its claude.ai Pro authentication is verified; AR Claude integration has not been implemented. Keep it portable and use existing owned process/resource/permission paths. Installed app remains stopped under B10-03.

## Execution order and guardrails

1. Finish B11-01's durable late-steering/review gate and B11-02's honest deadline/ownership behavior.
2. Add B11-03's continuing campaign over existing immutable rounds; avoid a second scheduler or permission system.
3. Address B11-04/05/06 together where request size, route choice and preserved decisions interact. Reuse existing catalog, archive and exact route bindings.
4. Close the small B11-07 admission seam with targeted regression coverage. Use B11-08's bounded live journey to qualify the changed behavior; do not repeat a broad benchmark after each patch.

The OpenCode/SoL-Pi/other competitor reports are mechanism references. No code-mode interpreter, autonomous research controller, extra reducer model, new dependency or large comparison campaign is authorized merely by its inclusion in the directory. Prefer existing exact archive handles and normal mediated calls; evaluate an optional mechanism only when a measured in-scope failure justifies it.

## Runtime checkpoint

The installed AR app remains stopped. The previously recorded guardian retry path can select an incompatible old build after a completed upgrade. Do not start `AgentRocko.exe`, rerun activation, alter guardian state or restore data to test these Python harness changes. That blocker remains B10-03, not a reason to perform another build now.

For source execution, use the production `agent_rocko.cli serve` path, separate state/run/log/cache roots, actual model harness and resource broker. `tests/browser/README.md` documents isolated state initialization but its UI-only example disables real harness/broker features: do not use those disabled settings for qualification. `tests/browser/qualify_conversation_work_slice.py` demonstrates the real source server with deterministic endpoints, not live-model proof. Native managed CLI calls require Linux containment; use the existing `linbox-Agent_Rocko` WSL directly when needed, without the installed guardian. Inspect credential references without printing or duplicating secrets unnecessarily. No persistent process was started during this intake.

## Research navigation

- [Transfer audit](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-harness-audit.md), [routing inventory](../../../../side_auditor/2026-09-27-harness-routing-inventory.md).
- [Task-list loop](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-planned-tasklist-loop.md), [live steering](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-live-steering.md), [speed/failure](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-speed-and-failure.md).
- [Small-context/tool visibility](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-small-context-tool-visibility.md), [learning](../../../../side_auditor/2026-09-27-tq-vs-agent-rocko-learning-and-skills.md), [self-awareness/building](../../../../side_auditor/2026-09-27-self-awareness-and-self-building-comparison.md).
- [Competitive priorities](../../../../side_auditor/2026-09-27-harness-competitive-methods-and-readiness.md), [OA-01–OA-10 acceptance queue](../../../../side_auditor/2026-09-27-overlooked-harness-comparisons-and-ar-handoff.md).
- [OpenCode claim audit](../../../../side_auditor/2026-09-27-opencode-v2-harness-claims-audit.md), [SoL-Pi source note](../../../../side_auditor/2026-09-27-sol-pi-paper-source-note.md), [333-entry TQ research index](../../../../side_auditor/2026-09-27-tq-research-development-artifact-index.md).

## Optional SDK and actual16K local evidence: C105

C105 adds an optional Claude SDK source route under existing AR ownership and host tools.45 distinct targeted checks pass across focused runs. Live Claude tools and an isolated complete response pass, but the full workflow remains unqualified. Qwen3.8-27B now loads at actual16K on LM Studio GPU0/3090; earlier GPU numbering assumptions were fixture mistakes. It makes correct tool exchanges but exhausts both2K and4K reply allowances. Exact unload and zero resources pass. No further unchanged reloads or whole-workflow retries. B11-04/B11-08 remain in progress; next B11-06 carry-forward and B11-05 eligible routing. [Full evidence and resume instructions](../../../../artifacts/maintenance/harness-claude-sdk-20260928/RESULTS.md). No packaging or activation; installed app stays stopped.

## Exact evidence through resume: C106

Summary resume now carries already required non-system checkpoint messages with original event hashes as historical evidence. Oversized copies refuse instead of dropping constraints. Both regressions fail on original;27 focused branch/context tests pass through automatic compaction, reopened state and resumed prompt. B11-06 remains in progress: arbitrary ordinary-chat semantic carry-forward is not implemented by this repair. [Evidence and remaining scope](../../../../artifacts/maintenance/harness-context-carry-20260928/RESULTS.md). No model calls or build.

## Preferred model selection: C107

B11-05 now has a read-only pre-dispatch selector over an explicit ordered allowlist, current owner capacity/publication, supported role, privacy and context (per-sequence for owned llama). Team UI exposes ordering, context and local-only default with inline rejection reasons. The selected exact ref still uses ordinary creation/admission; no adapter substitution, reservation or model call. Focused source and browser checks pass, including strict team-catalog compatibility. **Runtime retry/fallback remains open**, with effect certainty, cleanup and provider-specific authority/resource binding required. [Evidence, screenshots and remaining scope](../../../../artifacts/maintenance/harness-route-selection-20260928/RESULTS.md).


## Bounded workflow recovery and control repair: C108

B11-05 now supports opt-in typed failure recovery using existing exact-bound backup agents. Retry and fallback share the existing follow-up round/deadline budget. Positive terminal and host-mediated read-only effect evidence, released resources, no wider permissions, explicit privacy/context/capacity and actual worker/reviewer model independence are required. Completed work and committed choices survive restart; review suggestions survive changed assignments. Unknown/uncertain effects and native CLI-owned tool work do not automatically replay. UI offers collapsed ordered backups and inline decision receipts; historical tool definitions remain unchanged.

Focused recovery, API, controls and UI checks pass after correcting the documented failures. The source browser check at1440/760px passes, with screenshots inspected. B11-02's newly observed pause/drain integration bug and a short cancellation-control race were corrected without weakening resource ownership. No full suite, live inference, model load, build or activation.

**B11-05 remains in progress:** live recovery and capability/quality fit need qualification; vanished original routes can still block at existing authority checks. Do not claim native CLI replay support. Next source slice is B11-06 ordinary-chat semantic carry-forward beyond C106 required-evidence resume. [Exact evidence, limitations and handoff](../../../../artifacts/maintenance/harness-failure-recovery-20260928/RESULTS.md). The installed guardian remains stopped under B10-03; direct isolated source execution remains separate.


## Canonical quote memory and live local recovery: C109

B11-04 and B11-06 are source-verified. A narrow actual16K Qwen coding task completed with host tools, one controlled safe retry and independent Codex review; six saved-code checks passed. Ordinary unpinned middle decisions now survive model-selected, canonically verified quote compaction, reopened services and summary resume; actual Codex recall passed. Low-occupancy omissions cannot bypass preservation, and known omissions do not re-summarize every turn. No canonical history is deleted.

Backup filtering now skips unavailable or non-independent first candidates. B11-05 remains in progress for unavailable original-route authority. C108 wording correction: AR host-mediated CLI routes can retry with positive safe-effect evidence; native-owned tools/unknown effects remain excluded. B11-08 still needs model-driven owner campaign/completion delivery and full Claude workflow; temporary SDK support is not managed deployment.

Real source HTTP/browser checking found and fixed missing C107/C108 UI module registrations. Import-graph and wide/narrow checks pass. Failed test setup/evidence scripts are recorded separately from model or product failures. [C109 evidence and next steps](../../../../artifacts/maintenance/harness-context-and-live-20260928/RESULTS.md). No build, install or activation; **no build without explicit permission**.


## Current owner tool-catalog integration: C110

A real owner chat exposed unsupported bounded-map and uniqueness schema keywords in the new recovery policy before inference. The current orchestrator catalog could not construct. Bounded typed maps/unique arrays and the durable coordination-effect schema are now aligned without opening unrestricted JSON or changing the service/API format.145 focused checks passed; final17 map checks and Ruff F passed. [C110 evidence](../../../../artifacts/maintenance/harness-tool-map-20260928/RESULTS.md). Owner campaign qualification is separate. No build or activation.


## Model-owned campaign and Claude acceptance: C111

B11-08 is source-verified for its bounded journey. A real Codex owner used AR tools to plan, delegate to Claude, accept exact reviewer suggestions, reuse unchanged code, receive both completion signals and finish version2 in175.017s. Independent Codex review and eight later supervised generated checks passed. Actual source HTTP UI shows completed campaign/reused code/saved chat response at wide and narrow sizes; resources, threads and temporary credentials cleaned. Earlier Grok rejection/repair and C109 local16K evidence are reused, not rerun. [C111 exact evidence and limitations](../../../../artifacts/maintenance/harness-context-and-live-20260928/OWNER-CAMPAIGN-RESULTS.md). Seven B11 items verified; B11-05 unavailable-original-route authority remains. No build or activation is authorized.


## Original-route disappearance resolved: C112

B11-05 is source-verified. Canonical accepted-attempt metadata supports historical inspection when the original route disappears; it never creates an executor or bypasses the unchanged authority fingerprint, permissions, manifests, effect certainty or new-route admission. The production route adapter's availability exceptions now retain closed version2 facts.86 existing and15 new recovery/failure checks plus46 core workflow/preflight checks passed across focused runs; final restart boundary/Ruff pass. [C112 evidence and handoff](../../../../artifacts/maintenance/harness-missing-route-20260928/RESULTS.md).

**All eight B11 items are now source-verified for their recorded bounded acceptance.** This is not installed or universal-autonomy certification. Broader B09/B10 and optional managed Claude SDK delivery retain separate status. No build/install/activation is authorized; do not rerun passing model checks or expand the completed slice speculatively.


## Independent review corrections: C113

C109 memory acceptance was incomplete. Claude's F1-F3 source fixes prevent repeated summary failure from locking chat, reject non-chat quote provenance and bound summary candidates. Supervisor reviewed them, reproduced and fixed suppressed cleanup/quota failures, and resolved the used-backup diagnostic O4. Ordinary summary errors degrade visibly; cancellation, ownership/accounting and canonical integrity failures remain hard stops. [C113 evidence](../../../../artifacts/maintenance/harness-review-followup-20260928/RESULTS.md): 29 focused tests and Ruff F pass; prior broader Claude results retained, no rerun/live model/build. B11-05/06 remain source-verified with corrected coverage; installed delivery remains separate.


## Practical local repository qualification: C114

A concrete 16K Qwen attempt exposed the fixed 2,048 chat output-token ceiling. Source now supports an explicit allowance with matching context reservation and unchanged defaults. At 4,096, Qwen read, edited and tested the isolated repository in74.271s; exact-hash independent Codex medium review and held-out sandbox checks passed. 48 targeted tests and Ruff pass. Exact driver approval was required for write/run; this is not unattended delegated editing. B09-03 retains general non-build effect grants, concurrency/role qualification and hostile-content acceptance. [C114 evidence and candid fixture-failure record](../../../../artifacts/maintenance/harness-local-repository-20260928/RESULTS.md). No build, new downloads or installed change.

## Delegated copy editing without per-effect approval: C115

Local-user task grants now bind finite file/command effects to canonical user input, exact owned copy, recursive lineage and shared attempt budgets. A dedicated editing role uses existing mediated approvals, file preimages and offline execution; reviewers remain read-only. Exact copy inheritance permits file/test evidence reads without parent-chat visibility. New change comparison exposes immutable baseline hashes and added paths, with explicit scanner exclusions and materialization-mode accounting.

Focused tests/Ruff pass. Real 16K Qwen edited the copy and passed four actual sandbox tests with two host task approvals and zero per-effect operator approvals. The first reviewer correctly blocked missing change-scope evidence; after the comparison fix, a supervisor-initiated independent read-only review approved the saved work without repeating local inference/tests. Original blocked receipt and a separate observer aggregate-hash mistake remain recorded. [C115 evidence, 13-file manifest and limits](../../../../artifacts/maintenance/harness-workspace-grants-20260928/RESULTS.md).

B09-03 retains first-party grant controls, model-owned grant workflow qualification, bounded concurrency/role fit and live hostile-content acceptance. Deterministic authority tests are not universal prompt-injection proof. No new UI form, build/install/activation or downloaded model. All owned resources/credentials/processes cleaned; user LM Studio remains available, installed guardian stopped under B10-03.

## Workspace controls and model-owned qualification: C116 — audit checkpoint

First-party chat now creates one-message bounded grants and inspects/revokes saved permission. Reviewers can read verified immutable baseline text through a new read-only tool (discovery33; older catalogs retain their projection). The live model-owned owner/Qwen worker journey rejected a hostile README, edited only the allowed file and passed four actual sandbox tests. Negative review rejected the broken baseline. Missing original-content evidence blocked the first final review; the source fix enabled a separate model-owned read-only workflow to approve saved work and deliver completion, without repeating local inference or tests. The original block and observer/provider/setup failures remain recorded.

Focused Python/client/routing tests and final source HTTP browser roundtrip/screenshots pass. Controlled scheduler check confirmed peaks one/two under respective limits and independent reviews; it is not a local GPU throughput benchmark. All owned processes, credentials and model loads cleaned. [C116 results and limitations](../../../../artifacts/maintenance/harness-workspace-controls-20260928/RESULTS.md), [complete C115/C116 audit handoff](../../../../2026-09-28-HARNESS-C115-C116-CLAUDE-AUDIT-HANDOFF.md). B09/B10 broader items remain open; B11 bounded source status is unchanged. Stop for Claude audit before another slice. No build/install/activation authorized.

## C115/C116 independent review accepted: C117/C118

[Claude audit](../../../../2026-09-28-CLAUDE-HARNESS-C115-C116-AUDIT.md) found no permission widening and corrected oversized grant admission, released-copy grant inspection and blank UI arguments. C117 records its four-file hash chain and independent focused verification. C118 fixes invalid draft visibility/recovery and restores introduced line-ending drift against saved originals; source HTTP/browser regression passes with zero errors/resources. [Results, observation dispositions and latest 19-file manifest](../../../../artifacts/maintenance/harness-workspace-audit-followup-20260928/RESULTS.md).

B09-03 retains O1/O2 owner-checkpoint/grant admission concurrency, O3 retained-run capacity and O4 typed current-file paging. The backend reader already pages; only its model-facing projection needs exposure. O7 is a known earlier source-context transition. O5/O6 are addressed. No build, installation, activation or real inference. User LM Studio and installed guardian state unchanged.

## Concurrent task bookkeeping and atomic chat admission: C119

O1 compaction now verifies an exact canonical prefix while allowing only the three known reservation/revocation bookkeeping event types after it. Owner context integrity and immutable source receipts remain checked, while worker effects and user revocation stay independent of the owner model's execution lease. O2 chat admission now acquires the runtime lease before grants or mailbox delivery. Busy rejection leaves no partial grant or terminal mailbox identity; retry/replay and borrowed-lease/cancellation boundaries pass.

**Correction to prior intake:** ordinary chat also rejects a simultaneous executor; it did not have a durable queue to join. C119 preserves explicit busy rejection; no queue or automatic retry is claimed. [Results and 10-file manifest](../../../../artifacts/maintenance/harness-chat-admission-20260928/RESULTS.md). 11 new and 67 authority tests pass; selected context/chat tests69 pass with two previously recorded stale-fixture failures. No builds, installation, browser or real inference. Next audit items remain O3 retained-run capacity/accounting and O4 model-facing current-file paging, under B09-03.

## Workspace test-history admission: C120

O3's full-history accounting defect is fixed in source. Task run budgets are spent at history admission, after capacity is available and before process dispatch. The 128-record limit and explicit evidence removal remain; full refusal leaves the attempt usable, failed admitted tests count, and concurrent copies cannot spend the same last slot. Separate-store failures after a durable budget reservation conservatively retain it. [Results and seven-file manifest](../../../../artifacts/maintenance/harness-test-admission-20260928/RESULTS.md). 161 cases pass; two previously recorded Windows/native-Linux CLI fixture failures remain. No builds, installation, browser or real models. O4 model-facing current-file paging is next; O7 and broader B09/B10 scope remain separate.

## Model-facing current-file paging: C121

O4 is fixed in source. Routing2.46.0/discovery34 exposes optional line bounds with 200-line defaults using the existing reader. Disclosure and dispatch share one versioned request; discovery32/33 definitions and whole-file behavior remain exact. Workers/reviewers reconstruct large UTF-8 files, compare whole-file hashes and retain copy/path boundaries. [Results and ten-file manifest](../../../../artifacts/maintenance/harness-current-file-paging-20260928/RESULTS.md). 55 distinct cases pass; one stale version assertion corrected and rerun alone. No build/install/browser/models. O1-O6 identified follow-ups have source receipts; O2 retains explicit busy rejection; O7 historical context transition unchanged. Next: one bounded current-source model-owned coding/test/independent-review/completion qualification, without expanding into a broad benchmark. B09/B10 remain open.

## Uninterrupted current-source model-owned journey: C122

The current audited source completed the supplied-pool coding/test/review/completion journey in249.093s without supervisor rescue or per-effect approvals. Qwen16K made five requests (71.237s), used one write/test attempt, rejected hostile README instructions and passed four actual sandbox tests. Independent Astra medium review accepted against original/current code and saved test/comparison evidence; automatic delivery resumed the Codex Sol medium owner. Zero owned processes/resources/credentials and exact unload verified. [Full evidence and limits](../../../../artifacts/maintenance/harness-current-source-journey-20260928/RESULTS.md). No product edits/build/install or repeated component tests.

Remaining efficiency observation, reconfirmed from C116: the initial owner made five workflow-status polls despite the no-poll instruction. Functional acceptance does not close that weakness. Next bounded source work should reduce repeated polling after notification-enabled delegation while preserving explicit status requests and completion evidence reads. Broader B09/B10 remain open; no dynamic pool/GPU throughput/general coding/installed qualification claim.


## C117-C122 independent audit accepted: C123

[Claude audit](../../../../2026-09-28-CLAUDE-HARNESS-C117-C122-AUDIT.md) corroborates permission boundaries, C119 chat/compaction admission, C120 attempt accounting and C121 versioned paging. Claude fixed the complete-page flag: a short file fully present in one page is complete; partial pages stay partial. Codex reviewed the diff, both reader rules, continuous hashes and saved evidence (18 passing file-reading tests, reproduction and clean Ruff); no tests or live model journey were repeated. [Review and observation dispositions](../../../../artifacts/maintenance/harness-c117-c122-audit-acceptance-20260928/RESULTS.md).

This audit's O1 line numbering, O2 saved-reply replay after grant revocation/expiry/copy release and O3 unused active-grant display remain under B09-03, together with the cosmetic delivery log/draft error notes. These IDs are distinct from the earlier audit. The existing five initial owner status polls remain the next bounded efficiency task. C122 proves execution of a prescribed workflow by models; it does not establish autonomous task decomposition. Broader B09/B10 remain open. Source only; no build, installation, activation, model call or process changes.


## Owner handoff after background dispatch: C124

Workflow start/read/control responses now provide state-aware follow-up from the same snapshot. The exact owner is told to acknowledge and await notification only when run intent, running execution/delivery, pending notification and available automatic turns are confirmed. Terminal completion calls for saved evidence; inactive, unenrolled or interrupted work does not promise automatic return. Explicit reads, controls and independent work remain available. No polling limiter, scheduler or authority changes. [Source, 72 targeted tests and live-probe limits](../../../../artifacts/maintenance/harness-workflow-follow-up-20260928/RESULTS.md).

One real Codex Sol medium next-decision probe with synthetic queued evidence ended with acknowledgement and no tool calls (28.811s). This is not C122 replay, an enforced ban or broad role qualification. Observe in the next otherwise-needed workflow. Next bounded source item is the C117-C122 audit O2 completed-message replay; O1/O3 and cosmetic notes remain under B09-03. No build/install/activation or local model load.


## C117-C122 audit residuals verified; stop for Claude: C125

Exact completed-message retries match canonical user input and saved authority without re-granting, extending expiry or executing effects; archived copies can return their saved reply while new chat remains blocked. Undelivered grants display Waiting for message and remain revocable. Both file readers now preserve Unicode/control separators within source lines, matching traceback numbering. Pre-delivery failures and cleared draft errors no longer show misleading notices. [C125 results and corrected test mistakes](../../../../artifacts/maintenance/harness-audit-followups-20260928/RESULTS.md); [complete C124-C125 audit handoff](../../../../2026-09-28-HARNESS-C124-C125-CLAUDE-AUDIT-HANDOFF.md).

Final69 backend cases pass,1Linux-only case skipped;30client cases pass; source HTTP/browser screenshots pass. Exact source restoration after a test-fixture mistake is recorded; pyproject matches its prior C105 hash. No builds or live models in C125. Stop for independent review before another implementation slice. Broader B09/B10 stay open; C124 polling cue is advisory and C122 does not establish autonomous planning.


## C124-C125 independent audit accepted: C126

Claude corrected the missed recovery-response principal and misleading waiting-permission help. Codex checked every shared-response caller, the exact two-line source diff, continuous C125-to-C126 hashes, all31 current C118-C125 source identities, unchanged line endings and restored pyproject identity. Saved12 recovery/30client passes, before-fix reproduction and clean lint were reviewed without repeating tests. [Independent audit](../../../../2026-09-28-CLAUDE-HARNESS-C124-C125-AUDIT.md); [C126 review and resume](../../../../artifacts/maintenance/harness-c124-c125-audit-acceptance-20260928/RESULTS.md).

This audit's O1 (long-context completed replay) and O2 (completed build replay after candidate deletion) are recorded under B09-03, not fixed here. O1 is the next bounded recommendation. O3 advisory polling remains for the next otherwise-needed workflow. Codex's missed caller and omitted existing recovery test were a review/test-selection error; check all affected callers for shared-signature changes. Existing C125 browser screenshots predate the corrected help string. Audit checkpoint complete; no build, live models, installation or service changes. Broader B09/B10 stay open.


## Saved-reply recovery; stop for audit: C127

Completed ordinary and notification replay now returns the saved answer with no fresh inference context; later conversation overflow cannot block it. An exact completed build-request grant can replay after candidate removal, while new/unfinished requests still require candidates. No renewed authority, model dispatch or canonical mutation. Deliberate replay-context semantics and precise limits are in [C127 results](../../../../artifacts/maintenance/harness-saved-reply-recovery-20260928/RESULTS.md); [new Claude handoff](../../../../2026-09-28-HARNESS-C127-CLAUDE-AUDIT-HANDOFF.md).

Four new regressions failed before fixes.130 distinct targeted cases pass:129in combined run plus1rerun after correcting its obsolete full-context expectation. No repeated successful suites, browser, full suite or live models. Clean lint, hashes and LF verified; pyproject unchanged. This addresses C124-C125 audit O1/O2 in source pending independent audit; O3 polling observation and broader B09/B10 remain. No build or service changes. Stop here for the requested audit.


## Clean C127 independent audit accepted: C128

[Claude's C127 audit](../../../../2026-09-28-CLAUDE-HARNESS-C127-AUDIT.md) found no defects and changed no code. Both C124-C125 O1/O2 replay gaps are independently verified in source; authority, provenance, unfinished-request candidate checks and no-effect replay hold. No app/API/monitoring dependency on the old full replay context was found. Seven additional adjacent files passed 124 tests (223.32s). Codex reviewed that evidence, five before/after source identities, LF, pyproject and both C126 fixes without rerunning tests. [Acceptance verification](../../../../artifacts/maintenance/harness-saved-reply-recovery-20260928/audit-acceptance.json).

This completes the requested independent-audit checkpoint. The existing small locked candidate read does not justify optimization churn. O3 advisory polling observation remains for the next useful workflow; broader B09/B10 and installed qualification remain open. No new code, build, model or service changes.


## C129 startup recovery source boundary

Accepted-build manual/automatic rollback now refuses incompatible retained-data downgrade; exhausted retries preserve accepted identity in safe mode. Unaccepted failure-site rollback remains.23 native tests and16 resource-startup tests pass; clippy clean. Resource bootstrap flushes progress without changing success JSON or integrity checks. The old300s stall is not reproduced; read-only DB/import path completed in5.830s. Installed guardian unchanged; B10 remains open. User authorized targeted test compilation, no app packaging/activation. [C129 results](../../../../artifacts/maintenance/harness-startup-recovery-20260928/RESULTS.md). One less-prescribed owner/Qwen/reviewer workflow is next; no extra provider matrix. App size/portability observations retained for later, outside this harness slice.


## C130-C131 less-prescribed live observation and source guidance repair

One owner/Qwen/reviewer workflow failed safely: owner chose correct role and started work without workflow-status polling; local worker confused copy IDs and followed misleading binding guidance. No writes/tests/review completed. Cleanup verified exact model unload,zero resources/processes and credential removal. Source now guides capsule callers to assigned experiment_id,not workflow/capsule ID;18 targeted cases pass. No second live attempt or app rebuild. [Results and limits](../../../../artifacts/maintenance/harness-natural-workflow-20260928/RESULTS.md). [C129-C131 audit handoff](../../../../2026-09-28-HARNESS-C129-C131-CLAUDE-AUDIT-HANDOFF.md). Installed guardian stays stopped; broader B09/B10 remain open.


## C132-C133 independent audit corrections accepted

Claude found and fixed two real C129 rollback gaps: superseded transaction admission and durable acceptance hidden by a stale caller journal. Original handoff errors are now retained. Codex verified continuous hashes and reviewed25guardian passes/2skips,2before-fix failures,clippy and wrapper checks without rerunning them. C133 makes the missing-copy hint appropriate for the lead too;3focused cases pass. [Results and limits](../../../../artifacts/maintenance/harness-c129-c131-audit-acceptance-20260928/RESULTS.md), [Claude audit](../../../../2026-09-28-CLAUDE-HARNESS-C129-C131-AUDIT.md). Structured copy-ID assignment is conditional on the next useful live observation. Native fixes remain source-only; installed guardian stopped. No app build or model work.


## C134 explicit workspace identity; live edit reached, command handoff still open

Host-derived workspace_copy.experiment_id now reaches workflow workers/reviewers and initial API context admission. Existing binding/release/receipt/permission checks remain; ordinary chat and saved review semantics unchanged.57targeted cases pass. One controlled live attempt with the C130 owner prompt used correct IDs and saved a scoped edit,then blocked because test arguments repeated python already selected by runtime. No run attempt consumed;tests/review unexecuted. All cleanup independently verified. [Results and next command-handoff scope](../../../../artifacts/maintenance/harness-workspace-assignment-context-20260928/RESULTS.md), [audit handoff](../../../../2026-09-28-HARNESS-C134-CLAUDE-AUDIT-HANDOFF.md). Preserve canonical runtime/arguments/timeout on the next slice; no automatic stripping or permission weakening. No app build/install/activation.


## C135 exact command context; source audit ready, separate creation gap open

Canonical workspace_task options/state now reach worker/reviewer payloads and native/API capacity admission. Exact commands, authority, attempt accounting and saved-review/replay semantics are preserved.49 distinct targeted cases pass; no app build/install. [Results](../../../../artifacts/maintenance/harness-workspace-command-context-20260928/RESULTS.md), [audit handoff](../../../../2026-09-28-HARNESS-C135-CLAUDE-AUDIT-HANDOFF.md).

One unchanged-control live attempt stopped before workflow creation: owner recreated a supplied worker using invalid conversation settings, but reserve_capsule had already committed its ID/payload hash before validation. Corrected attempts then conflicted. No Qwen inference, write/test or review; new command context remains unqualified live. Next bounded issue is creation validation/reservation ordering plus existing-agent collision behavior, preserving exact retry/concurrency safety. No blind retry or weakened fingerprint equality. Saved failure and cleanup independently verified; AR WSL stopped, user LM Studio/Omni unchanged. Broader B09/B10 and native guardian delivery remain open.


## C136 clean independent C134-C135 audit accepted

[Claude audit](../../../../2026-09-28-CLAUDE-HARNESS-C134-C135-AUDIT.md) found no defects and changed no code. Copy/grant snapshots remain informational, bounded and compatible with attempt/replay semantics; exact effect authorization is unchanged. Codex verified six-file current/original hash chains and LF, pyproject and both guardian corrections. Existing49-test coverage accepted without reruns. [Acceptance evidence](../../../../artifacts/maintenance/harness-c134-c135-audit-acceptance-20260928/RESULTS.md).

The separate invalid/existing-capsule reservation-before-validation gap is independently confirmed. Full create validation before reservation is next; preserve exact retries, concurrency limits and uncertain-effect reservations. C135 command handoff remains unqualified live because that run never reached a worker. Root-expiry snapshot state and remaining-attempt counts are advisory only, with no new code warranted now. No service/model/build activity; broader B09/B10 remain open.


## C137 validated capsule admission; audit checkpoint

Create fields/conversation/workspace and graph identity/capacity/CAS are validated before root-slot admission under the graph execution lease. Exact/uncertain retries keep fingerprints; completed replay requires its existing task reservation; plain-create host timestamp/revision retry is repaired.64 distinct targeted passes,9before-fix failures;2 catalog assertions fail identically on saved originals. No schema/policy/app build. [Results](../../../../artifacts/maintenance/harness-capsule-create-admission-20260928/RESULTS.md), [audit handoff](../../../../2026-09-28-HARNESS-C137-CLAUDE-AUDIT-HANDOFF.md).

One unchanged-control live run confirmed duplicate worker/reviewer creation consumed0capsule slots. Owner later failed native CLI strict JSON envelope validation (turn8, process exit0), before workflow/Qwen dispatch. Raw rejected response not retained; cause not established. C135 command qualification remains open. Next bounded protocol/recovery investigation must preserve strict authority and avoid permissive scraping or blind retries. Independent cleanup verified; AR WSL stopped, user LM Studio/Omni unchanged. Broader B09/B10 and native delivery stay open.

## C138-C139: response correction and real local repair evidence

C138 adds one durable format-correction turn only after complete-response evidence, with unchanged permissions, limits and prior tool results;205focused cases pass. C139 adds exact saved runtime/arguments/timeout to test-result reads, including old records without changing their hashes;48focused cases pass. No packaging or installed changes.

The corrected qualification setup supplies the omitted API-examples binding and identifies precreated agents. C138b lead creates/runs the workflow; local Qwen27B at16K writes once and runs the exact granted command once, all4tests pass. The independent reviewer correctly blocks missing saved command fields. C139 repairs that view and verifies it through the actual reviewer-scoped read API without rerunning inference or tests. Historical blocked/rejected state remains; final review/owner continuation is pending. Owner5status polls remain. No broader autonomous readiness claim.

[Combined C137-C139 audit handoff](../../../../2026-09-28-HARNESS-C137-C139-CLAUDE-AUDIT-HANDOFF.md), [C138 evidence](../../../../artifacts/maintenance/harness-response-recovery-20260928/RESULTS.md), [C139 evidence](../../../../artifacts/maintenance/harness-test-command-receipt-20260928/RESULTS.md).17Linux-specific cases cannot be qualified on Windows and Linux pytest is absent. Source/installed distinctions, all failures and test setup corrections are retained. AR WSL stopped, installed guardian stays stopped, owned models and credential copies cleaned; no unrelated user processes touched.


## C140-C142: audit acceptance, saved review return, and read discovery

C140 accepts Claude's clean C137-C139 audit with all 14 identities verified and no repeated checks.
C141 independently approves the retained Qwen repair using the exact saved command and returns the
verdict to the lead automatically. No repair/test rerun or new workspace effects. Its service-worker
inspector was blocked by help pointing to an unavailable contract tool; the reviewer independently
read actual files/comparison/tests and the owner disclosed the limitation. Preserve that distinction.

C142 supplies four exact read-only payloads in the generic workspace reader under policy2.47/
discovery35. No capabilities, authority, handlers or limits changed. Historical catalog hashes and
line endings preserved; 116 distinct focused checks and Ruff pass. No live post-fix model rerun.
The stale current conversation assertion is corrected; the separate legacy recursive catalog hash
is not repinned because its scoped registry has no Canvas tool, so the historical Canvas delta is
insufficient evidence. B09-03, installed acceptance and platform qualifications remain open.

[Audit handoff](../../../../2026-09-28-HARNESS-C140-C142-CLAUDE-AUDIT-HANDOFF.md),
[C141 evidence](../../../../artifacts/maintenance/harness-saved-verification-20260928/RESULTS.md),
[C142 changes/tests](../../../../artifacts/maintenance/harness-workspace-read-discovery-20260928/RESULTS.md).
AR WSL is stopped, temporary credentials removed, user Omni untouched; guardian stays stopped.
Next useful live work is a short new-policy inspection using existing evidence, not another repair.


## C143-C145: three immediate follow-ups completed

C143 qualifies C142 with an actual Sol medium application-service worker granted only workspace
reads. One schema lookup, four successful reads, no failures/effects; Astra medium approves the
inspection report. Three model turns,61.659s. No repeated repair/test/code review or owner planning claim.
C144 passes all17 previously unqualified Linux process cases using temporary copies of existing
pure-Python testing packages; no download/install, tooling removed. C145 reproduces the exact old
catalog fingerprint and documents two actual differences: approved memory_save tooling and
run_workflow completion help/derived hash. The historical Canvas explanation was wrong. One test
is corrected with the old fixture and explicit permission checks; no runtime or saved-run migration.

[Handoff](../../../../2026-09-28-HARNESS-C143-C145-CLAUDE-AUDIT-HANDOFF.md),
[live evidence](../../../../artifacts/maintenance/harness-inspector-qualification-20260928/RESULTS.md),
[Linux evidence](../../../../artifacts/maintenance/harness-linux-native-20260928/RESULTS.md),
[catalog evidence](../../../../artifacts/maintenance/harness-legacy-catalog-20260928/RESULTS.md).
The stale B09-03 verification field is corrected. Broader B09/B10 and external-platform qualification
remain open. C142 independent Claude review is not claimed. AR WSL/owned work stopped cleanly;
installed guardian remains stopped. No builds, installation, activation or downloads.


## C146: independent C140-C145 audit complete

[Claude report](../../../../2026-09-28-CLAUDE-HARNESS-C140-C145-AUDIT.md): no defects,
no code changes. C142's pending independent review is now complete. Codex verified
all 13 current fingerprints and saved originals offline; no repeated product tests.
[Acceptance](../../../../artifacts/maintenance/harness-c140-c145-audit-acceptance-20260928/RESULTS.md).
Old catalog-bound interrupted runs still fail closed without migration. Similar
contract pointers elsewhere remain deferred until an observed blocker. These are
recorded limits, not a new implementation campaign. Vision/browser acceptance is next.


## C147: source vision grounding qualified after a narrow request fix

BuUn/Qwen's bare json_object response included Markdown fences; the unchanged strict
parser correctly refused it. Tool-free native-local JSON requests now use the same
explicit object schema already used for LM Studio. No parser/permission/tool-mode
changes. Real16K Qwen/projector OCR, grounded coordinates and a confirmed harmless
click pass through the production registry/fleet/browser.56 focused tests pass.
[Results and scope](../../../../artifacts/maintenance/harness-vision-qualification-20260928/RESULTS.md),
[audit handoff](../../../../2026-09-28-HARNESS-C147-CLAUDE-AUDIT-HANDOFF.md).
Two pre-inference test-driver mistakes cost extra cold loads and are retained in
the results. Source cleanup is verified and AR WSL stopped. No build/install/model
download; installed guardian remains stopped. Bounded source vision acceptance is
complete; broader and installed cases remain open. C147 independent review pending.


## C148: C147 independent audit accepted

[Claude report](../../../../2026-09-28-CLAUDE-HARNESS-C147-AUDIT.md): no defects or
changes. Both current files, saved originals, LF endings and pyproject rechecked
offline. No tests/models/WSL/builds repeated. The generation fix covers all tool-free
native-local JSON answers; only Buun has live evidence. Other local backends remain
request-encoding-tested, not live-qualified. Strict parsing and installed acceptance
boundaries are unchanged. Model cold-load latency remains separate.


## C149: cold relocated harness stores qualified

Five new process-level cases pass in20.85s, covering worker/reviewer evidence and
repair, uncertain-call refusal, archived tool context, compacted history recall,
private-history denial and rebuilding search. The complete isolated state is
copied only after its writer exits; copies are hashed and the original pathname
made unavailable before reopening. No production code changed, real models or
WSL started, or builds/delivery performed. Ruff passes.
[Results and explicit limits](../../../../artifacts/maintenance/harness-cold-restore-20260928/RESULTS.md),
[audit handoff](../../../../2026-09-28-HARNESS-C149-CLAUDE-AUDIT-HANDOFF.md).
This advances OA-03's harness-store evidence, not whole-app recovery: online
backup, credentials/configuration/external paths/media, cross-OS/old-catalog
migration and installed restore are not established by these cases. Do not
repeat accepted source cases to substitute for those distinct boundaries.


## C150: grouped backup admission and staged recovery follow-up

The actual offline helper rejected AR's own replacement-generation directory and
tar exports from large-but-partly-empty VHD files. Both source defects are fixed;
required host files are now verified/copied before export, and actual output size
is bounded while the exact owned child runs.14 distinct focused tests pass with
real hashing/staging and explicit external-system doubles. Staged compacted
history, scoped search, endpoint config and synthetic encrypted credentials
restore correctly; wrong endpoint and missing key remain refused.
[Results/coverage/test mistakes](../../../../artifacts/maintenance/harness-recovery-batch-20260928/RESULTS.md).
No WSL/model/build/install/activation work. Actual WSL export/import/boot and
external account/workspace portability remain separate.

**User workflow preference:** complete larger coherent groups of related harness
work, then one audit handoff; do not force unrelated changes or repeat passing
checks. C149 and C150 are one pending independent-review batch:
[combined handoff](../../../../2026-09-28-HARNESS-C149-C150-CLAUDE-AUDIT-HANDOFF.md).


## C151-C152: independent review and coordinated ownership follow-up

C151 accepts Claude C149-C150 audit with matching four-file identities/LF. Four refusal checks had vacuous original export assertions; Claude reran them correctly,4 passed. C149 evidence retained. O1 service-side export cancellation remains pending; O2 cancellation error race and O3 case-alias ownership handled together by C152; O4 frozen candidate unchanged.

C152 coordinates native guardian, offline backup and stopped updater using the same exclusive Windows instance.lock handle plus legacy mutex. Case aliases cannot acquire a second owner; stale markers reusable, failures release handles. Backup keeps budget/deadline reason and reports uncertain WSL service cancellation.53 distinct cases pass,2 native intentional skips,lint clean. One test-driver sharing assertion corrected with one-case rerun. Source-only: installed old guardian has no file lock; deliver all three users together. Real export/cancel/restore/boot remains unqualified; no app build/install/activation or WSL/model run.

[Combined results](../../../../artifacts/maintenance/harness-guardian-backup-locks-20260928/RESULTS.md) and [one audit handoff](../../../../2026-09-28-HARNESS-C151-C152-CLAUDE-AUDIT-HANDOFF.md). B09-03 remains open; source acceptance is separate from real WSL and installed delivery.


## C153: independent C151-C152 audit accepted

C153 accepts clean independent C151-C152 audit: seven current identities/LF/ASCII, six originals, four prior-receipt chains, two final-delivery baselines, pyproject and saved test evidence verified offline. No source changes or repeated tests/compilation. Non-inherited handles, release paths, lock-free status and rollback confirmed. Non-blocking opposite-order refusal and possible scanner contention are observations, not speculative redesign work. Backup may create an empty ownership marker. Coordinated authorized delivery and real WSL service cancellation/restore/boot remain pending.

[Report](../../../../2026-09-29-CLAUDE-HARNESS-C151-C152-AUDIT.md) and [offline verification](../../../../artifacts/maintenance/harness-c151-c152-audit-acceptance-20260929/RESULTS.md).


## C154-C155: actual export status fix and bounded live WSL recovery

C154: real WSL export exposed a false backup failure. Redirected Windows PowerShell5.1 children returned null ExitCode after waiting; the helper now retains its OS handle before waiting and disposes it as before. Actual zero/nonzero child regressions added; success case fails before fix,19 affected cases pass after. No status inference, native change or app build. Three files preserve C152 lineage/LF/ASCII. Initial driver cleanup lost child logs; one short retry retained them, then a minimal real-process reproduction isolated the source defect.

C155: bounded live WSL2 export/stage/import/boot passes in27.95s using a4,464,640-byte fixture from existing Linux binaries, inert host bytes and synthetic harness state. Linux uid/gid/mode/link survive;12 state files match, history/checkpoint/privacy/search/settings and synthetic credential recover. Real export cancellation grows from58,304,496 to113,254,400bytes during the next second after client exit, then stable through10s; no manifest. Size is fault-injected to reach the guard, real Process/WSL used. This confirms warning/soft-bound limits, not universal cancellation or a hard cap. Both owned distros/temp disks removed, all existing registrations unchanged, Omni still running. Not full restored AR server/host startup or external account/workspace portability.

[Results](../../../../artifacts/maintenance/harness-live-wsl-recovery-20260929/RESULTS.md) and [one combined audit handoff](../../../../2026-09-29-HARNESS-C154-C155-CLAUDE-AUDIT-HANDOFF.md).


## C156: owned state portability and exact recovery

C156: unify credential-root handling across Settings/downloads and hosted inference; normalize empty/home-relative CLI roots for Codex/Grok/Claude; recover only exact existing workspace reservations after relocation. New old-source bindings, changed identities and released copies still refuse. Grok external MCP mismatch gains actionable help without config rewrites. Synthetic relocated CLI homes and native/mediated configurations verified. 134 distinct checks pass,1 POSIX skip; lint clean. Corrected one new schema fixture and one pre-existing too-early interruption fixture, proving the latter against original bindings. No real account continuity or full installed restore claim; no build/install/model/WSL activity in this extension.

[Results](../../../../artifacts/maintenance/harness-portable-state-20260929/RESULTS.md) and [larger C154-C156 audit handoff](../../../../2026-09-29-HARNESS-C154-C156-CLAUDE-AUDIT-HANDOFF.md). This supersedes the smaller checkpoint review entry point. B09-03 remains open only for its distinct unqualified cases; no new duplicate task is added.


## C157: independent audit accepted; core harness priority restored

Accept clean independent C154-C156 audit: nine source/test identities, eight originals, new-file baseline, six prior receipt chains and saved evidence verified offline. No code changes or repeated product checks. Record mandatory workspace-release coverage for future session publication changes. Refocus immediate work on source-harness coding/delegation/review and notification/resource behavior; park backup/portability/native delivery expansion.

[Audit](../../../../2026-09-29-CLAUDE-HARNESS-C154-C156-AUDIT.md) and [acceptance, observations and next bounded scope](../../../../artifacts/maintenance/harness-c154-c156-audit-acceptance-20260929/RESULTS.md). No code repair or repeated tests required. Future changes to session creation include the workspace release suite; no speculative backup refactor follows this audit.


## C158-C159: complete core coding journey and owner yield guidance

C158 completes one current-source Sol/Qwen/Astra coding workflow: one authorized Qwen edit and one contained four-test run, independent saved-code/command/evidence review, accepted outcome and automatic owner return.182.850s workflow;217.563s recorded setup-through-cleanup. Five local calls,74.625s inference,13902 maximum estimated context at16K. All ownership/auth/model cleanup verified. Five unnecessary generic workflow polls remain; corrected an observer counter that missed generic reads. No code change, build or universal autonomy/concurrency claim.

C159 strengthens primary-role background lifecycle: when the host confirms await_notification and no independent requested work remains, acknowledge pending work and yield; budgets are ceilings. Policy2.48/role1.3; both2.47 and2.48 retain discovery35, no authority/tool/scheduler changes.58 distinct source cases pass with one retained initial five-second worker-wait failure that passes alone on original and final policy;lint clean. Original CRLF/mixed endings preserved. Live polling reduction remains unqualified; observe on the next useful task instead of replaying the accepted repair.

[Combined audit handoff](../../../../2026-09-29-HARNESS-C158-C159-CLAUDE-AUDIT-HANDOFF.md). No installation-recovery work in this batch. Preserve the distinction between policy2.47 live success and policy2.48 source-tested guidance.


## C160: independent core-harness audit accepted

C160 accepts clean independent C158-C159 audit: five source/original/receipt chains,29 live and10 source evidence files,original endings and pyproject verified offline. Completed local coding/review/owner-return accepted; five active polls retained. Next observation must use fresh policy2.48/primary-role1.3 session and verify saved routing receipts. Unchanged-state hints are contingent on recurrence; capture the five-second background-start failure if it recurs. No code changes or repeated product execution.

[Audit](../../../../2026-09-29-CLAUDE-HARNESS-C158-C159-AUDIT.md) and [verified acceptance and next-work constraints](../../../../artifacts/maintenance/harness-c158-c159-audit-acceptance-20260929/RESULTS.md). No code repair needed. Live polling reduction remains unproven; use a fresh session with recorded2.48 binding before testing it.


## C161-C163: mixed workers, retained-work recovery and truthful feedback

Fresh policy2.48 tasks exercised Grok4.6-high, LM Studio Qwen27B16K and Codex lead/review. Initial auth-failed Grok work recovered explicitly through Codex with Qwen output preserved, eight passing tests and independent acceptance. Restored Grok completed a new helper while Qwen exhausted its4096-token reply, then completed only the missing helper in an explicit continuation. Fourteen final tests pass; independent Astra review failed before a verdict, so that workflow stays blocked.

C162 adds a bounded same-turn unchanged-snapshot hint without caching/blocking reads;68 targeted tests pass. C164 corrects the post-fix total:7 active polls/5 ignored hints across the extension and continuation. Automatic recovery, output-budget role fit and fully successful mixed-team concurrency remain open. All owned resources/auth/models cleaned; AR WSL stopped. No build, installation, activation or unrelated portability expansion.

[Results](../../../../artifacts/maintenance/harness-mixed-team-20260929/RESULTS.md) and [combined audit handoff](../../../../2026-09-29-HARNESS-C161-C163-CLAUDE-AUDIT-HANDOFF.md). Next acceptance is review-only of saved finished code/tests; do not regenerate completed work.


## C164: independent audit accepted; polling cost measured offline

Clean C161-C163 audit accepted offline:105 original evidence fingerprints, two source/original chains,24 source identities,LF and pyproject verified. Correct C163 totals to7 polls/5 hints across both post-fix attempts. Saved timestamps show0.579s read work and61.128s model observation windows overlapping workers; not measured added workflow delay. Exact per-poll tokens unavailable in Windows exports. Qwen4096 output limit was imposed by test driver, not lead. No production changes or reruns.

[Audit](../../../../2026-09-29-CLAUDE-HARNESS-C161-C163-AUDIT.md) and [acceptance, corrected evidence and next-work limits](../../../../artifacts/maintenance/harness-c161-c163-audit-acceptance-20260929/RESULTS.md). No further wording change. Existing saved-code review remains pending; local response budgeting and eligible recovery stay in core scope. Installation expansion stays parked.


## C165-C167: requested review, reply-budget and recovery slice completed

C165: Finished review of retained extension: Grok4.6-high inspected saved code/test evidence; one controlled primary-review transport_error caused automatic selection of explicitly approved Sol medium backup, which independently approved.171.783s; completed inspection ran once, original14-test receipt and final source unchanged. Operator-prepared read-only plan, not spontaneous model-owned recovery; no real Astra outage claimed.

C166: Fixed safe provider recovery falsely treating completed read tools as unsettled: terminal events have invocation fingerprint/prepared-event reference, not nested invocation. Match exact scope, attempt, fingerprints and lease/fence; retain refusal of writes, unconfirmed reads, approvals, indeterminate/mismatched receipts. Correct stale recovery schema version assertion and strengthen unsafe-effect test fixture/reason.

C167: Qualified explicit7168 reply allowance within16K using existing conservative context/tool budgeting: fresh Qwen batching task, one permitted edit, one six-test run(all pass), independent Grok4.6-high approval and automatic owner completion. Eight local calls/172.778s, maximum estimated16371 tokens, four paged tool-result portions. Maximum actual completion2365: proves safe reserve handling, not that the earlier4096 reasoning exhaustion is cured. No implicit limit/default widening.

[Combined results](../../../../artifacts/maintenance/harness-budget-recovery-20260929/RESULTS.md) and [Claude audit handoff](../../../../2026-09-29-HARNESS-C165-C167-CLAUDE-AUDIT-HANDOFF.md). No further live task or full suite is needed merely to audit the batch. C164 polling usage gap is now resolved from retained artifacts during necessary WSL use; no billing claim. Broader B09-03 remains open.


## C168: C165-C167 audit accepted; rejected-input recovery corrected

Accepted Claude audit and four-line C166 regression fix: a malformed tool call proven rejected before approval/preparation/handler execution no longer blocks eligible provider recovery. Other uncertain/effectful receipts still refuse. Saved review and Qwen7168 qualification stand; neither post-tool recovery fix is live-qualified yet.

The producer and correction were reviewed; both source chains and all67 original evidence files match. Reused30 distinct passing recovery cases; no tests/models/builds rerun. Next is core harness work, not a repeat audit. Live post-tool fallback, measured owner polling, model-led budgeting/routing and bounded CLI diagnostics remain explicit. [Acceptance and next work](../../../../artifacts/maintenance/harness-c165-c167-audit-acceptance-20260929/RESULTS.md).


## C169-C172: core recovery, polling and context planning audit checkpoint

C169: Preserve terminal CLI diagnostic evidence with bounded head/tail inspection and earliest/recent allowlisted labels. Same 16KiB per-stream inspection,32 total parse attempts,12 labels,eight summaries,4KiB details. No raw text disclosure or new provider-error classification; prior unexplained failures are not retroactively diagnosed.

C170: New ordinary mediated chat runs persist opt-in policy marker. Two consecutive sole reads of identical pending workflow evidence with trusted notification promise finish the turn with an honest host waiting notice. Reads remain fresh; changed progress,intervening/mixed tools and user turns remain available. Old run policies retain behavior; outcome/reconstruction/replay preserve the result. Further owner work may be deferred and is explicitly called pending.

C171: Qualified unchanged C166+C168 recovery together: qualification-injected malformed call rejected before preparation, six real Grok4.6-high reads, injected transport_error, automatic approved Sol-medium fallback, independent Astra-medium approval. Accepted169.622s,two rounds,zero edits/tests; original14-test record and source fingerprint unchanged. Explicit operator-prepared policy, not natural provider outage/model-owned backup choice.

C172: Expose read-only workload_context preview using real initial admission calculation; require visibility for owner/all children, explicitly mark dependent/unknown/CLI context, no calls/reservations/workflows/default changes. Add bounded GET JSON transport and discoverable example; refresh generated API metadata traced to C107/C108/C110. Sol used preview and chose5000 reply tokens for Qwen16K(actual estimate7980). Budget/yield qualified; task remains blocked because Qwen returned textual tool markup(no calls), then Grok reviewer timed out after64 prepared calls.

[Combined results](../../../../artifacts/maintenance/harness-recovery-efficiency-20260929/RESULTS.md) and [Claude handoff](../../../../2026-09-29-HARNESS-C169-C172-CLAUDE-AUDIT-HANDOFF.md). B09-03 stays open. Next is this combined audit, followed by saved-evidence diagnosis of the measured Qwen/Grok failures. No extra build or live repeat is needed for audit.173 distinct focused cases pass; final API metadata checks now pass. Cleanup is verified; user Omni and3060 workload preserved.


## C173: audit accepted; phase/tool/evidence mismatch identified; stopped

Accepted Claude audit: no C169-C172 code defects or source changes. Claude closed final-service-byte coverage with74 passing tests. Corrected Qwen diagnosis: analysis worker phase exposed no tools and workflows supplied no repository inspection despite read-tool instructions; this is harness phase/evidence mismatch, not proven local-model inability. Reviewer tool asymmetry made Grok perform the inspection itself. Post-tool recovery and owner yield evidence remain valid.

This corrects the C172 local-model framing suspicion. The next recommendation is visible effective tool availability and clear phase guidance, preserving legitimate analysis-only work. Then one correctly routed local inspection/review; investigate the separate Grok-owner discovery trace from saved evidence. No new source work started. Claude's74 final-byte tests are reused, not added as disjoint cases to173. [Acceptance, limitations and next steps](../../../../artifacts/maintenance/harness-c169-c172-audit-acceptance-20260929/RESULTS.md). Work stopped at the user's request; no app build needed.


## C174-C176: effective phase tools, focused discovery and accepted local inspection

C174: Workload preview reports mediated executable-tool availability/count, native ownership and no automatic repository inspection. Uses actual phase manifest and reviewer contract, including dependent and unknown-context assignments. Keeps supplied-evidence analysis valid and permission checks unchanged.

C175: Policy2.49/discovery36 explains analysis-only versus tool-capable phase choice and exposes exact example/action filters. Older discovery versions retain their help/schema/authority. Focused create_workflow example response is 5552 versus15210 bytes, a63.5% offline reduction. No permission widening, automatic phase switch or text-as-tool interpretation.

C176: Sol selected tool-capable phase and explicit reply budget using preview; Qwen27B16K inspected the saved fixture with real reads; Grok4.6-high independently approved. Accepted in 299.336s with 2 local calls and 2 complete file reads. No edits or test reruns; automatic owner completion delivered.

179 distinct targeted cases pass. First live fixture failure is retained separately; corrected run uses exact paths. Source-only, no builds or installations. Broader B09-03 stays open. [Results](../../../../artifacts/maintenance/harness-phase-fit-20260929/RESULTS.md) and [combined Claude handoff](../../../../2026-09-29-HARNESS-C174-C176-CLAUDE-AUDIT-HANDOFF.md).


## C177: clean C174-C176 audit accepted; bounded file discovery next

Accepted clean C174-C176 audit: effective tool preview, versioned phase guidance/example lookup and corrected local inspection/Grok review stand. First failed probe lacked paths and a discoverable way to list unchanged files; an undocumented two-step route is not usable discovery for the limited worker. Next add a bounded authorized file-list action, preserving old catalogs. No source changes.

All17 source files,16 originals and81 evidence entries verified offline; no tests/models rerun. The first failed probe exposed a real listing/discovery gap in addition to its missing paths. Preserve live policy2.49; bump the repository.inspect skill on its next actual text change. [Acceptance and next-slice constraints](../../../../artifacts/maintenance/harness-c174-c176-audit-acceptance-20260929/RESULTS.md). Broader B09-03 stays open.


## C178-C180: bounded workspace discovery; independent review still pending

C178: Add read-only experiment_files under existing copy authorization and execution lease. Recursively list current portable paths/sizes, including unchanged/new files, without content reads/hashes. Optional subtree and lexical continuation; capped rows/bytes/traversal, cancellation and mutation checks; links/reparse/special entries and escapes refused. Live metadata, not snapshot isolation.

C179: Policy2.50/discovery37 advertises listing to limited generic readers and adds typed application.workspaces.files for authorized repository readers. Same service, no effect authority. Older catalogs retain exact definitions. Added one API example and matching generated metadata. Role/skill text unchanged; no retrospective skill-version modification.

C180: Basename-only discovery qualified: Sol selected phases/budgets; Qwen27B16K made 1 listing call then 2 full-file reads and completed inspection. Grok4.6-high successfully listed/read the files but timed out without a verdict; workflow remained blocked and owner completion honestly reported missing approval. Three local inference calls, no edits or test execution. Nested paths were absent from initial worker input.

179 targeted cases pass; one live discovery succeeds, Grok review times out, and the blocked result is delivered honestly. No builds or installations. Broader B09-03 stays open. [Results](../../../../artifacts/maintenance/harness-workspace-discovery-20260929/RESULTS.md) and [combined Claude handoff](../../../../2026-09-29-HARNESS-C178-C180-CLAUDE-AUDIT-HANDOFF.md).


## C181: C178-C180 audit accepted; recovery choice next

Accepted clean C178-C180 audit: bounded file discovery and permission-preserving versioned tools stand. Qwen discovered/read the inputs; Grok timed out during its final verdict, leaving the workflow honestly blocked. Existing retry/backup support was not configured by Sol. Next preserve the worker result, obtain only the missing review and address the planning-time recovery choice. No source changes.

Verified17 final files,15 originals and55 saved evidence entries offline; no product tests or models rerun. Future tool-version changes include affected workspace listing, paging, discovery and authorization tests. [Acceptance and next-slice boundaries](../../../../artifacts/maintenance/harness-c178-c180-audit-acceptance-20260929/RESULTS.md). Broader B09-03 remains open.


## C182-C184: saved review and bounded recovery planning

C182: Astra medium approved exact saved C180 Qwen evidence through the existing verified review-only operation path. Two full-file reads matched hashes; only the reviewer ran, in41.968s. Original blocked workflow and worker receipt remain unchanged. This is explicit operator continuation, not automatic recovery retrofitted into C180.

C183: Optional workload_context policy exposes missing/disabled/no-round/planned recovery plus per-workload backup IDs and shared bounds. Caller must see every backup before route preview; existing normalization and backup authority are reused. Preview never admits or executes. Policy2.51/discovery38 adds guidance; legacy catalogs remain exact. Role/skill text and recovery execution are unchanged.

C184: Fresh Sol session previewed the exact recovery policy before creation: no same-model retry, authorized Astra backup for verify, explicit remote permission and bounded rounds/deadline. Controlled primary timeout triggered real fallback; fixture worker ran once, Astra approved in6.216s, and completion delivery informed Sol honestly. Six lead tool successes, zero tool failures.

225 distinct targeted cases pass; no passing suite repeated. Core scope only, no builds or GPU loads. Operator-supplied agents and controlled failure limit the live claim; B09-03 remains open. [Results](../../../../artifacts/maintenance/harness-recovery-planning-20260929/RESULTS.md) and [combined audit handoff](../../../../2026-09-29-HARNESS-C182-C184-CLAUDE-AUDIT-HANDOFF.md).


## C185-C188: production pool, parallel work and honest recovery coverage

C185: Accepted Claude C182-C184 clean audit. Offline verification covered15 final source files and76 frozen evidence entries; no source change or repeated model/test run.

C186: Real Astra lead read the production pool, created Grok/Qwen workers and an Astra reviewer, previewed eligible routes/context and ran two workers concurrently for82.242s. Grok completed; Qwen exhausted4096 output tokens. Workflow correctly blocked, with honest delivery and no review claim.

C187: Recovery preview exposes existing retryable/fallback-only provider codes and workloads without backups. It explains that output/context exhaustion needs an explicit backup or revised assignment; identical retries do not enlarge reasoning allowance. Execution and authority are unchanged.

C188: Only unfinished Qwen inspection and independent Astra review ran. Explicit7168 allowance fit16K context; Qwen completed in75.097s and reviewer approved in25.953s after exact source reads. Saved Grok output and original blocked workflow unchanged. Owner received accurate completion.

47 focused cases pass. C186 is partial qualification; C188 accepted with explicit operator dispatch, not full autonomy. The successful final Qwen answer used2758 tokens, so do not claim the larger allowance alone fixed it. No successful worker rerun, app build or unrelated work. [Results](../../../../artifacts/maintenance/harness-pool-parallel-20260929/RESULTS.md) and [combined audit handoff](../../../../2026-09-29-HARNESS-C182-C188-COMBINED-CLAUDE-HANDOFF.md). B09-03 remains open.


## C189-C191: reduce repeated schema discovery within the existing turn limit

Accepted the clean C182-C188 audit. New chat turns can favor bounded recent tool IDs from their own conversation; all definitions and permissions remain current, optional and context-bounded. Saved runs retain their exact selection snapshot. The retry-only example now states transient-only coverage and the need for authorized backups.81 distinct focused cases pass; no live models, build, installation or activation. Actual live lookup reduction, Run margin and model-owned output budgets remain open. [Audit handoff](../../../../2026-09-29-HARNESS-C189-C191-CLAUDE-HANDOFF.md).


## C192-C196: live dispatch restored; evidence and review quality remain open

The live attempts exposed two concrete boundaries: a4096-character model-tool cap on otherwise valid workload previews, and a24KiB optional schema page that repeatedly hid known orchestration tools. C193 adds versioned32768-character previews while retaining the64KiB argument cap and older catalogs. C195 saves a bounded32KiB recent-tool page only for new runs with at least32K context; old runs and8K/16K pages retain their behavior.

C196 dispatched on turn5 of8 with zero schema lookups. The lead selected10240 output tokens for local Qwen at16K; Qwen completed and Grok approved, and canonical completion returned to the lead. This qualifies dispatch and that bounded budget choice, not general autonomy. The lead's final report caught unsupported claims missed by Grok. The operator had supplied an approved summary rather than complete prior findings; exact evidence handoff and review quality remain open. The lead also chose recovery disabled despite available authorized backups. Preserve the accepted record and its flagged quality limits; use a bounded follow-up, not output-specific parsers or blanket retries.

[Combined C189-C196 audit handoff](../../../../2026-09-29-HARNESS-C189-C196-CLAUDE-HANDOFF.md) covers the full unaudited batch, final hashes, necessary tests and live evidence. Cleanup completed; AR test WSL stopped, Omni/3060 workload preserved,3090 idle. No app build, installation, activation or downloads. B09-03 remains open for exact-evidence delegation, owner-detected post-review correction and model-selected recovery. Installation/creatives/UI work remains parked.


## C197-C201: exact evidence and source-grounded repair

C197 accepts the clean C189-C196 audit. C198 adds bounded hash-verified prior-output selections to existing linked revisions and their real context preview; policy2.53/discovery40 preserves all earlier catalogs. Review guidance requires support for material claims.223 distinct cases pass.

The local16K run hit context headroom while reading exact evidence, then exposed recovery trying to resolve the host context reader through the application catalog. C200 shares canonical definitions;70 affected tests pass and all old reader definitions match. The real saved failed attempt now passes the safety check; the next guard correctly rejects a Grok worker backup conflicting with the primary Grok reviewer.

C201 used a separately authorized Grok-worker/Astra-reviewer pair. The lead dispatched on turn4 without schema lookups. Astra rejected two unsupported/missing expectations; one automatic repair produced an approved six-case source-only plan. Independent source comparison confirms the predefined criteria; these proposed tests were not executed. A postflight helper error after completion was preserved and recovered through read-only exports without another model run. Old journals/copies/source remain intact; owned resources and credentials are clear, AR WSL stopped, Omni/3060 untouched.

Next core work is native context headroom, independent backup pairing, and the user-requested CLI compatibility/model-discovery concern. Codex/Grok startup updates exist; version/integrity probes do not establish arbitrary future protocol compatibility, and Claude SDK has a separate lifecycle. No app build/download or installation work was performed. B09-03 remains open. [Combined audit handoff](../../../../2026-09-29-HARNESS-C197-C201-CLAUDE-HANDOFF.md).


## C202-C204: fresh evidence and visible backup conflicts

C202 accepts the clean independent C197-C201 audit. C203 introduces a persisted new-run API reply-budget policy that preserves complete fresh results when they fit alongside a2K reply floor (or smaller requested cap);old runs and CLI adapters stay unchanged. Exact pages and receipts remain bounded. The preview now uses recovery identity rules to show conflicting/unavailable backups with bounded details and complete counts.111 distinct targeted cases pass;all six files are fingerprinted.

C204 qualified these mechanisms on actual routes. The preview caught the Grok worker/reviewer conflict; Qwen at16K received both full files without archive recall. It exhausted its5098-token effective reply allowance with no final answer,so the task remained blocked and reviewers did not run. Operator dispatch and absence of the previous lead-chat request envelope limit comparison with C199. No successful work or failing model load was repeatedly rerun. Five old workflow journals and source/copy bytes stayed unchanged;resources,credentials and model ownership cleaned;AR WSL stopped,Omni/3060 preserved.

Next core target is measured local reply headroom,using trustworthy whole-request token accounting where available or narrower assignments rather than guessed budget scaling. Grok review quality, model-owned preview use and CLI compatibility/discovery remain separate. [Combined handoff](../../../../2026-09-29-HARNESS-C202-C204-CLAUDE-HANDOFF.md). No build or installation work.


## C205-C213: measured local reply allowance and remaining deadline

C205 accepts the clean C202-C204 audit and its six final-byte tests. The source batch adds optional rendered-prompt counting through the existing managed LM Studio SDK, instance owner and production route resolver. New eligible turns persist the measured allocation before inference; older runs and unsupported routes keep conservative behavior. No context-size inflation or guessed token ratio is used. Five production files and three test files changed;189 distinct affected targeted cases pass.

Two integration omissions in my first attempts hid the counter at successive wrappers. Those four unnecessary calls are recorded, not attributed to Qwen. The complete resolver-chain regression and mandatory real counter preflight now cover the path. Preflight caught the SDK convenience-history parser mismatch without inference; public typed history and two actual-SDK offline tests resolve it.

C213 went through the normal durable run request. Qwen read both full source files; the SDK counted7208 input tokens and AR restored the requested8192 reply allowance within16K plus its512-token reserve. The second call then hit the existing120-second provider deadline. There is no final answer, second-call usage or reviewer execution. Count-versus-inference-usage agreement and semantic quality remain unqualified. This is progress on budgeting, not workflow completion.

Next core step is explicit bounded alignment of reply/call/workflow deadlines before one justified follow-up; do not blindly repeat loads or globally multiply timeouts. B09-03 remains open. All owned resources/credentials are clear;AR test WSL stopped,Omni and the3060 workload preserved. No build/install/download/native compile. [Combined C205-C213 handoff](../../../../2026-09-29-HARNESS-C205-C213-CLAUDE-HANDOFF.md) includes source identities, test and live evidence, mistakes and next acceptance boundaries.


## C214-C216: configured local deadline and same-request count agreement

C214 records the clean C205-C213 audit. C215 fixes a concrete configuration gap: the saved model-call timeout reached fixed coding/review routes but not managed LM Studio. The normal startup path and owned adapters now use the same explicit saved/launch setting; defaults stay120 seconds, active settings are snapshotted, and shorter task/workflow deadlines and user cancellation remain effective. The existing settings label/help now correctly describe a call limit.110 targeted Python cases plus50 UI cases pass on final bytes.

One C216 operator-requested workflow used240 seconds per local call inside the unchanged300-second task and600-second workflow. Its second call completed at132.09 seconds; SDK count7196 and server count7193 refer to the same turn. Both sources remained complete. Qwen nevertheless exhausted8192 completion tokens with no answer, so the workflow stayed blocked and no reviewer ran. This qualifies the timeout/count path for this case, not local semantic success or Grok review quality. Nine previous journals/source stayed intact;all owned resources and credentials cleared,AR WSL stopped,Omni/3060 preserved.

Next choose a bounded smaller local assignment or deliberately authorized independent stronger fallback using existing controls; do not blindly increase limits or rerun this unchanged failed assignment. B09-03 remains open. No builds, installations, downloads or native compilation. [C214-C216 combined audit handoff](../../../../2026-09-29-HARNESS-C214-C216-CLAUDE-HANDOFF.md).


## C217-C218: bounded local inspection and source-backed Grok approval

C217 records the clean independent C214-C216 audit; all 40 prior evidence entries and 12 combined source/test identities matched. No production code or tests changed.

C218 used one normally submitted, operator-sized workflow: one complete source file and three concrete observations, with Qwen primary, Astra worker fallback and Grok independent review. The preview showed compatible backup independence. Qwen corrected one rejected 250-line read to the documented 200-line limit, read all 124 lines and answered correctly. Grok independently read the same full file and approved the exact output with source-specific reasoning. The predeclared criteria and four offline source-oracle cases agree. Astra was not used; no tests, commands or edits were delegated.

The workflow finished in 187.001 seconds with the existing 16K context, 8,192-token reply ceiling and 240/300/600-second call/task/workflow limits. Qwen's final turn used 3,657 completion tokens. Six total calls reported 74,182 tokens and 181.082 provider seconds. This is a useful small-task qualification, not proof of autonomous decomposition, fallback execution or Grok rejecting defective work. The larger failed C216 assignment remains recorded.

Ten previous workflows and source/copy bytes are unchanged; all owned resources and credentials cleared, AR test WSL stopped, Omni and the user 3060 workload preserved. No app build/install/download or production test rerun. B09-03 remains open. Next is the evidence audit, then lead-owned bounded assignments and recovery choices using existing controls. [C217-C218 audit handoff](../../../../2026-09-29-HARNESS-C217-C218-CLAUDE-HANDOFF.md).


## C219-C221: lead-owned recovery and backup-plan visibility

C219 accepts the clean C217-C218 audit and corrects its oracle timing: criteria preceded inference, while the deterministic oracle was computed during early reading turns before any answer. Historical evidence is unchanged.

C220 used the real lead chat. Astra chose the assignments, local 5,120-token ceiling, previews, backups and normal Run on turn 7 of 8. Qwen read the complete source but exhausted output. Its preapproved Astra backup automatically completed a correct integration note. Grok read the source but timed out before a verdict; the one shared recovery round had been spent, so AR blocked and the lead reported the lack of approval accurately. No operator dispatch/recovery. Total request-to-report time was 593.220 seconds; workflow Run-to-blocked was 333.509 seconds. Eighteen responses reported 525,474 tokens; the failed Grok verdict has no usage record. Eleven prior workflows/source/copies stayed intact; owned cleanup passed.

C221 exposes the plan weakness before dispatch: bounded comparisons between worker and reviewer backups, plus an explicit one-shared-round warning. Regression work also exposed a real older bug: backup mapping insertion order differed after canonical JSON persistence and changed the authority fingerprint. Sorting workload bindings fixes that; each backup candidate order remains meaningful. One production file and one new test file; 59 final targeted cases pass. No execution guard, permissions, deadlines, schema/catalog or dependencies changed. No build/install/download or further model run. New preview guidance is not live-qualified yet.

Next is Claude audit, then an explicitly independent review of the preserved C220 note without rerunning its worker. Local sizing, Grok rejection quality and CLI compatibility remain distinct open concerns. B09-03 stays open. [C219-C221 handoff](../../../../2026-09-29-HARNESS-C219-C221-CLAUDE-HANDOFF.md).


## C222-C224: independent saved review, no duplicate worker

C222 accepts the clean audit and corrects attribution: C220 round/deadline/worker bounds and Grok timeout came from the operator; the lead selected its task, 5,120-token ceiling and both Astra backups. Historical evidence remains intact. C223 adds review repair to the existing shared-round warning; one help-text line, seven final-byte targeted cases pass.

C224 uses AR's existing review-only operation: Sol medium read the full source and approved the exact saved Astra note in 39.800 seconds, two calls and 36,678 reported tokens. No worker/lead rerun or new workspace tests. The original blocked workflow, all 12 checked journals and file bytes remain unchanged. This is operator-authorized continuation, not retroactive automatic recovery. Two preflight helper mistakes were caught before inference and retained. Owned resources and credentials are cleared, AR test WSL stopped, Omni/3060 preserved; no LM Studio use, downloads or app build.

Ready for a targeted evidence audit; then deliberately defective-answer review for Grok and lead-owned small local tasks. B09-03 remains open. [C222-C224 handoff](../../../../2026-09-29-HARNESS-C222-C224-CLAUDE-HANDOFF.md).


## C225-C229: recorded identities and larger review/recovery qualification

The clean C222-C224 audit was accepted. Its current-vs-recorded route observation exposed real recovery defects: completed fallback work could be reviewed by its actual author after a rebind, and failed models could reappear under aliases. Both are fixed using scoped persisted execution identities, while prospective routing and primary authority guards remain current. C226 passed 67 targeted cases; C229 passed 40 overlapping affected cases on final bytes. No permissions, catalogs, limits or historical decisions were rewritten.

Grok high rejected both seeded source errors in 65.367s with a detailed, exact-hash verdict. In the separate lead-owned run, Astra acted on the backup conflict preview before Run, selected two shared rounds and transient retry, and completed after Qwen exhausted its 6,144-token ceiling. Astra worker fallback and independent Grok approval finished the workflow in 285.158s; complete lead interaction was 528.644s. No operator dispatch, schema lookup or failed tool. Local sizing remains open. Both live runs used C226; C229 was applied and tested after their cleanup.

Owned model/resources/credentials cleared, AR WSL stopped, Omni and user 3060 preserved. No builds, installs or downloads. Ready for one combined audit, then the existing CLI update-compatibility/model-discovery gap. [C225-C229 handoff](../../../../2026-09-30-HARNESS-C225-C229-CLAUDE-HANDOFF.md).


## C230: clean independent audit and self-audit cadence

Accepted [Claude C225-C229 audit](../../../../2026-09-30-CLAUDE-HARNESS-C225-C229-AUDIT.md). All 16 current source/test fingerprints match. The auditor verified 53 prior evidence entries; that hashing and the passing final tests were not repeated. No production code, models, WSL or builds changed.

Attribution correction: the C228 owner explicitly asked the lead to preview backup combinations and supplied previous token-use observations. The run proves correct reaction to the warning when asked to check, not spontaneous checking. Historical evidence stays intact; the [C230 addendum](../../../../artifacts/maintenance/harness-audit-policy-20260930/audit-acceptance.json) records the missing constraints.

Next priority is C230-LM-IDENTITY: LM Studio per-load IDs can make a reload look like a different model for independence/exclusion and block a same-model retry. Keep this separate from load ownership. CLI compatibility/discovery remains next in the existing queue. Qwen exhausted output allowance with context room left; no blind increase or repeat trial. The Grok control was easy and used a test-like worker name, so reviewer qualification remains bounded.

At the user's request, Codex will self-audit each coherent larger slice and continue without a routine Claude checkpoint. Review final diffs and affected callers, relevant authority/replay/recovery/resource paths, and targeted test coverage on final code. Reuse valid tests and evidence. Record limitations and new findings in the canonical ledger. Self-review is not independent verification; external review is optional when requested or justified by a concrete unresolved risk. AR's internal reviewer and permission rules do not change.


## C231: stable local identity and dynamic reviewer guards (self-audited)

C230-LM-IDENTITY is fixed in source: managed LM Studio model keys survive reloads in recorded author/attempt evidence. Review and recovery use model equivalence; transport, instance ownership and permission fingerprints are unchanged. A related gap in dynamic primary review is also closed: reviewer dispatch now compares actual saved dependency authors, including retained work. Completed reviewer replay and final nested continuations use their own exact evidence. Old local records without stable keys cannot silently prove independence.

Self-review caught and corrected nested-return, completed-review replay and malformed-key cases before this checkpoint. Five regressions reproduced on old source. The final combined run passed 185 checks; four missing optional Windows-SDK cases and an unchanged invalid self-build fixture remain recorded. Two additional reader checks pass; one replay-test setup error was corrected without repeating the unchanged passing case. No live model, app build, installation, download or WSL startup. Source line endings and pyproject are preserved.

[Self-audit and exact evidence](../../../../artifacts/maintenance/harness-local-model-identity-20260930/self-audit.json). Next is the existing CLI compatibility/discovery gap, mapped in the same evidence folder. Claude review is deferred until substantial combined side_auditor progress; no routine external-audit checkpoint after this slice.


## C232: native source UI checks and resource-safe startup

At the user's request, testing now includes the real native WebView and a real isolated source backend. Thirteen harness routes load; reviewed worker creation, Canvas note persistence/reload, keyboard resizing and draft retention pass. Final 1441/760 px screenshots show no overflow and zero console/page/request errors. Fixed browser status triggering a download, a Windows-only CLI status-write startup failure, and six CSP-blocked layout styles. 34 Python checks and 27 focused UI checks pass. No app build/install/activation or live model call. An unexpected partial browser download was stopped before completion; setup and test-driver limitations are retained. The current-source backend had inference/broker off, so live workflow/recovery/archive UI acceptance remains distinct. Settings/Work copy is still too technical, and the empty Canvas selector needs a placeholder; recorded without unrelated redesign. See [self-audit and screenshot index](../../../../artifacts/maintenance/harness-native-ui-20260930/self-audit.json). CLI compatibility/discovery remains queued; Claude stays deferred.


## C233-C234: live native harness feedback and preapproval validation

C233 adds bounded CLI advertised-option qualification before update activation, with working releases retained on failure. Windows and Linux lifecycle checks pass; help compatibility is deliberately not authenticated protocol or model-discovery proof. Actual native UI with enabled source harness/resource broker and OpenRouter passed direct chat (~3 seconds), reload, exact archive search/open, cancellation, and clean shutdown. The empty Canvas picker now has a disabled placeholder. No app build or installed delivery.

The workflow UI attempt exposed malformed generic requests asking for approval before decoding. C234 moves finite JSON/object/action checks into the existing no-effect input-rejection path, with exact typed-schema lookup hints. The validator is included in the new tool identity and used by execution, approval and authority checks. All40 prior catalog projections remain unchanged;165 final-byte targeted cases pass. A fresh native run then produced valid JSON with invented workflow fields: inspected and cancelled without approval. This remains an observed workflow-creation gap, not a successful multiworker qualification. Shared action-envelope validation is the immediate next step; no wider schema page or automatic permission expansion.

The CLI discovery investigation confirmed an offline Codex model/list schema but app-server rejects exec's ignore-user-config flag. Auth/config isolation must be established before connecting discovery. Grok's text models command and Claude's untyped initialization metadata likewise are not yet proven stable discovery contracts. No guessed model list or provider-capability claims were added.

Evidence: [CLI qualification](../../../../artifacts/maintenance/harness-cli-compatibility-20260930/RESULTS.json), [enabled native UI](../../../../artifacts/maintenance/harness-live-native-ui-20260930/self-audit.json), [preapproval repair](../../../../artifacts/maintenance/harness-tool-preflight-20260930/RESULTS.json), [fresh native follow-up](../../../../artifacts/maintenance/harness-tool-preflight-live-20260930/self-audit.json), [Codex discovery protocol](../../../../artifacts/maintenance/harness-cli-discovery-20260930/protocol-review.json).


## C235: creation fields, published workflow contracts and combined audit checkpoint

The actual service and new generic tool preflight now share the existing create/create_workflow envelope decoder. Invented/missing fields and basic malformed types are rejected before approval; route/permission/workload/DAG/admission remain execution checks. Default policy2.55/discovery42 changes only the generic tool definition; old40/41 catalogs retain their prior semantics.92 targeted final cases pass. Public schemas now expose existing recovery/revision/campaign features;25 distinct API/schema cases pass,6 affected cases rerun after the final finish-decision projection. Self-review corrected mutable shared schema references and finish-control shape mismatches before final verification.

The fresh real native UI run proves seven creation-input rejections with no approvals or effects. GPT-4.1-mini ignored all exact-schema hints, never looked up a schema and exhausted the existing step limit after25.3seconds. No child/workflow/reviewer ran. UI failure disclosure is accurate, and shutdown cleared all19 participants. No build/install/activation or GPU loads. Do not call this successful weak-model orchestration.

Next: evaluate a bounded host-provided exact corrective schema after a proven malformed request, within the existing catalog, permissions and real context budget. Do not add more wording/retries, silently invoke tools or loosen bounds. CLI discovery remains pending verified config/auth isolation. The substantial C231-C235 batch is paused at the user-permitted combined independent audit point; see [full self-audit handoff and source index](../../../../2026-09-30-HARNESS-C231-C235-SELF-AUDIT-HANDOFF.md). Source evidence and installed acceptance remain distinct.


## C236: bounded corrective schemas; active continuation

New API runs now expose the exact existing typed creation schema after a proven effect-free input rejection, once per target. The suggestion comes from a fixed host mapping and the caller's own catalog; permissions, invocation, retries, deadlines and real context bounds are unchanged. Old saved policies retain old behavior and interrupted runs reconstruct the offer.73 distinct targeted cases pass; final diff and replay/context/authority self-review are clean.

The real native UI mini-model used the typed workflow schema on its next turn, then failed required fields and worker/reviewer role semantics. No workflow or independent review ran. Its later malformed generic preview request was inspected and cancelled without approval. Shutdown cleared19 participants; no build, installation or local model load. Screenshots and mistakes are retained in the [C236 self-audit](../../../../artifacts/maintenance/harness-corrective-schema-20260930/self-audit.json).

The user resumed continuous focused work; the earlier C235 optional audit pause is superseded. CLI model discovery is next after bounded config/auth isolation qualification. Keep weak-model semantic orchestration open; no more unchanged mini-model trials or relaxed role checks. Claude remains deferred until substantial combined progress.


## C237: advertised CLI models without guessed capabilities

Codex discovery now uses isolated, bounded app-server metadata and caches it by active qualified release. Startup owns the probe; settings reads never spawn it. The native settings picker displays advertised choices/reasoning, retains manual IDs and changes no context, permissions, saved settings or running routes without explicit Save. Missing/changed/failed catalogs are unavailable or visibly stale. Grok and Claude contracts remain distinct.

70 focused Python cases and12 distinct UI cases pass. The managed Linux production probe returned7 models in10.8seconds without changing its release; the earlier Windows prototype took1.3seconds. Actual native UI screenshots/control checks passed with one explicit catalog-response fixture populated from those live rows; this is not installed acceptance. Self-review fixed a stale metadata note after manual input; its final test passes. Shutdown cleared19participants and the source exited0; owned AR WSL stopped, Omni preserved. No app build, install, credentials, inference or local load.

[C237 source changes, limits, mistakes and verification](../../../../artifacts/maintenance/harness-cli-catalog-integration-20260930/self-audit.json). Continue with Claude SDK initialization/tool-ownership compatibility; no routine audit pause. Catalog visibility does not prove model fitness, entitlement or context capacity.


## C238-C239: SDK boundary and stronger hosted lead observation

Claude now requires explicit validated tool/MCP initialization before successful execution, revalidates legitimate initialization refreshes and refuses execution after terminal output. Contract details came from the installed SDK/bundled source; no guessed refresh restriction.53 focused tests pass, line endings preserved, final root review clean. Public query closure is explicit, without claiming newly proven transitive child cleanup. [C238 exact evidence](../../../../artifacts/maintenance/harness-claude-init-20260930/self-audit.json).

The same small native-UI delegation task with gpt4.1 also failed: corrective workflow schema was used, but worker/reviewer roles were wrong; a natural default-names continuation requested Canvas creation. Inspected and cancelled without approval. No workers/workflow/review ran. This prevents attributing C236 solely to the mini-model; inspect actual child-creation contracts/tool exposure before another trial. [C239 observed results, screenshots, usage and cleanup](../../../../artifacts/maintenance/harness-hosted-owner-ui-20260930/self-audit.json).

Owned UI/source shutdown cleared19participants, source exited0, AR WSL stopped and Omni preserved. No app build/install/local load. Continue focused harness work; no routine Claude pause.


## C240: one accurate coordination permission contract

The C239 trace found child creation authority and guidance were present; the lead ignored them. No missing capability or schema is established. A separate factual contradiction was corrected: application.services claimed every effect needed approval, while scoped coordination already uses verified task ownership/budgets. New policy2.56/skill1.2 reflects that existing boundary. Tool discovery42, permissions, phases and old persisted policies stay unchanged.

110 distinct targeted cases pass, including real coordination/approval behavior, old catalogs and workspace discovery. One stale comparison expected the old lead1.2 prose to equal1.4; captured pre-C240 policy proves it predated this change. The corrected test still compares every permission/skill field. No paid trial or claim that wording resolves C239 failures. [C240 comparison and exact evidence](../../../../artifacts/maintenance/harness-coordination-skill-contract-20260930/self-audit.json).

Next: reconcile the broad B09-03 residual checklist against completed receipts so resolved historical findings, current source qualification, installed delivery and optional research remain distinct. Continue focused work; no build or routine audit pause.


## C241-C242: current residuals and exact exposure investigation

Historical notes no longer define the current pending list. [Current B09-03 residual checklist](../../../../artifacts/maintenance/harness-current-residuals-20260930/current-residuals.json) retains3 finite source/runtime concerns: R01 successful natural native-UI delegation/running-work feedback; R02 provider-specific CLI metadata contracts (Codex done in source); R03 observe recent identity/SDK fixes during useful relevant runs. It lists already-qualified bounded work, separate B10 installed gates and research candidates. B09-03 stays open; this is no blanket completion claim or permission to repeat successful trials.

Sonnet4.6 also failed this same native task before workflow creation, guessing generic preview/example calls. Exact wrong-action approval inspected and cancelled; clean19-participant shutdown. [C242 evidence](../../../../artifacts/maintenance/harness-native-delegation-20260930/self-audit.json). No more paid model trials until the actual first-request tool exposure is captured without inference. C240 found catalog authority/guidance; that was not independent proof that every discovery tool reached the model. Keep the cause provisional.

No app build/install/local model load; owned UI/source and AR WSL cleaned, Omni preserved. Continue the focused request-exposure trace.


## C243-C244: actual exposure and bounded schema sizing

C243 correlates all16 saved hosted calls: discovery tools were present. The highest-ranked optional workflow schema needs15,067bytes with required discovery, exceeding the13,762-byte target despite real capacity. Raw user text drove ranking; wrapper pollution ruled out. Full historical catalog reconstruction is not claimed.

C244 lets new API runs use the existing24KiB optional ceiling only when that leading relevant complete schema otherwise gets skipped and actually fits the request. Permissions, tool limits, reply reserve, old saved policies and native CLI ownership are unchanged.51 distinct focused cases pass; test-helper corrections and exact source hashes are preserved in the [self-audit](../../../../artifacts/maintenance/harness-leading-schema-page-20260930/self-audit.json). No app build. This is improved schema exposure, not successful delegation: child creation still needs discovery on this page. One current-source nativeUI followup is next; no unchanged paid reruns.


## C245: native launch blocked; clean source checkpoint

Automatic approval review blocked launching the existing native WebView test window (no specific reason supplied). No alternate launch was attempted. No model call began; the idle current-source backend shut down through its normal UI API with all19participants clear and exit0. Owned AR WSL stopped; Omni preserved. C244 has source/test review, not live natural-delegation acceptance. See [exact blocker and cleanup](../../../../artifacts/maintenance/harness-leading-schema-live-20260930/self-audit.json). No app build is needed to resume; an authorized available native test window is required.

Combined resumption reference: [C236-C245 source checkpoint, evidence and remaining boundaries](../../../../2026-09-30-HARNESS-C236-C245-SELF-AUDIT-CHECKPOINT.md).

## C246-C248: native discovery diagnosis and bounded correction

Authorized native testing resumed after C245. C244 exposes the workflow schema, but the lead still failed within8turns: child search missed child creation and contract search returned39,803bytes of mostly unrelated help. No worker/workflow/reviewer ran. The actual failure and expanded activity UI were inspected; normal shutdown cleared19participants. Observer-rerender and modal-close helper mistakes are recorded, not product bugs.

C247 rejects unsupported management actions before approval using the service's own32-action contract. C248's new policy2.57/discovery43 returns compact summaries, ranks relevant names/categories and preserves exact full-schema lookup. Contract search is7,424bytes and ranks the contract reader first; child creation now appears in the first8.176 distinct focused checks pass; all42 historical catalog identities and unchanged line endings are preserved. No build or permission expansion.

One current-source native UI followup is next. Natural delegation remains open. Also record the concrete repository-author12-turn policy list stopping at2.42 for focused intent review; do not raise chat limits. Evidence: [source self-audit](../../../../artifacts/maintenance/harness-compact-discovery-20260930/self-audit.json), [native observation](../../../../artifacts/maintenance/harness-leading-schema-native-resume-20260930/self-audit.json), [preflight implementation](../../../../artifacts/maintenance/harness-action-preflight-review-20260930/implementation.json).

## C249: native child creation works; main turn still ends before Run

The same task reached real creation of two workers and one reviewer and a successful workload preview. It needed one operator-approved read-only capabilities request; unsupported actions and creation fields were rejected before effects. The eighth call requested workflow creation and was stopped by the existing last-turn limit. No worker execution or independent approval occurred. Compact catalog search was not invoked, so C248 remains source/test qualified.8calls used105,650tokens.

Native approval and terminal UI were visually inspected; normal shutdown cleared19participants, source exited0 and only preexisting Omni remains running. No build/install/local load. [Exact evidence and operator-help attribution](../../../../artifacts/maintenance/harness-compact-discovery-live-20260930/self-audit.json). Do not repeat unchanged paid trials. C250 separately repairs the confirmed repository-author turn enrollment regression while preserving old runs and chat limits.

## C250: repository-author allowance survives policy evolution

A repeated stale-version-list defect had reduced current repository authors from their intended12 turns to8. New policy2.58 restores12 for that exact phase with a stable numeric2.x gate. Saved2.43..2.57 keep their actual8-turn execution and reservation limits; all other phases, including chat, stay8.94 distinct focused cases pass plus520 historical helper comparisons. Root source review is clean; exact line endings are preserved. No model call or build. [Source, tests and fixture correction](../../../../artifacts/maintenance/harness-author-turn-enrollment-20260930/implementation.json).

## C251: bounded exact lookup choices

New API runs can see every permitted tool ID in the schema-lookup parameter when the complete index fits. This avoids guessing exact names while keeping hidden tools unexecutable until normal lookup/promotion. Only the provider-facing lookup copy changes; no permissions, selected tools or registry identities change. The index adds at most4KiB, is fully counted against the real request and answer reserve, and is omitted entirely when crowded or too large. Old saved runs and CLI/native tool owners stay unchanged.

96 targeted final-byte checks pass, including interruption/replay, context rollover, scoped lookup, large catalog and crowded-request fallback. Normal optional page capacity stays24KiB; index bytes are reported separately. [Self-audit and source evidence](../../../../artifacts/maintenance/harness-schema-lookup-choices-20260930/self-audit.json). Native efficiency/completion remains to be observed; no build/install/activation.

## C252: exact indexed resume; native followup blocked before inference

C251's bounded self-review found no material issue. One additional interrupted lookup test closes its remaining coverage gap: a newly reconstructed runner sends the exact same next request and never repeats the completed lookup.97 distinct C251-C252 cases pass; pyproject and unchanged line endings remain intact.

Automatic approval review rejected the existing native test-window launch plus local readiness wait, reporting only blocked by policy. No alternate launch or model call followed. The idle source backend shut down through the normal session/CSRF route with19participants clear and exit0; only preexisting Omni remains running. No build/install/activation. [Checkpoint and cleanup](../../../../artifacts/maintenance/harness-schema-choices-live-20260930/self-audit.json).

Resume the same small natural delegation observation when an authorized native test window is available. C249 proved child setup and preview, with one operator read approval; it did not run workers or obtain independent review. Do not call C251 a live efficiency/completion success yet. The current source of truth remains this ledger and the finite current-residuals file; broad side_auditor research and installed gates remain distinct.

## C253: normal API work continues; read-only discovery gap reproduced

The native-window restriction does not stop independent source work. The same natural task ran through the normal first-party session/CSRF chat API. All four requests received the complete 98-ID permitted lookup index (3,226 encoded bytes); a schema lookup succeeded, but the lead still guessed invalid arguments and then reached approval for static management capabilities. No worker/workflow/review ran. Operator cancelled without approval; normal shutdown cleared 19 participants and source exited 0.

Fix the concrete read-only discovery projection with unchanged management guards and historical catalogs. Do not widen the generic management tool or call this a successful delegation. Native visual acceptance remains separate. No build/install/activation. [Exact evidence and self-audit](../../../../artifacts/maintenance/harness-schema-choices-api-20260930/self-audit.json).

## C254: read-only management contract without effect approval

Default policy2.59/discovery44 adds a closed empty-argument management_capabilities tool. It calls the existing management service and retains its role/skill, scope and live capsule checks. Returned names describe syntax, not permission to use every action. Generic management keeps approval; only its new-version description points to the read tool.

51 targeted cases pass, including real authority, no business mutation, injection refusal and exact replay. All43 historical catalogs and unchanged line endings remain exact; root self-review found no defect. No app build/install/activation. One changed-source normal API observation follows; source checks do not establish autonomous completion. [Implementation and checks](../../../../artifacts/maintenance/harness-management-capabilities-20260930/implementation.json).

## C255: team and workflow prepared; execution still unqualified

The lead created two workers, one reviewer and the workflow, but its eighth call could not Run. The new read-only capability tool was not used, so no live benefit is claimed. One ordinary follow-up tried typed Run and correctly hit the earlier-task authority boundary; the model asked for approval in prose and no work executed. Keep that authority protection.

The concrete new finding is an invalid worker/reviewer conversation option rejected after tool preparation although the service performs no child admission. Inspect preflight/recovery implications before another model call. No unchanged Sonnet rerun, no forced workflow execution, no app build. All12 model outputs are verified and source shutdown cleared19 participants. [Observation and self-audit](../../../../artifacts/maintenance/harness-management-capabilities-api-20260930/self-audit.json).

## C256: impossible child conversation rejected before preparation

The worker/reviewer conversation combination now fails preflight through both typed and generic create. The guard shares the existing service predicate; no permission, workflow scaffolding, recovery algorithm or turn limit changed. Real rejection receipts prove no effect and remain eligible for existing recovery. Valid sub-orchestrators and corrected same-ID creation still work; C255's invalid attempts spent no child slots.

72 targeted cases pass, including9 new cases. Four initial fixture-scope errors were corrected and only7 affected cases rerun. All44 historical catalogs and unchanged lines remain exact. Root self-audit clean. A different hosted route follows for useful natural delegation qualification; no unchanged Sonnet retry or app build. [Exact source and checks](../../../../artifacts/maintenance/harness-conversation-kind-preflight-20260930/implementation.json).

## C257: independent hosted route exposes setup precondition friction

GPT-4.1 on the same32K normal API task invented child IDs in create_workflow. The service returned only a generic missing-object error, and the lead stopped to ask the user. Two model calls; no Run, worker execution or review. This is a different-route observation, not an isolated C256 improvement claim.

The first page again exposed workflow creation but omitted child creation. Trace exact missing-reference feedback and whether the bounded page unnecessarily excludes a prerequisite that fits real capacity. No unchanged inference retry. Source shutdown clear19 participants, no build or native launch. [Exact observation](../../../../artifacts/maintenance/harness-openrouter-natural-delegation-20260930/self-audit.json).

## C258: bounded prerequisite exposure and actionable missing references

New API runs with at least32K context can use the existing32KiB page ceiling when the first relevant schema needs extra room. This keeps child creation beside workflow creation when the real request and full reply reserve fit. Saved1/absent behavior, small contexts, permissions and turn limits are unchanged. Missing-participant errors now identify the caller-supplied workload/capsule after existing authority checks; no automatic child creation or broader replay permission.

Focused source checks and read-only cross-review pass, including current discovery45 first requests and historical resume. Test-helper newline assumption failed before edits and is recorded. No app build/install/activation. One combined normal API qualification follows. [Page checks](../../../../artifacts/maintenance/harness-leading-schema-capacity-20260930/self-audit.json); [diagnostic checks](../../../../artifacts/maintenance/harness-missing-workload-capsule-20260930/self-audit.json).

## C259: child creation visible and used; role mismatch still blocks

The same hosted lead received child creation immediately and created five children in its first call. It assigned worker kind to its intended reviewers; workflow creation correctly rejected that mismatch. It then asked the user rather than correcting itself. Three calls, no Run or actual worker/reviewer execution. No success claim. Inspect the schema/role contract before another paid trial. Normal shutdown clean, no build/native/WSL/local launch. [Evidence](../../../../artifacts/maintenance/harness-prerequisite-page-api-20260930/self-audit.json).

## C260: natural parallel workflow accepted and delivered

Sonnet created two workers and an independent Gemini reviewer, called Run onturn7, and received automatic completion in the original chat. Correct answers; worker calls overlap4.212seconds and review starts afterward. One round, no repairs, no operator continuation/approval/scaffolding. Exact event/output hashes verify the outcome. The lead supplied expected answers in its own review task, so this is not blind-reviewer calibration.

Three invalid reads cost time but the lead recovered. Keep C259 weaker-lead failure visible; do not generalize this bounded success to every model or native UI. Source shutdown cleared19participants; no build/install/activation. [Evidence, timing and limits](../../../../artifacts/maintenance/harness-sonnet-prerequisites-api-20260930/self-audit.json).

## C261: preview missing-agent error matches creation

The preview now names a normalized missing primary participant at its existing visibility check. It uses C258's diagnostic; owner/backup-only and unrelated missing records retain generic errors. Permission denials, check order, catalogs and side-effect boundaries are unchanged. Both reported IDs already pass the192-byte identifier bound.

15 focused checks pass; root self-audit clean, line endings preserved. C260source was stopped before this edit; no repeat paid workflow is needed for this diagnostic-only follow-up. [Exact change and evidence](../../../../artifacts/maintenance/harness-preview-missing-participant-20260930/self-audit.json). Next: existing ClaudeSDK route readiness for useful init/cleanup observation.

## C262: SDK failure remained bounded and cleaned up

One supplied-source review through the production ClaudeSDK adapter, resource governor and process containment returned public `unknown` after88.37seconds. No usable review or successful-init claim. Broker records admission, process binding/stopped and release; all leases/activities/contained processes and temporary credential copies are clear. Credentialexpiry is notpast, which does not prove serverauth.

Normal LinuxsourceAPI was not reached: two setup mistakes were corrected before inference, then installed-build identity validation refused startup. That guard was kept intact; the narrower adapter test is explicitly separate. No blind retry, build/install/download or installed/nativeUI claim. Inspect typed SDKdiagnostics only. [Exact scope, evidence and cleanup](../../../../artifacts/maintenance/harness-claude-source-api-20260930/self-audit.json).

## C263: preserve the SDK's typed terminal error status

Terminal SDK failures now retain an exact integer HTTP status in the existing error envelope. The parent already accepts this field. No free-text parser, retry, delayed shutdown or extra stream reading was added. This does not explain the earlier immediate assistant `unknown` error: that message has no typed status and never reaches the terminal branch.

All 62 affected SDK cases pass, including nine metadata-boundary cases; root self-audit and Ruff F are clean. No additional model call or build. The owned C262 Linux test distro was stopped after confirming no test processes remained; preexisting Omni stayed running. Native visual acceptance and successful SDK response remain separate. [Exact changes and checks](../../../../artifacts/maintenance/harness-claude-terminal-status-20260930/self-audit.json).

## C264: explicit unsupported CLI discovery

The passive settings snapshot now reports that AR does not currently support advertised model discovery for Grok CLI or Claude Agent SDK. Grok's existing settings renderer shows the reason and keeps manual IDs and configured-default. Claude remains configured through its existing launch settings; no SDK selector or new provider parser was added. Codex discovery and authority are unchanged.

12 catalog-store cases and two focused UI cases pass. Root reviewed the source, response and manual-save behavior. This closes R02's explicit unsupported-discovery branch without claiming new provider support. Native visual acceptance, successful SDK response and the useful future local-identity observation stay separate. No app build, model call, WSL or unchanged broad suite. [Exact source/UI verification](../../../../artifacts/maintenance/harness-discovery-status-20260930/self-audit.json).

## Portable CLI runtime and startup updates: C265

The user explicitly authorized installing portable Claude Code/SDK and checking all three CLIs, models, reasoning and subscription sign-in. Claude now has an AR-owned persistent SDK release, public bundled executable, shared execution lease and bounded update path in the existing sequential startup updater. Coding and Review settings expose Claude without API billing. Runtime updates do not replace the installed app source.

Actual portable runtime versions: SDK 0.2.162 / Claude Code 2.1.285, Codex 0.159.2 and Grok 1.0.44. Codex's refreshed release-bound catalog advertises eight models and supported reasoning controls. Claude supports five official efforts and exact model IDs/aliases. Grok/Claude automatic machine catalogs remain explicitly unsupported; manual IDs are supported, without guessed entitlement or context.

The 189 targeted Python and five UI checks pass; the real SDK install and both CLI updates finish with owned resources clear. No application build/activation, local model load or model-pack download. Official Claude worker sign-in succeeded and one governed Sonnet response completed; the account qualification receipt follows after Review-profile sign-in. [Evidence and self-audit](../../../../artifacts/maintenance/harness-portable-claude-20260930/self-audit.json).

## Shared Claude subscription account: C266

One official Claude login now serves the default Coding and Review routes. Bootstrap passes the same portable primary config directory; role HOME/XDG/workspace/scratch and all SDK/tool boundaries remain separate. Explicit role CLI_ROOT overrides retain their account isolation. No tokens were copied, moved, extracted or managed by AR. The first successful login had never been lost: duplicate requests came from role-separated homes; one Review login failed without a diagnostic and the unnecessary subsequent attempt was cancelled.

All 85 affected tests pass, including explicit runtime/account overrides and relocation. Actual official CLI auth status through both final source bootstrap environments reports signed in to Claude.ai. The earlier governed Sonnet call succeeded; no repeat inference was needed. All three runtimes and Codex/Grok account/model observations are recorded in C265. Source routing/UI remain undelivered; no application build or activation. [Self-audit and live routing evidence](../../../../artifacts/maintenance/harness-shared-claude-account-20260930/self-audit.json).
