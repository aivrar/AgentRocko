# PORT19 editor review and continuation - 2026-09-26

Review of `2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md` and its new editor modules.
All work in this checkpoint is **source-only**. No build, activation, installed-app start,
model download, model inference, or commit. The installed qualified image is unchanged.

## Extent confirmed

Claude added functioning source implementations for media multiselect/placement, text
style and animation, motion presets and transform copying, BPM-grid editing, clip/layer
effect copying, layer effects, clear/delete selection, and Overwrite/Insert/Free placement.
These are substantial additions, not a complete Video Editor port or installed acceptance.
The browser specialist restriction and intentional Canvas/ACE checksum repairs are present;
this batch leaves those fixes intact. Historical whole-suite failures are not new editor
regressions, and the 47-minute foundation suite was not repeated.

## Review fixes applied

- Clip deletion used append-only inverses. Undo could change compositing order for clips
  sharing a layer/start, and partial selection or layer deletion did not restore array order.
  `add_clip` now accepts a validated optional insertion index. Clip deletion and media/layer
  cascade inverses preserve original indices. Existing append callers remain compatible.
- Insert placement now sorts spans before resolving overlapping clips; saved array order
  cannot change the landing time. Stationary drops do nothing instead of carving/rippling.
- Overwrite and Split agree on the 40 ms minimum boundary.
- New text skips locked text layers and rejects placement beyond the 24-hour timeline.
- Short text/motion animations respect short clip durations and nullable out-points.
- Media lengths are cached by immutable artifact identity, not project-local media IDs;
  stale entries are pruned to the loaded project's media. Metadata probing removes its
  listeners and settles once, preventing cleanup errors from recursively cleaning up.
- Clip dragging is disabled while an edit is busy. Beat montage refuses subminimum video
  sources instead of extending them and checks the timeline limit before issuing commands.

## Next editing gap completed

Dragging a selected clip moves the full selected group as one undo step. Relative time and
track offsets are preserved; clamping at timeline zero moves the group together. Every source
and destination layer is checked for locks and type compatibility before any edit. Free mode
finds room for each layer's group span, Insert opens that span, and Overwrite carves only
occupied intervals, preserving unselected content in gaps. Cuts are evaluated right-to-left
against the remaining original piece so multiple overlaps cannot use stale clip geometry.
Single and group moves share the same implementation. Snap targets exclude the moving group.

The inspected donor `web/src/timeline.js` `startClipMove`/`placeClipAt` moves one clip. Treat
selection dragging as an AR improvement completing the new selection workflow, not evidence
that this exact group implementation was copied from the donor.

## Additional donor port completed: CPU frame interpolation

Ported donor `bridge_tools._fps_chain` into the native compiler for explicit
`fps_interpolation: minterpolate`, exposed as **Motion interpolation (CPU)** in
Command > Set Output. Auto remains off; still images and videos already at or above
output FPS keep the ordinary FPS conversion. Unknown video FPS is rejected before
execution. Bounded end padding supplies the filter's look-ahead without truncating
last frames, and the result is trimmed to the requested clip duration before effects.
The existing render resource request now reserves interpolation buffers from verified
source dimensions (before scaling), including conservative transition-instance overhead.
Existing broker admission, process containment, cancellation and thread limits are retained.
No neural model, new dependency, arbitrary filter input or separate process authority.
Guided dropdowns now have explicit accessible names; their option text no longer becomes
part of the control's label.

## Verification

- 47 distinct focused UI tests pass across edit modes, text style, motion presets, media
  placement/probing, timeline edits, and beat tools. Only changed/failed groups were rerun.
- 61 editor service tests pass (`test_vme_layers.py`, `test_vme_application_services.py`).
  The new group integration test imports the actual JS builder through Node, applies its
  returned command through the real service, and checks exact undo. Partial deletion and
  layer deletion check clip order and redo, rather than sorting away order differences.
- Another 67 existing project/creator UI checks pass for the output-control integration.
- 10 focused interpolation/output-mode/capability checks pass, including actual FFmpeg
  renders comparing interpolation against frame duplication (16 output frames, altered
  intermediate pixels, preserved tail), source-resolution memory accounting, and rejection
  of unknown FPS. One existing real-service-to-governed-runner render integration check passes.
- Ruff passes for the changed Python files; workspace JS syntax check passes.
- Source Chromium editor check passes with no page/reported/inline errors. It now exercises
  selected group drag and one-step Undo, alongside Claude's feature clickthroughs. The stub
  was corrected to preserve clip deletion inverses and insertion indices. This is a source
  UI fixture, not installed/native or real-backend browser acceptance.
- Evidence: `artifacts/maintenance/port19-vme-media/source-media-bin-check.json`,
  `review-browser-run.log`, and `source-group-move-1441.png` (visually inspected).
- The separate `check_interpolation_ui.py` drives the real source output selector and checks
  the serialized service command, with no browser errors. Evidence: `source-interpolation-check.json`
  and `source-interpolation-1441.png` in the same directory (visually inspected).

## Open continuation, in scope

1. Analyzed beat editing is now source-complete; see the continuation below.
2. RIFE and AI upscaling remain separate model/runtime/download work. CPU minterpolate is
   now source-implemented and tested, but installed/native qualification remains outstanding.
   Do not describe all frame interpolation as blocked on neural-model downloads.
3. Preserve the wider source backlog already in the scorecard: owned workspace preview
   lifecycle, Comfy wait/queue/lifecycle reconciliation, Omni archive export/retention, and
   final installed qualification. This editor review does not close those items or rescore
   all four donors. Do not infer a completion percentage from uneven ledger record counts.

Continue direct implementation by the assistant, not AR self-modification. Keep changes
portable, resource-bounded and in donor scope. Batch coherent edits; use targeted checks;
no repeated full-suite/build loops. Complete the source scope before the planned final
build/qualification/activation. Preserve existing model data and the user's Omni installation.

## Continuation: analyzed beat editing - 2026-09-26

Ported the donor beat panel's analyzed-source timing into all four editing tools:
Suggest cuts, Snap clip starts, Split on beats, and Beat montage. The new Beat source
selector keeps BPM grid available and exposes saved analyzed audio-clip/audio-track
sources. Load beats reports verification inline. BPM-only inputs disable for analyzed
sources; edits require another load when the project changes. Empty analyses never
silently fall back to a BPM grid. No model execution or automatic download is involved.

The bounded `vme.timeline` `beat_markers` read reuses existing CAS/receipt/lineage
qualification and render alignment (clip trim, timeline position, source offset).
Only the selected source is loaded. Combined-track collisions merge deterministically.
The service checks project concurrency before and after artifact verification, observes
cancellation/deadlines, and rejects damaged artifacts. The default response is 500
events with explicit truncation; the editor requests up to the enforced 20,000-event
ceiling and refuses incomplete editing data. The typed client checks identity, revision,
ordering, range and counters. Existing specialist action restrictions remain unchanged.

Validation: 41 focused Python checks pass (four new behavioral tests plus the existing
VME service file); 23 distinct beat/client JS checks pass after correcting one new
test's expected exception class. The first attempted name filter matched no test and
is not counted; the corrected exact test-name filter passes the formerly failed test.
Ruff passes. The source browser now uses the real VME client and real project/artifact
services over a disposable local fixture, verifies suggestions, snap, revision
invalidation, splitting at 0.2/0.7/1.2/1.7 seconds, and exact undo. No page or inline
errors; screenshot inspected, controls align across the full timeline width.

Evidence: `tests/foundation/test_vme_beat_markers.py`,
`artifacts/maintenance/port19-vme-media/check_analyzed_beats_ui.py`,
`source-analyzed-beats-check.json`, `source-analyzed-beats-1441.png`, and
`analyzed-beats-browser.log` in that same artifact directory. Browser HTTP transport
is a disposable test adapter; this is not authenticated ingress or installed acceptance.
No build, activation, native application startup or model work occurred.

The final donor comparison also found missing auto-edit trigger controls. Min. strength
(0-1) and Timing shift (-8 to +8 seconds) are now exposed for both grid and analyzed
sources, following donor `beatAllowedForAuto`/`beatAutoTimes` and existing AR trigger
bounds. One additional behavioral test passes; the changed nine-test beat-tools file
was rerun once. The browser check was rerun for these new controls and confirms
strength 0.8 plus shift +0.1 gives two cuts with the next at 0.30 seconds.

### Next donor work inspected: Comfy wait boundary

TQ `tools/comfyui_tools.py:1305` implements `comfyui_execution wait_job`: bounded
internal polling, early return for terminal/lost jobs, without resubmission. AR's
`ComfyWorkflowRuntime.refresh` currently combines status reconciliation with `_complete`,
which downloads/imports outputs. Its default private HTTP client timeout is 30 seconds
per request; output streaming is separately byte-bounded. Do not wrap this entire
refresh in a sleep loop and call it a bounded wait. Port the wait using explicit request
deadlines/cancellation and distinguish runtime completion from artifact collection;
reuse exact instance-generation/operation ownership and existing publication authority.
No Comfy code, process, inference or test was changed/run in this continuation.
