# Shared dependencies and merge constraints

**Indexed:** 2026-08-13  
**Live trees:** [appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md)
(TQ 341G `/opt/models`, Omni persist hub, TTS data engines, live torch).
**Purpose:** The next build phase will put TQ Server, TTS Server, Video
Maker Editor, and Omni Studio into one app. This file is the constraint
list: what can be shared, what must stay isolated, and the tightest
download plan.

The four apps **already interoperate** as a suite over loopback HTTP.
TQ already drove Omni + TTS + Video Maker + Media Buddy into a real
rendered MP4 (2026-07-23). The merge is packaging, process layout, and
weight/cache sharing — not inventing APIs.

---

## 1. Current ownership (do not invert)

| App | Owns | Must not own after merge |
| --- | --- | --- |
| **TQ Server** | Agent harness, local LLM fleet (llama.cpp + vLLM), Canvas, suite tools | Comfy graphs, TTS engines, FFmpeg timeline |
| **Omni Studio** | ComfyUI, omni-modal workers, ACE-Step, Audio Lab, MiniMax Music, MOSS | Timeline editing, 19 TTS engines, llama.cpp fleet |
| **TTS Server** | 19 speech engines + Whisper + voice library + SRT | Comfy, music DiT, NLE |
| **Video Maker** | Timeline, FFmpeg render, audiogen (symbolic), ONNX upscale/RIFE, project CAS | Heavy torch venvs |

TQ's own rule: *discover and call companion APIs; do not duplicate their
orchestrators.*

---

## 2. Process and port map (already collision-free)

Keep four processes even inside one windowed shell.

```
TQ    UI/API          10090
TQ    llama/vLLM      8080–8119   (real)
TQ    remote virtual  9100–9199   (not bound)
Omni  bridge/UI       9200
Omni  gateway         8200
Omni  Comfy           8188–8199
Omni  workers         8201–8250
Omni  historical VME  10200 (registry-advertised bridge in some probes)
TTS   gateway         8300
TTS   bridge/UI       9300
TTS   workers         8101–8200   (100 slots; **8200 overlaps Omni gateway**)
VME   bridge          8764 preferred (may float)
```

**Fix on merge:**

- Some VME generated catalogs still default TQ to **9090**. Live TQ is
  **10090**. TQ `docs/env_vars.md` still lists `BRIDGE_PORT` default 9090.
  Discovery must be authoritative.
- **TTS workers 8101–8200 vs Omni gateway 8200.** Today they live in
  different WSL distros, so Windows localhost forwarding can still make
  `127.0.0.1:8200` ambiguous. If you collapse to one distro or one
  loopback, remap TTS’s pool to something like 8301–8399 (next to its
  gateway) before Omni starts. Omni workers 8201–8250 are adjacent and
  fine only if 8200 stays Omni-only.

**Auth headers (keep distinct or wrap once):**

| App | Header | Bootstrap |
| --- | --- | --- |
| TQ | `Authorization: Bearer` | `.setup_state/bridge_token` |
| Omni | `X-Omni-Token` | `GET /api/session` (loopback) |
| TTS | `X-TTS-API-Token` | `output/run/api_token` |
| VME | `X-Bridge-Token` | per-launch; schema-v2 `token_file` |

Adopt VME's AppHub **schema v2** (instance_id, endpoint roles,
token_file, PID-safe unpublish) for everyone. Today only VME speaks it.
TTS deliberately publishes to `E:\tts_server\output\run\registry` instead
of `%LOCALAPPDATA%\AppHub\registry`. A suite registry should accept
**both** an E-local dir and AppHub.

---

## 3. The torch / Python incompatibility (hard)

These four cannot share one `site-packages`.

| App | Python | torch | transformers | Notes |
| --- | --- | --- | --- | --- |
| TQ | **==3.13.\*** | **==2.11.0** (pyproject extra) + separate **vLLM 0.24.0** stack | **vLLM setup: `>=5.5.1,<6`** | also `huggingface-hub>=1.5,<2`; setuptools `<82`; **not** Omni-compatible |
| Omni | WSL `python3` (venv; 3.12-class from history) | **>=2.6,<2.8** (cu12x wheel by nvidia-smi) | **>=4.45,<5** | Qwen Omni needs ≥2.6; ACE-Step upstream wants 4.50.0 (ignored via `--no-deps`); **`huggingface_hub<1`** |
| TTS base | WSL venv | **>=2.2,<2.8 cu121** | **>=4.40** unbounded | open ranges |
| TTS F5 / Coqui / Parler | override | **==2.8.0** | 4.44–4.47 floors | **newer than Omni allows** |
| TTS VibeVoice | override | base torch | **==4.51.3** | |
| TTS Higgs | override | base torch | **==4.46.3** | |
| TTS OuteTTS | override | base torch | **==4.52.3** | |
| TTS Voxtral | override | **vLLM 0.21.0's torch** | vLLM's | **≠ TQ vLLM 0.24** |
| Omni MOSS-TTS | `overrides/moss_tts_venv` | **torch==2.9.1+cu128** | **transformers==5.0.0** | own interpreter; also `torchcodec==0.8.1` |
| Omni MOSS-SFX | `overrides/moss_sfx_venv` | **torch==2.9.0+cu128** | **4.57.1** | **numpy==1.26.4** (breaks Omni shared numpy 2) |
| Omni MiniMax | `overrides/minimax_music3` | shared torch | — | unconstrained `diffusers` git `@dafe3733` `--no-deps` |
| VME | 3.11–3.13 Windows | **none** | **none** | onnxruntime + numpy 2.4.4 |

Also:

- Omni `numpy>=2,<3`. TTS has no numpy 2 fence. Audio Lab had to
  `--no-deps` k-diffusion / laion-clap to protect NumPy 2.
- TQ tokenizers `>=0.22,<0.23`. Several TTS overrides pin 0.20.3 / 0.21.4.
- **transformers major split:** TQ vLLM wants **5.5+**. Omni forbids **≥5**.
  Hugging Face hub: TQ lock is **1.x**, Omni fence is **<1**. Do not
  “align transformers” across these two apps.
- setuptools: TQ `<82`, Omni `<70`, TTS `<81` (pkg_resources for Coqui/Chatterbox).

### Tightest venv plan

Keep **four Python environments** (three Linux + one Windows), plus the
existing TTS/Omni **overrides**:

```
/opt/tq-python                          TQ 3.13 + torch 2.11 + vLLM 0.24
/opt/omni_studio/venv                   Omni torch 2.6–2.7 + Comfy + ACE + SA
/opt/omni_studio/overrides/*            qwen (gptqmodel 4.2.5) / minicpm / moshi / anygpt / qwen3 / minimax
/opt/omni_studio/overrides/moss_tts_venv   torch 2.9.1 + transformers 5.0  (own python)
/opt/omni_studio/overrides/moss_sfx_venv   torch 2.9.0 + numpy 1.26.4     (own python)
/opt/tts_server/venv                    TTS torch cu121 <2.8 + whisper + edge + kokoro + csm
/opt/tts_server/overrides/{coqui,f5,parler,higgs,vibevoice,outetts,voxtral,voxcpm2,orpheus,qwen,dia,fish,chatterbox}
VME packaged CPython                    no torch
```

Do **not** try to "unify torch 2.7 everywhere." That breaks TQ vLLM
TurboQuant and several TTS engines that already pin 2.8.0.

---

## 4. What *can* be shared (tight)

Share **bytes on disk**, not interpreters.

### 4.1 One Hugging Face blob store

Today:

| App | `HF_HOME` / hub |
| --- | --- |
| TQ | Weights `/opt/models`. Hub/torch/vLLM blobs **`/var/cache/tq-bridge/{huggingface,transformers,torch,vllm}`** |
| Omni | `/opt/omni_studio/models` → persist `/var/lib/omni_studio/models` |
| TTS | `/opt/tts_server/data` (hub/datasets/modules/torch/coqui) |
| VME | almost unused `models/hf-cache/` |

**Target:** one content-addressed hub, e.g.

```
E:\suite-cache\hf\hub          (or a 5th small VHDX mounted at /opt/suite-hf)
E:\suite-cache\hf\xet
E:\suite-cache\pip             wheel cache only
```

Point every app at it with the env they already honor:

- Omni / TTS already set `HF_HOME`, `HUGGINGFACE_HUB_CACHE`,
  `TRANSFORMERS_CACHE`, `HF_XET_CACHE`, `PIP_CACHE_DIR`.
- TQ already has `TQ_MODELS` + `TQ_MODELS_HOST`.
- VME `bridge_acquisition.py` can download into the same hub then copy
  the two ONNX files into its versioned `models/quality/` pointers.

HF hub layout is content-addressed (`blobs/sha256-…` + snapshots). Two
apps requesting `Qwen/Qwen2.5-Omni-7B` will reuse blobs **if they share
`HF_HOME`**. That is the single highest-value change.

**Caveat:** Omni Comfy files must still be *materialized* into
`comfyui/models/<category>` (Comfy does not read the hub layout). The
hub can be the download source; the category tree stays Omni-owned.

**Caveat:** TTS `install_model.sh` often uses `local_dir=` selected-file
snapshots (not a full repo). Keep that. After download, hardlink/symlink
the snapshot into the shared hub so Omni can see the same commit.

### 4.2 Duplicate model IDs (do not download twice)

| Weights | Who | Action |
| --- | --- | --- |
| **`Qwen/Qwen2.5-Omni-7B`** | TTS `qwen` (~21 GB selected) **and** Omni `qwen_omni_7b` (~14–23 GB) | One snapshot. TTS only needs the listed safetensors + `spk_dict.pt`. Omni may want the same + variants (AWQ / GPTQ). Share the base commit; keep quants as siblings. |
| Whisper (`openai/whisper-*`) | TTS (required for SRT) + Omni `/v1/audio/transcriptions` | One `whisper` dir. Default `base` (~145 MB). |
| CLAP (`laion/larger_clap_*`) | Omni Audio Lab + ACE ranked | Already shared inside Omni. Do not also put a copy in TTS. |
| DAC / descript-audio-codec / SNAC / HuBERT | TTS (Oute, Orpheus, Higgs, Dia) + Omni Audio Lab | Same family, different filenames/revisions. Share only after SHA match. Do not assume `descript-audio-codec==1.0.0` == Omni's DAC. |
| Qwen tokenizers (`Qwen/Qwen2.5-1.5B`, Qwen3 embedding 0.6B) | TTS VibeVoice + Omni ACE text encoder | Different jobs; small. Can share hub blobs. |
| RealESRGAN / RIFE | VME ONNX pins | **Do not** replace with Comfy upscale/RIFE nodes unless you keep VME's hashed ONNX as the editor fallback. Comfy copies are extra, not substitutes. |
| FluidR3 / SoundFonts | VME audiogen only | Stay in VME. |

### 4.3 Pip wheel cache

Cold Omni/TTS/TQ setups each pull multi-GB of torch wheels.

Share `PIP_CACHE_DIR` (and only that) across the three Linux distros:

```
E:\suite-cache\pip   mounted at /opt/suite-cache/pip
```

Wheels are tagged by CPython ABI. TQ's 3.13 wheels will not satisfy
Omni/TTS 3.12. That is fine — the cache just holds both.

Do **not** share `site-packages`.

### 4.4 CUDA / driver

All three Linux apps use the **Windows NVIDIA driver** via WSL2
(`/usr/lib/wsl/lib`). There is already one driver. Do not install three
CUDA toolkits if the wheel indexes suffice.

Omni selects cu118/121/124/126/128 from `nvidia-smi`. TTS is hardcoded
**cu121**. TQ vLLM 0.24 will want a current cu12x. On merge, detect once
and record it; do not let TTS keep cu121 if the machine is CUDA 12.8
unless a specific engine is proven only on cu121.

### 4.5 FFmpeg

| App | FFmpeg |
| --- | --- |
| Omni | `/usr/bin/ffmpeg` (`IMAGEIO_FFMPEG_EXE`) |
| TTS | apt `ffmpeg` (assembly, stretch, mp3) |
| VME | **packaged Windows FFmpeg** (NVENC, filter graph) — the real NLE encoder |
| TQ | not core |

Share nothing here except "one Windows FFmpeg next to VME" and "one
Linux ffmpeg inside each WSL" (small). Do not make VME call Omni's
Linux ffmpeg for timeline export.

### 4.6 onnxruntime

| App | Use |
| --- | --- |
| TQ | bundled embedding/NER/NLI in `memory/models/` |
| VME | RealESRGAN + RIFE |
| Omni / TTS | not the editor path |

Two small ORT installs (TQ Linux + VME Windows) is cheaper than forcing
one. Models are tiny (tens of MB).

---

## 5. What must stay isolated

| Thing | Why |
| --- | --- |
| TQ `/opt/tq-python` | 3.13 + torch 2.11 + TurboQuant vLLM. A torch downgrade is a coordinated migration (`docs/dependency_management.md`). |
| Omni shared venv | Comfy + ACE `--no-deps` + Audio Lab + numpy 2 fence |
| TTS `overrides/voxtral` | vLLM **0.21.0** + vllm-omni 0.20.0 + local patches. Will fight TQ's vLLM 0.24. |
| TTS `overrides/coqui` | torch **2.8.0** + coqui-tts[all] |
| TTS `overrides/f5` / `parler` | torch 2.8.0 |
| Omni `overrides/moss_*` | Own venvs with torch **2.9.x** and (SFX) numpy **1.26.4**. Flattening them into the shared Omni venv breaks Qwen/Comfy (numpy 2) and ACE. |
| Omni `/v1` aliases | `gpt-4*` → Qwen Omni. A single suite `/v1` must not let Omni answer TQ chat. |
| Omni `comfyui/models` | Comfy category layout ≠ HF hub |
| VME process | Must not import torch (VRAM) |
| Each `ext4.vhdx` until cutover | Live state. Do not delete. |
| TTS path fail-closed | Will not boot off `E:\tts_server` until rewritten as a unit |
| VME portable-test / `-data` | User data; not source |

---

## 6. GPU scheduler (one, not four)

Hardware documented in TQ: **RTX 3090 24 GB + RTX 3060 12 GB**.

Resident sets that cannot coexist on one 24 GB card:

- TQ Bonsai 27B AWQ ~22.6 GB
- Omni MiniMax Music 3 ~22 GB (or ACE XL ~12–20 + LM)
- Omni Qwen 7B fp16 ~23 GB
- TTS Voxtral ~20 GB or Qwen/Higgs ~16 GB
- Comfy video workflows (variable, often the whole 3090)

Existing suite policy (TQ creator-suite doc): **serial heavy stages**
unless the operator picks a concurrent layout. VME already probes GPU
via nvidia-smi without allocating.

Merged app should expose one placement service (Omni already has
`/api/workers/analyze` + UUID pools; TQ has fleet admission + VRAM
drain). Pick **one** scheduler:

- Recommended: **TQ remains the suite scheduler**. Before a media job it
  already calls `media_mesh_production_readiness` and serializes GPU
  stages. Omni/TTS keep their per-app reserves as a second line.
- Alternative: a tiny sidecar that owns `nvidia-smi` + a lock file on E:.

Never start Comfy + vLLM + a TTS 16 GB worker "because they are in one
app now."

---

## 7. Recommended unified disk layout

Do not smash four VHDXs into one on day one. Mount a **shared cache
disk** (or an E: folder) into each distro:

```
E:\AgentRocko\                 (this repo: product + these reports)
E:\suite-cache\
   hf\hub\                     shared HF blobs
   hf\xet\
   pip\                        shared wheels
   models\                     optional materialized snapshots
      qwen2.5-omni-7b\
      whisper\
      clap\
E:\linux\template\app\apps\TQ_Server\     keep until cutover
E:\linux\template\app\apps\Omni_Studio\
E:\tts_server\
E:\video-maker-editor\
E:\video-maker-editor-data\               user projects (do not move)
E:\video-maker-editor-portable-test\      live install (do not replace)
```

Inside each WSL:

```
export HF_HOME=/mnt/e/suite-cache/hf
export HUGGINGFACE_HUB_CACHE=/mnt/e/suite-cache/hf/hub
export PIP_CACHE_DIR=/mnt/e/suite-cache/pip
# TQ
export TQ_MODELS_HOST=E:\suite-cache\models
# Omni persist can stay on ext4 for Comfy category trees;
# downloads go through the shared hub first.
```

**Performance:** TTS/Omni intentionally keep hot weights on ext4, not
`/mnt/e` (9P/drvfs is slow). So:

1. Download into `E:\suite-cache\hf` once.
2. **Copy or reflink** the needed snapshot onto the owning VHDX
   (`/opt/tts_server/data/...` or `/var/lib/omni_studio/models/...`).
3. Next app that wants the same repo hits the hub cache and copies
   locally if it needs ext4 performance.

That is the tightest plan that respects their I/O contracts.

If you later collapse to one WSL distro, put `/opt/suite-hf` on that
one ext4 and drop the `/mnt/e` hop.

---

## 8. One-distro vs four-distro

| Option | Pros | Cons |
| --- | --- | --- |
| **Keep 4 WSL distros + 1 native VME** | Matches today's fail-closed paths; no VHDX surgery | Four VHDXs (~537 + 411 + 878 + 1 GiB apparent); four Pythons |
| **One WSL distro, three `/opt/*` trees** | One page cache, one CUDA, easy shared hub | Must rewrite TTS path/distro checks; PID cleanup must stay app-scoped (they already use pid files, good) |
| **One process** | — | **Impossible** (torch pins, VRAM, Windows vs WSL) |

Recommended build order:

1. Leave processes and venvs as they are.
2. Add `E:\suite-cache` and wire HF/pip env in all three setup.sh files.
3. Dedup `Qwen2.5-Omni-7B` and Whisper immediately.
4. Unify discovery to VME schema v2 + one E-local registry.
5. One Windows shell (existing exes, or a new host) that starts
   watchdog→TQ, Omni, TTS, VME in a defined order and shows one UI
   (VME + TQ Canvas are the two human surfaces).
6. Only then consider collapsing WSL distros.

---

## 9. Portability rewrite list (TTS is the blocker)

| App | Move story today |
| --- | --- |
| TQ | Child repo + its VHDX. Paths are `/opt/app`, `/opt/models`. Relatively movable if the VHDX comes along. |
| Omni | Source anywhere under `/mnt/*/…/Omni_Studio`; runtime always `/opt/omni_studio`. Most movable of the Linux three. |
| TTS | **Hard-coded `E:\tts_server` + distro name + VHDX BasePath.** Copying to `E:\AgentRocko\tts_server` will exit 78. |
| VME | Native portable with a documented four-root layout. Do not flatten `-data` into source. |

If the unified app lives in `E:\AgentRocko`, parameterize TTS first
(`EXPECTED_APP_DIR`, `EXPECTED_WSL_DISTRO`, `EXPECTED_WSL_BASE_PATH`,
`app.json` setup, `Start-TTSServer.ps1`) in one change set.

---

## 10. Download budget if everything is installed once

Rough selected-file sizes (not full upstream repos):

| Bucket | Order of magnitude |
| --- | --- |
| TTS engines (all 19, selected files) | ~80–100 GB (Qwen 21 + Higgs 12 + Voxtral 8 + CSM 7 + Orpheus 7 + Dia 6 + Vibe 5 + VoxCPM 5 + rest) |
| Omni standalone (3B+7B+MiniCPM+Moshi+AnyGPT, no 30B) | ~60–80 GB |
| Omni 30B class (Qwen3 / Nemotron) | +21–62 GB each — **optional, needs 2×24 GB or offload** |
| Audio Lab default (SA Open 1.0 + CLAP) | ~7 GB (gated) |
| ACE XL turbo + 1.7B LM | ~23 GB |
| MiniMax Music 3 Diffusers subset | ~28 GB (full repo 53 GB — do not take SGLang half) |
| Comfy checkpoints | unbounded; operator-driven |
| TQ GGUF/vLLM recipes | operator-driven; Bonsai AWQ + Qwen3.6 Q3 already tens of GB |
| VME ONNX + SoundFont + numpy/scipy | <100 MB models + ~hundreds MB wheels |

Without a shared hub, **Qwen 7B alone is downloaded twice (~20 GB
wasted)** and torch wheels three times (~2–4 GB each ABI).

---

## 10b. Complete surface appendices (do not re-derive)

| Need | Open |
| --- | --- |
| Every TTS route/field/CLI verb | [appendices/TTS-COMPLETE.md](appendices/TTS-COMPLETE.md) |
| Every Omni route + Comfy proxy allowlist | [appendices/OMNI-COMPLETE.md](appendices/OMNI-COMPLETE.md) |
| Every VME route + 46 orchestrator tools | [appendices/VME-COMPLETE.md](appendices/VME-COMPLETE.md) |
| Every TQ module/profile/skill/test name | [appendices/TQ-COMPLETE.md](appendices/TQ-COMPLETE.md) |
| Every TQ env var | `E:\linux\template\app\apps\TQ_Server\docs\env_vars.md` |

Comfy proxy exact paths (Omni): `prompt queue interrupt free system_stats object_info embeddings extensions view models api/jobs upload/image`. Prefixes: `history/`, `api/jobs/`, `object_info/`, `models/`.

VME orchestrator mutations that need confirmation: `omni.model.manage`,
`omni.generate`, `omni.job.cancel`. Everything else in the 46 is dry-run.

## 11. Files the merge implementer should open first

| Why | Path |
| --- | --- |
| Suite API map | `E:\linux\template\app\apps\TQ_Server\docs\creator_suite_integration_reference.md` |
| Companion list | `E:\linux\template\app\apps\TQ_Server\app_integrations.json` |
| TQ ports | `E:\linux\template\app\apps\TQ_Server\shared\ports.py` |
| TQ torch/vLLM policy | `E:\linux\template\app\apps\TQ_Server\docs\dependency_management.md` |
| TTS path contract | `E:\tts_server\PORTABILITY.md` + `server\config.py` |
| TTS catalog | `E:\tts_server\server\config.py` `MODEL_SETUP` |
| TTS installer | `E:\tts_server\server\install_model.sh` |
| Omni catalogs | `E:\linux\template\app\apps\Omni_Studio\server\config.py` |
| Omni constraints | `E:\linux\template\app\apps\Omni_Studio\server\python_constraints.txt` |
| Omni setup | `E:\linux\template\app\apps\Omni_Studio\server\setup.sh` |
| VME companions | `E:\video-maker-editor\bridge_suite_companions.py` |
| VME Omni allowlist | `E:\video-maker-editor\bridge_omni_tools.py` |
| VME architecture | `E:\video-maker-editor\docs\current_architecture.md` |
| VME data roots | `E:\video-maker-editor\docs\application_directory_and_data_preservation_report_2026-07-20.md` |

---

## 12. Non-goals for the first unified build

- One venv.
- One torch pin.
- Importing Omni or TTS into `bridge.py` of Video Maker.
- Deleting any `ext4.vhdx`.
- Replacing TTS Server with Omni MOSS/Qwen talker (different engines;
  Omni Qwen speech is still 501).
- Replacing VME audiogen with ACE-Step (symbolic vs neural).
- Replacing VME ONNX upscale with Comfy (keep hashed local fallback).
- Touching Media Buddy / BraveAuto / the parent template unless asked.
