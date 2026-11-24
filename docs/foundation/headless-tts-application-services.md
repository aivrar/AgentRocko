# Headless TTS application services

Read ADR 0035 and the TTS portions of Sections 26-29 in
`docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` before extending this surface.

## Bound capabilities

- `tts.manage`: capability/model schema, current model/worker/device truth,
  system/about/version/setup/diagnostic status, bounded job and project
  discovery, voice inspection, model-specific voices/capabilities, exact job
  inspection, load, unload, scale, recovery, confirmed deletion, rename, and
  immutable-artifact voice import.
- `tts.synthesize`: engine-specific dry run and durable submit, owned status,
  bounded current-state events, cancel, verification, chunk edit/rerun,
  caption generation, and audio/SRT/timing artifact import.
- `tts.transcribe`: immutable-artifact transcription with language/task/Whisper
  controls and persisted transcript/timing evidence.

Private TTS setup/install routes are not the product installer; optional
components own them. Private TTS shutdown is not the product shutdown;
coordinated AR shutdown owns it. The donor audio-editor algorithms are an
AR-owned shared library behind `media.audio`; `media.finish` remains the one
FFmpeg finishing authority.

Private model execution now has a shared gateway/worker runtime-content gate.
The matching optional component, `tts.core`, and all shared groups must be
qualified, installed, and current before a worker can be created; then every
runtime-critical content/source path must be an owned non-empty regular file
with no root, parent, or leaf symlink. Hugging Face clients are offline during
inference. Whisper receives an exact local checkpoint path, not a size that can
download. Edge is the only network-backed exception and rechecks explicitly
installed `tts.edge` state before live catalog or synthesis traffic. See
`docs/foundation/tts-runtime-content-hardening-2026-08-31.md`.

Worker CLI startup, load, every synthesis/transcription request, async job
execution, recovery, and each private chunk call re-read that authority; an
already-loaded model is not a durable authorization cache. Kokoro receives
explicit owned config/weight files and an owned `<voice>.pt`. F5 remains
runtime-blocked until an exact local vocoder is qualified, and its public/live
request validation requires a bounded non-empty reference transcript so F5
cannot invoke automatic ASR. Readiness errors are path-free. Both donor setup
install and recursive weight-removal routes are disabled; product component
transactions own state/content changes atomically. Retained background
installer functions fail before any subprocess/install work even if called
directly.

Synthesis dry run is now an AR-owned static path rather than a private-gateway
round trip. It preserves the donor's per-model text limits, hierarchical
sentence/clause/word boundaries, VibeVoice speaker turns, Dia speaker tags,
VoxCPM2 voice-design prefixes, effective defaults, chunk ceiling, and bounded
runtime estimate. The live private TTS engine imports that same text authority,
including the fixed 100,000-character and 500-chunk limits, so an execution
cannot quietly use a second chunking or limit implementation. Live submission
runs the same static field, range, required-voice, and path-safety validation
before durable reservation or private HTTP. Static planning remains callable
when the optional gateway is stopped and performs no model load, GPU work,
network request, WSL action, worker launch, artifact write, or durable operation
reservation.

`tts.manage` action `catalog` is the matching gateway-independent discovery
surface. It projects a versioned, SHA-256-addressed contract from the same
static tables that validate planning and submission: all 19 synthesis engines,
  the separate Whisper auxiliary, 46 safe public request fields, per-field types,
ranges and defaults, per-engine required rules and effective defaults, output
formats, Whisper sizes, and the fixed text/reference/chunk ceilings. The four
donor-only private/raw fields are absent. Dynamic voices remain behind the
runtime-backed voice actions, and the static catalog reports no installation,
load, readiness, network, or model-state inference. Catalog discovery does not
construct the private client, observe the private runtime, reserve an
operation, write an artifact, start a process, load weights, or mutate state.

Catalog version `1.5.0` also carries the donor's ten safe model-specific text
examples, five validated default voice identifiers, and the exact public audio-
profile defaults for every engine: nine caller-editable processing values plus
read-only `sample_rate`. Dry-run returns the effective profile after validated
overrides. The complete profile table, including the fallback profile and
Bark-private `history_reset_every`, has one AR-owned authority; the live private
engine's `audio_profiles` module is only a compatibility export. The private
Bark field is not projected publicly. These are literal
discovery metadata only: they neither choose a voice for an omitted required
field nor weaken the same public voice validator. Donor free-form notes were
not copied because they are not part of the bounded executable request
contract; no path, raw-audio field, endpoint, token, or installation claim was
introduced.

## Durable submission and command rule

Every mutating submit has an AR `operation_id` and `idempotency_key`. The
operation document stores the request hash, owner, capability, action, model,
private job identity, output artifact links, terminal result, and failure
classification. It does not store the synthesis request or input text.

The reservation is durable before the HTTP effect. A stored `completed`
operation replays without another private request. `reserved` or
`indeterminate` is not safe to repeat. Explicit 4xx rejection is distinct from
an ambiguous disconnect or 5xx response.

Chunk edit, rerun, and SRT generation use a separate `command_id` plus
idempotency key, while retaining the source synthesis operation identity.

### Path-free named project grouping

Synthesis may optionally carry a bounded single-component `project_name` and,
only with it, an `output_stem`. They are logical names, never paths. Empty,
absolute, drive/UNC, separator-bearing, traversal/dot, control-bearing,
Windows-reserved, overlong, and nonportable filename forms fail during static
planning before operation reservation or private HTTP. The same validator is a
compatibility export used by the private request model and gateway.

Live submission resolves a unique job directory under the private gateway's
existing `PROJECTS_OUTPUT/<project_name>` root and rechecks exact parent/root
containment. Public dry-run reports only the logical assignment and performs no
filesystem lookup or write. Public submit results likewise expose no resolved
directory. Omission preserves the existing temporary job behavior. The private
project tree is a donor-compatible grouping and inspection view only: the AR
operation remains the command authority and imported CAS artifacts remain the
output/lineage authority. This does not create an editable AR-wide project
object or permit caller-controlled paths.

Ordered VibeVoice CAS references remain deliberately excluded from project
assignment. Their verified staging, recovery, cleanup, and identity contract is
confined to `JOBS_DIR`; combining `reference_artifact_ids` with either named-
project field fails before submission rather than widening that proven root.

### Ordered VibeVoice references

VibeVoice synthesis may select either one dynamic/symbolic `voice` or an
ordered `reference_artifact_ids` array, never both. The artifact form accepts
one to four exact CAS identities, preserves order and repeated identities, and
requires the same explicit voice-consent receipt as voice import. Every
`Speaker N:` used by the request must address one of those ordered slots. Each
artifact is limited to 50 MiB and the request to 200 MiB; the retained donor's
15-second per-reference trim remains the inference bound. The accepted CAS
media set is exactly `audio/wav`, `audio/x-wav`, and `audio/flac`, matching the
qualified metadata/decoder path; MP3, Ogg, and M4A are not advertised or
accepted for this seam.

The public service performs only bounded manifest/media lookup before durable
reservation. H2 admission then precedes internal reference pinning, full CAS
integrity reads, and the single fixed private multipart submission. Definite
verification, precommit-contract, or private 4xx failures remove only pins
created by that attempt and release H2. Ambiguous/5xx outcomes retain exact
slot pins and the activity lease for recovery. Reserved pin identities are a
domain-separated digest in the internal `tts-vibevoice-pin:` namespace; they
do not embed the operation identity and are not a generic artifact-management
surface.

The private gateway stages the stream once into a new job-owned `references`
directory, verifies exact size, SHA-256, media signature, regular-file/no-link
identity, and persists only bounded descriptors in recovery parameters. Live
paths are reconstructed only inside the gateway/worker and never enter public
results, receipts, status/events, or operation documents. Startup removes a
bounded set of uncommitted staging directories. Worker recovery revalidates
the strict jobs root and job identity. A 128-entry locked worker-local cache,
keyed by exact job ID plus canonical descriptor digest, avoids hashing up to
200 MiB again for every text chunk: unchanged reuse must match the exact real
path and device/inode/mode/link-count/size/mtime/ctime tuple; any change forces
full digest/media revalidation, cache misses rehash, and model teardown clears
the cache.

Reference preparation reads metadata first. A short reference is not decoded
or rewritten before the VibeVoice processor consumes it. A long reference
decodes at most 15 seconds after fixed 8--96 kHz, one/two-channel, and frame
bounds. Prepared WAVs live only under the exact job directory. A separate
32-entry worker-local cache keys them by exact job/source/stat identity; this
bounds retained prepared audio to about 176 MiB and one preparation decode to
about 11 MiB. Stat change regenerates the entry, any partial ordered-batch
failure removes files created by that attempt, eviction/model teardown removes
the exact prepared files, and private job deletion removes the owning tree.

Output import records the ordered unique reference identities as immutable CAS
lineage, reconciles/releases the source H2 lease even without an earlier status
poll, and then releases the pins. Cancellation, failure, and recoverable
private jobs retain references. The explicit `reference_cleanup` action
requires an exact confirmation and command identity; it releases the source
H2 lease and exact-slot pins only after the private job is proven absent (404),
or after 72 hours for an indeterminate/reserved submission that never obtained
a private job identity. It never prefix-scans artifact references.

A successful private multipart response is accepted only when it is a JSON
object with a path-safe exact `job_id`, `status=submitted`, and
`model=vibevoice`. Malformed, oversized, or semantically mismatched 2xx
responses are ambiguous and retain both exact pins and H2. A connection loss
after the gateway committed a 202 still has no existing atomic, probeable
private submission identity. That case deliberately remains fail closed: the
operation becomes indeterminate, automatic retry is forbidden, pins/H2 remain,
and only the bounded confirmed cleanup rule above can release them. A new
submission registry was not improvised for this slice.

Worker reference/decode failures cross the private boundary only as the fixed
`vibevoice_reference_invalid` code and a path-free message. The application
service additionally redacts deterministic Windows drive/UNC/file-URI and
known private Unix-root strings in nested private status/error values while
leaving ordinary prose unchanged. Recovery preflight failures fail the job with
a fixed message and always clear the in-flight registration. Private job
deletion reports success and evicts its index only after the exact directory is
proven absent; old-job cleanup does not count failed or partial removals.

## Voice and artifact boundary

Voice import requires:

1. a verified immutable audio artifact under 50 MiB;
2. `consent.confirmed=true`; and
3. a basis of `self`, `authorized`, `licensed`, `public_domain`, or
   `synthetic`.

The receipt records the consent policy and hash, not a private filesystem
location. Reference audio is streamed over the private listener and receives a
deterministic content-derived voice name. Public callers use that name through
the engine schema; they never submit an absolute, drive-relative, UNC,
separator-bearing, traversal, file-URI, or expansion-like path. The donor's
official Bark `v2/<language>_speaker_<n>` catalog remains an exact model-specific
identifier exception, not a general path escape.

TTS output, chunk audio, job/project archives, voice audio, captions, timing,
and transcription results are imported into the common content-addressed
store with operation/job lineage. Identical bytes from different private
sources reuse the verified CAS identity without rewriting immutable metadata.
Binary content and private paths are not embedded in application-service JSON.
Technical signature validation is recorded; perceptual review remains
`not_run` until performed.

The core `vme.transcription` service is a least-privilege consumer of this
artifact boundary. It requires both `tts:invoke` and `vme:timeline`, forces
word timing, verifies exact transcript lineage from CAS, and passes only strict
cues to the existing VME timeline authority. It does not own another Whisper
runtime, model copy, worker, listener, Python environment, or FFmpeg process.

## Current evidence and limits

Focused service tests prove loopback enforcement, secret-header use,
private-field redaction, exactly-once submission and mutation, no stored
synthesis text, consent rejection/acceptance, exact destructive confirmation,
bounded list filters, streaming multipart input, owned status/events, CAS
deduplication and artifact import, fenced chunk editing, SRT/timing lineage,
transcription artifacts, and truthful partial disabled-runtime status. Focused
static-planning tests additionally prove deterministic no-gateway planning,
strict path/raw-audio rejection, donor-specialized speaker-prefix retention,
bounded chunks, fixed shared planning/execution ceilings, safe donor voice IDs,
pre-effect rejection of path-like voice values, and one shared product/private-
engine text implementation. They also prove exact static-catalog engine/field
coverage, deterministic version/digest identity, private-field absence,
required-rule/validator agreement, and no-effect discovery while the gateway
is stopped or unobservable. Named-project tests additionally prove exact
component bounds, pre-effect rejection, filesystem-free pathless dry-run,
exactly-once forwarding/replay, contained private resolution wiring, omitted-
field compatibility, and the explicit VibeVoice staging restriction. Ordered-
reference tests prove H2-before-hash
ordering, exact order/duplicate preservation, reserved digest pin identities,
path-free durable/public surfaces, definite-failure cleanup, ambiguous restart
retention and bounded cleanup, output lineage/release, strict staging and
recovery, and worker cache miss/reuse/tamper behavior. The native `media.audio`
suite separately proves
the transferred 21-effect editor against an isolated exact
`soundfile==0.14.0` install target.

No model or GPU was loaded in this adaptation slice. Individual optional
engines retain their existing qualification grade; the application surface
does not make catalog presence equivalent to installed, loaded, verified, or
perceptually accepted output. Historical SpeechT5/other donor execution
evidence does not authorize current flattened runtime activation: all 20 TTS
engine/auxiliary component packs remain non-installable under the current lock
inventory. Exact packs and final portable qualification remain later gates.
