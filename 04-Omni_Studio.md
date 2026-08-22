# Omni Studio — full inventory

**Surface catalog:** [appendices/OMNI-COMPLETE.md](appendices/OMNI-COMPLETE.md)
(all 208 route entries / 211 ops, Comfy proxy allowlist, worker internals,
**every public pydantic request model**).
**Live persist models + custom nodes:**
[appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md).

---

**Indexed:** 2026-08-13  
**Authoritative source:** `E:\linux\template\app\apps\Omni_Studio`  
**Windows-side tree is setup source. Live runtime is `/opt/omni_studio`
inside `linbox-Omni_Studio`.**

---

## 1. Identity

| Field | Value |
| --- | --- |
| Display name | Omni Studio |
| Distro | `linbox-Omni_Studio` |
| Role | Image, video, audio, ComfyUI, omni-modal workers |
| Windows exe | `Omni_Studio.exe` + `webview.dll` |
| CLI | `omni-cli` / `omni-cli.bat` → `cli/omni.py` |
| Setup | locate `server/setup.sh` on `/mnt/*/linux/template/app/apps/Omni_Studio` |
| Start | `/opt/omni_studio/venv/bin/python3 /opt/omni_studio/bridge.py` |
| Bridge / UI | **9200** (`BRIDGE_PORT`) |
| Gateway | **8200** (`API_PORT` / `OMNI_API_PORT`) |
| ComfyUI | **8188–8199** (max 8 instances) |
| Workers | **8201–8250** |
| Auth | `OMNI_AUTH_MODE=loopback-token`; header `X-Omni-Token` |
| Snapshot | `false` |
| Setup rev stamp | `OMNI_SETUP_REV=20260811_persistent_runtime_state` |

`app.json` start launches **the bridge**, which then starts the FastAPI
gateway. Same split-brain pattern as TTS (`app_intents.md` §11).

---

## 2. How it launches

```
Omni_Studio.exe + webview.dll
  -> WSL linbox-Omni_Studio   (disk: ...\Omni_Studio\wsl\ext4.vhdx  ~878 GiB)
       setup.sh
         copy server/ + bridge.py + skills/docs into /opt/omni_studio
         persistent-link models/output/workflows/comfy state
           -> /var/lib/omni_studio/...
         shared venv + ComfyUI + Audio Lab + ACE-Step
       /opt/omni_studio/venv/bin/python3 /opt/omni_studio/bridge.py :9200
         -> omni_comfy_server.py :8200
              -> comfy instances :8188+
              -> omni_worker.py  :8201+
```

Unlike TTS, Omni **copies** runtime code onto ext4 and refuses to execute
through `/mnt`. Source on E: is the setup origin only.

---

## 3. Directory tree (Windows source)

### 3.1 Canonical source (`docs/repository-layout.md`)

| Path | Purpose |
| --- | --- |
| `server/` | Gateway, workers, routers, setup, static UI |
| `cli/` | Typed CLI (`omni.py`, ACE-Step, Audio Lab, client, formatters) |
| `comfy_nodes/omni_bridge/` | App-owned Comfy nodes copied into the distro |
| `skills/` | Six agent skills (audio, comfy, model, GPU, audit, testing) |
| `docs/` | API guides + layout |
| `tests/` | Contract + placement + security regressions |
| `test_assets/` | Reusable capability inputs (json/png/wav) |
| `reports/` | Dated findings (keep as evidence, not contracts) |
| `bridge.py` / `bridge_watchdog.py` | Launcher + proxy |
| `app.json` / `AGENTS.md` / `app_intents.md` | Contracts |

### 3.2 `server/` modules

| File | Role |
| --- | --- |
| `omni_comfy_server.py` | FastAPI gateway process |
| `omni_worker.py` | One-model worker (globals-as-instance, copied from TTS) |
| `config.py` | Paths, catalogs, ports, lazy `nvidia-smi` device |
| `setup.sh` | Master provision |
| `install_model.sh` | Models, LoRAs, audio, ACE, MiniMax, Comfy assets, blueprints |
| `hf_download.py` | Bounded Hub snapshot helper |
| `snapshot_install.py` | Snapshot/restore install |
| `python_constraints.txt` | Broad version fences (not a full lock) |
| `comfy_manager.py` / `comfy_placement.py` / `comfy_startup.py` | Comfy instances |
| `omni_placement.py` | Standalone worker placement |
| `worker_manager.py` / `worker_registry.py` | Worker processes |
| `jobs.py` / `scheduler.py` | Background jobs |
| `proxy.py` | Comfy / worker proxy |
| `security.py` / `key_store.py` | Auth, keys |
| `resource_limits.py` | cgroup / CPU / download caps |
| `file_materialize.py` / `omni_outputs.py` / `output_meta.py` | Artifacts |
| `ace_step_loaders.py` / `audio_lab_loaders.py` / `minimax_music3_loaders.py` / `moss_tts_loaders.py` | Engine loaders |
| `chat_sessions.py` | Persisted chats |
| `maintenance.py` / `metrics.py` / `state.py` / `helpers.py` | Ops |
| `omni_shutdown.py` | Ordered teardown |
| `tools_compat.py` | Compatibility shims |

**Routers** (`server/routers/`):
`ace_step`, `assets`, `audio`, `audio_lab`, `chat_sessions_routes`,
`comfy`, `devices`, `extensions`, `jobs_routes`, `keys`, `logs`,
`maintenance_routes`, `minimax_music3`, `moss`, `outputs`, `previews`,
`registry`, `sessions`, `setup`, `workers`, `workflows`.

**UI** (`server/static/`): `index.html`, `style.css`, `app.js`,
`comfy-api-guide.html`, plus tabs: ace-step, audio-lab, chat, comfy,
log, media, minimax-music3, models, moss, server, setup, testing, tts,
workflows.

### 3.3 App-owned Comfy nodes

`comfy_nodes/omni_bridge/nodes/`:

- `omni_chat.py`, `omni_describe.py`, `omni_transcribe.py`, `omni_tts.py`
- `omni_h3_conditioning.py`, `omni_staged_h3.py`, `omni_staged_ltx.py`,
  `omni_staged_vae.py`
- `omni_multigpu.py`

These are **not** handed to ComfyUI-Manager `update_all`.

### 3.4 Skills

| Skill | Use |
| --- | --- |
| `omni-audio-api` | ACE / Audio Lab / MiniMax / MOSS / compose |
| `omni-comfy-api` | Comfy lifecycle, models, workflows, GPUs |
| `omni-comfy-testing` | Capability matrix |
| `omni-model-api` | Qwen / MiniCPM / Nemotron / AnyGPT / Moshi |
| `omni-gpu-orchestration` | Placement strategies |
| `omni-capability-audit` | Full-app audit runbook |

### 3.5 Packaged runtime

| Path | Notes |
| --- | --- |
| `wsl/ext4.vhdx` | Live disk, ~878 GiB apparent. **Not a cache.** |
| `linux/ubuntu-base.tar.gz` | 28.6 MiB bootstrap |
| `linux/rootfs.setup_hash` | stamp |
| `Omni_Studio.exe`, `webview.dll` | Windows host |
| `cache/` | Windows-side (small) |
| `reports/`, `test_assets/`, `tests/` | keep |

There is **no** supported Windows `storage/` model tree. Do not create one.

---

## 4. Runtime layout inside WSL

Public paths (callers always use these):

| Path | Role |
| --- | --- |
| `/opt/omni_studio/server` | Running gateway source (copied) |
| `/opt/omni_studio/bridge.py` | Copied launcher |
| `/opt/omni_studio/venv` | Shared Python |
| `/opt/omni_studio/overrides` | Per-family extra site-packages |
| `/opt/omni_studio/comfyui` | Pinned ComfyUI checkout |
| `/opt/omni_studio/comfyui/models/<category>` | **Comfy-only** weights |
| `/opt/omni_studio/models` | Standalone + audio stores |
| `/opt/omni_studio/output` | Media + logs |
| `/opt/omni_studio/workflows` | Saved graphs |
| `/opt/omni_studio/cache` | pip, triton, cuda, numba, thumbs, pids |
| `/opt/omni_studio/hf_token` | HF token |
| `/opt/omni_studio/env.conf` | Written by setup |

Persistent targets (survive `/opt` rebuild) via guarded symlinks:

```
/opt/omni_studio/models          -> /var/lib/omni_studio/models
/opt/omni_studio/output          -> /var/lib/omni_studio/output
/opt/omni_studio/workflows       -> /var/lib/omni_studio/workflows
/opt/omni_studio/comfyui/models  -> /var/lib/omni_studio/comfyui/models
/opt/omni_studio/comfyui/input   -> /var/lib/omni_studio/comfyui/input
/opt/omni_studio/comfyui/user    -> /var/lib/omni_studio/comfyui/user
```

If both sides of a link already contain data, setup **refuses to merge**.

HF/torch env (also written into every worker):

```
HF_HOME              = /opt/omni_studio/models
HUGGINGFACE_HUB_CACHE / TRANSFORMERS_CACHE = .../models/hub
HF_XET_CACHE         = .../models/xet
TORCH_HOME           = .../models/torch
HF_DATASETS_CACHE    = .../models/hf_datasets
PIP_CACHE_DIR        = .../cache/pip
TORCH_EXTENSIONS_DIR / TRITON / CUDA / NUMBA / MPL = .../cache/...
IMAGEIO_FFMPEG_EXE   = /usr/bin/ffmpeg
```

Comfy also has its own `.cache/huggingface` and `.cache/torch`. Final
Comfy files always land under `comfyui/models/<category>`, not the
shared Omni hub.

---

## 5. Ports, auth, process model

| Port | Who |
| --- | --- |
| 9200 | `bridge.py` (UI + proxy). Answers `/api/live` and `/api/status` without the gateway. |
| 8200 | FastAPI gateway |
| 8188–8199 | ComfyUI instances (pool; `allocate_port`) |
| 8201–8250 | Omni / audio / ACE / MiniMax / MOSS workers |
| historical | Windows portproxy `127.0.0.1:8200` → WSL `18200` may exist |

Auth:

- Default bind loopback. Remote bind is explicit.
- `GET /api/session` is the only bootstrap exemption (loopback).
- `/api/*` takes `X-Omni-Token` or cookie `omni_session`.
- `/v1/*` also accepts Bearer / scoped keys.
- Query `token=` only for media/SSE that cannot set headers.
- OpenAPI / docs **off** unless `OMNI_ENABLE_DOCS=1`.
- CORS does not grant remote access.

Workers: one process, one model. PID files under
`/opt/omni_studio/cache/runtime/pids` so cleanup cannot kill foreign
Linbox processes. Same pattern as TTS.

Comfy health uses `/system_stats` (Comfy has no `/health`).

Startup wait for Comfy: `OMNI_COMFYUI_STARTUP_TIMEOUT` default **600s**
(clamped 60–900). Cold imports after a large run evict WSL page cache.

---

## 6. Dependencies

### 6.1 Constraints (`server/python_constraints.txt`)

This is a fence, not a lock:

```
torch>=2.6,<2.8
torchvision>=0.21,<0.23
torchaudio>=2.6,<2.8
transformers>=4.45,<5.0
accelerate>=0.26,<2.0
peft>=0.10,<1.0
numpy>=2.0,<3.0
huggingface_hub>=0.23,<1.0
fastapi / uvicorn / pydantic 2
bitsandbytes>=0.43,<1.0
optimum>=1.17,<2.0
+ Audio Lab: diffusers<0.40, stable-audio-tools<0.1, laion-clap==1.1.4,
  ema-pytorch==0.2.3, local-attention==1.8.6, v-diffusion-pytorch==0.0.2,
  pytorch-lightning>=2.1,<3.0, …
+ ACE: omegaconf>=2.3,<3.0
```

### 6.2 `setup.sh` install order

1. System deps + CUDA wheel index from `nvidia-smi`
   (`cu118/cu121/cu124/cu126/cu128`; unknown 12.x → cu126).
2. venv + **torch 2.6–2.7** from that wheel index.
3. Shared packages under constraints (transformers ≥4.45, peft, opencv,
   websockets 13–16, …).
4. bitsandbytes + optimum in the **shared** venv (not per-model).
   auto-gptq is **not** installed (unmaintained). GPTQ (`gptqmodel==4.2.5`)
   lives only in the Qwen override. GPTQ `auto` multi-GPU is blocked.
5. Audio Lab groups (rev `20260711_audio_lab_native_runtime_v2`),
   `laion-clap==1.1.4 --no-deps` so it cannot pin NumPy 1.23.
   Restore `numpy>=2,<3` after.
6. ACE-Step 1.5 via
   `git+https://github.com/ace-step/ACE-Step-1.5.git@6d467e4b5081ccb0abf1ec1bf4fdf9051a2d34b0`
   **`--no-deps`** (upstream pins transformers==4.50.0 etc.).
7. ComfyUI @ `1ac60da2c9c8f83654204b2a1db13908cf7614f7`
   + Manager @ `7955e638db7d4a4b8bf7a614e724a2013b83dfd7`.
   Comfy requirements installed with `torch>=2.6` extra constraint.
8. Create Comfy model category dirs (checkpoints, diffusion_models, vae,
   clip, loras, controlnet, gguf, upscale_models, frame_interpolation, …).

`--repair-venv-only` skips Comfy clone.

setuptools `<70`, wheel `>=0.46.2,<0.47`.

### 6.3 `install_model.sh` commands

```
qwen_omni_3b | qwen_omni_7b | minicpm_o | moshi | anygpt | all
variant <repo> <weights_dir> [gb]
lora <repo> <name>
audio-model | audio-vae | clap-model | audio-custom | audio-list
ace-model | ace-lm | ace-vae
minimax-music3-model [official-diffusers]
moss_tts | moss_sfx
comfy-asset | comfy-url | comfy-blueprints | comfy-node
comfyui-update [ref]
repair-venv | prune-caches | verify-models | install-missing-defaults
```

Weight downloads can run concurrently (per-target lock). Dependency
installs stay serialized.

---

## 7. Model catalog (the expensive part)

### 7.1 Standalone omni workers (`OMNI_MODEL_SETUP`)

| Id | Repo | Size | VRAM | Override |
| --- | --- | --- | --- | --- |
| `qwen_omni_3b` | `Qwen/Qwen2.5-Omni-3B` | ~8 GB | ~8 GB fp16 | `qwen` |
| `qwen_omni_7b` | `Qwen/Qwen2.5-Omni-7B` (+ AWQ, GPTQ-Int4 variants) | 14 / 4 GB | 23 / 6 GB | `qwen` |
| `minicpm_o` | `openbmb/MiniCPM-o-2_6` (+ int4, 4.5, 4.5-int4) | 8–18 GB | 10–20 GB | `minicpm` |
| `moshi` | `kyutai/moshiko-pytorch-bf16` (+ moshika, q8) | 7–14 GB | 9–16 GB | `moshi` |
| `anygpt` | `fnlp/AnyGPT-chat` (+ base) | ~14 GB | ~16 GB | `anygpt` |
| `qwen3_omni` | `Qwen/Qwen3-Omni-30B-A3B-{Instruct,Thinking,Captioner}` | ~60 GB | ~60 GB | `qwen3` |
| `nemotron_nano_omni` | `nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-{BF16,FP8,NVFP4}` | 21–62 GB | same | `nemotron` |
| `moss_tts` | `OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5` + tokenizer v2 | ~10 GB + codec | 12–16 GB | **own venv: torch 2.9.1+cu128, transformers 5.0.0** |
| `moss_sfx` | `OpenMOSS-Team/MOSS-SoundEffect-v2.0` | ~8 GB | 10–12 GB | **own venv: torch 2.9.0+cu128, transformers 4.57.1, numpy 1.26.4** |

LoRA-compatible: `qwen_omni_3b/7b`, `minicpm_o`, `qwen3_omni`.
LoRAs live in `models/lora`.

**Known capability holes (live grades, do not advertise as working):**

- Qwen 2.5 Omni: text + image verified (3B; 7B GPTQ). Audio/video in and
  native Talker speech are **501 / unwired**. The Voice & TTS tab is
  labeled **Soon**. Product TTS through Omni is **MOSS**, not Qwen.
- MiniCPM-o 2.6: text/image/audio-in verified (16 kHz, 60 s, not combined
  with image). Video rejected. Native TTS **broken** (`get_mask_sizes`).
- Moshi: **no batch and no duplex stream**. UI can still install weights.
- AnyGPT: text-only in the worker; cold-load failed in live tests.
- Qwen3 30B / Nemotron BF16: do not fit the documented 3090+3060 budget.
  FP8/NVFP4 are analysis-only until live-qualified.
- `install-missing-defaults` would also pull those 60–62 GB 30B
  checkpoints. Do not run it as a first-boot default.

MOSS workers spawn with their **own Python**, not the shared venv.
MOSS-TTS clones `OpenMOSS/MOSS-TTS` at **`main` (unpinned)**. MOSS-SFX
sets `TORCHDYNAMO_DISABLE=1` (einops compile break). This is the largest
torch fork *inside* Omni: shared 2.6–2.7 vs MOSS 2.9.x vs MiniMax’s
unconstrained `diffusers` git `@dafe3733` override.

### 7.2 Audio Lab (Stable Audio + CLAP)

One worker holds one SA model + one CLAP + optional VAE.

Official defaults:

- `sao-open-1.0` (`stabilityai/stable-audio-open-1.0`, gated, 5 GB, 47s)
- `sao-open-small` (2 GB, 11s, quickstart)

Plus community/untested: Foundation-1, RC pianos/vocals, SAO instrumental,
EDM, violins, Nekochu music, sa1-fp8, and several untested uploads.

CLAP: `laion/larger_clap_general` (default), htsat fused/unfused,
larger clap music+speech (~2 GB each).

VAE swap: `lyraaaa/sao_vae_tuned_100k`.

### 7.3 ACE-Step 1.5 (song DiT)

Default: `ACE-Step/acestep-v15-xl-turbo` (19 GB, 12 GB VRAM, 8-step).

Also XL SFT/base, XL turbo-diffusers (untested), 2B family
(`Ace-Step1.5` core bundle 12 GB, base/sft/turbo-cont 5 GB).

5 Hz LMs: `ACE-Step/acestep-5Hz-lm-{0.6B,1.7B,4B}` (2 / 4 / 9 GB).

VAEs: official shared, SA-format export, ScragVAE, HOT-Step.

LoRAs: official Chinese New Year; community lofi/raga/pop-electro/
acoustic-guitar/raspy-vocal. Lyric2Vocal / Text2Samples **not released**.
Several listed LoRAs are marked `available: False` (missing PEFT metadata).

Layout:

```
models/ace_step/models/<variant>
models/ace_step/lms/<variant>
models/ace_step/vaes/<variant>
models/ace_step/loras/<name>
models/ace_step/custom/...
```

CLAP for ranked ACE generation is reused from the Audio Lab worker over
loopback — **do not duplicate CLAP weights** in the ACE worker.

### 7.4 MiniMax Music 3

- Repo `MiniMaxAI/MiniMax-Music3`
- Official dual-runtime tree ~53.4 GiB
- Omni downloads the **Diffusers subset only** (~28 GiB) via
  `MINIMAX_MUSIC3_ALLOW_PATTERNS` (skips SGLang duplicate)
- Revisions pinned:
  `bd348f9c49ea3c1b39f33ace3436f8fad435f24e` /
  diffusers `dafe3733fcfdbf3c48915fe77be3aef65b5d6a2d`
- ~22 GB VRAM with CPU offload
- 44.1 kHz stereo, max 360 s
- Isolated override `minimax_music3`
- Infer timeout 7200 s

### 7.5 ComfyUI models

Anything image/video diffusion, upscalers, RIFE-like interpolation
nodes, LTX, Hunyuan, etc. lives **only** under
`/opt/omni_studio/comfyui/models/<category>`. TQ talks to this through
the Omni gateway, never by spawning Comfy itself.

---

## 8. HTTP surface

Source inventory (2026-08-11): **208 route entries**, 198 OpenAPI paths,
211 HTTP operations, 1 WebSocket. Full tables:
`docs/api-capability-inventory.md`.

Principal families:

- lifecycle: `/`, `/health`, `/api/live`, `/api/session`, `/api/config`,
  `/api/capabilities`
- workers + chat + OpenAI `/v1/{models,chat/completions,completions,audio/speech,audio/transcriptions}`
- Comfy: instances, WS, uploads, previews, nodes, models, workflows, queue
- setup / HF / LoRA / blueprints
- Audio Lab / ACE-Step / MiniMax / MOSS
- jobs, outputs, logs, maintenance, shutdown

Clients should use **9200** (bridge), not 8200, in the normal Windows app.
TQ and Video Maker already do this.

OpenAI shim `/v1/*` default aliases (lossy: first image only, no remote
URL fetch, audio/video dropped):

```
gpt-3.5-turbo, gpt-4o-mini          -> qwen_omni_3b
gpt-4, gpt-4-turbo, gpt-4o          -> qwen_omni_7b
tts-1, moss-tts                     -> moss_tts
moss-sfx                            -> moss_sfx
```

A unified `/v1` in front of both TQ and Omni will **steal** TQ’s expected
GPT-named models unless aliases are namespaced.

Cgroup (must preserve): parent **24 GiB**, workload child **21 GiB**,
gateway reserve **3 GiB**, `pids.max` 512. After the last workload exits,
`memory.force_empty` on the empty child only. **No** global `drop_caches`.

`linux/rootfs.setup_hash` = `d3f28bf2`. Docs mention `server.json`; that
file is **not** in the child tree. A leftover top-level file named
`=0.0.20` is not part of the product contract. The live VHDX may already
contain extra Comfy nodes (`ComfyUI-ClipProj`, `ComfyUI-Spectrum-MiniMax-H3`)
and a Comfy HEAD that has drifted from the source pin.

`/api/workers/analyze` is weight-free and **required** before a large
spawn. `valid: false` is a hard stop. Save GPU **UUIDs**, not `cuda:N`.

Placement modes: `single` (preferred if it fits), `auto` (HF device map
for supported families), expert `manual`. Comfy component placement is a
separate system from standalone sharding.

---

## 9. Existing docs

| Doc | One line |
| --- | --- |
| `docs/repository-layout.md` | Source vs `/opt` vs persist |
| `docs/api-capability-inventory.md` | Complete route map |
| `docs/omni-model-api.md` | Worker analyze/spawn |
| `docs/audio-api.md` | ACE / Audio Lab / MiniMax / MOSS |
| `docs/comfy-api.md` | Comfy through Omni |
| `docs/capability-confidence.md` | What is actually production-ready |
| `app_intents.md` | Why globals, pid files, lazy device, 501 Moshi |
| `AGENTS.md` | Which skill to read first |
| `reports/*` | Dated MiniMax / Comfy / audio findings |

---

## 10. Merge notes specific to Omni

**Must preserve**

- `/opt` vs `/var/lib/omni_studio` persist split
- Separate Comfy model tree vs Omni hub
- torch **2.6–2.7** fence (Qwen Omni needs ≥2.6; do not let TTS 2.8 or
  TQ 2.11 overwrite this venv)
- ACE-Step `--no-deps` + constraints (upstream pins will wreck the venv)
- Worker-per-model + Comfy instance manager + UUID placement
- `omni_bridge` custom nodes not given to Manager `update_all`
- 208-route gateway (TQ and VME already code against it)

**Share with TTS**

- `Qwen/Qwen2.5-Omni-7B` weights (TTS also downloads a selected snapshot)
- Whisper / transcribe weights
- Possibly DAC / descript-audio-codec / CLAP **files** after hash check
- HF hub blob store (`HF_HOME`) if both apps can read the same ext4 or a
  bind-mounted `E:\suite-models\hub`

**Do not share venv with TTS or TQ.** Omni's Audio Lab + ACE + Comfy
constraint set is incompatible with TTS engine overrides and with TQ
torch 2.11 / vLLM 0.24 / Python 3.13.

**Do not fold Video Maker into Omni.** Omni generates; VME edits and
renders. VME already has a tight Omni allowlist.

**GPU:** Omni, TTS, and TQ will fight for the 3090. Existing suite policy
is serial heavy stages. A merged app should keep one GPU scheduler
(TQ already has this idea).

See [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md).
