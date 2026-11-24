# Omni Studio UI donor audit for Agent Rocko

Date: 2026-08-29

## Scope and authority

This is a read-only donor audit of the Linux Omni Studio and ComfyUI user
interface at E:/linux/template/app/apps/Omni_Studio. It inventories the donor
navigation, every major creator surface, model and runtime controls, Media
library, Comfy lifecycle and workflow controls, direct-chat surfaces, typed
request variables, progress and cancellation behavior, and the documented
confidence boundaries.

No Omni server, bridge, browser session, Comfy instance, model, download, GPU
task, or inference request was started. No donor source was changed. The
findings below distinguish source wiring from previously documented live
qualification.

The principal UI sources are:

| Source | Physical lines | Purpose |
| --- | ---: | --- |
| server/static/index.html | 132 | Shell, navigation, page mounts, shutdown |
| server/static/app.js | 1,165 | Shared state, API client, polling, tab lifecycle, UI primitives |
| server/static/style.css | 1,382 | Donor theme and layout |
| server/static/tab-ace-step.js | 2,564 | ACE-Step music |
| server/static/tab-audio-lab.js | 2,058 | Stable Audio and CLAP |
| server/static/tab-media.js | 1,526 | Media library and viewer |
| server/static/tab-server.js | 1,014 | Runtime, devices, workers, API access |
| server/static/tab-setup.js | 933 | Home, setup, downloads, token, LoRAs |
| server/static/tab-workflows.js | 829 | Comfy workflow library, analysis, placement, execution |
| server/static/tab-chat.js | 825 | Direct-model session chat |
| server/static/tab-models.js | 788 | General and Comfy model libraries |
| server/static/tab-comfy.js | 760 | Comfy installation, lifecycle, queue |
| server/static/tab-testing.js | 633 | Direct worker loading and one-shot testing |
| server/static/tab-moss.js | 267 | MOSS TTS and sound effects |
| server/static/tab-minimax-music3.js | 146 | MiniMax Music 3 |
| server/static/tab-log.js | 68 | Live gateway log |
| server/static/tab-tts.js | 44 | Planned TTS migration placeholder |

All 15 JavaScript files inspected pass Node syntax checking. This proves
parseability only, not visual behavior or API liveness.

## Executive conclusion

Omni contains a substantial, mostly contract-backed creative control surface.
Its creative parameters and API capabilities should be preserved, but its
current 14-page navigation should not be transplanted into Agent Rocko.

The donor independently owns installation, model loading, runtime state, job
lists, output lists, API credentials, engine lifecycle, and creator controls.
Copying those pages would reproduce the same authority in several places and
would make the unified product harder to understand.

The recommended AR ownership model is:

- Welcome: first-run guidance and readiness only;
- Agent Workspace: the selected CEO or sub-orchestrator's chat, canvas,
  process, artifacts, and controls;
- Create: task-oriented creative workflows with engines underneath;
- Media: the one artifact library and player for every AR producer;
- Models: install, remove, download, load, placement, engines, adapters,
  Comfy assets, and sources;
- Operations: jobs, workers, queues, devices, resources, engines, and logs;
- Settings: preferences, runtime profiles, tokens, API access, storage,
  updates, and compatibility policy.

The donor Chat experience can contribute composer, attachment, session-list,
streaming, and cancellation interaction ideas. Its backend is direct model
inference rather than an agent or orchestrator workspace and must not become
AR's authoritative Chat implementation.

## Disposition legend

- **Preserve**: retain the capability and all meaningful request parameters.
- **Improve**: retain the behavior but repair or redesign the interaction.
- **Unify**: place it under one AR-wide authority shared across donors.
- **Optional**: install or expose it only when selected or in an advanced mode.
- **Compatibility**: retain routes and data behavior behind an AR adapter.
- **Retire**: do not carry the donor implementation or surface forward.

## Navigation and static control census

The donor mounts 14 top-level pages through server/static/index.html:53-110
and dispatches them through server/static/app.js:91-175:

1. Home
2. Chat
3. Media Library
4. Workflows
5. ComfyUI Engine & Queue
6. Voice & TTS
7. Audio Lab
8. ACE-Step Music
9. MiniMax Music 3
10. MOSS
11. Model Library
12. Runtime
13. Testing
14. Logs

There is no implemented Settings page. Settings-like controls are scattered
among Home, Chat, Media, Workflows, Comfy, creator load forms, Models, and
Runtime.

Static source density provides a practical migration-size check:

| Module | App.field calls | Raw button tags | Raw ID attributes |
| --- | ---: | ---: | ---: |
| ACE-Step | 92 | 31 | 31 |
| Audio Lab | 26 | 32 | 48 |
| Chat | 5 | 8 | 20 |
| Comfy | 0 | 13 | 14 |
| Logs | 0 | 1 | 2 |
| Media | 0 | 43 | 60 |
| MiniMax Music 3 | 0 | 6 | 8 |
| Models | 0 | 19 | 7 |
| MOSS | 11 | 7 | 6 |
| Runtime | 5 | 13 | 8 |
| Home and Setup | 0 | 33 | 15 |
| Testing | 9 | 4 | 14 |
| Voice and TTS | 0 | 2 | 0 |
| Workflows | 3 | 21 | 22 |

These are source occurrences, not a simultaneous live-DOM count. Several
forms are dynamically generated or mutually exclusive.

### Selector and handler audit

A conservative static scan found no confirmed missing literal
getElementById target and no inline onclick or onchange method whose named
handler was absent.

Repeated IDs found in source are branch-local rather than confirmed live
collisions:

- ace-step-results appears in four mutually exclusive mode renderers at
  server/static/tab-ace-step.js:1387,1428,1577,1611;
- Audio Lab reuses prompt, negative prompt, duration, sampling, seed, and
  progress IDs across mutually exclusive modes at
  server/static/tab-audio-lab.js:1246-1279,1651-1693,1755-1769,1825-1838;
- m-select-all appears in two mutually exclusive Media toolbar states at
  server/static/tab-media.js:491-516;
- current Setup and unused legacy Setup repeat the HF token, LoRA, and job IDs
  at server/static/tab-setup.js:92-106,114-356.

The shared field renderer supports disabled text, number, select, slider, and
toggle controls, but ignores disabled for textarea and dual-number fields at
server/static/app.js:992-1009. No current critical workflow was proven to
depend on those missing attributes, but the AR component should implement
disabled behavior consistently.

## Priority defects and migration hazards

### 1. Static capability claims overstate working model modalities

The Chat fallback table at server/static/tab-chat.js:70-103 advertises Qwen
audio/video, MiniCPM speech output, AnyGPT multimodality, and Qwen3/Nemotron
audio/video. The confidence matrix states that several of these return 501,
are blocked, or are unverified:

- docs/capability-confidence.md:55-67.

The OmniBridge model lists are similarly static at
comfy_nodes/omni_bridge/client.py:303-308. For example, AnyGPT is listed for
vision even though its current worker path is text-only, and TTS models are
listed despite blocked handlers.

AR must derive capability, installation, runtime readiness, and confidence
from authoritative typed registries. Frontend labels or model descriptions
must never create modality support.

### 2. Standalone model load screens omit the required analysis preview

These screens post directly to /api/workers/spawn:

- server/static/app.js:1107-1127;
- server/static/tab-server.js:699-752;
- server/static/tab-testing.js:480-503.

The backend recalculates placement and hard-stops an invalid plan, so this is
not a backend safety bypass. It is nevertheless a product defect because the
user cannot inspect capacity, CPU spill, device maps, warnings, or blockers
before committing.

The typed contract is:

- server/routers/workers.py:58-77 for placement and spawn fields;
- server/routers/workers.py:238-274 for analyze and spawn recheck;
- docs/omni-model-api.md:7-16,27-67,115-134 for required client behavior.

AR Models must always analyze before a deliberate heavy load, show the exact
plan, require acknowledgement where policy calls for it, then allow Spawn to
recalculate against current resource state.

### 3. Raw Comfy URLs conflict with one public AR port

Comfy and Runtime construct direct instance URLs and links to raw host ports:

- server/static/tab-comfy.js:446-481;
- server/static/tab-server.js:353-405.

The gateway exposes instance-aware HTTP and WebSocket API proxy routes, but
server/proxy.py:1-18,43-67 is a narrow allowlist rather than a complete
reverse proxy for Comfy's native web application. The current native Comfy
frontend therefore cannot simply be placed in an iframe at an existing proxy
path.

AR should expose one public gateway origin while keeping internal Comfy
instances and ports private. Native Comfy requires one of:

- a hardened same-origin static, HTTP API, and WebSocket reverse proxy with
  traversal and token protections; or
- a local-only detachable Comfy window, while remote clients use only AR's
  public ingress.

Browser WebSockets require query-token or token-subprotocol authentication;
they cannot supply X-Omni-Token. See server/routers/comfy.py:1-10.

Runtime also falls back to the internal 8200 address when session information
is absent at server/static/tab-server.js:829. The documented public bridge is
9200 and the internal port is not the user-facing contract:
docs/api-capability-inventory.md:16-20.

### 4. Omni Chat is not an agent or orchestrator implementation

The donor Chat has a three-pane session/thread/settings layout, attachment
support, streaming, and cancellation. Its backend is direct worker inference:

- UI contract: server/static/tab-chat.js:1-18,158-209,485-770;
- routes: server/routers/chat_sessions_routes.py:49-63,102-234;
- store and transcript behavior: server/chat_sessions.py:1-10,22-34,99-211.

Sessions are memory-only, expire after 24 hours idle, are capped at 100
messages, disappear on gateway restart, and flatten roles into a transcript.
They have no orchestrator identity, tools, skills, routing, process, canvas,
durable history, memory policy, artifacts, or resumable operation.

There is also a first-activation bug. TabChat.init renders but does not load
sessions at server/static/tab-chat.js:814-821. App.activateTab suppresses
onActivate during first initialization at server/static/app.js:157-164.
Existing sessions can therefore appear empty until the user leaves and
re-enters Chat.

AR should reuse the good interaction patterns but bind them to each selected
CEO or sub-orchestrator workspace. A direct model console remains useful only
as an optional diagnostic/API surface.

### 5. ACE request controls contain two concrete defects

- The custom output name control is a select containing only Auto at
  server/static/tab-ace-step.js:1149-1157. Although output_name is collected,
  the user cannot enter a custom value.
- ACE calls App.api with a fourth timeout option at
  server/static/tab-ace-step.js:1679,1830. App.api accepts only method, path,
  and body at server/static/app.js:38-62, so the advertised 180-second and
  1,800-second browser timeouts are silently ignored.

AR should use a real optional filename field and one request client whose
timeout and cancellation contract is explicit.

### 6. Audio Lab unnecessarily requires CLAP for ordinary generation

The Generate form disables unless Stable Audio and CLAP are both loaded at
server/static/tab-audio-lab.js:1214-1239,1364-1369, then always calls
/api/audio_lab/generate-ranked at lines 1379-1412.

The backend also has ordinary /api/audio_lab/generate. AR should allow N=1
generation with Stable Audio alone. CLAP should be optional and loaded only
when candidate ranking or explicit scoring is selected.

### 7. Useful backend capabilities have no donor UI

- Comfy has guarded update/install endpoints, while the UI only checks update
  status: server/static/tab-comfy.js:53-100 and
  server/routers/comfy.py:508 onward.
- Media displays notes but cannot edit them:
  server/static/tab-media.js:1234-1315.
- Long-form audio composition is fully typed but unmounted:
  server/routers/outputs.py:981-999,1058-1065.
- Media prune is unmounted:
  server/routers/outputs.py:1285-1304.
- ACE audio analysis is unmounted:
  server/routers/ace_step.py:1348 onward.
- Models omits Comfy upload, exact deletion, custom-node management, and
  Manager-backed installation even though the backend provides them.
- Workflow execution always sends params as an empty object despite backend
  support for parameter overrides:
  server/static/tab-workflows.js:796-807.

### 8. Voice and TTS is an explicit roadmap placeholder

server/static/tab-tts.js:1-44 contains no migrated engine library. It describes
an intended roughly 25-engine catalog, task-first discovery, progressive
controls, one-engine-at-a-time resource policy, comparisons, and one Media
library. Preserve those guardrails when the real TTS donor is integrated, but
retire the placeholder implementation.

## Complete page and feature disposition

### Home and Setup

Current task-first Home is implemented at server/static/tab-setup.js:13-112.
It includes:

- readiness and next-step guidance;
- links to Chat, Workflows, TTS, and Music;
- Models, Runtime, Comfy, and Storage overview;
- missing-default installation;
- Hugging Face access token;
- LoRA search, repository install, installed list, and deletion;
- install activity, phase, messages, warnings, attempts, logs, and cancel.

The unused _renderLegacy at server/static/tab-setup.js:114-363 is an older,
dense duplicate of setup, download, token, LoRA, and job controls.

Disposition:

- **Preserve and improve** the current task-first layout as AR Welcome;
- allow the Welcome tab to be dismissed and restored in Settings;
- **unify** tokens, downloads, LoRAs, storage, and updates under Models and
  Settings;
- **retire** _renderLegacy.

### Models

server/static/tab-models.js:127-320 provides two views.

General models:

- Omni base packages and weight variants;
- Audio Lab Stable Audio, CLAP, and VAE assets;
- ACE DiT, LM, and VAE assets;
- installed general-purpose LoRAs.

Comfy models:

- lazy optional template requirement catalog;
- installed/missing/downloadable/needs-link states;
- search and folder/category filter;
- batch limit from 1 to 2,000;
- up to three concurrent transfers;
- direct Hugging Face/Xet URL and optional filename;
- Comfy filesystem model inventory;
- download jobs.

The install mapping at server/static/tab-models.js:527-577 is:

| Asset | Route | Body |
| --- | --- | --- |
| Stable Audio | POST /api/audio_lab/install-model | variant_id |
| CLAP | POST /api/audio_lab/install-clap | variant_id |
| Audio VAE | POST /api/audio_lab/install-vae | variant_id |
| ACE DiT | POST /api/ace_step/install-model | variant_id |
| ACE LM | POST /api/ace_step/install-lm | variant_id |
| ACE VAE | POST /api/ace_step/install-vae | variant_id |

Comfy batch and direct installs are at
server/static/tab-models.js:579-683.

Gaps:

- download jobs appear only in the Comfy view;
- install controls are duplicated on engine pages;
- there is no unified load/admission screen;
- standalone models have no uninstall UI;
- Models omits Comfy upload, exact deletion, and custom-node management;
- specialized ACE LoRA installation remains on the ACE page;
- installed and ready-to-load states are shown, but running and loaded
  component state is owned elsewhere.

Disposition:

- **unify** as AR Models with Library, Installed, Downloads, Load & Placement,
  Engines, Adapters, Comfy Assets, and Sources;
- provide exact removal with shared-storage impact preview;
- keep creator pages limited to current engine/model state and a Manage link.

### Workflows

server/static/tab-workflows.js:131-365 includes:

- task/process guidance;
- saved workflow library;
- import and raw JSON;
- native template search;
- requirement analysis;
- dependency downloads and verified requirement reports;
- component override resolution;
- saved placement policy;
- run, plan, check, inspect JSON, and delete.

Placement controls at lines 232-267 expose:

- mode: single, auto, or manual;
- preferred or primary stable GPU;
- reserve_mb;
- eligible_devices;
- component overrides;
- require_all.

Requests:

- POST /api/workflows/analyze with workflow, filename, instance_id, placement:
  server/static/tab-workflows.js:520-557;
- PUT workflow metadata for placement policy: lines 576-590;
- POST inline analysis: lines 593-600;
- POST /api/workflows/run for an inline workflow: lines 782-793;
- POST /api/workflows/{filename}/run for a saved workflow: lines 796-807.

The donor correctly plans and confirms before running. It does not generate a
task-friendly parameter form from workflow inputs, always sends params as an
empty object for saved execution, and does not link the queued request to live
progress, previews, or result artifacts.

Disposition:

- **preserve** analyze-before-run and exact placement policy;
- **improve and unify** ordinary use under Create > Image & Video >
  Workflows;
- retain raw JSON, manual placement, and component overrides under Advanced
  or Expert;
- allow the native Comfy canvas to detach without becoming a separate AR
  application.

### ComfyUI Engine and Queue

server/static/tab-comfy.js:376-514 exposes:

- installation status and update check;
- device selection and GPU pool;
- VRAM mode;
- precision;
- dynamic startup options;
- start, stop, and stop-all;
- instance state, logs, raw port, and native UI link;
- execution instance selection;
- queue and job state;
- per-job cancel, cancel-all, queue clear, unload models, and free memory;
- installed OmniBridge node inventory.

The UI obtains dynamic startup descriptors from /api/comfy/start-options at
server/static/tab-comfy.js:103-110. The start request at lines 670-703 carries:

- device;
- vram_mode;
- precision;
- preview_method;
- disable_pinned_memory;
- startup_options;
- gpu_pool.

Dynamic startup families in server/comfy_startup.py:18-273 are:

| Family | Request keys |
| --- | --- |
| Memory and cache | cache_policy, reserve_vram, async_offload, dynamic_vram, mmap_mode, disable_smart_memory |
| Component precision | unet_precision, vae_precision, text_encoder_precision, cpu_vae, fp16_intermediates, supports_fp8_compute |
| Attention and performance | attention, cuda_malloc, attention_upcast, disable_xformers, enable_triton_backend, force_channels_last, force_non_blocking, fast, deterministic |
| Server behavior | preview_size, max_upload_size, hashing, manager_ui, verbose, disable_metadata, disable_all_custom_nodes, disable_api_nodes, multi_user, enable_assets, compress_responses |

Queue/job requests are instance-aware through
/api/comfy/{instance_id}/proxy/... at server/static/tab-comfy.js:534-667.

Gaps:

- update is checked but not applied;
- the native UI opens a raw internal port;
- no complete native UI reverse proxy exists;
- generation percentage and preview streaming are not mounted;
- queue acceptance is visually close to success even though it is not output
  completion;
- lifecycle and queue controls are duplicated in Runtime.

Disposition:

- **unify** lifecycle and queue under Operations > Engines;
- move startup profiles to Settings > Engines > ComfyUI;
- move weights, custom nodes, and assets to Models;
- expose ordinary workflow use in Create;
- treat each internal instance as distinct while keeping one public AR
  gateway.

### Media Library

server/static/tab-media.js:227-370 supports:

- source: output, input, temp, and omni;
- kind: image, video, audio, data, and other;
- prefix, date, prompt_id, tag, collection, and pinned filters;
- sorting;
- grid/list views;
- manual and automatic refresh;
- autoplay.

Selection and bulk actions at lines 483-833 include:

- select, clear, and select all;
- pin and unpin;
- tags and collections;
- ZIP download;
- delete.

The viewer at lines 884-1315 includes:

- image zoom, pan, and rotation;
- native video controls;
- play, stop, one-frame step, time display, and scrub;
- mute, volume, playback rate from 0.25x to 2x, and loop;
- picture-in-picture and fullscreen;
- pin, tags, collections, information, download, and delete;
- provenance, metadata, related files, and notes;
- previous and next navigation.

Backend-only capabilities that should be mounted:

- notes editing through the output metadata contract;
- long-form audio composition at server/routers/outputs.py:981-1065 with
  segments carrying path, kind, start_s, end_s, gain_db, and label plus
  crossfade_s, sample_rate, bit_depth, loudness_normalize, target_lufs,
  true_peak_db, cpu_threads, and title;
- storage prune at server/routers/outputs.py:1285-1304.

Scaling gaps:

- the list request is fixed at limit 500;
- there is no pagination or virtualization;
- multi-file pin, tag, collection, and delete actions issue sequential
  per-file requests;
- browser-held item state will grow with the collection;
- the Omni source label says TTS/STT although Audio Lab, ACE, MOSS, and
  MiniMax also produce media.

Disposition:

- **preserve, improve, and unify** as the one AR Media authority;
- use stable artifact IDs and producer, project, agent, workflow, and job
  lineage;
- add pagination or cursoring, virtualization, and true batch endpoints;
- make notes editable;
- integrate VME project media and deliverables without creating another
  library.

### Audio Lab

The modes are Generate, A2A, Inpaint, Unconditional, VAE, and Score.

Worker and model operations at server/static/tab-audio-lab.js:141-1150 cover:

- model, CLAP, VAE, and custom asset install/delete;
- download job polling;
- worker selection and start;
- model load and unload;
- sampler discovery.

Load request:

- sa_variant;
- clap_variant;
- vae_variant;
- worker_id;
- backend additionally supports device.

Generate at server/static/tab-audio-lab.js:1211-1412:

- prompt;
- negative_prompt;
- duration_s;
- steps;
- cfg_scale;
- sigma_min;
- sigma_max;
- sampler;
- seed;
- ranked candidate count n;
- score_prompt;
- route: POST /api/audio_lab/generate-ranked.

Audio-to-audio at lines 1745-1810 adds:

- init_audio_base64;
- backend also supports init_audio_url and init_sample_rate;
- init_noise_level;
- route: POST /api/audio_lab/a2a.

Inpaint at lines 1813-1868 adds:

- init audio;
- mask_start_s;
- mask_end_s;
- route: POST /api/audio_lab/inpaint.

The current implementation is explicitly regenerate-plus-crossfade-splice,
not native latent inpaint: server/static/tab-audio-lab.js:1820-1821.

Unconditional generation at lines 1871-1899 uses duration, steps, sigmas,
sampler, and seed without CFG through POST /api/audio_lab/uncond.

VAE operations at lines 1902-1986 provide reconstruct, encode to a downloaded
latent file, and latent decode through:

- POST /api/audio_lab/vae/reconstruct;
- POST /api/audio_lab/vae/encode;
- POST /api/audio_lab/vae/decode.

CLAP Score at lines 1989-2056 carries text and audio through
POST /api/audio_lab/score.

The UI accepts uploads, fetches them in the browser, and converts them to
base64. The backend also accepts server URLs. AR should pass stable internal
Media artifact references to avoid browser fetch, base64 expansion, duplicate
copies, and unnecessary gateway memory.

Progress polls /api/audio_lab/progress every 1.5 seconds at lines 1529-1549.
Cancel calls /api/audio_lab/cancel and explicitly finishes the current
diffusion step before stopping at lines 1558-1573.

Disposition:

- **preserve** every generation and transform parameter;
- **improve and unify** under Create > Sound or Music;
- provide Basic presets with Advanced controls collapsed;
- load CLAP only for ranking/scoring;
- move install and load ownership to Models and Operations;
- send all results to Media with exact provenance.

### ACE-Step

ACE exposes 17 sibling sub-tabs at server/static/tab-ace-step.js:29-47:

Generate, Simple, Planner, A2A, Repaint, Edit, Extend, Cover, Extract, Lego,
Complete, Vocal-to-BGM, Lyric-to-Vocal, Text-to-Samples, Jobs, Outputs, and
Install. Outputs is only an alias of Jobs at lines 2131-2135.

#### Load and adapter controls

The load modal at lines 447-597 maps:

- model_variant;
- lm_variant;
- vae_variant;
- bf16;
- cpu_offload;
- int8;
- torch_compile;
- device;
- lm_device;
- lm_backend, with pt and vLLM choices.

LoRA attach/detach at lines 294-381 maps:

- installed pack or adapter file;
- adapter name;
- multiplier from 0 to 2;
- attach and detach routes.

#### Shared song-generation fields

The shared form is built at lines 826-1165 and mapped into the request at
lines 1183-1263.

Content:

- prompt;
- lyrics;
- negative_prompt.

Song structure:

- duration_s;
- bpm;
- keyscale;
- timesignature;
- vocal_language.

Sampling and solver:

- steps;
- cfg_scale;
- shift;
- scheduler;
- infer_method;
- use_adg;
- thinking;
- velocity_norm_threshold;
- velocity_ema_factor.

Guidance interval:

- guidance_interval start and end.

Dual-channel wavelet conditioning:

- dcw_enabled;
- dcw_mode;
- dcw_wavelet;
- dcw_scaler;
- dcw_high_scaler.

Language model:

- lm_temperature;
- lm_cfg_scale;
- lm_top_k;
- lm_top_p;
- use_constrained_decoding;
- use_cot_caption;
- use_cot_metas;
- use_cot_language;
- use_cot_lyrics.

Output:

- enable_normalization;
- normalization_db;
- fade_in_s;
- fade_out_s;
- batch_size;
- random or fixed seed;
- bf16;
- overlapped_decode;
- timesteps;
- output_name;
- audio_codes.

Style reference at lines 774-805:

- reference_audio_base64 or reference_audio_url;
- audio_cover_strength;
- cover_noise_strength.

Ranked Generate at lines 1393-1428 and 1750-1761 adds:

- n;
- score_with_clap;
- score_prompt.

#### Planner and transformation modes

Planner at lines 1266-1357 provides:

- Create Sample: query, instrumental, language, LM temperature, top-k, top-p;
- Format Sample: caption, lyrics, BPM, key, time signature, language,
  duration, LM temperature;
- Understand Music: audio_codes and LM temperature.

Simple at lines 1360-1387 uses a short query, instrumental flag, style
reference, and the shared advanced controls.

Source-audio modes at lines 1442-1812 use init_audio_base64 or init_audio_url:

| Mode | Additional request fields |
| --- | --- |
| A2A | init noise level |
| Repaint | mask start and end |
| Edit | edit_mode, source_prompt, source_lyrics |
| Extend | extend_mode, extend_duration_s |
| Extract | track_name |
| Lego | track_name |
| Complete | track_names |
| Cover | cover/reference strengths |
| Vocal-to-BGM | optional style hint |

Lyric-to-Vocal and Text-to-Samples at lines 1580-1611 require their
specialized LoRA packs and share the common generation contract.

Progress polls /api/ace_step/progress at lines 1856-1875. Cancellation posts
to /api/ace_step/cancel at lines 1844-1850. Job and output lookup/delete are at
lines 2024-2128. Install and custom asset controls are at lines 2141-2540.

Backend-only ACE analysis should become a Media audio inspector action:
server/routers/ace_step.py:1348 onward.

Disposition:

- **preserve** all request fields and model-specific bounds;
- **improve** into task tiles rather than 17 equal tabs;
- make Simple and Generate the default Music experiences;
- group transformations and stem operations;
- keep Planner, codes, raw schedules, DCW, LM rewriting, and advanced
  placement under Expert;
- move Jobs to the global Job Center, Outputs to Media, and Install/Load to
  Models and Operations;
- fix output_name and request timeout behavior.

### MiniMax Music 3

server/static/tab-minimax-music3.js:15-65 exposes:

- install;
- runtime and device;
- CPU offload and CPU memory budget;
- load and unload;
- prompt;
- lyrics;
- duration from 1 to 360 seconds;
- seed;
- generate and cancel.

Load request at lines 90-103:

- model_variant fixed to official-diffusers;
- device;
- bf16 fixed true;
- cpu_offload;
- cpu_memory_mb;
- reserve_mb fixed at 1,024.

Generation at lines 114-135:

- prompt;
- lyrics;
- duration_s;
- seed;
- autospawn false.

Cancel at lines 138-145 unloads the engine. There is no percentage, job
history, result history, or distinct cancel scope in the page. MiniMax is not
graded in the current capability-confidence matrix, so source wiring exists
but live qualification remains uncertain.

Disposition:

- **optional** engine under Create > Music;
- move install and load to Models/Operations;
- show license and hardware requirements before installation;
- give it the shared Job Center rather than a local busy label.

### MOSS

server/static/tab-moss.js provides two creator surfaces.

TTS fields at lines 142-155 and request at lines 220-242:

- text;
- language;
- seed;
- max_new_frames from 1 to 7,500;
- temperature from 0.1 to 3;
- response_format fixed to wav;
- route: POST /api/tts/moss_tts.

The generic TTS contract also supports voice, speed, autospawn, device, and
model_params at server/routers/audio.py:223-234. The loader has additional
expert values top_p, top_k, repetition_penalty, and codec_chunk_frames at
server/moss_tts_loaders.py:205-251.

Sound-effect fields at lines 173-187 and request at lines 245-265:

- prompt;
- duration up to 30 seconds;
- steps up to 200;
- cfg up to 20;
- sigma shift up to 20;
- seed;
- route: POST /api/moss/sfx.

The backend also supports negative_prompt, autospawn, and device at
server/routers/moss.py:32-85.

Both surfaces provide only a local busy label; neither exposes percentage or
cancel.

Disposition:

- **preserve and unify** MOSS TTS under Create > Voice;
- **preserve and unify** MOSS SFX under Create > Sound Effects;
- preserve expert request keys through schema-driven progressive disclosure;
- represent its special dependency/runtime boundary as an optional
  compatibility pack rather than a separate donor application.

### Voice and TTS placeholder

server/static/tab-tts.js:1-44 contains roadmap copy and links to MOSS and Audio
Lab. Its design guardrails are useful:

- task-first discovery;
- progressive engine controls;
- explicit engine lifetime;
- comparison of candidates;
- one output library.

Disposition:

- **preserve** the guardrails;
- **retire** the placeholder module;
- replace it with the authoritative full TTS donor integration.

### Direct Chat

server/static/tab-chat.js:158-209 provides:

- session list;
- center thread;
- composer;
- image, audio, and video attachments;
- model prerequisite/start action;
- side settings.

Settings at lines 485-570:

- model for the next session;
- system prompt;
- temperature;
- top_p;
- max_new_tokens.

The message request at lines 656-770 carries:

- content;
- image;
- audio;
- video;
- max_new_tokens;
- temperature;
- top_p.

The stream emits job ID, delta, done, error, and cancelled events. Browser
abort is paired with POST /api/chat/{model}/cancel/{job_id}.

Disposition:

- **preserve and improve** session-list, composer, attachment, streaming, and
  abort interaction patterns;
- **retire** this direct-model session store as AR's main Chat backend;
- bind one reusable Chat component to each selected orchestrator workspace;
- preserve direct model chat only in Models > Diagnostics or API Playground.

### Runtime and remote API

server/static/tab-server.js:65-527 includes:

- device gauges;
- readiness pipeline;
- worker status, logs, exact kill, and kill-all;
- Comfy status, logs, exact stop, and stop-all;
- standalone worker spawn.

The donor worker form exposes:

- model;
- device;
- installed variant;
- LoRA;
- precision.

The typed backend additionally supports:

- placement mode: single, auto, manual;
- eligible_devices;
- primary_device;
- reserve_mb;
- device_reserve_mb;
- max_memory_mb;
- require_all;
- allow_cpu;
- cpu_memory_mb;
- device_map.

API access at server/static/tab-server.js:823-918 presents:

- POST /v1/chat/completions;
- POST /v1/completions;
- POST /v1/audio/speech;
- POST /v1/audio/transcriptions;
- GET /v1/models;
- model aliases;
- current auth mode;
- a Python client example.

Key creation/list/revocation at lines 921-1000 uses scopes admin, read,
generate, and manage.

Disposition:

- **unify** load and placement under Models;
- **unify** devices, workers, resource use, and engine lifecycle under
  Operations;
- **unify** base URL, listen policy, authentication, aliases, and keys under
  Settings > API & Remote Access;
- **preserve as compatibility** the /api and OpenAI-compatible /v1 contracts
  behind AR's single public ingress.

### Testing

Testing is explicitly a one-shot console rather than a conversation:
server/static/tab-testing.js:1-7,313-383.

It can:

- select a model, variant, device, and precision;
- directly spawn a standalone model worker;
- load Stable Audio, CLAP, and an Audio VAE;
- load ACE DiT, LM, and VAE;
- send one prompt with temperature, top_p, max_new_tokens, and optional image,
  audio, or video to /api/chat/{model};
- inspect the raw response.

The file inputs are shown for every model without reliable capability gating,
and the worker spawn skips user-visible analysis.

Disposition:

- **optional and compatibility-only** under Developer > Direct Model Console
  or API Playground;
- use the authoritative capability registry and analyze-before-spawn;
- **retire** it as a top-level product page.

### Logs

server/static/tab-log.js:1-68 is a small live log viewer with auto-scroll and
clear. Global log SSE handling and the 500-record in-browser cap are at
server/static/app.js:324-349.

Disposition:

- **preserve and unify** under Operations > Logs;
- use AR's durable structured log files, correlation IDs, filters, search,
  export, and retention rather than making this 500-line buffer authoritative.

## Classification of every chat-like surface

### Omni Chat UI: direct-model conversation

This is a real multi-turn-looking UI but not an agent harness. It calls the
memory-only direct worker session router. Reuse its interaction concepts in
the AR master CEO and sub-orchestrator workspaces, but do not migrate its
session identity or transcript store.

### Testing: single-shot direct inference

This is not a conversation. It is a raw worker diagnostic and belongs only in
Developer/Diagnostics.

### Comfy OmniChat and related OmniBridge nodes

These are workflow utility nodes, not chat windows:

- comfy_nodes/omni_bridge/nodes/omni_chat.py:6-33;
- comfy_nodes/omni_bridge/nodes/omni_describe.py:6-37;
- comfy_nodes/omni_bridge/client.py:214-240.

OmniChat is stateless text-to-text with model, prompt, max_new_tokens,
temperature, and top_p. The client calls
/api/chat/{model}?autospawn=true. Describe and Transcribe similarly bridge
media into direct inference.

Disposition:

- **preserve as compatibility** nodes against the unified direct-inference
  API;
- do not silently give them orchestrator semantics;
- add a separate explicitly named AR Agent or Orchestrator node later when a
  workflow truly needs an agent run;
- replace their static model lists with capability discovery.

No additional Omni chat window was found.

## Progress, spinner, cancel, and job behavior

The donor has several unrelated progress systems:

| Area | Current behavior | Migration requirement |
| --- | --- | --- |
| Setup and Models | Background jobs, phase/message, progress when known, warnings, attempts, logs, cancel | Preserve in one Job Center |
| Audio Lab | 1.5-second progress polling, percentage, Cancel | Preserve exact job/worker scope |
| ACE-Step | Progress polling, percentage, Cancel, job history | Preserve, remove duplicate Jobs tab |
| Chat | SSE token deltas, browser Abort, server job cancel | Preserve streaming and exact cancellation |
| Comfy | start pending, queue/jobs, per-job cancel, cancel-all, clear, free memory | Preserve instance and job identity; add previews/result link |
| Workflows | analyze/confirm then queued toast | Link queue receipt to durable job and result |
| MiniMax | busy label; Cancel unloads engine | Separate inference cancel from engine unload |
| MOSS | busy label only | Add shared job/cancel contract where backend permits |
| Media | loading dot | Use request/job state without blocking the library |
| Logs | SSE connection/reconnect badge | Preserve with durable backing |

Global donor polling runs jobs every five seconds, general state every eight
seconds, and devices every 15 seconds at server/static/app.js:671-703. Comfy
also throttles queue refresh while Audio Lab and ACE independently poll
progress. Copying these loops into AR would create duplicate requests,
invisible-tab work, rerender churn, and inconsistent cancellation.

AR should expose one event/job contract:

queued -> starting -> running -> cancelling -> completed, failed, or cancelled.

Every job should have:

- stable job and correlation IDs;
- owning agent, project, workflow, engine, and instance;
- honest determinate or indeterminate progress;
- phase and message;
- structured logs;
- exact cancel scope;
- retry policy;
- output artifact link;
- cleanup and resource-release receipt.

Polling must be visibility-aware and bounded. Prefer an event stream with
snapshot recovery rather than independent page timers.

## Performance, resource, and memory gates

The migration must preserve the donor's resource safety while removing
duplicated work.

### No-weight analysis before load

Standalone worker and Comfy workflow analysis are designed not to load model
weights:

- docs/omni-model-api.md:7-16;
- docs/comfy-api.md:23-38.

Use these paths for previews. Do not turn discovery, status, model browsing,
or form rendering into autospawn.

### Distinguish installed, running, loaded, and producing

For audio, /status means installed assets while /state means a running worker
and loaded components: docs/audio-api.md:73-92. AR must not collapse:

- available in registry;
- installed on disk;
- runtime compatibility ready;
- process running;
- weights loaded;
- job accepted;
- output completed and verified.

### Comfy process visibility and placement

Starting Comfy does not itself load a model, but its visible GPU pool is fixed
at process startup and can require restart when placement policy changes:
docs/comfy-api.md:94-115. Analyze before run and allow the run route to
recalculate: docs/comfy-api.md:142-155.

Queue acceptance is not proof of output completion:
docs/comfy-api.md:193-197. AR should not mark a creative operation complete
until output and artifact registration succeed.

### Preserve runtime isolation

The confidence record documents a gateway reserve, workload child limit,
scoped cache release, and placement/reclaim lock:
docs/capability-confidence.md:39-40. AR must keep the gateway responsive while
heavy optional engines live in the bounded workload area.

Load plans should show:

- current free VRAM rather than total VRAM alone;
- foreign compute use;
- per-device reserve;
- CPU memory budget and spill;
- host/cgroup pressure;
- compatibility blockers;
- cleanup expectations.

### Avoid internal base64 copies

Audio Lab, ACE, Chat, and Testing commonly send browser-held base64 media.
For AR-internal operations, use stable Media artifact references or bounded
streaming materialization. Base64 expands payload size and creates copies in
the browser, request body, gateway, and worker.

Remote clients may continue using supported base64 or upload contracts for
compatibility.

### Avoid duplicated catalogs and storage

The same asset must have one canonical installation record even when it is
usable by TTS, Omni, Comfy, or VME. Shared compatible Python packages and model
files should be reused; special compatibility packs remain explicit and
optional. Do not duplicate an engine merely to give a creator page its own
install button.

### Bounded browsing and bulk operations

Replace Media's fixed 500-item list and sequential per-file mutations with
cursor pagination, virtualization, and true bounded batch endpoints.
Long-running ZIP, prune, composition, and downloads belong in the Job Center.

### Exact cleanup

Cancel, unload, stop, and whole-product shutdown are distinct scopes. The AR
whole-product Stop must terminate all AR-owned child processes, while a
creator Cancel must not indiscriminately unload unrelated engines unless the
contract explicitly requires it.

## Recommended AR information architecture

### Top-level navigation

- Welcome
- Agent Workspace
- Create
- Media
- Models
- Operations
- Settings

Welcome is dismissible and restorable from Settings.

Agent Workspace is scoped to the selected master CEO or sub-orchestrator. Each
orchestrator owns its own chat, canvas, process, artifacts, memory view, tools,
and resumable operation rather than sharing one global donor session.

### Create task navigation

Create should use local task navigation, not one global tab per engine:

- Studio or task launcher;
- Image & Video;
- Voice & Speech;
- Music;
- Sound & SFX;
- Audio Edit & Finish;
- Video Edit;
- Workflows and Builder.

Engine selection is subordinate to the task. Basic, Advanced, and Expert
tiers preserve the full donor request contract without overwhelming the
default view. Saved presets retain all hidden expert values explicitly.

Suggested task mapping:

| Donor surface | AR Create destination |
| --- | --- |
| Comfy workflows | Image & Video > Workflows |
| Native Comfy canvas | Image & Video > Advanced canvas, detachable |
| Full TTS donor and MOSS TTS | Voice & Speech |
| ACE-Step and MiniMax | Music |
| Stable Audio and MOSS-SFX | Sound & SFX |
| VAE, audio composition, finishing | Audio Edit & Finish |
| VME | Video Edit, detachable |

### Models

Recommended subviews:

- Library;
- Installed;
- Downloads;
- Load & Placement;
- Engines;
- Adapters;
- Comfy Assets;
- Sources and Tokens.

Creator pages show loaded state and a Manage link, not duplicate installers.

### Media

Media is the one artifact authority for:

- orchestrator outputs;
- direct model results;
- TTS, music, SFX, image, and video generation;
- Comfy workflows;
- VME projects and exports;
- uploaded references and intermediate assets.

Stable artifact IDs should carry producer, agent, project, workflow, job,
prompt, model, engine, parameters, and provenance.

### Operations

Recommended subviews:

- Overview;
- Job Center;
- Workers and Engines;
- Devices and Resources;
- Queues;
- Logs and Diagnostics;
- approvals or operational inbox where applicable.

### Settings groups

- General and Welcome visibility;
- Appearance, theme, and accessibility;
- Agents, routing, and provider defaults;
- Models, storage, download sources, and access tokens;
- Creative defaults by task and engine;
- Engine/runtime profiles, including Comfy startup profiles;
- Media library, retention, cache, and prune policy;
- API & Remote Access, authentication, aliases, keys, and listen policy;
- Updates and optional components;
- Diagnostics and log retention;
- Advanced compatibility packs.

Per-job generation sliders do not belong in global Settings.

## Contract-driven UI requirement

Every migrated control should be registered with:

- control_id;
- capability_id;
- scope;
- request field or wire name;
- type;
- bounds;
- units;
- enum source;
- default source;
- visible_when;
- required_when;
- route or operation;
- artifact input and output role;
- Basic, Advanced, or Expert tier.

Typed backend schemas and capability/confidence registries are authoritative.
Frontend copies of model capabilities, engine defaults, or supported
modalities are not.

## Final preserve, improve, unify, optional, compatibility, retire matrix

### Preserve

- task-first Home concept;
- every meaningful Audio Lab, ACE, MOSS, MiniMax, Comfy, and workflow request
  parameter;
- workflow analyze-before-run;
- Media viewer and provenance concepts;
- exact lifecycle, cancellation, shutdown, and cleanup behavior;
- remote /api and /v1 service flexibility;
- OmniBridge utility nodes where their current semantics remain valid.

### Improve

- capability-driven controls and readiness;
- durable orchestrator workspaces instead of memory-only direct sessions;
- unified Job Center and structured logs;
- Media pagination, batching, note editing, composition, and prune;
- model analyze/admission UI and exact removal;
- schema-generated workflow parameter forms;
- same-origin Comfy access or safe local detachable behavior;
- ACE filename and timeout handling;
- Audio Lab's optional CLAP ranking.

### Unify

- installation, downloads, removal, and placement in Models;
- jobs, workers, resources, engines, queues, and logs in Operations;
- all outputs and references in Media;
- tokens, keys, auth, aliases, runtime profiles, storage, and updates in
  Settings;
- creative engines under task-oriented Create workspaces.

### Optional

- MiniMax Music 3;
- MOSS and other special runtime compatibility packs;
- CLAP candidate ranking;
- expert Comfy startup flags;
- raw workflow JSON and manual placement;
- direct model console and developer diagnostics.

### Compatibility

- existing /api routes;
- OpenAI-compatible /v1 routes;
- current Media references during migration;
- stateless OmniBridge chat/describe/transcribe/TTS nodes;
- engine-specific advanced fields that remote clients already use.

### Retire

- the donor navigation shell as AR navigation;
- duplicate engine Install, Jobs, Outputs, Runtime, and Logs pages;
- direct-model Chat as AR's primary Chat;
- top-level Testing;
- Voice and TTS placeholder implementation;
- unused Setup _renderLegacy;
- raw public Comfy ports;
- stale frontend capability tables;
- separate public Omni application port after AR ingress owns the service.

## Confidence and verification limits

The API inventory explicitly describes itself as source-level, with typed
router models authoritative:
docs/api-capability-inventory.md:3-7. Broad /api/capabilities labels do not
establish production readiness: lines 54-58.

The previous audit behind that inventory did not receive a live bridge
response and did not start Comfy or load models:
docs/api-capability-inventory.md:473-481.

Production confidence requires discoverability, typed contracts, regression
coverage, live loading, bounded inference, output verification, and cleanup:
docs/capability-confidence.md:7-27.

Relevant documented grades include:

- Comfy lifecycle and assets: B;
- workflow analysis: A;
- Comfy placement and execution: B;
- gateway lifecycle/shutdown: A;
- frontend recovery: B, with visual fault injection still unverified;
- Media artifact integrity: B;
- ACE 2B Turbo: A;
- Stable Audio Open Small and 1.0: A;
- MOSS-SFX: A;
- MOSS-TTS: B;
- selected Qwen and MiniCPM text/image/audio paths: A;
- several advertised Qwen, MiniCPM TTS, Moshi, AnyGPT, Qwen3, and Nemotron
  paths: C or D.

See docs/capability-confidence.md:33-67 for exact scope. MiniMax Music 3 does
not have a current grade there. MOSS-TTS also has conflicting historical
wording between the confidence matrix and parts of docs/audio-api.md, so AR
must query live readiness and must not hard-code a Ready badge from either
document alone.

The route-inventory regression at tests/test_api_inventory.py:16-26 checks
that registered paths appear in documentation; it does not validate method,
schema, semantics, liveness, or visual wiring.

Consequently:

- this document is authoritative for donor UI migration coverage;
- it is not a claim that every visible control was browser-tested;
- source-wired means a call and matching contract were found;
- previously live-qualified means the named confidence entry records bounded
  evidence;
- GPU and heavyweight model qualification remains deferred until the unified
  AR integration is ready for that test phase.
