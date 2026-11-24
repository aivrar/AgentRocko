# Agent Rocko UI theme and visualization research direction

Date: 2026-08-29

Status: research and planning only. No visual UI implementation was started by
this work.

## User direction recorded

- Reuse the valuable UI elements already built and tested in TQ Server, Omni
  Studio, TTS Server, and the Linux Video Maker Editor.
- Do not stack four historical interfaces into one product. Recompose them into
  one Agent Rocko interface organized around user intent.
- The existing dark colors and fonts are acceptable, but explore a more
  beautiful, polished visual system and several selectable theme styles.
- Study projects such as `43PR/dotfiles` and other strong UI repositories for
  ideas only. Do not install or track a separate desktop/theme repository just
  to style AR.
- Account for the four donor interfaces, the six TQ shadow dashboards, and the
  additional AR-native orchestrator, self-awareness, self-build, API, resource,
  component, observability, recovery, and administration surfaces.
- Choose visualizations according to the data and user question, not merely to
  decorate dashboards.
- Plan first. Do not begin UI code until the options have been discussed with
  the user.

## Direct conclusion

The best direction is an AR-owned semantic theme system, distributed as small
versioned data and CSS assets inside Agent Rocko. External repositories are
visual and interaction references, not runtime dependencies. Themes must apply
to every dashboard and editor through shared semantic tokens, while specialist
workspaces retain the interaction patterns that make them useful.

The existing donor family is a strong starting point. It needs consolidation,
hierarchy, polish, and alternatives; it does not need to be discarded.

## Current donor UI audit

### Shared visual ancestry

The four donor UIs are already close enough to map cleanly into one token set:

| Donor | Main dark surface | Main accent | Type direction | Shape |
| --- | --- | --- | --- | --- |
| TQ Server | `#080b10` through `#242d3d` | `#4d94ff` | DM Sans/system plus JetBrains Mono/Cascadia | 6-10 px |
| Omni Studio | `#0b1017` through `#1d2735` | `#58a6ff` | Segoe/system plus Cascadia/Consolas | 8-12 px |
| TTS Server | `#0d1117` through `#1c2128` | `#58a6ff` | Segoe/system plus Cascadia/Consolas | 6-8 px |
| Linux VME | `#0f1117` through `#1d212c` | `#4f8bf0` | system sans plus Cascadia/Consolas | 4-6 px |

All four use cool near-black layers, blue interaction accents, subdued borders,
light neutral text, monospaced technical detail, and green/amber/red state
colors. This is an excellent migration condition: most donor-specific colors
can be translated to semantic roles without visually shocking existing users.

### Useful donor strengths

- **TQ Server:** rich chat rendering; plans, activity, models, debug detail,
  running-model sidebar, artifact Canvas, and progressive technical evidence.
- **Omni Studio:** the most coherent donor application shell; grouped vertical
  navigation; creator-oriented tabs; workflow, engine, queue, audio, model, and
  media-library surfaces.
- **TTS Server:** a compact task progression through setup, runtime, voices,
  testing, jobs/editor, logs, waveform, chunks, and output work.
- **Linux VME:** a serious three-pane editing workspace with media library,
  preview, properties, timeline, render controls, and specialist AI/TTS panels.
- **TQ isolated side work:** six design-rich but operationally unqualified
  dashboards covering model metering, context/memory, evaluation, incidents,
  governance, and training. Their schemas, reducers, tables, timelines, meters,
  comparison views, and safe preview patterns are useful donors.

### What should not be carried forward as architecture

- TQ's roughly 1.58 MB monolithic `ui.html` should not become the new shell.
- The six isolated React/Next/Vinext projects should not bring six dependency
  graphs, build systems, applications, servers, or ports into AR.
- Omni and TTS should not remain separate tab trees for overlapping speech,
  jobs, models, logs, and media behavior.
- VME should retain its editor grammar, but it should consume the shared AR
  theme, artifacts, projects, operations, and inspectors rather than look like
  a foreign application.
- Donor hard-coded colors should become mapped compatibility aliases during
  migration, then semantic tokens.

There is currently no Node/front-end package manifest at the AR repository
root. Theme planning therefore adds no dependency or hidden toolchain today.

## What to take from 43PR and similar desktop projects

### 43PR/dotfiles

Source: <https://github.com/43PR/dotfiles>

Useful ideas:

- Restraint: monochrome surfaces and a limited visual vocabulary can feel more
  polished than a dashboard where every card competes for attention.
- Small, direct interactions: opacity switching, compact status controls, and a
  thumbnail-based wallpaper chooser demonstrate discoverable controls without
  a large settings maze.
- Consistency across bar, launcher, lock/logout, media, and system tools.
- A quiet visual base that lets content, media, and urgent state provide color.

Do not take:

- Hyprland, Waybar, Rofi, Quickshell, wallpaper tooling, package lists, or its
  desktop installation model. Those solve a different product problem.
- A desktop-rice layout as the information architecture for a large AI suite.

43PR is therefore a strong reference for the **Rocko Mono** visual character,
not a UI dependency or complete dashboard design.

### end-4/dots-hyprland

Source: <https://github.com/end-4/dots-hyprland>

Useful ideas:

- Usability-first presentation rather than decoration-only theming.
- Material-style semantic colors derived from a chosen visual source.
- Live previews, coherent overlays, and a recognizable design language across
  many distinct tools.
- Showing potentially consequential install commands before execution is a
  good parallel to AR's preview, exact target, confirmation, and receipt model.

Do not adopt its compositor, QML shell, installer, AI sidebar, or dependency
stack. AR should adapt the design principles to its existing authenticated web
shell and durable commands.

### Caelestia shell

Source: <https://github.com/caelestia-dots/shell>

Useful ideas:

- Separate scale controls for rounding, spacing, padding, and typography.
- Design tokens for component sizes, animation durations, and motion curves.
- Dark/light and dynamic color schemes exposed as ordinary settings.
- Optional dashboard sections and refresh rates rather than making every live
  widget mandatory.
- Compact, persistent, and per-monitor presentation choices.

The heavy Quickshell/Qt and desktop-service dependency list is a clear reason
to borrow the token model, not the implementation.

### scottbass3/shell

Source: <https://github.com/scottbass3/shell>

Useful ideas:

- A live theme designer with create, duplicate, rename, import, export, and
  delete actions.
- Appearance modes such as framed, top-bar-only, and floating islands.
- Optional dependencies that reveal only the feature they enable and a visible
  dependency overview.
- User-configurable tool areas and a built-in theme picker.

AR should adapt this as token-safe theme editing and saved layouts. Imported
themes must be data only and may never execute CSS, script, shell, or Python.

### malhashemi/dotfiles and nerdkill/dotfiles

Sources:

- <https://github.com/malhashemi/dotfiles>
- <https://github.com/nerdkill/dotfiles>

Useful ideas:

- One palette source propagates consistently to every application.
- Static, dynamic, dark/light, opacity, and refresh operations are separate
  settings rather than unrelated themes.
- Theme folders are portable, inspectable, and easy to back up.
- A broad preset catalog can share one exact schema instead of separate CSS
  implementations.

AR should use one versioned semantic JSON schema and CSS-variable projection,
not their scripts, symlink managers, or external palette generators.

### AMOLED/glass references

Source: <https://github.com/ultimateBroK/dotfiles>

Useful ideas:

- Deep black surfaces, subtle translucent elevation, and thin neutral borders
  can be an attractive optional style.
- Async/debounced live panels and cached search/resource views align with AR's
  responsiveness requirements.

Glass, blur, glow, and animation should be optional, bounded, and easy to turn
off. They must not reduce text contrast, consume material GPU resources, or be
the only way hierarchy is communicated.

## Non-theme repositories worth studying for AR dashboards

These are interaction and visualization references only:

| Repository | AR should study | AR should not inherit |
| --- | --- | --- |
| [Grafana](https://github.com/grafana/grafana) | panel hierarchy, time-range controls, dashboard variables, annotations, metric-to-log drill-down, split comparison, alert context | plugin sprawl, generic query-builder complexity, or a second observability stack |
| [Netdata](https://github.com/netdata/netdata) | high-frequency resource charts, synchronized time navigation, exception-first summaries, anomaly overlays, single-node to fleet scaling | its service, cloud connection, collectors, or closed-source UI implementation |
| [Langfuse](https://github.com/langfuse/langfuse) | trace/session/observation hierarchy, request waterfalls, agent graphs, token/cost attribution, evaluations, releases, and filtering | a separate telemetry database/SDK or capture of private prompt content by default |
| [n8n](https://github.com/n8n-io/n8n) | legible workflow DAGs, per-node execution state, exact node input/output inspection, retries, and run history | turning AR into a workflow-only product or importing its large platform stack |
| [Open WebUI](https://github.com/open-webui/open-webui) | calm chat-first entry, model comparison, embedded artifacts, responsive layouts, usage/evaluation views | another inference manager, database, plugin runtime, or duplicated model authority |
| [OpenHands Agent Canvas](https://github.com/OpenHands/OpenHands) | persistent agent conversations, local/remote backend visibility, automations, and control-center framing | another agent runtime, ingress, sandbox owner, or backend-selection authority |

## Recommended AR theme architecture

### 1. One semantic token authority

Components ask for meaning, never a donor color name. The minimum families are:

- canvas/background, recessed, surface, elevated, overlay, input;
- border, divider, focus, selection, hover, pressed, disabled;
- text primary, secondary, muted, inverse, link, code;
- accent primary and secondary;
- success, warning, danger, information, unknown, stale, partial, blocked;
- typography roles, weights, sizes, line heights, and mono roles;
- spacing, control height, density, radii, border weight, shadow, and blur;
- motion durations, easing, reduced-motion behavior, and live-update emphasis;
- chart grid, axis, tooltip, selection, categorical, sequential, diverging, and
  uncertainty palettes;
- creator-specific media canvas, timeline, clip, playhead, waveform, node, and
  selection roles.

Donor compatibility aliases can map old variables such as `--accent-blue` or
`--timeline-bg` to these tokens while surfaces are migrated.

### 2. Themes are data, not packages

A theme should be a bounded, versioned JSON document shipped or saved inside
AR. It may select approved font assets and token values. It cannot contain
arbitrary CSS, JavaScript, URLs, commands, executable templates, or filesystem
paths.

Required behavior:

- schema validation and safe fallback to the built-in default;
- live preview with Apply, Revert, and reset;
- import/export with exact schema/version and validation report;
- built-in themes immutable, user themes stored separately;
- upgrade migration without overwriting user themes;
- contrast and chart-palette checks before a theme is accepted;
- no network access and no external theme update service;
- no new Python environment, public port, daemon, or runtime package.

### 3. Separate visual dimensions

The user should be able to change these independently:

1. **Color scheme** - preset, light/dark, accent, optional dynamic palette.
2. **Density** - comfortable, compact, or touch-friendly.
3. **Shape** - precise, softly rounded, or strongly rounded.
4. **Elevation** - solid, subtle translucent, or glass-like where supported.
5. **Motion** - full, restrained, or reduced/off.
6. **Data palette** - normal, color-vision-safe, monochrome/patterned, or high
   contrast.
7. **Workspace layout** - Minimal, Standard, Operations, Creator, or a saved
   user layout. Layout is not a permission or capability mode.

This avoids multiplying every combination into a different theme pack.

### 4. Candidate built-in presets

These are candidates for visual review, not implemented choices:

- **Rocko Midnight** - the refined donor baseline; blue-black layers, clear
  cool-blue focus, quiet borders, and balanced density. Recommended default.
- **Rocko Mono** - 43PR-inspired near-monochrome surfaces with color reserved
  for selection, media, and meaningful status.
- **Material Dynamic** - a user-selected accent or optional image-derived
  palette projected into AR semantic roles; never dependent on Matugen.
- **Obsidian Glass** - AMOLED surfaces, translucent elevation, and thin neutral
  borders; blur automatically reduces or disables under reduced-effects mode.
- **Studio Neon** - restrained cyan/purple creative accents for media work; no
  permanent glow around text and no animation-heavy dashboard default.
- **Daylight Paper** - a genuine light theme designed from semantic tokens, not
  a mechanically inverted dark theme.
- **High Contrast** - strong focus indicators, reinforced boundaries, no
  color-only status, and a tested chart palette.

The current donor look can also remain as a temporary **Classic** compatibility
preset during migration.

### 5. Fonts

The current sans-plus-mono pairing is appropriate. For a self-contained Linux
product, the final selected fonts should be bundled as a small, licensed WOFF2
asset set rather than assuming Segoe UI, Cascadia Code, DM Sans, or JetBrains
Mono is installed. Exact font choice and license packaging should be decided
after visual comparison. Theme files may select only bundled/approved families
and system fallbacks.

## Unified product information architecture

The existing concept direction remains sound:

- **Chat** - master Rocko, explicit sub-orchestrator chats, typed results,
  approvals, evidence, and contextual inspectors.
- **Work** - active operations, orchestrator control center, task graphs,
  schedules, reviews, attention queue, and resumable work.
- **Create** - speech, image, video, music, sound effects, enhancement, Comfy
  workflows, and model playgrounds organized by outcome.
- **Media** - shared library, player, Canvas, lineage, comparison, manifests,
  and actions into projects.
- **Projects** - creator projects, VME projects/timelines, workspaces,
  collections, revisions, and deliverables.
- **Operations** - Observe, Evaluate, Respond, Govern, and Investigate.
- **Settings** - appearance, providers, engines, components, remote API,
  permissions, storage, updates, recovery, and advanced configuration.

The exact same entity identity should connect ambient status, chat summary,
expanded detail, inspector, dedicated workspace, and detached window. A theme
must work at every depth.

## Visualization map for AR

### Global status and ordinary chat

- Compact status chips for running, waiting, blocked, stale, recovered, or
  attention-needed state.
- Sparklines only where recent direction matters.
- Segmented capacity bars for bounded resources.
- Inline progress with stage labels; no meaningless spinning indicators when
  durable state is available.
- Expandable operation summary leading to the exact trace or workspace.

### Master Rocko, sub-orchestrators, workers, and reviewers

- Hierarchical tree for ownership: master -> sub-orchestrator -> operation ->
  worker/reviewer.
- Execution DAG for dependencies and ready-frontier concurrency.
- Swimlane timeline for what ran in parallel, waited, retried, or was canceled.
- Trace waterfall for model, tool, API, queue, and review latency.
- Message/authority edges shown on demand; avoid an always-animated network.
- Workload matrix for orchestrator versus model/provider/resource allocation.

### Self-awareness and self-building

- Capability/implementation graph with filters for implemented, partial,
  unavailable, blocked, optional, candidate, and qualified state.
- Coverage matrix mapping product capability to source owner, tests, contracts,
  donor evidence, portable proof, and remaining gates.
- Candidate pipeline from request -> impact analysis -> isolated change -> tests
  -> review -> qualification -> staged promotion -> rollback readiness.
- File/module impact graph and exact diff/evidence inspector.
- Versioned timeline of builds, promotions, failures, recoveries, and learned
  policy changes.

### Models, routes, endpoints, and resources

- Grouped table as the reliable default; cards only for a small device count.
- Fleet hierarchy and optional topology map for host -> accelerator group ->
  device -> placement -> sequence/job.
- Segmented VRAM/RAM bars distinguishing physical, allocatable, reserved,
  weights, KV/cache, activation estimate, foreign use, and truly free capacity.
- Time-series lines/areas for utilization, throughput, latency, thermal state,
  and queues with synchronized cursor and time range.
- Heatmap for many-device pressure or queue state.
- Queue-age distribution and SLO threshold bands rather than a single average.
- Route decision chain and fallback tree with explicit reasons.
- Quality/latency/cost scatter plot for model/route tradeoffs.

### Context, memory, and history

- Stacked occupancy timeline for system, conversation, tool results, recalled
  memory, attachments, reserve, and remaining headroom.
- Pressure bands and event annotations for compaction, prune, truncation,
  fallback, projection, and recovery.
- Memory provenance graph and lifecycle timeline.
- Recall table with trust, confidence, freshness, scope, and why-used detail.
- Archive search results with session/orchestrator facets and a readable replay
  timeline.

### Evaluation and regression

- Candidate comparison table remains the authority.
- Dumbbell/slope views for baseline versus candidate deltas.
- Scatter plots for quality versus latency/cost/resource use.
- Distributions or box plots when sample variation matters; do not conceal it
  behind one mean score.
- Regression heatmap across suites, capabilities, models, and builds.
- Gate matrix for pass/fail/unknown/insufficient-evidence readiness.
- Paired artifact comparison for media evaluation and exact provenance.

### Incidents, governance, updates, and recovery

- Correlated incident timeline with annotations and durable event links.
- Dependency/service map colored and labeled by health, freshness, and blast
  radius; a table alternative is mandatory.
- Alert/attention queue ordered by severity and actionable next step.
- Configuration diff, drift matrix, approval queue, and append-only audit
  timeline.
- Update/build/recovery pipeline with current, candidate, rollback, and
  qualification state.
- Disk/CAS treemap or grouped bars for large ownership categories, followed by
  exact file/artifact tables and safe cleanup preview.

### Logs, traces, and remote API

- Virtualized structured event stream with severity, subsystem, operation,
  orchestrator, correlation, and time facets.
- Trace waterfall with jump-to-log and jump-to-artifact behavior.
- Error aggregation by stable signature without hiding individual events.
- Route/service map plus table for public API, private workers, and remote
  clients.
- Latency/throughput/error time series and active-client/request tables.
- OpenAPI explorer and exact request/response examples belong in a dedicated
  technical inspector, not on every operational dashboard.

### Speech Studio

- Waveform and chunk/segment timeline as primary editing views.
- Transcript/caption alignment with word or segment timing.
- Spectrogram only when technically useful and explicitly opened.
- Side-by-side voice/engine comparison with synchronized playback.
- Long-form job stages, chunk failures, retry boundaries, and stitch state.
- Clear technical validation for duration, sample rate, loudness, clipping,
  intelligibility, and verification evidence.

### Omni, Comfy, and multimodal creation

- Comfy workflow DAG with per-node validation, missing requirements, execution
  state, and exact node output inspection.
- Engine queue and staged component-placement view.
- Before/after and reference/result comparison for image, video, audio, and
  enhancement work.
- Generation progress tied to durable operations and Media Library artifacts.
- Model/LoRA/encoder/VAE placement detail in an inspector, not the simple form.

### Media Library, Canvas, and VME

- Virtualized grid, compact list, project grouping, and saved filters.
- Full player with waveform, captions, frame stepping, and range-aware seek.
- Artifact lineage graph linking source, generation, derivatives, review, and
  project placement.
- VME retains a real editing timeline, tracks, clips, transitions, markers,
  playhead, preview, media bin, properties, and render queue.
- Render progress includes stages and timing; resource graphs remain secondary
  unless troubleshooting.

### Optional training workbench

- Dataset length/distribution bars and split/duplicate/filter summaries.
- Immutable recipe facts and resource/disk/duration preflight.
- Training/validation loss curves, learning rate, throughput, memory, and
  utilization with shared time cursor.
- Checkpoint timeline and resume-readiness state.
- Artifact lineage from dataset and recipe through run, checkpoint, evaluation,
  conversion, quantization, qualification, and promotion.

## Visualization rules

- Start with the question the user needs answered, then choose the chart.
- Tables are often the correct authority for exact identities and state.
- Use line charts for change over time, bars for comparison, stacked bars for
  bounded composition, scatter for tradeoffs, heatmaps for dense matrices,
  DAGs for dependencies, trees for ownership, and timelines for events.
- Avoid dashboards made mainly from donut charts. Use a donut only for a small,
  stable part-to-whole question where angle is genuinely useful.
- Avoid speedometer gauges unless a meaningful bounded threshold exists. A
  labeled bar plus trend is usually clearer and cheaper to render.
- Every chart declares units, time range, sample/freshness state, and whether
  data is known, estimated, partial, stale, or missing.
- Unknown is never drawn as zero. Partial totals are visibly partial.
- Status never depends on color alone; use label, icon/shape, and text.
- Provide a table or readable text alternative to topology maps and heatmaps.
- Use color-vision-safe categorical, sequential, and diverging palettes.
- Preserve selection and synchronized time context across chart, trace, log,
  artifact, and inspector views.
- Downsample long time series, virtualize large tables/grids/timelines, coalesce
  live updates, and stop detailed subscriptions when a panel is hidden.
- Animation explains a change; it does not run continuously for decoration.
- Respect reduced motion, high contrast, zoom, keyboard, screen reader, and OS
  scaling from the first shared components.

## No-bloat and maintenance policy

- No external dotfiles/theme repository is installed, cloned into the product,
  executed, or polled for updates.
- No theme-related service, daemon, Python environment, public port, or package
  manager is added.
- Theme assets are small, bundled, offline, versioned, and covered by the AR
  updater like any other source asset.
- The theme layer should use browser-native CSS variables, SVG, Canvas, and
  ordinary DOM behavior where they remain clear and maintainable.
- Existing proven specialist code should be preserved for VME timelines and
  Comfy workflows rather than rewritten merely to claim zero dependencies.
- If one shared visualization/layout library later earns its place, it must be
  pinned, vendored or built into static assets, licensed, used across the
  product, absent from runtime package management, and justified against AR's
  own small primitives. No library should be added per dashboard.
- The shipped portable contains compiled/static UI assets only; a development
  frontend toolchain, if selected later, does not belong in the lean runtime.
- Theme imports are data-only and bounded. No arbitrary CSS or extension code.
- Visual effects degrade cleanly and consume negligible resources while idle.

## Proposed planning sequence before implementation

1. Approve the unified navigation and workspace model.
2. Compare visual mood boards for Rocko Midnight, Rocko Mono, Material Dynamic,
   Obsidian Glass, Daylight Paper, and High Contrast.
3. Choose the default, bundled preset set, font assets, density choices, and
   motion/transparency policy.
4. Freeze the semantic token schema and donor compatibility mapping.
5. Inventory donor UI components by preserve, improve, unify, compatibility,
   or retire disposition.
6. Define the shared shell, inspector, detachable-window, chart, table, status,
   form, media, and operation component contracts.
7. Produce non-functional wireframes for the shell and the highest-risk
   workspaces: chat/work, Operations, Speech, Media/Canvas, VME, and self-build.
8. Review the wireframes with the user before selecting the exact frontend
   implementation/toolchain.
9. Implement one narrow vertical slice against real AR contracts, then expand
   by workspace while retaining donor behavior and tests.

## Questions intentionally left for visual discussion

- Should Rocko Midnight or the quieter Rocko Mono be the default identity?
- Should dynamic color be based on a chosen accent only, or optionally on a
  user-selected image/artwork?
- How strong should translucency, blur, gradients, and motion be in the default
  preset?
- Should technical/operations layouts default to compact while creator/chat
  layouts default to comfortable, or should one density apply globally?
- Which built-in themes should ship initially versus remain future additions?
- Which font pair should be bundled after direct visual and readability tests?

These choices change appearance, not architecture. The semantic-token approach
keeps AR moving while allowing the visual identity to be explored safely.

## Current recommendation

Use **Rocko Midnight** as the conservative starting baseline, build **Rocko
Mono** and **Daylight Paper** alongside it to prove that the token system is
real, and treat Material Dynamic/Obsidian/Studio Neon as optional style
presets. Use the current donor fonts as the visual reference until the bundled
font pair is chosen.

The UI should feel calm at first contact and extremely informative on demand:
chat-first, content-first, exception-first dashboards, progressive inspectors,
and serious detachable workspaces. The external repositories help define the
finish and configurability; AR's own contracts and donor applications define
the product.

## Implementation checkpoint: clean shell authorized and built

After reviewing this direction, the user authorized the general UI foundation
before any of the four donor interfaces or six shadow dashboards are brought
in. ADR 0048 implements that boundary as an AR-owned two-tier shell.

The first implementation uses Rocko Midnight as the default and includes Rocko
Mono, Daylight Paper, and High Contrast to prove that semantic themes are real.
It intentionally does not settle the final font, Material Dynamic, Obsidian
Glass, Studio Neon, detachable-window design, or advanced visualization
primitives. Those remain visual-review choices rather than reasons to delay the
stable navigation and mount contracts.

The shell starts on Home with a short product summary and four direct actions.
Primary navigation groups eleven workspaces under Start, Create, and System;
contextual tabs expose their specialist depth. Donor and shadow-dashboard
surfaces are truthful reserved mount slots until transferred and connected to
real AR services. Implementation and verification details are in
`docs/reports/ui/2026-08-29-AR-UNIFIED-UI-SHELL-FOUNDATION-REPORT.md`.
