# Main Rocko master: models, context, CLI lifetime and switching

Read-only audit,2026-10-25. Scope: the existing main `rocko` capsule, durable session `capsule-rocko`, captured canonical sequence3423. No chat was sent, model selected, app restarted, source edited, credential read, or auditor contacted. This report separates master responses from child-agent work and from this external coding-assistant conversation.

Evidence: `artifacts/maintenance/master-orchestrator-context-audit-20261025/`. The earlier isolation operation remains closed; this is a new master-focused audit.

## Actual model history

The master has355 user inputs and114 background notification inputs. Of469 started turns,389 have saved assistant responses,58 failed and22 were cancelled. Historical failures/cancellations span earlier development; this is not a current-version reliability benchmark.

| Recorded model | Successful master replies |
| --- | ---: |
| GPT6.1 Sol — `gpt-6.1-sol`, Codex CLI |151|
| GPT4.1 — `openai/gpt-4.1`, OpenRouter |43|
| Grok4.7 — `grok-4.7`, Grok CLI |28|
| GPT4.1 mini — `openai/gpt-4.1-mini`, OpenRouter |12|
| Grok4.6 — `grok-4.6`, Grok CLI |7|
| Gemini2.5 Flash Lite — OpenRouter |3|
| Gemini3.5 Flash Lite — direct Gemini |1|
| DeepSeek Flash — direct DeepSeek |1|
| Codex CLI `configured-default` — actual model unresolved |141|
| Grok CLI `configured-default` — actual model unresolved |2|

Thus **eight explicitly named model identities are confirmed**, with two additional unresolved default-label buckets. There are ten recorded provider/model labels, not proof of ten distinct underlying models. An older default may match a named model, or may have changed over time. Both requested and observed fields preserve the unresolved alias for those143 replies; retroactively inventing a model name would be incorrect. Claude, LM Studio and local models do not appear among this master's recorded response identities, even though they were exercised elsewhere.

The current selection is `model-route:worker`: **GPT6.1 Sol**, with an AR-configured context budget of**262144 tokens**. It is idle, and routing/system-policy checks are current. `NATIVE-SNAPSHOT.json` records this live selection. Actual deployed weight/revision identity behind a provider name is not established by these records.

## How context is handled

AR owns the durable conversation. A model receives a bounded projection of it, not an independent copy of the entire lifetime archive.

1. Canonical user messages, answers, notifications, task permissions and receipts remain in AR's event/archive stores.
2. New chat requests reconstruct verified checkpoint messages plus a recent tail. Forty checkpoint commits exist in this master session.
3. The default history projector has a256KiB hard byte ceiling and a192KiB soft working-history target. It checkpoints early around the soft high-watermark when appropriate. These are conversation-history byte budgets, not the model's token window.
4. The current route's context budget further narrows that projector after reserving system/role instructions, tools, framing and the answer budget. A conservative three-bytes-per-token estimate is used in the host boundary; supported local/provider token-count paths can provide additional checks. It is not a universal exact tokenizer.
5. The full request also includes instructions, selected tool schemas and in-turn results. Tool visibility adapts to available context; omitted tools remain discoverable. During long tool turns, completed exchanges can be replaced with compact archived-result references and exact recall handles. The latest original user input, mandatory authority and unresolved calls are protected.
6. Compaction preserves verified exact-message references, omissions and selected quote memory. Current semantic memory supports up to12 categorized exact quotes, rather than an invented unrestricted narrative. The archive remains available for permission-checked search/recall. Small automatic same-conversation recall is an aid, not a guarantee that every old decision is always in active context.

The latest completed master turn projected**128361 history bytes across70 selected source events** before the larger role/tool envelope. Its final provider result reported**72871 input tokens**, against the currently configured262144-token master budget. The final step was therefore not near that configured ceiling. This is a historical last-response measurement, not a claim that a hypothetical next request has exactly the same size or that the provider independently certified the configured maximum.

Large hosted endpoints may have1M-token settings, but AR does not automatically fill them with the full conversation. Its default history cap remains256KiB. That conservative working policy helps cost/latency, but is not yet a fully task-adaptive large-document/history policy. Smaller destinations receive a smaller projection; insufficient mandatory context fails before inference. This is supported by the route-specific budget checks.

## What the CLI does

In AR's normal mediated path, the CLI supplies one bounded model decision; AR executes its tools and maintains the conversation.

| Adapter | AR behavior |
| --- | --- |
| Codex | Fresh `codex exec --json --ephemeral --ignore-user-config` process. No `resume` path is used. AR supplies its ordered context in the request envelope. |
| Grok | Fresh CLI process with a prompt file, constrained output and guarded native behavior. AR does not pass a resume/session continuation ID. Grok nevertheless leaves its own session/log files on disk. |
| Claude SDK | `continue_conversation=False`, `--no-session-persistence`, restricted tools and automatic native compaction disabled. The SDK's bounded JSON formatter can use an internal extra turn; this is not a continuing user conversation. |
| Hosted HTTP / local HTTP / LM Studio | The selected owner receives the AR-built messages. AR's history remains the continuity authority. Model/KV/prefix cache ownership is separate from the conversation journal. |

Each CLI still has its provider/model's real input limit and built-in framing/instructions. Starting a fresh process does not remove that limit. AR's `context_tokens` values are currently harness/CLI settings, not a negotiation that automatically changes the CLI's own model window. The Codex/Grok command builders do not pass an AR context setting as a native `model_context_window` override. A misconfigured host budget can therefore still meet a stricter provider/CLI limit.

The live UI exposes the provenance: main Sol262144 (`harness_setting`), Grok4.7 routes131072 (`cli_setting`), and generic Codex/Grok/Claude routes32768 (`cli_setting`). That is a real settings consistency/discovery gap, not evidence that every generic CLI model has only a32K capability. Local inference has a distinct per-sequence loaded-context constraint.

## Switching CLI or endpoint

- Selecting a model updates the destination for **future chat requests**. It does not rewrite the conversation or unload/load a model as a side effect.
- A running or approval-paused request remains pinned to its original route and executor metadata, including its recorded context setting. Pending tool calls are not moved to another model. A legacy unpinned unfinished request must finish/cancel before selection changes.
- Most individual CLI model processes have already exited by the time AR waits for a tool approval. AR persists the paused turn; it is not keeping an old CLI brain suspended in memory.
- The next request to another CLI or hosted endpoint gets the current authorized AR projection, fitted to that destination's budget. Visible replies from earlier models can therefore continue to inform the next one. Hidden provider reasoning, caches and native CLI threads are not portable conversation state.
- Switching back creates another fresh bounded CLI call with the current AR context. It does not resume a stale pre-switch Grok/Codex conversation. Old Grok files may remain on disk, but AR does not read them as the master's memory.
- An exact retry of an already completed request returns its saved result; selecting a different provider does not cause that effectful request to be rerun elsewhere. Selecting a future route also preserves current live permissions rather than restoring old grants.

## Measured efficiency and remaining work

### Highest priority: poor reported prefix-cache reuse

The latest master task performed a legitimate Canvas inspection:13 prepared tool calls, including six preview interactions, followed by its answer. Fourteen model decisions are not by themselves proof of wasteful retries. Its measurements were:

| Measurement | Observed |
| --- | ---: |
| User input |268 bytes|
| Model request envelope |208216–245818 bytes|
| Reported input per model call |60889–72871 tokens|
| Cumulative reported input over14 calls |928507 tokens|
| Reported cached input over those same14 calls |4352 tokens|
| Reported cache fraction |**0.4687%**|
| CLI execution/model time summed across calls |126.785 seconds|
| Median per call |6.034 seconds|
| Whole master turn, including tools/host work |170.140 seconds|

All14 cache records matched the exact saved master step IDs. These are provider-reported token counters, not a measured bill or proof that every uncached token had the same processing cost. The root cause is not established: fresh processes alone do not prove cache reuse is impossible. Prefix stability, native thread/cache routing, changing schema/format settings and provider behavior deserve a controlled comparison.

Recommended first implementation focus: establish one stable, provider-compatible cache/transport strategy per AR session/route, keep static instructions and schema order stable, and expose cached versus uncached input. Avoid blindly enabling native CLI resume while still sending the entire AR projection each time: that would accumulate duplicate context and competing compaction histories. A persistent transport/cache key can be investigated while AR remains the canonical authority. Provider-specific benefits must be measured before making it the default.

### High priority: Grok's redundant saved files grow

Metadata-only inspection of the shared worker and reviewer profiles found**30967 files** under `.grok/sessions`, totaling**1515981735 bytes**, plus**1430150356 bytes** of Grok logs. Combined, that is about**2.95GB**. These profile directories include child/development work, so they cannot all be attributed to the master. No credentials or file contents were read and nothing was deleted.

Codex session/archived-session directories were absent in the two inspected profiles, consistent with ephemeral execution. Grok's retained files are not the context AR uses when switching back. Existing `prune_update_logs` handles small CLI updater diagnostics, not these Grok session/log directories. Add explicit idle-safe, age/size-bounded retention of AR-owned redundant Grok records while preserving authentication, active work and AR's canonical archive.

### Next: align and explain the budgets

Resolve explicit model identity when possible, retain a clear unknown state otherwise, and record budget provenance. Unify the generic CLI settings with the selected model's trustworthy capability metadata while preserving user-selected caps and provider/account limits. Surface native-compaction/limit evidence when the provider reports it. Do not silently assume an advertised window is an account's enforceable limit.

### Then: tune the master's working context

Make the working-history target responsive to the task and destination, with clear recent/full/evidence-recall behavior. Protect current objectives, user constraints, unfinished work and exact job references using existing task/receipt state. Do not equate an archived message with something currently visible to a model. Batch independent reads where safe; keep state-dependent actions and approvals ordered.

Expose the active request's pinned model, next-request selection, budget source, actual reported input/output/cache counters, retained-history size and checkpoint/recall status in a readable master-session view. The raw evidence exists, but a user should not need this forensic audit to understand it.

## Validation and conclusion

**54 targeted tests passed**: model selection/pinning/replay, route-specific context sizing, small-context refusals, automatic output reserve, checkpoint integrity/proof reuse, continuing constraints and job references, and bounded permission-checked archive recall. They used isolated state, not the live master. No new external model call was made. Evidence and the test receipt are in the audit packet; source/main session were preserved.

The architecture gives good continuity and controlled model switching. **It is not fully optimized.** The measured cache behavior, Grok duplicate retention, configured-versus-real CLI budgets, and user-facing context diagnostics are the strongest next targets. This audit does not infer that a persistent native CLI session is automatically a better design, nor claim a newly tested live Claude/LM Studio switch in this master.

Official documentation checked through OpenAI Docs: [Codex scripted execution and optional resume](https://learn.chatgpt.com/docs/developer-commands#codex-exec), and [prompt-cache diagnostics](https://developers.openai.com/api/docs/guides/prompt-caching/diagnostics#how-it-works). The latter distinguishes exact-prefix/cache-compatible settings from conversation continuation. AR-specific conclusions above come from its installed state, source and retained evidence.
