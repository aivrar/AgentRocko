# ADR 0017: Canonical system, role, skill, and optional native-CLI routing

Date: 2026-08-27

Status: accepted and initially implemented

## Context

ADR 0016 established one canonical model/event/context path, but its first
composition had one global system prompt and fixed worker/reviewer executors.
That was insufficient to prove which role, authority ceiling, skill version,
and model route governed a call. Provider success alone could therefore be
mistaken for correct orchestrator, worker, or reviewer routing.

Codex and Grok are useful real-inference routes while local GPUs are occupied.
They remain optional native harnesses with their own base instructions,
internal tools, and cumulative usage. They cannot become AR's canonical state
authority or mandatory dependencies.

## Decision

`HarnessRoutingPolicy` is AR's immutable provider-neutral routing authority for
this slice. It contains versioned role profiles, explicit authority ceilings,
qualified skill definitions, phase routes, and exact instructions. The whole
policy is bounded, canonicalized, hashed, and stored in the session's
`routing.policy.bound` event. A reconstructed runtime refuses the session when
the policy ID, version, content, or hash differs.

Each semantic phase resolves deterministically before provider dispatch:

- `chat` -> `orchestrator.primary`, with qualified delegation metadata visible
  but no full skill instructions selected;
- `operation.repository-analysis.worker` ->
  `worker.repository-analysis` plus `repository.inspect`;
- `operation.repository-analysis.reviewer` -> `reviewer.independent` plus
  `evidence.review`.

Role authority is an upper bound. Policy construction fails when a role and
skill allowlist disagrees, a skill requires authority outside the role, a
selected skill is missing, disabled, unqualified, or incompatible, or a phase
names an unknown role or skill. There is no provider fallback after such a
failure.

Prompt composition uses progressive disclosure. Every routed model sees the
immutable core system policy, exact role supplement, and bounded metadata for
qualified skills available to that role. Only phase-selected skills receive
their full instructions. The model request and canonical start event bind:

- core-system, policy, role-instruction, and skill-instruction hashes;
- policy/role/skill IDs and versions;
- exact authority ceiling and selected/available skill receipts;
- provider, endpoint origin, requested model, and privacy class;
- exact model-message count, bytes, and SHA-256;
- the canonical context projection receipt.

Worker instructions and skills are never copied into the independent reviewer
prompt. Chat and durable operations may execute concurrently while retaining
different phase/role/skill receipts.

## Optional Codex and Grok CLI adapters

`CodexCliModelAdapter` and `GrokCliModelAdapter` implement the existing
provider-neutral executor protocol with only Python's standard library. They
add no SDK, provider package, engine, model, port, Python, or venv.

Both adapters use fresh outer calls and retain no provider-native session as
AR authority. AR serializes its exact routed messages into a bounded outer
request while the native CLI retains ownership of its own immutable base
harness. Native CLI success is therefore evidence about the complete outer
AR routing contract plus that named native harness version, not evidence that
AR replaced the provider's internal system prompt.

The adapters:

- run in AR-owned empty workspaces with bounded scratch;
- use read-only execution; Grok additionally disables built-in tools, web
  search, planning, and subagents for this inference slice;
- use Codex's stable non-interactive JSONL mode with ephemeral sessions and
  ignored user configuration;
- use Grok's documented single-turn JSON mode and a mode-0600 temporary prompt
  file that is removed after the call;
- bound stdout, stderr, line size, wall time, request size, response size, and
  content size;
- poll cancellation and terminate the exact native process tree on cancel,
  timeout, or output overflow;
- normalize response text, model when exposed, finish status, token usage,
  wall latency, content-observed latency, byte counts, and hashes;
- retain only a SHA-256/byte-count diagnostic receipt for failed raw CLI
  output, not raw stderr in an exception or canonical event;
- inherit only a minimal non-secret operating environment. A credential value
  can be passed only when configuration names its environment variable
  explicitly through `*_CREDENTIAL_ENV`.

Environment bootstrap selects `openai_compatible`, `codex_cli`, or `grok_cli`
independently for worker and reviewer through `AR_HARNESS_*_TRANSPORT`. CLI
workspaces remain beneath the common AR state root by default. All routes still
use the one canonical event store, context projector, debug log, and shared
public ingress.

## Live evidence and honest limits

Two credential-backed Codex probes on CLI 0.150.1 returned exactly
`AR_CLI_ROUTE_OK`, including after environment minimization. The latest probe
recorded 6.690 seconds wall latency, 5.396 seconds to the assistant-message
event, 1,900 outer request bytes, 358 stdout bytes, 13,405 native input tokens,
and 9 native output tokens. Every routing, stream, and hash-chain check passed.

The large difference between AR's 1,900-byte outer request and Codex's reported
13,405 input tokens is expected evidence of native harness overhead. CLI token
usage is labeled `cumulative_native_turn`; it must not be presented as AR's
outer prompt size or an observed native peak-context measurement. The selected
Codex model was not exposed in JSONL, so `configured-default` remains an honest
unverified model label.

Grok CLI 1.0.5 is installed and reports grok-4.6 as its default, but its
readiness probe says the CLI is not authenticated. AR recorded the bounded
failure receipt and marks live Grok inference blocked rather than inventing a
pass. Deterministic tests still prove the entire Codex-worker/Grok-reviewer
composition without network, credentials, local models, or GPUs.

No local model was loaded and no GPU inference or benchmark was run.

## Rejected alternatives

- Treat provider CLI output as proof that system, role, or skill routing was
  correct without an exact AR receipt.
- Inject every skill's full instructions into every turn.
- Allow a skill to expand its role's authority or silently select itself.
- Reuse native CLI history as AR's canonical transcript.
- Inherit the entire parent environment into a model-controlled CLI process.
- Store raw failed CLI stderr, credentials, or provider session state in
  canonical events.
- Make Codex, Grok, their accounts, or their update cadence mandatory in the
  lean distro.

## Remaining work

- Authenticate Grok deliberately, then run the credential-backed Grok chat
  probe and the real Codex-worker/Grok-reviewer operation.
- Add sanitized live lifecycle progress rather than emitting the final native
  assistant message as one stream event after process completion.
- Add explicit native CLI version/update readiness to the optional-component
  transaction and product update surface.
- Place native processes under the H2 global scheduler/resource broker and the
  distro's final Linux containment authority.
- Extend the phase router only through versioned policy changes as tools,
  verifier routes, retained workers, and more skills become executable.

## Sources

- OpenAI's Codex developer-command reference documents stable non-interactive
  `codex exec`, JSONL, ephemeral sessions, stdin prompts, read-only sandboxing,
  output files/schemas, and login-status automation:
  <https://learn.chatgpt.com/docs/developer-commands?surface=cli>
- The official xAI Grok Build repository documents single-turn headless use,
  JSON output, model selection, permissions, and scripting:
  <https://github.com/xai-org/grok-build>

## Verification

Deterministic tests cover strict policy construction, progressive disclosure,
authority escalation, missing/disabled/incompatible skills, exact routing
receipts, policy mismatch after restart, chat/worker/reviewer prompt isolation,
concurrent role/skill routing, strict JSON/JSONL parsing, prompt cleanup,
environment minimization, diagnostic hashing, pre-start cancellation, bootstrap
selection, and one complete Codex-worker/Grok-reviewer operation. Live evidence
is stored under `docs/qualification/` with canonical state and detailed logs
under `build/qualification/native-cli/`.

The expanded focused gate reports 145 passed and 2 platform skips in 24.04
seconds. The complete repository gate reports 1,192 passed and 5 platform skips
in 96.01 seconds, and broad Ruff is clean. These are Windows development
CPython 3.13.11/pytest 9.1.1 source gates. The promoted portable rootfs predates
this decision and requires a deliberate rebuild and relocated qualification
before it can claim this implementation.
