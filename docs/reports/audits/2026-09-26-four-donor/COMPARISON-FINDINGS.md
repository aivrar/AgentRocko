# API and control findings

[Current scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) · [Work blocks](WORK-BLOCKS.md)

Thirty-two stable findings, including corrections and donor limitations. This index does not independently track completion; follow the linked work item for current status.

<a id="d26-c01"></a>

## D26-C01 — Speech worker precision and exact-worker lifecycle are not publicly bound

Donor spawn takes auto/fp16/bf16/fp32 and has exact-worker stop, unload, restart and logs. AR's public load/scale/unload action allows model, device, count and wait settings, but no precision or worker identity. The precision selector later in creative-workspaces.js belongs to Omni, not Speech. Model-wide unload is not exact-worker control.

**Classification:** confirmed_source_gap.
**Work:** [B04-01](WORK-BLOCKS.md#b04-01), [B04-02](WORK-BLOCKS.md#b04-02).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c02"></a>

## D26-C02 — Speech preflight and UI do not enforce twelve private-request bounds

AR pure preflight accepts speed=0, temperature=6, inter_pause_sec=61, min_silence_ms=60001 and clipping=0; donor and retained private DTO bounds reject them. Additional declaration deltas cover repetition_penalty, front_pad_sec, padding_sec, trim_db, front_protect_ms, end_protect_ms and lufs. The UI reads those public bounds, so early validation and help are incomplete. All 19 donor model-native default dictionaries match AR; this is not a wholesale missing-default issue.

**Classification:** reproduced_public_private_contract_mismatch.
**Work:** [B04-04](WORK-BLOCKS.md#b04-04).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c03"></a>

## D26-C03 — LM Studio parallel/unified-KV/physical-batch difference is real and deliberate

Both local snapshots target SDK 1.5.0. TQ injects three private wire keys by replacing the SDK load-config converter. AR exposes public SDK options, reports these three unsupported, and restricts observed LM routes to capacity 1. TTL including no idle expiry, GPU ratio/main/split/disabled GPUs, context, KV types, eval batch and experts already have bindings. Do not claim full donor load-option parity or copy the private monkey patch under the user's no-fragile-code rule.

**Classification:** explicit_compatibility_decision.
**Work:** [B02-03](WORK-BLOCKS.md#b02-03).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c04"></a>

## D26-C04 — GPU video encoding is missing separately from declined neural effects

Donor probes real hardware encoders, supports NVENC/QSV/AMF/VAAPI selection and a CPU fallback, and applies an explicit GPU index for NVENC. AR advertises libx264 CPU, auto resolves to CPU, and gpu_acceleration is explicitly deferred. Declining AI upscale/RIFE did not decline ordinary GPU encoding.

**Classification:** confirmed_source_gap.
**Work:** [B07-01](WORK-BLOCKS.md#b07-01).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c05"></a>

## D26-C05 — JSON Studio lacks donor snippet selection and structural before/after review

AR has guided exact timeline commands with preview and revision checks, plus raw canonical JSON replacement. Its canonicalProjectDifference reports changed/byte counts, not donor changed paths and before/after values. The replacement inspector has a text area and confirmation, without the donor snippet category/search/insert/replace library. These are expert authoring/review gaps, not missing raw JSON editing.

**Classification:** confirmed_manual_ui_gap.
**Work:** [B07-04](WORK-BLOCKS.md#b07-04), [B07-05](WORK-BLOCKS.md#b07-05).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c06"></a>

## D26-C06 — Timeline text-to-speech generation and resumable batch placement are missing

AR can generate Speech separately and place saved audio/caption/timing artifact IDs in the editor. It does not expose the donor workflow selecting text clips/track/all, generating their speech, replacing source text/captions by scope, and tracking resumable per-item results/retry/cancel. The project production compiler explicitly makes no provider calls. Manual artifact placement and preserved sidecars do not complete this workflow.

**Classification:** confirmed_workflow_gap.
**Work:** [B03-06](WORK-BLOCKS.md#b03-06), [B07-06](WORK-BLOCKS.md#b07-06).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c07"></a>

## D26-C07 — Omni public schemas and retained worker contracts have additional bound differences

The detailed field record distinguishes conservative text limits from wider semantic ranges. AR permits VAE shape length 1..8 while the donor DTO requires 3 and the retained decoder requires a rank-3 tensor with matching declared shape. ACE differences include LM temperature 5 vs 2, create-sample top-k 10000 vs 200, complete track count 64 vs 12, track name length 128 vs 32, vocal-language length 64 vs 16, and understand audio-codes 400000 vs 262144. Required nonempty strings are checked in AR code even where minLength is absent from its public schema. These are exact comparisons, not evidence that every wider numeric value crashes an engine.

**Classification:** source_constraint_deltas_need_reconciliation.
**Work:** [B05-03](WORK-BLOCKS.md#b05-03).
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c08"></a>

## D26-C08 — Several apparently missing beat controls are not working donor behavior

Donor audio_track and mix resolve to the first clip on the selected track, not an analyzed mixed waveform. Its analyzed beat filter does not add half-beat interpolation; smoothing/randomness are normalized fields without consumers in the beat renderer. AR explicitly discloses these limits and builds verified events from individual clips with trim/placement. Therefore full mixed-waveform analysis, randomness and smoothing should not be silently promoted to required missing donor implementations. Existing generated audio can still be imported and analyzed as an artifact.

**Classification:** verified_donor_limit_and_AR_improvement.
**Work:** Donor limitation / comparison correction; no implementation task automatically created..
**Evidence:** [control-review-findings.json](control-review-findings.json).

<a id="d26-c09"></a>

## D26-C09 — Comfy PNG staging backend already exists

The production submit action accepts input_artifacts; LoadImage/image must reference the exact PNG CAS ID. Runtime validates/pins immutable inputs and stages them through the composed supervisor with operation ownership and cleanup. Client supports inputArtifacts, but current workspace submission does not pass it. Mask-specific staging remains absent. Earlier blanket missing-staged-input language was too broad.

**Classification:** corrected_overstatement.
**Work:** [B06-05](WORK-BLOCKS.md#b06-05).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c10"></a>

## D26-C10 — Whisper size lifecycle is not publicly exposed

Donor /api/whisper lists loaded sizes and supports size-only load/unload inside workers. AR exposes model=whisper lifecycle and per-transcription whisper_size, without equivalent size-only lifecycle/status.

**Classification:** confirmed_source_gap.
**Work:** [B04-03](WORK-BLOCKS.md#b04-03).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c11"></a>

## D26-C11 — Operation logs do not replace engine log tails

logs.read returns bounded sanitized durable operation records. Donor gateway/setup tails and live engine output are different data. Conditional legacy loopback proxy is not evidence that production manual/tool logging exposes these streams.

**Classification:** confirmed_diagnostic_gap.
**Work:** [B04-02](WORK-BLOCKS.md#b04-02).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c12"></a>

## D26-C12 — Voice batch selection/import/delete and direct audition

AR has single-artifact import, inspect, rename, delete, transcription and audio import into Media. It has no donor select-all/multi-upload/multi-delete workflow or direct Play/Stop on a voice card. Metadata is available as JSON/Inspect; do not falsely call the data absent. Donor shows transcripts but has no inline transcript-edit control in this tab.

**Classification:** confirmed_ui_gap.
**Work:** [B04-05](WORK-BLOCKS.md#b04-05).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c13"></a>

## D26-C13 — MOSS effective controls are hidden in untyped expert options

TTS effective controls: language (donor UI English; worker empty means auto), seed (UI 1234; worker absent/-1 random), max_new_frames 2048 bounded 1..7500, temperature 1.7 (UI .1..3). SFX: seconds 10 (.1..30), steps 100 (1..200), cfg_scale 4 (0..20), sigma_shift 5 (0..20), seed 0, optional negative_prompt. AR passes model_params JSON; it has no typed inner-field schema or guided controls. Worker clamps frames/duration/steps, but CFG/sigma/temperature are simply converted, bypassing donor public-route bounds.

**Classification:** confirmed_ui_and_validation_gap.
**Work:** [B05-05](WORK-BLOCKS.md#b05-05).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c14"></a>

## D26-C14 — Queued audio effects cannot be adjusted or bypassed in place

All 27 fields of the 15 donor effect-menu entries have matching defaults and AR numeric builder controls, with equal or broader typed ranges. Five selection operations and padding also exist. Once queued, AR renders parameters as JSON with move/remove controls; donor edits sliders and toggles enabled state directly on each card. Broader numeric ranges are not missing fields or automatically defects.

**Classification:** confirmed_ui_gap.
**Work:** [B08-04](WORK-BLOCKS.md#b08-04).
**Evidence:** [control-followup-2.json](control-followup-2.json).

<a id="d26-c15"></a>

## D26-C15 — VoxCPM2 style cue placement

Donor prepends the style cue; AR inserts at the cursor. Preserve explicit leading-cue semantics.

**Classification:** identified_source_difference.
**Work:** [B04-04](WORK-BLOCKS.md#b04-04).
**Evidence:** [TTS-CONTROL-COMPARISON.md](TTS-CONTROL-COMPARISON.md).

<a id="d26-c16"></a>

## D26-C16 — Manual install-all workflow

Full TTS Server has sequential manual Install All; AR exposes per-component acquisition. Bulk review/installation remains missing.

**Classification:** identified_source_difference.
**Work:** [B02-05](WORK-BLOCKS.md#b02-05).
**Evidence:** [TTS-CONTROL-COMPARISON.md](TTS-CONTROL-COMPARISON.md).

<a id="d26-c17"></a>

## D26-C17 — Generic Omni output recovery

A successful worker response followed by a failed durable import/commit has no generic recovery path; ranked/MiniMax salvage does not cover every engine.

**Classification:** identified_source_difference.
**Work:** [B01-07](WORK-BLOCKS.md#b01-07).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c18"></a>

## D26-C18 — Comfy workflow placement policy

Persisted per-workflow GPU eligibility, reserve, overrides and admission are absent; process placement is a separate feature.

**Classification:** identified_source_difference.
**Work:** [B06-07](WORK-BLOCKS.md#b06-07).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c19"></a>

## D26-C19 — Speech speed semantics

MOSS accepts speed but its loader ignores it; MiniCPM rejects nondefault speed. Donor MOSS post-processing retimes the WAV.

**Classification:** identified_source_difference.
**Work:** [B05-05](WORK-BLOCKS.md#b05-05).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c20"></a>

## D26-C20 — ACE Simple Mode composition

create_sample and generate exist separately; sample then merge user overrides then generate is missing.

**Classification:** identified_source_difference.
**Work:** [B05-02](WORK-BLOCKS.md#b05-02).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c21"></a>

## D26-C21 — Spawn-time LoRA and asset lifecycle

ACE post-load attachment does not supply donor standalone spawn LoRA or custom registration/removal provenance.

**Classification:** identified_source_difference.
**Work:** [B05-04](WORK-BLOCKS.md#b05-04).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c22"></a>

## D26-C22 — Long-form audio composition

Multi-segment trim/placement/gain/crossfade composition is not the existing one-input effects or muxing operation.

**Classification:** identified_source_difference.
**Work:** [B08-06](WORK-BLOCKS.md#b08-06).
**Evidence:** [OMNI-API-COMPARISON.md](OMNI-API-COMPARISON.md).

<a id="d26-c23"></a>

## D26-C23 — Random procedural recipe chooser

Donor family/mood/energy/brightness chooser and recipe provenance have no AR public equivalent.

**Classification:** identified_source_difference.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [VME-API-COMPARISON.md](VME-API-COMPARISON.md).

<a id="d26-c24"></a>

## D26-C24 — Analysis and timed-thumbnail tools

Read-only EBU R128/true-peak measurement and a time-selected JPEG artifact are absent; waveform peaks/preview are different.

**Classification:** identified_source_difference.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [VME-API-COMPARISON.md](VME-API-COMPARISON.md).

<a id="d26-c25"></a>

## D26-C25 — Operation plan revision and review acceptance

Bounded delegation/review/repair exist. Donor explicit checklist revision, reviewer-task acceptance and related receipts/policy controls are not all exposed.

**Classification:** identified_source_difference.
**Work:** [B03-08](WORK-BLOCKS.md#b03-08).
**Evidence:** [TQ-API-COMPARISON.md](TQ-API-COMPARISON.md).

<a id="d26-c26"></a>

## D26-C26 — Guided MiniMax loading

GPU/bf16/offload/CPU estimate/reserve are API-supported but the workspace only offers raw JSON.

**Classification:** identified_source_difference.
**Work:** [B05-06](WORK-BLOCKS.md#b05-06).
**Evidence:** [OMNI-CONTROL-COMPARISON.md](OMNI-CONTROL-COMPARISON.md).

<a id="d26-c27"></a>

## D26-C27 — Optional boolean default override

Untouched schema checkbox sends overlapped_decode=false while the engine defaults true. ACE bf16 is load-owned and correctly omitted.

**Classification:** identified_source_difference.
**Work:** [B05-03](WORK-BLOCKS.md#b05-03).
**Evidence:** [OMNI-CONTROL-COMPARISON.md](OMNI-CONTROL-COMPARISON.md).

<a id="d26-c28"></a>

## D26-C28 — Native CLI user control subset

Persisted transport/model/reasoning/context/capacity do not represent all donor service-tier/session/turn/deadline/capability settings. Bypass/native-team authority must not be copied blindly.

**Classification:** identified_source_difference.
**Work:** [B03-09](WORK-BLOCKS.md#b03-09).
**Evidence:** [TQ-CONTROL-COMPARISON.md](TQ-CONTROL-COMPARISON.md).

<a id="d26-c29"></a>

## D26-C29 — Procedural audio help/default mismatch

UI key example C minor is rejected by the C/Cm/F#/Bbm grammar. Blank seed says Automatic but defaults deterministically to zero.

**Classification:** identified_source_difference.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [VME-CONTROL-COMPARISON.md](VME-CONTROL-COMPARISON.md).

<a id="d26-c30"></a>

## D26-C30 — Edge-detection effective default difference

AR blank high_threshold follows strength: at strength 1 it resolves to .30. Donor UI explicitly sets .42. Record or align intended behavior; the other 147 effect-specific effective defaults match at their default settings.

**Classification:** identified_source_difference.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [vme-effect-field-comparison.json](vme-effect-field-comparison.json).

<a id="d26-c31"></a>

## D26-C31 — Free-form motion/text and additional effect keyframe controls

AR has static transforms, 10 motion presets, four text presets and effect/background point editors. Free-form editors for all 13 transform curves, five text curves and standalone clip opacity are absent. Four additional donor UI aliases (camera_shake.amount, camera_push_in.amount, vignette.radius, scanlines.line_opacity) have no continuous effect-keyframe renderer consumer in the donor; their working beat-reactor paths are separate, so they are not mandatory new animation ports.

**Classification:** identified_control_gap.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [vme-dynamic-target-comparison.json](vme-dynamic-target-comparison.json), [DYNAMIC-FIELD-COMPARISON.md](DYNAMIC-FIELD-COMPARISON.md).

<a id="d26-c32"></a>

## D26-C32 — RGB-jitter beat default difference

34 of 35 beat target default/bound records match. rgb_jitter.strength uses AR amount1.1/max1.7 versus donor amount1.2/max2, within equal0..2 bounds. AR labels its fixed-peak/burst behavior; this is an explicit compatibility difference, not a proven failure.

**Classification:** identified_compatibility_difference.
**Work:** [B08-05](WORK-BLOCKS.md#b08-05).
**Evidence:** [vme-dynamic-target-comparison.json](vme-dynamic-target-comparison.json).
