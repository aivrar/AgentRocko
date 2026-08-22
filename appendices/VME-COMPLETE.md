# Video Maker Editor — complete surface catalog

Companion to [03-video-maker-editor.md](../03-video-maker-editor.md).

Machine authority: `E:\video-maker-editor\contracts\generated\http_routes.v1.json`
(SHA-256 `c2285b3b8e6a402b27c946b72b2b03def5117497b979b5f27059cf3c3254f485`).
Human dump: `docs/generated_http_routes.md`. **159 routes / 12 domains.**

---

## All 159 HTTP routes

Domain counts: ai 52, tts 28, system 17, project 17, audio 10, media 8,
models 6, render 6, beats 6, storage 4, tools 3, gpu 2.

### ai (52)

| Method | Path |
| --- | --- |
| POST | `/api/ai/chat` |
| POST | `/api/ai/codex/install` `/install/{job_id}/cancel` `/login` `/login/{job_id}/cancel` `/logout` `/rollback` |
| GET | `/api/ai/codex/install_status` `/status` |
| GET | `/api/ai/companions` |
| POST | `/api/ai/companions/tq_server/probe` `/compatibility/probe` |
| GET/POST | `/api/ai/credentials/session` + POST `/clear` |
| GET/POST | `/api/ai/defaults` |
| POST | `/api/ai/grok/login` `/login/{job_id}/cancel` |
| GET | `/api/ai/grok/status` |
| GET | `/api/ai/media/capabilities` `/jobs` `/jobs/{job_id}` |
| POST | `/api/ai/media/generate` `/jobs/{job_id}/cancel` |
| GET | `/api/ai/models` |
| POST | `/api/ai/orchestrator/apply` `/plan` `/jobs` `/jobs/{id}/cancel` `/tool-jobs` `/tool-jobs/{id}/cancel` |
| GET | `/api/ai/orchestrator/jobs` `/jobs/{id}` `/tool-jobs` `/tool-jobs/{id}` `/tools` `/tools/{tool_id}` |
| POST | `/api/ai/production` `/jobs/{id}/cancel` `/jobs/{id}/resume` |
| GET | `/api/ai/production/capabilities` `/jobs` `/jobs/{id}` |
| GET | `/api/ai/providers` |
| POST | `/api/ai/providers/test` `/routing/resolve` |
| GET/POST | `/api/ai/runtime/status` |
| GET | `/api/ai/skills` |
| POST | `/api/ai/skills/pack` `/structured` |

### tts (28)

`GET/POST /api/tts/defaults` `/config` `/devices` `/status` `/providers` `/schema` `/schema/{model}` `/voices` `/models` `/models/{model}/capabilities` `/models/{model}/voices`

`POST /api/tts/dryrun` `/generate` `/generate_sync` `/generate_timeline` `/generate_timeline_batch` `/install`

`GET /api/tts/jobs` `/jobs/{id}` `/jobs/{id}/diagnostics` `/jobs/{id}/result`

`POST /api/tts/jobs/{id}/cancel` `/retry`

`POST /api/tts/assets/audit` `/assets/cleanup` `/cache/audit` `/cache/cleanup`

### project (17)

`GET /api/project/catalog` `/current` `/files` `/schema`

`POST /api/project/current` `/load` `/save` `/delete` `/draft` `/import` `/patch` `/relink` `/render` `/validate` `/clips/add` `/subtitles/import` `/beat_reactors/apply`

### system (17)

`GET /` `/index.html` `/style.css` `/src/{path}` `/media/{ref}` `/exports/{filename}`

`GET /api/live` `/ready` `/capabilities` `/routes` `/openapi.json` `/system` `/diagnostics/resources`

`POST /api/log` `/drop/resolve` `/shutdown` `/startup/ui-ready`

### audio (10)

`GET /api/audio/styles` `/soundfonts` `/setup_status` `/install_status`

`POST /api/audio/generate` `/generate_random` `/install` `/install/{job_id}/cancel` `/install_soundfont` `/rollback`

### media (8)

`GET /api/exports` `/exports/reveal` `/api/media/refs`

`POST /api/media/register` `/delete` `/thumbnail` `/waveform` `/audio-analysis`

### models (6)

`GET /api/models` `/status` `/download/status`

`POST /api/models/download` `/download/{job_id}/cancel` `/rollback`

### render (6)

`POST /api/render` `/jobs` `/jobs/{id}/cancel` `/jobs/{id}/retry`

`GET /api/render/jobs` `/jobs/{id}`

### beats (6)

`POST /api/beats/analyze` `/manual` `/analyze/jobs/{job_id}/cancel` `/analyze/jobs/{value}/cancel`

`GET /api/beats/analyze/jobs` `/jobs/{job_id}`

### storage (4)

`GET /api/storage`

`POST /api/storage/cleanup/plan` `/cleanup/execute` `/webview/maintenance`

### tools (3)

`GET /api/tool/jobs`

`POST /api/tool/{tool_name}` `/api/tool/jobs/{value}/cancel`

### gpu (2)

`GET /api/gpu/list` `/stats`

Auth: `X-Bridge-Token`. Caps: 256 KiB ordinary, 2 MiB AI/TTS, 8 MiB project/render.

---

## All 46 orchestrator tools (`bridge_orchestrator_tools.TOOL_DEFINITIONS`)

Default is dry-run / preview. Mutations need confirmation.

**Project / media / render:** `project.catalog`, `project.validate`,
`project.patch.preview`, `project.clips.add.preview`, `media.refs`,
`audio.generate.plan`, `beats.manual.preview`, `beats.analyze.preview`,
`beat_reactors.apply.preview`, `render.estimate`

**TTS:** `tts.dryrun`, `tts.status`, `tts.providers`, `tts.defaults`,
`tts.models`, `tts.voices`, `tts.schema`, `tts.model.capabilities`,
`tts.model.voices`, `tts.jobs`, `tts.job.status`, `tts.generate.plan`,
`tts.timeline.generate.plan`, `tts.assets.audit`, `tts.devices`,
`tts.gpu.place`, `tts.model.manage`

**Omni:** `omni.status`, `omni.capabilities`, `omni.workflows`,
`omni.outputs`, `omni.outputs.import.plan`, `omni.jobs`,
`omni.comfy.instances`, `omni.ace_step.status`, `omni.audio_lab.status`,
`omni.workflow.run.plan`, `omni.ace_step.generate.plan`,
`omni.audio_lab.generate.plan`, `omni.devices`, `omni.gpu.place`,
`omni.model.manage` (confirm), `omni.generate` (confirm),
`omni.job.cancel` (confirm)

**Suite:** `creator_suite.companions`, `tq_server.probe`

Every tool has a handler in `TOOL_HANDLERS` (same keys).

---

## Audiogen recipes (51)

**NumPy music (18):** acid, ambient_evolving, chiptune, cinematic_ambient,
dark_trailer, deep_house, dnb, dreamy_pad, drone, dubstep, industrial,
lo_fi_house, synthwave, techno, tense_pulse, thumpr_symbolic, trap
(+ check `recipes/numpy/__init__` for the 18th if a file was added —
listed files in tree: acid, ambient_evolving, chiptune, cinematic_ambient,
dark_trailer, deep_house, dnb, dreamy_pad, drone, dubstep, industrial,
lo_fi_house, synthwave, techno, tense_pulse, thumpr_symbolic, trap =
17 numpy music; plus SFX and MIDI to 51).

**MIDI (15):** acoustic_folk, blues_walking, bossa_nova, celtic_folk,
cinematic_orchestral, classical_solo_piano, flamenco, gospel_uplifting,
jazz_lounge, lofi_chillhop, reggae, samba, solo_piano_sad,
solo_piano_upbeat, trailer_epic.

**SFX (7):** ambient_rain, ambient_wind, drone_sub, impact, riser,
vinyl_crackle, whoosh.

Docs say 36 NumPy + 15 FluidSynth = 51 (44 music + 7 SFX). Extra numpy
styles live in the package registry; `docs/audiogen.md` is the freshness
gate. Do not hand-count against that gate — run it.

---

## Project schema (`vme.project` v1)

Required top-level: `schema="vme.project"`, `version=1`, `output`, `timeline`.

Optional: `name`, `updated_at`, `revision` (monotonic on named save),
`tts`, `ai`.

**output (required):** `width` 16–8192, `height` 16–8192, `fps` 1–240,
`filename`. Optional: `fit_mode=auto|letterbox|fill`,
`acceleration=auto|cpu|gpu`, `gpu_index=auto|int`, `threads`,
`scale_quality=auto|fast|hq|ai`, `fps_interpolation=auto|off|minterpolate|rife`,
`auto_download_models` const false, `upscale_model`, `rife_model`.

**timeline (required):** `clips[]`. Optional: `tracks[]`, `background`,
`beat_sources` ≤16, `beat_reactors` ≤64, `transitions[]` (compat),
`transition_pairs[]` (authoritative junctions), `render_contract` const
`vme.render-contract/2`, `intro`.

Machine `$defs` authority:
`E:\video-maker-editor\docs\project.schema.json` (generated copy:
`contracts/generated/project.schema.v1.json`). Transcribed below so a
merge agent does not have to reopen the JSON for clip/track.

### `$defs.clip` (required: `type`)

`additionalProperties: true` — extra keys survive load.

| Field | Constraint |
| --- | --- |
| `id` | string; preserved when supplied |
| `type` | `video` \| `image` \| `audio` \| `text` |
| `media_type` | same enum; alias; `type` is canonical |
| `path` / `source_path` / `file` / `ref` / `filename` / `thumb` | string |
| `src_duration` | number ≥0 |
| `duration` | number ≥0; text/image convenience when `end`/`out_time` omitted |
| `has_audio` | boolean |
| `media_metadata` | `$ref` media_metadata; ignored if size/mtime stale |
| `text` | string ≤4000 |
| `source` | string ≤64 (e.g. `tts`, `tts_srt`) |
| `generated` | boolean |
| `source_clip_id` | string ≤96; source text clip for TTS replacement |
| `sidecars` | object, no extra keys: `audio`/`srt`/`timing` each string ≤500 |
| `subtitle_index` | integer ≥0 |
| `text_style` | `$ref` text_style |
| `start` | number ≥0; source trim-in |
| `in_time` | number ≥0; preferred trim-in alias |
| `end` | number >0 or null; source trim-out |
| `out_time` | number >0 or null; preferred trim-out alias |
| `start_at` | number ≥0; absolute timeline start |
| `timeline_start` | number ≥0; preferred timeline-start alias |
| `gap_before` | number ≥0 |
| `track` | integer 0–200 |
| `volume` | number 0–4 |
| `muted` | boolean |
| `volume_keyframes` / `volumeKeyframes` | array ≤64 of `$defs.volume_keyframe` |
| `transform` | `$ref` transform; video/image only; text uses `text.*` keyframes; audio ignores |
| `keyframes` | array ≤64 of `$defs.keyframe_group` |
| `effects` | array ≤16 of `$defs.effect`; clip-local stack |
| `track_effects` | array ≤16; derived from `timeline.tracks[].effects` |
| `beat_reactors` | array ≤8 of `$defs.beat_reactor` |
| `track_volume` | number 0–4 |
| `track_muted` | boolean |
| `normalize_audio` | boolean |
| `normalize_target` | number −24–−8 |
| `audio_quality` | `neutral` \| `voice` \| `music` |
| `track_opacity` | number 0–1 |
| `opacity` | number 0–1; alias for `track_opacity` |
| `blend_mode` | `normal` \| `multiply` \| `screen` \| `overlay` \| `darken` \| `lighten` |
| `track_locked` | boolean |
| `intro` / `outro` | `$ref` endpoint |

Video/image/audio need `path`, `source_path`, `file`, or a live UI `ref`.
Text clips are normalized onto track 0. Track 0 is the text layer when
any text clip exists. Audio clips must sit on audio tracks; video clips
cannot sit on audio tracks.

### `$defs.track` (required: `track`)

| Field | Constraint |
| --- | --- |
| `track` | integer 0–200 |
| `type` | `video` \| `audio` \| `text` |
| `name` | string ≤48 |
| `volume` | number 0–4 |
| `muted` / `solo` / `normalize` / `locked` / `collapsed` | boolean |
| `normalize_target` | number −24–−8 |
| `quality` | `neutral` \| `voice` \| `music` |
| `opacity` | number 0–1 |
| `blend_mode` | same six blend enums as clip |
| `effects` | array ≤16 of `$defs.effect`; applied to every visual clip on the track before compositing |
| `beat_reactors` | array ≤8 of `$defs.beat_reactor` |

API callers set layer fields on `timeline.tracks[]`. The backend copies
`volume`/`muted`/`normalize`/`quality`/`opacity`/`blend_mode`/`effects`/
`locked` onto matching clips as `track_*` derived fields during
normalization. Pass `ensure_tracks: false` on clip-add for strict
manual track control.

### Adjacent `$defs` still in the JSON (not re-transcribed)

`background`, `beat_source` (`mode=manual_bpm|audio_clip|audio_track|generated|mix`),
`beat_reactor` (`scope=project|track|clip|background`,
`mix_mode=stack|override_track`), `transition` /
`transition_pair` (schema `vme.transition-pair/1`; required
`schema, from_clip_id, to_clip_id, type, duration`; endpoints must be
touching adjacent visual clips on the same track), `transform`,
`effect`, `keyframe_group`, `volume_keyframe`, `endpoint`,
`text_style`, `media_metadata`.

CAS: named save uses `revision` / `expected_revision` / `change_token`.

## Tests / quality

**pytest (`tests/`):** `test_audio_loudness_analysis.py`,
`test_bridge_core_media_refs.py`, `test_render_result_references.py`.

**Catalog runner:** `python -B tools/quality_runner.py --suite change|release`.
Catalog: `contracts/test_catalog.v1.json`. Most gates are `tools/*_smoke.py`
and `tools/remediation_phase*_*.py` (phases 0–15), plus AI/TTS/orchestrator/
effects/keyframes/beats/audiogen/timeline smokes.

**Skills:** `docs/ai_skills/` —
`video_director`, `timeline_json_builder`, `effects_designer`,
`tts_script_writer`, `music_video_planner`, `omni_media_generator`,
`local_endpoint_operator`, `gpu_model_operator`, `critic_validator`.

**Discovery name:** `video_maker_editor`. Product version 1.2.0.
Published discovery version still `1.0.0`.
