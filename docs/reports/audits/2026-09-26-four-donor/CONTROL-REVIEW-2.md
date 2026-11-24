# Exact control follow-up — September 26

[Current scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) · [Work blocks](WORK-BLOCKS.md)

Source comparison only. These findings narrow work and correct an earlier overstatement; they do not claim new installed qualification.

All 32 Comfy advanced descriptors now have an individual absent-field/default behavior and implementation or policy disposition in [loader evidence](loader-parameter-comparison.json). Broker reservations do not implement the private engine reserve-headroom flag. Independent precision is not the existing coupled preset. Policy recommendations remain decisions, not invented user approvals.

[Audio field comparison](audio-control-review.json) records all 27 fields of 15 donor effect-menu entries, matching defaults and wider/equal AR bounds. Additional range operations and padding are already available.

<a id="d26-c09"></a>

## D26-C09 — Comfy PNG staging backend already exists

**State:** corrected_overstatement. **Families:** OM07.

The production submit action accepts input_artifacts; LoadImage/image must reference the exact PNG CAS ID. Runtime validates/pins immutable inputs and stages them through the composed supervisor with operation ownership and cleanup. Client supports inputArtifacts, but current workspace submission does not pass it. Mask-specific staging remains absent. Earlier blanket missing-staged-input language was too broad.

**Close when:** Reuse existing staging; add manual binding and missing mask semantics, preserving validation, ownership and cleanup. Do not rebuild the PNG backend.

**Work:** [B06-05](WORK-BLOCKS.md#b06-05)

**Source references:**

- `E:/linux/template/app/apps/Omni_Studio/server/routers/comfy.py`
- `src/agent_rocko/comfy_application_services.py:556`
- `src/agent_rocko/comfy_api.py:1005`
- `src/agent_rocko/comfy_workflow_runtime.py:1990`
- `src/agent_rocko/comfy_private_supervisor.py:1004`
- `src/agent_rocko/cli.py:1465`
- `src/agent_rocko/ui/comfy-client.js:1018`
- `src/agent_rocko/ui/creative-workspaces.js:4275`

<a id="d26-c10"></a>

## D26-C10 — Whisper size lifecycle is not publicly exposed

**State:** confirmed_source_gap. **Families:** TTS01.

Donor /api/whisper lists loaded sizes and supports size-only load/unload inside workers. AR exposes model=whisper lifecycle and per-transcription whisper_size, without equivalent size-only lifecycle/status.

**Close when:** Expose exact owned size status/load/unload or record an explicit supported alternative; preserve model ownership and resource admission.

**Work:** [B04-03](WORK-BLOCKS.md#b04-03)

**Source references:**

- `E:/tts_server/server/tts_api_server.py`
- `src/agent_rocko/tts_application_services.py:1395`
- `src/agent_rocko/tts_application_services.py:2320`
- `src/agent_rocko/ui/creative-workspaces.js:1901`

<a id="d26-c11"></a>

## D26-C11 — Operation logs do not replace engine log tails

**State:** confirmed_diagnostic_gap. **Families:** TTS04.

logs.read returns bounded sanitized durable operation records. Donor gateway/setup tails and live engine output are different data. Conditional legacy loopback proxy is not evidence that production manual/tool logging exposes these streams.

**Close when:** Provide bounded owned gateway/setup/worker diagnostics or an explicit individual disposition; preserve redaction, cancellation and log rotation.

**Work:** [B04-02](WORK-BLOCKS.md#b04-02)

**Source references:**

- `E:/tts_server/server/tts_api_server.py:6166`
- `E:/tts_server/server/static/tab-log.js`
- `src/agent_rocko/log_application_services.py:104`
- `src/agent_rocko/served_ui.py:705`

<a id="d26-c12"></a>

## D26-C12 — Voice batch selection/import/delete and direct audition

**State:** confirmed_ui_gap. **Families:** TTS03.

AR has single-artifact import, inspect, rename, delete, transcription and audio import into Media. It has no donor select-all/multi-upload/multi-delete workflow or direct Play/Stop on a voice card. Metadata is available as JSON/Inspect; do not falsely call the data absent. Donor shows transcripts but has no inline transcript-edit control in this tab.

**Close when:** Add bounded batch workflow and convenient audition through existing consent/artifact authorities; no new transcript editor is implied by donor parity.

**Work:** [B04-05](WORK-BLOCKS.md#b04-05)

**Source references:**

- `E:/tts_server/server/static/tab-voices.js:22`
- `E:/tts_server/server/static/tab-voices.js:79`
- `E:/tts_server/server/static/tab-voices.js:239`
- `src/agent_rocko/ui/creative-workspaces.js:1298`
- `src/agent_rocko/tts_application_services.py:1476`

<a id="d26-c13"></a>

## D26-C13 — MOSS effective controls are hidden in untyped expert options

**State:** confirmed_ui_and_validation_gap. **Families:** OM03.

TTS effective controls: language (donor UI English; worker empty means auto), seed (UI 1234; worker absent/-1 random), max_new_frames 2048 bounded 1..7500, temperature 1.7 (UI .1..3). SFX: seconds 10 (.1..30), steps 100 (1..200), cfg_scale 4 (0..20), sigma_shift 5 (0..20), seed 0, optional negative_prompt. AR passes model_params JSON; it has no typed inner-field schema or guided controls. Worker clamps frames/duration/steps, but CFG/sigma/temperature are simply converted, bypassing donor public-route bounds.

**Close when:** Type the supported inner fields and expose guided controls with documented defaults; preserve expert JSON only for explicitly supported fields. Validate constraints before worker invocation.

**Work:** [B05-05](WORK-BLOCKS.md#b05-05)

**Source references:**

- `E:/linux/template/app/apps/Omni_Studio/server/static/tab-moss.js:150`
- `E:/linux/template/app/apps/Omni_Studio/server/routers/moss.py:35`
- `src/agent_rocko/omni_generic_generation.py:179`
- `src/agent_rocko/omni_generic_generation.py:395`
- `src/agent_rocko/ui/creative-workspaces.js:679`
- `engines/omni/server/moss_tts_loaders.py:262`

<a id="d26-c14"></a>

## D26-C14 — Queued audio effects cannot be adjusted or bypassed in place

**State:** confirmed_ui_gap. **Families:** TTS03.

All 27 fields of the 15 donor effect-menu entries have matching defaults and AR numeric builder controls, with equal or broader typed ranges. Five selection operations and padding also exist. Once queued, AR renders parameters as JSON with move/remove controls; donor edits sliders and toggles enabled state directly on each card. Broader numeric ranges are not missing fields or automatically defects.

**Close when:** Add in-place queued-effect editing and reversible bypass without changing the shared DSP authority or silently reordering the chain. Preserve plan invalidation and immutable rendering.

**Work:** [B08-04](WORK-BLOCKS.md#b08-04)

**Source references:**

- `E:/tts_server/server/static/tab-jobs.js:1154`
- `E:/tts_server/server/static/tab-jobs.js:1210`
- `src/agent_rocko/ui/finish-workspace.js:557`
- `src/agent_rocko/ui/finish-workspace.js:597`
- `src/agent_rocko/ui/media-process-client.js:62`
