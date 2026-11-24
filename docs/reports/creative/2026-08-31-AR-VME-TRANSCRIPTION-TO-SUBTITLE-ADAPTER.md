# Agent Rocko VME transcription-to-subtitle adapter

Date: 2026-08-31

## Outcome

Agent Rocko now has one frontend-neutral `vme.transcription` application
capability that turns an immutable audio artifact into revision-checked VME
subtitle clips by composing two existing authorities:

1. `tts.transcribe` owns the Whisper effect, durable operation reservation,
   exact replay, and transcript artifact;
2. `vme.timeline` owns strict cue validation, project concurrency, durable
   command replay/recovery, inverse data, and `vme.subtitles.imported` events.

The adapter is core in-process source. It adds no Whisper runtime or model
copy, worker, Python, virtual environment, listener, public port, donor bridge,
path, URL, raw command, FFmpeg invocation, or new lifecycle owner. The separate
Windows VME build remains excluded.

## Least-privilege public boundary

The authenticated route is `POST /api/v1/vme/transcription` on AR's existing
port. Its static application definition requires both `tts:invoke` and
`vme:timeline`. It is separate from `vme.timeline` because a timeline-only
caller must not gain indirect authority to invoke TTS, and unavailable Whisper
must not make ordinary timeline editing unavailable.

Public API truth is regenerated at 49 capabilities, 49 paths, 58 examples, and
110 schema entries. The capability reports `emits_events: true` because its
committed timeline mutation emits the existing durable subtitle event; the
adapter does not invent a second event stream.

## Exact identity and restart rule

The caller supplies one bounded `operation_id` and `idempotency_key`. The
adapter derives stable subordinate identities without accepting caller paths
or commands:

- one `vme-transcription:tts:<operation-digest>` TTS operation;
- one `vme-transcription:timeline:<operation-digest>` VME command;
- a canonical full request SHA-256; and
- a separate transcription-subrequest SHA-256 for the subordinate TTS
  idempotency key.

An exact completed TTS operation replays through the existing TTS authority
without another model effect. An exact completed VME command replays its stored
receipt without another project mutation. Cancellation or deadline expiry is
checked before transcription, after transcription, during artifact
verification/read, before timeline mutation, and before returning success. If
cancellation occurs after the transcript artifact commits but before the
timeline command, an exact retry reuses the completed TTS result and proceeds
to the existing VME authority. Existing rejected or indeterminate subordinate
operations remain fail-closed; the adapter does not manufacture recovery
authority that TTS or VME does not have.

## Transcript evidence and cue conversion

The adapter forces `word_timestamps=true` and accepts only the retained exact
Whisper size set: `tiny`, `base`, `small`, `medium`, or `large`. Before reading
timing JSON, it verifies that the returned CAS artifact has:

- media type `application/json`;
- producer `agent-rocko.tts.transcription`;
- the exact derived TTS operation identity;
- the input audio artifact as its sole parent;
- the exact requested task and Whisper size; and
- persisted word-timestamp metadata.

The transcript artifact is bounded to 16 MiB. Timed segment arrays map directly
to strict VME cues. If only words are present, a deterministic policy groups on
sentence endings, pauses of at least 0.75 seconds, 84 characters, or six
seconds. Every row must be finite, nonempty, at least 1 ms long, ordered, and
within the existing 2,000-cue/24-hour VME limits. Invalid, absent, unordered, or
excessive timing fails closed; no duration or missing text is guessed. Private
transcript fields remain inside CAS and are never returned by this adapter.

## Honest optional readiness

`vme.transcription` is not an optional install component. The earlier
driverless `vme.transcription` catalog row was removed because core Python
source should not pretend to be a downloadable component pack. Its only
optional runtime/model gate is `tts.whisper`.

Readiness recursively checks one component-state snapshot for the current
catalog fingerprint, exact qualified-and-installed `tts.whisper`, its
dependencies, and every exact shared dependency group. It also requires live
request-accepting `tts.transcribe` and `vme.timeline` bindings. Today the
capability is truthfully unavailable because `tts.whisper` remains
`pending_ar_qualification` and has no exact selectable model-pack identities.
The exact five-root speech-transcription Python lock does not contain or imply
model weights.

This adapter closure does not close the distinct immutable candidate-rootfs
build/replacement gap recorded in
`docs/reports/runtime/2026-08-30-AR-OPTIONAL-ROOTFS-LIFECYCLE-GAP-AUDIT.md`.

## Verification and effect boundary

Six focused adapter cases cover current unready Whisper truth, exact segment
conversion/replay, cancellation between TTS and timeline with transcript reuse,
deterministic word grouping, invalid lineage/timing rejection, strict Whisper
size rejection before effect, and the two-scope registry boundary. The final
independent VME adapter/optional-ledger/API/portable-contract set passes **37
tests**. Generated OpenAPI and manifest files exactly match the source catalogs,
and the affected Ruff set is clean.

No GPU, model load, network, download, install, WSL, FFmpeg, donor process,
public listener, venv, second Python, or UI work occurred.

## Remaining bounded gates

- qualify exact selectable Whisper weight identities and a complete component
  pack before changing readiness to available;
- retain the one shared TTS worker/model owner during later live/GPU proof;
- qualify the separate immutable-rootfs build-to-guardian lifecycle before
  claiming qualified absent Python components are first-run installable; and
- later exercise one authorized live transcription only when model/GPU testing
  is intentionally scheduled; the deterministic adapter itself is complete.
