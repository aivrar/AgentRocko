# Agent Rocko creative donor audit remediation

Date: 2026-09-04

This report records the implementation response to the TTS, Omni, and Linux
VME side audits dated 2026-09-04. The donor reports remain useful snapshots,
but their stale counts must not be quoted as current Agent Rocko truth.

## Outcome

Every concrete defect found by the side audits has been corrected. Every
remaining recommendation is now either:

- production-composed through an AR-owned authority;
- deliberately superseded or rejected with a recorded reason; or
- represented as an exact optional-runtime qualification boundary that cannot
  truthfully be called installed before its source, dependency, license, SBOM,
  and model evidence exists.

No donor server was made a second product authority. No UI work, new public
port, virtual environment, second Python, model load, or GPU execution was
introduced by this remediation.

## Repairs completed

### Cross-donor truth layer

- Regenerated the four-donor behavior index against the current application
  catalog, routing policy `agent-rocko.default@2.2.0`, 16 roles, 33 skills, and
  27 phase routes.
- The current index SHA-256 is
  `c350230a0d7990578921dcde6d05130986a0796514dc8710bd076f1a80c4af7d`.
- Creative behavior decisions contain no accidental partial or missing item:
  Omni is two composed and five conditionally composed; TTS is one composed;
  Linux VME is 38 composed, 14 conditionally composed, one intentionally
  rejected, and two intentionally retired.
- The aggregate count of 412 includes 349 delegated TQ records. Its remaining
  aggregate gaps must not be reported as creative-donor gaps.

### TTS

- Reconciled the live engine-module split to six byte-identical modules and
  eight reviewed adaptations.
- Kept `tts.core` as built-in AR product code instead of fabricating an
  optional component pack for code already shipped in the distro.
- Corrected optional component activation to use each component's exact
  content root instead of one shared assumed root.
- Published the AR-native TTS operation skill route. The retained donor skill
  stays inert because its old port, paths, and trust model are not production
  contracts.
- Built an exact installable `tts.whisper` Base content pack using the existing
  direct CPython 3.14 shared transcription graph:
  - Whisper source commit:
    `31243bad24cc746f07d4c8bfdd2d974872cb1803`
  - `base.pt`: 145,262,807 bytes
  - model SHA-256:
    `ed3a0b6b1c0edf879ad9b11b1af5a0e6ab5db9205f891f668f8b0e6c6326e34e`
  - component lock: `config/product/component-packs/tts.whisper.json`
  - qualification:
    `docs/qualification/2026-09-04-tts-whisper-base.json`
- TTS now has one installable auxiliary pack out of 20 records. The other 19
  are synthesis engines and remain independently optional.
- Stock voice audio and donor user projects were not silently copied. AR
  already provides artifact-native voice import and project/archive import
  actions; copying user content or ambiguously licensed voice samples into the
  product would be the wrong default.

### Omni and Comfy

- Re-copied all 13 preserved Omni bridge custom-node files byte-for-byte from
  the clean donor and regenerated their payload hashes. The mojibake and
  trailing-newline provenance defect is closed.
- Kept the exact payload inert. Four nodes still target the retired port-8200
  gateway and `X-Omni-Token`; changing the port alone would be a false and
  insecure adaptation because AR uses scoped bearer credentials, request
  fencing, typed artifacts, and one public port 10190.
- Kept `omni.core` as built-in AR product code. The remaining optional lock
  candidates are six real units: the shared Comfy Python graph, Comfy core,
  Comfy Manager, Omni bridge nodes, ACE-Step runtime, and Audio Lab runtime.
- Split the old 16-file `omni-gateway-domain-routes` catch-all into 14 exact
  module-family decisions in the donor feature ledger:
  - six unified AR replacements: gateway plumbing, audio, devices, jobs,
    remote-client keys, and gateway session/capability routes;
  - seven partial native adaptations: ACE-Step, creator chat, logs,
    maintenance, MiniMax Music 3, MOSS-SFX, and workers;
  - one retained unbound family: bounded live Comfy preview streaming.
- Remote key management is deliberately local-admin CLI work. Ordinary remote
  callers cannot mint bearer credentials through the public API.
- Donor jobs are superseded by the product-wide operations read/control plane;
  donor devices by the shared stable-GPU/resource authorities; donor audio by
  `tts.synthesize` and `tts.transcribe`; and donor chat by durable harness and
  selected-sub-orchestrator conversations.
- Published native prompt-only skill routes for Omni audio operations,
  capability audit, Comfy operations, Comfy qualification, GPU placement, and
  Omni model operations. Donor skill files remain inert evidence.
- All 12 engine families retain distinct optional component identities, so
  installing built-in Omni control code can never falsely mark model runtimes
  installed.

### Linux VME

- Refreshed the two stale dependency evidence hashes.
- Qualified exact FFmpeg and FFprobe runtime identity for Ubuntu package
  `7:6.1.1-3ubuntu5`.
- Qualified the direct CPython 3.14 MIDI roots (`mido==1.3.3` and
  `pyFluidSynth==1.3.4`).
- Built the exact optional FluidR3Mono SoundFont pack:
  - content size: 23,712,790 bytes
  - SHA-256:
    `2aacd036d7058d40a371846ef2f5dc5f130d648ab3837fe2626591ba49a71254`
  - component lock:
    `config/product/component-packs/vme.audio.soundfont.json`
- Shared Whisper is now the same qualified `tts.whisper` pack rather than a
  duplicated editor-specific model.
- Added the missing bounded manual-BPM preview operation.
- Added exact bounded static `film_warm` and `film_cool` compiler behavior.
- Reconciled all 46 donor VME orchestrator tools and all nine prompts. Safe
  aggregations and eight safe native roles are composed or conditionally
  composed; the schema-bypassing timeline JSON builder remains intentionally
  rejected; generic JSON-pointer project mutation and the old TQ companion
  probe remain intentionally retired.
- The VME dependency ledger is now five of six qualified exact. The sole
  remaining native dependency is FluidSynth itself.

## Remaining physical runtime boundaries

These are not hidden stubs and are not corrected by inventing hashes or
copying a donor installation. They are opt-in runtime qualification work.

### TTS synthesis engines

Nineteen synthesis packs still need exact immutable source/model files,
resolved CPython 3.14 dependency roots, license review, SBOMs, and one real
representative execution before becoming installable. Several donors pin
mutually incompatible Torch, Transformers, vLLM, or codec versions. AR keeps
them visible and optional; exact-compatible packages will share the one Python
graph, while a compatibility exception requires an explicit reviewed reason.
No venv is silently created.

### Omni and Comfy runtimes

MiniMax Music 3 has representative weighted execution evidence, but its weight
release still lacks a complete portable file/license/SBOM manifest. The other
eleven families remain readiness-gated. No optional Omni or Comfy pack yet has
all evidence required for installation.

Comfy core must be qualified together with its exact shared CPython graph.
Only then can adapted bridge nodes be activated with a scoped private AR
credential and a typed bounded artifact-staging boundary. In-memory Comfy
tensors cannot safely be replaced by a guessed public file path or a simple
port rewrite. Live Comfy preview streaming remains the only unresolved gateway
route family and must use the same authenticated bounded design when added.

### FluidSynth and advanced VME behavior

The donor FluidSynth binary has a broad native shared-library closure. AR will
not copy it without exact package/source identity, licenses, SBOM, and complete
dependency closure. The 15 MIDI recipes therefore remain visibly blocked even
though their Python and SoundFont layers are ready.

Unsafe raw FFmpeg expressions, arbitrary sidecars, defective generated/mix
beat fallbacks, and generalized JSON project patching remain rejected. Further
safe tranches may add real mixed-audio materialization, multi-clip beat
analysis, additional fixed effect/background targets, and nontransparent key
modes only with exact bounded compiler grammar.

## Verification

Focused, non-GPU verification after the repairs included:

- donor feature dispositions: 19 passed;
- four-donor behavior index: 6 passed;
- harness routing: 14 passed;
- mediated application services: 16 passed;
- exact orchestrator/inference routing: 3 passed;
- TTS dependency locks: 7 passed;
- Omni/Comfy lock inventory: 7 passed;
- Comfy custom-node payload: 2 passed;
- VME static film/cinematic compiler tranche: 13 passed;
- creative transfer-ledger reconciliation: 1 passed.

One earlier combined evidence invocation was intentionally stopped when
parallel repeated donor hashing created avoidable CPU pressure. Its exact AR
test processes were identified and terminated, then replaced by the isolated
passing invocations above. No model or GPU test was required for these
adaptations.

## Completion interpretation

The creative control planes, routing, APIs, lifecycle ownership, artifact
convergence, native role/skill behavior, and evidence defects identified by
the audits are addressed. The app must still not claim that every optional
model engine is installed or weighted-qualified. Optional payload breadth is a
user-triggered qualification/install program, not a foundation defect and not
a reason to restore the four donor distros as parallel applications.
