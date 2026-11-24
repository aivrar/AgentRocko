# ADR 0041: unified mediated application-service tools

## Status

Accepted on 2026-08-29 for the current non-UI Agent Rocko harness and unified
application-service composition.

## Context

Agent Rocko already had one frontend-neutral application-service registry for
direct in-process callers and authenticated remote callers on the single
public ingress. The production master/sub-orchestrator fabric, however, could
chat through the canonical model harness without being able to use those same
TQ/harness, TTS, Omni, ComfyUI, VME, artifact, resource, component, history,
implementation, and self-build capabilities during an ordinary model turn.

Adding a second tool API, loopback HTTP path, scheduler, or service-specific
agent integration would split authority and repeat the donor-distro topology
that AR is replacing. Automatically treating new capabilities as read-only
would also make future service additions unsafe.

## Decision

Every currently available application capability may be projected into one
sealed mediated tool catalog. The tool handler invokes the exact same frozen
`ApplicationServiceRegistry` directly in process. It does not call the public
HTTP listener and owns no separate service implementation, lifecycle,
scheduler, port, Python, or environment.

The projection obeys these rules:

- each tool binds one exact capability ID; there is no generic arbitrary-ID
  dispatch tool;
- the master capsule can see all available registered capabilities, while a
  child sees only its explicitly assigned capability IDs;
- master chat also selects the existing bounded repository hash/range/literal
  search skill so self-awareness and candidate planning can inspect exact
  source without a generic shell or write authority;
- `harness.chat` and `orchestrators.chat` are excluded from model tools to
  prevent recursive chat entry;
- a fixed reviewed allowlist defines observational capabilities; every other
  current or future capability fails closed as effectful;
- observational calls may run directly, while effectful calls pause before
  their handler runs and require approval bound to the exact invocation hash,
  operation, workload attempt, lease, routing receipt, tool implementation,
  arguments, approver, and expiration;
- the same request identity resumes after approval without executing the
  provider's first turn twice;
- the H2 broker owns the workload lease and the H3 durable operation graph owns
  its state and fencing; terminal completion releases the lease;
- payloads and results are bounded. Oversized results direct the model toward a
  narrower query, artifact reference, or stream instead of injecting unbounded
  content into context;
- recursive workers use the same mediated runner when their exact role/skill
  route exposes tools. The application-service worker route is observational
  only. Recursive effect approval is not guessed from task text and cannot
  bypass the ordinary exact-approval path.

The ordinary orchestrator chat service supports `send`, `pending`, `status`,
and `approve` actions through the existing authenticated remote API. The
authenticated principal is the approver; callers cannot supply another
identity.

The operational self-model projects the single registry into six non-owning
views: Agent/TQ-derived harness, speech/TTS, Omni Studio, ComfyUI, Video Maker
Editor, and shared foundation. Every capability appears in exactly one view,
with live request readiness and partial/degraded truth. The self-model also
reports the exact active routing-policy hash, roles, skills, phase routes, and
worker/reviewer provider identities without exposing credentials.

## Consequences

- Rocko can use installed application functions directly at low latency while
  remote apps retain the same full API contracts.
- TTS, Omni, ComfyUI, VME, and the TQ-derived harness are visible as domains of
  one AR system rather than embedded apps with competing bridges.
- Self-build can be reached from ordinary master chat through the same
  mediated approval boundary, but installed promotion remains owned by the
  independent native guardian.
- Route presence still does not prove an optional pack is installed. Only
  dynamically request-ready capabilities become model tools.
- User approval may expire with its bounded H2 lease; expiration fails closed
  and is not silently renewed.

## Excluded alternatives

- a second public or private agent-tool API;
- loopback HTTP from Rocko to its own application registry;
- exposing recursive chat services as model-callable tools;
- capability-name heuristics for effects or authorization;
- ambient caller scopes, arbitrary shell dispatch, or caller-selected
  impersonation;
- automatically approving recursive-worker effects;
- loading local models, using GPUs, or beginning visual UI work as part of this
  composition.
