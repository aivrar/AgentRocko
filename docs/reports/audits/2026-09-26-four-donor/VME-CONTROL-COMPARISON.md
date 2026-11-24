# Video Maker Editor — control comparison

The678 static HTML controls retain attributes, options, defaults, identifiers and modal ancestry in `vme-html-control-details.json`. The13 clip-transform numeric bounds/defaults compare equal mechanically; other named workflows and retained renderer constraints are reconciled below.

**D26-C29:** procedural audio guidance disagrees with its contract: `C minor` is rejected (use `Cm`), and a blank seed currently means deterministic0 despite an Automatic hint. This is recorded under B08-05.

**Superseded gaps:** current source has group dragging, analyzed beat-map use and chromatic angle/offset animation. Do not reopen them from older handoffs. Installed delivery and exceptional effect combinations remain separate.

<a id="editor-core"></a>

## editor-core

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Media import/multi-select/at-playhead/drag/drop/remove/sort | web/index.html topbar/media and web/src/timeline.js | ui/project-workspaces.js; vme-media-placement.js; vme_application_services.py media_upload — Managed resumable chunk upload exists; the old inline5MiB-only limitation is stale. Multi-select/add-at-playhead/drag are source-bound. Donor media sort/custom ordering have no guided equivalent in project-workspaces.js. Unregister-vs-delete is deliberately governed by managed ownership; missing useful sorting remains B08-05. | B08-05 |
| Timeline selection/group drag/delete/duplicate/clear; overwrite/insert/free; undo/redo | web/src/timeline.js; index timeline toolbar | vme-timeline-edits.js,vme-edit-modes.js,vme-layers.js; project-workspaces.js — Source includes group drag, multi-delete, default overwrite and atomic command history. Donor older missing group-drag report is superseded. Layer200 duplicate repair is source-only until delivered. | B10-01 |
| Transport/scrubber/timeline zoom/live preview | index.html:146,167; live player controls | vme-live-player.js,vme-live-preview.js; project-workspaces.js — Shared preview/player and timeline controls present. Source comparison does not certify GPU render or arbitrary codec/variable-frame-rate seeking; current runtime qualification stays separate. | B10-04 |
| Clip transform fit/x/y/scale/rotation/scaleXY/opacity/anchor/crop | index.html:636-698;13 numeric fields | project-workspaces.js:991-1014; vme-transform-control-comparison.json — All13 numeric bounds/defaults exactly match; fit choices match. AR adds opposing-crop sum<.98 validation, preserving a visible frame instead of invalid geometry. |  |
| Motion presets/direction/duration/ease/apply to selection or layer | index.html:705-735 | vme-motion-presets.js — Ten motion presets and six directions retained; duration capped by clip, easing choices exact. Copy transform targets selected clips/layer through one command, preserving undo. |  |
| Text/font/size/color/alignment/box/opacity/outline/shadow | index.html textPicker; donor text style defaults | vme-text-style.js; vme_subtitles.py — Guided text style present, default DejaVu Sans72px/#fff/box true/.35/outline false/2px/shadow false. Font names require installed qualified font binding; do not claim every system font exists. | B09-01 |
| Text animation presets/direction/duration/ease | textMotionPreset pop_in/lyric_bounce/fade_drift/card_push; duration.12..10 default.6 | vme-text-style.js textPresetKeyframes — Four presets/directions/eases source-bound, constrained to clip length. Rendering remains through the existing text/transform compiler. |  |
| Clip/layer effects, enabled state, order/copy-paste;41 named effects | index clipPickerEffect/trackPickerEffect, presets/stack controls | project-workspaces.js inspectors; vme-effect-clipboard.js; vme_ffmpeg_compiler.py — All 41 effect types have source inspectors; 148 effect-specific fields across the 38 parameterized types were compared individually. Bounds/options are retained, including discrete 0/1 selectors. Optional blanks follow renderer strength rather than freezing donor UI defaults; at default strength 147 effective defaults match and edge_detect.high_threshold is .30 versus .42 (D26-C30). Layer inspector/copy-paste exist. See vme-effect-field-comparison.json. | B08-05 |
| Effect/transform/text keyframes and easing | clipEffectKeyframe* and donor property descriptors | project-workspaces.js:EFFECT_ANIMATION_TYPES; vme_ffmpeg_compiler.py:_ANIMATED_EFFECT_PROPERTIES — Current source includes chromatic angle/offset animation: old source520 absence is stale. Supported curves have effect identity/point/time bounds; unsupported combinations must remain explicit. Split-interpolation repair is source-only until delivery. | B08-05, B10-01 |
| Audio mute/gain/volume automation/track normalization/mix | clipPickerMute/Vol/Automation/Keyframes;trackPickerVol/Normalize/Target/Quality | Project clip/layer inspectors; compiler audio composition — Renderer trim/delay/gain/mute, volume keyframes, fades/acrossfade and mixing are present. Guided layer Normalize, target loudness -24..-8 LUFS step1 (donor -14/-16/-18/-23 choices), and neutral/voice/music quality are present. Guided volume automation and donor fade_in/fade_out/duck_mid/custom preset controls are absent; expert project JSON is not the same affordance. Remaining work B08-05. | B08-05 |
| Layer names/type/order/mute/opacity/blend | trackPickerName/Mute/Opacity/Blend normal,multiply,screen,overlay,darken,lighten | vme-layers.js; project-workspaces.js layer inspector — Layer controls source-bound, with renderer-supported blend choices; layer identity/revisions replace index-only mutation. |  |
| Background color/opacity/pattern/pattern opacity/animation/speed/grain/keyframe presets | index.html:1657-1729 | project-workspaces.js:createBackgroundInspector; vme_background.py — Source contains guided background controls and pulses; donor brightness/saturation pulse labels must not be misrepresented as literal alpha changes. Pattern/animation limits follow typed compiler. | B08-05 |
| Transitions/default duration, endpoint fades | index.html:329-333,581; donor transitions catalog | project-workspaces.js:2124-2135; fade inspector:947-964 — 22 typed transition choices and cut/fade/fadeblack/fadewhite endpoints; .04..5second bound capped by clip. Preflight rejects unsupported/malformed render combinations. |  |
| Manual/analyzed beats, frequency focus, scope, filter/division, attack/release/intensity | beatPanel*,clipBeat*,trackBeat*; raw attributes in HTML detail file | vme_beat_analysis.py; vme-beat-tools.js; project-workspaces.js; compiler manual_beat_reactors contract — Verified analyzed maps now feed edit tools and reactors, not just BPM grids. AR combines receipts for every concrete selected-track clip (max16 attachments); does not analyze a mixed waveform. Manual half-beat and analyzed strong-filter distinctions explicit. Donor smoothing/randomness/first-clip pseudo-mix quirks are not required working parity. | B08-05 |
| Suggest cuts/snap starts/split on beats/montage | beatAutoTrack/Limit(1..500,default16)/ClipLength(.1..30,default.75) | vme-beat-tools.js and exact beat markers — Source-bound with one atomic edit per command. Real analyzed map identity/time placement must be retained; no silent BPM fallback for an invalid map. |  |
| Resolution/custom size/fit/FPS/quality/interpolation/output name/threads | outResolution/customW/H/Fit/Fps/ScaleQuality/FpsInterpolation/Filename/Threads | Guided set_output command; vme_ffmpeg_compiler.py output_modes — Managed output settings retained; HQ/lanczos scaling and CPU minterpolate accepted alternatives. RIFE/AI-upscale/download options explicitly declined by user, not unfinished mandatory items. |  |
| Acceleration/GPU selection | outAccel auto/gpu/cpu; outGpu | Compiler qualified acceleration CPU; auto_effective=cpu — D26-C04: GPU telemetry is not hardware video encoding. This remains a required explicit hardware-encoder port/qualification task separate from declined neural models. | B07-01 |

<a id="project-json"></a>

## project-json

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Named projects/open/save-as/delete; old project/media relink; draft recovery | projects/saveAs/projectJson modals; bridge project/draft/relink APIs | vme_project_store.py; project-workspaces.js — Canonical validated project revision and expert JSON replacement exist. Legacy donor import/relink/draft semantics and unreadable-project removal remain explicit tasks; committed history does not equal unsaved-draft recovery. | B07-02, B07-03, B01-06 |
| Snippet list/search/create/update/import/export/delete/insert/replace; structural diff | projectJsonModal67 static controls and snippet handlers | Expert project JSON and command preview — Snippet workflow and structural before/after comparison are absent; byte/length summary is not structural diff. Do not close this via raw JSON editing. | B07-04, B07-05 |

<a id="production-tracks"></a>

## production-tracks

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Production brief/tracks/assets/preview/create/resume | productionTracksPicker4 controls; helper donor AI production modules | project-workspaces.js Production entry; vme_production.py — AR has a reachable entry and deterministic existing-media project creation (provider_calls=false/loads_models=false). Donor unreachable helper is not proof of UI parity. Provider-driven resumable end-to-end creation remains B03-06. | B03-06 |

<a id="music-audio"></a>

## music-audio

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Recipe/key/tempo/duration/seed | audioGenStyle/Key/Tempo40..220/Duration1..600 default30/Seedblank | vme-creator-workspaces.js:350-410; vme_audio_generation.py:200-250 — Recipe selection retained, AR tempo20..320 and duration fractional permitted. D26-C29: UI help says C minor but backend accepts C/Cm/F#/Bbm; blank seed says Automatic but backend deterministically defaults0. Align labels or explicit random seed intent; do not change replay identity silently. | B08-05 |
| Random family/mood/energy/brightness | audioGenFamily and three0..1/.05 sliders default.5 | Explicit recipes only; random chooser absent — D26-C23 missing chooser/provenance already tracked; no need to re-port procedural renderers. | B08-05 |
| Mix profile/bass/lead/punch and media/timeline handoff | audioGenFinishProfile,bass.62/lead.44/punch.56,dropOnTL | vme-creator-workspaces.js adds pad-space/master gain; managed media placement — Finish controls source-bound; current installed placement layout overlap remains B08-02. Saved render sound changes from Claude fixes need source delivery note. | B08-02, B10-01 |

<a id="tts"></a>

## tts

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Global/project overrides/provider/model/voice/format/subtitles/chunk words/online/fallback/assetdir/model params | ttsSettingsModal42 controls,ttsGenPicker11 controls | Shared Speech workspace and manual audio/SRT placement — Shared standalone speech is present; per-project override/provenance and contextual selected/all/track text-clip synthesis, replace-text/import-SRT and revision-conflict behavior remain missing. Host assetdir is replaced with managed references, not copied directly. | B07-06 |
| Generate speech/Whisper transcribe+translate/import captions | ttsGenText/Model/Voice/Format/Srt; transcription API | tts.manage/synthesize/transcribe and vme.transcription operation UI — Shared speech plus bounded transcription and explicit target layer/time placement available. This does not close timeline batch synthesis. Whisper loaded-size lifecycle tracked independently. | B04-03, B07-06 |

<a id="ai-tools"></a>

## ai-tools

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Provider/model/key/baseURL/reasoning/session/system/prompt/tools/cancel/queue settings | aiSettingsModal156 controls; ai_panel.js and provider modules | AR providers/credentials/capsules/tools/operations — Duplicate standalone donor CLI/proxy/session stores intentionally replaced. Useful per-provider options must remain explicit; hosted image/video facade and production resumption not supplied by text chat. | B03-09, B07-08, B03-06 |

<a id="about-gpu"></a>

## about-gpu

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| About/runtime/device inventory/encoder visibility | gpuModal; bridge GPU/status routes | Shared Models capacity/runtime and portable host diagnostics — Device reporting adapted; available hardware must not imply a supported GPU encoder or a loaded creative engine. | B07-01, B09-01 |

<a id="optional-assets"></a>

## optional-assets

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Install/default/manual SoundFont and optional render models | audioGenInstallModal; audiogen/setup/soundfont.py; modelManualSource | Qualified FluidSynth/default General MIDI component and shared Model Hub — Default pack exists; optional/paid/manual SoundFont catalog is separate acquisition/compatibility work. Neural upscale/RIFE declined; no downloads during audit. | B02-05, B09-01 |

<a id="storage"></a>

## storage

| Controls | Donor evidence | AR / disposition | Work |
|---|---|---|---|
| Category/usage/quota/preview/execute/cache/WebView reset | storageModal;bridge_storage.py; native maintenance endpoint | Shared media retention and reference authority — Cache/quota/orphan/native WebView maintenance is not all covered by CAS media cleanup. Protect project/render/canvas/pin lineage and owned active leases. | B07-07, B01-05 |
