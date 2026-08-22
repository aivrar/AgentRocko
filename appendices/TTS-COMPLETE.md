# TTS Server — complete surface catalog

Companion to [02-tts_server.md](../02-tts_server.md). This file is the
field-level contract dump. Field authority remains
`E:\tts_server\API_REFERENCE.md` and the typed models in
`server/tts_api_server.py`.

---

## Worker inference adapters (`tts_worker.py`)

`load_model()` then `_infer_dispatch()` → one of:

| Function | Engine |
| --- | --- |
| `_infer_xtts` | XTTS v2 |
| `_infer_fish` | Fish / OpenAudio |
| `_infer_kokoro` | Kokoro |
| `_infer_bark` | Bark (Coqui) |
| `_infer_chatterbox` | Chatterbox |
| `_infer_f5` | F5-TTS |
| `_infer_dia` | Dia 1.6B |
| `_infer_qwen` | Qwen2.5-Omni-7B speech |
| `_infer_vibevoice` | VibeVoice |
| `_infer_higgs` | Higgs Audio 3B |
| `_infer_speecht5` | SpeechT5 |
| `_infer_parler` | Parler-TTS |
| `_infer_outetts` | OuteTTS |
| `_infer_vits` | VITS |
| `_infer_edge` | Edge cloud |
| `_infer_csm` | Sesame CSM-1B |
| `_infer_orpheus` | Orpheus 3B |
| `_infer_voxcpm2` | VoxCPM2 |
| `_infer_voxtral` | Voxtral 4B (vLLM-Omni) |

Whisper uses `/transcribe` on the same worker binary with `model=whisper`.

Internal worker HTTP: `/health`, `/infer`, `/load`, `/unload`, `/transcribe`.

---

## CLI verbs (`tts.py` / `tts.cmd`)

Discovery: `--url/--token` → `TTS_API_URL`/`TTS_API_TOKEN` → registry →
`output/run/api_token` → `http://127.0.0.1:9300`.

`--json` anywhere. Exit: 0 ok, 1 HTTP, 2 unreachable, 3 wait-ready timeout,
4 install/job wait timeout, 5 job failed, 130 interrupt.

| Verb | Function |
| --- | --- |
| `health` | `GET /health` |
| `wait-ready` | `/api/ready` |
| `config` / `about` / `version` / `openapi` | snapshots |
| `models` / `devices` / `status` | catalog |
| `install` / `remove` | setup |
| `token` / `hf-token get|set` | auth |
| `peers` | local or `/api/peers` |
| `workers list|spawn|kill|scale` | workers |
| `model load|unload` | scale helpers |
| `voices list|upload|delete|transcribe|play|info|rename` | voices |
| `whisper info|load|unload` | ASR |
| `tts` | sync/async generate |
| `dryrun` / `preview` | plan without GPU |
| `batch` | JSON batch spec |
| `schema` / `capabilities` | per-model schema |
| `diagnose` / `disk` / `env` | self-check |
| `jobs list|get|output|cancel|recover|delete|wait|stream|manifest|zip|chunks|edit-chunk|chunk-audio|rerun-chunk` | jobs |
| `projects list|get|delete|zip` | projects |
| `logs follow|tail` | logs |
| `audio effects|render|edits|edit-get|edit-delete|peaks` | editor |
| `maintenance gc-jobs|clear-cache|kill-stale|restart-workers|cleanup-temp` | ops |
| `open` | open URL/file |

---

## HTTP complete map (from `API_REFERENCE.md`)

Auth on `/api/*` except `OPTIONS`. Public: `GET /health`, static UI.

### Health / discovery

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/health` | no auth; `{status, message, loaded_models, worker_count}` |
| GET | `/api/live` | `{ok, status, app}` |
| GET | `/api/ready` | `?model=&timeout=0-600`; 503 `{status:timeout, ready:false}` |
| GET | `/api/peers` | tokens stripped |
| GET | `/api/models` | catalog |
| GET | `/api/models/status` | per-model workers |
| GET | `/api/devices` | GPU/CPU |
| GET | `/api/version` | `{app, version, api_version, python, platform, git_commit}` |
| GET | `/api/about` | full snapshot |
| GET | `/api/diagnostics` | binaries, GPU, HF, installs |
| GET | `/api/disk` | sizes |
| GET | `/api/env` | HF_HOME, TORCH_HOME, CUDA_VISIBLE_DEVICES… |
| GET | `/api/capabilities` | peer contract + policy |

### Workers

| Method | Path | Body / query |
| --- | --- | --- |
| GET | `/api/workers` | list |
| POST | `/api/workers/spawn` | `{model, device?, precision? fp32\|fp16\|bf16}` |
| DELETE | `/api/workers/{id}` | unload → SIGTERM → SIGKILL |
| POST | `/api/workers/{id}/unload` | drop VRAM, keep process |
| POST | `/api/workers/{id}/restart` | |
| GET | `/api/workers/{id}/logs` | `?lines=1-5000` default 200 |
| POST | `/api/models/{model}/scale` | `{count:0-16, device?}` |
| POST | `/api/models/{model}/load` | `?device=` |
| POST | `/api/models/{model}/unload` | kill all for model |

### Whisper / transcribe

| Method | Path | Body |
| --- | --- | --- |
| GET | `/api/whisper` | sizes, loaded |
| POST | `/api/whisper/{size}/load` | tiny\|base\|small\|medium\|large |
| POST | `/api/whisper/{size}/unload` | |
| POST | `/api/transcribe` | `{source:{kind:final\|chunk\|edit\|path, job_id, …}, size, word_timestamps, language, task}` |
| POST | `/api/transcribe/upload` | multipart file ≤50MB |
| POST | `/api/voices/{filename}/transcribe` | caches `.txt` |

### Jobs

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/api/jobs` | `model,status,since,until,limit=1-500,offset` |
| GET | `/api/jobs/{id}` | full manifest |
| GET | `/api/jobs/{id}/manifest` | + dir listing |
| GET | `/api/jobs/{id}/output` | audio bytes |
| GET | `/api/jobs/{id}/output/info` | metadata + `artifact.ref = tts://jobs/{id}/output` |
| GET | `/api/jobs/{id}/verification` | Whisper verify |
| GET | `/api/jobs/{id}/chunks/{i}/audio` | chunk WAV |
| PUT | `/api/jobs/{id}/chunks/{i}` | `{text}` reset this+later |
| POST | `/api/jobs/{id}/chunks/{i}/rerun` | |
| POST | `/api/jobs/{id}/recover` | |
| GET | `/api/jobs/{id}/zip` | |
| GET | `/api/jobs/{id}/stream` | SSE `?max_seconds=60-86400` |
| POST | `/api/jobs/{id}/srt` | `{words_per_line:1-20, size}` |
| GET | `/api/jobs/{id}/srt` | |
| GET | `/api/jobs/{id}/srt/timing` | `{words, text, language}` |
| POST | `/api/jobs/delete` | `{job_ids}` refuse running |

### TTS pipeline (`PipelineTTSRequest`)

Used by `POST /api/tts/{model}`, `/submit` (202), `/upload` (multipart), `/dryrun`.

**Core:** `text` (1…`TTS_SERVER_MAX_TEXT_CHARS`), `voice`, `reference_audio` (path/name/base64≤50MB), `reference_audio_name`, `reference_text`, `language=en`, `mode=cloned`, `device`, `output_format=wav|mp3|ogg|flac|m4a`, `save_path`.

**Delivery:** `deliver_to` XOR `save_path`; `generate_srt`, `srt_words_per_line=3`, `srt_size=base`.

**Knobs:** `speed, temperature, repetition_penalty, top_p, top_k, cfg_scale, exaggeration, cfg_weight, cfg_alpha, waveform_temperature, seed, nfe_step, pitch, volume, speaker_idx, voice_description`.

**Post:** `de_reverb, de_ess, skip_post_process, auto_retry=0-10`.

**Verify:** `verify_whisper, whisper_model, tolerance=80`.

**Profile overrides:** `inter_pause_sec, front_pad_sec, padding_sec, trim_db, min_silence_ms, front_protect_ms, end_protect_ms, clipping, lufs`.

Also: `GET /api/tts/{model}/voices`, `/capabilities`; `GET /api/schema/tts`, `/api/schema/tts/{model}`; `POST /api/tts/{model}/cancel` `{job_id?}`.

### Audio editor

Source kinds: `final|chunk|edit|path` (path must be under VOICE/OUTPUT/PROJECTS).

| Method | Path |
| --- | --- |
| GET | `/api/audio/effects` |
| POST | `/api/audio/peaks` `{source, buckets=1024}` |
| POST | `/api/audio/render` `{source, edits[], output_name XOR output_path, output_format, overwrite}` |
| GET | `/api/audio/edits/{job_id}` |
| GET/DELETE | `/api/audio/edits/{job_id}/{filename}` |

### Projects / voices / setup / config / logs / maintenance / UI

| Method | Path |
| --- | --- |
| GET | `/api/projects` |
| GET/DELETE | `/api/projects/{name}` |
| GET | `/api/projects/{name}/zip` |
| GET | `/api/voices` |
| POST | `/api/voices/upload` |
| GET | `/api/voices/{filename}/audio` |
| GET | `/api/voices/{filename}/info` |
| POST | `/api/voices/{filename}/rename` `{new_name}` |
| DELETE | `/api/voices/{filename}` |
| POST | `/api/voices/delete` `{filenames}` |
| GET | `/api/setup/status` |
| GET/POST | `/api/setup/hf-token` |
| POST | `/api/setup/install/{model\|all}` |
| POST | `/api/setup/cancel/{model\|all}` |
| DELETE | `/api/setup/{model}` |
| GET | `/api/config` |
| GET | `/api/logs/stream` SSE |
| GET | `/api/logs/tail` `?file=&lines=` |
| POST | `/api/maintenance/gc-jobs` `{older_than_hours:1-8760 default 72}` |
| POST | `/api/maintenance/clear-cache` `{kinds:[tmp\|pip\|hub\|datasets\|torch\|xdg\|modules\|logs\|all]}` — never weights/venv |
| POST | `/api/maintenance/kill-stale-workers` |
| POST | `/api/maintenance/restart-workers` `?model=` |
| POST | `/api/maintenance/cleanup-temp` `?min_age_minutes=30` |
| POST | `/api/shutdown` |
| GET | `/` and `/static/*` |

Errors: `{detail}`. Sync complete includes `delivered_to` when `deliver_to` set.

Limits: `TTS_SERVER_MAX_TEXT_CHARS=100000`, `MAX_CHUNKS=500`, `MAX_INLINE_AUDIO_BYTES=25MB`.

---

## Tests in-tree

`server/test_text_utils.py`, `server/test_sidecar_paths.py`,
`server/test_bridge_shutdown.py`.

Skill: `skills/use-tts-server/` (`SKILL.md`, `references/{api,models,safety}.md`,
`scripts/tts_api.py`, `agents/openai.yaml`).

UI tabs (loaded by `static/index.html`): Setup, Server, Voices, Testing,
Editor/Jobs, Log. Cache-bust `?v=22`.

Worker ports **8101–8200**. GPU reserve **1.5 GiB**.

---

## Audio editor ops (`audio_editor.OPS`)

Range: `cut`, `trim`, `silence`, `fade_in`, `fade_out`.

Effects: `gain` (`db`), `pad`, `tempo`, `pitch`,
`eq_highpass` (`cutoff_hz` default 80), `eq_lowpass` (12000),
`eq_shelf_low` (`cutoff_hz` 200, `gain_db`), `eq_shelf_high` (4000),
`reverb`, `echo`, `compressor`, `de_reverb`, `de_ess`, `noise_gate`,
`normalize_lufs`, `normalize_peak`.

Unknown `type` is skipped with a warning. Final peak clamp if > 1.0.
