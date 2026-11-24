# TQ profile and skill reconciliation

Date: September 19, 2026. Scope: PORT19-24 against source440 and routing policy `agent-rocko.default@2.35.0`.

The retained donor contains 59 profiles, 18 maintained skills and 33 curated workflows. Current AR has 20 authority roles, 39 skills and 38 phase routes. These counts describe different layers; they are not a completion ratio. The old disposition ledger predates later authoring, validation, review and creative routes. Its missing/partial rows are investigation leads, not 252 new implementation tickets.

This report groups every retained profile exactly once by intended outcome. A current equivalent means the relevant mechanism exists. It does not establish exact prompt parity, equivalent model adherence, or successful live execution of every donor workflow. The retained donor prompts remain reference material; none is implicitly executable because its file exists.

## Evidence and inspection boundary

- `HarnessBehaviorLibrary` verified all 116 retained files, comprising 110 behavior entries: 59 profiles, 18 maintained skills and 33 curated workflows. Aggregate SHA-256: `4b219d902697e9fc5e7ade86437ae027f58a94b5dc31efe5feb719c8ea572da5`.
- Profile names, frontmatter and task descriptions came from [the exact retained profiles](../../../config/product/harness-library/tq-source/profiles). The [historical floor inventory](../../../appendices/TQ-PROFILE-FLOORS.md) distinguishes relevance-filter pinning from permission allow/deny rules.
- Current equivalents were checked against [routing](../../../src/agent_rocko/harness_routing.py), [tool visibility](../../../src/agent_rocko/mediated_tool_registry.py), [context-sized tool disclosure](../../../src/agent_rocko/mediated_model_tools.py), [recursive execution guards](../../../src/agent_rocko/orchestrator_fabric.py), [published-skill routing](../../../src/agent_rocko/published_skill_routing.py), and the [public service catalog](../../../config/product/application-services.json).
- Seven key library/routing/tool/catalog files matched `artifacts/qa/harness-readiness-20260907/candidate-source-440.json`. `install-preflight440.json` reports 1,193 installed source files verified, return code 0 and installed verification exit 0. This links the inspected source to the installed bundle; it is not a new live profile/model acceptance run.
- No model calls, UI navigation, service restart, new publication, or broad test suite was performed for this reconciliation. Existing evidence is reused below. The only subsequent correction is the stale phase-truth flag described at the end.

## Complete profile membership and current equivalents

### Coding and verification — 11

`app-builder`, `coder-worker`, `coding-repair`, `compact-coder-worker`, `gameplay-engineer`, `model-qualification-worker`, `state-persistence-engineer`, `test-engineer`, `ui-ux-implementer`, `verification-runner`, `web-automation-builder`.

Current routes: `operation.repository-author.worker`, `operation.repository-self-build.worker`, and `operation.repository-validation.worker`. They support task-scoped isolated candidate writing, sealed handoff, fixed qualification commands and independent review. The staged author does not run tests; the validator does not redraft code. Candidate ownership and allowed paths come from the task grant, rather than a donor profile name.

The historical statement that recursive workers cannot write or execute is stale. This does not grant an unrestricted shell, installed promotion, or every donor general-project command. General-project run/debug/verification coverage remains PORT19-25. The model-qualification worker's special endpoint-audition protocol is not a separately exposed AR profile; generic candidate execution is not evidence that this exact audition protocol has been accepted.

Evidence: `tests/foundation/test_task_build_routing.py`, `tests/foundation/test_workflow_review_routing_integration.py`, and the author/validation instructions in `harness_routing.py`.

### Independent review — 6

`advisory-reviewer`, `code-reviewer`, `code-reviewer-peer`, `integration-reviewer`, `receipt-reviewer`, `security-auditor`.

Current equivalent: `reviewer.independent`, with general evidence review and explicit API-contract, completion/integration, safety, persistence and UI review phases. These preserve the existing verdict contracts and independent-review authority. TQ's code-boundary and completion procedures have already been compactly adapted; their old ledger rows must not be treated as untouched work.

The donor's individual one-shot, lightweight peer and receipt-only output formats are not separately selected first-party protocols. A generic reviewer is not proof of those exact protocols, and this report does not add mandatory extra reviewers or review passes.

Evidence: `tests/foundation/test_specialist_review_routing.py`, `tests/foundation/test_workflow_review_routing.py`, [the specialist review report](2026-09-13-HARNESS-REVIEW-SPECIALISTS.md), `specialist-delta261.json`, and `native261-specialists-recovery.json` under the retained QA directory. The native receipt records successful UI selection/rebind with zero model calls; it is not model-quality evidence.

### Repository reconnaissance — 2

`cartographer`, `repository-architect`.

Current equivalent: `operation.repository-locate.worker`, repository-analysis and repository-tool phases. The locator uses the existing repository read tools, narrows searches, and does not infer absence from a partial read. Architecture analysis remains bounded by the supplied assignment and authorized repository scope.

Evidence: `tests/foundation/test_repository_locator_routing.py` and `repository.locate` / `repository.tool-inspect` in `harness_routing.py`.

### General coordination — 3

`default`, `orchestrator`, `lead-teammate-lead`.

Current equivalent: `orchestrator.primary`, `orchestrator.recursive`, typed workload planning, bounded child delegation, durable results and independent review. Typed AR operation/workflow contracts replace the donor's strict-JSON roster dispatcher. Simple conversation does not require inventing a new donor-named profile.

The whole orchestration acceptance boundary remains PORT19-22. This profile reconciliation does not rerun or claim all lifecycle/recovery outcomes.

### Creative specialists — 10

`audio-creator`, `comfyui-specialist`, `image-creator`, `media-asset-specialist`, `omni-technical-specialist`, `real-media-specialist`, `speech-specialist`, `video-creator`, `video-editor-specialist`, `video-editor-technical-specialist`.

Current equivalents include the TTS, Omni-audio/model, Comfy-operation/qualification, GPU-placement, VME-direction/effects/music-video/narration and creative reviewer skills. Fourteen creative runbooks are selected through explicit phases rather than copied into every request.

These recursive routes are read-only planning/observation or review. Generation, installation, model loading, timeline mutation and other effects return to the master/API approval path. This is a real restriction, not complete parity with effect-capable donor specialists. The missing provider-backed real-photo/video search and selected-download outcome belongs with PORT19-26; broader library execution/creative completeness remains in the existing creative items.

Evidence: `_creative_native_skills()` and its phase routes; `test_creative_native_routes_disclose_only_the_selected_reviewed_runbook` and `test_creative_native_routes_never_gain_recursive_effect_authority` in `tests/foundation/test_harness_routing.py`; the specialist read projections in `recursive-phase-dispositions.json`.

### Browser and vision — 3

`browser-agent`, `pixel-agent`, `vision-agent`.

The public `browser.control` service supports owner-scoped browser operations, but `operation.browser-control.worker` exposes only `session.list` and `status`. Its role explicitly forbids navigation, interaction, capture, session creation/closure and network requests. Browser effects require the master/API approval path.

That child phase is not an autonomous browser agent. Fresh screenshot grounding, bounded pixel actions and dedicated vision-specialist routing remain outcomes to reconcile under PORT19-26. Dormant `web.research` and `computer.control` skills must not be counted as active recursive execution routes.

### Memory and narration — 3

`i7-archivist`, `i8-narrator`, `memory-keeper-agent`.

Current equivalent: `operation.context-history.worker`, permission-scoped durable archives, bounded working context, and approved memory-save/archive services. A factual narrative or digest can be produced from supplied/retrieved evidence through the existing reasoning/history roles.

The child history role cannot mutate memory. An autonomous distiller with the donor's exact single-whitelisted-core-block contract is not an existing dedicated AR role. Memory services do exist; the missing outcome is not generic memory persistence. Track that boundary under PORT19-23.

### Assignment-supplied reasoning and peer protocols — 15

`blackboard-synthesizer`, `critic-agent`, `h7-debater`, `i10-pre-mortem`, `i15-auditor`, `i15-planner`, `i17-test-engineer`, `i18-docs-gardener`, `i19-meta-reviewer`, `model-evaluator`, `red-teamer-peer`, `system1-fast`, `system2-slow`, `tool-reviewer-agent`, `tot-judge`.

`operation.reasoning.worker` can perform bounded reasoning, drafting and supplied-evidence analysis without tools or delegation. Existing repository read phases can support assignments that require inspection; independent review can judge their returned evidence.

The exact donor debate rounds, three-failure pre-mortem, fast/slow escalation, tree-of-thought candidate selection, peer schemas and model-evaluation isolation protocol are not independently selected first-party procedures. Supplying an assignment can express these tasks, but it is not proof that the host enforces their specialized contracts. Do not create fifteen new routes merely to match names; select a concrete required protocol before implementing more machinery.

### Account-scoped connectors — 3

`communications-specialist`, `github-specialist`, `mail-specialist`.

The current public catalog has no corresponding account-scoped GitHub, Gmail/Outlook, Discord, Telegram or X connector services. Their required donor tool floors and operational skills therefore cannot become usable by activating a prompt alone. These are genuine missing outcomes under PORT19-26, not 70 independent new profile tickets.

### Intentionally retired profile variants — 3

`constitutional-test`, `free-first-coder`, `free-first-general`.

The constitutional profile is explicitly test-only. Provider cost/preference and fallback belong in route/fleet policy, not duplicated production behavior profiles. Restoration is not recommended.

## Tool floors and lazy procedure selection

TQ's `tool_filter_floor` pins tool visibility against its relevance filter; permission allow/deny rules are separate. AR instead checks a tool's required authorities and selected skills before exposing its schema or allowing its use. A skill cannot expand its role authority. Recursive launch checks require actual visible backends for tool-using skills, and reject approval-bearing effects except the already-qualified exact task-grant candidate path.

AR's context-sized catalog always retains discovery tools, explicitly promoted schemas, and tools already used in the retained turn history. Other authorized schemas are ranked within the actual encoded request budget. Thus the donor pinning mechanism is not copied literally; relevant tools remain discoverable without placing every specialist floor in a small local-model prompt. This reconciliation did not identify a current authorization bypass or require widening the catalog.

Procedure selection is by explicit phase. Full instructions appear only for selected skills; other compatible skills appear as bounded metadata. The broad donor keyword-trigger failures documented in [the skills audit](../../../skills_report/gpt6_astra_skills_audit.md) are not AR's selection mechanism. A UI label containing "cleanup" or "gap" does not itself select a safety/completion procedure in this routing code.

Reviewed package import/publication and restart-safe, rollback-aware route activation exist. The shipped `published-skill-routes.json` assignments list is empty. Dynamic publication is currently **prompt-only**: `_resolve_assignment()` rejects approved tool-bearing packages without a separately qualified mediated binding. Learned/executable skill activation therefore remains a concrete PORT19-24 restriction. Do not remove that guard as a substitute for such a binding.

Evidence: `test_default_policy_progressively_discloses_only_selected_skill_instructions`, authority/compatibility/unknown-phase rejection checks in `test_harness_routing.py`, and prompt-only activation, unbound-tool rejection and rollback/restart checks in `test_published_skill_routing.py`. These are existing test definitions and saved qualification references, not a claim that every test was rerun for this report.

## Small correction and remaining ownership

`recursive-phase-dispositions.json` incorrectly said production included the former effect phase names. The four listed phases—`operation.computer-control.worker`, `operation.creator.worker`, `operation.publication.worker`, and `operation.web-research.worker`—are absent from policy2.35. The flag is corrected to `false`; the existing machine-truth test now checks both absence and the reported flag. This changes metadata only, not routing or authority.

The remaining concrete outcomes stay with their existing work items: coordination PORT19-22; memory/distillation PORT19-23; tool-bearing learned skills PORT19-24; general-project command/verification parity PORT19-25; account connectors and browser/vision/media-provider automation PORT19-26. Exact optional peer protocols remain explicitly unaccepted unless a selected required outcome justifies them. This report does not close these outcomes or recreate the historical ledger as a new backlog.

Focused correction verification and exact changed-file hashes: `artifacts/maintenance/port19-profile-reconciliation-checks.json`.
