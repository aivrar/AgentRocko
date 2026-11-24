# Agent Rocko final pre-UI creative-donor integration audit

Date: 2026-08-31

## Outcome

The current source has no newly discovered production reachability, ownership,
shutdown, or artifact-convergence defect in the TTS, Omni/Comfy, or Linux VME
composition. The three creative donor families are not stacked as independent
public applications: AR constructs their typed application services inside one
product registry and exposes 13 authenticated creative capabilities through the
single AR ingress.

This is not a claim that every donor runtime can be installed or executed today.
The remaining shortfall is explicit and fail-closed: optional engine/component
packs are not yet qualified, two behavior families remain deliberately preserved
but inactive, and the current source has not received a new installed immutable-
rootfs qualification. No UI readiness or whole-product `10/10` claim follows
from this audit.

Windows VME was excluded throughout.

## Scope and constraints

This audit covered:

- authoritative TTS backend, installer, and skill sources under `E:/tts_server`;
- authoritative Omni/Comfy backend and skill sources under
  `E:/linux/template/app/apps/Omni_Studio`;
- authoritative Linux VME backend and nine role prompts under
  `E:/video-maker-editor`;
- AR production application-service composition and adaptor reachability;
- the one-Python and optional-component boundaries;
- CAS artifact/media convergence;
- resource ownership and whole-distro shutdown composition; and
- the exact source archive, file-disposition ledger, and feature-transfer ledger.

The audit performed no UI work, donor-helper execution, model or GPU load,
real service startup, heavyweight installation, rootfs build, public-port
addition, or Windows VME review.

## Exact donor preservation result

The singular inert donor archive still matches all 185 selected authoritative
Linux donor files byte-for-byte:

| Payload | Files | Current donor mismatch | Current scoped inventory gap |
| --- | ---: | ---: | ---: |
| Omni backend | 56 | 0 | 0 |
| Linux VME backend | 73 | 0 | 0 |
| TTS backend | 17 | 0 | 0 |
| TTS installers | 2 | 0 | 0 |
| TTS skill package | 6 | 0 | 0 |
| Omni skill packages | 22 | 0 | 0 |
| Linux VME prompts | 9 | 0 | 0 |

The archive policy remains non-executing: production import, donor execution,
installer execution, skill import, prompt activation, and production routing
are all false. The disposition ledger still assigns every retained file exactly
one disposition. Its 27 feature groups are 1 `adapted_bound`, 11
`adapted_partial`, 2 `installer_evidence_only`, 10 `preserved_unbound`, and 3
`superseded_by_unified_ar`.

The VME scope is the Linux top-level Python backend plus `bridge_http`,
`bridge_services`, and backend contract JSON. Its 73 current scoped candidates
match the 73 archived files exactly. The separate Windows implementation is not
part of this archive or audit.

## Production reachability

`src/agent_rocko/cli.py` constructs the creative authorities and supplies their
bindings to the one `build_core_product_application_services` call. The product
catalog declares 50 total capabilities; these 13 creative capabilities are
remotely reachable through the shared authenticated ingress:

- TTS: `tts.manage`, `tts.synthesize`, `tts.transcribe`;
- Omni: `omni.manage`, `omni.generate`;
- Comfy: `comfy.manage`, `comfy.workflows`; and
- VME: `vme.projects`, `vme.timeline`, `vme.render`, `vme.beats`, `vme.audio`,
  `vme.transcription`.

No donor gateway becomes a second public product. TTS and Comfy may use
contained private loopback workers where their protocols require it, and Omni
uses an AR-owned generic private-worker manager. Their lifecycle remains behind
AR ingress and containment. VME projects, timeline commands, audio recipes,
beat analysis, transcription composition, and bounded FFmpeg rendering are
AR-owned services rather than a transplanted VME daemon.

The service/adaptor result is therefore:

- no missing creative capability declaration;
- no missing production CLI binding;
- no duplicate public creative listener; and
- no donor module imported merely because it is preserved.

## Feature classification

The machine-readable transfer ledger has 44 records:

| Domain | Active (`working` + `bound`) | Preserved inactive | Missing qualification/driver |
| --- | ---: | ---: | ---: |
| TTS | 8 | 0 | 1 |
| Omni | 6 | 0 | 0 |
| ComfyUI | 9 | 1 | 1 |
| Linux VME | 17 | 1 | 0 |
| **Total** | **40** | **2** | **2** |

### Active composition

- TTS retains its typed model/job/cancel/artifact contract, donor engine adapter
  seam, model-aware planning, named project grouping, global H2 admission,
  VibeVoice CAS references, and saved-voice transcription composition.
- Omni retains all 12 engine identities and the generic worker surface; its
  lifecycle controls, WAV import, ranked Audio Lab generation, MiniMax Music 3,
  and remaining supervisor composition are bound. Weighted qualification is a
  separate gate.
- Comfy retains private-instance supervision, workflow validation/compile/
  submit/status/cancel/recovery, CAS PNG input/output handling, catalog and live
  schema/model search, readiness analysis, and per-workflow H2 admission.
- VME retains versioned project/timeline authority, bounded subtitle import,
  its qualified static-effect/compiler subsets, manual and analyzed beat
  reactors, bounded render execution/recovery, 51 audio recipes, and shared TTS
  transcription composition.

### Preserved but inactive optional behavior

- The exact 13-file Omni bridge Comfy custom-node payload is self-contained and
  hash-bound, but staging fails closed until an exact Comfy checkout, shared
  dependency graph, and replacement AR gateway contract are qualified.
- Broader VME generated/mix/multi-clip beat sources, remaining subtitle and
  background behaviors, unqualified beat/effect targets, film-warm/cool,
  non-transparent key-color modes, spill handling, and other deferred
  production effects remain preserved-unbound.
- The 6 TTS skill files, 22 Omni skill files, and 9 Linux VME prompt files are
  behavior evidence only. They are not imported, activated, or routed.

### Intentional replacement or rejection, not missing transfer

- Separate donor public gateways, ports, state authorities, and shutdown owners
  are superseded by AR ingress, application services, durable operation/CAS
  authorities, and distro containment.
- Donor setup/install programs are evidence, not executable production
  installers.
- Filesystem-path, arbitrary URL/base64, arbitrary command/filter grammar, and
  uncontrolled sidecar semantics are rejected in favor of typed IDs, bounded
  payloads, CAS artifacts, fixed argv/grammar, and exact ownership.
- Archived donor regression tests are never imported; AR-owned tests cover the
  qualified behavior.
- Windows VME is intentionally outside the Linux product scope.

### Genuine remaining transfer/qualification work

- TTS has no qualified optional-engine install driver or component-pack lock.
  All 20 engine records remain non-installable.
- Comfy has no qualified exact checkout/dependency component pack. Its custom
  node payload consequently remains inactive.
- Omni/Comfy has zero qualified installable locks and seven explicit pending
  non-installable candidates. Eleven non-MiniMax Omni engine families still
  need representative weighted qualification even though their control-plane
  supervisors are bound.
- VME has one of six optional dependency records qualified exact
  (`python.media-core` reuse), one common FFmpeg runtime-identity probe gate,
  and four pending non-installable records. Shared Whisper remains gated by the
  TTS pack; MIDI, FluidSynth, and soundfont payloads remain optional gates.
- A new current-source immutable Linux candidate still needs an independent
  build/qualification/replacement envelope. The retained August 29 portable
  evidence predates the current 50-capability/51-path source.

These are honest availability blockers, not hidden imports or half-enabled
fallbacks.

## One-Python and optional-pack boundary

The declared runtime remains one direct AR-owned CPython 3.14.7. Qualified
groups forbid virtual environments. Live shared-Python mutation and automatic
download are disabled; optional Python changes require a reviewed immutable
candidate-rootfs replacement.

The optional component catalog contains 27 creative components. All are
default-off and all remain `pending_ar_qualification`. Omni/Comfy reports zero
approved compatibility environments, so no unrecorded special venv is being
used to hide dependency conflicts. If an exceptional compatibility boundary is
ever necessary, it must be explicit, qualified, and component-scoped rather
than silently becoming a second product Python.

## Artifact and media convergence

TTS, Omni WAV, and Comfy PNG outputs converge on the same
`ProductArtifactStore` content-addressed boundary. VME consumes artifact IDs,
verifies manifests and referenced media, and emits its rendered output plus a
processing receipt back into the same store. The application boundary exposes
content-safe artifact identities rather than donor-private paths.

The existing `2026-08-29-creative-distro-convergence.json` qualification proves
the earlier CPU convergence path. This audit inspected the current source and
focused unit contracts but deliberately did not rerun the local fake HTTP
service qualification, so it does not pretend to refresh installed-runtime or
perceptual evidence.

## Ownership, resource, and shutdown result

- Creative activity leases share the global resource broker without double-
  reserving the already-owned worker process or unrelated model-provider slot.
- TTS/Comfy/VME activity ownership is durable and exactly released; ambiguous
  upstream truth is retained rather than guessed away.
- The creative lifecycle monitor owns one bounded thread and proves zero
  survivors on stop.
- Comfy supervisors, the Omni generic private-worker manager, TTS runtime,
  VME beat runtime, and VME render runtime all have explicit shutdown
  participants where they own persistent work.
- VME render admission is bounded to one worker plus three queued operations;
  shutdown fences admission, cancels queued/running ownership, joins the
  worker, and fails closed on a survivor.
- Participant IDs sort logical creative work before
  `resource-creative-activities`, and the distro `resources-finalizer` plus
  native containment remain the final survivor proof.

No leak, unowned creative worker, or shutdown-order defect was found in the
audited composition.

## Low-risk truth repairs made

1. `config/product/vme-optional-dependencies.json` now records the current exact
   `packaging/linux/setup.sh` size and SHA-256. The script changed legitimately
   when the immutable-rootfs lifecycle seam was added; the dependency ledger
   was the stale evidence, not the script.
2. Six fictional/stale donor locations in
   `config/product/creative-donor-transfer.json` were replaced by exact archived
   source files. The independent AR-owned `media.finish` record now has an empty
   donor-path list instead of falsely claiming a VME server directory.
3. The transfer-ledger test now requires every repository-relative donor-source
   reference to resolve to a real archived file.

No runtime behavior, route, service, process, installer, or UI was added.

## Focused verification

Seventy-one focused tests passed:

- 47 archive, disposition, transfer-ledger, and TTS/Omni/VME dependency-lock
  tests;
- 1 canonical shared-ingress/creative-composition test;
- 16 creative lease, lifecycle-monitor, Comfy resource-cleanup, and bounded VME
  shutdown tests;
- 5 VME catalog/audio/beat/transcription and Omni management tests;
- 1 TTS catalog test proving catalog access does not construct or observe its
  private runtime; and
- 1 exact Comfy custom-node payload/fail-closed staging test.

Targeted Ruff passed for the changed Python test. The live-donor comparison
independently found 185 files, zero byte/hash mismatches, and zero scoped
inventory differences. No test in this audit started a real service, loaded a
model, used a GPU, built a rootfs, or opened a public port.

## Pre-UI conclusion

The creative source/control foundation is internally coherent and its
production bindings are reachable. There is no clear low-risk non-UI code gap
left to patch in this tranche. What remains requires real qualification work or
an explicit product decision; it must not be papered over by enabling donor
installers, importing donor skills/prompts, or claiming preserved behavior is
active.

The mandatory conversation checkpoint before any further UI implementation
remains in force.
