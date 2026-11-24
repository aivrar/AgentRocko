# Linux VME UI donor audit for Agent Rocko

Date: 2026-08-29

## Scope and authority

This is a read-only audit of the authoritative Linux-capable VME source at
`E:\video-maker-editor\web`. The separate
`E:\video-maker-editor-windows` build is excluded and must remain excluded.
No VME server, FFmpeg render, model, or GPU workload was started.

The current donor UI is substantial:

- `index.html`: 3,221 lines, 792 unique literal DOM IDs, no duplicate IDs;
- 678 `input`, `select`, `textarea`, or `button` controls in the static page;
- 35 JavaScript files under `web/src` when subdirectories are included;
- 674 distinct literal ID references detected through direct lookup,
  `querySelector`, `$()`, and `bind()` patterns;
- 95 detected literal API call sites covering 78 distinct literal routes;
- 558 listener registrations in the top-level JavaScript files and a
  deliberate `VMERegistry` listener/module ownership mechanism.

These counts are migration coverage evidence, not a claim that every control
was exercised in a browser during this audit.

## Executive conclusion

The editor core should remain a dedicated VME workspace because timeline
editing is a coherent specialist activity. It should not remain a separate
application, separate server, or settings authority. AR should mount it under
`Projects > Video Editor`, allow the same live project to detach into another
window, and move its duplicated AI, TTS, GPU/model, storage, provider, and
orchestrator administration to their unified AR homes.

The donor has excellent depth that must be preserved: media-bin behavior,
preview, timeline editing, clip/layer/text/background properties, render
configuration, transitions, beat-aware editing, project JSON tooling, music
generation, TTS timeline integration, AI media and full-production workflows,
and recovery-oriented project operations. Flattening does not mean reducing
those capabilities to a common denominator.

## Static area census

| Source area | Lines | IDs | Controls | AR destination |
| --- | ---: | ---: | ---: | --- |
| Core editor and clip/layer popovers | 1-1749 | 354 | 357 | Projects > Video Editor |
| Project management and JSON Studio | 1750-2087 | 105 | 75 | Projects and advanced project inspector |
| Production Tracks helper | 2088-2111 | 2 | 4 | Project/creator helper after repair |
| Music and audio generation | 2112-2232 | 28 | 20 | Create > Music & Audio, contextual insert into timeline |
| TTS | 2233-2392 | 54 | 42 | Create > Speech plus contextual timeline action |
| AI endpoints and creation | 2393-3009 | 201 | 156 | Settings, Models, Create, and selected creator orchestrator |
| About and GPU/models | 3010-3099 | 18 | 12 | Welcome/About, Models, and Operations |
| Optional music assets | 3100-3127 | 10 | 5 | Models/Components install workflow |
| Storage manager | 3128-3221 | 20 | 7 | Settings > System > Storage |

## Core editor inventory

### Top bar

The top bar exposes system status, active project, save status, Render,
Exports, Projects, Save As, JSON, TTS, AI, Storage, GPU, About, and Shutdown.

AR disposition:

- keep project/save/render state in the editor header;
- move Exports to project Deliverables;
- keep JSON Studio as an advanced project inspector;
- route TTS and AI creation to unified creator capabilities while retaining
  context-aware insert/apply actions;
- move Storage and GPU/models to Settings/Models/Operations;
- move About to Welcome/About;
- retire the donor shutdown action in favor of AR's one whole-product Stop.

### Media pane

Preserve file import, music, speech, sorting, selection, deletion, and exact
timeline insertion behavior. Donor filesystem items must become or resolve to
stable AR artifact identities. The Media pane should be a project-scoped view
of the same Media Library rather than a second media database.

### Preview and transport

Preserve preview, play/pause/stop, seek/scrub, time display, and the donor's
render-contract-aware preview semantics. Preview should subscribe only while
visible and must release media decoders, buffers, and object URLs when its
workspace lifetime ends.

### Timeline

Preserve tracks, clips, transitions, markers, selection, drag/drop, trim,
split, ripple/insert/overwrite/free modes, undo/redo, zoom/fit, scroll,
keyboard behavior, and revision-aware project mutation. Timeline views must
render from one canonical AR project revision and never own a private copy of
the job document.

### Output and render

The donor exposes:

- resolution presets and custom width/height;
- fit mode;
- FPS;
- scale quality;
- interpolation and interpolation model;
- upscaler and upscaler model;
- output filename;
- acceleration, GPU, and thread selection;
- default transitions;
- beat reactions and automatic edit controls;
- render, queue, job list, progress, errors, retry, and cancellation.

These belong in the editor's Render/Deliver inspector, backed by AR's typed
VME preflight/render job contract. Spinners and disabled controls must be
derived from the exact job ID and durable phase, not a local boolean.

## Rich property surfaces

The donor contains substantial popovers and inspectors for:

- transition selection;
- clip audio, motion, transform, opacity, speed, effects, presets,
  keyframes, and beat reactions;
- text content, typography, fill/box/stroke/shadow, alignment, motion, and TTS;
- layer/track volume, opacity, blend, effect stack, beat behavior, and
  normalization;
- project background controls.

These remain contextual editor inspectors. They should use exact AR project
commands with optimistic revision checks. Do not turn them into global
Settings and do not drop advanced dictionaries merely because the ordinary
view begins with fewer controls.

## Projects and JSON Studio

Preserve:

- current and named project workflows;
- Save As;
- project list/load/delete;
- validation and recovery;
- raw JSON view;
- structured builders for output, timeline, clip, beat reaction, and recipes;
- snippet library;
- JSON patch authoring and preview;
- changed-path and before/after diff views.

The JSON Studio is expert functionality and should be progressively disclosed
inside a project inspector. It must operate on a revisioned project document,
preview patches before apply, and reject stale revisions rather than silently
overwriting newer edits.

## Music and audio generation

The donor's Production Tracks and Audiogen surfaces expose project-aware music
and sound-effect generation, styles/recipes, optional assets, job state, and
timeline insertion. Preserve the useful recipes and generation parameters
through `vme.audio` and shared media artifacts. The generation workspace
belongs in `Create > Music & Audio`; the editor should expose a bounded
"create and insert" action carrying the current project/timeline selection.

### Incomplete donor feature: Production Tracks

`web/src/production_tracks.js` looks up `btnProductionTracks` and positions its
popover against that element. The static HTML contains `productionTracksPicker`
but no `btnProductionTracks`. The module is declared as a boot dependency, yet
the current boot sequence does not call `ProductionTracks.init()`.

This is an incomplete/unreachable donor feature, not a candidate for deletion.
AR should preserve the intended helper by rebuilding it against the unified
Music & Audio service and adding explicit, tested entry points. Do not copy the
missing-selector behavior.

## TTS surface inside VME

The VME TTS modal contains three scopes:

1. Project TTS: mode, provider, model, voice, format, SRT size/words,
   fallback, asset directory, SRT/online/save-assets flags, and exact params.
2. Timeline Text: scope, text track, SRT import, replace-source behavior,
   locate, diagnostics, retry, cancel, and generate.
3. Global defaults: provider, model, voice, format, SRT behavior, fallback,
   provider classes, and exact params.

AR mapping:

- provider/account configuration moves to unified Settings;
- durable speech defaults move to Settings > Creation;
- synthesis and voice/model parameters move to Create > Speech;
- timeline scope, selected text clips, SRT import, replace-source, retry,
  cancel, and insert/apply remain contextual editor actions;
- generated speech and captions return stable AR artifacts and lineage.

The contextual VME adapter must preserve project/global distinction instead of
collapsing both into one setting.

## AI, providers, and creator operations

### Provider and project policy

The AI endpoint surface includes provider, model, discovered metadata, base
URL, credentials, structured-output mode, Codex sandbox/thread/approval/CWD/
binary, Grok binary, local-provider permission, concurrency, timeout, project
directory, maximum subagents, skill set, routing preset, custom JSON, params,
headers, test, and compatibility behavior. It also contains saved-connection
CRUD, session credentials, provider classes, route presets, and exact
specialist-role overrides.

AR mapping:

- credentials, provider login, provider defaults, and compatibility policy go
  to Settings > Intelligence;
- installed CLI state and updates go to Models/Components;
- model definitions, endpoints, placements, and routes go to Models;
- per-project provider/route overrides remain in the project inspector;
- exact request parameters remain visible in advanced project or operation
  inspectors.

### AI Full Video

The donor exposes brief, title, project, director/media connections, strategy,
format, duration, shot count, quality, sources, audio, narration, render,
director requirement, paid-operation confirmation, resume, cancel, start,
status, and log.

Preserve this as a creator workflow backed by a selected AR creator
sub-orchestrator and exact VME project operations. It should not create a
second hidden orchestration system.

### AI Images & Video

The donor exposes profile, kind, workflow, model, aspect, resolution, quality,
format, count, duration, prompt, sources, paid confirmation, add-to-timeline,
cancel, generate, status, and job log.

Preserve the creator parameters in `Create > Image & Video`, with a contextual
"add to this project/timeline" handoff. Provider/model management remains in
Settings/Models.

### Old VME Orchestrator Workspace

The donor has endpoint, skills, tools, companions, prompt, apply mode,
subagents, concurrency, mock mode, specialist roles, run/cancel/generate,
plan JSON, context summary, and validation controls.

Do not transfer this as a second orchestrator. Its useful creator-planning
behavior belongs to an explicit AR creator sub-orchestrator capsule. The
selected capsule owns chat, Canvas, process, team, context, artifacts,
evidence, permissions, and recovery through the common orchestrator fabric.

## GPU, model, asset, and storage surfaces

- GPU detection, stats, model readiness, optional downloads, and placement
  move to Models and Operations.
- Optional music assets use AR component preflight/install/update/repair/
  remove workflows and shared-blob/reference accounting.
- Storage quotas, cleanup planning/execution, and WebView maintenance move to
  Settings > System and Operations. Destructive cleanup always shows exact
  targets, reclaimable bytes, references, and recovery limits before apply.
- Donor private ports and paths are compatibility/diagnostic details, not
  ordinary controls.

## Detachable editor contract

The current donor does not implement a general detached-window contract. AR
must add it deliberately:

1. Embedded and detached editor views open the same `project_id` and canonical
   versioned Job/Project Document.
2. Commands include expected revision/change token and are accepted or
   rejected by the one project authority.
3. Views receive bounded snapshot plus ordered revision/event catch-up through
   the AR connection plane. A browser-to-browser channel may accelerate view
   hints but is never authority.
4. Each view keeps only visible local presentation state. It does not copy the
   timeline job, media bytes, render queue, or backend operation.
5. Closing a view unsubscribes and releases media resources; it never cancels
   a render or project operation. Cancel remains a separate exact command.
6. Multi-monitor layout restoration is versioned, bounded, optional, and
   independent from the project document.

The same detachable-view pattern should later support logs, training monitors,
media previews, artifact comparisons, and selected orchestrator chat.

## Selector, listener, and variable findings

- Static HTML has no duplicate IDs.
- The explicit module/listener registry is a useful donor pattern: modules
  declare dependencies and listener owners can clear/rebind their exact
  registrations.
- One literal JavaScript ID reference is absent from HTML:
  `btnProductionTracks`, described above.
- A naive literal scan reports some controls without direct references because
  the donor intentionally binds families through prefixes, maps, and helper
  functions. AR migration must resolve those mappings before calling a control
  unbound.
- DOM IDs are not wire contracts. Every transferred control needs an explicit
  mapping to its AR field name, scope, type, constraints, visibility,
  requirement rule, capability, operation, and response state.

## Performance and memory requirements

VME is the donor most likely to expose resource traps if copied wholesale.
The AR transfer must enforce:

- one canonical project/job state, never an embedded copy plus a detached copy;
- one render/generation operation per job ID regardless of how many views are
  open;
- virtualized media, project, export, and job lists;
- viewport culling for large timelines and bounded waveform/thumbnail data;
- lazy media decode and preview activation;
- explicit cleanup of event listeners, timers, fetches, streams, object URLs,
  media elements, waveform buffers, and observers on view disposal;
- a shared event subscription with selector-based updates rather than donor
  polling loops per panel;
- coalesced timeline/event rendering and no full-project serialization on
  every pointer move;
- optimistic local gestures followed by exact revision-checked commands, with
  deterministic resync on conflict;
- hidden and background detached views reducing or suspending detailed paint
  and telemetry work;
- bounded undo/redo and presentation caches whose durable source remains the
  AR project authority.

No Web Worker, offscreen renderer, caching trick, or speculative prefetch
should be added merely because it sounds fast. Add concurrency only where
measurement shows it removes a bottleneck and ownership/cleanup remains clear.

## Preserve / improve / unify / retire

| Donor element | Disposition |
| --- | --- |
| Timeline, preview, media bin, properties, transitions, render depth | Preserve and adapt |
| Project revisions, recovery, JSON Studio | Preserve; improve revision conflicts and progressive disclosure |
| Music/SFX recipes | Preserve; unify under Create and AR artifacts |
| Timeline TTS behavior | Preserve contextually; unify speech engine/default administration |
| AI media/full-video workflows | Preserve; run through an explicit creator sub-orchestrator |
| VME orchestrator UI | Retire as a second authority |
| Provider/credential administration | Unify in Settings |
| GPU/model/install controls | Unify in Models/Components/Operations |
| Storage administration | Unify in Settings/System and Operations |
| Private ports, donor paths, separate shutdown | Retire from ordinary UI |
| Donor module/listener ownership pattern | Preserve as an architectural lesson |
| Production Tracks missing trigger/init | Repair during transfer; do not remove silently |
| Linux VME | Authoritative donor |
| Separate Windows VME | Excluded |

## Transfer gate

Before any VME area is labeled mounted, its migration ledger must account for
every control in that source area and prove:

- exact selector and event binding;
- exact request field and response projection;
- setting/project/session scope;
- defaults, options, units, ranges, and conditional requirements;
- loading, queued, running, cancel-requested, completed, failed, stale, and
  indeterminate behavior as applicable;
- keyboard and pointer access;
- listener/subscription/object-URL cleanup;
- round-trip form/request tests and revision-conflict tests;
- embedded/detached shared-state behavior where applicable.

The donor UI is valuable evidence, not the product architecture. AR should
preserve its editing power while eliminating its duplicated application
boundaries.
