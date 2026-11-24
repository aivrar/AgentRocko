# Agent Rocko UI discussion compaction handoff

Date: 2026-08-31

Status: authoritative conversation handoff; design is preserved; UI
implementation was explicitly authorized by the user on 2026-08-31

Current superseding source checkpoint: read
`docs/migrations/2026-09-01-AR-FULL-UI-INTEGRATION-AND-QUALIFICATION.md` before
changing or reporting the integrated UI. All 53 declared AR routes now have
concrete renderers, nine semantic themes are present, and the final deterministic
gates report **219/219 Node tests** and **68/68 Python tests** passed. Current
source includes reviewed CEO/managed-operation and exact History controls,
complete Canvas/Media lifecycle and handoffs, typed TTS/Omni/Comfy and Audio
Finish depth, the interactive guided Linux VME editor, the shared six-read/
one-read-per-capability-path coordinator, and corrected suspend/media
ownership. The authoritative served Playwright replay exited 0: direct Python
3.13.11/no venv, Playwright 1.58.0, Chromium 145.0.7632.6, 159/159 route
projections across three desktop application viewports, nine themes, 37 safe
desktop actions, bounded churn, zero unexpected diagnostics/overflow, and clean
shutdown with zero survivors. Read the [official live JSON](../../qualification/2026-09-01-full-unified-ui-live.json)
and the migration report's linked screenshots/log. This is not phone/mobile
qualification and performed no GPU, model-load, generation, render, or
perceptual test.

Current implementation checkpoint: `Models > Install` is the first newly
mounted tranche. It presents the 35-item AR optional-component authority with
search, filters, progressive detail, honest blockers/unknowns/shared reuse,
and a no-effect plan review. It has `components:read` only, no install/load
mutation, no poller, no extra port, and no portable rebuild. Read its dedicated
wireframe/checkpoint record before changing or extending it.

The tranche is visually qualified with the repository's existing
direct-Python Playwright stack at desktop and mobile sizes. The replay covers
all 35 unique offers, search/selection, no-effect preflight, keyboard movement,
focus retention, responsive overflow, clean browser diagnostics, and the real
whole-product Stop path with zero survivors. See
`docs/qualification/2026-08-31-models-install-live.json` and the adjacent
desktop/mobile PNGs. The unavailable app-hosted browser connector was a
separate integration and did not block this existing AR Playwright path.

The second UI tranche is also mounted: `Models > Loaded` and `Models > Routes`
now use the bounded private-worker and model-route providers. They add no
poller or command authority. Playwright qualified desktop/mobile empty-state
truth, finite refresh, focus, navigation, layout, diagnostics, and clean Stop.
During that replay the sanitized model-route projection's older
`models:manage` guard was corrected to `operations:read`; the browser still
does not receive `models:manage`. Read
`docs/reports/ui/2026-08-31-AR-UI-SECOND-TRANCHE-MODEL-RUNTIME-VIEWS.md` for the exact boundary
and evidence.

## New-chat directive

If conversation context is compacted or a new chat resumes the build, read
this file completely before discussing or changing Agent Rocko UI work. Then
read, in this order:

1. `CURRENT-USER-DIRECTIVES.md`;
2. `docs/reports/ui/2026-08-31-AR-FOUR-DISTRO-BEHAVIORAL-COMPLETENESS-AND-PRE-UI-AUDIT.md`;
3. `docs/reports/ui/2026-08-31-AR-PRE-UI-DESIGN-CONVERSATION.md`;
4. `docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md`;
5. `docs/reports/ui/2026-08-29-AR-UI-THEME-VISUALIZATION-RESEARCH-AND-DIRECTION.md`;
6. the four donor UI audits under `docs/migrations/`; and
7. `docs/reports/harness/2026-08-27-TQ-ISOLATED-SIDE-WORK-DASHBOARD-INVENTORY.md`; and
8. `docs/reports/ui/2026-08-31-AR-UI-FIRST-TRANCHE-MODELS-INSTALL-WIREFRAME.md`; and
9. `docs/reports/ui/2026-08-31-AR-UI-SECOND-TRANCHE-MODEL-RUNTIME-VIEWS.md`.

UI implementation is now explicitly authorized. Continue from the existing
shell in bounded, donor-accounted tranches. Do not restart portable
qualification during active UI source work, do not invent live authority for
fixture dashboards, and do not turn the authorization into an unbounded UI
rewrite.

## What the product is

Agent Rocko is one new portable Linux AI product built from the best proven
behavior of four donor distributions:

- TQ Server;
- TTS Server;
- Omni Studio, including ComfyUI; and
- the authoritative Linux Video Maker Editor at
  `E:\video-maker-editor\web`.

The separate Windows VME build is excluded.

The UI must never present four applications stacked behind a launcher. AR has
one product identity, one public ingress/API, one settings authority, one
model/component authority, one operation/job language, one artifact/media
authority, one resource plane, one logging/observability plane, and one global
Stop. Donor names remain provenance and specialist vocabulary where useful,
not competing application boundaries.

The portable runtime remains one direct AR-owned CPython 3.14.7 installation
with no default venv. A separate compatibility environment is exceptional and
requires a reproduced irreconcilable conflict plus explicit review; UI
organization must never create per-workspace or per-donor environments.

All major functions remain remotely available through AR's authenticated API.
Rocko may call the same typed services directly in process for speed; external
clients may use the API without using Rocko's harness or GUI. Private worker
ports and donor gateways are not ordinary user-facing endpoints.

## Non-negotiable reconstruction rule

The four donor UIs were rigorously exercised and are high-confidence evidence
for control completeness. Every useful input, selector, default, range,
conditional rule, request field, scope, progress state, cancellation path,
failure, recovery action, result, and artifact must survive.

Preserving controls does not mean preserving donor page layouts. AR may tear
down, flatten, regroup, and rebuild those layouts around clearer user tasks.
It may not obtain a simple appearance by deleting, truncating, hiding without a
discoverable path, or silently merging controls with different semantics.

The intended presentation is calm and understandable on first contact, with
complete depth available through contextual steps, search, inspectors, and
Advanced/Expert disclosure. Every control must retain its exact backend field,
scope, current value, provenance, requirements, availability, and request
round trip.

No whole donor page becomes mount-ready merely because its source exists.
Transfer is control-by-control and behavior-by-behavior.

## Progressive-disclosure and navigation depth

The settled experience model has six connected depths over the same stable
entity identity:

1. ambient status or attention;
2. a readable result or summary;
3. expandable detail in context;
4. a resizable contextual inspector;
5. a dedicated workspace; and
6. a detached live view where the task benefits from another window.

Moving between depths must retain the exact entity, selection, filters,
playback position, and task context. Every temporary panel needs obvious
close, collapse, expand, and detach behavior where applicable. Global search,
a command palette, breadcrumbs, predictable back behavior, keyboard
navigation, and direct links make deep capability discoverable without
crowding startup. Candidate Minimal, Standard, Operations, Creator, and saved
layouts are arrangements of the same product, never capability or permission
modes.

## Settled top-level information architecture

The current task-oriented navigation is the settled starting structure.

### Start

- **Welcome** -- first-use and getting-started guide;
- **Home** -- quiet product health, attention, and recent-work summary;
- **Chat** -- the selected master or sub-orchestrator workspace;
- **Work** -- cross-orchestrator operations and portfolio view.

### Create

- **Create** -- outcome-oriented creative studios;
- **Media** -- the global artifact/media library, player, and lineage;
- **Projects** -- all projects, the Video Editor, and deliverables.

### System

- **Models** -- models, providers, engines, placement, routes, capacity, and
  direct playground;
- **Operations** -- observation, evaluation, training, response, governance,
  and investigation;
- **API** -- server truth, routes, clients, permissions, and documentation;
- **Settings** -- one organized settings authority for the entire product.

There must not be a permanent top-level tab per donor, per engine, per loaded
model instance, or per orchestrator. Contextual and detachable views may open
without becoming new state authorities.

## Welcome and first-run experience

Welcome is the default first-use tab. It is dismissible when no longer needed
and restorable from Settings > General.

Its mature role is to:

- explain Agent Rocko in plain language;
- verify the product, resources, and one-ingress health;
- explain the lean base and optional expensive packs;
- show honest download/build/time/storage/hardware/license impact before work;
- configure a first model/provider route;
- complete a first Rocko conversation;
- optionally create a first sub-orchestrator and artifact;
- explain global Stop, recovery, logs, API access, and Settings; and
- distinguish installed, available, blocked, optional, pending, and qualified
  behavior honestly.

The initial placeholder may stay simple, but it must grow into this live guide
rather than a static marketing page.

## Master Rocko and sub-orchestrator workspaces

Master Rocko is the CEO/master orchestrator. User-created or system-created
durable sub-orchestrators are separate identities, not temporary profile
selections.

Every durable orchestrator workspace is keyed by exact capsule identity and
canonical session identity, with nullable operation and project identity. It
has these contextual views:

- Chat;
- Canvas;
- Process;
- Team;
- Context;
- Artifacts;
- Evidence; and
- Manage.

A profile is reusable configuration. It must never replace a capsule identity
or erase another capsule's conversation, Canvas, context, jobs, or artifacts.

Master Rocko has the normal workspace plus a CEO portfolio in Work. Ordinary
workers, reviewers, and verifiers stay under their owning operation/capsule
unless deliberately promoted to a durable user-facing sub-orchestrator.

Direct child visibility, read access, messaging, chat, and control are
separate permissions. The UI must show identity, objective, ownership, state,
current work, budgets/resources, routes, exact grants, evidence, recovery, and
safe pause/steer/stop/archive/export actions without implying omniscience.

Each selected master or sub-orchestrator owns its own Canvas and process view.
Canvas is not one global singleton shared destructively across profiles.

## TQ Server UI reconstruction

The authoritative donor is
`E:\linux\template\app\apps\TQ_Server\ui.html`. Its broken generic
`pages/dashboard.html` and `pages/settings.html` are excluded.

Preserve and redistribute TQ behavior as follows:

- Model Hub search, metadata, direct URLs, downloads, progress, cancellation,
  updates, and repair move to Models > Library and Install.
- All audited llama.cpp, vLLM, fork, quantization, context, cache, placement,
  multimodal, reasoning, tool-parser, and runtime controls move to Models >
  Load & Place and Engines. Expensive engines/forks remain optional.
- Remote providers, LM Studio, Codex CLI, Grok CLI, and compatible routes move
  under Models; secrets and login/session ownership move to Settings >
  Intelligence.
- Direct model experimentation belongs in Models > Playground.
- Rocko and orchestrator conversation belongs in the selected orchestrator
  workspace.
- Managed-operation Plan/Start/Review/Steer/Limits/Routes/Budget/Retry/Pause/
  Resume/Stop/Detach behavior belongs in Work and contextual Process.
- Fleet placement, loaded models, routing, fallback, and capacity belong in
  Models > Loaded, Routes, and Capacity, with operational detail in Operations.
- Profiles, roles, prompts, tools, skills, connectors, memory, gates, methods,
  evaluation, and training appear in their scoped Settings, Models, Work, and
  Operations homes. They are configuration/evidence, not alternate apps.
- Terminal and raw debug remain permission-gated Advanced/Investigate tools.

Do not carry over TQ's monolithic DOM, runtime DOM reparenting, duplicate chat
trees, singleton selected-profile state, duplicate pollers, or donor public
ports.

TQ's tool/skill/profile/prompt transfer is currently a backend blocker, so the
future UI must consume truthful qualified inventories rather than displaying
preserved donor names as live capabilities.

## Models workspace

Models was the previously proposed first major UI tranche, but is currently
frozen pending backend readiness.

Its settled internal areas are:

- Library;
- Install;
- Load & Place;
- Loaded;
- Routes;
- Capacity;
- Engines; and
- Playground.

Models must unify local models, remote providers, optional inference engines,
TTS/Omni/Comfy packs, model files, dependency impact, installation, update,
repair, removal, load/unload, placement, routes, and live capacity without
pretending these are the same state.

The UI must distinguish cataloged, selected, downloaded, installed, verified,
qualified, loaded, ready, busy, draining, failed, blocked, outdated, and
removable. First run lets the user explicitly choose expensive builds/downloads
and never starts them implicitly.

If everything is installed, shared compatible dependencies and model blobs
remain singular. Installation does not imply eager startup or GPU reservation.

## Omni Studio and ComfyUI reconstruction

The authoritative Omni UI source is
`E:\linux\template\app\apps\Omni_Studio\server\static`.

Omni is reorganized by user outcome rather than by its existing 14 pages:

- Speech functions converge with the real TTS donor under Create > Speech;
- image/video generation belongs in Create > Image & Video;
- Audio Lab, ACE-Step, MiniMax Music 3, MOSS SFX, and related workflows belong
  in Create > Music & Audio;
- advanced Comfy workflow analysis and execution belong in Create > Image &
  Video > Workflows;
- Comfy instances, queue/lifecycle, nodes, models, and extensions split between
  Models and Operations according to whether they are configuration/assets or
  live work;
- outputs use the shared Media authority; and
- runtime/API/log pages move to Models, Operations, API, and Settings.

Every ACE-Step and Audio Lab mode and field must survive, including load state,
samplers, solvers, guidance, planners, references, transforms, LoRAs, DCW/LM,
seeds, candidate ranking, CLAP scoring, output selection, cancellation, and
recovery. Controls become contextual; they are not discarded.

Comfy must retain analyze-before-run, exact requirements, model/node readiness,
placement, parameter overrides, saved workflows, inputs, outputs, queue state,
progress, cancellation, and raw Expert inspection. The native Comfy canvas may
later detach only behind a safe AR-owned same-origin/local contract; raw
private ports are never ordinary navigation.

Known donor defects are repair targets, not transfer patterns: stale modality
claims, missing load-analysis preview, raw Comfy links, first-entry Chat
loading, ignored ACE timeout, unusable output-name selection, empty saved-
workflow overrides, unnecessary CLAP coupling, and browser-side base64 media
copies.

### Omni Chat

Omni's unused direct Chat page must not become another hidden chat/session
authority.

- Direct inference/testing belongs in Models > Playground.
- If the user deliberately opens and starts agentic creator assistance, AR
  creates or resumes an explicit creator sub-orchestrator with the standard
  workspace, permissions, lifecycle, evidence, and cleanup.
- Contextual `Ask Rocko` sends a bounded packet to an existing authorized
  orchestrator; it does not merge histories.

## TTS Server reconstruction

The authoritative donor is `E:\tts_server\server\static`.
`E:\tts_module` is excluded. The donor has Setup, Server, Voices, Testing,
Editor, and Log pages; it does not have a donor Settings tab.

Preserve and redistribute:

- all 19 synthesis engines plus Whisper installation/repair/remove state to
  Models;
- workers, devices, precision, VRAM, load/unload/restart/scale to Models and
  Operations;
- voices to the shared Media Library plus contextual Speech pickers;
- the donor Testing page's real production composer to Create > Speech;
- jobs, chunks, finals, verification, captions, reruns, and recovery to the
  shared Job Center and Media;
- the non-destructive waveform/effects editor to Create > Audio Edit & Finish;
- logs to Operations > Investigate; and
- donor shutdown to global AR Stop.

The complete audited 47-field speech request must survive: text/dialogue,
every engine-specific dialect, voices/references/consent, language,
speed/sampling, long-form chunks, post-processing, Whisper verification, the
nine audio-profile overrides, captions/delivery, formats including M4A, seeds,
ordered multi-reference audio, and all conditional requirements.

The editor's complete effect set must use one typed backend schema, including
the backend-only `pad` behavior. Do not retain duplicate hard-coded frontend
effect manifests, inline base64 history, or leaking object URLs.

## Shared Create workspace

Create is task-first and progressively disclosed. Settled outcome groups are:

- Speech;
- Image & Video;
- Music & Audio;
- Audio Edit & Finish; and
- Workflows.

The first screen asks only for the minimum meaningful choice. Engine-specific
fields appear when relevant. Advanced and Expert modes retain every qualified
field and show the exact request, dependency, resource, and output implications.

Creator jobs use one durable job language with identity, owner, phase,
progress/freshness, cancellation scope, artifacts, failure, recovery, and
cleanup. Anonymous infinite spinners are forbidden.

## Shared Media Library

Every generated, imported, edited, transcribed, or rendered object has one
stable AR artifact identity and one authoritative byte/provenance record.

Subject to permission and renderer support, the same artifact is available in:

1. its owning orchestrator's Canvas;
2. the global Media Library; and
3. the Linux Video Editor.

These are views and actions over one artifact, not three copies or databases.

Media must preserve filters, search, playback, waveform/video/image/document
preview, tags, collections, notes, pins, provenance, lineage, related
artifacts, project use, output metadata, retention impact, and safe deletion.
Large bytes use the shared ranged/artifact path rather than browser base64
copies.

Current source deliberately withholds `artifacts:read` from the first-party UI,
and current delivery verifies the complete blob hash for every request,
including each Range request. Before Media mounts, AR must deliberately grant
and qualify the least-privilege scope and implement a bounded integrity-reuse
design or an equally explicit safe alternative. An unbounded or stale
verification cache is not acceptable.

## Universal Canvas

Canvas is contextual to one selected orchestrator and must be capable of
displaying or safely representing:

- images, audio, video, captions, waveforms, and timelines;
- text, code, diffs, tables, logs, structured data, and ordinary documents;
- supported local files and honest fallback representations;
- projects, operations, evidence, models, and artifact references; and
- live interactive webpages/browser sessions for web automation.

Canvas uses a typed renderer registry. Unsupported content is retained and
shown through a safe fallback; it is never silently discarded.

Interactive webpages use an AR-owned scoped browser session with explicit
identity, permission, automation state, evidence, lifecycle, and deterministic
cleanup. Arbitrary unsandboxed iframe embedding or a second browser authority
is not acceptable.

Canvas stores bounded presentation/layout state and references. It does not
duplicate full media bytes, conversations, operation logs, model state, or VME
project documents.

## Linux Video Maker Editor

VME remains a coherent specialist editor under Projects > Video Editor. It is
not flattened into tiny unrelated forms.

Preserve the complete editor workflow: media bin, preview, transport,
timeline, clips, tracks, transitions, markers, ripple/insert/overwrite/free
editing, properties, keyframes, effects, beat reactions, audio, subtitles,
undo/redo, render configuration, queue, retry, cancellation, recovery, and
deliverables.

Project management, JSON Studio, validation, patch preview, changed paths,
revision conflicts, relinking, and recovery must remain available with safer
AR identity and concurrency rules.

Music/SFX and TTS use the shared Create services with contextual insertion into
an exact project revision. AI image/video/full-production help uses shared
Create plus an explicit creator sub-orchestrator. The donor VME orchestrator is
not a second authority.

The editor must support embedded and detached views of the same canonical,
versioned project. Detaching does not copy the timeline, media, jobs, undo
history, or render state. Closing a view releases that view only and never
cancels authorized work.

Detachment is a reusable shell/view contract, not a VME-only state mechanism.
After VME proves the pattern, the same scoped-route, canonical-entity,
revision/catch-up, and deterministic-disposal rules may support logs, training
monitors, media previews and comparisons, and selected-orchestrator chat.
Browser-to-browser channels may accelerate presentation hints but never become
state authority. Multi-monitor layout restoration remains optional, bounded,
versioned, and separate from the durable project or operation document.

Production Tracks is a repair target: the donor source expects a missing
control and does not initialize the module. Do not delete the feature merely
because the old UI failed to mount it.

## Unified Settings

The four donor settings/configuration areas converge into one searchable AR
Settings workspace organized by concern, not donor:

- General;
- Appearance;
- Intelligence;
- Creation;
- System; and
- Advanced.

Settings stores reusable policy and defaults. Per-generation inputs stay in
Create; live installs/loads/removals stay in Models; job actions stay in Work
or Operations; project edits stay in Projects.

Every setting shows scope and provenance. Relevant scopes include:

- app;
- user;
- project;
- orchestrator capsule;
- engine/profile; and
- session.

Changing a profile or default must not destructively rewrite an active
workspace. Welcome visibility is restorable from Settings > General.

## Work and Operations

Work is the cross-orchestrator portfolio and action surface. It includes active
operations, orchestrator ownership, inbox/attention, exact state, budgets,
routes, resources, artifacts, evidence, pause/resume/steer/cancel/retry, and
recovery without exposing private content across scopes.

Operations is one AR Operations Center. The six side-built TQ dashboards are
UX/schema donors, not six applications, frameworks, servers, ports, or sources
of live truth:

1. Model Meter;
2. Context & Memory Observatory;
3. Evaluation & Regression Lab;
4. Model Training Workbench;
5. Incident Command Center; and
6. Operations Governance Console.

They map into:

- Overview/Inbox;
- Observe;
- Evaluate;
- Training;
- Respond;
- Govern; and
- Investigate.

Useful reducers, schemas, tables, timelines, meters, comparisons, filters, and
safe previews may be adapted. Fixture data must remain explicitly simulated or
unavailable until a real AR collector/authority supplies it. No dashboard may
make a fixture look like live system state.

The side-work backlog also preserves route/capacity exploration, provider and
credential reliability, data governance/retention, trace search, an operator
Inbox, durable history and replay, budget enforcement, controlled promotion
and rollback, notifications, adapter/collector health, diagnostics, and a
system-doctor/integration-wizard direction. These require real AR authorities;
they are not evidence that the fixture projects already implement them.

## Self-awareness and self-building presentation

The UI presents operational self-knowledge, not consciousness. AR should be
able to explain its current build, capabilities, dependencies, routes, files,
tests, permissions, processes/resources, evidence, optional packs, and rollback
target.

Planned visual forms include:

- a capability/implementation graph filtered by implemented, partial,
  unavailable, blocked, optional, candidate, and qualified;
- a coverage matrix tying behavior to owners, contracts, tests, donor
  evidence, portable proof, and remaining gates;
- a governed candidate pipeline: request, impact analysis, isolated change,
  tests, review, qualification, staged promotion, rollback readiness;
- a file/module impact graph plus exact diff/evidence inspector; and
- a versioned timeline of builds, promotions, failures, recoveries, and
  learned-policy changes.

Self-building is always a governed transaction. There is no settled need for a
separate permanent Self-Build top-level tab; summaries, approvals, evidence,
evaluation, governance, and detailed inspectors may live contextually across
Chat, Work, and Operations.

## Themes and visual identity

The current donor theme is an acceptable baseline, not the ceiling. The product
should be beautiful, readable, calm, and distinctive. Users should enjoy
looking at it while never struggling with tiny text, weak contrast, unclear
hierarchy, hidden focus, or color-only status.

External projects such as 43PR/dotfiles, end-4, Caelestia, Grafana, Netdata,
Langfuse, n8n, Open WebUI, and OpenHands are visual/interaction idea donors
only. AR must not acquire a runtime theme-repository or package-update burden
from them.

One AR semantic-token authority covers:

- surfaces and text;
- typography and spacing;
- density and shape;
- elevation/transparency;
- focus, selection, and semantic state;
- motion and reduced motion;
- charts/data palettes;
- Canvas/media surfaces;
- timeline/waveform/node editors; and
- saved layout.

Themes are bounded, versioned data/static assets. They never contain arbitrary
CSS, JavaScript, URLs, commands, or filesystem paths. Palette, density, shape,
elevation/transparency, motion, and data palette are separable dimensions.

Current implemented presets are:

- Rocko Midnight;
- Rocko Mono;
- Daylight Paper; and
- High Contrast.

Rocko Midnight is the current source default; the final product default remains
an explicit visual-review decision.

Additional discussed directions include Material Dynamic, Obsidian Glass,
Studio Neon, and a temporary donor Classic. Many built-in or validated user
themes are allowed when they all preserve the same navigation, controls,
permissions, responsive behavior, focus, contrast, semantic statuses,
accessible data palettes, reduced-effects behavior, safe Apply/Revert, and a
known-good fallback.

Theme import/export uses one bounded versioned data schema. Built-in themes are
immutable, user themes are stored separately, upgrades migrate rather than
overwrite them, and validation rejects arbitrary CSS, scripts, URLs, commands,
and filesystem paths. The final self-contained font pair should be a small,
properly licensed bundled WOFF2 set with safe system fallbacks rather than an
assumption that a donor host font is installed.

Final fonts, exact visual presets, effect strength, and theme chooser details
remain user discussion items before visual implementation.

## Visualization doctrine

Use a visualization only when it materially clarifies relationships or change.
Exact tables remain authoritative for identity and state.

Useful planned views include:

- orchestrator ownership trees;
- execution DAGs and parallel swimlanes;
- trace waterfalls;
- route/fallback trees;
- segmented VRAM/RAM/capacity bars;
- context-pressure timelines;
- regression heatmaps and comparison tables;
- incident timelines and configuration diffs;
- waveform/caption and VME timelines;
- Comfy node DAGs; and
- training curves and lineage.

Unknown is never displayed as zero. Partial, stale, estimated, simulated,
blocked, and unavailable states are explicit. Avoid decorative dashboards
dominated by donuts, gauges, glow, or permanent animation. Every chart needs
units, range, freshness, accessible text alternatives, bounded updates,
virtualization/downsampling where needed, and reduced-motion behavior.

## Client performance and resource rules

The browser client uses:

- one product-state layer;
- one detailed stream and at most one fallback poller per window;
- selector subscriptions rather than full-state rerenders;
- generation/cursor resynchronization;
- hidden-view suspension;
- pagination and virtualization for large histories, logs, models, media, and
  jobs;
- one bounded hot-workspace LRU while the server owns complete durable state;
  and
- explicit ownership/disposal for every timer, listener, request, stream,
  observer, media decoder, animation frame, browser session, buffer, and object
  URL.

The four donor controllers must never run side by side. No UI view may create a
second job, model, media, timeline, browser, or settings authority.

Long actions always expose exact job identity, owner, stage, honest determinate
or indeterminate progress, freshness, cancellation scope, errors, recovery,
artifacts, and cleanup receipt. An anonymous endless spinner is forbidden.

These rules are the UI expression of Speed is King, Quality is God and no
precarious voodoo.

The current source UI architecture is browser-native packaged HTML, CSS, and
JavaScript on the existing AR ingress. Its portable contract adds no Node
runtime, frontend package manager, UI daemon, or framework. A later
shared visualization or build-time library must be pinned, licensed,
justified, reused across the product, and emitted as static assets; AR must not
acquire one framework or chart dependency per dashboard.

## Browser-driven UI qualification

When UI implementation is later authorized, use AR's own governed
`browser.control` product capability to exercise the real served UI:

- open and close owned sessions;
- navigate;
- inspect semantic/accessibility snapshots;
- click, fill, select, check, hover, and use keyboard paths;
- test responsive layouts and navigation;
- take screenshots into the AR artifact authority; and
- verify deterministic browser cleanup and zero surviving processes.

Source/schema/unit tests remain necessary; browser interaction and screenshot
review supplement them.

Current development-host browser control is real. Portable Linux browser
packaging is not complete: the optional/default-off component still needs exact
Playwright 1.60/browser payload locks, component-owned executable identity,
inherited-cgroup child ownership, and fresh-rootfs qualification. The current
development-host truth is Playwright 1.58.0 with a verified Chromium
executable. The optional product pack remains expensive and default-off. Host
callability must not be mislabeled portable completion.

The browser acceptance matrix includes desktop/mobile layout, keyboard and
assistive semantics, focus recovery, reduced motion, high contrast, repeated
workspace switching, long sessions, large libraries, multiple windows,
hidden-view suspension, Stop, and deterministic timer/listener/stream/media/
browser-process cleanup. A short heap smoke is not leak or soak proof.

## Exact transfer discipline

Before implementing a donor-derived surface:

1. freeze the exact donor snapshot and control inventory, including source
   path, selector/control identity, and provenance;
2. map every control to an AR workspace, task step, contextual inspector, or
   Advanced/Expert area;
3. distinguish truly duplicate controls from controls with different scopes;
4. bind every control to an exact AR control ID, scope, wire name/type, units,
   request/result/permission/job/artifact/recovery/cleanup contract, and
   evidence;
5. preserve current values, defaults, constraints, allowed ranges/options,
   conditional visibility/requirement rules, and provenance;
6. produce high-density wireframes before coding;
7. check the wireframe and implementation against the transfer ledger;
8. qualify real value round trips, error/recovery paths, navigation,
   accessibility, responsive behavior, performance, and cleanup; and
9. mark only that bounded slice `mount_ready`.

No silent field omission, renamed semantic, fixture-backed live claim, raw
private endpoint, duplicate state store, or unowned background process is
accepted.

## Current UI implementation truth

The existing first-party shell is not blank. It currently mounts:

- Welcome and Home;
- selected-orchestrator Conversation and Canvas foundations;
- Work > Active, Orchestrators, and Inbox;
- Operations > Overview, Observe, and Investigate; and
- Settings > General and Appearance.

The current source also has bounded Product State, keyed workspace lifecycle,
durable Settings, and per-capsule Canvas authorities.

The mounted Work and Operations routes are deliberately read-only projections;
their visible resemblance to donor controls does not grant Cancel, Retry,
Delete, Approve, Reject, Unload, Spawn, or Kill authority. Work > Inbox is the
selected capsule's bounded mailbox, not a global approval directory. The
current durable Settings surface owns only the proven Welcome visibility,
theme, density, and motion preferences; the broader six-area taxonomy is a
stable destination map, not completed donor-settings parity.

Still unmounted as complete specialist surfaces:

- Chat > Process, Team, Context, Artifacts, Evidence, and Manage beyond their
  selected-orchestrator-aware reserved foundations;
- Work > Workers & Review, Schedules, and History;
- Models breadth;
- Create studios;
- Media Library/player/lineage;
- TTS Speech and Audio Finish controls;
- Omni/ACE-Step/Audio Lab/MiniMax/MOSS controls;
- Comfy workflow and native canvas views;
- embedded and detached VME;
- live Evaluation/Training/Respond/Govern shadow-dashboard adaptations;
- advanced self-build visualization;
- all API workspace views; and
- Settings > Intelligence, Creation, System, and Advanced.

The transfer ledger currently inventories 37 donor surfaces and 15 narrow
control records: eight are `implemented` and seven are `qualified`. No whole
donor surface is `mount_ready`.

## Why UI is currently paused

The full behavioral audit found that backend preservation and production
readiness had been conflated:

- TQ's 239 tools, 59 profile prompts, 18 maintained skills, and 33 curated
  workflows are preserved but not fully semantically dispositioned or
  production-routed;
- TTS's donor skill package, Omni's six skill packages, and VME's nine AI
  prompt files were absent from AR preservation;
- optional TTS/Omni/Comfy/browser/VME installability remains incomplete;
- several specialist routes/roles are disabled or read-only because recursive
  effect approval/resume is unresolved;
- current source has 50 capabilities/51 paths while the latest qualified
  portable has 40/40; and
- a strict VME dependency-evidence ledger currently contains stale identities.

Building broad UI now would risk exposing controls for behavior that is
preserved-only, conditional, disabled, uninstalled, or absent.

## Required resume boundary

Before asking the user to authorize UI implementation:

1. complete four-donor behavioral preservation and disposition, including
   tools, profiles, prompts, skills, creative specialist assets, and chat/
   orchestration behavior;
2. production-bind the essential specialist behavior with explicit roles,
   prompts, skills, tools, scopes, memory/context, and effect ownership;
3. complete honest optional install/update/repair/remove and immutable-rootfs
   lifecycle contracts without requiring every model to be predownloaded;
4. repair current evidence drift;
5. build and independently qualify a current portable Linux envelope with the
   current API and zero-survivor lifecycle; and
6. complete the exact transfer map and wireframe for only the first proposed UI
   slice.

Then stop and talk to the user again. Present the preserved design, the backend
readiness evidence, the proposed first slice, and its wireframe. UI coding
begins only after the user explicitly says to proceed.

## Open design choices intentionally preserved for later discussion

- final typography/font stack and sizes;
- default theme and final built-in theme set;
- whether dynamic color derives only from a chosen accent or optionally from
  user-selected artwork;
- whether technical/operations areas default compact while chat/creator areas
  default comfortable, or density remains global;
- density, elevation, transparency/blur, gradient, and motion-strength
  defaults;
- exact Welcome onboarding flow and first-run choices;
- final secondary labels and grouping inside the already stable Models,
  Create, Operations, and Settings mount identities;
- highest-density wireframes for Models, Speech, Omni creator workflows,
  Media/Canvas, and VME;
- when and how the native Comfy canvas detaches;
- exact embedded/detached VME window behavior and saved layout;
- whether advanced self-build inspection needs a dedicated temporary workspace
  in addition to contextual Work/Operations views;
- user-selectable versus automatic specialist/profile routing presentation;
  and
- which bounded UI slice comes first after backend readiness is proven.

These are open design choices, not forgotten requirements.

## Superseding authorization and packaging boundary, 2026-08-31

- The user has now explicitly authorized UI implementation and instructed the
  build to pull all UI records and start. The earlier UI freeze, pause rationale,
  and requirement to produce another clean-room portable before UI coding are
  superseded.
- Do not perform another full portable rebuild during active UI development.
  The existing qualified portable remains the recovery baseline; current-source
  packaging resumes after a stable UI milestone unless the user explicitly
  requests an earlier release build.
- Continue from the existing first-party shell and its mounted Welcome, Home,
  Chat/Canvas, Work, Operations, and Settings foundations. Do not replace it
  with four donor controllers or restart the shell from scratch.
- UI authorization does not relax transfer discipline: every donor control
  must retain its exact semantics and destination; preserved-only or optional
  behavior must remain visibly unavailable rather than presented as live.
- This correction also records the permanent instruction not to overengineer
  build, qualification, test, or migration work. Use the smallest robust path
  that advances the active UI product, and never create a goal without the
  user's explicit request.

## Active UI execution directive, 2026-08-31

- Continue the UI implementation without handing control back at each clean
  milestone. The user has confirmed that the donor UIs, transfer reports,
  design discussion, existing AR authorities, and Playwright access are the
  required inputs; routine UI tranches do not need another authorization.
- Stay inside UI scope. Do not insert another portable qualification run,
  broad donor retest, model download, GPU test, or backend redesign unless one
  is narrowly required to make an adapted UI contract work correctly.
- Use focused contract checks while coding and one meaningful Playwright pass
  per related UI workspace batch. In that pass, inspect the rendered interface,
  exercise its real controls and inputs, capture visual evidence, check browser
  diagnostics, and verify deterministic cleanup.
- Agent Rocko is a desktop Linux application. Qualify normal, compact, and
  narrow desktop application-window sizes. A narrow viewport is a resize and
  overflow/accessibility check, not a claim that AR is a phone product.
- Preserve every meaningful donor input and behavior through progressive
  disclosure. Do not truncate capability to make a page look simpler; instead,
  group ordinary controls by outcome and keep exact engine-specific depth in
  clearly labeled advanced sections.

## Implemented UI tranches after authorization

- `Models > Install` is mounted against the optional-component authority with
  bounded search/filter/detail and a no-effect install preflight.
- `Models > Loaded` and `Models > Routes` are mounted as finite read-only views
  over the canonical private-worker and model-route authorities.
- The next active tranche is the shared `Media > Library`, followed without a
  pause by Player/Lineage and the remaining creator, project, orchestration,
  operations, API, model, and settings workspaces.

## UI anti-overengineering guardrails

- Trust the completed donor audits and transfer records. Reopen donor source
  only to resolve an exact control or semantic gap; do not repeatedly resweep
  all four distributions.
- Reuse the first-party application client, product state, domain clients, UI
  primitives, and semantic CSS tokens. Add a thin adapter only when a mounted
  control lacks one; do not duplicate backend schemas in a large browser layer.
- UI work may make a narrow wiring or authorization correction required by a
  real control. It must not expand into unrelated backend redevelopment.
- Batch Playwright interaction and visual checks by related workspace group.
  Do not multiply every tab by every theme, viewport, state, and fixture after
  each small edit; reserve the broad navigation sweep for final integration.
- Reach functional control coverage before theme proliferation, animation
  polish, speculative virtualization, or detachable-window refinement.
- UI completeness means every currently qualified AR/donor behavior has a
  truthful mounted control. Preserved-only, optional-uninstalled, or genuinely
  unavailable behavior remains visibly explained and disabled; never invent a
  working result or build a future backend solely to remove an honest state.
- Maintain this handoff plus the transfer ledger as the concise running record.
  Do not create a new research project or long report for every tab.
- Browser/server qualification owns exact processes and closes them. No UI test
  may leave a listener, browser, watcher, decoder, or worker running.

## UI interaction-race qualification rule

- A previously qualified control must be retested when nearby implementation,
  shared state, navigation, styling, authorization, or lifecycle work could
  have changed its behavior.
- Playwright checks include bounded adversarial user interaction: quick tab and
  route changes during reads, rapid selection changes, repeated presentation
  toggles, repeated Refresh/Preview activation, double activation of commands,
  and leaving a workspace while a request or media element is active.
- These checks must prove that stale responses cannot replace newer state,
  duplicate actions are suppressed or remain effect-safe, focus is recoverable,
  controls do not remain incorrectly disabled, hidden media stops, request
  concurrency stays bounded, and disposal leaves no timers, listeners,
  decoders, browser objects, child processes, or ports.
- Stress is realistic and bounded. It is not an excuse for thousands of
  repetitive clicks, effectful production mutations, a combinatorial test
  matrix, or a broad donor/backend retest.
- Playwright is mandatory UI acceptance evidence. A temporarily unavailable
  app-hosted browser may defer a visual pass while implementation continues,
  but it never converts that pass into optional work and never permits a claim
  that the affected UI is visually qualified.
