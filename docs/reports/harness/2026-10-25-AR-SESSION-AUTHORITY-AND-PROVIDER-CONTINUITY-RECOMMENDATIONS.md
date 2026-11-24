# AR conversation authority and provider continuity

2026-10-25. Read-only follow-up to the [master audit](2026-10-25-MASTER-ORCHESTRATOR-CONTEXT-AND-CLI-AUDIT.md). The user requested architecture recommendations for the master, suborchestrators and their workers, including the previously identified efficiency gaps. This document recommends changes; it does not claim they have been implemented.

## Recommended decision

**Keep one authoritative AR history for each agent. Treat a CLI conversation as disposable execution state, and treat caches as a separate performance mechanism.** Switching away from a CLI and later returning should reconstruct the latest authorized AR working context. It should not revive the CLI's older view of the conversation.

This is substantially the current mediated design. AR starts fresh Codex/Grok calls and supplies context; it does not resume their saved conversations. Claude SDK similarly does not continue its previous conversation. No wholesale architecture replacement is needed.

AR owns the full saved record, but the model does not receive that full record on every call. It receives selected history, current instructions, relevant memory/evidence and the present task, fitted to the destination. Retaining a message and including it in active context are different things. Hidden provider reasoning is not a portable substitute for a task record.

## Three distinct kinds of state

| State | Owner and purpose | On a model switch |
| --- | --- | --- |
| Conversation, tasks, permissions, tool results and archive | AR; the durable record of what was requested, authorized, done and observed | Keep it. Preserve agent identity and current permissions. |
| Working context | AR builds a bounded view for the selected task/model | Rebuild for the new destination. Keep current objectives, constraints, unfinished work and exact result references. |
| Provider connection, native thread, prompt/KV cache and redundant native transcripts | Adapter/engine; execution and performance details | Reuse only when compatible and useful. Discarding them must not lose AR task progress or permissions. |

The complete journal is not all one prompt, and the third layer must not quietly introduce another memory authority. Authentication is separate from all three; clearing redundant transcripts must never sign the user out.

## What each role should retain

| Role | Useful continuing state | What to give it at dispatch |
| --- | --- | --- |
| Main Rocko orchestrator | Its own conversation, user preferences/constraints, active objectives, delegated work and completion records | Relevant master context and current resource/pool status |
| Independent suborchestrator | Its own conversation, assigned objective, task list, steering, child results and unresolved work | Explicit assignment, permitted project/source material and accepted messages |
| Worker | Its own assignment/execution record, progress, output and repair evidence; continuing specialist memory only when deliberately retained | Task brief, required dependencies, relevant workspace/evidence and authorized tools |
| Reviewer | Its own review record and criteria | Acceptance criteria, exact candidate/test evidence, relevant steering and independent model identity |

Existing capsules already carry distinct `SessionIdentity` values. Chat in a suborchestrator uses its own session. Ordinary workflow model dispatch is more focused: `_recursive_model_request` builds an assignment with bounded system context and permitted recall, rather than automatically replaying a whole interactive chat. Execution results are durably recorded under that capsule's operation. Therefore, saying that every worker has an endlessly growing chat just like the master would be misleading.

Relevant existing code:

- `orchestrator_fabric.py::_capsule_session`, capsule creation and `chat`: per-agent identity and conversation ownership.
- `orchestrator_fabric.py` recursive dispatch around lines 6930-7050: assignment/dependency evidence, accepted steering, capsule-specific system context and model selection.
- `model_harness_runtime.py::_recursive_model_request` / `execute_borrowed_role`: task request construction, captured recall and durable exact-input/replay checks.
- `orchestrator_fabric.py::_chat_memory_context`: own opted-in notes and explicitly granted sources; archive recall still checks content permission.
- `capsule_memory.py`: existing bounded notes/knowledge/episode store, not an unrestricted second chat.

Independent sessions are useful. Shared infrastructure is also useful: model weights, admitted engine slots, routing services and public static instruction prefixes can be reused without handing agents one another's private conversations. Cooperation should transfer assignments, results, exact artifacts or granted shared notes. Shared notes are data, not new tool permissions. A shared project directory alone must not imply shared private chat history.

For a repeated review, include earlier relevant findings and what changed; do not force the reviewer to rediscover a known defect. Still revalidate the actual candidate and current evidence. A saved verdict is not proof that a later revision passes.

## Switching and returning

Example: Grok works on a project, the user selects Sol, and Sol changes the plan. Selecting Grok again should give Grok AR's current plan and observed work, including the intervening changes. There is no need to resume Grok's stale pre-Sol conversation.

Keep the current next-request switching rule. A selected future model must not retarget a running or approval-paused request, reinterpret a pending tool call, or replay a completed effect. Distinguish a user's next-request selection from an explicit, host-controlled recovery attempt after a terminal provider failure. Recovery needs current saved evidence and permission checks; an uncertain effect must be reconciled before retrying it elsewhere.

After a crash, reconstruct the task from AR records. If a provider cache is gone, the next request may be slower; it should not forget which jobs already ran. Selecting a model with less context must produce a smaller working view or a clear capacity explanation, not silently drop mandatory constraints. Returning to a larger model may justify retrieving more AR evidence, but does not require restoring an old native CLI thread.

## When native CLI continuity can help

A continuing native thread can avoid some initialization and retain provider-side conversational state. A warm connection can avoid transport setup. Prompt caching can reduce repeated prefix processing. These benefits are distinct; none establishes that AR needs a second enduring conversation.

Keep the present stateless mediated path as the default. First measure stable-prefix reuse and transport overhead. If a persistent transport later provides a worthwhile improvement, its thread should be a replaceable copy of the current AR view, scoped to the agent and route. It must not append the entire AR history to the old thread on every step.

Do not implement a complicated native-thread synchronization system merely to pursue cache hits. If such a mode is justified later, it needs evidence that its applied AR revision, model, role, tool contract and current permissions still match. A mismatch requires a fresh view. Reconstructing from AR must remain the reliable fallback. Cache/thread identifiers are not authority grants or an OS isolation boundary.

A separately offered mode that delegates an entire task to a CLI's native tools could reasonably use that CLI's task session. That is a different execution mode with its own accounting and controls; it should not be introduced silently into the existing AR-mediated path.

## Gaps confirmed or refined in this follow-up

### 1. Explicitly enforce the memory boundary

AR's Grok command has no `--no-memory` and its managed environment has no `GROK_MEMORY=0`. Its project MCP configuration contains no memory setting. Upstream documents optional cross-session memory, disabled by default, with local and managed settings capable of enabling it.

The live worker and reviewer Grok profiles have no explicit `memory.enabled` / `memory_v2.enabled` boolean in their user configs and no `memory/` directory. **This is a missing explicit guard, not evidence that Grok remembered or leaked another agent's history.** Only selected boolean settings and directory metadata were inspected; no memory content or credentials were read.

Recommend explicitly disabling native cross-session memory in AR-managed mediated Grok calls, using the installed version's supported control. Prefer its authoritative disable flag rather than assuming a legacy environment setting covers every new memory implementation. Check version capability before changing flags. Codex's ignored user config and Claude's existing automatic-memory disable should remain in place; verify each adapter's supported behavior rather than relying on a generic switch.

Do this in AR-owned execution profiles. Do not change a user's independently used CLI or erase their personal memories.

### 2. Measure and improve prefix reuse without guessing

The prior audit matched all 14 Codex model steps in the latest completed master Canvas task: 928507 reported input tokens, 4352 reported cached input tokens, about **0.47% cache reuse**. The task did perform legitimate inspection and interactions. This is a performance target, not proof of 14 pointless retries or a measured bill.

AR already serializes its CLI envelope deterministically (`sort_keys=True`), so "make JSON deterministic" alone is not a new fix. Investigate where changing content first enters the actual request, changing tool/schema selection, native framing, cache eligibility/lifetime and any provider-reported diagnostics. Keep stable instructions first and changing task observations later where the adapter permits that without changing authority semantics. Preserve role distinctions when the transport supports them; do not casually rewrite the mediated protocol.

A specific hypothesis deserves the first comparison: `_execute_pinned` serializes the AR message array into one prompt payload and passes it through CLI stdin or a prompt file. Those embedded AR message boundaries are not themselves native API message boundaries. Current OpenAI implicit caching searches eligible message endings; a changing single-prompt wrapper may therefore prevent reuse of a long unchanged internal history prefix. The actual CLI-rendered provider request was not captured, so this is a source-supported hypothesis, not a proven root cause or a claim that every CLI uses identical framing. An adapter that preserves reusable message/block boundaries could help if supported. Do not switch the user to separately billed API access as an incidental optimization.

Official OpenAI documentation adds an important qualification: GPT-5.6 and later use automatic cache routing; `prompt_cache_key` is not required to optimize routing. A stable cache key is therefore **not an established cure for this GPT6.1 Sol trace**. HTTP API cache controls also cannot be assumed to be available through Codex CLI. Record the adapter's actual supported controls and measure them.

Use a short, same-model, fixed-input comparison to establish a cause before adopting persistent native conversations. Track first-call versus warm latency, input/cached tokens and correct output. If a small trial finds no useful improvement, record it and move on. Do not broaden tool access, expose every schema or retain irrelevant private history just to increase the cache percentage.

### 3. Unify effective context and working-history policy

Current explicit Sol/Grok routes and generic CLI routes have different configured budgets (262144, 131072 and generic 32768). Those settings are not independently negotiated CLI limits. Unknown model identities remain `configured-default` in some older records. They must stay visibly unknown until actually resolved.

Use one effective budget calculation wherever the master or a child dispatches: trusted available model/provider/loaded-sequence limit, narrowed by a user's cap and applicable route limits, then reserving native framing, tools, output and reasoning where applicable. Token counts are exact only when the actual tokenizer/provider reports them; otherwise retain a conservative estimate and its provenance. A rate or monetary quota is a separate constraint, not a smaller context window.

Local context must reflect the actual loaded engine and its slot/sequence allocation semantics, not simply divide a model's advertised maximum by the number of agents. Larger hosted windows should be usable when the task benefits from them, without filling every request automatically.

The default history projector still caps history at 256KiB and targets 192KiB working history. This bounds latency and cost but is not a fully task-adaptive policy. Reuse existing objectives/constraints, task state, checkpoint and archive mechanisms to assemble an appropriate brief. Do not add another parallel memory database. Check large-to-small-to-large switching: a smaller projection must never delete the canonical record or permanently make required work unreachable. A larger route should be able to retrieve relevant omitted evidence.

### 4. Bound redundant native storage

Prior metadata measurements found about **2.95GB** across Grok session files and logs in shared worker/reviewer profiles. This includes child/development work and cannot all be attributed to the master. Those saved native transcripts are not AR's switch-back memory.

Prefer a supported no-persistence control when available, otherwise prune only closed AR-owned redundant session/diagnostic files under an age/size policy. Preserve authentication, configuration, active processes, canonical AR archives and required incident evidence. Do not recursively delete a CLI home or follow links. Keep compact recent diagnostics and last-failure details; storage cleanup must not erase the only account of an unresolved result.

### 5. Make the design visible to the user

Reuse one readable status view for the master and children:

- Current active request's model/reasoning and next-request selection, shown separately when different.
- Available/effective context, source of the limit, measured versus estimated input, and response reserve.
- Working history/checkpoint age, current task brief and whether archive recall supplied additional evidence.
- Reported cache reuse and latency, with unknown counters explicitly unknown.
- Provider state reset/rebuilt reason when relevant; normal users should not manage native session IDs.

The user should switch models once and keep working. No manual restoration of an old CLI conversation should be required.

## Recommended implementation order

1. Enforce the explicit native-memory boundary and preserve current request pins and replay protection.
2. Run one bounded cache/prefix comparison; fix any demonstrated request-layout or transport issue. Avoid a speculative persistent-thread rewrite.
3. Align model identity, budget provenance and the master/child effective-context calculation; exercise large/small route transitions.
4. Add idle-safe retention for redundant AR-owned native files.
5. Expose the context/model/cache status through existing diagnostics, and tune working briefs using the existing task/archive stores.

Use the same underlying rules for all capsules. Change task-specific content and budgets by role; do not create a separate session framework for every level of the hierarchy.

## Focused acceptance cases for that implementation

| Case | Required result |
| --- | --- |
| Grok -> Sol/hosted -> Grok with an intervening plan change | Returned Grok receives current AR decisions; no native resume of stale history |
| Two independent coordinators share a CLI profile/model server | Only authorized task/context material is included; native cross-session recall is explicitly disabled |
| Small-context worker and larger-context coordinator | Both fit their actual available budgets; worker does not receive the full master archive |
| Large -> small -> large context transition | Required constraints/jobs survive; relevant omitted evidence can be recalled from AR |
| Model change during approval or an active turn | Existing request keeps its pin; only the future request uses the selection |
| Crash/retry after an observed effect | Saved result is used or uncertain execution is reconciled; no blind duplicated effect |
| Cache miss or deleted redundant native transcript | Task continuity remains correct; a slower call is acceptable |
| Retention during active CLI work | Active/auth/canonical files survive; cleanup is bounded and reports reclaimed space |
| One controlled warm-prefix trial | Cache/latency counters and correctness are recorded; absence of benefit is reported honestly |

These are proposed checks, not newly passed live experiments. Reuse the existing 54 master/context checks and previous isolation checks; add only missing behavior tests and one bounded live comparison when implementing.

## Evidence and official references

New packet: `artifacts/maintenance/master-session-architecture-20261025/BOUNDARY-METADATA.json`, collected by `read_boundaries.py`. Six reviewed project files match the installed source copy. Master sequence3423 and its head remain unchanged. No product source changes, live model calls, restarts, credential reads, cleanup of live state or auditor contact occurred.

The prior packet remains the source for the eight explicit model identities, unresolved historical default labels, last-turn timing/token/cache counters, configured route budgets and redundant Grok storage size. These historical measurements were not rerun or relabeled as new benchmarks.

- [Official OpenAI documentation: cache location and keys](https://developers.openai.com/api/docs/guides/prompt-caching#cache-location).
- [Official OpenAI documentation: prompt-cache diagnostics](https://developers.openai.com/api/docs/guides/prompt-caching/diagnostics#how-it-works).
- [Official OpenAI documentation: Codex scripted execution](https://learn.chatgpt.com/docs/developer-commands#codex-exec).
- [Grok CLI reference](https://docs.x.ai/build/cli/reference): fresh/resumed sessions and explicit feature disables.
- [Grok settings reference](https://docs.x.ai/build/settings/reference): optional memory defaults.
- [Grok upstream headless guide](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/14-headless-mode.md): fresh headless calls, memory control and file locations.
- [Grok upstream configuration reference](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/26-config-reference.md): legacy/v2 memory controls differ. These upstream capabilities require matching the installed version before use.

The design recommendation is an inference from AR source/state and these provider contracts. It does not claim that native resumption, a particular cache flag or a larger window has already improved AR's measured performance.
