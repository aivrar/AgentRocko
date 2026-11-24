# AR harness: read-only audit of the path toward 10/10

Local date: 2026-10-13. Recorded 2026-10-14 UTC. Source checkpoint: **C1107**.

## Verdict and scope

**AR has a strong implemented core, but fast, dependable completion is still its limiting factor.** The latest four-worker exercise produced correct repaired code but did not complete its own final verification and acceptance. More tools, models, frameworks or larger limits would not by themselves close that gap.

The shortest useful path is to make the existing completion path reliable, reduce coordination for small jobs, qualify useful concurrency, and prove one genuinely helpful learned procedure. Preserve the strong permission, identity, review and recovery boundaries already in place.

This is a read-only audit and proposed work plan, not an implementation receipt. No production code, tests, ledger, roadmap, sealed evidence or application state was changed. No tests, models, applications, browsers, WSL, builds or provider authentication were run. Only this report and its new evidence packet were written. Existing evidence was read, not exhaustively requalified. There were no incoming `for_main_coder_*.md` messages at the audit's mail check.

The 44 input fingerprints are in [inputs.json](artifacts/maintenance/harness-ratings-readonly-audit-20261013/inputs.json). They identify the inspected source and reference records; a report or manifest fingerprint is not a claim that every historical artifact was rehashed in this audit.

## What the scores mean

The original saved baseline is [the rating targets](side_auditor/2026-10-12-harness-papers-and-rating-targets.md). The latest reassessment below was given in conversation; this report preserves it without rewriting the original baseline. Scores are engineering judgments, **not completion percentages, measured success rates or competitive rankings**. The nine current scores average about 8/10 without weighting.

For this plan, a practical top score requires a clearly stated supported scope, correct automatic completion, bounded failure handling, useful speed, and evidence through the normal user path. One green demonstration only establishes a bounded pass. Broader confidence should come from ordinary use and retained outcomes, not an endless benchmark campaign. An unsupported model or backend may be honestly unavailable without being a harness defect; hiding that limitation would be one.

No read-only audit can raise the scores. No finite implementation task can guarantee arbitrary-model reliability or number-one GitHub popularity.

## Nine harness ratings and their remaining gates

| Area | Saved baseline → latest | What supports the score | What would justify moving it toward 10 |
|---|---:|---|---|
| Native architecture | 9 → **9** | Durable workflows, scoped authority, exact artifacts, replay and owned cleanup; C1104/C1105 strengthen failure handling | Demonstrate accepted-result visibility through final-summary failure and restart in the ordinary composition; preserve exact history and prevent duplicate effects. Source proof must remain distinct from installed qualification. Blocks A/E. |
| Simple requests | 8.5 → **8.5** | Direct answers and clarification exist; C1091 read three supplied notes and answered without delegation | Common short requests should use a direct route, only necessary tools, and a question only when missing information changes the outcome. Reduce avoidable context/setup cost; do not add a planning model to every message. Blocks B/E. |
| Task-list completion | 8.5 → **8** | C1062 and C1097 completed bounded coding tasks with automatic repair, review and delivery | Close the C1106 verification stall; then one fresh representative task must finish from one request, including any needed repair, current tests, independent acceptance and final delivery. Changing the prompt to rescue old work is assisted continuation, not a retroactive autonomy pass. Blocks A/B/E. |
| Role coordination | 9 → **9** | Four local workers actually overlapped in C1106; exact grants and independent reviewers worked | Select a coherent task split, budget the entire worker/test/review/repair chain, and handle reviewer suggestions or steering without restarting unaffected work. Use one reviewer covering multiple outputs when suitable. Blocks B/C/E. |
| Independent review/correction | 8 → **9** | Sol found two real parser contract defects beyond the 21 frozen tests and refused a stale test receipt | Verify a subtler defect and correct repair on a representative task, with requirements fixed in advance. Retain author-model independence and exact source/test binding. Do not confuse an approved schema with semantic correctness. Blocks A/E. |
| Context/model adaptation | 8.5 → **8** | Required tools, exact recall, fit previews and per-slot limits exist; LM Studio has qualified counting | Stop short-context tasks wasting turns on repeated inspections; fit complete useful evidence and reply capacity to the actual route. Count exact prompts only where the engine/template supports it. C1107 does not prove that more context solves this stall. Blocks A/B/C. |
| Resources/cleanup | 8 → **8.5** | Fresh host pressure, broker reservations, reduced admission and owned cleanup are active; useful four-way work is proven | Recommend concurrency from completed, reviewed work per unit time as well as headroom. Observe foreground responsiveness under contention; drain on pressure and retain cleanup ownership through failures. Other machines remain unqualified until checked. Blocks C/E. |
| Efficiency | 7 → **6.5** | Successful tasks exist, but C1097 took 8m02s, C1098 5m54s, and C1106 did not accept within its bounded assessment | Remove redundant planning, test-only reasoning and repeated reads. Measure warm task time, planning, queue, provider, test, review and delivery separately from cold loading. Improve delivered quality per minute, not raw token speed or slot count. Blocks A/B/C. |
| Useful learning | 6 → **6** | Capture, search, held-out qualification, independent publication, canary and rollback mechanisms exist | Demonstrate one distinct held-out task improved by a reusable procedure without weakening quality or permissions. Prior comparisons did not earn benefit. If another candidate does not help, leave it inactive and retain this limitation. Block D. |

## Six AI connections: preserve different capabilities behind shared guarantees

The common contract should cover identity, authority, cancellation, receipts and honest completion. Context limits, reasoning controls, tool protocols, token counting, caching and process ownership remain adapter-specific. A model list is not proof that every listed model can fill every role.

These connection scores retain the saved baseline; this audit made no new live connection checks.

| Connection | Rating | Strong existing evidence | Remaining qualification toward a top score |
|---|---:|---|---|
| Portable Codex CLI | **8.5** | GPT 6.1 Sol has performed lead and substantive independent-review work; the mediated CLI profile removes duplicate native capability overhead | Retain bounded diagnostic phases for failures; check actual tool/result protocol after a material CLI update, not just `--version` or help options. Avoid requalifying unchanged releases. |
| Portable Grok CLI | **8** | Successful orchestration, reviews and assisted saved-result delivery | Calibrate reasoning/deadline to observed work and diagnose silent intervals without assuming their cause. Prove automatic final delivery on the affected path when it next participates; do not repeat costly unrelated reviews. |
| Claude SDK | **8** | Existing integration and saved independent-review evidence | Keep SDK-specific lifecycle and compatibility distinct from the other CLIs. Preserve earlier login/update fixes. This audit did not recheck current authentication or concurrent refresh, so it creates no new pass or defect there. |
| LM Studio | **8.5** | Real prompt counting, exact instance checks, wrapper slot ownership and tool execution have prior proof | Preserve model/template and context identity across counting and generation. A model swap must invalidate assumptions. Reuse earlier checks unless that boundary changes. |
| Compatible HTTP APIs | **8.5** | Shared validation and explicit endpoint/privacy distinctions | Expose what is configured, detected and actually qualified separately; reject unsupported reasoning/tool options clearly. Do not infer context length or capability from `/models` alone. Use an available funded route only when a changed boundary needs a live check. |
| Local distro inference | **8** | Dense 27B coding and four 16K sequences now do useful work; smaller lanes have narrow successful roles | Bind profiles to model content, engine/template, per-sequence context and hardware. Measure accepted throughput. Engine launch or syntactically valid tool calls do not establish coding reliability, all-local leadership or independent-review quality. |

`native_cli_compatibility.py` explicitly checks advertised options only. The adapter code also validates finite reasoning-option sets. This is useful compatibility protection, not automatic understanding of every future release or model. Recommend a small release-specific protocol smoke check when materially changed, keeping existing rollback/update controls; do not add a second updater or probe every startup with a paid model call.

## Findings from current code and saved outcomes

### R1 — Final verification depends on an unnecessary reasoning step

**Priority: high. Type: observed completion limitation; no new permission defect found.**

C1106's final verifier spent 12 model turns on inspection, made 29 actual file reads, and never invoked the granted test command. C1107 reproduced all ten saved context projections: the assignment, grant and exact command remained available throughout. The command was present even before the first rollover. Required tool selection includes the test tool; the final answer-only turn intentionally removes all tools. Its textual imitation of a call was correctly not executed.

Source anchors: `mediated_model_tools.py:1703`, `:2635`, `:2806`, `:2833`; `harness_routing.py:1158`; `workspace_commands.py:381`, `:486`. Saved diagnosis: [C1107](2026-10-13-HARNESS-VERIFICATION-AND-REVIEW-HANDOFF-C1107.md) and its `replay-result.json`.

**Recommendation:** first finish only the preserved copy's verification and review through a fresh valid request. Then remove the need for a separate model to decide whether to execute an already selected, exactly authorized test command. The preferred bounded addition is an explicit workflow verification step using the existing command service, source fingerprint, permission/attempt checks, cancellation, resource admission and durable receipt. Workflow plumbing for that step is new work; it is not an existing switch to enable.

Do not implement this by directly calling the low-level executor with elevated/internal authority. Admission must still bind to the authorized owner, task, copy and exact command. Replay may reuse only the exact persisted request/source identity; uncertain prior execution must not automatically run again. Expired authority is not silently renewed. Tests do not count as effect-free reads.

A simpler compact test-only assignment can qualify the existing path first, but it is not a dependable product fix if the model repeats the same behavior. Do not increase the turn budget or keep rotating prompts to obtain one pass.

### R2 — Repeated inspections consume the whole task before a useful action

**Priority: high. Type: efficiency and progress-handling gap.**

The runtime already says to reuse results and avoid repeated inspection. It also has a specific repeated-workflow-poll yield. Those do not cover the C1106 cycle through the same source files. More anti-loop prose is unlikely to be sufficient.

Source anchors: `mediated_model_tools.py:2668`, `:3240`; `workflow_failure_recovery.py:313` for the effect-aware recovery boundary.

**Recommendation:** measure repeated, unchanged read cycles from saved receipts before adding a general guard. For the demonstrated test-only stall, use R1's explicit verification stage. If the same pattern persists in actual editing or research, add one bounded progress response keyed by source identity, page/query and stage; a changed file, new page or new evidence must reset it. A reread can be legitimate after archival, so call-name repetition alone is not sufficient.

A guard must persist its allowance for replay, give an honest stopped/needs-replan result, and stay within existing recovery authority. It must not suppress fresh reads, fabricate success, retry uncertain effects, or send local/private work to a hosted backup without authorization. Do not build a new agent watchdog as a prerequisite to finishing the present task.

### R3 — Coordination and deadlines are not yet economical for small work

**Priority: high. Type: measured weakness, partly task sizing and model behavior.**

C1097 delivered ten tests and review in 481.831s. C1098 delivered eleven tests in 353.855s, missing its five-minute target. C1106 took 172.92s and 21 planning tool preparations before Run, then exhausted the first workflow's 650s deadline after a useful review but before repair. Four-worker overlap by itself did not yield an accepted result.

Source anchors: `orchestration_workflow.py:309`, `:1400`, `:1526`; `harness_routing.py:1158`; C1090's [mediated CLI profile](2026-10-13-HARNESS-MEDIATED-CLI-PROFILE.md).

**Recommendation:** default to the smallest coherent graph that benefits from delegation. Small code changes normally need one capable worker and one independent review; independent files can be parallelized when the work outweighs coordination cost. Reuse exact returned test receipts and known schemas. Keep one shared review of several outputs when that gives complete coverage.

Plan the whole remaining chain, including one eligible repair and fresh test/review, against observed route latency. Show an honest warning if the declared deadline cannot plausibly cover it; do not silently raise limits. Use existing previews and route profiles, not an extra planning agent. Cache metrics are diagnostic only: C1106's low reported reuse does not prove an AR cache defect or a specific achievable speedup.

### R4 — Failure recovery must reach the user without rediscovering the entire history

**Priority: high. Type: source improvements awaiting integrated qualification.**

C1104/C1105 add deterministic saved-result context after a failed lead summary and isolate optional-note failures from unrelated workflow delivery. C1107 adds bounded links to earlier rounds so a failed repair does not hide a completed rejection. These are targeted corrections, not a reason to build another history database.

Source anchors: `workflow_completion_delivery.py:481`, `:572`; `orchestrator_application_services.py:448`. See [C1105](2026-10-13-HARNESS-RESULT-DELIVERY-ISOLATION-C1105.md) and [C1107](2026-10-13-HARNESS-VERIFICATION-AND-REVIEW-HANDOFF-C1107.md).

**Recommendation:** qualify the composed path once: exact accepted output remains visible when the final model call fails, a later authorized continuation sees the relevant review, and a restart neither loses nor duplicates completion. Keep terminal state authoritative and notes best-effort. A historical approval must never approve newly edited files.

Provider failures also need bounded phase observations: local launch/setup, first supported protocol event, last observable activity, timeout/cancel and confirmed cleanup. Existing adapters already check deadlines and child/pipe errors frequently; a long observer window is not proof that there are no checks. No arbitrary stderr, credentials or hidden reasoning is needed, and missing activity is not evidence of a particular cause.

### R5 — Dynamic protection is implemented; dynamic optimization is only partly integrated

**Priority: medium. Type: confirmed integration and measurement boundary.**

Host headroom, Windows/guest pressure and per-generation admission recovery are active. `AdaptiveResourceConcurrencyController` can use qualified throughput/quality data, but the ordinary durable-operation caller does not supply it. The scheduler's optional mechanism is not a production-wide optimizer.

Source anchors: `host_resource_pressure.py:1`, `:31`; `resource_concurrency_tuning.py:395`; `global_work_scheduler.py:547`; `durable_operation_graph.py:996`. The prior deep audit also traced fleet admission at `inference_model_fleet.py:2404`.

**Recommendation:** first recommend from a few measured profiles, tied to model/engine/context/workload and hardware. Compare useful accepted work at one, two and, only if worthwhile, four sequences. Start with the best-supported dense 27B profile. Small models remain eligible for the narrow tasks they have actually passed.

Choose less concurrency when it wins quality-adjusted throughput. A 16K request slot is not a 64K request because the server has four slots. Keep GPU/RAM/CPU/host-commit limits authoritative, preserve foreground work, and drain rather than kill unrelated workloads. Do not add autonomous optimizer wiring until measurements justify it. Fixed recommendations must invalidate when the relevant profile changes.

### R6 — Context planning must retain useful evidence, not merely fit an initial prompt

**Priority: medium. Type: known implementation limit; causality must stay narrow.**

Generic compatible routes still use a conservative byte estimate; LM Studio's qualified rendered-prompt count is a separate capability. Preview cannot know future dependency results. C1107's extra-room counterfactual retained more results but did not establish a successful model response; it was not a faithful smaller-reply replay for every later turn.

Source anchors: `model_request_context.py:94`; `model_provider.py:884`; `mediated_model_tools.py:1048`, `:1079`; `orchestration_workflow.py:309`.

**Recommendation:** size the job and working set before trying to fit a whole repository into a small slot. Retain the current task, grant, current-source/test identity and needed pages; use exact recall for colder evidence. Qualify an exact counter only for a backend/template that can count the request actually sent, with the conservative fallback on failure. Never assume a reasoning model's tiny last answer justifies permanently shrinking every future reply.

An exact counter can recover usable capacity, but it is not the first fix for a verifier that already sees its command. Preserve old saved context/catalog policies when new behavior is introduced.

### R7 — Strong review provenance needs broader task evidence

**Priority: medium. Type: qualification and supported-scope boundary.**

The reviewer correctly found defects outside frozen tests and refused stale verification. That is valuable evidence. Most accepted exercises nevertheless use small prepared files and interfaces. Ordinary workspace tests accept Python/Bash commands with 1–30s timeout; their 384 MiB resource request is an admission claim, not a measured memory ceiling for arbitrary tests.

Source anchors: `workspace_commands.py:381`, `:503`; `orchestration_workflow.py:1488`. C1106's operator-side 21+3 passing checks do not become an AR test receipt.

**Recommendation:** use one representative project with normal discovery and fixed independent acceptance criteria, plus a subtle seeded review error under neutral names. Let it exercise reviewer suggestions, selective repair and the final receipt once. If a real project needs a longer or different test runtime, extend the existing exact command contract deliberately as its own scoped change; do not call it already supported or enlarge every default.

Preserve line endings in generated edits where required. The C1106 CRLF-to-LF changes are a delivery-quality shortcoming, separate from algorithm correctness.

### R8 — Learning is safely gated but has not earned a benefit

**Priority: medium, after completion/efficiency. Type: outcome gap.**

`capture_candidate` explicitly reports no qualification or activation. Existing qualification joins historical failures to a held-out gate; publication needs independent evidence, and canary/rollback already exist. The exact-gate fix in C1104 strengthens this; it does not establish useful learning.

Source anchors: `workflow_skill_candidates.py:18`, `:117`; `benchmarked_learning.py:58`; `agent_skill_packages.py:828`; `learned_artifact_authority.py:622`, `:811`.

**Recommendation:** capture only a recurring procedure worth reusing, then compare with/without it on a different task under the same route and budget. A good candidate could concern exact source/test/review handoff, but it must generalize beyond this fixture. Require retained correctness and materially less work or fewer errors. If it ties or adds overhead, keep it inactive and stop that experiment. Do not add another memory system or call ordinary task completion learning.

## Ordered implementation blocks for later authorization

This audit authorizes no implementation. The blocks below are a proposed continuation; several ratings share the same work.

| Block | Smallest useful scope | Completion evidence | Stop rule |
|---|---|---|---|
| **A. Close the exact completion gap** | Preserve the repaired C1106 copy; qualify test-only continuation, exact review and delivery. Add the explicit authorized verification step if needed to remove model indecision. Use the existing delivery/history fixes. | Fresh AR test receipt bound to unchanged current source; independent approval; final user-visible result. Exercise failure/restart boundaries with a focused deterministic check. | At most one justified live continuation per material change. If still blocked, classify the specific missing behavior; no full rewrite or blind retry. Old workflows stay blocked in history. |
| **B. Make small work economical** | Compact worker/reviewer graphs, reuse receipts/schemas, budget repair time, record phase cost. Add repeated-read handling only where observed after A. | One fresh compact coding task through the UI, no operator rescue, correct repair/review/delivery. Report warm elapsed and useful calls; retain the existing 300s small-task target as a target, not a retrospective pass. | One baseline and one materially changed comparison; no serial prompt hunting. If provider latency dominates, report that boundary separately. |
| **C. Qualify model/resource profiles** | Dense 27B baseline, a narrow smaller-worker lane, bounded sequence/context comparison and recommendations; preserve adapter-specific behavior. | Correct delivered work under the chosen profile, actual overlap where useful, responsive foreground, finite cancellation and zero owned leftovers. | Stop a weak model/task pairing after a diagnostic failure without a material remedy. Do not sweep every engine, model, quant and context combination. |
| **D. Earn one useful skill** | Existing candidate → held-out comparison → qualification/canary/publication only if it helps. | A distinct task gains quality or reduced work without permission changes or hidden extra help; rollback remains available. | No beneficial candidate means a documented limitation, not more speculative learning code. |
| **E. Close the supported-scope evidence** | Reuse prior good evidence; run only missing normal-UI, steering, subtle-review, restart/delivery and materially changed connector checks. Record source-versus-installed scope. | One coherent acceptance packet with exact versions, task assistance, outcomes, costs and cleanup; meaningful final user experience. | No app distro build as part of this proposal. Installed/native and other-hardware claims remain pending until separately authorized/qualified. |

The test-only continuation in A can rescue valuable existing work. Only a fresh unassisted request later establishes improved one-request autonomy. Do not combine operator checks, rescued runs and separate test selections into an invented all-green product result.

## Lean acceptance and self-audit rules

1. Freeze requirements, expected failure cases and budgets before calling models. Prefer a small useful task with independent acceptance over a large synthetic suite.
2. For each production change, run its meaningful regression and adjacent execution/recovery boundary once on final bytes. Keep saved-policy compatibility checks where catalogs, prompts or replay semantics change. Do not rerun successful unrelated suites.
3. Cover direct answer, necessary clarification, compact coding completion, selective repair/steering, and source-based research by reusing existing evidence where unaffected. Repeat only the missing or changed boundary. Unknown-source research delivery is still narrower than broad web-research reliability.
4. Test cancellation/restart/effect replay deterministically before spending a model call. Use the ordinary public Run path and UI for the integrated qualification; capture screenshots only where visual behavior needs proof.
5. Record cold setup separately from warm task time. Count planning/review tokens and latency, not just worker decoding. Do not label parallel overlap a causal speedup; control task, model and environment for a comparison.
6. Keep user steering, permissions, privacy, author/reviewer identity and action budgets unchanged by recovery. No fallback after uncertain effects merely because the model is stuck.
7. Self-audit after each material block: authority, replay, final source/test identity, resource cleanup, old-session compatibility, evidence wording. Retain failed results and stop investigating unrelated creative/runtime backlog.
8. Prefer small bounded evidence exports with the needed history proof. Do not duplicate entire historical packets merely to record another rating update.

## Relationship to side_auditor research and competition

The [findings map](side_auditor/FINDINGS_MAP.md) is a research crosswalk, not a current open-ticket list. The [active roadmap](docs/reports/audits/2026-09-26-four-donor/HARNESS-ACTIVE-ROADMAP.md) and [C1107 boundary map](2026-10-13-HARNESS-CURRENT-PROVEN-BOUNDARIES.md) supersede old status paragraphs. The dated map's archive, steering, tasklist, review, recovery and learning themes are represented in blocks A–E; unrelated self-build/delivery expansion is outside this harness audit.

The saved paper review supports testing bounded primitives, compact observations and task-specific decomposition. It does not prove that published results transfer to quantized 16K local workers: the cited small-model study used different hardware/context, and token savings in another study also came with lower quality. This audit did not newly verify external repositories, papers or current competitor releases.

AR's strongest evidenced differentiators are explicit authority, exact review/test provenance, durable history and mixed-provider/local execution. Its exposed weaknesses are completion efficiency, predictable small-context behavior, proof of adaptive optimization and earned learning. A matched task portfolio would be needed before claiming superiority over Pi, Hermes, Codex or any other harness. GitHub adoption also needs delivery, documentation and real users; it is not a capability score this code audit can certify.

**Recommended next action after this read-only audit: block A, then B.** Those improve the largest number of ratings with the least unrelated work. Keep the ratings unchanged until the corresponding acceptance evidence exists.
