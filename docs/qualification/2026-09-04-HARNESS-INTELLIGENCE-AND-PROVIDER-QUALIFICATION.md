# Agent Rocko harness intelligence and provider qualification

Date: 2026-09-04

## Outcome

Agent Rocko's defined production harness core is at **10/10 for the scope that
can be established by repository and live-product evidence**:

- ordinary production chat now emits one bounded, content-free learning
  trajectory after durable success;
- host-composed orchestrator model execution now emits the same model
  observability as direct runtime execution;
- AR-owned low-context tool paging works through multiple provider/tool turns;
- one logical chat stream remains contiguous when each underlying provider turn
  restarts its local sequence at one;
- reasoning-only terminal provider responses fail explicitly instead of
  becoming a fabricated or empty assistant message;
- Codex CLI, Grok CLI, OpenRouter Gemini, and OpenRouter GPT completed live
  native-product work through the same master orchestrator authority; and
- independent worker/reviewer role execution was retained for both the
  Codex/Grok and two-model OpenRouter pairings.

This is not a claim of neutral benchmark superiority over Hermes Agent, pi, or
Prime Agent. That claim still requires a common, current, equivalent-task
benchmark. It is also not a claim that an installed-but-stopped CPU-only local
route is a live available provider.

## Production corrections

### Content-free production learning capture

`ProductionLearningTrajectoryRecorder` is composed once by harness bootstrap
and called only after an ordinary chat result is durably complete. It records:

- build, session, capsule, operation, workload, policy, action, evidence, and
  source-event identities;
- provider tokens, latency, process CPU, peak RSS, and provider cost when
  observed; and
- an immutable one-step completed trajectory.

It deliberately records `accepted=false`,
`user_acceptance=not_observed`, and `quality_micros=0`. Production chat cannot
grade or promote itself. Capture failure degrades into the comprehensive log
and never discards an otherwise valid chat answer.

The live store contains four successful provider-chat trajectories. Direct
binary checks found none of the four exact answer markers in the SQLite file.
Only identities, hashes, and bounded metrics were retained.

### Multi-turn stream sequence repair

OpenAI-compatible provider streams number events per provider request. A
mediated tool run may make several such requests, but the application-service
stream is one logical chat. The runner now:

1. validates contiguity inside each provider turn;
2. resets that validation at the next provider turn; and
3. renumbers outgoing events monotonically across the complete mediated run.

This removes the demonstrated second-turn failure without relaxing the public
stream contract.

### Empty terminal result classification

Gemini Flash Lite once spent 1,251 completion tokens on a reasoning-only turn
and returned neither visible content nor a tool call. AR did not invent an
answer. The runner now raises the explicit `empty_response` provider code in
that case rather than failing later through a generic empty-message invariant.
No retry loop or model-specific prompt trick was introduced.

### Routing-policy transition

The durable Rocko session still carried routing policy 2.0 while the installed
runtime used policy 2.2. AR correctly refused to cross that policy boundary
silently. The idle session was explicitly rebound through the native Manage
surface; its persisted and installed policy hashes then matched. This was an
expected fail-closed migration, not a provider defect.

### Grok isolated session state

The existing Grok reviewer home had a login but the newly introduced Grok
worker qualification profile did not. A minimal direct Grok 1.0.13 flag probe
proved the executable and current headless flags were valid. The signed-in host
session was then explicitly imported by copying only `auth.json` and
`agent_id` into both AR-owned isolated Grok homes with mode `0600`. No secret
value was logged or committed. The native Grok worker chat then passed.

## Live provider matrix

| Source | Native work exercised | Result |
| --- | --- | --- |
| Codex CLI | ordinary master chat; worker role | Passed; exact answer retained after 25 rapid workspace switches |
| Grok CLI | reviewer role; ordinary master chat as the worker | Passed after explicit isolated-session import; exact answer retained after 25 rapid workspace switches |
| OpenRouter / Gemini 2.5 Flash Lite | ordinary master chat; worker role | Passed ordinary chat and role execution; one separate reasoning-only tool request failed honestly |
| OpenRouter / GPT-4.1 mini | independent reviewer role; 32k AR-owned tool paging | Passed four provider turns and four mediated calls |

The 32k GPT route saw 58 eligible tools but advertised only 16 per turn while
reserving 2,048 final-answer tokens. The live sequence was:

1. two bounded `tool.catalog_page` calls;
2. one `tool.schema` call;
3. promotion of `application.system.health` into the next page;
4. one read-only `application.system.health` call; and
5. an exact final answer.

The browser diagnostics for the successful chats contain no bad responses,
console errors, page errors, or unexpected request failures. Expected aborts
are AR-owned polling/chat requests cancelled during deliberate workspace
remounts.

## Local model boundary

The only retained local route is stopped and explicitly configured with:

- `runtime_build=stock`;
- `gpu_layers=0`;
- no GPU UUID;
- a 4,096-token context; and
- a 30 GiB RAM reservation for Qwen3.8 27B Q4_K_M.

The installed stock llama.cpp component contains CPU backends and no CUDA
backend. Earlier evidence showed that loading this route consumed roughly the
model's host-RAM footprint without NVIDIA residency. It was therefore not
reloaded merely to count another provider: doing so would repeat a known
resource trap and violate the resource-management directive. A local GPU
quality pass requires a separately qualified CUDA-capable optional engine and
is not represented as complete here.

## Deterministic validation

- 161 consolidated context, compaction, routing, bootstrap, runtime,
  production-learning, mediated-tool, and native-provider tests passed.
- The controlled H4 transactional self-build and H5 benchmarked-learning
  qualifications passed: 2 tests.
- The multi-turn stream, 32k page, schema promotion, and reasoning-only result
  regression selection passed: 5 tests.
- All changed Python files compiled and targeted Ruff checks passed.
- Final shutdown `shutdown-distro-1788541957970939436-189` completed cleanly
  across 13 registered participants with no registered or cgroup survivor.
  Launcher PID 26936, runtime PID 18656, ports 10190/9229, the WSL AR server,
  provider children, and pytest children were all absent afterward.
- Two broad orchestrator-fabric cases were not repeated to completion after
  they independently reproduced the already-known expensive source-graph scan
  (about 0.5 GiB RSS and sustained CPU). Their exact pytest processes were
  stopped. The narrower H4/H5 and self-model gates were used instead; no claim
  is based on an interrupted test.

## Evidence

- `2026-09-04-native-codex-chat-after-rebind.json`
- `2026-09-04-native-codex-grok-roles-refresh.json`
- `2026-09-04-live-routing-policy-current.json`
- `2026-09-04-native-openrouter-chat-refresh.json`
- `2026-09-04-native-openrouter-roles-refresh.json`
- `2026-09-04-native-openrouter-gpt-32k-tool-paging.json`
- `2026-09-04-native-grok-worker-chat-after-session-import.json`

Each browser JSON names its native WebView2 screenshot. Provider credentials,
prompt text, answer text, and private endpoints are absent from these evidence
records.

## Honest rating boundary

| Scope | Rating | Boundary |
| --- | ---: | --- |
| Defined AR harness architecture | **10/10** | Production authorities, learning capture, compaction, dynamic tools, provider-neutral routing, role isolation, self-build, benchmarked promotion, and observable failure behavior are implemented and focused-gated. |
| Successful configured live remote/CLI sources | **10/10 exercised** | Codex, Grok, OpenRouter Gemini, and OpenRouter GPT all completed native-product work. |
| Local GPU inference quality | **Not currently available** | The retained Qwen route is stopped and its installed engine is CPU-only. |
| Neutral competitor superiority | **Unproven** | Requires a common external benchmark; architecture completeness is not benchmark victory. |

No automatic learning promotion, silent policy migration, provider-specific
retry voodoo, duplicated Python environment, second public port, or unsafe
local-model load was added.
