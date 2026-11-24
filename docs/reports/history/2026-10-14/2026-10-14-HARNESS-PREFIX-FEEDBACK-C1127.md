# C1127: preserve stable task prefixes and measure the real bottlenecks

The renewed harness operation remains active. C1126 finished a bounded exercise,
not the owner's broader request. This checkpoint corrects changing host feedback
at the start of every new mediated model call. It does not yet claim a live speedup.

## What the saved run actually cost

Nine C1123 local Qwen calls used 81,799 prompt and 2,394 completion tokens.
Exact request-ID joins to engine observations account for 91.325 seconds of prompt
processing and 99.070 seconds of generation, against 190.758 seconds of adapter
wall time. All nine observations report zero cached prompt tokens. Aggregate
generation is 24.16 tokens/second; dividing output tokens by the entire call time
would instead give 12.55 and would mislabel prompt processing as slow decoding.

C1123's strict pre-Run lead cost is seven calls, 365,475 reported tokens and
221.528 seconds of summed model latency. Its eighth lead call was after Run.
C1125's strict pre-Run cost is seven calls, 352,208 tokens and 233.968 seconds.
Its five schema lookups plus one discovery-page handler totaled only 0.939 seconds.
Discovery can cause extra model exchanges, but handler time and mixed-purpose
model exchange time must not be conflated. Neither total tokens nor total model
latency proves decoding throughput.

## Repository comparison and source change

Captured primary sources include Hermes, Pi, Cline and llama.cpp. Hermes keeps
changing conversation status out of the system prefix; llama.cpp prefix matching
and hybrid-state checkpoints make early changes a plausible cause of reprocessing.
Pi's small core tools and preservation of recent exchanges also fit AR's goals.
The comparison and exact captured source hashes are in the evidence packet.
These are design references, not evidence that AR beats those projects.

New mediated runs save feedback version 5 and `tail_status` placement. Their
original system messages are merged into one stable initial message. The transient,
clearly labelled status comes after the current evidence, in a user-role message
explicitly described as not a new user request. Status is not persisted as task
history and is excluded from relevance ranking: tool selection still uses the
actual user request. Recovery notices retain that placement.

Permissions and time/turn/action limits remain enforced by the existing host.
The last turn still cannot execute tools. No cache RAM, concurrency, context limit,
route identity, routing policy, canonical tool definition or authority is changed.
Old saved feedback versions and old message placements retain their exact layout;
inconsistent saved version/placement pairs refuse before calling a provider.
Runtime and planning preview use the same status serializer for byte budgeting.

## Verification and limits

The two new behavioral regressions fail on the original source and pass after the
change. Final-byte Windows coverage is **275 distinct passing cases**, with two
Linux-only cases skipped there. Those two native CLI disclosure/approval-resume
cases subsequently pass on Linux using existing copied pure-Python test packages;
there was no package install, download, model call or app build.

Coverage includes exact old feedback bytes, old interrupted replay, effect
deduplication, pending approvals, empty-answer recovery, final-turn enforcement,
current-task tool ranking, required workspace tools, fresh-result retention and
preview/runtime capacity agreement. Four old assertions expected tool output to
be the last message; they now select the actual tool exchange. Earlier successful
tests on unchanged code were not rerun. Unchanged lines retain their terminators.

This is source/regression qualification. Live cache reuse, latency improvement,
provider-template compatibility and ordinary UI behavior on this change remain
to be measured. Final-turn tool removal and changing schema pages can still change
a rendered prefix. Raw decoding speed is a separate limit.

## Audit and next work

C168's full joined C1123-C1126 report and reply were read. They confirm the narrow
UI fix and the expense result, while preserving the inaccurate explanation and
unsupported absence claim. The latter was supplied by the lead to both author and
reviewer despite exact saved write/replacement records. The next evidence remedy
must expose bounded authorized intermediate-edit evidence; another prompt-only
retry is insufficient. Existing execution-history permissions must remain intact.

Continue with a bounded managed-local/UI observation, evidence handoff, planning
cost, small-context progress and a distinct held-out learning check. All nine
ratings remain unchanged. No installed-app, broad hardware or GitHub superiority
claim is made.
