# ADR 0035: Typed TTS application services and artifact boundary

Date: 2026-08-28  
Status: accepted, qualified with limits

## Context

The transferred TTS gateway already owns a broad, source-maintained engine
schema, worker lifecycle, long-text job pipeline, chunks, recovery, voices,
transcription, timing, captions, verification, and output files. Its older
compatibility routes were reachable through a broad HTTP forwarding surface,
but authenticated `/api/v1` application services for `tts.manage`,
`tts.synthesize`, and `tts.transcribe` were only catalog promises.

Sections 12, 13, 24, 26, and 27 of the design concepts require independent
remote access without public donor ports, one common artifact/operation plane,
engine-specific controls, voice consent, durable ambiguity handling, and exact
private-worker ownership.

## Decision

Agent Rocko now binds all three TTS application capabilities to the existing
private gateway through an explicit, loopback-only client. This is not a
generic route proxy.

- The client accepts only an AR runtime endpoint, rejects port 10190, embeds no
  public address, uses the exact private token, bounds JSON and binary replies,
  and records content-free request evidence.
- Public actions choose every upstream method and route. A caller cannot
  supply a URL, path, private header, command, environment value, output path,
  `save_path`, `deliver_to`, or raw `reference_audio` field.
- Public `voice` values are model-native identifiers, descriptions, or
  uploaded-voice basenames. NULs, absolute/drive/UNC paths, separators,
  traversal markers, file URIs, and environment-expansion forms fail before
  any private request. The exact official Bark `v2/<language>_speaker_<n>`
  catalog is the sole safe slash-bearing symbolic form.
- The gateway's maintained model schema remains the engine-control authority.
  AR preserves the remaining safe model-specific request fields rather than
  collapsing every engine to a false universal request.
- Side-effect-free synthesis dry run is owned directly by AR and remains
  callable while the optional gateway is stopped. The transferred engine
  imports the same model-aware text chunker, including dialogue speaker and
  voice-design prefix rules, as well as the fixed 100,000-character and
  500-chunk ceilings. Live submission passes the same static validation before
  durable reservation or private HTTP, so planning and execution have one
  bounded authority. This path starts no worker, model, GPU, network, WSL
  action, artifact write, or durable submission reservation.
- Synthesis submission reserves a durable AR operation before the private
  request. Exact replay returns the stored result; a timeout, transport loss,
  or server-side failure after dispatch becomes `indeterminate` and is never
  automatically submitted again.
- Status, cancellation, output verification, chunk editing and rerun, caption
  generation, and bounded event streaming resolve through the AR operation,
  so one caller cannot inspect another caller's donor job by guessing an ID.
- Chunk edits, reruns, and caption generation have their own durable command
  identities and replay fences.
- Voice import accepts only an immutable AR audio artifact and an explicit
  consent receipt with a supported basis. Audio streams as multipart bytes;
  it is not base64-expanded and the caller never receives the gateway path.
- Transcription accepts an immutable audio artifact, streams it to the private
  gateway, and persists the transcript/timing JSON as a child artifact.
- Audio, SRT captions, and timing output are retrieved, bounded, signature-
  checked, and imported into the shared CAS. Private paths, ports, tokens, and
  private URLs are removed from returned documents.
- Technical output validation and perceptual review remain distinct.

The optional-component authority remains the owner of heavy model-pack
installation, exact locks, licensing, updates, and removal. Whole-product
shutdown remains the only public shutdown authority; private TTS shutdown and
maintenance routes are not projected as competing controls.

## Consequences

Every currently installed TTS engine can use its truthful model-specific
schema and common job pipeline through the one authenticated AR ingress. The
base distro still adds no model, GPU reservation, Python, venv, or public port.
Uninstalled or unqualified model packs remain visible through component and
catalog truth but are not upgraded to verified inference.

The verified local slice uses a real loopback HTTP fixture plus the complete
existing TTS regression family. Live model loading was deliberately skipped
because the user reserved the GPUs and prior TTS gateway/SpeechT5 evidence
already covers that boundary. Model-by-model load/infer/unload, perceptual
quality, portable Linux installation, and remote raw artifact-range delivery
remain separate gates.
