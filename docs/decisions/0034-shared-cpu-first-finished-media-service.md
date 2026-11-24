# ADR 0034: Shared CPU-first finished-media service

Date: 2026-08-28  
Status: accepted, qualified with limits

## Context

Creator workflows, Omni, TTS, and VME all need dependable media finishing.
Copying separate FFmpeg wrappers into each historical application would create
four command surfaces, four artifact rules, and duplicated process/resource
ownership. `vme.render` was already declared in the product catalog but had no
application-service binding.

Sections 26 and 28 of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` require native CPU work
before optional learned enhancement: immutable inputs, bounded CPU/I/O,
technical validation, readable manifests, progress, cancellation, restart
recovery, and one common artifact/job plane.

## Decision

Agent Rocko owns one `media.finish` service. The existing `vme.render` identity
is a compatibility binding to the same runtime, not a second implementation.

- Requests accept content-addressed AR artifact identities and typed numeric or
  enum transformations only.
- Requests never accept filesystem paths, commands, FFmpeg arguments, filter
  expressions, environment variables, or shell text.
- Analyze validates immutable inputs, binaries, resources, and plan semantics
  without starting a process.
- Submit durably reserves the operation before native work and provides exact
  idempotent replay.
- FFprobe and FFmpeg run without a shell through the global H2 broker, exact
  distro containment, bounded logs, timeouts, one explicit thread budget by
  default, cancellation, and cleanup-before-resource release.
- Results are re-probed. Expected audio/video streams, decodability, dimensions,
  duration evidence, and audio/video duration delta are recorded separately
  from perceptual review.
- The media output and a readable processing manifest become immutable CAS
  artifacts with parent lineage, binary and command hashes, resource fencing,
  log hashes, settings, probes, validation, and operation references.
- An interrupted durable operation never silently reruns after restart. An
  explicit `recover` increments the attempt and executes again from immutable
  inputs. An inactive exact cancel becomes terminal without guessing about a
  process.

The first bounded native surface includes trim, fades, gain, single-pass LUFS
normalization and true-peak targeting, limiting, compression, parametric EQ,
high/low-pass filtering, conservative FFT denoise, resampling, channel/PCM
selection, pitch-preserving tempo, audio extraction/replacement/addition,
remux, scale/fit, frame-rate conversion, bounded sharpen/denoise, and basic
color adjustment.

## Deferred rather than implied

Multi-segment composition/crossfade, measured two-pass loudness workflows,
two-pass stabilization, raw remote artifact byte delivery, full VME timeline
rendering, and learned restoration remain explicit later gates. Learned or
generative work will never be labeled as lossless native finishing.

## Consequences

The same headless implementation is available to Rocko directly and through
the authenticated API on the one product listener. It adds no Python, venv,
GPU requirement, donor environment, public listener, or visual UI. Production
execution is blocked honestly if the global resource broker, FFmpeg, or
FFprobe is unavailable.
