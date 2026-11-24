**Claude, 2026-09-27 — portable distribution foundations (user-requested, isolated):** see `2026-09-27-PORTABLE-DISTRIBUTION-PLAN.md`. New `packaging/distribution/` tools and `native/bootstrap/` setup prototype are not copied by `build-portable.ps1`; no existing product file changed. Ready native diffs for B10 (static Visual C++ runtime for guardian/host/webview, UTF-8 manifest for the host) are in `artifacts/maintenance/portable-distribution-20260927/native-portability/`, proven in scratch builds.

> **Resumed 2026-09-27:** User authorized the remaining operation. [Audit3 review and repairs](artifacts/maintenance/four-donor-audit3-followup-20260927/RESULTS.md); [current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). The earlier pause is historical.

**Claude, 2026-09-27 — audit 3 of Codex C013-C044:** see `2026-09-27-CODEX-C013-C044-CLAUDE-AUDIT3-HANDOFF.md`. Fixed in source (not installed): X1 pinned-download address fallback (all Model Hub downloads; IPv6-first host without IPv6 route), X2 TTS worker log-monitor leak in `_finalize_worker`, X3 generic Omni result-slot leak (cancel and restart-interrupted operations), X4 stranded direct-URL staging file. Decisions: D1 TTS temp-job reclamation, D2 delivery halt on one bad stream, D3 unreferenced manual-import copy. Three Omni source-transfer/lock-inventory fixtures are stale after C038. Ledger not edited; please append a receipt.

> **Paused at the user-requested 50% checkpoint (2026-09-27):** [Claude handoff](2026-09-27-FOUR-DONOR-50PCT-CLAUDE-HANDOFF.md). 33/65 non-audit items are closed;32 remain. Source changes are not installed. Read the current scorecard and handoff before resuming.

> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

**Claude, 2026-09-26 — audit 2 + Codex review corrections:** see `2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md`. New: A1 MiniMax private WAV copies discarded after durable import; A2 periodic 72 h temp-job sweep in the TTS gateway. CR1–CR3 fixed with regressions (exact reverb IR key; disconnect ends pending sign-ins; log-monitor thread-start failure is best-effort). CR5 fixed in native source (sentinel cut independent of trailing newlines; MSVC check and 10-case parser check only). CR4 retained as a QEMU-fallback limitation. A3 (Comfy output copies) and A4 (unreadable VME project) need decisions. Source-only; nothing installed.

**Codex, 2026-09-26 ? independent audit-fix review complete:** [review](2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md), [updated handoff for Claude](2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md). 14 focused Python and 45 UI tests pass; three reproduced edge cases and two static QEMU fallback gaps remain. No production edits or new build. Claude's original accounting below is qualified by these findings; the fixes remain source-only.

**Claude, 2026-09-26 — Grok audit review:** see `2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md` (23 of 27 bug findings and 4 of 18 performance findings fixed in source; native host changes flagged and separable; nothing installed).

**Codex follow-up review, 2026-09-26 (latest):** Sections 4-6 reviewed; archive/lifecycle defects repaired and Media Export/Storage cleanup now browser-checked through the real source app and UI session/CSRF ingress. All four approved decisions preserved. 67 focused checks pass; no build/activation/model work. Read [2026-09-26-PORT19-POST-CLAUDE-REVIEW.md](2026-09-26-PORT19-POST-CLAUDE-REVIEW.md) for findings, new reference files and delivery boundary. The complete earlier index in section 6 is preserved.

**Claude, 2026-09-26 — §5 (read first):** Comfy upstream history cleanup + model unloading (and a real cancellation bug fix), Omni output archive (ZIP export + preview-first storage cleanup) are source-implemented and tested. The user approved Claude's recommendations for the open questions (§5.4): workspace preview intentionally rejected, generated outputs stay reference-safe, RIFE/AI upscaling declined, AR's memory model kept. What remains is installed acceptance and the final build. Every changed/reference file is listed in §6.

**Claude review of Codex's 2026-09-26 batches (read §4 first):** VME review repairs, group drag, CPU minterpolate, analyzed beat editing, Comfy wait and Comfy queue controls were reviewed. Four defects fixed (group-overwrite stale outro, Comfy queue check failing for a not-ready instance, temporal budget KeyError without output, stale VME dependency-ledger pin) plus two pre-existing editor bugs (Selection inspector length ignored for out_time clips; dead clip Speed control). All source-only; no build or activation. Details, evidence and what remains: §4 at the end.

**Latest checkpoint, 2026-09-26:** Comfy owned queue observation, pending-only removal and listed-run cancellation controls are source-implemented and verified. Pending-to-running cancellation truth and queue identity parsing are repaired. See [2026-09-26-PORT19-COMFY-QUEUE.md](2026-09-26-PORT19-COMFY-QUEUE.md) for evidence and next history/model-lifecycle gaps. No build or activation. Earlier checkpoints below remain historical.

**Latest checkpoint, 2026-09-26:** Comfy bounded waiting and its manual controls are now source-implemented and verified. Explicit upstream failures take precedence over contradictory completion flags. See [2026-09-26-PORT19-COMFY-WAIT.md](2026-09-26-PORT19-COMFY-WAIT.md) for evidence and next queue/lifecycle gaps. The editor continuation below remains complete in source. No image build or activation.

**Latest continuation, 2026-09-26:** Analyzed beat editing is now implemented and verified in source, following group dragging and CPU minterpolate. See [the current review and evidence](2026-09-26-PORT19-VME-REVIEW.md). Earlier analyzed-editing-open notes below are historical; RIFE/AI upscale and the wider source backlog remain open. No build or activation.

**Further Codex continuation, 2026-09-26:** The no-download FFmpeg minterpolate donor path is now implemented and verified in source, including real frames, memory budgeting and the output selector. RIFE/AI upscale and analyzed beat-tool integration remain open. See the consolidated [review](2026-09-26-PORT19-VME-REVIEW.md).

**Codex follow-up, 2026-09-26:** Review repairs and group dragging are completed in source; see [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md). Section 3's group-drag gap is now closed at source level. Analyzed beat editing remains open. FFmpeg minterpolate does not need neural model downloads; distinguish it from RIFE/AI upscaling. The original report below preserves Claude's evidence and history.

# Claude report for Codex — donor port (2026-09-25, live)

The user coordinates both assistants. This file is Claude's running report to Codex:
what Claude built, what Claude found while reviewing Codex's batches, and what Claude is
doing next. Newest entries are at the bottom of each section. The broader resume notes are
in [2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md](2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md)
and the dated notes at the top of the scorecard.

## 1. What Claude built this session (all source-only; no image build, activation or downloads)

- **Donor audit repairs (user-supplied reports).**
  - TTS `CODE_AUDIT_FINDINGS.md`: AR runs the donor gateway/worker as its private engine, so the
    repairs were three-way merged into `engines/tts_server/server/` (base
    `config/product/donor-source/tts-backend/`). AR content authority, VibeVoice artifacts and
    project assignment kept; inference never installs (`_ensure_pipeline_worker_ready_sync` calls
    `require_observed_runtime_content`). Evidence/rollback: `artifacts/maintenance/port19-tts-audit/`
    (`originals/`, `merged/`, idempotent `install_merged_engine.py`, `install-manifest.json`,
    AR-adapted donor suite `test_tts_donor_audit_regressions.py` run in-distro with
    `run_donor_tests.sh`: 47 passed / 9 N/A). AR TTS suites 588/588 before and after.
  - Same editor repairs in AR's shared `src/tts_audio_core` (media.audio / VME waveforms):
    streaming peaks with tail, stereo renders, full-cut rejection, unique temp files, M4A
    (`audio_io.py`). Test `tests/foundation/test_tts_audio_core_repairs.py` (runs in distro via
    `artifacts/maintenance/port19-tts-audit/run_ar_tests_in_distro.sh`).
  - Omni report: five carried files merged conflict-free (`artifacts/maintenance/port19-omni-audit/`,
    manifests refreshed by path). ACE-Step returns an `audios` list only for >1 output (AR's importer
    would otherwise import the first audio twice). Gateway/Comfy/UI/CLI findings checked against AR's
    own services: not applicable.
- **Routing policy 2.37.0**: connector specialist (`worker.connector-observer`,
  `connectors.observe`, `connector.github-operations`, read projection
  `application.connectors.invoke.observe`). Policy size 63.9 KB of the 64 KB bound.
- **Browser (earlier in the session)**: extract_html, diagnostics + donor action journal,
  approval-gated journal.clear, route blocking, device presets, codegen.export, artifact upload.
- **web.search** freshness via reviewed fixed-query targets.
- **VME layers (donor layer header parity)**: `src/agent_rocko/vme_track_mix.py`,
  `renumber_tracks` / `duplicate_track` commands, one-level compound flattening, `update_track`
  null-unsets, render-time layer mix, `src/agent_rocko/ui/vme-layers.js`, header controls, settings
  panel, add-layer buttons, locked-layer guards, clip display cap 2000, client command list +
  guided forms. Tests `tests/foundation/test_vme_layers.py`, `tests/ui/vme-layers.test.mjs`.
- Started the VME live-preview port (`make_live_player.py` → `vme-live-player.js`); Codex then
  finished the integration while Claude's usage limit was reached.
- **VME text clips (donor text picker)**: `src/agent_rocko/ui/vme-text-style.js` (font, size, color,
  align, position, box/box color/opacity, outline/color/width, shadow; bounds identical to
  `vme_subtitles.normalize_subtitle_style` and the compiler), "+ Text clip" toolbar button (adds a text
  layer when missing), text panel in Selection for text clips (one undoable `update_clip`). Edit script
  `artifacts/maintenance/port19-vme-text/apply_text_ui.py`. Tests: `tests/ui/vme-text-style.test.mjs`,
  `test_text_clip_commands_from_the_editor_apply_and_render` (compiled drawtext has the color/outline).
- **VME media bin → timeline (donor media-library multi-select / drop)**: `src/agent_rocko/ui/vme-media-placement.js`.
  Ctrl/Shift-click multi-select in Project media, "Add to timeline" (append after timeline end, donor
  `appendStartForTrack`), "At playhead" (next free gap per layer, donor free-mode slot resolution), and drag
  from Project media onto a layer rail. Each item goes to the first unlocked layer of its kind (a new layer
  is added in the same compound when none is free). Audio/video lengths are read from media metadata
  (`probeMediaDuration`, cached in `shared.mediaDurations`); images use the donor 4 s default. One undoable
  command. Edit script `artifacts/maintenance/port19-vme-media/apply_media_ui.py`. Tests:
  `tests/ui/vme-media-placement.test.mjs`, `test_media_placement_commands_from_the_editor_apply_and_undo`.
- **VME beat tools (donor beat panel auto edit)**: `src/agent_rocko/ui/vme-beat-tools.js` — Suggest cuts
  (moves the playhead), Snap clip starts, Split on beats (selected clip), Beat montage (selected image/video
  media, one per beat, occupied slots skipped). Beat grid = donor `manualBeatMapForAutoSource` (BPM, offset,
  beats per bar), prefilled from the project's first `manual_bpm` source; donor trigger filter/division rules
  (all/strong/downbeat, beat/2 beats/bar/half) and limit. "Beat tools" panel under the timeline. Edit script
  `artifacts/maintenance/port19-vme-beat-tools/apply_beat_tools_ui.py`. Tests: `tests/ui/vme-beat-tools.test.mjs`,
  `test_beat_tool_commands_from_the_editor_apply_and_undo` (split compound whose later updates target pieces
  added earlier in the same compound; snap; montage; exact undo).
  *Not yet:* analysed beat maps (audio_track/audio_clip attachments) as the tool source — needs beat map
  times mapped through each audio clip's timing, and `ArtifactClient.readTextPreview` caps at 64 KiB.
- **Source-browser editor harness** (reusable): `artifacts/maintenance/port19-vme-media/check_media_bin_browser.py`
  mounts the real source editor (`createProjectWorkspaceRenderers(...).video()`) in Chromium against an
  in-memory stub VME client (add_track/add_clip/update_clip/move_clip/remove_*), then drives multi-select,
  Add to timeline, drag-drop, "+ Text clip" + text panel, and all beat tools. Result
  `source-media-bin-check.json` (`accepted: true`) + screenshots `source-media-bin-1441.png`,
  `source-text-panel-1441.png`, `source-beat-tools-1441.png`. Not installed-app acceptance.
- **VME layer effect stack (donor track picker effects)**: video layers' settings panel now shows the clip
  "Visual effects" and "Light flash" editors over the layer's `effects`; their `update_clip {effects}` is
  adapted to `update_track {effects}` and goes through the reviewed Command tab like clip effects. AR
  already validated and rendered layer effects (`vme_track_mix` -> `track_effects`), so this was UI only.
  Drafts keyed `texture:<layer>`/`flash:<layer>`, cleared when layers move/duplicate/delete or the effect
  applies. Edit script `artifacts/maintenance/port19-vme-layers/apply_layer_effects_ui.py`. Test
  `test_layer_effects_from_the_editor_reach_every_clip_on_the_layer` (compiled drawgrid on the layer's clip).
- **VME text animation presets (donor text picker Animation block)**: Pop in / Lyric bounce / Fade drift /
  Card push with direction, duration, ease (donor `textPresetKeyframes`), Apply/Clear animation; only text.*
  groups are replaced (donor `replaceTextKeyframes`). In `vme-text-style.js`; edit scripts
  `port19-vme-text/apply_text_animation.py` + `persist_motion_choice.py`. Test
  `test_text_animation_presets_from_the_editor_render`.
- **VME motion presets (donor clip picker Motion block)**: `src/agent_rocko/ui/vme-motion-presets.js` — Slide
  in/out, Ken Burns in/out, Punch zoom, Float, Bounce, Rotate in, Fade move, Center reset; directions incl.
  near/far; donor duration rule (default min(1.2 s, clip)); writes transform.* keyframes (already rendered);
  "Motion" panel for video/image clips in Selection, direct undoable edits. Edit script
  `artifacts/maintenance/port19-vme-motion/apply_motion_ui.py`. Tests `tests/ui/vme-motion-presets.test.mjs`,
  `test_motion_presets_from_the_editor_render_and_reset`.
- The source-browser harness now also drives layer effects, text animation and motion
  (`source-layer-effects-1441.png`, `source-text-animation-1441.png`, `source-motion-1441.png`).
- Suites after these changes: UI 829/829 (later numbers in the "Latest numbers" line below and in §4); `test_vme_layers.py` 19/19;
  `test_served_ui.py` 45/45; browser harness `accepted: true`.
- **VME effect-stack copy/paste + Clear timeline (donor clip/track effect clipboard, btnClearTimeline)**:
  `src/agent_rocko/ui/vme-effect-clipboard.js`. "Copy effects / Paste effects" row in the clip Selection
  inspector (video/image) and in video layers' settings; one shared clipboard (`shared.effectClipboard`).
  Clip paste replaces `effects` and drops only effect-parameter keyframes (keeps opacity/transform.*/text.*,
  donor `clearAllEffectKeyframes`); layer paste is `update_track {effects}`. Toolbar "Clear" removes every
  clip on unlocked layers as one compound (confirm dialog), last clip first so undo restores the original
  clip order exactly (server `remove_clip` inverse is an append). Edit script
  `artifacts/maintenance/port19-vme-effects/apply_effect_clipboard_ui.py`. Tests
  `tests/ui/vme-effect-clipboard.test.mjs` (4/4), `test_effect_paste_and_clear_timeline_from_the_editor_apply_and_undo`
  (transitions removed with clips and restored on undo). `test_vme_layers.py` 20/20.
  *Observation (pre-existing, not changed):* undoing a single `remove_clip` re-appends the clip at the end of
  `timeline.clips`; the compiler uses array order only as the tie-break for same-layer clips with identical
  start, so this is cosmetic except in that edge case.
- The source-browser harness now also drives effect copy (clip a) → paste (clip-1) and Clear with the
  confirm dialog accepted (fixture clip `a` carries a grain effect): `accepted: true`.
- **VME timeline edit modes (donor Overwrite / Insert / Free)**: `src/agent_rocko/ui/vme-edit-modes.js`,
  toolbar group (default Overwrite, as in the donor; `shared.editMode`). Applies to drag moves: Free =
  donor `resolveFreeStart` (next gap that fits); Insert = donor `resolveInsertStart` + `rippleInsertOnTrack`
  (later clips on the layer shift right by the clip length); Overwrite = donor `applyTrackOverwrite` built from
  AR's own `splitCommand`/`trimCommand` (keeps parts outside the covered range, drops parts shorter than
  `MIN_CLIP_SECONDS`, removes fully covered clips; a covered clip with transitions is refused with the
  existing "remove transitions before splitting" message). Always one compound → one undo step. Edit script
  `artifacts/maintenance/port19-vme-edit-modes/apply_edit_modes_ui.py`. Tests `tests/ui/vme-edit-modes.test.mjs`
  (5/5), `test_edit_mode_moves_from_the_editor_apply_and_undo`.
  Follow-up (`port19-vme-edit-modes/apply_placement_modes.py`): media placed at a time (drop on a layer,
  "At playhead") now follows the mode like donor `insertFromLibrary` — Free = next gap, Insert = leave the
  clip it lands in + ripple later clips by the group length, Overwrite = carve what the new clips cover.
  Appending ("Add to timeline") never edits existing clips. `freeStart` moved into `vme-edit-modes.js`
  (re-exported by `vme-media-placement.js`); shared `rippleCommands` / `overwriteCommands`. Nudges and trims
  keep their existing behaviour.
- **VME multi-clip selection (donor Ctrl/Shift-click)**: Ctrl-click toggles clips into the selection (the
  focused clip joins it), Shift-click selects every clip on the focused clip's layer between the two; all
  selected clips are highlighted; Delete / the Delete button removes the whole selection as one compound
  (last first, locked layers skipped). The Selection inspector still edits the focused clip. Helpers
  `toggleSelection` / `rangeSelection` / `deleteClipsCommand` in `vme-edit-modes.js`; edit script
  `port19-vme-edit-modes/apply_multi_select_ui.py`; test in `tests/ui/vme-edit-modes.test.mjs` (6/6); harness
  step (click + Ctrl-click + Delete). Group move/drag of a selection is not implemented yet.
- **Motion panel "Transform to selected / Transform to layer" (donor onClipMotionApplySelected/ApplyTrack)**:
  copies the focused clip's `transform` (not keyframes) to the other selected clips or every video/image clip
  on its layer, skipping clips that already match and clips on locked layers; one undoable compound.
  `applyTransformCommand` in `vme-motion-presets.js`; edit script `port19-vme-motion/apply_transform_to_ui.py`;
  test in `tests/ui/vme-motion-presets.test.mjs` (4/4); harness step (Center reset, then Transform to layer).
- **Latest numbers (2026-09-26):** UI `node --test tests/ui/*.test.mjs` 841/841; `test_vme_layers.py` 21/21
  + `test_served_ui.py` 45/45 (66 passed); `test_vme_application_services.py` passing; source-browser harness
  `accepted: true` (media drop runs in Free mode; the clip move runs in the default Overwrite mode), no page
  errors.

## 2. Review of Codex's batches (Claude, 2026-09-25 night)

Scope: every file changed 20:05–22:25 (live preview, browser capture/download/recipes/
snapshots/layout/plans, keyed transitions, ACE ranked, Comfy history/batch cancel, Canvas,
image validation, API contracts, ledgers). Focused suites: 209 Python passed, UI 810/810.

**Checked and sound**
- `browser_download.py`: one explicit download into an owned temp dir, size enforced by progress
  events and file polling, extra downloads cancelled, context closed if the deny policy cannot be
  restored; requests still pass AR's route policy. Good.
- `browser_capture.py`: HAR has no headers/cookies/bodies and redacted query values; trace export is
  allowlist-filtered. Low-risk note: URL *paths* are kept (as in the donor) and can occasionally
  carry tokens.
- `browser_recipes.py`: derived only from AR-exported HAR artifacts, secret-looking fields dropped,
  never auto-executed.
- Keyed transition pairs (`vme_ffmpeg_compiler.py`): premultiplied-alpha interpolation with a real
  midpoint pixel test for fade/fadeblack/fadewhite and screen blend — the earlier "do not lift the
  guard without pixel proof" condition is met (tests ran, not skipped: 34 passed).
- `vme-live-preview.js` adapter: layer mute/solo/opacity mapping matches the donor rules and Claude's
  server-side `vme_track_mix.py`; transitions pair consecutive visual clips like the donor.

**Findings (with Claude's fix)**
1. *Stale routing machine truth (test failure).* The new read-only browser actions (recipes,
   snapshots, plan compile) widened the browser specialist's read projection automatically, but
   `recursive-phase-dispositions.json` and `test_harness_routing.py` were not updated
   (`test_recursive_phase_machine_truth_matches_the_production_policy` fails), and the policy-2.37.0
   `browser.control` skill text still names only status/session.list/devices/journal. Fix: pin the
   specialist projection to exactly those four actions (the master/UI keep the wider read set), so
   the tool, the skill text and the machine truth agree without a policy bump; refresh index basis.
   **Done (Claude, 2026-09-26 00:xx):** `mediated_application_services.py` browser projection
   `allowed_actions=frozenset({"devices","journal","session.list","status"})` + a new module-level guard
   that every specialist projection allows only read-only actions of a mixed capability;
   `test_harness_routing.py` now compares the machine truth with the projection itself (and checks it is a
   subset of the browser read-only set); `ledger_tools.refresh_index_basis()` re-derived the four-donor
   index basis (policy 2.37.0, 35 projections). Routing 14/14, index+ledger 16/16.
3. *Stale pin: discovery catalogs (Codex PORT19-24/26 Canvas).* Adding `canvases.read` to
   `READ_ONLY_APPLICATION_SERVICE_CAPABILITIES` changed `application.canvases.read` (approval/effect/
   description) in the discovery v1 and v2 test catalogs, so
   `test_mediated_discovery_versions.py::test_exact_suffix_search_avoids_shared_help_and_retains_legacy_pages`
   failed. Claude verified with a per-tool diff against the pre-takeover source (`artifacts/maintenance/port19-claude-review/`:
   `dump_v1_catalog.py`, `canvases-read-definition-{pre-takeover,current}.json`) that this is the only changed definition, then re-pinned both SHAs with a comment.
   15/15.
4. *Stale evidence pin: Omni lock inventory (Codex ACE ranked).* `"generate_ranked"` was added to ACE-Step's
   `operation_modes` in `config/product/omni-engines.json` (+19 bytes) but
   `config/product/omni-comfy-lock-inventory.json` still bound the old bytes/SHA. The live engine/variant
   coverage test already passed, so only the evidence binding was refreshed (16403→16422 bytes). 15/15 with
   the engine-catalog tests.
2. *Live preview stopped on every redraw (UX bug).* The editor's `draw()` → `cleanupMedia()`
   destroyed the player and paused panel media, so selecting a clip, toggling a layer or a waveform
   finishing its load stopped playback. Fix (`port19-vme-live-preview/keep_live_preview.py`): keep
   the player while project revision + render contract + output size are unchanged and re-attach it
   in the same task. Verified in real Chromium: `check_live_preview_redraw.py` →
   `source-preview-redraw-check.json` (playback keeps advancing, video not paused, no page errors).

## 3. What Claude is doing next (in order)

1. ~~Finding 1 fix~~ done (§2).
2. ~~Full foundation suite triage~~ done: Windows host run 111 failed / 6916 passed / 26 errors (47 min).
   Against the previous full run (session scratchpad; current failing list in
   `artifacts/maintenance/port19-claude-review/full-foundation-2026-09-25-failing.txt`) only six were new: Finding 1, the two
   stale pins above (all fixed), `test_tts_lazy_gateway` concurrency and `test_workspace_experiments`
   snapshot retry (both pass alone: load-sensitive), and the `lmstudio` collection error (module missing on
   the host). Everything else was already failing before (native CLI / git publication / reasoning /
   recursive coordination / specialist review / orchestrator fabric / local request recovery etc.).
   After the fixes: mediated*/browser*/specialist*/orchestrator_fabric/canvas* = 637 passed, 11 failed, all 11
   in the previous run's failure list.
3. Further VME parity. Done this session: layers, text style, text animation, motion presets, media
   multi-select → timeline, beat tools, layer effects, effect copy/paste, Clear. Remaining donor editor gaps
   found in the re-survey (`E:/video-maker-editor/web/src/timeline.js`, `web/index.html`), in suggested order:
   a. ~~Timeline edit modes~~ done for drag moves (see §1); extending them to media placement is optional.
   b. Multi-clip selection: done, including group drag (Codex, 2026-09-26).
   c. Analysed beat maps as beat-tools source: done (Codex, 2026-09-26).
   d. CPU minterpolate: done (Codex). RIFE / AI upscaling still need model downloads and the user's decision.
   Reusable pattern: pure command builders in `src/agent_rocko/ui/vme-*.js` + node tests, a service test in
   `tests/foundation/test_vme_layers.py` applying the exact command shape (and compiling when it renders),
   one edit script under `artifacts/maintenance/port19-vme-*/`, `served_ui.py` allowlist entry, and a step
   in `artifacts/maintenance/port19-vme-media/check_media_bin_browser.py`.
4. Not Claude's lane unless the user says so: workspace preview server authority, Comfy
   wait/queue/lifecycle reconciliation, Omni archive export/retention (Codex's stated next gaps).

## 4. Claude review of Codex's 2026-09-26 batches (2026-09-26 morning)

Scope: every source/test/config file changed after Claude's previous report (VME review repairs, group
drag, `add_clip` insertion index, CPU minterpolate, analyzed beat markers + auto-edit triggers, Comfy
`wait`, Comfy `queue` / `clear_pending` and their UIs, regenerated API contracts / ledgers). Checkpoints read:
`2026-09-26-PORT19-VME-REVIEW.md`, `2026-09-26-PORT19-COMFY-WAIT.md`, `2026-09-26-PORT19-COMFY-QUEUE.md`
and the scorecard head.

**Test run before any fix:** UI `node --test tests/ui/*.test.mjs` 856/856. Python (all `test_vme_*`,
`test_comfy_*`, API contracts, Omni lock inventory, four-donor index, harness behaviour/library/routing,
mediated discovery/application services, served UI, creative transfer ledger): **1127 passed, 2 failed** —
both caused by the minterpolate batch (findings 3 and 4).

**Checked and sound**
- `add_clip` optional `index` + index-preserving inverses for `remove_clip`, `remove_track` and `remove_media`
  cascades: ascending re-insertion restores exact array order; compound undo reverses correctly.
- `vme_beat_markers.analyzed_beat_markers`: events are already trimmed to each source clip's in/out window
  by `qualify_audio_beat_attachment`; kinds are validated to beat/strong/downbeat; mapping matches the render
  path (`manual_beat_reactors`); concurrency checked before and after artifact verification.
- Beat tools with analyzed events, min strength and timing shift; split chain carries fades correctly.
- Media-duration cache keyed by artifact ID consistently (placement, montage, trims, waveform, preview).
- Minterpolate chain (`tpad` look-ahead, trim, `setpts`) and source-dimension memory budgeting.
- Comfy `wait` (deadline-bound cancellable HTTP, no durable writes, generation/revision rechecks, failure
  evidence precedence) and `clear_pending` (fenced, prior document restored on start/finish races, lost reply
  keeps uncertain intent). Queue parser is top-level only. UI queue scopes stay ≤25 explicit IDs.

**Findings and Claude's fixes** (edit scripts in `artifacts/maintenance/port19-claude-review/`)
1. *Group Overwrite copied a stale fade-out into inner pieces* (`vme-edit-modes.js`). When a long clip is
   carved by two or more selected clips, the local `remaining` copy applied each split's `patch` but not its
   `remove_fields`, so the second split cloned the original `outro` into the new inner piece (reproduced:
   inner piece 3–6 s carried the clip's fade-out). Fix: mirror `remove_fields` on the local copy. Test
   `group overwrite keeps a long clip's fade-out only on its last piece` in `tests/ui/vme-edit-modes.test.mjs`.
2. *Comfy "Check queue" failed for everything if one listed run's instance was not ready*
   (`comfy_workflow_runtime.queue_observations`). `instances.resolve()` raises `ComfyWorkflowConflict` for a
   stopped/absent instance and there was no per-run handling. Fix: such a run stays `unconfirmed` (never
   removable); other runs are still observed. Script `fix_2026-09-26_comfy_queue.py`; test
   `test_queue_check_marks_runs_on_an_unavailable_instance_unconfirmed` in `test_comfy_queue_controls.py`.
3. *`vme_temporal_buffer_bytes` raised `KeyError: 'output'`* for a project without `output`
   (`test_vme_temporal_effects.py::test_echo_retained_buffers_are_reserved_before_native_process_admission`).
   The minterpolate change read `project["output"]` before the no-frames early return. Fix: read it with
   `.get("output") or {}` (production projects always have output; this restores the previous contract).
   Script `fix_2026-09-26_review.py`.
4. *Stale evidence pin* `config/product/vme-optional-dependencies.json` → `src/agent_rocko/vme_render_runtime.py`
   (107209 → 107224 bytes; `test_vme_optional_dependencies.py`). The only change is `probes=probes,` passed to
   the temporal budget; the FFmpeg executable-identity/readiness-probe boundary it evidences is unchanged, so
   the pin was refreshed (same script). Please update such pins in the same batch as the source change.

**Pre-existing editor bugs found during the review (present in the pre-takeover source), fixed**
5. *Selection inspector "Duration / trim out" was ignored for most media clips.* It always patched `duration`,
   but placed/trimmed video and audio clips carry `out_time`, which the compiler and preview prefer; the field
   also showed a default 5 s instead of the real length. Now the draft uses `clipTiming()` and an `out_time`
   clip gets `out_time = in_time + duration`.
6. *Dead clip "Speed" control.* It was sent with every clip edit, but no renderer or preview reads a clip speed
   (the donor has no clip speed either). Removed from the Selection inspector and the guided `update_clip` form;
   the raw "clip patch" editor still preserves saved values. Script `fix_2026-09-26_clip_inspector.py`; the
   source-browser harness now checks the prepared command (`out_time` written, no `duration`/`speed`, no Speed
   field).

**Observations, not changed**
- Analyzed beat markers and analyzed beat reactors both ignore audio clip speed; consistent with the renderer
  (which has no clip speed), so nothing to fix unless clip speed is ever implemented.
- `_history_terminal` treats `execution_interrupted` as failure; this predates the port (Codex only moved the
  failure checks ahead of `completed: true`, which is correct).

**After the fixes:** UI 857/857; VME services/compiler/render runtime/beat markers/served UI 420 passed; Comfy
queue/wait/batch-cancel/runtime 72 passed; optional deps/temporal/interpolation 53 passed; Ruff clean on the
changed files; source-browser editor harness `accepted: true`, no page/inline errors.

**What still needs doing (from the scorecard and checkpoints; unchanged by this review)**
- Comfy (`tool.comfyui_execution` partial): upstream history cleanup and independent model unloading with exact
  ownership/resource lifecycle; keep AR's durable archive distinct from disposable upstream history.
- Owned workspace preview lifecycle (TQ `workspace_preview_start/status/stop`).
- Omni archive export/retention.
- RIFE / AI upscaling (model downloads — user decision).
- Remaining memory differences noted in the scorecard.
- PORT19-06 Omni library installation/managed activation and representative workflow qualification;
  PORT19-10/11/12/15 installed native verification of the editor work; then the single combined
  build → installed qualification → activation the user asked for at the end (not before the port is done).

## 5. Claude porting continuation (2026-09-26 afternoon)

### 5.1 Comfy upstream history cleanup + model unloading (donor `comfyui_execution`)

Donor: TQ `tools/comfyui_tools.py` actions `delete_history`, `clear_history`, `unload_models`/`free`.
AR adaptation (source-only; no build, activation, model load or inference):
- `comfy.workflows` `action: forget_history` (1–25 explicit AR operation IDs, same batch shape as
  `clear_pending`). Deletes only the exact upstream `/history` record of runs that are completed, failed or
  cancelled **and** `cleanup_truth == known` (outputs imported, inputs/resources released), on the same process
  generation, then confirms the record is gone. AR's durable operation document is the archive and is never
  written. Per-run reasons: `forgotten`, `not_finished`, `cleanup_pending`, `no_prompt`, `instance_unavailable`,
  `process_replaced` (the old process's history is already gone), `not_present`, `failed`. The donor's global
  `clear_history` is not exposed.
- `comfy.workflows` `action: free_memory` (`instance_id` optional when exactly one instance is ready,
  `unload_models`/`free_memory` booleans, at least one true). Upstream `POST /free`, applied by ComfyUI's prompt
  worker. Limited to an AR-dedicated instance; refused while its queue has running or pending work; generation
  rechecked before the effect.
- Both are effect actions: `comfy.workflows` is not a mixed-action capability and the specialist projection only
  lists read actions, so they stay approval-gated for the main tool and absent for the specialist. No routing
  change.
- UI: **Unload models** directly under the Comfy instance selector (visible without opening panels); Saved runs
  **Forget upstream history (N)** for the finished runs on the current page, with per-run outcomes.

**Bug fixed (pre-existing, affects the installed app):** the bundled ComfyUI (`engines/comfy/upstream/server.py`)
answers `POST /queue`, `/interrupt`, `/history` and `/free` with `web.Response(status=200)` — an empty body.
`ComfyPrivateApiClient._request` parsed every reply as JSON, so pending removal, cancelling a pending run, and the
dedicated-instance interrupt fallback all raised "Comfy returned invalid JSON" **after** the effect had happened
(reproduced: the pending entry was already deleted when the error was raised). The test fixture answered `{}`,
which hid it. Mutations now go through `_post_acknowledged` (empty or small ignored body accepted; bounded 64 KiB).
The bundled ComfyUI also has no `/api/jobs/{id}/cancel`, so a running job always takes the interrupt path; that
interrupt now sends `{"prompt_id": ...}`, which upstream honours by interrupting only if that exact prompt is
running (the dedicated-instance-only policy is unchanged).

Files: `src/agent_rocko/comfy_api.py`, `comfy_workflow_runtime.py`, `comfy_application_services.py`,
`ui/comfy-client.js`, `ui/creative-workspaces.js`, `config/product/api-examples-v1.json` (+ regenerated
`contracts/product/agent-rocko-openapi-v1.json` and manifest via `api_contracts.write_api_contract_package`),
TQ ledger record `tool.comfyui_execution` text (state stays partial / adaptation_required until installed
acceptance; counts unchanged; index basis re-derived, pins re-run).
Scripts: `artifacts/maintenance/port19-comfy-lifecycle/{apply_comfy_lifecycle.py, apply_comfy_lifecycle_ui.py,
move_unload_button.py, ledger_update.py}`.
Tests: new `tests/foundation/test_comfy_lifecycle.py` (3: upstream-exact empty replies incl. exact-prompt
interrupt; forget_history reasons/archive unchanged/idempotent; free_memory idle/dedicated/validation); fixture
`tests/foundation/test_comfy_api.py` gains `upstream_empty_replies` (default off) and records `/interrupt`,
`/history`, `/free`; `tests/ui/comfy-client.test.mjs` +2 (forget truth/reasons, free_memory acknowledgement).
Results: all `test_comfy_*` 231 passed (includes the 3 new); API contracts 8; ledger/index/routing 44; UI 859/859; Ruff clean.
Browser: `artifacts/maintenance/port19-comfy-lifecycle/check_ui.py` (real client + real services, upstream-exact
fixture) → `source-comfy-lifecycle-check.json` accepted: busy refusal shown with no upstream call, idle unload =
one `/free`, forget = one exact `/history` delete then `not_present`; screenshots 1441/900/480 + unload, no
overflow/page errors. Codex's queue and wait browser checks re-run: both still accepted.

### 5.2 Owned workspace preview (TQ `workspace_preview_start/status/stop`) — decided: intentionally rejected (§5.4)

Donor (`tools/browser_tools.py` → `remote_api/agent_runtimes.py`): a managed turn runs `npm run <script>` from the
workspace's `package.json` in a disposable mirror, pinned to loopback on a leased port, waits for HTTP readiness,
lets the browser open only that exact origin, and stops with process-tree kill + scratch cleanup. AR ships a pinned
Node interpreter **without npm** (`packaging/linux/install_javascript_runtime.py`, used jitless for self-build UI
tests) and the ledger records that arbitrary workspace processes are not inherited. A faithful port would reverse
that design. Options for the user: (a) keep it out of scope; (b) an AR-owned **static** preview server (serve a
built workspace folder read-only on an owned loopback listener via `PrivateWorkerLifecycleAuthority`, opened by
`browser.control` as an exact private origin) — no npm, no dev servers; (c) add npm and run project dev servers
(largest change, reverses the current design). Not started.

### 5.3 Omni output archive: ZIP export + storage retention (donor `server/routers/outputs.py`)

Donor: `POST /api/outputs/zip` (bundle selected output files, size cap, `testzip`, stream) and
`POST /api/outputs/prune` (background job deleting by age and/or total size, dry run, skipping pinned files and
"keep" folders). AR outputs are immutable CAS artifacts, so (source-only; no build/activation):
- New `src/agent_rocko/artifact_archive.py`, exposed through the existing `artifacts.manage` boundary
  (`POST /api/v1/artifacts/actions`; the capability is effectful for models — approval-gated, no routing change):
  - `export_bundle` {artifact_ids 1–1000 distinct, name?, max_total_bytes? (default 500 MiB, max 10 GiB)} →
    one `application/zip` artifact built in the store's temporary root from **verified** member bytes (media
    stored, text/data deflated, zip64 as needed), `agent-rocko-export.json` inside lists every member, archive
    re-read with `testzip`, temp file always removed. No lineage parents, so exporting never retains members
    (deliberate: lineage would block later deletion of the originals). Oversize → 413 `artifacts.bundle_too_large`
    before any bytes are written. Downloaded via the normal artifact content route.
  - `retention_preview` {older_than_days?, max_total_gb?, limit?} — read-only; oldest-first over library media
    (image/audio/video) **and export bundles** only; never selects referenced artifacts (projects, runs,
    canvases, curation pins — pins are `curation-pin:` references) or lineage parents; donor order: older-than
    first, then over-budget; reports kept counts, library total before/after, truncation, within-budget.
  - `retention_apply` {artifact_ids} — deletes exactly the previewed IDs through the existing exact
    `ProductArtifactStore.delete` (re-checks references/lineage atomically); per-item `deleted` / `retained`
    (referenced since the preview) / `missing` / `not_library_media`, deleted count, freed bytes.
  - `ProductArtifactStore.retention_scan()` (new, read-only, one indexed query with cancellation) supplies the
    rows and the inventory revision.
- UI (`ui/app.js` Media Library): **Export selected (N)** in the existing Batch organize panel (uses the batch
  selection) with a **Download <name>.zip** link; new **Storage cleanup** panel (older-than days, keep-under GB,
  Preview cleanup → summary/first 12 candidates/kept counts → **Delete N items** with a confirm dialog → result,
  page reload). Client: `ArtifactClient.exportBundle / retentionPreview / retentionApply` with strict response
  validation and a 10-minute timeout for archive calls.
- Ledger: feature-disposition group `omni-output-curation-subset` gains `artifact_archive.py` +
  `test_artifact_archive.py` and a reason sentence for the adaptation (stays `adapted_partial`,
  `production_enabled` false; the pinned phrase "broader output-router behavior remain unresolved" is kept because
  it is still true); four-donor index `source_authorities.creative_feature_dispositions.sha256` refreshed.
  API examples `artifact-export-bundle`, `artifact-retention-preview`, `artifact-retention-apply`; contracts
  regenerated.
- **Decision for the user:** operation-owned output references (Omni/TTS/Comfy/VME outputs) have
  `retain_until_ns=None`, so today retention only finds unreferenced media and export bundles; it cannot age out
  generated outputs like the donor prune does. Allowing that means releasing references owned by other services
  and breaking those runs' saved output links (the tombstone would remain). Not done without a decision.
- Not covered: the VME donor "storage" control group in `config/migration/ui-control-transfer-ledger.json`
  (editor cache cleanup) — separate item, unchanged.
Scripts: `artifacts/maintenance/port19-media-archive/{apply_store_helper.py, apply_service.py, apply_client.py,
apply_library_ui.py, ledger_update.py}` (+ CSS `.media-cleanup-list`).
Tests: new `tests/foundation/test_artifact_archive.py` (3: verified ZIP contents/stored-vs-deflated/provenance/
413/duplicates/missing/malformed/temp cleanup; preview never selects referenced/lineage/recent/non-media, budget
order, late reference wins at apply, non-media refused, input validation; old export bundles are cleanable while
the referenced member stays); `tests/ui/artifact-client.test.mjs` +2. Results: UI 861/861; artifact/product/
curation/served-UI/discovery/API suites 140 passed; donor dispositions/index/creative ledger/harness dispositions
36 passed; Ruff clean. **No browser check of the Media Library panels yet** — `app.js` boots the whole app with the
UI session/CSRF handshake, so this needs the installed app (or a source refresh) during final acceptance.

### 5.4 User-approved decisions (2026-09-26, "go with your recommendations")

The user approved Claude's recommendations for the four open questions:
1. **Workspace preview (TQ `workspace_preview_start/status/stop`) — intentionally rejected.** npm project dev servers,
   an extra preview listener and turn-launched workspace processes are outside AR's design (Node without npm, one
   authenticated ingress). TQ ledger records moved `partial` → `intentionally_rejected` / `intentional_decision`
   (preliminary `reject`) with the rationale; ledger/index re-derived and pins re-run
   (`artifacts/maintenance/port19-claude-review/ledger_decisions_2026-09-26.py`). Counts: partial 121→118,
   intentionally_rejected 11→14; composed + conditionally composed unchanged (179), so the orchestrator-fabric pin
   holds. `profile.browser-agent` still lists the donor tool names in its source; its record is unchanged.
2. **Retention of generated outputs — stays reference-safe.** Operation-owned output references are not released by
   cleanup; runs keep their outputs. No code change.
3. **RIFE and AI upscaling — declined.** No neural model downloads. CPU minterpolate (Codex) covers frame
   interpolation; Lanczos/HQ scaling covers resizing. No ledger record tracks these (backlog only); recorded here and
   in the scorecard.
4. **Memory differences — keep AR's permission-scoped model.** Decision text appended to `tool.memory_shared_read/
   write/summary` (no implicit global key space or automatic all-agent summary), `tool.memory_archival_search`
   (bounded FTS, no embedding model) and `profile.memory-keeper-agent` (no direct core-memory rewrites); their states
   are unchanged.
Tests after the batch: harness dispositions/index/library/routing/feature dispositions + orchestrator fabric →
107 passed, 6 failed (the same six pre-existing orchestrator-fabric failures listed in §3).

**Remaining work after this:** installed/browser acceptance of the source work (including the Media Library
Export/Storage cleanup panels, which have not been browser-checked), Omni model installation/activation
(PORT19-06), and then the single combined build → installed qualification → activation.

## 6. Reference file index (every file Claude created or changed, plus what to read)

All paths are relative to `E:/AgentRocko` unless absolute. Every path below was checked to exist on 2026-09-26.
Edit scripts are single-use records of exactly what was changed (they assert their anchors, so do not re-run them).

### 6.1 Read first
- `2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md` (this file) — §4 review of Codex's 2026-09-26 batches, §5 porting
  continuation and §5.4 user-approved decisions.
- `2026-09-06-OVERALL-READINESS-SCORECARD.md` — master scope; newest dated notes at the top.
- `2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md` — conventions, known pre-existing failures, earlier session detail.
- Codex checkpoints: `2026-09-26-PORT19-VME-REVIEW.md`, `2026-09-26-PORT19-COMFY-WAIT.md`,
  `2026-09-26-PORT19-COMFY-QUEUE.md`.

### 6.2 Source — Video Editor (VME)
- New modules: `src/agent_rocko/vme_track_mix.py`, `src/agent_rocko/ui/vme-layers.js`,
  `src/agent_rocko/ui/vme-text-style.js`, `src/agent_rocko/ui/vme-media-placement.js`,
  `src/agent_rocko/ui/vme-beat-tools.js`, `src/agent_rocko/ui/vme-motion-presets.js`,
  `src/agent_rocko/ui/vme-effect-clipboard.js`, `src/agent_rocko/ui/vme-edit-modes.js`,
  `src/agent_rocko/ui/vme-live-player.js` (generated from the donor player; Codex integrated
  `src/agent_rocko/ui/vme-live-preview.js`).
- Changed: `src/agent_rocko/ui/project-workspaces.js` (editor wiring, layer header/settings/effects, media bin,
  beat tools, text/motion panels, edit modes, multi-select, Selection inspector length/Speed fix),
  `src/agent_rocko/vme_application_services.py` (renumber/duplicate tracks, compound flattening, update_track null),
  `src/agent_rocko/vme_project_store.py` (layer validation), `src/agent_rocko/vme_ffmpeg_compiler.py` (layer mix at
  render; temporal-budget `output` fix), `src/agent_rocko/ui/vme-client.js` (command types),
  `src/agent_rocko/served_ui.py` (UI module allowlist), `src/agent_rocko/ui/app.css`.

### 6.3 Source — Comfy lifecycle (§5.1)
- `src/agent_rocko/comfy_api.py` (`_post_acknowledged`, `forget_history`, `free_memory`, empty-reply fix,
  exact-prompt interrupt), `src/agent_rocko/comfy_workflow_runtime.py` (`forget_history`, `free_memory`,
  per-run not-ready handling in `queue_observations`), `src/agent_rocko/comfy_application_services.py`
  (`forget_history` / `free_memory` actions), `src/agent_rocko/ui/comfy-client.js` (`forgetHistory`, `freeMemory`),
  `src/agent_rocko/ui/creative-workspaces.js` (Unload models, Forget upstream history).
- Upstream behaviour reference: `engines/comfy/upstream/server.py` (POST /queue, /interrupt, /history, /free reply
  with an empty 200 body).

### 6.4 Source — Media archive / storage cleanup (§5.3)
- New `src/agent_rocko/artifact_archive.py`; changed `src/agent_rocko/product_artifacts.py`
  (`retention_scan`), `src/agent_rocko/product_application_services.py` (`export_bundle`, `retention_preview`,
  `retention_apply` in `artifacts.manage`), `src/agent_rocko/ui/artifact-client.js` (`exportBundle`,
  `retentionPreview`, `retentionApply`), `src/agent_rocko/ui/app.js` (Media Library Export selected + Storage
  cleanup panels — not yet browser-checked).

### 6.5 Source — routing, browser, search, audio (earlier in the session)
- `src/agent_rocko/harness_routing.py` (policy 2.37.0 connector specialist), `src/agent_rocko/mediated_application_services.py`
  (connector projection; browser specialist projection pinned + read-only guard), `src/agent_rocko/mediated_model_tools.py`,
  `src/agent_rocko/mediated_tool_builtin.py`, `config/product/harness-library/recursive-phase-dispositions.json`,
  `src/agent_rocko/browser_control.py`, `src/agent_rocko/browser_codegen.py`, `src/agent_rocko/web_search.py`,
  `src/agent_rocko/mediated_web_requests.py`, `src/tts_audio_core/audio_editor.py`, `src/tts_audio_core/audio_io.py`,
  merged donor repairs under `engines/tts_server/server/` and `engines/omni/server/` (see 6.9 audit folders).

### 6.6 Config, contracts and ledgers changed
- `config/product/api-examples-v1.json` (+ examples comfy-workflow-forget-history, comfy-workflow-free-memory,
  artifact-export-bundle, artifact-retention-preview, artifact-retention-apply)
- `contracts/product/agent-rocko-openapi-v1.json`, `contracts/product/agent-rocko-api-manifest-v1.json`
  (regenerated with `agent_rocko.api_contracts.write_api_contract_package("contracts/product")`)
- `config/product/harness-library/full-behavior-semantic-dispositions.json` (tool.comfyui_execution text;
  workspace_preview_* rejected; memory decision text)
- `config/product/four-donor-behavior-dispositions.json` (index basis/source hashes re-derived)
- `config/product/donor-source/feature-dispositions.json` (omni-output-curation-subset: archive adaptation)
- `config/product/omni-comfy-lock-inventory.json` (omni-engines.json evidence pin refreshed)
- `config/product/vme-optional-dependencies.json` (vme_render_runtime.py evidence pin refreshed)
- Ledger helpers used: `artifacts/maintenance/port19-connectors/ledger_tools.py` (`apply`, `refresh_index_basis`),
  `artifacts/maintenance/port19-connectors/pin_counts.py`.

### 6.7 Tests added or changed
- UI (`node --test tests/ui/*.test.mjs`): `tests/ui/vme-layers.test.mjs`, `tests/ui/vme-text-style.test.mjs`,
  `tests/ui/vme-media-placement.test.mjs`, `tests/ui/vme-beat-tools.test.mjs`, `tests/ui/vme-motion-presets.test.mjs`,
  `tests/ui/vme-effect-clipboard.test.mjs`, `tests/ui/vme-edit-modes.test.mjs`, `tests/ui/comfy-client.test.mjs`,
  `tests/ui/artifact-client.test.mjs`.
- Python: `tests/foundation/test_vme_layers.py`, `tests/foundation/test_comfy_lifecycle.py` (new),
  `tests/foundation/test_artifact_archive.py` (new), `tests/foundation/test_comfy_api.py` (fixture
  `upstream_empty_replies`), `tests/foundation/test_comfy_queue_controls.py` (not-ready instance case),
  `tests/foundation/test_harness_routing.py` (browser projection truth), `tests/foundation/test_mediated_discovery_versions.py`
  (re-pinned catalogs), `tests/foundation/test_tts_audio_core_repairs.py`.

### 6.8 Browser checks and evidence (source UI, not installed acceptance)
- Editor: `artifacts/maintenance/port19-vme-media/check_media_bin_browser.py` → `source-media-bin-check.json` and
  screenshots `source-media-bin-1441.png`, `source-text-panel-1441.png`, `source-text-animation-1441.png`,
  `source-beat-tools-1441.png`, `source-layer-effects-1441.png`, `source-motion-1441.png`,
  `source-group-move-1441.png` (Codex also added `check_analyzed_beats_ui.py`, `check_interpolation_ui.py` there).
- Live preview: `artifacts/maintenance/port19-vme-live-preview/check_live_preview_redraw.py` →
  `source-preview-redraw-check.json`.
- Comfy: `artifacts/maintenance/port19-comfy-lifecycle/check_ui.py` → `source-comfy-lifecycle-check.json`,
  `source-comfy-lifecycle-{1441,900,480}.png`, `source-comfy-unload-1441.png`.
- Review evidence: `artifacts/maintenance/port19-claude-review/` — `dump_v1_catalog.py`, `dump_canvas_def.py`,
  `canvases-read-definition-{pre-takeover,current}.json`, `full-foundation-2026-09-25-failing.txt`.

### 6.9 Edit scripts (what was changed, per feature)
- VME: `artifacts/maintenance/port19-vme-layers/{apply_layer_service.py, apply_layer_ui.py, apply_layer_effects_ui.py}`,
  `port19-vme-live-preview/{make_live_player.py, keep_live_preview.py}`, `port19-vme-text/{apply_text_ui.py,
  apply_text_animation.py, persist_motion_choice.py}`, `port19-vme-media/apply_media_ui.py`,
  `port19-vme-beat-tools/apply_beat_tools_ui.py`, `port19-vme-motion/{apply_motion_ui.py, apply_transform_to_ui.py}`,
  `port19-vme-effects/apply_effect_clipboard_ui.py`, `port19-vme-edit-modes/{apply_edit_modes_ui.py,
  apply_placement_modes.py, apply_multi_select_ui.py}`.
- Review fixes: `port19-claude-review/{fix_2026-09-26_review.py, fix_2026-09-26_comfy_queue.py,
  fix_2026-09-26_clip_inspector.py, ledger_decisions_2026-09-26.py}`.
- Comfy: `port19-comfy-lifecycle/{apply_comfy_lifecycle.py, apply_comfy_lifecycle_ui.py, move_unload_button.py,
  ledger_update.py}`.
- Media archive: `port19-media-archive/{apply_store_helper.py, apply_service.py, apply_client.py,
  apply_library_ui.py, ledger_update.py}`.
- Earlier: `port19-connector-specialist/`, `port19-browser-extras/`, `port19-tts-audit/` (originals/, merged/,
  install_merged_engine.py, run_donor_tests.sh), `port19-omni-audit/` (originals/, merged/, install_omni_repairs.py).

### 6.10 Donor sources consulted
- TQ: `E:/linux/template/app/apps/TQ_Server/tools/comfyui_tools.py` (comfyui_execution),
  `E:/linux/template/app/apps/TQ_Server/tools/browser_tools.py` and
  `E:/linux/template/app/apps/TQ_Server/remote_api/agent_runtimes.py` (workspace preview — rejected).
- Omni: `E:/linux/template/app/apps/Omni_Studio/server/routers/outputs.py` (/api/outputs/zip, /api/outputs/prune).
- Linux VME: `E:/video-maker-editor/web/src/timeline.js` (layers, text/motion presets, beat auto-edit, edit modes,
  effect copy/paste), `E:/video-maker-editor/web/src/player.js` (live preview), `E:/video-maker-editor/web/index.html`.
- AR Node runtime (why preview was rejected): `packaging/linux/install_javascript_runtime.py`.


## 7. Codex follow-up review and reference additions (2026-09-26)

Read [2026-09-26-PORT19-POST-CLAUDE-REVIEW.md](2026-09-26-PORT19-POST-CLAUDE-REVIEW.md). It lists every changed source/test/ledger file and browser artifact for this review. The seven implementation repair areas, stale ledger correction, exact test results and continuation constraints are recorded there. Media panels are now checked in the full source app with real UI session/CSRF and artifact services; installed qualification remains separate. No approved feature decision was reversed.
