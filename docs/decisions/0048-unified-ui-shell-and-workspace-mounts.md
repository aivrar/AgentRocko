# ADR 0048: Unified UI shell and workspace mounts

Date: 2026-08-29

Status: accepted and source-implemented; primary-Canvas and default-route
decisions are superseded by ADR 0049; the page shutdown-token mechanism is
superseded by ADR 0050; portable rebuild and visual-browser review remain
pending

## Context

Agent Rocko needs one interface for the capabilities being converged from TQ,
Omni/Comfy, TTS, and the Linux VME. Copying one donor dashboard first would
make that donor's application structure the accidental product structure.
Appending all four interfaces would expose historical service boundaries,
duplicate navigation, and overwhelm the startup experience. Six additional TQ
shadow dashboards also need honest future homes even though their fixture-backed
interfaces are not yet qualified against live AR data.

The user authorized a clean AR-owned foundation before any donor UI elements
are transferred. Startup must be calm, navigation must scale to many specialist
areas, and every future workspace needs a stable mount identity. The foundation
must preserve one public ingress, one direct Python, no default venv, no new UI
daemon, no runtime package manager, and no external theme dependency.

## Decision

1. Agent Rocko owns one packaged HTML/CSS/JavaScript shell under
   `src/agent_rocko/ui`. It uses browser-native DOM and CSS with no Node or
   frontend framework in the shipped/runtime dependency graph.
2. The shell is served by the existing loopback projection on the existing AR
   ingress. Its packaged assets are strictly allowlisted; no general
   filesystem or static-directory server is introduced.
3. Navigation has two levels. A small persistent primary sidebar selects a
   workspace; a contextual horizontal tab row reveals only that workspace's
   sections. The primary groups are Start, Create, and System.
4. Stable primary workspaces are Home, Chat, Canvas, Work, Create, Media,
   Projects, Models, Operations, API, and Settings. Stable secondary mount IDs
   are explicit data in `app.js`, mounted renderers use one keyed registry, and
   routes use `#/workspace/tab`.
5. Home is the calm startup surface. It exposes only current service/work
   projection and direct actions for Chat, model loading, active work, and
   Operations.
6. Three foundation surfaces are real now: Home reads `/health`, `/api/state`,
   and `/api/product`; Operations Overview reads the same bounded projection;
   Settings/Appearance applies local theme, density, and motion preferences.
   Every other mount displays a conspicuous `Not mounted yet` state with its
   stable `data-workspace-slot`. Planned capability text is not represented as
   live product behavior.
7. The first bounded semantic themes are Rocko Midnight, Rocko Mono, Daylight
   Paper, and High Contrast. Comfortable/compact density and restrained/reduced
   motion are independent preferences. They use owned CSS variables and small
   local-storage values; arbitrary CSS, scripts, and theme executables are not
   accepted.
8. The six shadow-dashboard concepts map into Operations rather than becoming
   six top-level applications: Model Meter and Context/Memory map to Observe;
   Evaluation/Regression maps to Evaluate; Training Workbench maps to Training;
   Incident Command maps to Respond; and Governance maps to Govern. Trace/log/
   replay work maps to Investigate.
9. TQ Chat/Canvas/Work, Omni/Comfy creator behavior, TTS Speech Studio, and Linux
   VME project/editor behavior will mount behind these AR workspace contracts.
   Donor navigation, public ports, server ownership, and Windows VME code do not
   transfer.
10. The page contains no inline script or style. UI responses carry a restrictive
    same-origin content-security policy, anti-framing/content-sniffing headers,
    no-store caching, and a same-origin resource policy. This checkpoint used a
    page metadata shutdown token; ADR 0050 retires that mechanism in favor of
    the scoped first-party application-service session.
11. Keyboard tab traversal, focus indicators, semantic roles, a skip link,
    high-contrast tokens, reduced-motion behavior, 320-pixel minimum layout,
    and responsive sidebar behavior are foundation requirements, not later
    decoration.
12. Product state refresh is bounded, abortable after five seconds, runs every
    ten seconds only while visible, and uses ordinary safe DOM construction.
    No HTML injection, evaluation, dynamic module loading, detailed hidden
    subscription, GPU work, or model loading is introduced.

## Consequences

The four donor interfaces now have a neutral destination instead of competing
to define the application shell. AR can transfer one qualified specialist
workspace at a time without changing its primary navigation or exposing a new
port. The large number of future areas remains discoverable without being
shown all at once.

The current shell is a foundation, not a claim that Chat, Canvas, model
management, creator studios, VME, or shadow dashboards have been visually
ported. Material Dynamic, Obsidian Glass, Studio Neon, fonts, detachable
windows, visualization primitives, and final polish remain subjects for visual
review. The current visible portable predates this source checkpoint; a normal
later portable build must package and qualify these assets before promotion.
