# Agent Rocko creative distro convergence report

Date: 2026-08-29

Status: current source checkpoint after repair, faithful donor transfer, typed
integration, dependency convergence, and proportional adaptation testing. This
supersedes the conclusions and 4.5/10 snapshot in
`docs/reports/creative/2026-08-29-AR-CREATIVE-DISTRO-PORT-AND-FLATTENING-AUDIT.md`.

## Outcome

The creative systems are now one Agent Rocko product architecture, not three
embedded public applications. TTS Server, Omni Studio/ComfyUI, and the Linux
Video Maker Editor capability set share:

- one direct AR-owned CPython 3.14.7 and no qualified venv;
- one authenticated public ingress on port 10190;
- direct in-process application-service calls for AR and the same typed public
  contracts for independent remote clients;
- one H1 policy plane, H2 resource broker, operation/debug authority, common
  content-addressed artifact store, optional-component authority, and
  coordinated zero-survivor shutdown;
- private loopback workers only where process or upstream-API isolation is
  actually required; and
- lean first start, with expensive dependency/source/model packs remaining
  explicit, visible, opt-in work.

No UI, model load, GPU workload, second public port, venv, or second Python was
introduced.

## TTS convergence

The reviewed donor gateway/backend and its sophisticated engine dispatch,
chunking, processing, recovery, verification, caption/timing, transcription,
voice, and worker behavior remain preserved. The AR surface now covers the
important typed donor operations rather than exposing a generic proxy:

- system, about, version, setup, environment, disk, and diagnostics reads;
- bounded jobs and projects, exact job/project/voice inspection;
- model capabilities/voices, load, unload, and scale;
- durable recover/delete/project-delete and voice rename/delete with exact
  confirmations;
- immutable consent-bound voice import;
- chunk audio, job archive, project archive, voice audio, final audio, SRT,
  timing, and transcription import into the common CAS; and
- durable synthesis/transcription submit, status, events, cancellation,
  verification, chunk edit/rerun, and SRT generation.

Public results redact donor paths and private endpoints. Identical bytes from
different donor routes safely reuse the same verified CAS object rather than
attempting to rewrite immutable metadata. Mutations use the existing durable
idempotency/operation authority.

The donor audio editor is no longer a competing application authority. Its
strict algorithms are an AR-owned `tts_audio_core` library behind the shared
`media.audio` capability, with 21 typed effects and immutable input/output
artifacts. This preserves behavior while removing duplicate Python,
dependencies, storage, API, and lifecycle ownership.

Remaining TTS work is optional-pack installation and live qualification for
the engines beyond the retained SpeechT5 evidence, plus perceptual acceptance.
Catalog/source presence is not reported as installed or verified output.

## Omni and Comfy convergence

`omni.generate` is now a real durable production binding. The verified
MiniMax Music 3 path uses the private runtime, imports output into the common
CAS, returns no private path, supports exact replay/recovery, and can feed VME
by artifact identity.

The general Omni source transfer now preserves and hash-binds seven donor files
from Omni Studio commit `0d03820f443e74b34fae5b604a1924157ba80505`:

- configuration and the 12-family/49-variant model vocabulary;
- ACE-Step and Audio Lab loaders;
- the 50-route general Omni worker;
- MOSS TTS/SFX and MiniMax loaders; and
- resource-limit behavior.

The adaptations are explicit: direct active Python, AR-owned roots, loopback
and secret authentication, offline loading by default, reviewed remote-code
opt-in, and rejection of donor venv/override activation. A real no-weight child
process proves authenticated idle health, unauthenticated rejection, exact
termination, closed listener, and no survivor. It does not pretend that the
eleven non-MiniMax families have loaded weights.

ComfyUI remains a private supervised API worker behind the same service and
artifact boundaries. Workflow validation, durable submit/status/events/cancel,
output import, H1/H2 ownership, adoption, and cleanup are present. A resolved
shared CPython 3.14.7 Comfy/Omni dependency lock, real installed ComfyUI plus
nodes/assets, and representative real workflows remain required before that
optional group can be called production-qualified.

## VME convergence

The separate Windows VME build remains excluded. AR owns project persistence,
revision/change tokens, artifact-backed media identities, retention,
timeline commands, replay/recovery, inverses, and ordered events.

The Linux Audiogen transfer contains 82 source files and 51 recipes behind
`vme.audio`. Thirty-six NumPy/SFX recipes are available through bounded dry
run and durable exactly-once generation into the common CAS. The fifteen
FluidSynth recipes remain unavailable until the shared SoundFont/assets are
qualified; they do not create a new Python or service.

The donor v2 render contract is preserved in `vme_core`. It records all 22
transition types, timing constraints, and unsupported advanced features. The
`vme.render` preflight fails closed instead of silently dropping an effect.
Actual FFmpeg work continues through the one `media.finish` process/resource/
job authority.

The remaining major VME boundary is the complete project/timeline-to-FFmpeg
compiler: advanced effect stacks, animations/keyframes, beat-driven edits,
subtitles, transforms/composition, and corresponding real/perceptual output
evidence. The current preflight is truthful contract parity, not a claim that
those effects already render.

## Dependency flattening truth

The common dependency graph is direct CPython 3.14.7 and immutable candidate
rootfs replacement; it forbids live mutation and automatic downloads.

- `python.media-core`: qualified exact lock, shared by TTS, Omni Audio Lab,
  Omni core, and VME audio.
- `python.accelerated-inference`: qualified exact lock, shared by vLLM, Omni,
  and TTS. It contains no weights and does not imply CUDA/engine readiness.
- `python.comfy-stack`: pending one exact resolved ComfyUI/Omni lock and
  portable qualification.
- system media/native-build groups and creator source/model/content packs stay
  separately visible where Python-package deduplication cannot replace native
  binaries or content.

All creator component records remain opt-in and may remain
`pending_ar_qualification` even when their shared dependency graph is
qualified. That separation prevents both bloat and false readiness. A special
compatibility environment is not approved; one may be added only for an exact
incompatible dependency set that cannot safely share the direct Python and
that passes its own lifecycle/size/update evidence.

## Cross-suite and remote integration

The generated catalog has 40 capabilities and 40 OpenAPI paths. The master
orchestrator self-model assigns every capability exactly once across Agent/TQ,
TTS, Omni, ComfyUI, VME, and shared-foundation domains. Remote clients use the
same service definitions as direct AR callers.

Current source tests prove a real MiniMax-style Omni result entering the common
CAS, being inserted into an actual VME project/timeline, and passing the
transferred render preflight without exposing a filesystem path. TTS, Comfy,
VME Audiogen, media audio, and finished media use the same stable artifact
identity and retention authority.

## Proportional evidence

- Maintained Python compilation: passed.
- Ruff across source, tests, packaging, and transferred Omni server: passed.
- Focused creative/adaptation gate: 77 passed, 4 expected skips.
- Affected optional-component regression gate after catalog-fixture repair:
  35 passed, 1 expected skip.
- One broad regression pass: 1,751 passed, 10 expected skips, and 399 subtests;
  its only two failures were stale tests that still treated now-qualified vLLM
  dependencies as unqualified. Both tests were corrected to use the genuinely
  pending stock llama.cpp/native-build pair and pass in the affected gate.
- Final isolated wheel target: built and qualified without a venv; wheel size
  1,324,766 bytes, SHA-256
  `32836ade71555b881f562d806b25f05ff605c29f182ef172af0d9d089b618841`.
- Real model/GPU work: deliberately not run.

The additional skips relative to the earlier harness checkpoint are expected
optional media dependency branches, not hidden failures.

Machine-readable evidence is retained at
`docs/qualification/2026-08-29-creative-distro-convergence.json`.

## Honest completion rating

| Boundary | Current rating | Reason |
|---|---:|---|
| One-product architecture and lifecycle | **9.5/10** | One Python, ingress, resource plane, artifact authority, optional installer, logging, and shutdown are enforced. |
| TTS source/control/API adaptation | **9/10** | Sophisticated donor source and main remote workflows are preserved and converged. |
| TTS optional live engine breadth | **3/10** | Most model/source packs still need product installation and live evidence. |
| Omni source/control adaptation | **8/10** | Full generic source is transferred and child control is proven; eleven weighted adapters remain. |
| Comfy control plane | **8/10** | Strong workflow and lifecycle authority; installed stack/workflows remain pending. |
| VME domain/Audiogen/render-contract transfer | **8/10** | Projects, 51 recipes, and exact preflight exist; full compiler remains. |
| Shared dependency flattening | **7.5/10** | Media and accelerated locks are qualified; Comfy and content/native packs remain. |
| Remote API and cross-suite composition | **9/10** | One typed API and common CAS work; broader real creator journeys await optional packs. |

The implemented non-UI source/control/integration boundary is approximately
**8.5/10**. Complete installed creative-runtime parity, counting every model,
Comfy workflow ecosystem, and advanced VME render behavior, is approximately
**6/10**. Calling the latter 10/10 would be false. The remaining work is now
bounded and explicit rather than missing behind shallow facades.

## Next bounded work

1. Resolve and qualify the one shared `python.comfy-stack` lock, then run a
   small representative Comfy workflow set with artifact and shutdown proof.
2. Add the production H2 supervisor/typed adapter path for one generic Omni
   family at a time, reusing the transferred worker and shared locks.
3. Build the VME project-to-FFmpeg compiler incrementally from the transferred
   preflight contract, starting with exact transitions and ordinary effects.
4. Promote TTS model packs individually through the optional-component
   transaction rather than bloating the base image.
5. Rebuild and qualify a clean portable Linux rootfs only when the next
   installed checkpoint is wanted. Retained rootfs `20260829-061857` predates
   this source and must not be called current.

No visual UI work may begin without first telling the user and discussing the
unified dashboard options.
