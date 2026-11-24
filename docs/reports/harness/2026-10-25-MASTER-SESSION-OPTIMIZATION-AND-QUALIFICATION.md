# Master and child session optimization: implementation and qualification

Date: 2026-10-25. Scope: the main Agent Rocko project and its installed native app. The requested implementation and bounded qualification are complete. Availability and performance limits below remain explicit; this does not certify every provider or engine afresh.

AR remains the authority for each agent's conversation, task state and archive. Switching a model does not restore an older CLI conversation. Current AR context is supplied on each mediated call. Provider caches can accelerate a call, but are not the source of memory or permissions. The same rules apply to the master, child coordinators and workers; their authorized content and budgets differ by assignment.

## Delivered changes

- **Explicit CLI memory boundary.** AR-managed Grok calls use the installed CLI's supported `--no-memory` control and `GROK_MEMORY=0`. No resume/continue thread was added. The installed CLI rejects `--no-session-persistence`, so that flag was not shipped. Codex keeps fresh ephemeral execution; Claude's existing memory controls remain, with offline adapter coverage only in this operation.
- **Codex request layout.** Leading ordered AR system instructions can use a private per-dispatch instructions file. Later system/status, user and tool messages retain their order. Files use unique names, contain no shared configuration changes, and are removed on success/failure. Combined instructions and body still obey the request/context limits. Native sandbox and mediated tool controls remain in place.
- **One effective context calculation.** Chat projection, tool sizing, HTTP/native preflight and route pins use shared limits. A supplied model maximum narrows the configured cap. Unknown CLI maxima stay unknown; a saved 32K cap is not silently increased. Byte-based estimates are labelled estimates until provider/tokenizer measurements exist. Output, host framing, instructions and tool definitions consume room too.
- **Adaptive working history.** Ordinary chats keep the existing bounded history policy. Several large recent inputs can expand the default working selection, within the selected model's room. Explicit custom history caps remain respected. Canonical messages and archive entries are not deleted when a smaller model needs a smaller selection. No second memory database was introduced.
- **Visible Context diagnostics.** Chat > Context separates the next model, pinned running request and last measured chat call. It shows effective budget and source, unconfirmed model maximum, selected history, answer reserve, checkpoint/archive status and known/unknown cached input. Measurements describe a call, not a whole workflow.
- **Idle-only Grok retention.** Shared profile leases protect inference; cleanup skips busy profiles. Bounded batches remove only old regular files in owned native session directories and trim large redundant logs/prompt history. Links, nested/protected/recent sessions, authentication, configuration and AR archives are preserved. This is age/tail retention, not an absolute quota on young/protected data.

Cache measurements use optional `model.usage.observed` diagnostic events. The core saved/public model result serialization is unchanged. An actual pre-change result reader accepted a current result, and the model-execution schema stayed byte-identical to this operation's baseline.

## Live native qualification

The visible EXE app was used through its existing WebView. No Chrome windows or tabs were opened. Native Computer Use was unavailable, so Playwright attached to that existing window. Both launches used Explorer's normal-user token; receipts confirm `elevated=false`.

Two ordinary source-adoption restarts completed, without a rootfs, dependency, release or tester rebuild. The second installed source revision was `93a0db9cca662e224d647e7c4f379d8abe2b6f900ed39937203aa4ce8c5bb6dd`; all 14 changed/new product files matched both installed source and Python/UI runtime copies. The rootfs build identity remained unchanged.

The first native UI attempt exposed a genuine missing served-asset registration for the new Context module. The module was installed but returned 404. It was registered, the recursive UI import-graph tests passed, and the second native run confirmed HTTP 200 and a functioning Context page. Initial cold UI queries also timed out; the final warm reads took approximately 50 ms for overview, 123 ms for model selection and 841 ms for routing. Do not count the first UI attempt as a pass.

A single disposable private child session exercised operator-selected routes using the visible agent controls, model dialog and composer:

| Step | Actual outcome |
| --- | --- |
| Grok 4.7 High, initial choices | Failed before tools with `cli_exit_error`; this route is not qualified by the run. |
| GPT-6.1 Sol, change blue to amber | Correctly preserved G as the guide shortcut and local-only calculations. |
| Gemini 3.5 Flash Lite | Correctly returned amber, G, local after the provider change. |
| Grok 4.6 | Correctly returned the intervening AR decisions. |
| Grok 4.6, update shortcut to H | Correct; completed in about 9.4 seconds. |
| OpenRouter GPT-4.1 Mini, configured 32K, update to J | Rejected with HTTP 402 in about 1.9 seconds; no unchanged retry or funding change. |
| Return to Grok 4.6 | Correctly returned amber, **J**, local from the accepted user history, including the decision whose provider failed. About 7.7 seconds. |

The 32K projection/admission path was exercised, but that provider did not complete inference. Small-context fitting and large/small route behavior also have deterministic tests. These live switches were operator-driven; they do not prove autonomous fallback selection. The failed 4.7 route was not repeatedly retried, and no account or model-access diagnosis is claimed from the generic exit code.

The UI test setup initially omitted the private session's explicit user publish grant and assumed the agent was in the loaded picker list. Those setup failures were not model failures or passes. The app's Open by ID control and one test-scoped grant were used. A later selector setup failure left the route unchanged; the following H update actually ran on Grok 4.6, not OpenRouter. The final screenshot helper also initially assumed Context was already open and was corrected to navigate there explicitly. The table uses the saved actual model results. The temporary publish grant was revoked and the child archived with history preserved.

The master then handled one natural-language read-only AI/context and creative-readiness request. Its canonical submission-to-completion interval was about **62.5 seconds**, with **five Sol model calls and 21 tool calls**; the UI displayed about 68 seconds after its activity refresh. It reported installed creative components, the stopped speech service and no running Comfy instance, and separated those from unverified generation readiness. Two speech status reads returned the expected unavailable-service error. Nothing was installed, downloaded, loaded, rendered, stopped or reconfigured by that request. This is a practical harness/tool regression, not a new creative quality/render qualification.

## Cache findings: benefit is workload-dependent

The four-call governed same-model experiment returned correct results in all calls:

| Layout | Call | Reported input | Cached input | Model latency |
| --- | --- | ---: | ---: | ---: |
| Old envelope | First | 20,967 | 4,224 | 6,036 ms |
| Old envelope | Second | 20,967 | 0 | 3,622 ms |
| Separate instruction prefix | First | 16,835 | 0 | 4,434 ms |
| Separate instruction prefix | Second | 16,835 | 16,640 | 3,826 ms |

The controlled warm prefix achieved **98.84%** cached input, with about 19.7% fewer reported input tokens for this request layout. Four samples do not establish a general latency improvement or a bill reduction.

The simple live Sol continuity reply separately reported 9,856 cached tokens out of 16,380 input. However, the real master's changing tool workflow reported **zero cached tokens across all five calls**, with inputs from 54,901 to 96,584 tokens. Thus ordinary tool-workflow cache efficiency remains an optimization opportunity. No persistent native-thread synchronization system was added to chase that result. The UI honestly displays the observed zero. Comparing this different task with the earlier 14-call Canvas task would not be a controlled speed comparison.

## Verification and cleanup

`TEST-SUMMARY.json` deduplicates cases by class/name and uses the final superseding check for repaired fixtures: **375 distinct Python cases pass**, plus **20 UI tests** and **six Linux retention unittest cases**. This is targeted coverage, not the full repository suite. Covered areas include native/HTTP providers, effective budgets, route pins, adaptive history, exact replay, context continuity, semantic memory, creative/audio paths, offline Claude SDK, served UI and deterministic API contracts. Scoped lint passes. The API contract checks pass, including regeneration comparison.

Three owner-context assertions failed against the pre-change source too. They assumed host feedback was first/system, while the existing current protocol appends user-role host status. The assertions were corrected to inspect that status and retain the actual wire/effect/page budget checks. Original failures and baseline reproduction remain in evidence; final owner checks pass.

The bounded manual retention sweep removed 1,995 old native sessions and **936,990,397 logical bytes**. Protected direct account/configuration metadata was unchanged across that sweep; credentials were not read. Separately, automatic maintenance reduced the large worker/reviewer `agent-rocko.jsonl` logs from roughly 700.6/721.5 MB to roughly 0.52/1.17 MB at the after snapshot. These snapshots and the manual count are separate observations, not a single physical-disk reclamation measurement. Recent or nested protected native data can remain.

Only this operation's verified `E:\AgentRocko-qualification\master-session-optimization` disposable tree was removed: 54,258,657 logical bytes, 2,316 files and 212 links unlinked without following their targets. These are logical removals; the portable VHDX was not compacted. No bulky C: working data was created.

Final state: main window open on Rocko Chat; GPT-6.1 Sol selected with a configured 262,144-token budget; no active model requests, resource leases or cleanup-required leases. Master canonical sequence advanced normally from 3423 to 3429 for the one new request. No release/tester packages were modified, no commits made, and no shadow-auditor contact occurred while the auditor was offline.

## Limits and how the earlier work carries forward

Startup remains slow: the two measured launches took about 221 and 271 seconds. This operation did not resolve cold startup or certify a fresh-machine first install. Exact CLI model maxima are not universally negotiated, and provider counts/usage fields can remain unknown. Grok 4.7 High and the HTTP-402 OpenRouter route need separate provider/access qualification; Claude live use was deliberately skipped until reset.

The prior coding, Canvas, creative, archive, recovery and concurrent-session work remains the baseline. This change uses the existing per-agent event store, workflows, resource broker, effect reconciliation and scoped permissions. It does not replace them or reopen every engine qualification. In particular, it does not turn logical session separation into a full OS sandbox, pool GPUs' VRAM, or prove that every saved endpoint is currently funded.

Relevant earlier references:

- [Session authority recommendations implemented by this operation](2026-10-25-AR-SESSION-AUTHORITY-AND-PROVIDER-CONTINUITY-RECOMMENDATIONS.md).
- [Master context/CLI audit](2026-10-25-MASTER-ORCHESTRATOR-CONTEXT-AND-CLI-AUDIT.md).
- [Concurrent session implementation and qualification](2026-10-25-SESSION-ISOLATION-IMPLEMENTATION-AND-QUALIFICATION.md).
- [Session continuation and closure, including prior live pool overlap](2026-10-25-SESSION-ISOLATION-CONTINUATION-AND-CLOSURE.md).
- [Creative capabilities after-operation report](../history/2026-10-10/2026-10-10-CREATIVE-CAPABILITIES-AFTER-OP-REPORT.md).

## Claude credits

No Claude inference, credit spending, account linking or repository upload occurred. A balance specifically for Claude Code cloud sessions is not established as a general AR Agent SDK/API balance. Anthropic separately documents monthly API credits, including a $100 tier, with eligible API/Agent SDK use after the required Console organization claim. The dollar amount alone does not identify the user's credit pool. Keep the existing subscription login unchanged until the exact credit label and eligibility are known. See the evidence note and [Claude cloud sessions](https://support.claude.com/en/articles/12618689-use-claude-code-in-the-cloud), [monthly API credits](https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-and-team-plans).

## Evidence index

Packet: `artifacts/maintenance/master-session-optimization-20261025/`.

- `FINAL-SOURCE-INVENTORY.json`, `SOURCE-NORMALIZE.json`, `INSTALLED-SOURCE-CHECK.json`: scoped source and installation evidence.
- `TEST-SUMMARY.json` and retained XML checks: final outcomes, overlapping run history and baseline failures.
- `ROLLBACK-READER-CHECK.json`: actual old result reader compatibility.
- `CLI-CONTROLS.json`, `CACHE-TRIAL.json`, `CLAUDE-CREDITS-NOTE.md`: supported controls and limited measurements/research.
- `CONTINUITY-VERIFIED.json`, `CONTINUITY-ARCHIVED.json`, `OBSERVED-*.json`, `SELECTION-*.json`, `LIVE-EVENTS-*.json`: actual native messages, model choices, failures and measured results.
- `RETENTION-PLAN.json`, `RETENTION-APPLIED.json`, `RETENTION-AFTER.json`, `RETENTION-PROTECTED-METADATA.json`, `DISPOSABLE-STATE-CLEANUP.json`: cleanup boundaries and outcomes.
- `master-session-optimization*-native-launch.json` and startup event receipts: normal-user launches and source adoption.
- `NATIVE-FINAL.json`, `NATIVE-PREFLIGHT.json`, `native-context-final-metrics.png`, `native-continuity-final.png`, `native-final-chat.png`: final visible app and idle resources.

Historical audit documents and earlier failed receipts were retained rather than rewritten as passes.
