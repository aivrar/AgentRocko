# Creative donor preservation tranche — 2026-08-30

This is the human-readable companion to
`config/product/creative-donor-transfer.json`, which is the machine-readable
code-level transfer ledger. The ledger's status words are deliberately strict:
`working`, `bound`, `preserved-unbound`, and `missing` do not mean the same
thing.

## Invariants kept

- one directly installed product Python and no new venv;
- one public authenticated port, 10190;
- global H2 admission for native processes and creative activities;
- one immutable CAS/artifact identity plane;
- private contained donor workers only; and
- no donor UI, public donor bridge, or donor state authority.

## Production wiring completed

### VME

`vme.render` is no longer the generic `media.finish` compatibility alias in
the production CLI. It now selects an exact current/named persisted project,
requires the matching change token/revision, verifies and probes only source
media actually referenced by non-text timeline clips, invokes the AR VME
FFmpeg compiler, moves the large filter graph to a bounded compiler-owned
script, and executes FFprobe and FFmpeg through the existing H2-governed
contained native-process runner. Unused reusable media-bin entries cause no
CAS verification or FFprobe work, repeated references reuse probe results, and
a text-only canvas uses zero source probes.

The operation is durable, owner-scoped, one-attempt/idempotent, cancellable,
restart-visible, and recoverable only from a retained exact output. Successful
execution publishes both the MP4 and a content-safe processing receipt to CAS
and holds references for both. The public service accepts no path, executable,
environment, FFmpeg argument, or filter expression. The generic
`media.finish` capability remains available for its original single-artifact
purpose.

Current limits remain explicit: the qualified production profile is MP4 CPU
output; unsupported donor effects fail closed. A bounded deterministic subset
of beat reactors is now production-bound: numeric `manual_bpm` sources can
drive qualified transform, text, and opacity expressions after deterministic
timeline/track/clip context projection. The compiler rejects caller-supplied
expressions, audio-analyzed/generated/mix sources, effect/background targets,
unknown scope or target values, excessive fanout, and incoming transition
pre-roll that cannot freeze reactive state. Native portable-rootfs execution,
GPU acceleration, perceptual review, broader beat behavior,
patterned/animated backgrounds, remaining unsupported effect/keyframe forms,
and subtitle sidecars not imported as timeline text remain later evidence or
implementation gates.

The donor's SRT parsing and cue-to-clip seam is now production-bound through
the authenticated `vme.timeline` authority. It accepts bounded inline SRT text
or strict cue objects, never a path or URL; validates every cue; stores
deterministic text clips; preserves unrelated text during scoped replacement;
and renders through the existing FFmpeg text path. Cancellation, optimistic
revision checks, durable replay, ordered events, and an executable inverse use
the existing AR authorities. Audio-derived transcription/timing and arbitrary
sidecar attachment remain unbound.

The in-process VME audio composer acquires a distinct `media_job` activity
lease around exact generation and recovery work. It reserves no false process,
GPU, provider, or network ownership. Normal completion/failure releases the
lease in a bounded `finally`; a new runtime releases any abandoned activity
because in-process work cannot survive that runtime restart.

### Omni

The production `omni.manage` service now owns MiniMax Music 3 load, status, and
confirmed unload. Inputs are bounded and defaulted at the AR boundary. The
`omni.generate` operation now has an owner-scoped cancel action and a durable
`cancelled` state.

The preserved donor worker uses a single-threaded HTTP server and exposes no
truthful cooperative in-flight cancellation primitive. AR cancellation
therefore retires the exact contained MiniMax worker and releases its H2 lease;
it does not falsely report that a request was cancelled while its process keeps
running. The eleven other Omni engine families now share one
production-composed generic supervisor with exact H1 generations, H2 leases,
containment, closed private routes, typed path-free invocation, CAS output
import, and coordinated shutdown. ACE-Step's transferred lyric-to-vocal,
text-to-samples, sample creation/formatting/understanding, and named LoRA
attach/list/detach controls are also mediated through that boundary. These
engines remain explicitly unqualified for weighted execution until their
granular optional packs and representative model evidence exist; control-plane
binding is not advertised as model-quality success. AR now production-composes
the generic reviewed-lock HTTPS acquisition, content-addressed cache,
H2/cancellation ownership, and transactional managed-view foundation. The
creative catalog still contains zero qualified pack locks, so that foundation
does not make any Omni engine or model implicitly downloadable or installable.

Audio Lab's retained ranked-generation behavior is now composed inside that
same `omni.generate` service without reviving its gateway or enabling the
private `generate_ranked` route. One bounded exclusive per-worker session owns
the read-only component-state request, all generation rounds, and all scoring
rounds under the request's one deadline. It confirms that the selected worker
already has Stable Audio and CLAP loaded; the optional CLAP variant is match-only
and never triggers a load or swap. Ordinary load, unload, and invocation remain
serialized; exact abort and process stop remain independently callable. The
service runs at most 16 existing `generate` calls serially, forces one waveform,
increments a supplied seed deterministically, and imports each qualified WAV
immediately under one deterministic operation-owned CAS reference. It then
runs existing `clap_score` calls serially and ranks scored candidates stably
above unscored candidates. One schema-v1 operation owns bounded incremental
progress, exact replay, fixed-reference recovery, cancellation, one overall
deadline, and indeterminate stop on uncertain private outcomes. Successful
partials remain in CAS; recovery never repeats inference. Public results expose
only rank, finite score, seed, immutable WAV facts, and CAS identity. They do
not expose prompt/scoring text, raw private failures, paths, base64, URLs, or a
duplicate winner artifact. Optional packs and weighted model qualification
remain separate.

### ComfyUI

All 13 source files under the donor `comfy_nodes/omni_bridge` package are now
preserved under `engines/comfy/preserved/omni_bridge`. The payload manifest
locks every relative path, byte count, and SHA-256 digest and records the donor
commit. The staging driver performs no shell command or network request, checks
the entire source tree, rejects path/symlink escapes, refuses any pre-existing
target, and uses an atomic rename.

The payload is intentionally `preserved-unbound`, not silently activated. The
exact ComfyUI source revision and shared-Python dependency graph are not yet
locked, and four nodes call the retired donor gateway/token contract. The
remaining 20 nodes are Comfy-native, but partial implicit activation would make
the package's advertised node map dishonest. Qualification must resolve those
three blockers and change the manifest status before staging can mutate a
checkout. Comfy workflow validate/compile/submit/events/cancel/CAS and
private-process H2 supervision remain working. Every submitted workflow also
acquires a distinct `comfy_workflow` activity lease before `/prompt`, attaches
its exact prompt identity, and releases on terminal history, cancellation,
failure, or owning-process generation change. Lightweight background
reconciliation never imports outputs or advances the product operation; the
ordinary API refresh remains the sole artifact-import and operation-transition
authority.

### TTS

No duplicate lifecycle splice was made. The current TTS application operation
remains the only product-operation authority. Submit, chunk rerun, and job
recovery acquire a logical `tts_job` activity lease before their private effect
and attach the exact donor job identity. The donor job manager durably records
every selected reusable-worker PID incarnation and closes the exact assignment
in `finally`; gateway restart marks interrupted work failed and closes stale
assignments. The private content-free lifecycle projection lets one bounded AR
monitor import those observations and release terminal leases. A long-lived
reusable worker is deliberately not process-bound to an individual job,
because doing so would falsely grant that job ownership until the shared worker
exits. The older `tts_global_resource_lifecycle.py` ingress helper stays
uncomposed because it would duplicate the current operation authority.
Optional per-engine install drivers remain missing; catalog entries alone are
not installers.

## Focused evidence

- preserved Comfy payload: complete hash verification and fail-closed staging;
- creative H2: durable receipt-before-bind recovery, exact activity fencing,
  one bounded monitor, and zero-survivor shutdown ordering;
- VME: exact project revision, compiler invocation, filter-script
  materialization, referenced-input probes only (zero for text-only), the
  FFmpeg execution and output probe, CAS output/receipt/reference retention,
  durable schema, and idempotent replay;
- Omni: bounded load/defaults, confirmed unload, owned-operation cancellation,
  durable cancelled state, exact worker-retirement behavior, plus serial
  Audio Lab ranked generation/scoring with incremental CAS/recovery truth; and
- CLI: canonical production composition uses the dedicated VME binding.

No donor application, browser/UI, model, GPU workload, or download was started
for this tranche. Existing focused compiler/finished-media tests did execute
their already-qualified small CPU-only FFmpeg fixtures.

The later bounded Audio Lab ranked acceptance passed all 27 Omni
application-service tests and the 3-test exact state/session-ownership
private-worker slice; targeted Ruff passed. The private slice proves bounded
contention, unchanged load/unload/invoke serialization, exact abort during a
ranked call, and session release after errors/cancellation using only the
existing small fake-worker fixture. No donor gateway, model, GPU, download,
public port, or external network service was used.

Final focused verification: Ruff reported no findings for every touched Python
module/test; 105 creative-runtime, compiler, application-service, ledger,
finished-media, and CLI tests passed; and 7 generated API-contract/manifest
tests passed. The
regenerated API manifest includes `vme-render-operation.schema.json` and the
updated Omni cancelled-state schema. Generated remote examples cover MiniMax
load, exact-operation cancel, and VME persisted-project render analysis.
