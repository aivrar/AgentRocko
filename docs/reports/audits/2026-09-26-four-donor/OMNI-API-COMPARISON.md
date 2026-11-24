# Omni Studio — exact API comparison

277 registered routes compared, including 50 private worker routes. Source comparison is complete for this route census; this is not an installed-API or weighted-model qualification. Remaining UI/default/visibility work stays in B00.

Every route, handler signature, local request DTO (including inherited fields), semantic disposition and source fingerprint is in `omni-route-review.json`. Existing `parameter-detail-review.json` supplies exact ACE/AudioLab field comparisons; unknown generic JSON inner semantics are retained as gaps, not silently certified.

## Newly resolved findings

| Finding | Source evidence / implication | Work |
|---|---|---|
| D26-C17 | Generic Omni output commit failure has no retained private recovery result (`omni_application_services.py:2836-3013`). Donor AudioLab `_save_audio_result` and ACE `_save_single_result` persist WAV/manifest. Already-completed AR artifacts remain recoverable. | B01-07 |
| D26-C18 | Donor `WorkflowPlacementPolicy` and `_queue_on_instance` apply a freshly validated component plan; AR workflow actions/catalog lack the policy and host/offload analysis. Qualified routing/staged nodes exist, so reuse them. | B06-07 |
| D26-C19 | Donor audio gateway retimes MOSS speech with atempo; AR invokes a worker that ignores accepted speed. MiniCPM rejects non-unit speed. AR only accepts WAV; other formats need an explicit shared Finish handoff. | B05-05 |
| D26-C20 | Donor ACE Simple Mode performs LM sample → override merge → generation and returns both. Separate AR primitives do not reproduce this workflow. | B05-02 |
| D26-C21 | Donor standalone worker spawn takes a LoRA; AR strict worker_start does not. Existing ACE adapter controls are a different path. | B05-04 |
| D26-C22 | Donor outputs audio/compose joins 2..64 trimmed/gained segments with crossfades and master loudness. Single-input audio editing and mux/finish are not equivalent. | B08-06 |

D26-C18 controls: mode single/auto/manual (default auto); eligible_devices <=64; primary_device <=160 chars; reserve_mb default1024, 0..262144; device_reserve_mb <=64 entries; overrides <=512; require_all=false; allow_cpu=false. This is component placement, not diffusion-model layer sharding.

D26-C22 controls: 2..64 segments; each start>=0, optional end>start, gain -48..24dB default0; crossfade .01..30s default4; rate8000..192000 default48000; bit-depth16/24 default24; loudness=false; LUFS -30..-5 default-14; peak -9..0 default-1; CPU threads1..4 default2; title1..120chars. A segment must be longer than its crossfade.

## Route-by-route dispositions

### server/omni_comfy_server.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /metrics` | AR operation/host resource observations — diagnostic_policy | B03-07 |

### server/omni_worker.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /health` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /load` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /unload` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/stream` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /abort` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/tts` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /audio_lab/load_sa` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /audio_lab/load_clap` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /audio_lab/unload` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `GET /audio_lab/state` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /audio_lab/cancel` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /audio_lab/cancel/clear` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/audio_gen` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/audio_score` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/audio_a2a` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/audio_inpaint` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/audio_uncond` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/vae_encode` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/vae_decode` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/vae_reconstruct` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /minimax_music3/load_model` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `GET /minimax_music3/state` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /minimax_music3/unload` | omni.manage:unload (dedicated MiniMax supervisor) — private_transport |  |
| `POST /infer/minimax_music3_generate` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/load_model` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/load_lm` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/unload` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `GET /ace_step/state` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/cancel` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/cancel/clear` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/lora/attach` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /ace_step/lora/detach` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `GET /ace_step/lora/list` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_generate` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_a2a` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_repaint` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_edit` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_extend` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_cover` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_vocal2bgm` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_lyric2vocal` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_text2samples` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_extract` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_lego` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_complete` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_create_sample` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_format_sample` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_understand` | Owned Omni worker protocol; not a separate public URL — private_transport |  |
| `POST /infer/ace_analyze` | Owned Omni worker protocol; not a separate public URL — private_transport |  |

### server/routers/ace_step.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/ace_step/state` | omni.manage:worker_list/worker_status — adapted |  |
| `POST /api/ace_step/load` | omni.manage:worker_load — adapted_with_constraints | B05-04, B09-01 |
| `POST /api/ace_step/unload` | omni.manage:worker_unload — adapted |  |
| `POST /api/ace_step/cancel` | omni.generate:cancel; omni.manage:worker_abort — adapted |  |
| `GET /api/ace_step/lora/list` | omni.manage:worker_lora_list — partial | B05-04 |
| `POST /api/ace_step/lora/attach` | omni.manage:worker_lora_attach — partial | B05-04 |
| `POST /api/ace_step/lora/detach` | omni.manage:worker_lora_detach — partial | B05-04 |
| `POST /api/ace_step/generate` | omni.generate:generate engine_id=ace_step mode=generate — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/generate-ranked` | omni.generate:generate mode=generate_ranked — adapted_with_constraints | B05-01, B05-02, B05-03, B05-04 |
| `POST /api/ace_step/a2a` | omni.generate:generate engine_id=ace_step mode=audio_to_audio — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/repaint` | omni.generate:generate engine_id=ace_step mode=repaint — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/edit` | omni.generate:generate engine_id=ace_step mode=edit — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/extend` | omni.generate:generate engine_id=ace_step mode=extend — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/cover` | omni.generate:generate engine_id=ace_step mode=cover — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/vocal2bgm` | omni.generate:generate engine_id=ace_step mode=vocal_to_bgm — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/extract` | omni.generate:generate engine_id=ace_step mode=extract — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/lego` | omni.generate:generate engine_id=ace_step mode=lego — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/complete` | omni.generate:generate engine_id=ace_step mode=complete — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/create-sample` | omni.generate:generate engine_id=ace_step mode=create_sample — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/format-sample` | omni.generate:generate engine_id=ace_step mode=format_sample — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/understand` | omni.generate:generate engine_id=ace_step mode=understand — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/simple` | Separate ace_step create_sample and generate primitives exist — missing_composition | B05-02 |
| `POST /api/ace_step/lyric2vocal` | omni.generate:generate engine_id=ace_step mode=lyric2vocal — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/text2samples` | omni.generate:generate engine_id=ace_step mode=text2samples — partial | B05-01, B05-02, B05-03, B01-07 |
| `POST /api/ace_step/analyze` | omni.generate:generate engine_id=ace_step mode=analyze_audio — partial | B05-01, B05-02, B05-03, B01-07 |
| `GET /api/ace_step/outputs/{job_id}` | omni.generate:operation; artifacts.read/content — adapted_with_recovery_gap | B01-07 |
| `GET /api/ace_step/outputs/{job_id}/{filename}` | omni.generate:operation; artifacts.read/content — adapted_with_recovery_gap | B01-07 |
| `GET /api/ace_step/jobs` | artifacts.read:media_page and owned operation history — adapted |  |
| `DELETE /api/ace_step/jobs/{job_id}` | artifacts.manage:retention_preview/retention_apply — intentional_retention_replacement | B01-05 |
| `GET /api/ace_step/zip/{job_id}` | artifacts.manage:export_bundle — adapted |  |
| `GET /api/ace_step/progress` | omni.generate:operation / owned execution events — adapted | B03-07 |
| `GET /api/ace_step/enums` | omni.generate:schema — partial | B05-03 |

### server/routers/assets.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/assets/comfy` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/storage` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/scan` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/blueprints/requirements` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/templates/requirements` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `POST /api/assets/comfy/blueprints/install` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `POST /api/assets/comfy/templates/install` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/nodes` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `POST /api/assets/comfy/nodes/install` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `DELETE /api/assets/comfy/nodes/{name}` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `POST /api/assets/comfy/upload/{category}` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `POST /api/assets/comfy/{category}/install-url` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `POST /api/assets/comfy/{category}/install` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `DELETE /api/assets/comfy/{category}/{filename:path}` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/assets/comfy/{category}` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |

### server/routers/audio.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `POST /api/stt/{model}` | omni.generate:generate engine_id=minicpm_o mode=chat with audio_artifact_id — partial | B09-01 |
| `POST /v1/audio/transcriptions` | omni.generate:generate engine_id=minicpm_o mode=chat with audio_artifact_id — partial | B09-01 |
| `POST /api/tts/{model}` | omni.generate:generate mode=speech for moss_tts/minicpm_o — partial | B05-05 |
| `POST /v1/audio/speech` | omni.generate:generate mode=speech for moss_tts/minicpm_o — partial | B05-05 |

### server/routers/audio_lab.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/audio_lab/workers` | omni.manage:worker_list/worker_status — adapted |  |
| `GET /api/audio_lab/state` | omni.manage:worker_list/worker_status — adapted |  |
| `POST /api/audio_lab/load` | omni.manage:worker_load — adapted_with_constraints | B05-04, B09-01 |
| `POST /api/audio_lab/unload` | omni.manage:worker_unload — adapted |  |
| `POST /api/audio_lab/cancel` | omni.generate:cancel; omni.manage:worker_abort — adapted |  |
| `POST /api/audio_lab/generate` | omni.generate:generate engine_id=audio_lab mode=generate — partial | B05-03, B01-07 |
| `POST /api/audio_lab/generate-ranked` | omni.generate:generate mode=generate_ranked — adapted_with_constraints | B05-01, B05-02, B05-03, B05-04 |
| `POST /api/audio_lab/score` | omni.generate:generate engine_id=audio_lab mode=clap_score — partial | B05-03, B01-07 |
| `GET /api/audio_lab/outputs/{job_id}` | omni.generate:operation; artifacts.read/content — adapted_with_recovery_gap | B01-07 |
| `GET /api/audio_lab/outputs/{job_id}/{filename}` | omni.generate:operation; artifacts.read/content — adapted_with_recovery_gap | B01-07 |
| `POST /api/audio_lab/a2a` | omni.generate:generate engine_id=audio_lab mode=audio_to_audio — partial | B05-03, B01-07 |
| `POST /api/audio_lab/inpaint` | omni.generate:generate engine_id=audio_lab mode=inpaint — partial | B05-03, B01-07 |
| `POST /api/audio_lab/uncond` | omni.generate:generate engine_id=audio_lab mode=unconditional — partial | B05-03, B01-07 |
| `POST /api/audio_lab/vae/encode` | omni.generate:generate engine_id=audio_lab mode=vae_encode — partial | B05-03, B01-07 |
| `POST /api/audio_lab/vae/decode` | omni.generate:generate engine_id=audio_lab mode=vae_decode — partial | B05-03, B01-07 |
| `POST /api/audio_lab/vae/reconstruct` | omni.generate:generate engine_id=audio_lab mode=vae_reconstruct — partial | B05-03, B01-07 |
| `GET /api/audio_lab/jobs` | artifacts.read:media_page and owned operation history — adapted |  |
| `DELETE /api/audio_lab/jobs/{job_id}` | artifacts.manage:retention_preview/retention_apply — intentional_retention_replacement | B01-05 |
| `GET /api/audio_lab/zip/{job_id}` | artifacts.manage:export_bundle — adapted |  |
| `GET /api/audio_lab/progress` | omni.generate:operation / owned execution events — adapted | B03-07 |
| `GET /api/audio_lab/samplers` | omni.generate:schema — partial | B05-03 |

### server/routers/chat_sessions_routes.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `POST /api/chat/sessions` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `GET /api/chat/sessions` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `GET /api/chat/sessions/{session_id}` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `DELETE /api/chat/sessions/{session_id}` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `POST /api/chat/sessions/{session_id}/messages` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `POST /api/chat/sessions/{session_id}/messages/stream` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |

### server/routers/comfy.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/comfy/instances` | comfy.manage:instances/discover/supervisor_status — adapted | B06-07 |
| `GET /api/comfy/{instance_id}/multigpu` | comfy.manage:instances/discover/supervisor_status — adapted | B06-07 |
| `GET /api/comfy/start-options` | ComfyLaunchConfiguration and comfy.manage:start — partial | B06-01, B06-02 |
| `GET /api/comfy/installation/status` | components.read/manage Comfy qualified component — partial | B06-03, B10-03 |
| `POST /api/comfy/installation/update` | components.read/manage Comfy qualified component — partial | B06-03, B10-03 |
| `POST /api/comfy/start` | comfy.manage:start — adapted_with_option_gaps | B06-01, B06-02 |
| `POST /api/comfy/{instance_id}/stop` | comfy.manage:stop — adapted |  |
| `POST /api/comfy/stop-all` | comfy.manage:stop_all — adapted |  |
| `GET /api/comfy/models` | comfy.manage:discover/node_search/model_search/model_assets — adapted |  |
| `GET /api/comfy/nodes` | comfy.manage:discover/node_search/model_search/model_assets — adapted |  |
| `GET /api/comfy/{instance_id}/nodes/search` | comfy.manage:discover/node_search/model_search/model_assets — adapted |  |
| `GET /api/comfy/{instance_id}/logs` | logs.read is operation metadata only — missing_diagnostic_binding | B03-07 |
| `POST /api/comfy/{instance_id}/upload/image` | comfy.workflows:submit input_artifacts — partial | B06-05 |
| `POST /api/comfy/{instance_id}/upload/mask` | No equivalent mask-aware staging action — missing | B06-05 |
| `WEBSOCKET /api/comfy/{instance_id}/ws` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |
| `GET /api/comfy/{instance_id}/proxy/{subpath:path}` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |
| `POST /api/comfy/{instance_id}/proxy/{subpath:path}` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |
| `PUT /api/comfy/{instance_id}/proxy/{subpath:path}` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |
| `DELETE /api/comfy/{instance_id}/proxy/{subpath:path}` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |
| `PATCH /api/comfy/{instance_id}/proxy/{subpath:path}` | comfy.workflows:queue/status/history/cancel/cancel_batch/clear_pending/forget_history/free_memory/events — intentional_typed_replacement | B06-06 |

### server/routers/devices.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/devices` | host resource observations; omni.manage:analyze — adapted |  |

### server/routers/extensions.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `POST /api/comfy/models/manager/install` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/comfy/extensions/status` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `POST /api/comfy/extensions/manage` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |

### server/routers/jobs_routes.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/jobs` | Owned durable operation status/cancel/events — shared_authority_replacement | B01-07 |
| `GET /api/jobs/{job_id}` | Owned durable operation status/cancel/events — shared_authority_replacement | B01-07 |
| `POST /api/jobs/{job_id}/cancel` | Owned durable operation status/cancel/events — shared_authority_replacement | B01-07 |
| `GET /api/jobs/{job_id}/stream` | Owned durable operation status/cancel/events — shared_authority_replacement | B01-07 |

### server/routers/keys.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/keys` | AR shared ingress principal/grant authorities — shared_authority_replacement |  |
| `POST /api/keys` | AR shared ingress principal/grant authorities — shared_authority_replacement |  |
| `DELETE /api/keys/{key_id}` | AR shared ingress principal/grant authorities — shared_authority_replacement |  |
| `GET /api/keys/whoami` | AR shared ingress principal/grant authorities — shared_authority_replacement |  |

### server/routers/logs.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/logs/stream` | logs.read is operation metadata only — missing_diagnostic_binding | B03-07 |

### server/routers/maintenance_routes.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/system/info` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `GET /api/system/disk` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `GET /api/system/gpu` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `GET /api/system/processes` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `POST /api/system/refresh` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `POST /api/system/shutdown` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `POST /api/shutdown` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `POST /api/system/restart` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `POST /api/restart` | AR host resources / shutdown / lifecycle refresh — partial_shared_authority | B03-07 |
| `GET /api/maintenance/policy` | AR retention preview/apply; owned runtime cleanup — policy_difference | B03-07, B01-05 |
| `PUT /api/maintenance/policy` | AR retention preview/apply; owned runtime cleanup — policy_difference | B03-07, B01-05 |
| `GET /api/maintenance/status` | AR retention preview/apply; owned runtime cleanup — policy_difference | B03-07, B01-05 |
| `POST /api/maintenance/run/{task}` | AR retention preview/apply; owned runtime cleanup — policy_difference | B03-07, B01-05 |

### server/routers/minimax_music3.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/minimax_music3/status` | omni.manage:catalog/engine — adapted | B09-01 |
| `GET /api/minimax_music3/state` | omni.manage:worker_list/worker_status — adapted |  |
| `POST /api/minimax_music3/load` | omni.manage:load — adapted_with_qualification | B09-01 |
| `POST /api/minimax_music3/generate` | omni.generate:generate engine_id=minimax_music3 — adapted |  |
| `POST /api/minimax_music3/unload` | omni.manage:unload (dedicated MiniMax supervisor) — adapted |  |
| `POST /api/minimax_music3/cancel` | omni.generate:cancel; omni.manage:worker_abort — adapted |  |
| `GET /api/minimax_music3/jobs` | artifacts.read:media_page and owned operation history — adapted |  |
| `GET /api/minimax_music3/outputs/{job_id}/{filename}` | omni.generate:operation; artifacts.read/content — adapted_with_recovery_gap | B01-07 |

### server/routers/moss.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `POST /api/moss/sfx` | omni.generate:generate engine_id=moss_sfx mode=sound_effect — partial | B05-05 |

### server/routers/outputs.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/outputs` | artifacts.read:media_page — partial | B08-03 |
| `GET /api/outputs/collections` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `PUT /api/outputs/meta/tags/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `PUT /api/outputs/meta/pinned/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `PUT /api/outputs/meta/collections/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `PUT /api/outputs/meta/notes/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `DELETE /api/outputs/meta/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `GET /api/outputs/meta/{relpath:path}` | artifacts.read; artifacts.manage:curation_preview/curation_apply — adapted |  |
| `GET /api/outputs/metadata/{relpath:path}` | artifacts.content; artifacts.read manifest — adapted |  |
| `HEAD /api/outputs/{relpath:path}` | artifacts.content; artifacts.read manifest — adapted |  |
| `GET /api/outputs/{relpath:path}` | artifacts.content; artifacts.read manifest — adapted |  |
| `DELETE /api/outputs/{relpath:path}` | artifacts.manage:retention_preview/retention_apply — intentional_retention_replacement | B01-05 |
| `POST /api/outputs/audio/compose` | media.audio edits one input; media.finish transforms/muxing are not this composition — missing | B08-06 |
| `POST /api/outputs/zip` | artifacts.manage:export_bundle — adapted |  |
| `POST /api/outputs/prune` | artifacts.manage:retention_preview/retention_apply — intentional_retention_replacement | B01-05 |

### server/routers/previews.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/comfy/{instance_id}/previews/current` | Owned status/events exist; sampling image stream absent — missing | B06-06 |
| `GET /api/comfy/{instance_id}/previews/stream` | Owned status/events exist; sampling image stream absent — missing | B06-06 |

### server/routers/registry.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/registry/checkpoints` | omni.manage:catalog/engine — adapted | B09-01 |
| `GET /api/registry/comfy/models/search` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/registry/comfy/models/repository` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/registry/comfy/manager-models/search` | comfy.manage:model_assets/model_bind/model_unbind; model_hub.manage — partial | B06-04 |
| `GET /api/registry/comfy/installed-models/search` | comfy.manage:discover/node_search/model_search/model_assets — adapted |  |
| `GET /api/registry/comfy/nodes/search` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `GET /api/registry/comfy/nodes/{node_id}` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |
| `POST /api/registry/comfy/nodes/{node_id}/install` | Qualified fixed custom-node payload exists; general extension lifecycle absent — missing | B06-03 |

### server/routers/sessions.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `GET /health` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `POST /api/open-url` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `GET /api/live` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `GET /api/session` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `GET /api/config` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |
| `GET /api/capabilities` | AR root UI / capability status / owned lifecycle — shared_authority_replacement |  |

### server/routers/setup.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/setup/status` | omni.manage:catalog/engine — adapted | B09-01 |
| `POST /api/setup/install/{model}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/setup/install-variant` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/loras/install` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/setup/install-missing-defaults` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `GET /api/setup/jobs` | components.manage pack acquisition progress/recovery; Models inline feedback — adapted | B09-01 |
| `GET /api/setup/jobs/{job_id}` | components.manage pack acquisition progress/recovery; Models inline feedback — adapted | B09-01 |
| `GET /api/setup/jobs/{job_id}/log` | components.manage pack acquisition progress/recovery; Models inline feedback — adapted | B09-01 |
| `POST /api/setup/jobs/{job_id}/cancel` | components.manage pack acquisition progress/recovery; Models inline feedback — adapted | B09-01 |
| `GET /api/variants/{model}` | omni.manage:catalog/engine — adapted | B09-01 |
| `GET /api/loras` | omni.manage:catalog/engine — adapted | B09-01 |
| `DELETE /api/loras/{name}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `GET /api/search/hf` | model_hub.read:search/info; model_hub.manage:credential_save — partial | B02-05, B09-02 |
| `POST /api/setup/hf-token` | model_hub.read:search/info; model_hub.manage:credential_save — partial | B02-05, B09-02 |
| `GET /api/audio_lab/status` | omni.manage:catalog/engine — adapted | B09-01 |
| `POST /api/audio_lab/install-model` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/audio_lab/install-model/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/audio_lab/install-vae` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/audio_lab/install-vae/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/audio_lab/install-clap` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/audio_lab/install-clap/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/audio_lab/install-custom` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/audio_lab/install-custom/{kind}/{name}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `GET /api/ace_step/status` | omni.manage:catalog/engine — adapted | B09-01 |
| `POST /api/ace_step/install-model` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/ace_step/install-model/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/ace_step/install-lm` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/ace_step/install-lm/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/ace_step/install-vae` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/ace_step/install-vae/{variant_id}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/ace_step/install-lora` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/ace_step/install-lora/{name}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `POST /api/ace_step/install-custom` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |
| `DELETE /api/ace_step/install-custom/{kind}/{name}` | components.read/manage; omni.manage:catalog — partial | B05-04, B09-01 |

### server/routers/workers.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/workers` | omni.manage:worker_list/worker_status — adapted |  |
| `POST /api/workers/analyze` | omni.manage:analyze/placement_families — adapted |  |
| `POST /api/workers/spawn` | omni.manage:analyze/worker_start — partial | B05-04 |
| `DELETE /api/workers/{worker_id}` | omni.manage:worker_stop — adapted |  |
| `POST /api/workers/kill-all` | omni.manage:worker_stop — adapted |  |
| `GET /api/workers/{worker_id}/logs` | logs.read is operation metadata only — missing_diagnostic_binding | B03-07 |
| `POST /api/chat/{model}` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `POST /api/chat/{model}/stream` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `POST /api/chat/{model}/cancel/{job_id}` | omni.generate:cancel; omni.manage:worker_abort — adapted |  |
| `POST /v1/chat/completions` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `POST /v1/completions` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |
| `GET /v1/models` | omni.generate:generate mode=chat; orchestrators.manage for durable conversations — partial_shared_authority | B03-01 |

### server/routers/workflows.py

| Route | AR binding / disposition | Remaining work |
|---|---|---|
| `GET /api/workflows` | comfy.workflows:catalog_list/catalog_search — adapted |  |
| `GET /api/workflows/search` | comfy.workflows:catalog_list/catalog_search — adapted |  |
| `GET /api/workflow-templates/{template_id}` | comfy.workflows:catalog_get — partial | B06-04 |
| `GET /api/workflows/requirements` | comfy.workflows:analyze — partial | B06-04, B06-07 |
| `POST /api/workflows/analyze` | comfy.workflows:analyze — partial | B06-04, B06-07 |
| `POST /api/workflows/probe` | comfy.workflows:analyze — partial | B06-04, B06-07 |
| `GET /api/workflows/{filename}/requirements` | comfy.workflows:analyze — partial | B06-04, B06-07 |
| `GET /api/workflows/{filename}` | comfy.workflows:catalog_get — partial | B06-04 |
| `PUT /api/workflows/{filename}` | comfy.workflows:catalog_save — partial | B06-07 |
| `PUT /api/workflows/{filename}/metadata` | comfy.workflows:catalog_save — partial | B06-07 |
| `DELETE /api/workflows/{filename}` | comfy.workflows:catalog_delete — adapted |  |
| `POST /api/workflows/import` | comfy.workflows:catalog_save — partial | B06-07 |
| `POST /api/workflows/run` | comfy.workflows:catalog_materialize then submit — partial | B06-07 |
| `POST /api/workflows/{filename}/run` | comfy.workflows:catalog_materialize then submit — partial | B06-07 |
| `POST /api/workflows/{filename}/queue` | comfy.workflows:catalog_materialize then submit — partial | B06-07 |

## Semantic notes

- **private**: Internal health/load/infer/abort/audio-engine routes are called by the owned worker manager. Public operation/worker identities, admission and artifacts replace direct private-port access. A private route existing does not prove a corresponding public option; public siblings below carry the gaps. Evidence: `src/agent_rocko/omni_private_worker.py`, `src/agent_rocko/omni_application_services.py`, `src/agent_rocko/omni_generic_generation.py`.
- **metrics**: Donor Prometheus plaintext metrics are not an AR public endpoint. Useful counters may be surfaced through the shared observability authority; exact external scraper compatibility is a separate decision. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/log_application_services.py`.
- **catalog**: Typed installed engine/variant catalog replaces donor filesystem status summaries. Library, weight presence and runtime load are separate; every variant still needs evidence, not a blanket install claim. Evidence: `src/agent_rocko/omni_application_services.py:809-829`.
- **worker-list**: Owned stable worker handles and explicit status replace model/port registry entries. Raw private ports and host paths are not client authorities. Evidence: `src/agent_rocko/omni_application_services.py:830-846`.
- **worker-start**: AR selects engine, variant, precision and typed placement, checks live admission, then starts an owned instance. Donor standalone lora-at-spawn is absent from the strict AR worker_start fields; ACE LoRA attachment is separate and does not close this. Evidence: `src/agent_rocko/omni_application_services.py:847-922`, `src/agent_rocko/omni_placement.py`.
- **analyze**: Dry-run placement is explicit and weight-free; stable UUIDs and resource budgets replace trusting a donor cuda ordinal or an old plan. Per-family unsupported checkpoint/sharding limitations stay visible. Evidence: `src/agent_rocko/omni_application_services.py:1057-1149`, `src/agent_rocko/omni_placement.py`.
- **worker-stop**: Exact owned worker confirmation replaces DELETE by donor registry ID. Kill-all requires enumerating owned workers; no unscoped process-kill authority is added. Evidence: `src/agent_rocko/omni_application_services.py:1047-1056`.
- **worker-logs**: Donor bounded worker/Comfy tails and gateway SSE contain engine diagnostics. AR operation logs are not engine stdout/stderr; rotation alone does not expose those logs. Exact bounded and redacted log controls are still required or must be explicitly disposed. Evidence: `src/agent_rocko/omni_application_services.py`, `src/agent_rocko/comfy_application_services.py`, `src/agent_rocko/log_application_services.py`.
- **runtime-load**: AR separates worker start from weight load; variant lives on worker configuration. ACE has bf16/cpu_offload/int8/torch_compile/vae and explicit load_lm/lm variant/device/backend; AudioLab has VAE and explicit load_clap/clap variant. Custom names require managed registration. No implicit autospawn. Evidence: `src/agent_rocko/omni_application_services.py:923-939`, `src/agent_rocko/omni_private_worker.py:2060-2190`.
- **runtime-unload**: Exact owned worker and confirmation unload weights. Worker stop remains a distinct action; unloading does not delete installed content. Evidence: `src/agent_rocko/omni_application_services.py:940-951`, `src/agent_rocko/omni_private_worker.py`.
- **runtime-cancel**: AR cancellation addresses an owned operation/invocation, rather than a gateway-global in-flight flag. Unknown effects are not blindly retried. Evidence: `src/agent_rocko/omni_application_services.py:3015`, `src/agent_rocko/omni_application_services.py:1038-1046`.
- **lora-list**: ACE worker adapter state/attach/detach exists with exact worker identity; multiplier [-2,2] and optional safetensors basename are bounded. Installing/registering a custom adapter is a different missing acquisition workflow. Evidence: `src/agent_rocko/omni_application_services.py:952-1037`, `src/agent_rocko/omni_private_worker.py`.
- **lora-attach**: ACE worker adapter state/attach/detach exists with exact worker identity; multiplier [-2,2] and optional safetensors basename are bounded. Installing/registering a custom adapter is a different missing acquisition workflow. Evidence: `src/agent_rocko/omni_application_services.py:952-1037`, `src/agent_rocko/omni_private_worker.py`.
- **lora-detach**: ACE worker adapter state/attach/detach exists with exact worker identity; multiplier [-2,2] and optional safetensors basename are bounded. Installing/registering a custom adapter is a different missing acquisition workflow. Evidence: `src/agent_rocko/omni_application_services.py:952-1037`, `src/agent_rocko/omni_private_worker.py`.
- **generation**: Typed per-mode request plus owned worker, operation and idempotency key replaces model-specific synchronous HTTP. Audio/image/latent paths and URLs become verified artifact IDs. Retained parameter-detail-review.json records field and bound differences. Generic output commit failure is not recoverable from retained private output (B01-07); a completed durable operation can replay without generating again. Evidence: `src/agent_rocko/omni_application_services.py:2610-2885`, `src/agent_rocko/omni_generic_generation.py`.
- **ranked**: Owned explicit generator/scorer workers, bounded candidates and durable ranking/recovery replace donor fan-out registry selection. Ranking does not remove missing base generation fields or custom-scorer acquisition work. Evidence: `src/agent_rocko/omni_application_services.py:2099-2610`, `src/agent_rocko/omni_generic_generation.py:470`.
- **simple**: Donor simple first asks the LM for a sample, merges caption/lyrics/BPM/key/duration/language with explicit user overrides, then generates and returns both. AR has both primitives but no matching one-operation/UI composition. Do not equate those primitives with the complete flow. Evidence: `src/agent_rocko/omni_generic_generation.py:294-340`, `src/agent_rocko/omni_application_services.py`.
- **generation-output**: Durably completed AR outputs are immutable artifacts with run references, not job-directory filenames. Donor ACE and AudioLab single-result outputs and manifests persist before the HTTP response. AR generic results are imported after worker return and have no retained recovery result if that commit fails; B01-07 records this precise window, not loss of already-completed artifacts. Evidence: `src/agent_rocko/omni_application_services.py:2836-3013`, `src/agent_rocko/omni_generic_generation.py:887-1040`, `src/agent_rocko/product_application_services.py`.
- **generation-list**: Shared Media/durable operation history replaces separate per-engine job directories and exact donor offset/status response shapes. Engine/mode/operation provenance is retained; filename aliases are not stable identities. Evidence: `src/agent_rocko/product_application_services.py:733-856`, `src/agent_rocko/omni_application_services.py:2953-2958`.
- **generation-delete**: Donor recursive job-directory deletion is not copied. AR preserves artifacts referenced by runs/projects/canvas/pins/lineage per the settled user decision. Private Comfy duplicate reclamation remains separate. Evidence: `src/agent_rocko/product_application_services.py:1031-1063`, `src/agent_rocko/artifact_archive.py`.
- **generation-zip**: A reviewed selection of immutable artifact IDs yields a bounded archive artifact. It does not accept arbitrary private job paths or reproduce every donor manifest filename. Evidence: `src/agent_rocko/product_application_services.py:1031-1055`, `src/agent_rocko/artifact_archive.py`.
- **generation-progress**: Operation-specific state replaces a process-global progress snapshot. Generic generation does not provide every donor intermediate phase; finer progress and engine diagnostics need explicit display if retained. Evidence: `src/agent_rocko/omni_application_services.py:2953-2958`, `src/agent_rocko/ui/creative-workspaces.js`.
- **enums**: Mode schema replaces separate enum endpoints. Scheduler values are typed; AudioLab sampler remains bounded text rather than a guided exact supported list. Remaining control comparison must expose effective choices/defaults without pretending the generic renderer supplies them. Evidence: `src/agent_rocko/omni_generic_generation.py`, `src/agent_rocko/ui/creative-workspaces.js:679-737`.
- **minimax-load**: Dedicated MiniMax supervisor validates managed variant, device/placement, bf16, CPU-offload and explicit CPU/GPU reservations. Shared runtime ceiling and admission are distinct; managed installation and weighted checks remain separate. Evidence: `src/agent_rocko/omni_application_services.py:761-808`, `src/agent_rocko/omni_runtime_supervisor.py`.
- **minimax-generate**: Prompt, lyrics, duration and seed use the dedicated qualified adapter and exact operation key. Private completed output can be recovered/imported; later source cleanup only deletes the private copy after durable completion. This does not imply generic Omni recovery. Evidence: `src/agent_rocko/omni_application_services.py:2890-3013`.
- **moss**: Prompt becomes text; generation controls are model_params JSON. D26-C13 records missing typed inner bounds/guided fields. Worker start is explicit rather than autospawn. Evidence: `src/agent_rocko/omni_generic_generation.py:395`, `engines/omni/server/moss_tts_loaders.py:344`.
- **speech**: Only donor wired speech models are promised. AR accepts WAV only; shared Finish can transcode other formats. MOSS speed .25..4 is accepted but its worker ignores speed; the donor gateway performs atempo retiming, which AR bypasses. MiniCPM rejects speed !=1. Public per-engine preflight/presentation must reflect these effective semantics. Evidence: `src/agent_rocko/omni_generic_generation.py:196-202`, `engines/omni/server/moss_tts_loaders.py:254-316`, `engines/omni/server/omni_worker.py:1440-1442,1499-1503`.
- **stt**: The donor STT wrapper sends prompt/audio, max tokens and temperature 0 to infer; AR MiniCPM chat can express this with CAS. General Speech transcription uses Whisper separately. Qwen audio and MiniCPM video advertised but unwired in donor are not missing working features; exact OpenAI response-format URLs are a compatibility facade, not a second authority. Evidence: `src/agent_rocko/omni_generic_generation.py:187-194`, `engines/omni/server/omni_worker.py`, `src/agent_rocko/omni_application_services.py`.
- **chat**: AR direct Omni request accepts text/sampling/model_params and supported media, not donor tools/tool_choice/response_format wrappers or donor session IDs. Main assistant routing owns tool use/history; this does not prove every Omni engine is integrated into those roles. Preserve explicit compatibility/routing work and donor modality stubs. Evidence: `src/agent_rocko/omni_generic_generation.py:187-194`, `src/agent_rocko/orchestrator_application_services.py`.
- **keys**: Standalone Omni API keys/whoami/revocation are replaced by AR authentication and scoped grants. No separate Omni bearer-token store or exact /v1 endpoint promise. Evidence: `src/agent_rocko/shared_ingress.py`, `src/agent_rocko/application_services.py`.
- **sessions**: Donor root/health/live/session/config/capabilities/open-url are standalone wrappers. AR shared UI and declared capabilities replace URLs, session token issuance and unrestricted external-open behavior. Domain configuration options remain audited under their own rows. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/served_ui.py`, `src/agent_rocko/control_application_services.py`.
- **devices**: AR resource broker and placement observations replace donor unscoped GPU/process facts. Do not infer a device UUID from an ordinal, or treat reservation as per-graph placement. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/global_resource_broker.py`, `src/agent_rocko/omni_placement.py`.
- **system**: Shutdown/restart is owned by the host/runtime, not a second Omni gateway kill switch. Refresh rereads relevant authorities. Arbitrary host process listing and raw paths are intentionally narrower; useful missing diagnostics retain an explicit disposition task. Evidence: `src/agent_rocko/product_application_services.py`, `src/agent_rocko/control_application_services.py`.
- **maintenance**: Donor writable schedules/prune/cache policies are not directly exposed. Settled AR retention protects all referenced outputs; background destructive donor sweeps cannot be copied blindly. Other useful scheduler/cache controls need explicit owner/policy disposition. Evidence: `src/agent_rocko/product_application_services.py:1031-1063`, `src/agent_rocko/artifact_archive.py`.
- **jobs**: Donor in-memory callable job IDs and streams are replaced by each AR domain operation authority. Native synchronous generation IDs are not automatically pollable jobs. Recovery is domain-specific; generic Omni residual is recorded separately. Evidence: `src/agent_rocko/omni_application_services.py`, `src/agent_rocko/comfy_application_services.py`, `src/agent_rocko/product_application_services.py`.
- **setup**: Managed component offer review/acquire/install/verify/release replaces ad-hoc package/weight installs. Published packs exist, but arbitrary variants, custom SA/VAE/CLAP/ACE/LM/LoRA registration/removal and install-missing-defaults convenience are not supplied merely by downloading HF files. Evidence: `src/agent_rocko/component_application_services.py`, `src/agent_rocko/omni_application_services.py:809-829`, `src/agent_rocko/model_hub_application_services.py`.
- **setup-jobs**: AR exact acquisition/installation operation receipts replace donor subprocess install jobs and raw file log reads. Cancellation/recovery is owned and bounded; full install behavior still needs per-library evidence. Evidence: `src/agent_rocko/component_application_services.py`, `src/agent_rocko/ui/app.js:3208-3535`.
- **hf**: Shared Hub search/inspection/verified acquisition and saved credential replace donor HF API. Donor peft/custom-family classification and remote token validation are not implied by generic search/format validation; useful classification and gated-access differences remain explicit. Evidence: `src/agent_rocko/model_hub_application_services.py`, `src/agent_rocko/ui/model-workspaces.js`.
- **comfy-instances**: Owned instance configuration/runtime observations replace donor registry ports. Live object_info and system_stats can discover routing nodes; no separate multigpu capability endpoint is required. Saved workflow placement is a distinct gap. Evidence: `src/agent_rocko/comfy_application_services.py:208-215`, `src/agent_rocko/comfy_workflow_runtime.py:1885`.
- **comfy-options**: Nine basic typed fields are bound. All 32 advanced donor descriptors have individual dispositions in loader-parameter-comparison.json; cache/headroom/offload/precision and policy decisions remain open. Broker reservations are not Comfy reserve-vram. Evidence: `src/agent_rocko/comfy_application_services.py:251-275`, `src/agent_rocko/comfy_private_supervisor.py:124-197`.
- **comfy-start**: Exact reviewed configuration starts an owned loopback instance with stable GPU UUIDs/resource budgets. Domain startup option gaps are recorded separately. Arbitrary host paths/listeners are not public options. Evidence: `src/agent_rocko/comfy_application_services.py:251-275`.
- **comfy-stop**: Exact owned supervisor lifecycle replaces raw registry stop; instance ownership and active operations must remain accounted for. Evidence: `src/agent_rocko/comfy_application_services.py:276-311`.
- **comfy-stop_all**: Exact owned supervisor lifecycle replaces raw registry stop; instance ownership and active operations must remain accounted for. Evidence: `src/agent_rocko/comfy_application_services.py:276-311`.
- **comfy-install**: Qualified component delivery replaces donor live git core update. Manager update-all is distinct from a core update and belongs to extension lifecycle; do not mutate the immutable installed runtime via a copied updater. Evidence: `src/agent_rocko/component_application_services.py`, `src/agent_rocko/comfy_custom_node_payload.py`.
- **comfy-discover**: Live node schemas, installed model category search and owned bindings exist. Limits differ: AR node/model search maximum 200; donor installed search up to1000. Remote Manager catalogs and acquisition are separate gaps. Evidence: `src/agent_rocko/comfy_application_services.py:192-250`.
- **comfy-proxy**: Five arbitrary proxy verbs and WebSocket transport are replaced by typed operation-scoped commands/events. Do not copy unrestricted plugin routes. Live sampling image previews are not implemented by status events. Evidence: `src/agent_rocko/comfy_application_services.py:588-686`.
- **comfy-image**: Composed owned staging validates/pins PNG CAS bytes bound to LoadImage.image and cleans operation-owned staged files. Unlike donor generic multipart image upload, no arbitrary input path is returned. Manual UI submission currently omits input_artifacts. Evidence: `src/agent_rocko/comfy_application_services.py:556-587`, `src/agent_rocko/comfy_api.py:1005`, `src/agent_rocko/comfy_workflow_runtime.py:2190-2225`, `src/agent_rocko/cli.py:1465`.
- **comfy-mask**: Plain PNG LoadImage staging does not implement donor upload/mask semantics or bind a mask to an original image. Evidence: `src/agent_rocko/comfy_application_services.py`, `src/agent_rocko/comfy_api.py:1005`.
- **comfy-preview**: Donor current preview and streaming binary/image previews require operation ownership, bounded buffering and cleanup. Final artifact import is not live sampling preview. Evidence: `src/agent_rocko/comfy_application_services.py`, `src/agent_rocko/comfy_workflow_runtime.py`.
- **comfy-assets**: Inventory and immutable verified model binding exist; donor raw uploads/install-url, arbitrary deletion, catalog install and blueprint/template requirements-to-install need a managed acquisition/ownership workflow. Generic HF downloads are not automatically registered Comfy assets. Evidence: `src/agent_rocko/comfy_application_services.py:192-207`, `src/agent_rocko/model_hub_application_services.py`.
- **comfy-extensions**: Donor install/update/enable/disable/fix/reinstall/uninstall and remote Manager/custom-node catalog are not equivalent to shipping the current reviewed payload. Add reviewed dependency/lifecycle operations, not arbitrary git/pip passthrough. Evidence: `src/agent_rocko/comfy_application_services.py`, `src/agent_rocko/comfy_custom_node_payload.py`.
- **workflow-list**: Revisioned workflow IDs, tags/search and bounded cursor paging replace mutable filenames and offset scans. Raw donor catalog response shape is not promised. Evidence: `src/agent_rocko/comfy_application_services.py:350-397`, `src/agent_rocko/comfy_workflow_catalog.py`.
- **workflow-get**: Saved typed workflow/description/tags are present. Donor built-in template catalog and template requirements are distinct from saved workflows; no blanket template inventory claim. Evidence: `src/agent_rocko/comfy_application_services.py:398-409`.
- **workflow-save**: Save/import and metadata use immutable revisions, expected tokens and typed bindings, not unchecked overwrite. Donor placement_policy metadata (mode, eligible/primary GPUs, reserves, overrides, require_all/allow_cpu) has no AR catalog field. Evidence: `src/agent_rocko/comfy_application_services.py:454-533`, `src/agent_rocko/comfy_workflow_catalog.py:62-109`.
- **workflow-delete**: Expected revision/change-token prevents deleting a newer concurrent edit; durable event history remains, rather than unlinking a donor JSON filename. Evidence: `src/agent_rocko/comfy_application_services.py:505-555`.
- **workflow-analyze**: AR validates graph/node schemas and live model requirements. Donor placement analyzer additionally assigns components and checks GPU reserve, host weight footprint and CPU-offload budgets; AR workflow analyzer has no placement input. Existing staged nodes and process reservations are not that planner. Evidence: `src/agent_rocko/comfy_application_services.py:324-338`, `src/agent_rocko/comfy_workflow_runtime.py:1817-1883`.
- **workflow-run**: Typed bindings and exact revision replace donor heuristic node/title/alias patching; that is a deliberate safer adaptation. AR submit tracks exact operation ownership and outputs. Donor saved or request placement plan is rebuilt/applied before queue; that automatic policy/application is missing. Evidence: `src/agent_rocko/comfy_application_services.py:410-453`, `src/agent_rocko/comfy_application_services.py:556-587`.
- **media-list**: AR uses revision-aware cursor paging, query/family/tag/collection/pinned, newest-first. Donor source/subdir/prefix/prompt_id/since and oldest/name/size sorts are not exact fields on AR media_page. Raw directory scope becomes managed provenance, but useful filters/sorts need disposition. Evidence: `src/agent_rocko/product_application_services.py:733-856`.
- **media-meta**: Tags/collections/notes/pinned are principal-scoped and revision-checked; batch preview/apply replaces per-path mutable sidecars. Clearing curation does not delete content. Evidence: `src/agent_rocko/product_application_services.py:678-856`, `src/agent_rocko/product_application_services.py:999-1030`, `src/agent_rocko/artifact_curation.py`.
- **media-content**: CAS content with bounded binary byte ranges/ETag replaces raw relpaths and donor HEAD/GET media probes. Served metadata comes from artifacts; exact URL/status compatibility is not a requirement. Evidence: `src/agent_rocko/product_application_services.py:697-731`.
- **audio-compose**: Donor joins 2..64 independently trimmed/gained segments with triangular acrossfades, selectable sample rate/16-or24-bit WAV and optional final loudness normalization. AR has no equivalent typed multi-segment audio composition flow; a generic editor/mux action is insufficient. Evidence: `src/agent_rocko/media_audio_application_services.py`, `src/agent_rocko/finished_media_contracts.py`.

No app code, installed files or model state was changed.
