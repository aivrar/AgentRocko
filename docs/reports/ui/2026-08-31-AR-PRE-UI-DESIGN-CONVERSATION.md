# Agent Rocko pre-UI design conversation

Date: 2026-08-31

Status: active planning record; no UI implementation authorized by this file

## Core reconstruction rule

The four donor UIs are high-confidence, rigorously exercised control sources.
Agent Rocko must preserve their useful elements, inputs, defaults, ranges,
conditional rules, request fields, progress, cancellation, recovery, and
outputs. Their existing page layouts are evidence, not permanent product
boundaries.

AR may tear down and reorganize those layouts to make the unified product
clearer. It may not obtain simplicity by deleting or truncating specialist
power. The design target is calm first contact with complete depth available
through contextual steps, Advanced and Expert disclosure, search, inspectors,
and direct links.

## Experience standard

- A new user should immediately know where to begin and should not need to
  understand TQ, Omni, TTS, VME, engines, providers, or internal ports.
- An experienced user must still be able to find every exact qualified field
  and its current value, scope, provenance, requirement, and wire behavior.
- Breaking down a donor page means assigning each control to its clearest AR
  task, workspace, step, or inspector. It never means dropping the control.
- Each workflow should explain the minimum first decision, reveal only the
  currently relevant next controls, keep a complete Advanced/Expert path, and
  make output, progress, failure, recovery, and next action obvious.
- Visual beauty, comfortable typography, strong contrast, readable hierarchy,
  responsive layouts, accessible focus, and non-color-only state are release
  requirements rather than optional polish.

## Theme breadth

The final product may include many built-in or validated user themes. Theme
breadth is welcome when every preset projects through the same bounded semantic
tokens and shared components. A theme is presentation data, not a new UI fork.

A larger chooser should provide clear previews, useful visual categories, and
safe Apply/Revert behavior. Every theme must retain readable typography,
contrast, focus, semantic statuses, accessible chart palettes, responsive
behavior, reduced-effects behavior, and a known-good fallback. Themes may be
visually distinctive without changing navigation, permissions, controls, or
workflow semantics.

## Omni Chat rule

Omni's direct Chat page does not survive as an independent hidden chat store.
Direct model experimentation belongs in Models Playground. If the user opens
and starts an agentic Omni/creator chat, AR creates or resumes an explicit
creator sub-orchestrator capsule with the standard orchestrator workspace,
permissions, lifecycle, evidence, and cleanup.

## Shared media rule

Generated, imported, edited, or rendered media has one stable AR artifact
identity. Subject to authorization and supported rendering, it is available
from:

1. the owning orchestrator's Canvas;
2. the global Media Library; and
3. the Linux Video Editor.

These are views and actions over the same artifact authority, not three copies
or databases.

## Universal Canvas rule

Canvas is intended to display and work with any qualified output:

- images, audio, video, captions, waveforms, and timelines;
- text, code, diffs, tables, structured records, and ordinary documents;
- supported local files and safe fallback representations;
- interactive webpages and live browser sessions for browser/web-automation
  work; and
- project, operation, evidence, model, and artifact references.

The implementation uses a typed renderer registry. A renderer that is not
available must show an honest safe fallback; it may not discard the object.
Interactive webpages are presented through an AR-owned, scoped browser-session
surface with explicit permissions, session identity, lifecycle, automation
state, evidence, and deterministic cleanup. Arbitrary unsandboxed embedding or
a second browser authority is not acceptable.

## Reconstruction method to discuss before coding

1. Freeze the current donor-source snapshots and exact control inventories.
2. Map every control to an AR workspace, task step, contextual inspector, or
   Advanced/Expert area without yet changing implementation.
3. Mark duplicate-looking controls by real scope and semantics before deciding
   whether they can share a component.
4. Define common task flows, navigation, forms, jobs, artifacts, and inspectors.
5. Produce wireframes for the highest-density surfaces: Models, Speech, Omni
   creator workflows, Media/Canvas, and VME.
6. Check the wireframes against the exact transfer ledger so no element or
   request field disappears.
7. Review visual identity, typography, themes, density, and accessibility with
   the user.
8. Implement one bounded vertical slice and qualify real values, navigation,
   responsive behavior, cleanup, and remote/direct parity before expanding.

## Browser-driven UI verification

Later authorized UI implementation will use AR's own `browser.control`
capability to drive the real served application: open a bounded session,
navigate, read semantic snapshots, click/fill/select controls, exercise
keyboard and responsive paths, and store screenshots as immutable AR
artifacts. Interaction verification supplements source, schema, and unit tests;
it is required before visual or navigational behavior is accepted.

Current development-host truth is Playwright 1.58.0 with a verified Chromium
executable, and current AR source production-composes the closed browser
application service. The final Linux portable payload is a separate honest
gate: `tools.browser-control` remains optional/default-off and still needs the
exact Playwright 1.60 dependency/browser locks, component-owned executable,
inherited-cgroup worker, and fresh-rootfs lifecycle qualification. Local
callability must not be mislabeled as completed portable packaging.

## Current boundary

The existing AR shell and qualified read/foundation views remain intact. No
new UI code, HTML, CSS, JavaScript, asset, navigation, dashboard, or donor UI
integration begins until the user explicitly closes the current discussion
checkpoint and authorizes the selected tranche.

## UI readiness reopened after full behavioral audit

The tool audit exposed a broader foundation gap. The issue includes tools,
skills, system/profile prompts, role routing, learned-skill consumption,
memory/context composition, creative specialist assets, optional installers,
and current portable qualification. Broad UI implementation therefore remains
frozen even if the user closes the earlier visual-design discussion alone.

The authoritative evidence is
`docs/reports/ui/2026-08-31-AR-FOUR-DISTRO-BEHAVIORAL-COMPLETENESS-AND-PRE-UI-AUDIT.md`.
Important current facts are:

- TQ's 59 profile prompts, 18 maintained skills, 33 curated skills, and 239
  tool sources are preserved but not bulk production-routed;
- TTS's donor skill package, Omni's six donor skill packages, and VME's nine
  AI prompt files are absent from AR preservation;
- TTS has 0/20 installable engine/auxiliary locks, Omni/Comfy has 0/7 qualified
  installable units, and the optional immutable-rootfs transaction is not
  end-to-end composed;
- the current 50-capability source is newer than the qualified 40-capability
  portable; and
- strict VME dependency evidence currently fails because two recorded source
  identities are stale.

Design-only control mapping and wireframes remain allowed. No new specialist
UI surface becomes implementation-authorized until the bounded pre-UI exit
gate in that audit is closed and the user then explicitly authorizes UI work.
