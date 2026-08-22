# Omni Studio — complete surface catalog

Companion to [04-Omni_Studio.md](../04-Omni_Studio.md). Route authority:
`E:\linux\template\app\apps\Omni_Studio\docs\api-capability-inventory.md`
and typed models in `server/routers/`. OpenAPI only if `OMNI_ENABLE_DOCS=1`.

**208 route entries / 198 OpenAPI paths / 211 HTTP ops / 1 WebSocket**
(as of 2026-08-11). Multi-method Comfy proxy = 1 entry, 5 verbs.

Public client: `http://127.0.0.1:9200`. Internal gateway: `8200`.

---

## Comfy proxy allowlist (`server/proxy.py`)

Exact: `prompt`, `queue`, `interrupt`, `free`, `system_stats`,
`object_info`, `embeddings`, `extensions`, `view`, `models`, `api/jobs`,
`upload/image`.

Prefixed: `history[/<id>]`, `api/jobs/<id>[/cancel]`, `object_info/<node>`,
`models/<folder>/…`

Methods: GET POST PUT DELETE PATCH. Else 404 without touching Comfy.

---

## Internal worker HTTP (do not call from peers)

Use gateway `/api/*` instead.

- Core: `/health`, `/load`, `/unload`, `/infer`, `/infer/stream`, `/abort`, `/infer/tts`
- Audio Lab: `/audio_lab/load_sa|load_clap|unload|state|cancel|cancel/clear` + `/infer/audio_*` + `/infer/vae_*`
- ACE: `/ace_step/load_model|load_lm|unload|state|cancel|lora/*` + `/infer/ace_*`
- MiniMax: `/minimax_music3/load_model|state|unload` + `/infer/minimax_music3_generate`

---

## Gateway routes (complete table)

Copied from `docs/api-capability-inventory.md`.

### Root / session / keys / devices / jobs / system

| Method | Path |
| --- | --- |
| GET | `/` `/health` `/api/live` `/api/session` `/api/config` `/api/capabilities` |
| POST | `/api/open-url` |
| GET/POST/DELETE | `/api/keys` `/api/keys/whoami` `/api/keys/{key_id}` |
| GET | `/api/devices` `/api/jobs` `/api/jobs/{id}` `/api/jobs/{id}/stream` |
| POST | `/api/jobs/{id}/cancel` |
| GET | `/api/system/info` `/disk` `/gpu` `/processes` |
| POST | `/api/system/refresh` `/shutdown` `/restart` ; `/api/shutdown` `/restart` `/api/app/shutdown` |
| GET/PUT | `/api/maintenance/policy` `/status` |
| POST | `/api/maintenance/run/{task}` |
| GET | `/api/logs/stream` `/metrics` |

### Workers / chat / OpenAI shim / sessions

| Method | Path |
| --- | --- |
| GET | `/api/workers` `/api/workers/{id}/logs` |
| POST | `/api/workers/analyze` `/spawn` `/kill-all` |
| DELETE | `/api/workers/{id}` |
| POST | `/api/chat/{model}` `/stream` `/cancel/{job_id}` |
| POST | `/v1/chat/completions` `/v1/completions` |
| GET | `/v1/models` |
| GET/POST/DELETE | `/api/chat/sessions` `/sessions/{id}` `/messages` `/messages/stream` |

### Comfy lifecycle / workflows / assets / registry

| Method | Path |
| --- | --- |
| GET | `/api/comfy/instances` `/{id}/multigpu` `/start-options` `/installation/status` `/models` `/nodes` `/{id}/nodes/search` `/{id}/logs` `/{id}/previews/current` `/previews/stream` |
| POST | `/api/comfy/installation/update` `/start` `/{id}/stop` `/stop-all` `/{id}/upload/image` `/{id}/upload/mask` |
| * | `/api/comfy/{id}/proxy/{subpath}` (allowlisted) |
| WS | `/api/comfy/{id}/ws` |
| GET | `/api/workflows` `/search` `/requirements` `/{filename}` `/{filename}/requirements` `/workflow-templates/{id}` |
| POST | `/api/workflows/analyze` `/probe` `/run` `/import` `/{filename}/run` `/{filename}/queue` |
| PUT | `/api/workflows/{filename}` `/{filename}/metadata` |
| DELETE | `/api/workflows/{filename}` |
| GET | `/api/assets/comfy` `/storage` `/scan` `/{category}` `/nodes` `/blueprints/requirements` `/templates/requirements` |
| POST | `/api/assets/comfy/{category}/install` `/install-url` `/upload/{category}` `/nodes/install` `/blueprints/install` `/templates/install` |
| DELETE | `/api/assets/comfy/{category}/{filename}` `/nodes/{name}` |
| GET | `/api/registry/checkpoints` `/comfy/models/search` `/repository` `/manager-models/search` `/installed-models/search` `/nodes/search` `/nodes/{id}` |
| POST | `/api/registry/comfy/nodes/{id}/install` `/api/comfy/extensions/manage` `/api/comfy/models/manager/install` |
| GET | `/api/comfy/extensions/status` |

### Speech / ACE / MiniMax / Audio Lab / setup / outputs

| Method | Path |
| --- | --- |
| POST | `/api/stt/{model}` `/v1/audio/transcriptions` `/api/tts/{model}` `/v1/audio/speech` `/api/moss/sfx` |
| GET | `/api/ace_step/status` `/state` `/lora/list` `/enums` `/progress` `/jobs` `/outputs/{id}` `/outputs/{id}/{file}` `/zip/{id}` |
| POST | `/api/ace_step/load` `/unload` `/cancel` `/install-model` `/install-lm` `/install-vae` `/install-lora` `/install-custom` `/lora/attach` `/lora/detach` `/generate` `/generate-ranked` `/a2a` `/repaint` `/edit` `/extend` `/cover` `/vocal2bgm` `/lyric2vocal` `/text2samples` `/analyze` |
| DELETE | `/api/ace_step/install-model/{id}` `/install-lm/{id}` `/install-vae/{id}` `/install-lora/{name}` `/install-custom/{kind}/{name}` `/jobs/{id}` |
| GET | `/api/minimax_music3/status` `/state` `/jobs` `/outputs/{id}/{file}` |
| POST | `/api/minimax_music3/load` `/generate` `/unload` `/cancel` |
| GET | `/api/audio_lab/status` `/state` `/workers` `/samplers` `/progress` `/jobs` `/outputs/{id}` `/outputs/{id}/{file}` `/zip/{id}` |
| POST | `/api/audio_lab/install-model` `/install-vae` `/install-clap` `/install-custom` `/load` `/unload` `/cancel` `/generate` `/generate-ranked` `/a2a` `/inpaint` `/uncond` `/score` `/vae/encode` `/vae/decode` `/vae/reconstruct` |
| DELETE | matching install-* and `/jobs/{id}` |
| GET | `/api/setup/status` `/jobs` `/jobs/{id}` `/jobs/{id}/log` `/api/variants/{model}` `/api/loras` `/api/search/hf` |
| POST | `/api/setup/install/{model}` `/install-variant` `/install-missing-defaults` `/jobs/{id}/cancel` `/api/loras/install` `/api/setup/hf-token` |
| DELETE | `/api/loras/{name}` |
| GET/HEAD/DELETE | `/api/outputs` `/api/outputs/{relpath}` |
| GET | `/api/outputs/metadata/{relpath}` `/collections` `/meta/{relpath}` |
| PUT | `/api/outputs/meta/tags|pinned|collections|notes/{relpath}` |
| DELETE | `/api/outputs/meta/{relpath}` |
| POST | `/api/outputs/zip` `/prune` `/api/outputs/audio/compose` (2–64 segments) |

Job rule: poll `/api/jobs/{id}` only when response `status=running`. ACE /
Audio Lab / MiniMax generate are **synchronous**; their `job_id` names a
persisted output dir.

---

## Typed request fields (routers)

**Spawn / chat** (`routers/workers.py`):

- `WorkerPlacementRequest`: `mode=single|auto|manual`, `eligible_devices[≤16]`,
  `primary_device`, `reserve_mb` 0–65536 default 1024, `device_reserve_mb`,
  `max_memory_mb`, `require_all`, `allow_cpu`, `cpu_memory_mb`, `device_map`
- `SpawnWorkerRequest`: `model`, `device?`, `precision?`, `variant?`, `lora?`,
  `placement?`
- `ChatRequest`: `model`, `text` ≤32768, `image|audio|video` base64,
  `max_new_tokens` 1–4096 default 512, `temperature` 0–2 default 0.7,
  `top_p` 0–1 default 0.9, `model_params`, `tools`, `tool_choice`,
  `response_format`

**ACE `_GenRequest`:** `prompt` required, `lyrics`, `negative_prompt`,
`duration_s` 1–600 default 60, `steps` 2–200, `cfg_scale` 0–20,
`guidance_interval` [2 floats], `scheduler=euler|heun|dpmpp`, `seed`,
`bf16=True`, `overlapped_decode=True`, `autospawn=True`.
Ranked adds `n` 1–16, `score_prompt`, `score_with_clap`.
A2A adds init audio + `init_noise_level` 0–1.
Repaint adds `mask_start_s`/`mask_end_s`.
Edit adds `edit_mode=only_lyrics|remix`.
Extend adds `extend_mode=prepend|append`, `extend_duration_s` 1–300.
LoRA attach: `name`, `multiplier` −2–2, `adapter_file` `*.safetensors`.

**ACE load / LoRA / vocal / analyze** (`routers/ace_step.py`):

- `_LoadRequest`: `model_variant?`, `lm_variant?`, `vae_variant?`,
  `bf16=True`, `cpu_offload=False`, `int8=False`, `torch_compile=False`,
  `device?`
- `_UnloadRequest`: `component=all|model|lm|vae`
- `_Vocal2BGMRequest`: init audio + optional `prompt`, `duration_s` 1–600,
  `steps` 2–200, `cfg_scale` 0–20, `scheduler=euler|heun|dpmpp`, `seed`,
  `autospawn=True`
- `_LoraDetachRequest`: `name`
- `_AnalyzeRequest`: `audio_base64?`, `audio_url?`, `sample_rate` 8k–192k,
  `autospawn=True`
- Init audio mixin: `init_audio_base64?`, `init_audio_url?`,
  `init_sample_rate` 8k–192k
- Edit extra: `source_prompt?`, `source_lyrics?`

**Audio Lab** (`routers/audio_lab.py`):

- `_LoadRequest`: `sa_variant?`, `vae_variant?`, `clap_variant?`,
  `worker_id?`, `device?`
- `_UnloadRequest`: `component=all|sa|clap|vae`, `worker_id?`
- `_GenerateRequest`: `prompt` required, `negative_prompt?`,
  `duration_s` 1–120 default 10, `steps` 1–500 default 100,
  `cfg_scale` 0–20 default 7, `sigma_min?`/`sigma_max?` (min < max),
  `sampler?` (must be in `AUDIO_LAB_SAMPLERS`), `seed` 0–2³¹−1,
  `autospawn=True`, `worker_id?`
- Ranked: + `n` 1–16 default 4, `clap_variant?`, `score_prompt?`
- `_ScoreRequest`: `text` required, `audio_base64?`/`audio_url?`,
  `sample_rate` 8k–192k, `clap_variant?`, `autospawn`, `worker_id?`
- A2A: generate + init audio + `init_noise_level` 0–1 default 0.7
- Inpaint: generate + init audio + `mask_start_s`/`mask_end_s` 0–180
- `_UncondRequest`: `duration_s` 1–120, `steps` 1–500, sigmas, `sampler?`,
  `seed?`, `autospawn`, `worker_id?` (no prompt)
- `_VAEEncodeRequest`: audio in + `autospawn`/`worker_id`
- `_VAEDecodeRequest`: `latent_base64` required, `shape?`

**MiniMax Music 3** (`routers/minimax_music3.py`):

- `_LoadRequest`: `model_variant` default `official-diffusers`,
  `device?`, `bf16=True`, `cpu_offload=True`,
  `cpu_memory_mb` 0–1048576 default 16000, `reserve_mb` 0–65536 default 1024
- `_GenerateRequest`: `prompt` + `lyrics` required,
  `duration_s` 1–`MINIMAX_MUSIC3_MAX_DURATION_S` default 60,
  `seed` 0–2⁶³−1 default 0, `autospawn=True`

**Audio compose** (`routers/outputs.py`):

- `AudioComposeSegment`: `path` 1–1000, `kind=omni|output|input|temp`,
  `start_s` ≥0, `end_s?` >0, `gain_db` −48–24, `label?` ≤200
- `AudioComposeRequest`: `segments` 2–64, `crossfade_s` 0.01–30 default 4,
  `sample_rate` 8k–192k default 48000, `bit_depth` default 24,
  `loudness_normalize=False`, `target_lufs` −30–−5 default −14,
  `true_peak_db` −9–0 default −1, `cpu_threads` 1–4 default 2,
  `title` 1–120 default `long-form-composition`

**Workflows** (`routers/workflows.py`):

- `WorkflowPlacementPolicy` (extra=forbid): `mode=single|auto|manual`
  default auto, `eligible_devices` ≤64, `primary_device?` ≤160,
  `reserve_mb` 0–262144 default 1024, `device_reserve_mb`,
  `overrides` ≤512, `require_all=False`, `allow_cpu=False`
- `WorkflowAnalyzeRequest`: `workflow` dict, `filename?` ≤180,
  `instance_id?` ≤160, `placement?`
- `WorkflowSaveRequest`: `workflow`, `overwrite=False`, `tags?`,
  `description?` ≤2000, `placement_policy?`
- `WorkflowMetadataRequest`: `tags` ≤32, `description` ≤2000,
  `placement_policy?`
- `WorkflowRunRequest`: `workflow`, `instance_id?`, `client_id?` ≤128,
  `placement?`
- `WorkflowParameterizedRunRequest`: `params` dict (node-id /
  `id.field` / `_meta.title` / aliases `prompt|seed|steps|cfg|…`),
  `instance_id?`, `client_id?`, `placement?`

**Gateway TTS / MOSS / OpenAI speech** (`routers/audio.py`, `moss.py`):

- `TTSRequest`: `text` required, `voice?`, `response_format` default wav,
  `speed` 0.25–4 default 1, `autospawn=False`,
  `device` `cpu|cuda(:N)?`, `model_params?`
- `_OpenAISpeechRequest`: `model`, `input`, `voice?`,
  `response_format` default mp3, `speed` 0.25–4
- `MossSfxRequest`: `prompt` required, `seconds` 0.1–30 default 10,
  `steps` 1–200 default 100, `cfg_scale` 0–20 default 4,
  `sigma_shift` 0–20 default 5, `seed=0`, `negative_prompt?`,
  `autospawn=False`, `device` `cuda:N|cpu`

**Worker-internal** (`omni_worker.py`, do not call from peers):

- `InferRequest`: `text` default `""`, `image|audio|video` base64,
  `max_new_tokens` 1–4096 default 512, `temperature` 0–2 default 0.7,
  `top_p` 0–1 default 0.9, `model_params?`
- `StreamInferRequest`: InferRequest + `job_id` 1–64
- `AbortRequest`: `job_id` 1–64
- Worker `TTSRequest`: same as gateway minus `autospawn`/`device`

**OpenAI shim** (`routers/workers.py`):

- `_OAIChatRequest`: `model`, `messages[{role,content}]`,
  `max_tokens?`, `temperature?`, `top_p?`, `stream=False`,
  `tools?`, `tool_choice?`, `response_format?`
- `_OAICompletionRequest`: `model`, `prompt` str|list, same sampling,
  `stream=False`

**Setup / install** (`routers/setup.py`):

- `InstallVariantRequest`: `model`, `variant_id`
- `InstallLoraRequest`: `repo`, `name?`
- `HFTokenRequest`: `token` 23–256
- `AudioLabInstallRequest`: `variant_id` 1–128
- `AudioLabCustomInstallRequest`: `repo` 3–200, `name?`,
  `kind` default `model` (`model|vae|clap`)
- `AceStepInstallRequest`: `variant_id`
- `AceStepLoraInstallRequest`: `name?` and/or `repo?` 3–200
- `AceStepCustomInstallRequest`: `repo`, `name?`,
  `kind` default `model` (`model|lm|vae|lora`)

**Comfy / assets / registry / extensions**:

- `StartComfyRequest`: `device?`, `gpu_pool` ≤64, `vram_mode` default
  `normal`, `precision` fp16|bf16|fp32|None, `preview_method=auto`,
  `disable_pinned_memory=False`, `startup_options`, `extra_args?`
- `UpdateComfyRequest`: `ref?`, `dry_run=True`, `restart_instances=False`
- `InstallAssetRequest`: `repo` 3–200, `file?`, `name?`
- `InstallAssetUrlRequest`: `url` 12–2048, `name?`
- `InstallNodeRequest`: `repo_url` 4–512, `ref?`
- `InstallBlueprintAssetsRequest`: `filename?` ≤180, `missing_only=True`,
  `limit` 1–2000 default 500, `categories[]`, `templates[]`, `dry_run=False`
- `InstallCatalogNodeRequest`: `instance_id?`, `dry_run=True`,
  `auto_restart=True`, `timeout_s` 30–1800 default 600,
  `catalog_revision?` ≤64
- `ManageExtensionRequest`: `action`, `instance_id?`, `node?`,
  `repo_url?`, `dry_run=True`, `auto_restart=True`, `timeout_s=600`,
  `expected_nodes` ≤500
- `InstallManagerModelRequest`: `instance_id?`, `name`, `filename`,
  `base`, `save_path`, `dry_run=True`, `timeout_s=1800`

**Sessions / keys / outputs / system**:

- `CreateSessionRequest`: `model`, `system?`, `metadata?`
- `SessionMessageRequest`: `content`, `image|audio|video?`,
  `max_new_tokens`/`temperature`/`top_p`, `response_format?`
- `OpenUrlRequest`: `url`, `browser?`
- `CreateKeyRequest`: `label` ≤128, `scopes` default `[admin]`
- `_TagsBody`: `tags` ≤64; `_CollectionsBody`: `collections` ≤32;
  `_NotesBody`: `notes` ≤4096
- `ZipRequest`: `paths` ≤1000, `kind` default `output`, `name?` ≤200,
  `max_size_bytes` 1–10 GiB default 500 MiB
- `PruneRequest`: `kind=output`, `older_than_days?` ≥0,
  `max_total_gb?` ≥0 (at least one required), `dry_run=False`
- `ShutdownRequest`: `confirm=False` (must be true)

Live persist model tree + custom nodes:
[LIVE-VHDX.md](LIVE-VHDX.md).

## CLI (`cli/omni.py` via `omni-cli` / `omni-cli.bat`)

Groups: `status`, `session`, `devices`, `workers`, `chat`, `comfy`,
`workflows`, `outputs`, `setup`, `jobs`, `system`, `maintenance`,
`ace-step` (`ace_step_commands.py`), `audio-lab` (`audio_lab_commands.py`),
`install-completion`.

Token: `--token` → `OMNI_API_TOKEN` → `~/.config/omni-studio/token` →
`/opt/omni_studio/cache/runtime/api_token` → `GET /api/session`.

Helper scripts: `skills/omni-audio-api/scripts/omni_audio_api.py`,
`skills/omni-comfy-api/scripts/omni_comfy_api.py`.

---

## Tests (complete `tests/*.py`)

`test_ace_step_audio_sources`, `test_ace_step_staging`, `test_api_inventory`,
`test_audio_compose`, `test_audio_worker_lifecycle`, `test_blueprint_assets`,
`test_bridge_api_supervision`, `test_cli`, `test_comfy_discovery_search`,
`test_comfy_dynamic`, `test_comfy_extensions`, `test_comfy_multigpu`,
`test_comfy_placement`, `test_comfy_previews`, `test_comfy_recovery`
(**do not run in an interactive host — can close stdout**),
`test_comfy_skill`, `test_comfy_startup`, `test_discovery_registry`,
`test_file_materialize`, `test_fix_regressions_2026_05_29`,
`test_frontend_recovery`, `test_hf_download`, `test_install_model_script`,
`test_jobs`, `test_maintenance`, `test_minimax_music3_contract`,
`test_moss_sfx_contract`, `test_moss_sfx_runtime_policy`,
`test_moss_tts_contract`, `test_omni_multigpu`, `test_omni_shutdown`,
`test_omni_staged_h3`, `test_omni_staged_ltx`, `test_omni_staged_vae`,
`test_omni_worker_local_code`, `test_output_artifact_metadata`,
`test_outputs_path_safety`, `test_outputs_prompt_linkage`,
`test_pid_gc_live_processes`, `test_proxy`, `test_qwen_gptq_config`,
`test_security_and_registry`, `test_security_fixes_2026_05_29`,
`test_session_responsiveness`, `test_setup_jobs`, `test_snapshot_install`,
`test_startup_layout_regression`, `test_workers_multigpu_routes`,
`test_workflow_requirements`, `test_workflow_search_cache`,
`test_workload_cgroup`.

Skills: `omni-audio-api`, `omni-capability-audit`, `omni-comfy-api`,
`omni-comfy-testing`, `omni-gpu-orchestration`, `omni-model-api`.

UI tabs: Home/setup, Chat, Media, Workflows, Comfy, Voice & TTS (**Soon**),
Audio Lab, ACE Music, Music 3, MOSS, Models, Runtime, Testing, Log.
