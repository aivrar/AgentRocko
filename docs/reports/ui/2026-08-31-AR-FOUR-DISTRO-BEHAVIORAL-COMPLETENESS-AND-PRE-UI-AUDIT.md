# Agent Rocko four-distro behavioral completeness and pre-UI audit

Date: 2026-08-31

Status: read-only audit; broad UI implementation remains frozen

## Direct verdict

Agent Rocko is not ready for broad donor UI implementation yet.

The existing first-party shell, navigation, Settings/Canvas foundations,
Conversation/Work baseline, and read-only Operations views may remain. Design
discussion, control inventory, and wire mapping may continue. No new Models,
Create, Media, TTS, Omni, ComfyUI, VME, shadow-dashboard, or specialist UI
surface should be implemented until the non-UI behavioral gate in this report
is closed.

The central correction is that five states must never be combined:

1. donor source or prompt preserved;
2. behavior semantically dispositioned;
3. AR-owned behavior implemented;
4. behavior production-bound and request-ready; and
5. behavior installed and qualified in the current portable Linux product.

Earlier four-donor estimates of TQ 92--95%, TTS 85--90%, Omni/Comfy 78--84%,
Linux VME 88--92%, and overall 86--89% remain useful only as estimates of the
current backend source/control/API port. They are not whole-distro behavioral,
installed-engine, skill/prompt, or current-portable completion scores.

## Audit method and bounded verification

The audit compared the current AR production composition with the four donor
surface catalogs, exact source archives, feature-disposition ledgers, optional
component/lock inventories, routing policy, prompt pipeline, generated API,
and latest portable qualification evidence. The separate Windows VME build
remains excluded.

A focused CPU/static gate covered harness behavior preservation, required-tool
dispositions, routing, creative transfer ledgers, donor file dispositions,
Omni/Comfy locks, TTS locks, and VME optional dependencies. It completed with
55 passing tests and one failure. The failure is real evidence drift in the
VME optional-dependency ledger, described below. No model, GPU, donor daemon,
browser, listener, FFmpeg process, or UI process was started.

## Shared product truth

Current source has one direct planned CPython 3.14.7, no default venv, one
authenticated public ingress on port 10190, one application-service registry,
shared CAS/artifact authority, H2 resource ownership, durable operations,
bounded logs, and coordinated shutdown. The generated current-source API has
50 capabilities across 51 OpenAPI paths.

All 35 optional components are default-off. Thirty-three targets remain
`pending_ar_qualification`; only two targets are marked qualified. Optional
rootfs selection review and bounded Python-group propagation exist, but the
approved request is not yet connected through portable build, independent
qualification, guardian replacement, and installed-state reconciliation.

The latest visibly qualified portable generation remains
`AgentRocko-0.1.0-20260829-145430`. It has 40 capabilities and 40 OpenAPI paths,
not the current source's 50/51. Therefore the August 30--31 harness and creative
work is source-qualified, not yet current-portable-qualified.

## TQ Server and harness

### Strong and real

- The exact behavior archive contains 116 files: 59 Markdown profiles, 18
  maintained `SKILL.md` procedures, and 33 curated JSON skills.
- The exact tool archive contains 42 source files and 239 unique registered
  donor tools.
- A separate 31-file provenance archive covers the 21 donor tool IDs selected
  as critical requirements by retained profiles/skills.
- The AR CEO/master capsule, subcapsules, operations, mailboxes, H2 scheduling,
  independent review, durable chat, exact master-chat approval/resume,
  self-awareness authorities, guarded self-build services, history/recall,
  and mediated application-service projection are substantial production code.
- Of the selected 21 semantic needs, eight are composed, seven are
  conditionally composed, three are partial, one is implementation-only, one
  is intentionally rejected, and one is intentionally retired.

### Incomplete behavior transfer

- The 239-tool donor registry is preservation evidence only. Its manifest sets
  production registry and execution to false.
- All 59 donor profile prompt bodies are byte-preserved, but zero donor
  profiles are production-routed.
- All 18 maintained procedures are byte-preserved, but zero are routed into an
  AR model prompt.
- All 33 curated recipes are byte-preserved, but zero execute. Rejecting TQ's
  mutable generic `run_skill` is a sound safety decision, but no qualified
  immutable replacement executes those retained workflows yet.
- Deterministic re-counting corrects the profile inventory to 238 mandatory
  tool-floor references over 76 unique donor tool IDs. The retained behavior
  catalog now also captures all 14 tool references declared by two maintained
  procedures instead of projecting empty tuples.
- Across profiles, maintained skills, and curated skills there are 307
  requirement references over 105 unique IDs. Eighty-four are covered by the
  239-tool archive and all remaining 21 are covered by the separate critical
  required-tool archive; none lack retained source evidence. This closes
  inventory truth, not AR semantic qualification or production binding.
- A complete 349-record semantic-disposition scaffold now covers every one of
  the 239 tools, 59 profiles, 18 maintained skills, and 33 curated skills. All
  remain explicitly `review_required`, `unassessed`, and
  `preserved_unqualified`; the scaffold deliberately does not invent mappings
  or claim production parity.
- TQ has 20 auto-route profiles. Current AR does not have a profile registry or
  equivalent deterministic profile/intent router.
- Current AR production policy is 11 inline roles, 12 inline skills, and six
  fixed phase routes. Six effect skills are disabled. Recursive self-build,
  web, computer-control, creator, and publication effect routes are absent
  because durable recursive approval/resume is not implemented.
- The base system prompt is one bounded generic Rocko instruction followed by
  exact role and selected-skill instructions. TQ's full profile bodies,
  maintained-skill prompt assembly, memory overlays, plan-mode overlays, and
  broader specialist prompt pipeline are not active.
- Qualified skill-package import/review/publication/search machinery exists,
  but a fresh product has zero published AR-owned packages and the fixed
  routing policy does not resolve a published package into execution.
- MCP and ACP server implementations exist, but normal product startup and
  installed console entrypoints do not compose them.

The honest TQ statement is therefore: core AR harness architecture is near the
earlier 92--95% source/control estimate, but complete TQ tool, profile, skill,
prompt, connector, memory, coding, browser/web/computer, and specialist
behavior parity is not. The profile/skill/prompt transfer specifically is
closer to 3/10 runtime completeness despite 10/10 exact preservation.

## TTS Server

### Strong and real

- Seventeen backend files and two installer programs are exactly preserved as
  non-executing donor evidence.
- The reviewed private gateway and all 19 synthesis adapters plus Whisper
  behavior are retained behind AR's application-service boundary.
- `tts.manage`, `tts.synthesize`, and `tts.transcribe` are production-composed
  and remotely authenticated through the one ingress.
- Static model-aware planning exposes 46 safe public request fields, all 19
  engine profiles, safe examples/default voices, jobs, CAS artifacts,
  cancellation/recovery, ordered VibeVoice references, project grouping, and
  saved-voice transcription.
- The creative transfer ledger has eight of nine tracked TTS seams working or
  bound. The missing seam is qualified optional-engine installation.

### Incomplete behavior transfer

- Zero of the 20 TTS engine/auxiliary lock entries is currently installable.
  Exact source/weight/file hashes, licenses, SBOM, resolved dependency locks,
  and current CPython 3.14 weighted qualification remain incomplete by pack.
- The donor install/repair/remove programs are evidence, not executable AR
  component drivers.
- Current source/control/API coverage may reasonably remain in the 85--90%
  band, but that must not be presented as live installed engine parity.
- The donor `use-tts-server` skill package contains six files--one `SKILL.md`,
  one `openai.yaml`, three references, and one client script. The post-audit
  preservation tranche now retains it byte-for-byte with exact provenance and
  a `preserved_unbound` disposition. It is not imported, executed, activated,
  routed, or yet adapted as an AR-owned TTS skill package.

## Omni Studio and ComfyUI

### Strong and real

- The exact Omni backend archive contains 56 files and 1,380,442 bytes.
- AR has a 12-family engine catalog and one production-composed generic
  H1/H2-contained manager for all families. MiniMax Music 3 is the one
  weighted-verified family; the other eleven are source-transferred/deferred.
- `omni.manage`, `omni.generate`, `comfy.manage`, and `comfy.workflows` are
  production-composed and remotely authenticated.
- The current seams include typed lifecycle, cancellation, CAS output import,
  ranked Audio Lab generation, managed Comfy instances, workflow
  validation/compile/submit/status/events/cancel, PNG output admission, CAS PNG
  input staging, node/model search, saved-workflow search, and category-aware
  requirement readiness.
- All six tracked Omni control seams are bound. Nine of eleven tracked Comfy
  seams are working/bound.

### Incomplete behavior transfer

- Zero of seven Omni/Comfy candidate component units has a qualified
  installable lock, and there is no approved compatibility environment.
- The exact Comfy checkout/dependency installer is missing. The 13-file Omni
  bridge/custom-node payload is preserved but unbound.
- The broad donor gateway-route groups remain only partially mapped. Asset and
  node/model installation, output/download/preview/compose/prune behavior,
  maintenance/metrics, and other selected donor route semantics remain
  unresolved even though the old gateway itself is correctly retired.
- Omni donor chat sessions are preserved-only. The intended conversion into an
  explicit AR creator sub-orchestrator has not been implemented.
- The current 78--84% estimate is defensible only for source/control/API
  adaptation. Weighted engine evidence is one of twelve and installable pack
  locks are zero of seven.
- Omni's six donor skill packages contain 22 files: six `SKILL.md` files, six
  `openai.yaml` prompt files, references, and two client scripts. The post-audit
  preservation tranche now retains all 22 byte-for-byte under six explicit
  `preserved_unbound` package dispositions. They are not imported, executed,
  activated, routed, or yet adapted as AR-owned Omni/Comfy skills.

## Authoritative Linux VME

### Strong and real

- The exact retained Linux donor backend contains 73 files and 2,730,020
  bytes. Its dirty provenance is explicit and the Windows build is excluded.
- `vme.projects`, `vme.timeline`, `vme.render`, `vme.beats`, `vme.audio`, and
  `vme.transcription` are production-composed through the one API.
- Revisioned projects, media/artifact identity, timeline operations, 22
  transitions, keyframes, subtitles, bounded CPU FFmpeg render/export,
  cancellation/recovery/shutdown, beat analysis/attachment, many direct static
  effects, and the Audiogen transfer are real.
- Seventeen of 18 tracked VME seams are working/bound. Thirty-six of 51 audio
  recipes use the qualified shared media graph.

### Incomplete behavior transfer

- The remaining 15 MIDI/FluidSynth recipes need exact Python/native/SoundFont
  component locks. Only one of six VME dependency entries is `qualified_exact`;
  four are pending non-installable and the base FFmpeg suite still requires an
  exact runtime identity probe.
- Generated/mix/multiclip beat-source resolution, remaining advanced effects
  and background reactors, recovery drafts/atomic patching, and broader AI/full
  production behavior remain unresolved or deliberately fail closed.
- VME's donor AI/provider/orchestrator group is explicitly
  `preserved_unbound` with no AR path. Its 46 donor orchestrator tools and
  specialist behavior are not fully mapped to AR equivalents.
- Nine Markdown AI prompt/skill files exist in the Linux donor--video
  director, timeline builder, effects designer, TTS writer, music-video
  planner, Omni generator, endpoint operator, GPU/model operator, and critic--
  and the post-audit tranche now retains all nine byte-for-byte with exact
  provenance. They remain `preserved_unbound`, inactive, and unrouted pending
  reconciliation with AR master/sub-orchestrator behavior.
- The current 88--92% estimate is defensible for the strong project/timeline/
  render source-control slice, not the complete donor including AI specialist
  behavior and optional content/native dependencies.

### Concrete evidence defect

`config/product/vme-optional-dependencies.json` contains two stale evidence
records after later source changes:

- `src/agent_rocko/vme_render_runtime.py`: recorded 75,901 bytes; actual
  103,997 bytes;
- `src/agent_rocko/tts_application_services.py`: recorded 78,272 bytes; actual
  105,152 bytes.

Their SHA-256 values also differ. This audit did not silently update them. The
ledger must be reviewed and regenerated from the intended current files before
its strict test can pass.

## Donor prompt/skill preservation outside TQ

The original creative archive was intentionally scoped to backend and installer
files. A bounded post-audit tranche extended the same archive and disposition
authority with the previously absent creative behavioral assets:

- TTS: one six-file skill package is exactly preserved and unbound.
- Omni: six skill packages / 22 files are exactly preserved and unbound.
- Linux VME: nine AI prompt files are exactly preserved and unbound; Windows
  VME remains excluded.

The preservation gap is closed with exact aggregate hashes and eight explicit
package/role dispositions. No replacement or production equivalence is
inferred: all 37 files remain unavailable to skill import, helper execution,
prompt activation, and production routing until later AR-owned adaptation and
qualification.

## Bounded pre-UI exit gate

This gate does not require blindly enabling all 239 TQ names or copying donor
routers. It requires complete truth and production binding for the useful
behavior AR intends to expose.

1. **Decision index closed 2026-08-31:** one hash-bound four-donor index now
   delegates TQ's exact 349-record ledger by identity and itemizes TTS's
   six-file skill package, Omni's six skill packages plus chat behavior, and
   authoritative Linux VME's 46 orchestrator tools plus nine prompt files.
   All 412 semantic items have one exact `adapt`, `unify`, `optional`,
   `retire`, or `reject` disposition. The index validates omission,
   duplication, source/hash drift, production-policy drift, and Windows VME
   exclusion without enabling donor behavior. See
   `config/product/four-donor-behavior-dispositions.json` and
   `docs/reports/audits/2026-08-31-AR-FOUR-DONOR-BEHAVIOR-DISPOSITION-INDEX.md`.
2. **Preservation closed 2026-08-31:** the TTS, Omni, and Linux VME behavioral
   assets are retained byte-for-byte with exact hashes/provenance and
   exactly-once `preserved_unbound` dispositions. Import, helper execution,
   prompt activation, and production routing remain disabled.
3. Bind the production-essential specialist families--coding/review/security,
   browser/web, memory/context, speech, Omni/Comfy, video/media, and creator
   orchestration--to explicit AR roles, prompts, skills, tools, and scopes.
4. Decide and implement the non-voodoo effect boundary: either durable
   recursive approval/resume, or an explicit design where specialists remain
   read-only and all effects stay master/API-owned. Do not advertise dormant
   recursive effect roles as available.
5. Connect immutable published AR skills to deterministic routing without
   reviving mutable `run_skill`; correct maintained-skill required-tool
   metadata; bind inference-team roles to real specialist behavior; compose the
   intended bounded memory/checkpoint policy and any required MCP/ACP product
   entrypoints.
6. Complete the immutable optional-rootfs install/update/repair/remove
   transaction and exact truth contracts. UI readiness does not require every
   model to be downloaded, but Models/Create must have a real, honest backend
   for qualified, blocked, pending, expensive, installed, updating, repairing,
   removable, and rollback states.
7. Repair and revalidate the stale VME dependency evidence, then build and
   independently qualify a current 50-capability portable Linux envelope with
   relocation, two-start lifecycle, current API, Stop, rollback, and zero
   survivors.
8. For the first future UI slice, complete exact donor-control-to-AR request,
   result, permission, job, artifact, recovery, and cleanup mappings. Only that
   bounded slice becomes `mount_ready`; no whole donor page is copied.

After these gates, return to the user for explicit UI authorization. Until
then, design conversation and mapping are allowed; UI implementation is not.
