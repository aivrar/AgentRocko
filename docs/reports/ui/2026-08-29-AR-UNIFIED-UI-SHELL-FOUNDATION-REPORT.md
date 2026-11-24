# Agent Rocko unified UI shell foundation report

Date: 2026-08-29

Subsequent authority note: ADR 0049 and
`docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md` supersede this early
shell report where they differ. Welcome is now the conditional first route,
and Canvas is a selected-orchestrator view rather than a global primary
workspace. ADR 0050 and
`docs/reports/ui/2026-08-29-AR-FIRST-PARTY-UI-SESSION-AND-CLIENT-REPORT.md` supersede the page
shutdown-token design and verification boundary recorded by this early report.

## Outcome

Agent Rocko now has a clean AR-owned application shell ready to receive the
four donor interfaces and the six shadow-dashboard concepts. It is not one
donor UI enlarged into a product and it is not four applications appended
together. The startup surface is intentionally quiet, while two-level
navigation keeps every major workspace one direct selection away.

No donor UI element was transferred in this operation. This operation creates
the shared visual, navigation, mounting, accessibility, packaging, security,
and lifecycle boundary those transfers will use.

## Implemented files

- `src/agent_rocko/ui/index.html`: semantic shell, top bar, primary navigation
  mount, secondary tab bar, workspace panel, shutdown dialog, skip link, and
  accessible live regions.
- `src/agent_rocko/ui/app.css`: AR semantic tokens, four complete themes,
  density/motion variants, shell and foundation components, focus treatment,
  high contrast, and responsive behavior.
- `src/agent_rocko/ui/app.js`: explicit navigation registry, hash routing,
  keyed workspace-renderer registry, keyboard tab behavior, safe DOM rendering,
  state refresh, appearance preferences, truthful reserved mounts, mobile
  navigation, and guarded shutdown behavior.
- `src/agent_rocko/served_ui.py`: bounded packaged-asset loading, strict route
  allowlist, same-origin security headers, and, after ADR 0050, the scoped
  first-party application-service session transport.
- `src/agent_rocko/ui/application-client.js`: after ADR 0050, the bounded shared
  browser client for the canonical application-service registry.
- `pyproject.toml`: the HTML, CSS, and JavaScript UI assets are package data in
  the AR wheel.
- Foundation, portable-contract, and Linux qualification code understand the
  packaged shell and now use session bootstrap rather than scraping page
  secrets.

## Navigation and mount map

| Group | Workspace | Secondary mounts |
| --- | --- | --- |
| Start | Home | Overview |
| Start | Chat | Rocko; Orchestrators; History |
| Start | Canvas | Workspace; Artifacts |
| Start | Work | Active; Orchestrators; Workers & Review; Schedules |
| Create | Create | Studio; Speech; Image & Video; Music & Audio; Workflows |
| Create | Media | Library; Player; Lineage |
| Create | Projects | All Projects; Video Editor; Deliverables |
| System | Models | Library; Install; Load & Place; Engines; Routes |
| System | Operations | Overview; Observe; Evaluate; Training; Respond; Govern; Investigate |
| System | API | Server; Routes; Clients; Documentation |
| System | Settings | General; Appearance; Providers; Permissions; Storage; Updates; Recovery; Advanced |

This map deliberately presents tasks and outcomes, not the names or ports of
the donor distributions.

## What is live now

- Home reads the current bounded AR health, operation, worker, and artifact
  projection, and provides direct entry to Chat, model loading, active work,
  and Operations.
- Operations Overview reads the current product projection and states the
  shadow-dashboard evidence boundary.
- Settings/Appearance changes Rocko Midnight, Rocko Mono, Daylight Paper, and
  High Contrast; comfortable/compact density; and restrained/reduced motion.
- Whole-product shutdown is exposed through an accessible confirmation dialog
  and now calls canonical `system.shutdown` through the scoped first-party
  application-service client. No secret is embedded in the page.
- Desktop and compact/mobile shell layouts are implemented.

Every other route is a real stable mount point but an honest reserved state.
It says `Not mounted yet` and exposes its exact workspace identity. None of the
fixture-backed shadow dashboards is described as live telemetry.

## Donor and shadow-dashboard destinations

- TQ Chat, Canvas, orchestrator, worker, review, schedule, and model behavior
  will be decomposed into Chat, Canvas, Work, and Models.
- Omni and Comfy capabilities will converge by outcome in Create, with their
  outputs becoming AR Media artifacts rather than a separate Omni application.
- TTS Server depth will converge under Create/Speech and the shared Media plane.
- Linux VME will mount under Projects/Video Editor and use the existing AR
  project/artifact/render authorities. The separate Windows VME remains out.
- Model Meter plus Context/Memory map to Operations/Observe.
- Evaluation & Regression maps to Operations/Evaluate.
- Model Training Workbench maps to Operations/Training.
- Incident Command maps to Operations/Respond.
- Governance maps to Operations/Govern.
- Cross-product traces, logs, replay, evidence, and operator inbox map to
  Operations/Investigate.

## Lean, safe runtime boundary

- No package.json, frontend framework, UI dependency, theme repository, daemon,
  second server, second Python, venv, model load, or GPU operation was added.
- Every packaged UI asset remains under the bounded response ceiling and is
  served only through the exact asset allowlist. Unknown `/ui/` paths receive
  the normal 404 and cannot read the filesystem.
- The content-security policy permits only same-origin scripts, styles, and
  connections; inline code, object embedding, framing, and external theme code
  are not allowed.
- Refresh requests have five-second aborts and detailed polling stops while the
  document is hidden.
- Rendering uses `textContent`, element construction, and `replaceChildren`;
  there is no `innerHTML`, `eval`, `new Function`, or dynamic import.

## Verification

- `node --check src/agent_rocko/ui/app.js`: passed.
- Python compile and focused Ruff checks: passed.
- Two disjoint focused suites covering served UI/portable contracts and the
  CLI/reference client/live harness/remote ingress/import boundary passed 39
  and 54 tests respectively: 93 distinct tests. A final combined shell,
  packaging, and CLI rerun after the renderer/accessibility refinement passed
  68 tests.
- A clean wheel build passed. The wheel contained
  `agent_rocko/ui/index.html`, `app.css`, and `app.js`; final wheel size was
  1,393,810 bytes for this source checkout.
- A local source server started and served the new page/assets. It was stopped
  after verification; no GPU or model was touched. The later ADR 0050 report
  records the current first-party protocol and regression results.
- Automated visual-browser review was attempted but not claimed: the available
  browser-control bundle was rejected by its host runtime before attachment.
  This is a tooling/environment failure, not a page failure. A real visual and
  interaction review at desktop/mobile sizes remains required before visual
  polish is called final.

## Honest remaining boundary

The shell foundation is implemented. The donor workspace transfers, real
shadow-dashboard collectors/views, chat composer, model controls, creator
studios, media browser/player, VME editor mount, advanced visualizations,
font decision, and final style review are later UI work. The current promoted
portable generation `AgentRocko-0.1.0-20260829-145430` predates this shell; no
new 1.24 GB portable was built merely for this early UI checkpoint.

The next normal UI work is still foundation. The exact current order is
product-state/job projection-source inventory, backend aggregate projection
plus bounded cursor authority, browser `ProductStateClient`, durable Settings,
durable Canvas, and the keyed workspace lifecycle. The rationale and ownership
terms are in
`docs/reports/ui/2026-08-29-AR-FIRST-PARTY-UI-SESSION-AND-CLIENT-REPORT.md`. Specialist donor
mounting follows those authorities one qualified vertical slice at a time; it
must not bulk-copy all donor pages at once.
