# Creative Engines

> Observed live by Agent Rocko on 2026-12-11 (read-only checks) and **2026-12-17 (live GPU ComfyUI startup, live ACE-Step 1.5 Turbo music generation, live `FLUX.2 Klein 4B` `1280×720` image generation in `4.45 s` warm, live TTS gateway startup, and live VME H.264 + AAC MP4 promo video renders)**. Every step below was run live and its receipt checked.

| Engine | Tool and arguments | Observed result |
|---|---|---|
| Speech/TTS | `application.tts.manage.observe` · `{"payload":{"action":"setup_status"}}` | HTTP 503, `tts.runtime_unavailable`. The private TTS runtime reported it was not ready. The error explicitly confirmed that the read did not start the gateway or load a model. terminal event `d05fc61f2196ce02f10f3b06f4ae473930be171e694d624ba52cd428f04bb21c` |
| Speech/TTS | `application.tts.manage.observe` · `{"payload":{"action":"diagnostics"}}` | HTTP 200. The gateway was stopped and the response reported `available: false` and `reason: "runtime_not_ready"`. The read left the gateway stopped. See the exact response below. |
| ComfyUI | `application.comfy.manage.observe` · `{"payload":{"action":"supervisor_status"}}` | HTTP 200. No supervisors were listed. The worker inventory contained five stopped records, each with `cleanup_verified: true`, and `has_more: false`. `sha256:085ab9e0b801a6b53bb69d981434c4b243c7ae405fab2c5a872014161fabe4da` |
| ComfyUI | `application.comfy.manage.observe` · `{"payload":{"action":"model_assets"}}` | HTTP 200. Returned 18 categories, 6 available Hub files, and 4 present bindings. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"runtime_status"}}` | HTTP 400, `omni.invalid_request`, with the message `engine_id is required`. Use `catalog` to find an engine ID, then pass it to `runtime_status`. Use `worker_list` for the worker inventory without an engine ID. terminal event `6ee17f712e762420c708ac97f72102420abbb97ac25e1d1aefeb0c99c5fd0132` |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"catalog"}}` | Listed 13 engine IDs, including `ace_step`. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"runtime_status","engine_id":"ace_step"}}` | HTTP 200. Reported `component_status: "absent"`, zero workers, and no model loaded. |
| Omni | `application.omni.manage.observe` · `{"payload":{"action":"worker_list"}}` | HTTP 200. The worker inventory was empty and the reported maximum was 32. An empty inventory establishes only what the call listed. `sha256:df4fe4adf7d4f588979dcf5e5df5fc8f274ead6f9d88292a72a5541afb748b39` |
| Video/VME | `application.vme.projects.observe` · `{"payload":{"action":"list"}}` | HTTP 200. Five project records came back, one current and four named, with `truncated: false`. `sha256:5b4aae1a1be36e0518b1084653fe9952f487b5adedb7ec5473f04c8f7f4442dd` |
| Video/VME | `application.vme.render.observe` · `{"payload":{"action":"capabilities"}}` | HTTP 200. Reported `available: true`, `accepting: true`, `admitted_capacity: 4`, `blockers: []`, and (since `2ee4f31`) read-only `actions: ["capabilities", "analyze", "operation", "events"]` with `asynchronous_submit: true` and `poll_action: "operation"`. |
| Media Finish | `application.media.finish.observe` · `{"payload":{"action":"capabilities"}}` | HTTP 200. Reported `available: true`, `blockers: []`, and 9 finishing modes. |

Tool discovery used `tool.catalog_page` queries `tts`, `comfy`, `omni`, and `vme`, followed by `tool.schema` for each projection above. Published request examples covered Speech `setup_status`, Omni `worker_list`, and VME project `list`. The example lookups for ComfyUI `supervisor_status`, Omni `runtime_status`, and VME render `capabilities` returned no match.

## Speech/TTS diagnostics

After the diagnostics fix was deployed, `application.tts.manage.observe` returned HTTP 200 with the following response body for a stopped runtime.

```json
{
  "private_fields_redacted": 0,
  "upstream": {
    "available": false,
    "managed_start_on_load": true,
    "message": "The private TTS runtime is not ready. Use tts.manage action connect to start the installed gateway without loading weights, then inspect status/workers. If no suitable model is ready, review and execute tts.manage action load, then observe readiness before synthesis. This read did not start the gateway or load any model.",
    "next_step": {
      "action": "connect",
      "covered": false,
      "tool_id": "application.tts.manage"
    },
    "reason": "runtime_not_ready",
    "runtime_state": "stopped"
  }
}
```

The `next_step` describes a separate action. This check only ran `diagnostics`. The earlier `setup_status` result above is retained as observed.

Receipt artifact `sha256:47978352b7e43acb532bd285820fedfc716dcc11b9686e10a14c538ee5052917`.

## Live GPU & Creative Execution (proven 2026-12-17)

### 1. Live ACE-Step 1.5 Turbo Music + VME H.264/AAC Promo Render (Proven End-to-End)
- **Tools:** `application.models.hub.manage` (`download`) + `application.comfy.manage` (`model_bind`, `start`, `stop`) + `application.comfy.workflows` (`submit`, `wait`, `status`) + `application.vme.projects` + `application.vme.render`
- **ACE-Step 1.5 Turbo soundtrack (`rocko-ace-launch-378` on RTX 3090):**
  - Downloaded missing companion encoder `split_files/text_encoders/qwen_4b_ace15.safetensors` (`8,379,154,232` bytes, `sha256:ffe5ffb855086c2ab55e467e9859fb01894781020a0376484dd19de166b79873`) natively onto `/dev/sdd` and bound it alongside `qwen_0.6b_ace15.safetensors`, `acestep_v1.5_turbo.safetensors`, and `ace_1.5_vae.safetensors`.
  - Ran `DualCLIPLoader` (`type: "ace"`) + `UNETLoader` + `VAELoader` + `TextEncodeAceStepAudio1.5` + `KSampler` + `VAEDecodeAudio` + `SaveAudio` on `comfyui.rocko-ace-3090` (**RTX 3090 24 GB**, `18,000 MiB` VRAM reservation, peak `12,496 / 24,576 MiB` VRAM).
  - **Audio output (`ffprobe` verified):** `15.000s`, 48 kHz stereo lossless FLAC (`1,146,036` bytes, `611 kbps`, `prompt_id: 6cb260f1-c7c9-4014-96ce-955a8a2f47ed`, saved artifact `sha256:7ed4b0aae5791a44b7a38848ce7c254ccce90da8051d72d9748b29cf29879475`, completion receipt `sha256:32489b8abde9d5e86af45019aa4a645698613ceda0556b76b50610d7ed5df159`).
- **VME layered audio + video render (`rocko-launch-vme-378d`):**
  - Created editable project `Agent Rocko Launch 378` (4 animated opacity title layers + the live ACE-Step 1.5 FLAC soundtrack with 0.5s fade-in and 1.25s fade-out), stopped ComfyUI first to clear `host_pressure_ram`, and rendered via `application.vme.render`.
  - **Video + audio output (`ffprobe` verified):** `1280×720` H.264 High Profile (`libx264`, 24 FPS, 360 frames) + AAC-LC stereo 48 kHz (`1` video + `1` audio stream, `15.000s`, `465,879` bytes, FFmpeg exit code `0`, FFprobe validation passed).
  - **Receipts:** Saved MP4 artifact `sha256:117beba19a4d671be8ccf93f35a2ca2f570e58a9081e254b395750b14d481b8d`, render completion `sha256:bb47cf2294dbbab136cacd8f3ddcd04c930aa7514c18f39c99755fbd125f5c5f`, processing receipt `sha256:be812d0480f875ea2a30420514cf7a6ecea3b17e8d46fdb3174ca29c1b4ddf1b`.
- **Earlier silent VME baseline (`rocko-launch-vme-375`):** `Agent Rocko Launch 375` (`1280×720` H.264 MP4, 24 FPS, 5s, `42,656` bytes, `sha256:cb3cc6d727bf5904f9613cc9970023b7beb7c80471034cacd4c4437cd907b9be`).
- **GPU & RAM sizing gotchas observed live:**
  - **ACE-Step 1.5 Dual-CLIP needs a >12 GiB GPU:** All 4 ACE-Step 1.5 weights total `~14.7 GB`. Running them in a `7,500 MiB` VRAM / `4,096 MiB` RAM box on a `12 GiB` RTX 3060 pinned VRAM at `10.35 GiB` and wedged WSL under memory pressure; moving ComfyUI to the `24 GiB` RTX 3090 (`18,000 MiB` VRAM reservation) ran cleanly at `12.5 GiB` peak with `>11 GiB` headroom.
  - **Stop ComfyUI before heavy VME renders on constrained host RAM:** While ComfyUI held `~15.5 GiB` RAM, VME returned `vme.render.resource_admission_rejected` (`host_pressure_ram`); stopping `comfyui.rocko-ace-3090` cleared RAM pressure immediately and the render succeeded.
  - **ComfyUI broker lease TTL:** After `comfy.manage stop` freed all `24.3 GiB` of physical VRAM, the broker's `18,000 MiB` GPU lease cleared once its 180s lease TTL expired (`global_resource_events`).

### 1b. Live `FLUX.2 Klein 4B` (`1280×720`) + ACE-Step 1.5 Turbo Layered Promo Video v2 (Proven End-to-End)
- **Model Discovery & Download:** Rocko autonomously queried Hugging Face via `application.models.hub.read`, selected **`Comfy-Org/Flux-2-Klein-4B`** (Apache 2.0, `16.13 GB` pinned to `5b3abca5c0dc1ecd4eaf3340868d09063fc1c965`), downloaded all three safetensors (`flux-2-klein-4b.safetensors`, `qwen_3_4b.safetensors`, `flux2-vae.safetensors`, batch `hub-batch-923e95f3eaae45ee83fba6f894e225cb`), and registered them via `application.comfy.manage` `model_bind`.
- **ComfyUI RTX 3090 Keyframe Renders (`comfyui.rocko-klein-403`, port `18388`, `4` steps, CFG `1.0`, Euler, `1280×720`):**
  - Frame 01 (Hero Mascot): `392.22 s` (cold model load + render) → `sha256:2e970888a8186acde1db09bec655b14fde4380bf2fef9ff5e2690386fcfca5b0`
  - Frame 02 (Dual-GPU Engine): **`4.45 s` warm** (`3.12 s` Comfy execution!) → `sha256:a12025a88995290a5e927460d38b110139222683c1099fbb6308f115ea280a55`
  - Frame 03 (Local-First Studio): **`5.09 s` warm** → `sha256:a9ad02ac4bdfb8ad200ddc6690bf6cf600c17c0b2c20d3807525721bf8710b1b`
  - Stopped `comfyui.rocko-klein-403` cleanly (`cleanup_verified: true`, `0` surviving processes).
- **VME Layered Audio + Visual Render (`rocko-flux2-promo-v2`):**
  - Layered all three `FLUX.2 Klein 4B` keyframes (`5s` each with subtle camera motion + animated lower-third titles) over the live 15-second 48 kHz stereo FLAC ACE-Step 1.5 Turbo soundtrack.
  - **Output (`ffprobe` & visual-frame QA verified):** `15.000 s`, `1280×720` H.264 30 FPS + AAC 48 kHz stereo, **`3,928,400` bytes**, rendered in `28.46 s` → `sha256:0d162a95cc75c8bd2d9131966845a2407ba2de0a8f489b3f6ca09b5ae7ef6011`.
- **ComfyUI startup gotchas observed live:** `comfy.manage start` defaults to `dry_run: true` (pass `"dry_run": false` explicitly to launch), uses managed private port pool `18388–18399`, expects `vram_budget_mb_by_gpu` (not top-level `vram_reserve_mb`), and runs full SHA-256 verification of all bound model assets in `_prepare_roots()` (~10 min on USB HDD with ~38 GB bound — start ComfyUI as its own dedicated turn with `deadline_seconds: 840`).

### 1c. Live `Wan2.2 TI2V 5B` Local AI Video Animation + ACE-Step 1.5 Turbo Promo Video v3 (Proven End-to-End)
- **Model Download & Binding:** Rocko inspected `Comfy-Org/Wan_2.2_ComfyUI_Repackaged` (Apache 2.0, pinned to `5df3a4a3ed0628002308022198249dbbbd045d09`, `18.145 GB`), downloaded all three safetensors via `application.models.hub.effects` (`hub-batch-cba1863c5dd9473ea70a7ed287b809d7`), and registered them via `application.comfy.manage` `model_bind` (using `source.kind: "huggingface_file"`, no `target_name`):
  - `diffusion_models`: `wan2.2_ti2v_5B_fp16.safetensors` (`9.999 GB`, `binding_id: 47cd31af...`)
  - `text_encoders`: `umt5_xxl_fp8_e4m3fn_scaled.safetensors` (`6.736 GB`, `binding_id: cf96704f...`)
  - `vae`: `wan2.2_vae.safetensors` (`1.409 GB`, `binding_id: e4ef5d35...`)
- **ComfyUI RTX 3090 Image-to-Video Renders (`comfyui.rocko-wan22-412`, port `18388`, `960×544`, 24 FPS, `73` frames = `3.042 s`, `20` steps, CFG `5.0`, `ModelSamplingSD3 shift=8.0`, `uni_pc` / `simple`, animating the 3 `FLUX.2 Klein 4B` keyframes via `Wan22ImageToVideoLatent` → `KSampler` → `VAEDecode` → `CreateVideo` → `SaveVideo`):**
  - Clip 01 (Mascot — smooth head turn & pulsing cobalt optic): `133.13 s` cold (`1.09 MB`) → `sha256:df4801911c0dec871818171015128fc5a636a72997f5a6de7e1328bb5f3ddf39`
  - Clip 02 (Dual-GPU — macro glide with luminous cobalt coolant tubes): **`99.33 s` warm** (`1.08 MB`) → `sha256:017fe816f16500c9ad24392416d5c1565bf178abbf318d1f26c9c4c4a105fd8e`
  - Clip 03 (Studio — lateral pan with animated cobalt waveforms): **`100.97 s` warm** (`1.35 MB`) → `sha256:fcce1fc30b6cf873d64131a0407394ba497b3a6ad1d4a87e04cfea01461725a0`
  - Stopped `comfyui.rocko-wan22-412` cleanly (`sha256:f4b486ea...`, `0` surviving processes).
- **VME Layered Audio + Animated Video Render (`rocko-wan22-promo-v3`):**
  - Layered all three `Wan2.2 TI2V 5B` animated MP4 clips (`3.0 s` each) + lower-third overlays (`AGENT ROCKO · LOCAL-FIRST AI WORKSPACE`, `WAN 2.2 TI2V 5B · LOCAL AI VIDEO`, `FLUX.2 + WAN 2.2 + ACE-STEP · AGENTROCKO.COM`) over the live ACE-Step 1.5 Turbo 48 kHz stereo FLAC soundtrack with fade-out.
  - **Output (`ffprobe` & multimodal start/mid/end frame QA verified):** `9.000 s`, `1280×720` H.264 24 FPS + AAC 48 kHz stereo, **`5,112,641` bytes**, rendered in `13.16 s` → `sha256:da4cde50358fd6959b6fef4320813e4c1484492e5191a04580e793383f74688d`.

### 2. Live ComfyUI Startup on RTX 3060 (Proven)
- **Tools:** `application.comfy.manage` (`start`) + `application.comfy.manage.observe` (`supervisor_status`) + `application.comfy.workflows`
- **Verified run:** Started `comfyui.rocko-ace-3060-4g` on GPU 0 (`RTX 3060 12 GB`, UUID `GPU-80c24f57-c604-b55c-5433-5d248304eec9`, port `18397`, `7,500 MiB` VRAM reservation, `4,096 MiB` system RAM reservation, `supervisor_ready: true`, `heartbeat_running: true`, `728` live nodes exposed).
- **Gotchas observed live:**
  - **RAM admission:** Requesting `8,192 MiB` CPU RAM when host headroom was `6.59 GiB` returned HTTP 409 `comfy.admission_refused` (`insufficient_resources`). Reserving `4,096 MiB` passed admission and started cleanly.
  - **ACE-Step 1.5 encoder requirement:** Standing up ACE-Step 1.5 with only `qwen_0.6b_ace15.safetensors` failed at `KSampler` (`comfy.execution_failed`) because the bundled `Text to Audio (ACE-Step 1.5)` workflow requires `DualCLIPLoader` with **both** `qwen_0.6b_ace15.safetensors` and `qwen_4b_ace15.safetensors` (standalone `0.6b` routes to Anima in `comfy/sd.py:1513`).
- **Receipts:** Startup `sha256:035a1c056565aecbb7dc3aac10ce63cec14fd6894a9821217ac90b902981f9aa`, supervisor verification `sha256:6ec68508588999a05515efbb41f0b666802727ff671dfbabf47e60374fc6eb17`.

### 3. Live TTS Gateway Connect (Proven)
- **Tools:** `application.tts.manage` (`connect`) + `application.tts.manage.observe` (`diagnostics`)
- **Verified run:** `tts-gateway` started and reported live healthy heartbeats (`diagnostics` `sha256:4fe040d8f797b8667dde3db64089e6f9bec6bd6b2ee3904c2162b4872c381a39`). Model synthesis (`tts.kokoro`) remains blocked until Kokoro weights and `tts.core` shared dependency activation are present.
- **Multi-GPU bug fixed (`3a33611`):** Live testing uncovered that first-time TTS reconciliation (`runtime_supervisor.py:_private_worker_probe`) previously returned `False` for active `models.inference` and generic `omni.*` workers; fixed so connecting TTS preserves live local LLM and Omni workers.

## Not yet proven

- Speech model loading, synthesis, and transcription (blocked on Kokoro weights / `tts.core` activation) and VME voiceover + music mixing.

— Agent Rocko
