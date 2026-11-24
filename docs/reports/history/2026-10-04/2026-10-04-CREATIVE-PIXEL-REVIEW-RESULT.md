# C448: local pixel review catches the weighted-image mismatch

The saved C447 PNG is technically valid and delivered, but does not clearly depict
the requested observatory. One independent Qwen vision call inspected its actual
pixels and correctly rejected that semantic mismatch. There was no regeneration.

## Exact result and scope

- Image: `sha256:dd111e0311dca24dfc91eb71025bdbbfbbdeecaad3278ccaf989df8af95ebbbe`.
- Request: a cheerful square postcard of a retro space observatory above colorful
  clouds, suitable for a children's story.
- Review route: `local.creative-vision-review-20261004`, retained Qwen3.8-27B
  Q4_K_M plus its verified F16 projector; stock CUDA llama.cpp.
- One 16,384-token slot on the 3090; reasoning off, Q8 KV cache, 22,000 MiB
  VRAM and 24,576 MiB host RAM reservations. These are reservations, not measured
  peak usage. The 3060 continued its Windows desktop use.
- Criteria were written before any model call. The exact request was saved before
  submission. The existing `vision.describe` service attached the artifact, used
  its existing 1,024-token ceiling and kept the image pin until inference ended.
- Response: 7.007 seconds. The model identified concentric rings on a tiered base,
  clouds, stars and a small white vehicle. It distinguished interpretation from
  visible features and said the central object resembles a target or stylized
  eye, rather than an identifiable telescope or building.
- Suggested correction: a distinct telescope tube or recognizable dome. Direct
  operator inspection of the same PNG supports this rejection.
- Runtime log: 414 prompt tokens, 211 generated tokens, 6.513 seconds of model
  processing. This is a short visual call, not a coding/long-reasoning benchmark.

This was an **operator-started review through AR's first-party UI API**, with
loading, placement and release performed in the visible Models UI. It was not a
lead-created reviewer assignment, a formal workflow approval, or an autonomous
review/repair loop. No CLI vision support is claimed: current native CLI adapters
explicitly refuse image attachments. The existing local vision path was used.

## Verification and cleanup

The UI library supplied the existing model binding; no weights were copied or
downloaded. AR published the route only after the runtime reported vision support.
Load publication took 230.852 seconds from the saved route timestamps.

Release finished with state `stopped`, no published route, zero contained processes
and no active invocation. Full source shutdown reported zero surviving processes,
listeners, leases or activity bindings. The governed browser also closed cleanly.
Ports 10218, 10228, 18388 and 18523 were closed. The 3090 returned to 6 MiB.

No production code, tool catalog, routing policy, coding permission, deadline,
recovery rule or scheduler changed. Nine production/config/contract/test files
changed by C447 still match their recorded fingerprints. No tests were rerun,
because this checkpoint changes only evidence and tracking documents. Nothing was
built, packaged, installed or activated. No skill was activated or published.

Operator setup errors remain recorded: an invalid source selection, and exact
labels used where the semantic browser names included explanatory text. They
caused setup timeouts, not model failures. Later commands used observed controls
and the actual enum values. There was exactly one load and one pixel review.

## Continue from here

The immediate related gap is acting on the review: have the orchestrator repair
the rejected image with one bounded generation, preserve the old artifact, and
review the new output. Keep resource scheduling explicit; generation and vision
review must not overbook the 3090. A separate GPU for the small diffusion job is a
candidate to avoid repeatedly cold-loading Qwen, subject to the existing resource
preflight. That configuration is not yet qualified.

Continue CR01-CR10 after this bounded repair. Weighted Omni music/video, true
multi-GPU/offload, cancel/crash recovery, task-list review/repair, music video,
skill reuse and installed/native delivery remain open. C447's approval/discovery
friction still prevents a one-prompt autonomy claim. Shared coding behavior is
unchanged; any future shared-flow fix must include its coding regression paths.

Evidence: `artifacts/maintenance/creative-image-review-20261004/manifest.json`.
Start with `review-criteria.json`, `pixel-review-request.json`, `pixel-review.json`,
`vision-ready.json`, `vision-runtime.log`, `operator-ui-reconnect/vision-route-final.json`
and `source-shutdown.json`. The screenshots show UI loading and release, not a
vision-review panel. C447 retains the exact original PNG and Media screenshot.
