# Headless VME project and timeline services

Read ADR 0036, Section 28 of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, and
`appendices/VME-COMPLETE.md` before extending this domain.

## Product boundary

- `vme.projects` owns discovery, list/load, durable named-project creation,
  revision-checked replacement, confirmed deletion, and full-production
  preview/create from existing immutable AR artifacts.
- `vme.timeline` owns bounded verified inline media ingestion, bounded SRT or
  explicit-cue subtitle import, preview/apply, artifact/media registration,
  tracks, clips, transitions, placeholders, inverse descriptions, and ordered
  events.
- `vme.transcription` composes the singular shared `tts.transcribe` capability
  into the existing typed subtitle import authority. It has no model, worker,
  listener, Python environment, or FFmpeg owner of its own and requires both
  `tts:invoke` and `vme:timeline` scopes.
- `vme.audio` owns the transferred Linux Audiogen core: 51 recipe records,
  bounded dry run, durable exactly-once generation/recovery, and common CAS
  output. The 36 NumPy/SFX recipes are available without model or GPU work;
  15 FluidSynth recipes remain asset-qualified optional behavior.
- `vme.render` is the AR-owned persisted-project render authority. Its
  transferred v2 preflight preserves the donor's 22 transition names, timing
  rules, and fail-closed unsupported-feature report. It reuses the global H2,
  contained native-process runner, CAS, and unified ingress rather than adding
  a second process/resource/artifact owner. Submit is asynchronous through one
  fixed CPU worker with three queued slots, for four admitted operations total;
  polling, cancellation, and recovery remain on the same authenticated route.
- `vme_ffmpeg_compiler` is the AR-owned pure project compiler used by that
  production runtime. It accepts only validated projects, verified
  private CAS bindings, and trusted media-probe facts. It never accepts caller
  FFmpeg arguments or filter expressions and exposes only a path-free public
  descriptor.

The current legacy `/api/project/*` routes remain loopback compatibility for
the first persistence slice. New independent clients use authenticated
`/api/v1/vme/projects` and `/api/v1/vme/timeline` on port 10190. Do not expose
the donor listener or any additional public port.

## Full-production assembly

`vme.projects` provides `production_preview` and `production_create` for the
useful assembly portion of the current dirty VME donor's full-video production
work. The request contains already-produced AR artifact IDs, not provider
credentials, donor references, or filesystem paths. A bounded plan assembles:

- up to 32 image/video shots on one editable picture timeline;
- the donor's static, push-in, push-out, pan-left, and pan-right motion forms;
- clean, cinematic, noir, dreamy, and vintage look strengths with vignette;
- title and non-overlapping caption clips with editable style/keyframes;
- up to 32 independently mixable artifact-backed audio clips with fades;
- any of the 22 contract transition identifiers between adjacent shots; and
- output/background/endpoint settings plus content-safe production provenance.

The builder performs no provider call, model load, render, network request, or
filesystem exposure. Omni, TTS, Comfy, VME Audiogen, and external clients can
all create the input artifacts through their normal application services and
then use the same production assembler. `production_create` is durable and
idempotent through the existing VME project authority.

## Media identity and retention

All non-text source media enters the product artifact store first. A project
`media_bin` item contains a stable `media_id`, immutable `artifact_id`, digest,
size, MIME type, creation time, and optional display name. It never contains a
filesystem path or the artifact store's internal relative path.

The authenticated timeline service can ingest a bounded inline image, audio,
or video payload directly into CAS and register it in one revision-checked
operation. It requires canonical base64, exact declared bytes and SHA-256, an
allowed MIME family, and a matching file signature. It accepts no path or URL
and returns only identities and metadata. The decoded limit is 5 MiB under the
existing 8 MiB service request ceiling; large or resumable remote artifact
ingress remains a separate explicit gap.

Clips refer to the stable media ID. VME establishes deterministic project
references so ordinary artifact deletion cannot remove used media. Removing
media requires no dependent clips or an explicit cascade. Project deletion
releases its media references after the project is durably gone.

Subtitles do not enter as filesystem sidecars. The authenticated timeline
service accepts exactly one bounded inline SRT document or strict cue array,
validates every cue, applies an optional bounded timeline offset, and stores
deterministic ordinary text clips. Replacement is scoped to subtitle-origin
clips on the selected text track, preserving unrelated titles and captions.
The operation uses the same cancellation, revision, durable idempotency,
ordered-event, and inverse authorities as other timeline edits. It accepts no
path or URL and uses `DejaVu Sans` as the portable Linux default while allowing
only the FFmpeg compiler's bounded style vocabulary.

Audio transcription uses an immutable input artifact and the existing durable
TTS operation. The adapter forces word timing, derives stable subordinate TTS
operation and VME command identities from the caller's operation, and verifies
the persisted transcript artifact's producer, operation, parent, task,
Whisper size, media type, and timing metadata. Timed segments map directly to
strict cues. If only word timing exists, a fixed bounded grouping policy uses
sentence endings, 0.75-second pauses, 84 characters, and six seconds; missing,
malformed, out-of-order, or excessive timing fails closed. The resulting cues
enter through `vme.timeline`, retaining its revisions, idempotency, recovery
marker, inverse, and `vme.subtitles.imported` event. Exact TTS replay avoids a
second model effect after cancellation between transcription and timeline
mutation; indeterminate or rejected subordinate operations retain their
existing fail-closed semantics.

## Command and event rule

Preview requires the exact observed project revision/change token and performs
semantic validation without writing. Apply additionally requires a unique
`command_id` and `idempotency_key`.

The command reservation is durable before the project effect. Exact completed
replay returns the durable receipt. If the project write completed before the
command database committed, the saved recovery marker proves the request hash,
event sequence, receipt, and event so recovery completes without another
mutation. Reuse with different input fails with `vme.idempotency_conflict`.
Artifact references created for a proposed project revision are provisional
until that project/recovery marker is durable. A failed project save removes
only references that this attempt actually created; an identical reference
that already existed is preserved. This prevents invisible retention leaks
without deleting crash-recovery evidence owned by an earlier attempt.

Events use a stable generation and contiguous cursor. A generation mismatch
returns an explicit replacement snapshot containing current revision and
change token. Streams are delivery projections over this durable history; they
are not the history authority.

## Current command families

- register/remove media and atomic artifact-plus-clip insertion;
- add/update/remove tracks;
- add/update/move/remove clips and resolve durable-job placeholders;
- import or reversibly replace bounded subtitle text clips on one text track;
- add/update/remove transitions;
- replace the timeline or output settings; and
- bounded non-nested compound commands with reverse-order inverse actions.

The compiler covers absolute multi-track image/video/audio/text timelines,
contain/cover/stretch, crop, position, scale, rotation, opacity, six blend
modes, endpoint fades, all 22 transition contract names, audio trim/delay/
gain/mute/normalization/volume keyframes/mix/limiting, text files and qualified
font bindings, text position/scale/opacity keyframes, a bounded static effect
set, and deterministic beat-reactive transform/text/opacity plus eight
expression-safe effects: brightness-contrast, exposure, saturation, hue-shift,
strobe, vignette strength, canonical `vignette.radius`, and canonical
`light_flash.strength`. Radius is deliberately fixed to base 0, amount 1,
bounds 0..2, override mixing, and response intensity 1 so its value and enable
envelope are identical; other radius controls fail closed. Light flash is
fixed to base 0, amount 1, min 0, max 1.5, override mixing, response intensity
1, and at most one applicable binding per target clip. It emits only the
compiler-owned white brightness `0.450*value` when the identical value/envelope
exceeds 0.025. A
source may be a numeric `manual_bpm` grid or an exact verified `vme.beats` CAS
map bound to one concrete audio clip. Timeline `audio_clip` and single-
concrete-clip `audio_track` selectors are qualified; analyzed descriptors are
timeline-level, path-free, and bind both the beat-map and processing-receipt
artifact identities. The render owner re-verifies the source -> map -> receipt
lineage before compilation and again before any native process. It keeps
positional media inputs separate from deduplicated immutable dependencies, so
control artifacts become output/receipt parents without becoming synthetic
FFmpeg inputs. Each target clip may select at most 48 exact map events. Missing,
filtered-empty, truncated, overbound, stale, or mismatched maps fail closed;
there is no zero-envelope or BPM-estimation fallback. Qualified donor presets
are accepted only whole; a preset with any unqualified target fails closed. It
emits CPU `libx264`/AAC today. Its logical hash excludes private paths and output
filenames, while runtime arguments retain only the private bindings required to
execute.

Generated/mix beat sources, `audio_track` sources with zero or multiple
concrete clips, noncanonical or repeated light-flash bindings, color/black/
invert/cyclic light-flash modes, remaining effect/background reactor targets,
patterned/animated backgrounds, unsupported donor effects or keyframes, and
arbitrary subtitle/timing sidecar attachments fail closed. SRT
and cue subtitle input must first pass through the typed timeline import. The
render owner gathers trusted probes only for media referenced by
non-text clips, deduplicates repeated artifact probes, and ignores unused
media-bin records. A text-only canvas therefore needs no input probe; an
audio-only timeline remains invalid. The owner materializes bounded auxiliary
files, acquires H2 resources, executes/cancels FFmpeg, imports output to CAS,
and records technical-versus-perceptual review truth. The compiler requires
the exact referenced path/probe keysets and itself performs no process,
network, filesystem write, model, or GPU work.

Execution and crash recovery fence the durable operation revision while
claiming in-memory ownership, so an inactive cancellation or another recovery
attempt cannot be followed by work from a stale snapshot. Recovery attempts
have durable monotonically increasing identities and therefore cannot reuse an
H2 probe request identity. Cancellation before output CAS commit records a
terminal cancelled operation and discards temporary output. The output CAS
commit is the explicit point of no return: cancellation arriving after it does
not hide a committed artifact, and any later receipt/reference/terminal-state
failure is recorded as indeterminate with the recoverable output preserved.
Temporary output/work cleanup is best effort, always releases the active entry,
never masks the primary result, and emits content-safe durable warnings on
failure. Standalone analysis propagates the same request cancellation and
deadline callback through artifact verification.

Submission reserves the schema-v1 operation before enqueue and returns its
explicit `queued` execution phase immediately. The durable state vocabulary is
unchanged; the additive phases are `admitting`, `queued`, `running`,
`recovery_required`, `recovery_queued`, `recovering`, and the three terminal
states. Exact replay returns the stored projection without another queue item.
The fixed admission bound is one running plus three queued operations; a fresh
fifth operation is durably failed and the application boundary returns HTTP
429. Request cancellation/deadline state is used only through admission and is
not retained by an accepted job. Queued cancellation removes the bounded queue
item without native or CAS effects, while running cancellation signals only
that operation's owned event.

Startup never automatically rerenders abandoned work. An `admitting` or
`queued` operation with no temporary state becomes cancelled; interrupted
running/recovery ownership becomes `recovery_required`, retaining any output
for the existing output-only recovery path. `VmeRenderShutdownParticipant`
closes admission, durably closes queued work, signals running work, and joins
the sole worker within a fixed bound before creative-resource and final
containment participants. Shutdown fails closed unless its deque, queued map,
active map, and worker all have zero survivors.

## Current evidence and limits

Focused tests cover path rejection, registered-media enforcement, exact replay
and conflicting reuse, preview without mutation, atomic insertion, ordered
events/inverses, stale-token rejection, artifact retention, public marker
redaction, named create/delete replay, the 22-transition render contract,
Audiogen recipe/source preservation and durable CAS output, shared remote
catalog binding, bounded inline CAS ingestion, strict/path-free SRT and cue
import, subtitle replacement/inverse replay, imported-subtitle text-only render
compilation, unused-media probe avoidance, and an Omni artifact flowing into
VME preflight without a private path.

The seam set also covers provisional-reference rollback, preservation of an
exact pre-existing reference, stale execute/recovery ownership rejection,
recovery cancellation during probe and CAS admission, output-CAS
point-of-no-return behavior, post-commit indeterminate recovery, unique
recovery resource identities, cleanup-failure reporting, and typed standalone
analysis cancellation/deadline responses.

The asynchronous-owner closeout passed all 19 focused VME render-runtime tests,
both canonical CLI serve-composition tests, and the exact generated API
manifest/schema test. Targeted Ruff, Python compilation, and JSON parsing also
passed. Every test-owned worker joined; no service, browser, model, GPU workload,
or native FFmpeg process was launched for this closeout.

Analyzed-beat attachment evidence additionally covers strict clip/track
resolution, unresolved-placeholder rejection, atomic map/receipt retention and
rollback, exact manifest/document/evidence qualification, per-call read
deduplication with between-call re-verification, duplicate-key/private-key
rejection, exact event placement/filtering, manual-versus-analyzed count truth,
dependency-versus-positional-input separation, replay conflicts, path-free
analysis projection, and tampered receipt lineage.

The current focused evidence additionally covers deterministic full-production
assembly, editable donor motion/look/text/audio/transition semantics, strict
media-family validation, path-free persistence, artifact retention rollback,
preview without mutation, idempotent named-project creation, every transition
compiler mapping, fail-closed unsupported features, and one real tiny CPU-only
FFmpeg render. A separate cross-suite CPU journey proves TTS, Omni, and Comfy
outputs in the same CAS can become one durable VME project and compiled plan.

No GPU/model was loaded. No VME Windows source, donor public bridge, second
Python, venv, public port, or visual UI was added. Focused production-binding
evidence uses a deterministic contained-process double to prove the exact
persisted-project/compiler/H2/CAS call path without claiming a new native media
qualification run. The explicitly unsupported advanced donor features,
arbitrary subtitle sidecar attachment, exact Whisper model-pack qualification,
FluidSynth asset qualification, native portable-rootfs execution evidence, GPU
acceleration, and perceptual output review remain later gates.

## Generated and mixed beat-source audit, 2026-08-31

The retained donor advertises `generated` and `mix`, but `generated` has no
render resolver. Donor `mix` and a multi-clip `audio_track` both select only the
first clip in timeline list order; an empty selection silently becomes a zero
envelope. That behavior is not a real track or project mix and must not be
ported.

AR intentionally keeps `generated`, `mix`, and zero- or multi-clip
`audio_track` selectors fail-closed. Generated TTS, Omni, and VME audio already
enters the shared CAS and works through qualified `audio_clip` or an
exactly-one-concrete-clip `audio_track`. A future real mix analyzer requires a
staged audio-only CAS materialization with exact project lineage, H2 admission,
cancellation, recovery, shutdown, and cleanup ownership. It remains later
foundation work and is not required before the mandatory pre-UI conversation.
