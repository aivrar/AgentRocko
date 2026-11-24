# AR harness: deep audit of the remaining weaknesses

Audit checkpoint C1103. Production baseline C1102. Requested 2026-10-13.

AR has demonstrated useful, independently reviewed autonomous work. Its largest remaining weakness is the cost and fragility of getting from a request to a delivered result. More engine options or more agent slots will not, by themselves, remove that overhead.

This audit establishes one reproducible test defect, several confirmed product limitations, and important qualification gaps. It does **not** establish a new production permission bypass, unsafe automatic replay, broken cache implementation, or a cause for the two latest CLI timeouts. No production code or production tests were changed.

## Priorities

Priority describes the next engineering payoff, not a claim that every row is a software defect.

| ID | Priority | Finding | Classification |
|---|---|---|---|
| W1 | High | Final reporting still depends on another successful lead-model call | Reproduced reliability/UX limitation |
| W2 | High | Small coding tasks pay substantial planning, delegation and review overhead | Measured efficiency weakness |
| W3 | High | CLI failures are bounded but insufficiently diagnosed | Observability and qualification gap |
| W4 | Medium | Four loaded 16K slots have not completed useful four-way work | Qualification gap, not a Qwen failure |
| W5 | Medium | Resource protection is connected; quality/throughput-based concurrency selection is not | Confirmed integration boundary |
| W6 | Medium | Small-context local routes still depend on a conservative byte estimate | Confirmed implementation limitation |
| W7 | Medium | Independent approval and passing small fixtures do not establish broad task correctness | Quality/qualification limitation |
| W8 | Medium | Skill storage and promotion infrastructure have no earned general learning benefit yet | Qualification gap |
| W9 | Low | Windows CLI tests can fail or miss cleanup observations because their child collector is POSIX-specific | Reproduced test defect |

## W1 — Accepted work can outlive a failed final report

**Source:** `src/agent_rocko/workflow_completion_delivery.py:22`, `:198`, `:534`, `:604`.

The dispatcher treats `failed` and `indeterminate` as terminal delivery states. A saved provider timeout stops the final lead response; a later delivery scan does not try it again. The approval Resume path accepts waiting-for-approval requests, not failed notifications.

Two new offline probes used the real workflow/delivery controllers with an in-process deterministic provider. They completed and accepted the child work, then injected a timeout only in the final lead call. Results:

- The child workflow remained accepted and its rounds stayed unchanged.
- Delivery became `failed / provider_timeout`.
- A second delivery call did not execute the model again.
- The approval Resume path refused the failed notification.

This is an appropriate replay-safety boundary. It avoids duplicating completed work or assuming an ambiguous model turn had no effects. It is also a user-experience weakness: successful work can lack a successful chat report. The historical R15 failed final delivery and assisted recovery are consistent with this boundary. Workflow status/evidence remain accessible; this is not loss of the results.

**Smallest useful improvement:** deliver a bounded, deterministic completion notice containing the exact workflow status and saved output/test/review references even when the model-written summary fails. Clearly distinguish “work accepted” from “summary unavailable.” Do not turn this into a replay of the worker, an automatic restart of a possibly mutating lead turn, or a fabricated summary. An explicit read-only retry of summarization would be a separate, narrowly authorized operation.

**Acceptance:** one injected final-call failure still leaves the user a usable result link and accurate status, with zero extra worker effects and no duplicate notification.

## W2 — Too much coordination for small jobs

**Source:** `orchestrator_fabric.py` workload normalization/projection; `harness_routing.py:1498`; `workspace_commands.py:586`. Evidence: C1097 and C1098 saved event exports.

I independently re-read and SHA-checked all 42 saved model-result blobs from these two successful exercises, counted prepared tools, and recomputed timing from the saved user/Run/final events:

| Result | C1097: two local helpers | C1098: bounded-memory follow-up |
|---|---:|---:|
| User event to final chat | 481.831 s | 353.855 s |
| User event to durable Run record | 131.221 s | 71.909 s |
| Model calls | 26 | 16 |
| Tool calls | 50 | 29 |
| Tools prepared before durable Run | 22, including Run itself | 11, including Run itself |
| Sum of reported input tokens | 510,424 | 375,091 |

The existing reports use the Run invocation timestamp instead of the later durable Run event: 131.076 / 71.810 seconds and 21 / 10 preceding tools. These are compatible clock/count definitions, not reporting errors. Repeated input contributes to token sums; they are neither unique context size nor a monetary bill. Concurrent call durations must not be added and called wall time.

The work and review were useful. Nevertheless, minutes and dozens of exchanges for two short helpers or one bounded-memory change leave a substantial efficiency gap. C1097's checking worker alone spanned about 124.426 seconds, of which five provider calls summed to 101.245 seconds. The unittest output's 0.001 seconds does not include sandbox preparation and cannot simply be subtracted to claim a 124-second saving.

Not every lookup was redundant. Missing schemas must be discovered; current-source comparisons differ from rereading historical receipts. One concrete redundant operation was reading `test_result` immediately after receiving that same completed run receipt. C1102 clarifies that distinction, but model adoption is not yet demonstrated.

The primary lead does not have the worker's edit authority. Treating it as if it could simply perform the edit itself would misdiagnose the flow and silently widen permissions. Ordinary workflow nodes are model workers/reviewers; a deterministic test-only node is not an existing feature that can merely be switched on.

**Smallest useful improvement:** use a compact coding path with one coherent worker assignment and one independent review when extra decomposition adds no useful concurrency. Reuse already returned receipts and already disclosed schemas. Evaluate a host-run test step only as a separately scoped design retaining exact grants, attempts, deadlines, cancellation and current-source evidence. Avoid another layer of agents or automatic graph rewrites.

**Acceptance:** the next useful small coding job preserves source-matched tests and independent review while reducing planning/model exchanges. One successful sample would qualify that task, not a universal speedup.

## W3 — The CLI timeout cause remains unknown

**Source:** `native_cli_provider.py:334`, `:482`, `:493`, `:1393`, `:1523`; `native_cli_diagnostics.py:142`.

The adapter is not sleeping through the whole observation period. It checks cancellation, deadline, pipe failure, output limits and child exit about every 10 ms, and recognizes specific terminal provider failures. Separate stdin/stdout/stderr threads avoid a synchronous write-before-read deadlock. Managed binary execution is held under a shared release lease. Grok receives a prompt file rather than a large blocking stdin payload.

The latest saved failures are materially different:

- **C1100 / Sol 6.1:** five completed calls and 19 tools, then the sixth call timed out at 120.006 seconds. The timeout had partial start protocol but no terminal answer. No workflow or local inference began.
- **C1101 / Grok:** first call timed out at about 120.003 seconds with zero captured stdout/stderr. No tools or local inference began.

The 120-second ceiling was an operator/test-profile setting, not the adapters' universal default. Historical longer successful Grok calls make deadline calibration worth checking; they do not prove that either current failed call would have completed with more time.

Timeout metadata and owned cleanup are now retained. They still cannot distinguish CLI initialization, authentication/network waiting, upstream queuing or generation for a silent call. A request hash does not reconstruct its complete serialized prompt. Host pipe arrival is not true first-token time. The no-model setup comparison ruled out selected configuration/launcher differences, not all environmental causes.

Four selected existing fake-process timeout cases passed in this audit; two Grok protocol controls also passed. These verify local mechanics on Windows, not the real Linux CLIs or their upstream services.

**Smallest useful improvement:** add bounded timing for known local phases and selected public protocol events, preserving missing/truncated values and primary cleanup errors. On the next necessary CLI call, retain the actual binary/profile/options identities and declared deadline along with those observations. Do not collect credentials, arbitrary stderr or hidden model reasoning. Do not cold-load Qwen just to investigate a hosted lead that has not delegated anything.

**Acceptance:** the next failure can be localized at least to a known local boundary where evidence exists; a quiet upstream interval remains explicitly unknown. No unchanged provider rotation or longer-timer campaign is justified merely to obtain a pass.

## W4 — Loaded capacity is ahead of useful-concurrency proof

**Source:** `inference_model_fleet.py:2378`, `:2409`; saved C1100/C1101 runtime and failure records.

Two concurrent 32K local coding workers have completed useful reviewed work. The four-slot configuration also loaded successfully, with 65,536 total context and 16,384 per request. Both later leads failed before making any local call. Therefore four-way correctness, latency, overlap and resource behavior remain unknown. This is not evidence that Qwen failed at 16K.

More slots divide the context and compete for compute. A slot count is not a quality-adjusted throughput result. The earlier 13.881-second serial versus 7.189-second parallel supplied-source pair is a bounded observed comparison, not a general 1.93x improvement for coding or proof that four is better than two.

**Next qualification:** when four-way worker capacity is independently needed, run one bounded task with four useful lanes, predeclared success and resource criteria, exact tests, review and delivery. If the graph is supplied by the operator, label that assistance; it does not qualify lead planning. Do not spend another roughly 468-second cold preparation merely as a workaround for the CLI failures.

## W5 — Dynamic safety is stronger than dynamic optimization

**Source:** `inference_model_fleet.py:2198`, `:2404`; `resource_concurrency_tuning.py:352`, `:395`; `durable_operation_graph.py:996`; `global_work_scheduler.py:547`.

Local inference uses real headroom checks and per-generation `ResourceAdmissionRecovery`. Measured pressure reduces admission; recovery restores capacity gradually within the configured ceiling. Existing work drains, ownership is retained, and new dispatch remains subject to the resource broker. This is meaningful dynamic resource protection.

The separate `AdaptiveResourceConcurrencyController` can select an admission limit from qualified concurrency, quality and throughput measurements. Ordinary durable-operation admission does not supply that controller or live quality/throughput values. I checked the direct production call sites with AST inspection; neither ordinary operation admission nor the self-build qualification caller supplies one. A targeted constructor search found no production construction of that controller.

Therefore AR should not be described as already choosing the globally best swarm size from verified results per minute. Resource headroom and configured capacity are active; that quality/cost optimizer is an optional mechanism rather than the ordinary integrated policy.

**Smallest useful improvement:** first measure a small number of useful profiles and expose honest recommendations. If automatic selection follows, bind it to the exact model, engine, context, workload class and hardware and keep it below authoritative resource limits. No unmeasured universal optimizer is needed.

## W6 — Exact local prompt capacity is not generally available

**Source:** `model_provider.py:882`; `model_request_context.py:94`; `mediated_model_tools.py:1048`, `:1079`; `orchestration_workflow.py:309`.

The generic OpenAI-compatible adapter advertises no exact rendered-prompt counter and returns `None`. Its fallback estimates input from serialized bytes at roughly three bytes per token, plus reply allowance and 512 tokens of overhead. This is a conservative policy, not the backend tokenizer. LM Studio's separately qualified counting path does not mean every local distro route has equivalent counting.

Fresh-result handling can reduce the reply ceiling to retain complete evidence, with a usable floor; archival preserves exact results instead of silently cutting them. Initial preview includes mandatory host notes and required tool schemas, but cannot include dependency evidence that does not exist yet. Those are strengths and explicit limits, not unconditional “fits” guarantees.

At 16K, the difference between conservative accounting and the actual rendered prompt matters more. It can force earlier archival or a smaller reply allowance. This audit does not establish a percentage error or a live four-slot rollover failure. Neither latest four-slot run reached that code through local inference.

**Smallest useful improvement:** qualify counting only for an exact supported server/template/model path, retaining the current safe fallback. Before adding it, use appropriately scoped assignments and reply ceilings. Never treat shared server context as per-slot context or silently raise the user's ceiling.

## W7 — Review provenance is strong; broad correctness is not proved

**Source:** `orchestration_review.py:69`; `orchestration_workflow.py:1227`; `workspace_commands.py:382`.

Reviews bind to exact plan/output identities, independent model identities and scoped blockers. Current-source test comparison protects against accepting a historical pass after code changes. These checks establish what was reviewed and tested. They cannot establish that every reviewer conclusion is correct. A syntactically valid approval with correct hashes is not itself proof of semantic coverage.

The accepted exercises used small prepared interfaces and frozen tests. That is useful evidence, but it is easier than arbitrary project discovery, dependency setup and long build/test loops. The normal workspace command path is limited to Python/Bash, a 1–30-second command and a fixed 384 MiB resource claim. That last figure is an admission request, not a measurement of every test's consumption. Longer project qualification has other paths and is not proven by these small workspace runs.

The unused C1100 fixture also has two uncovered obligations noted by the shadow auditor: a literal unbounded decimal-size contract but only a 20-digit example, and a moving-window memory promise with only functional checks. No model implementation exists for these lanes, so these are fixture coverage gaps, not generated-code defects. Existing frozen evidence must not be rewritten to hide them.

**Next qualification:** one representative project task and a subtle planted review error, with neutral naming and requirements fixed before execution. Require the smallest necessary source/test evidence. Do not turn every completed task into another broad regression campaign.

## W8 — Capturing a skill is not demonstrated learning

**Source:** `workflow_skill_candidates.py:19`, `:125`; `benchmarked_learning.py:58`; `agent_skill_packages.py:775`, `:819`.

Capture deliberately saves an inert candidate and reports `qualification_performed=False`. Publication requires active, matching learned-artifact evidence and independent publication review; qualification joins held-out evaluation and historical failure replay. Completing a coding task or saving a procedure does not activate a learned skill.

The prior controlled trials did not earn a held-out benefit; some tied while adding tokens. Nothing in the latest accepted coding work changes that conclusion. Safe restraint here is preferable to promoting instructions that add overhead or encode a lucky solution.

**Next qualification:** only after a recurring procedure is identified, compare with/without it on a distinct useful task. Require quality to hold and a measurable reduction in work or errors; otherwise keep it inactive. No new memory/learning framework is indicated.

## W9 — Concrete Windows test-observation defect

**Source:** `tests/foundation/test_native_cli_early_failure.py:23` and `:78`.

The `launches` fixture records a subprocess only when `start_new_session` is truthy. The production launch sets that only on POSIX. On Windows the child executes, but the test collector stays empty.

Reproduction on this Windows host: both `test_recoverable_codex_error_and_quiet_reasoning_can_finish` variants returned the expected `recovered` answer, then failed because `len(launches)` was zero instead of one. The fixture's exit/thread checks also iterate an empty list on that platform. This is a test portability/observation defect, not evidence that model recovery failed.

Two isolated control cases captured the piped child without the POSIX-only condition. Both passed, observing one exited child, all three closed pipes and no remaining child reader/writer threads. The production test file was not edited.

**Small fix:** observe the bounded child using platform-neutral pipe/command criteria. Keep genuinely POSIX containment tests explicitly platform-specific. Do not remove the one-child or cleanup assertions just to make the suite green.

## Hypotheses not promoted to defects

- Fourteen C1097 local calls reported `cache_n=0`. Prompt processing accounts for about 46.1% of summed engine prompt-plus-generation time. This is not 46.1% of user wait, a proven cache bug, or an 80-second promised saving. Exact reusable prefixes, historical slot state and build-specific behavior remain unresolved.
- The managed launch disables host RAM prompt caching/idle-slot saving. That alone does not prove every retained slot KV state is unusable. No cache flag was changed.
- Cold plan/load time is real but compound. It does not isolate storage throughput, establish two uncached physical reads, or justify bypassing model identity checks.
- Whole-process CPU recorded during overlapping requests is not per-request exclusive CPU. Aggregate engine durations do not reveal exact prefill stalls or GPU phase boundaries.
- More timeout headroom, a different lead, more slots, or more instructions might help a case; none is a demonstrated general fix from the latest failures.

## Verification and scope

- Selected source paths: process lifecycle/diagnostics, context selection/preview, workflow planning/recovery/review/delivery, scheduler and local admission, workspace test evidence, and candidate/skill qualification. This is not a whole-repository or installed-app security audit.
- 42 selected model-result blobs were rehashed and independently projected from saved events. Existing full packet seals/catalog comparisons were not repeated.
- New controller probes: **2 passed**.
- Selected existing native tests: **6 passed, 2 failed** for the Windows collector defect above.
- Independent platform-neutral native controls: **2 passed**.
- Total executed here: **10 passed, 2 failed**, without combining them with previous test totals. The original failures remain recorded.
- No live CLI account, hosted API, local model, WSL, UI server or browser was started. Fake local Python child processes were used by the native tests. No build/install/activation or production change occurred.
- The C158 final letter and full linked main report were read and exact-hash acknowledged; the letter was archived. Supporting auditor probes were not read or credited as this audit's work.
- The projection helper initially looked for `tool_id` at the wrong event nesting level and stopped without writing its result; the corrected final helper reads `payload_json.invocation.tool_id`. No sealed input was changed.

Evidence and reproduction files: [audit packet](artifacts/maintenance/harness-weakness-deep-audit-20261013/README.md).

## Recommended next slice

1. Correct the Windows test observation defect.
2. Make completed work reliably visible even if the model-written final report fails.
3. Add the smallest safe CLI phase observations needed to distinguish local setup from an unknown silent interval; keep original failures and deadlines honest.
4. Reduce small-task coordination using existing authority boundaries and returned evidence. Measure it on one useful task.
5. Then qualify four-way local work at 16K and choose concurrency from useful throughput and quality. Defer cache changes or learned-skill promotion until the evidence identifies a real benefit.

No broader autonomy, multi-machine portability, competitor leadership or 10/10 rating is earned by this audit alone.
