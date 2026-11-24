# Agent Rocko tools, skills, and profiles port audit

Date: 2026-08-30

## Verdict

No. The TQ tool, skill, and profile behavior has **not** been fully adapted into
Agent Rocko.

AR has a strong mediated-tool safety and execution kernel, a real unified
application-service tool projection, and four always-present repository read
tools. That is not the same as the full TQ product tool catalog. Browser,
computer, web, connector, coding/workspace, publication, and specialist
profile/skill breadth remains materially incomplete.

The prior description of Playwright as qualification-only was too broad. The
Playwright runner presently in `tests/browser` is qualification tooling, but
the intended product also requires a Rocko-callable, governed browser tool.
That product binding does not exist yet.

## What is real in AR now

### Production-wired tool kernel

`src/agent_rocko/mediated_tool_builtin.py` always registers:

- `repository.file_hash`
- `repository.local_ref_audit`
- `repository.manifest`
- `repository.read_range`
- `repository.search`

The mediator itself is substantial: sealed catalogs, exact role/skill
visibility, H1/H2/H3 authority, leases and fencing, bounded arguments/results,
durable receipts and replay, cancellation, and exact approval for effects.
There is no ambient generic shell tool.

The production `serve` assembly can also project every request-ready,
non-recursive application service as `application.<capability_id>`. The full
44-capability contract catalog is not the same thing as 44 callable tools:
unbound or runtime-unavailable capabilities are omitted, and recursive chat
capabilities are deliberately excluded.

### Implemented but not production-composed

The following have concrete code and focused tests, but normal master/sub-agent
composition does not inject them:

- `repository.self_build_status`
- `repository.prepare_candidate_file`
- `repository.prepare_candidate_plan`
- `repository.candidate_check_catalog`
- `repository.run_candidate_check`
- `web.fetch`
- `publication.commit_reviewed`
- `publication.push_reviewed`
- `publication.verify_reviewed`

`src/agent_rocko/orchestrator_fabric.py` currently calls
`default_mediated_tool_registry(application_tool_catalog=...)`; it does not
pass the self-build preparer, candidate runner, or a backend tool catalog in
ordinary chat or recursive execution.

### Names/contracts without a production backend

AR declares worker roles, inline skills, phase routes, and reviewed backend
contracts for web, browser, computer, creator, and publication. Browser,
computer, dedicated creator, web, and publication worker routes currently have
no matching production tool catalog injected. A selected recursive route with
no visible tool fails closed.

The concrete `ReviewedExternalOperation` browser/computer/creator bindings in
the current tree are test fixtures, not a product runtime.

## Playwright product status

Current facts:

- TQ implements Playwright/Camoufox as a product browser stack with at least 38
  conditionally registered runtime tools plus browser-plan tools.
- TQ covers owned sessions, navigation, accessibility snapshots, deterministic
  actions, forms, extraction, observation, screenshots, tabs, uploads,
  downloads, mobile emulation, routes, HAR, traces, pixel actions, persisted
  snapshots, journals, and replay/code generation.
- TQ exposes a bounded six-tool browser MCP subset to native Codex/Grok
  delegation and owns session cleanup.
- AR's CPython 3.14 foundation constraints include Browserforge, Camoufox, and
  Playwright, but the promoted lean rootfs, product component catalog, wheel
  dependencies, application-service catalog, and production tool registry do
  not provide an AR browser capability.
- `tests/browser` drives the served UI from outside the product. That proves UI
  qualification only.

Required interpretation from this checkpoint onward:

- Playwright/browser automation is an intended **optional first-class AR
  product capability**, not merely a test helper.
- It must use the one AR Python and one mediated authority/resource/logging
  plane, remain absent from the lean default when not selected, own bounded
  browser processes/sessions/artifacts, and add no public port.
- The qualification runner and product browser tool are separate compositions;
  using Playwright for tests does not satisfy the product-tool requirement.

## Skills, roles, and profiles

Current AR routing policy, after the 2026-08-31 truthful read-plane correction,
contains:

- 11 hard-coded roles
- 12 inline skills, with six effect-only skills disabled
- 6 production phase routes

The core orchestrator, reviewer, application-service, and repository paths are
real. `browser.control` has a real read-only `status`/`session.list` projection.
Self-build, web, computer, creator, and publication roles and skills remain as
dormant vocabulary, but their production phase routes are absent and their
effect-only skills are disabled until durable recursive approval resume exists.

The TQ donor currently contains:

- 59 parsed Markdown profiles, including 20 auto-route profiles
- 18 maintained `SKILL.md` procedures
- 33 curated executable JSON skills

TQ actually loads and routes these records and binds tool floors/allow/deny
policy to specialist profiles. AR does not contain a built-in `SKILL.md`
catalog or curated executable skill catalog. `AgentSkillPackageAuthority` is a
robust import/review/publication mechanism, but it is not production-composed
and its current construction is exercised only by tests. Mechanism presence is
not donor-skill transfer.

Important missing behavioral families include:

- browser-agent, pixel-agent, and web-automation behavior;
- web search/adapters/workflows;
- broader repository/file/code/map/diff/patch tooling;
- GitHub plus mail/communications connectors and their specialists;
- coding, repair, testing, verification, security, and repository profiles;
- speech, Omni, ComfyUI, VME/video, audio, image, and real-media specialist
  tool floors;
- native CLI profile/skill/browser projections.

The transfer target is not a blind copy of 282 TQ decorators or 59 profile
files. Each useful donor behavior needs an explicit `adapt`, `unify`,
`optional`, `retire`, or `reject` disposition, followed by an AR-owned
contract, implementation, authority/scopes, role/skill binding, dependency and
process lifecycle, remote exposure where applicable, artifacts/receipts/logs,
and qualification evidence.

## Live and source evidence from this audit

- Full ordinary repository gate: 2,166 passed, 10 skipped, and 399 subtests
  passed in 553.81 seconds.
- Ruff over `src`, `tests`, and `agent_rocko`: passed.
- A real default source `serve` run advertised all 44 application contracts.
  It reported 26 available/request-ready capabilities, 6 degraded but
  request-accepting capabilities, 8 unavailable capabilities, and 4 degraded
  non-request-accepting capabilities.
- The same run returned a clean whole-product shutdown receipt with zero
  registered or cgroup survivors; port 10190 closed and no matching Python
  server remained.

Passing tests establish consistency of the implemented contracts. They do not
establish donor parity: several tests intentionally assert unavailable
bindings, absent backends, non-mount-ready donor surfaces, or fail-closed
deferred behavior.

## Correct transfer order

1. Make Playwright/Camoufox an optional AR product browser backend under the
   existing mediator, resource broker, cancellation, artifact, logging, and
   zero-survivor lifecycle.
2. Adapt the browser-agent/web-research behavior and bounded native CLI MCP
   projection.
3. Create the itemized tool/skill/profile behavior-transfer ledger and import
   retained specialist policies as versioned AR capability packages.
4. Production-compose the already implemented self-build, candidate-check,
   web, and publication tools only for exact roles/skills.
5. Adapt web/search and repository/coding/workspace tools without introducing
   an uncontrolled generic shell.
6. Add connectors as optional governed packs.

This audit makes no claim that those steps are implemented. It supersedes any
earlier statement that all TQ tools, skills, profiles, or Playwright product
behavior had already been ported.

## Post-audit retained-behavior discovery addendum

The exact 110-entry profile/skill preservation library is now searchable
through the authenticated `implementation.read` donor-behavior action. Search
is bounded to 512 UTF-8 bytes and 16 terms, supports kind filtering, and can
filter entries whose declared donor tool requirements are absent, satisfied,
or empty. It returns source and instruction hashes plus explicit
`preserved_unqualified` and `production_routing_enabled: false` truth.

This closes a discovery gap: Rocko and remote operators can now find retained
specialist behavior by name, description, kind, or donor tool ID without
loading every entry. It deliberately does not execute curated donor recipes,
add donor-name aliases, qualify a skill, or production-route a profile. Focused
behavior/self-awareness verification passed seven tests and Ruff passed.

## Superseding planning and fleet-discovery addendum

Read
`docs/reports/harness/2026-08-30-AR-TQ-PLANNING-AND-FLEET-DISCOVERY-CLOSURE-REPORT.md` before
making further fleet, model-routing, or planning claims.

The production application catalog at this checkpoint contained 47
capabilities. `orchestrators.plan` is in the explicit whole-capability
read-only mediated set. `models.fleet` is instead a reviewed mixed-action
capability: observational actions use `application.models.fleet`, while
load/release/team mutations exist only on the approval-bearing
`application.models.fleet.effects` projection:

- allocation preview reuses exact operation routing, specialist skill/tool
  visibility, reviewed DAG, and H2 projection without creating an operation or
  lease;
- five strict versioned optional-engine presets cover vLLM plus stock, Buun,
  Rotor, and Prism llama.cpp;
- preset discovery joins the singular optional-component qualification and
  installed-state authority;
- deterministic selection reports every score term and an exact no-effect
  component plan, while persisting no selection and starting nothing.

The machine-readable 21-tool ledger now has nine production-composed semantic
equivalents. `fleet_list_presets`, `fleet_select_preset`, and
`reasoning_allocation_preview` are composed. `fleet_load_preset` remains
missing, and aggregate fleet status plus inference-team catalog/plan/apply/
status/release remain partial.

This addendum does not claim all 59 donor profiles, 18 maintained procedures,
or 33 curated donor skills are production-routed. The 110 retained behavior
records remain searchable preservation evidence, while only independently
qualified immutable AR skill packages can enter active skill search.

## Direct TQ workspace-manifest adaptation, 2026-08-31

TQ's useful `system_workspace_manifest` behavior is now adapted as the
always-present `repository.manifest` mediated tool. It reuses the existing
`repository.read` and `tool.invoke` authorities plus
`repository.tool-inspect`; it adds no dispatcher, role, skill, service, port,
process, dependency, or schema. The result is content-free and deterministically
reports bounded file/directory counts, extension counts, a file sample, largest
files, exclusion counts, and explicit coverage/projection truncation.

AR retains the donor's default hidden-file exclusion and dependency/cache-tree
skips, with hidden entries available only by explicit manifest opt-in. The
shared walker now also caps all observed directory entries before sorting,
cooperatively checks cancellation, rejects Windows reparse points as link-like,
and revalidates containment and stable identity before opening every queued
directory or file. Both manifest and the existing search tool bound aggregate
UTF-8 result material below their 60-KiB executor contracts. The complete
mediated-tool file passes 37 tests; targeted Ruff passes.

## Restricted coding-search adaptation, 2026-08-31

The next bounded coding-tool gap is closed directly in `repository.search`
version `1.1.0`: optional `safe_regex_v1` matching now shares the existing
repository authority, inspection skill, traversal, cancellation, stable
snapshot, durable receipt, and result artifact. Only fixed-width donor syntax
is accepted, and compilation happens before any workspace scan. Literal mode
is unchanged by default and retains Unicode casefold behavior with correct
original-text preview coordinates.

The accepted resource envelope adds a 64-KiB safe-regex line bound, a
nine-second elapsed regex deadline, unconditional per-line cancellation, and
single-link-file enforcement. The full mediated-tool file passes 55 tests and
the two exact headless/self-awareness catalog checks pass; Ruff is clean. This
is not evidence for `repo_map`, an index service, broad regex, a coding
dispatcher, or any new role/skill/service/process/dependency/port/UI surface.

## Direct TQ local-reference audit adaptation, 2026-08-31

TQ's `system_local_ref_audit` is now adapted as always-present read-only
`repository.local_ref_audit` under the existing repository authorities and
inspection skill. The donor's useful missing-local-reference check remains,
but AR adds bounded stable traversal, cancellation, exact receipts/artifacts,
content-free projections, and honest syntax/coverage truth rather than copying
the donor registry or broad regular expressions.

The declared scanner covers exact href/src attributes, CSS `url()` without
escapes, and complete unescaped static-string fetch/import forms across
HTML/HTM, CSS, JS/MJS/CJS. It ignores comments, strings, `data-src`, and
`prefetch`; ambiguous slash/template syntax and escaped/dynamic expressions
fail closed. Entity/percent decoding and query/fragment removal happen before
portable containment. Windows ADS and reserved-device components, absolute or
drive paths, traversal, symlink/reparse/multi-link targets, unstable identity,
and every file/depth/byte/reference/token/result excess are rejected or
explicitly truncated before unsafe access.

The complete mediated-tool file plus exact headless catalog gate passes 63
tests and targeted Ruff is clean. This added no framework, dependency, index,
daemon, service, process, role, skill, route, public port, UI, model/GPU work,
or network operation.

## Superseding recursive-route truth, 2026-08-31

The earlier 11-phase inventory is no longer current. Production policy
`agent-rocko.default@1.9.0` retains 11 role definitions and 12 skill
definitions but exposes only six phase routes: chat, application-service
observation, browser observation, repository analysis, repository read tools,
and independent review. The recursive self-build, web-research,
computer-control, creator, and publication routes were removed because they
cannot cross the existing recursive approval boundary. Their six effect-only
skills (`repository.command-test`, `repository.self-build`, `web.research`,
`computer.control`, `creator.execute`, and `publication.execute`) remain
retained but disabled. `repository.tool-inspect` remains enabled.

Browser is the sole current specialist tool projection: read-only
`application.browser.control.observe`, accepting only `status` and
`session.list`. Mutation remains on the ordinary master/API exact-approval
path. The fabric's existing exact capsule capability intersection, role/skill
visibility, unavailable-service omission, missing-backend rejection, and
approval-tool rejection were not altered. There is no new backend, fallback,
authority, discovery mechanism, service, dependency, process, port, UI, model,
or GPU path.

The exact production/disabled/removed disposition is machine-readable at
`config/product/harness-library/recursive-phase-dispositions.json`. Focused
verification passed in three bounded groups: 21 routing/application/backend
tests, three candidate/self-build contract tests, and three fabric tests.
Targeted Ruff passed, and explicit qualification-only policy construction
validated. Historical qualification evidence remains immutable.
