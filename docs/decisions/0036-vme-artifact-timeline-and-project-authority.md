# ADR 0036: VME artifact, timeline, and project authority

Date: 2026-08-28  
Status: accepted, qualified with limits

## Context

The first Linux-native VME slice owned bounded current/named project files and
optimistic persistence, but it validated only the outer envelope and exposed
only legacy loopback project routes. The donor VME contains a much broader
159-route bridge and filesystem-oriented clip sources. Copying that bridge
would create a second application platform, leak path semantics, and compete
with Agent Rocko's artifact, ingress, operation, logging, resource, and render
authorities.

Sections 26-29 of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md`, the VME appendix, and Area
5 of the pre-UI convergence plan instead require one media identity across the
Media Library, canvas, timeline, creator engines, and remote API; typed project
commands; optimistic revisions; durable idempotency; inverse actions; live
events; reference-aware retention; and no dependency on the separate Windows
build.

## Decision

Agent Rocko owns a typed VME application authority beneath the existing
`vme.projects`, `vme.timeline`, and shared `vme.render` capabilities.

- A project has a bounded `media_bin`. Each item is a stable media ID mapped to
  a verified immutable `sha256:` artifact. Clip source paths, donor refs,
  thumbnails-as-paths, and relative blob paths are forbidden at the project
  boundary.
- Timeline validation enforces bounded unique tracks/clips/media, compatible
  clip/track types, nonnegative time/trim ranges, registered media references,
  safe output basenames, and valid transition references. Advanced donor
  fields may remain present, but their render support is not implied.
- The command surface supports artifact registration/removal, atomic artifact
  insertion, track/clip/transition add-update-remove, clip movement,
  placeholder resolution, output/timeline replacement, and bounded compound
  commands. Preview performs validation and artifact verification without a
  write.
- Apply requires the exact current change token or named-project revision plus
  a command ID and idempotency key. A durable SQLite fence is established
  before the file effect. The saved project contains a bounded recovery marker,
  allowing a restart to recognize an already-written command without applying
  it twice.
- Every accepted change produces an ordered generation/cursor event, affected
  entity identities, and an inverse description. The authenticated application
  service exposes polling and streaming from the same durable event plane.
- Project media creates deterministic artifact references. New references are
  established before publication; removed references are released after the
  new project is durable. An interruption therefore fails toward retention,
  not premature blob deletion.
- Operational logs contain command/request hashes, project keys, event type,
  sequence, counts, and outcomes. They do not contain clip text, media bytes,
  private paths, idempotency values, or full project documents.

`vme.render` now uses the dedicated AR-owned project render runtime and the
same global native-process/H2 substrate used by finished media. It does not
create a second resource broker, process runner, artifact store, ingress, or
Python. The generic `media.finish` capability remains separate. The donor
renderer and bridge are not copied as parallel public authorities, and the
separate VME Windows build remains excluded.

## Consequences

Rocko, a later GUI, Codex, or an ordinary remote client can use the same typed
project/timeline behavior through the one authenticated ingress. The slice
adds no Python, venv, public port, GPU reservation, model, or UI.

This is `qualified_with_limits`: project/media/timeline command semantics and
the bounded project-to-FFmpeg production call path are locally qualified.
Exact donor parity for all effects, animation, compositing, subtitles, beat
features, perceptual output, and native portable-Linux execution evidence
remain separate gates. Those features must extend the typed command and render
authorities rather than restoring donor path or route ownership.
