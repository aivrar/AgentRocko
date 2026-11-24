# Agent Rocko UI third tranche: shared Media Library

Date: 2026-08-31

## Purpose

Mount one AR-owned Media Library for artifacts produced or imported through
TQ/orchestrators, TTS, Omni/Comfy, and the Linux VME. This is a view over the
immutable `ProductArtifactStore`, not a fifth media database and not a proxy to
a donor port or donor filesystem.

## First live slice

- Read a bounded, keyset-paged artifact inventory through `product.state`.
- Read exact manifest, caller curation, and transfer truth through
  `artifacts.read` only when an item is selected.
- Filter the loaded bounded page by media family, producer, or visible
  metadata; label this honestly as a loaded-page filter rather than global
  search.
- Offer grid and compact-list presentations without changing product state.
- Preview authorized image, audio, and video content through the existing
  same-origin native artifact route. Native browser range requests use the
  first-party session cookie and do not expose a path, token, donor listener,
  or private port.
- Show stable artifact identity, type, size, created time, producer, operation,
  job, parents, curation, and provenance through progressive disclosure.
- Bound browser retention and continuation. No unbounded donor-style 500-item
  load and no per-card polling.

## Lifecycle and resource boundary

- One finite inventory request on route entry when shared Product State has no
  usable first page; continuation and refresh are explicit.
- One abortable detail request for the selected artifact.
- On selection change, route suspension, and unmount: abort pending reads,
  pause media, remove its source, call `load()` where applicable, and release
  all view listeners. This tranche creates no object URLs.
- Hidden workspaces do not decode or play media. Closing a view never cancels a
  producer operation.

## Donor behavior disposition

- Preserve Omni's media-family filtering, selection, player, metadata,
  provenance, pin/tag/collection/notes concepts, and action destinations.
- Improve Omni's fixed collection load and sequential bulk requests with AR
  keyset pages and the already-existing bounded curation batch authority.
- Reuse the VME media pane as a project-scoped selector over this same library;
  keep VME transport/timeline mutation inside `Projects > Video Editor`.
- Route TTS, Omni/Comfy, VME, Canvas, and orchestrator outputs back to the same
  stable artifact identity.
- Curation writes, destructive deletion, project insertion, Canvas placement,
  comparison, and export remain later controls until their exact mutation
  scopes and previews are mounted. The first slice must not acquire broad
  mutation authority merely to render a library.

## Focused qualification

- Strict Media client contract tests for identifiers, bounded inventory,
  detail manifests, curation, transfer descriptors, and abort propagation.
- Served-asset and first-party least-privilege scope assertions.
- One mandatory Playwright Media-workspace pass at normal and narrow desktop
  application sizes:
  navigation, filters, grid/list switching, selection, preview/inspector,
  continuation, focus, overflow, console/request errors, and bounded rapid
  switching/repeated activation. The pass must also verify Stop and survivor
  cleanup. If the app-hosted browser is temporarily unavailable, this evidence
  remains pending rather than being waived.

## Implemented Media workspace state

- `Media > Library` now has bounded keyset paging, an honestly page-local
  filter, grid/list presentation, lazy exact detail, explicit preview, and
  preserved cross-tab artifact selection.
- `Media > Player` now uses that same selection for explicit image, audio,
  video, and bounded text loading. Images have fit, 100%, zoom, rotate, and
  reset presentation controls; audio/video retain native controls plus Stop,
  Loop, and 0.25x-2x playback speed.
- `Media > Lineage` reads only manifest-recorded direct parents and production
  facts. Parent navigation is abortable with a bounded Back stack; unavailable
  children, project uses, references, and full ancestry are named rather than
  inferred.
- A focused race audit corrected interrupted suspend/resume state, staged page
  refresh cursors, stale async failures, request-control focus, and native
  preview recreation. Every Media read now has one controller and epoch owner.
- Focused JavaScript, served-asset, and transfer-ledger checks pass. The first
  Media Playwright attempt could not start because the app-hosted browser
  service exposed zero connected sessions. Its isolated AR server was stopped
  through the whole-product shutdown API with a clean receipt and no listener
  or process survivor. The visual and bounded adversarial pass remains required
  and pending; it was not substituted or waived.
