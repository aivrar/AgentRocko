# ADR 0049: Unified UI information architecture and donor transfer gates

Date: 2026-08-29

Status: accepted; navigation/Welcome foundation source-implemented;
first-party browser session prerequisite completed by ADR 0050; remaining
specialist services and donor mounts pending

## Context

The initial AR shell in ADR 0048 provided a neutral two-level navigation and
honest mount points. A deeper audit of TQ, Omni, TTS, the authoritative Linux
VME, the six shadow dashboards, current AR services, and the design concepts
revealed several requirements that need to be fixed before bulk UI transfer:

- TQ's browser UI has one global Chat/session/Canvas singleton and clears the
  visible boundary on profile change. AR's durable capsule backend is more
  capable and must not inherit that frontend limitation.
- Donor settings, model controls, logs, provider accounts, GPU controls,
  shutdown actions, and creator chats overlap and cannot remain separate.
- TTS and Omni contain engine-specific fields and conditional requirements that
  would be lost by a common-denominator form.
- Linux VME needs a detached view of the same canonical project/job state, not
  a copied editor application.
- The donor controllers contain independent polling, transient histories,
  object URLs, listeners, and job flags that would multiply resource use if
  mounted side by side.
- At this checkpoint AR declared Settings services without production bindings,
  had no named durable per-capsule Canvas service, and had no complete
  browser-safe first-party session for the authenticated application-service
  registry. ADR 0050 subsequently closes the session prerequisite.
- A control-level transfer ledger is necessary to prove that selectors,
  variables, scopes, job states, and cancellation have not drifted.

## Decision

1. Primary navigation remains task-oriented and grouped as Start, Create, and
   System. The stable workspaces are conditional Welcome, Home, Chat, Work,
   Create, Media, Projects, Models, Operations, API, and Settings.
2. Welcome is the default route when its preference is absent. It can hide
   itself and Settings > General can restore/reopen it. Home remains the calm
   recurring status surface. This supersedes ADR 0048's assumption that Home
   is always the first route.
3. Canvas is no longer a global primary workspace. It is a first-class view of
   the selected orchestrator's Chat workspace. This supersedes ADR 0048's
   primary Canvas entry.
4. Chat's selected-orchestrator views are Chat, Canvas, Process, Team, Context,
   Artifacts, Evidence, and Manage. The client keys retained presentation
   state by capsule/session and optional operation identity. A profile remains
   configuration and cannot replace or clear a durable workspace.
5. Work is the cross-orchestrator portfolio: active work, orchestrators,
   workers/review, schedules, Inbox/approvals, and authorized history. It is a
   projection/control client, never another scheduler.
6. Create is outcome-oriented. TTS and Omni converge under Speech, Image &
   Video, Music & Audio, and Workflows with progressive disclosure. Omni direct
   model tests go to Models > Playground; agentic creator assistance becomes
   an explicit AR creator capsule. No hidden Omni chat authority transfers.
7. Models owns library/Hub, install, load/place, loaded instances, routes,
   capacity, engines, and Playground. Credentials/default policy go to
   Settings; actual install/load/remove operations do not.
8. Settings exposes General, Appearance, Intelligence, Creation, System, and
   Advanced areas with searchable nested sections. Every setting carries app,
   user, project, capsule, engine/profile, or session scope and provenance.
9. The shadow dashboards are recomposed under Operations and remain visibly
   unmounted/simulated until their real AR collectors and authorities exist.
10. Linux VME remains the specialist timeline editor under Projects. Embedded
    and detached views use one versioned project/job authority, revision-checked
    commands, bounded event catch-up, and no duplicated job or mutable state.
    The separate Windows VME does not transfer.
11. Every donor surface receives a migration disposition: Preserve, Improve,
    Unify, Optional pack, Compatibility, or Retire. Every mounted control must
    have an exact record for selector, scope, wire field/type, defaults,
    constraints, visibility/requirement rules, capability/endpoint,
    artifact role, progress/error/cancel/recovery semantics, and evidence.
12. A donor mount fails qualification if a parameter is missing, silently
    renamed/dropped, backed by a stale duplicate schema, or cannot round-trip
    between form and validated request.
13. All asynchronous UI uses exact durable operation/job identity and common
    phases. Anonymous or infinite spinners are forbidden. Unknown percentage
    remains indeterminate with activity/freshness/timeout rather than a fake
    percentage.
14. AR uses one generation-aware browser state layer per window, one detailed
    product event stream, and at most one bounded fallback polling scheduler.
    Views subscribe by selectors and own disposable listeners, timers, fetches,
    streams, observers, media decoders, and object URLs.
15. Large lists and visual workspaces are cursor-paginated, virtualized, or
    viewport-culled. Workspace render caches are bounded; durable state remains
    server-owned. Hidden views suspend detail, high-rate events are coalesced,
    and detached views never copy canonical datasets.
16. Before specialist UI mounting, implement the missing durable Canvas
    authority, Settings binding, and browser-safe first-party application-
    service session. These are explicit UI integration foundations, not reasons
    to resurrect donor public ports or legacy per-screen APIs. ADR 0050 records
    the completed session/client portion; Canvas and Settings remain open.

## Source implementation in this checkpoint

- The shell now includes a real conditional Welcome page, dismissal, local
  early-shell preference, and Settings > General restoration control.
- The primary Canvas item was removed and Chat now declares the complete
  selected-orchestrator view set.
- Work adds Inbox and global History destinations.
- Models adds Loaded, Capacity, and explicit non-agent Playground destinations.
- Settings is reduced to six comprehensible secondary areas.
- Product-state reads are single-flight, bounded by request timeouts, paused
  and aborted while hidden, and resumed through one owned polling timer.
- Transient toast nodes and timers are capped rather than allowed to accumulate.
- Current renderers remain honest: Welcome, Home, Operations Overview,
  Settings General, and Settings Appearance are mounted; specialist areas are
  still marked unmounted.

The local Welcome preference is intentionally not described as durable profile
settings because `settings.read` and `settings.manage` are not yet bound.

## Consequences

The product can preserve the four donors' depth without presenting four
applications. The selected-orchestrator model matches AR's durable backend and
prevents the TQ singleton from becoming a product limitation. Settings and
Models have clear ownership, creator chats have one explicit authority, and
detached editing has one state owner.

The decision also creates real prerequisites. The shell map alone does not make
Canvas durable, Settings server-backed, or VME detachable. ADR 0050 now makes
the shared application services safe for the first-party browser; the other
authorities must still be implemented and tested before their UI is called
live. Donor controls will transfer one qualified vertical slice at a time, not
by copying all donor JavaScript into the shell.

This ADR adds no Python, venv, daemon, public port, frontend framework, runtime
package manager, model load, or GPU work.
