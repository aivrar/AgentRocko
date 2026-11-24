# C1150: preserve useful planning-tool order

## Problem and change

C1149's six planning schema lookups were legitimate: every requested tool was absent from that specific provider-visible page, even when it had appeared earlier. A no-model probe with the full current catalog and the recorded user prompt reproduces the initial page's tool IDs. The previous preference score lost its intended order when incidental keyword matches outweighed the one-point differences between ranks. Agent creation was hidden behind later workflow tools.

New chat runs with nonempty validated preferences now save `ordered_tool_preferences: 1`. Selection honors that saved order before incidental keyword matches. Explicitly named current tools and initial self-inspection retain precedence; required and promoted schemas keep their existing behavior. Worker/reviewer selection and native-owned tool surfaces do not get this flag. Policies without the flag use the old selector.

For a canonical granted workspace task, the existing optional hints now start with file listing, file reading, route inventory, agent creation and preview, followed by workflow creation and Run. Successful tool use consumes preferences as before. No prompt parsing creates authority: the existing validated grant context determines whether those hints apply.

This is a discovery correction, not a bundled action or a larger prompt budget. The 32 KiB optional page, real context limit, answer reserve, tool count and action checks are unchanged. Large schemas can still require discovery when the page cannot hold them. Ordinary chats keep their actual recent tools, now in saved recency order; explicit current tool names can override those hints.

## Verification and self-audit

All **39 targeted cases pass on final source bytes**. Coverage includes the full current catalog and actual C1149 user text, 8K/16K degradation, explicit steering, current-scope filtering, no authority from preferences, strict saved-marker validation, worker exclusion, old-policy replay, completion discovery and workspace preferences. The new full-catalog regression fails on the original source because agent creation is absent.

An additional no-provider comparison invokes the saved original selector and the final selector with the flag absent: all **12 combinations** of context, preferences and promoted workflow schema match exactly, including refusal results. The pre-change complete-catalog definition hash also remains exact. Tool definitions, routing policy and published API contracts did not change.

Source review verifies unchanged lines byte-for-byte. Only five model-runner methods and the workspace-chat preference helper changed; no resource, execution, approval or handler code changed. The saved marker makes restart behavior explicit and avoids rescanning preferences on an old run.

Two setup mistakes are retained honestly: the first diagnostic omitted a required keyword argument, and two initial validator tests tried to construct an event with a deliberately mismatched integrity hash. Those failed before the intended probe; the validator fixture was corrected without changing product integrity checks. The real missing-create regression is separate and reproduced before the source fix.

## Research and limits

The approach is consistent with keeping frequently needed tools available while deferring less relevant tools. Hermes documents this tradeoff and warns that retrieval itself can be difficult for smaller models ([primary tool-search documentation](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/tool-search.md)). Anthropic similarly describes retaining a stable core and discovering deferred tools as needed ([primary engineering article](https://www.anthropic.com/engineering/advanced-tool-use)). These references inform the bounded approach; no provider-specific cache scheme or generic dispatch bridge was added.

No model calls, app launch, downloads or builds were needed for this fix. There is **no live speedup or rating increase claimed**. C1149 remains the latest completed UI evidence. The next distinct qualification will exercise task-list coordination with more than one local worker instead of repeating the finished helper task.

Evidence: `artifacts/maintenance/harness-planning-page-20261014/manifest.json`, `final-tests.txt/json`, `final-self-audit.json`, `probe.json`, originals and source diff. Shadow C183's progress mail was read whole and archived; its full C1149 review is pending. The C182 report/addendum acknowledgment is already matched.
