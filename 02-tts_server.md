# TTS Server — full inventory

**Surface catalog:** [appendices/TTS-COMPLETE.md](appendices/TTS-COMPLETE.md)
(every HTTP route + `PipelineTTSRequest` fields, 19 infer adapters, CLI verbs).
**Live VHDX (`/opt/tts_server/data` engines, torch 2.6.0+cu124):**
[appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md).

---

**Indexed:** 2026-08-13  
**Authoritative source:** `E:\tts_server`  
**Fail-closed bind:** this app *will not start* unless it is at
`E:\tts_server` inside WSL distro `linbox-TTS_Server` whose VHDX is
registered at `E:\tts_server\wsl`.

---

## 1. Identity

| Field | Value |
| --- | --- |
| Display name | TTS Server |
| Distro | `linbox-TTS_Server` |
| Role | Speech synthesis, voices, Whisper transcription, audio edit |
| Windows exe | `TTSServer.exe` + `webview.dll` |
| Preferred start | `Start-TTSServer.cmd` → `Start-TTSServer.ps1` preflight → exe |
| Setup | `bash /mnt/e/tts_server/server/setup.sh` (distro+path checks first) |
| Start command | `/opt/tts_server/venv/bin/python3 /opt/tts_server/server/tts_api_server.py --host 0.0.0.0 --port 8300` |
| Gateway port | **8300** |
| Bridge / WebView port | **9300** (`BRIDGE_PORT`) |
| Auth | `X-TTS-API-Token` / Bearer / `?token=` for media/SSE |
| Token file | `E:\tts_server\output\run\api_token` |

`app.json` refuses any other distro or any path other than
`/mnt/e/tts_server`. Exit code 78.

---

## 2. How it launches

```
Start-TTSServer.cmd
  -> Start-TTSServer.ps1
       verifies WSL registration BasePath == E:\tts_server\wsl
       registers the existing VHDX in place if copied (never auto-replaces)
  -> TTSServer.exe + webview.dll
       -> WSL linbox-TTS_Server
            setup.sh (fast-exit if stamp + venv exist)
            tts_api_server.py :8300
       -> bridge.py :9300  (path-allowlisted proxy + UI)
```

Direct `TTSServer.exe` skips the host preflight; setup/bridge still
fail-closed. `-VerifyOnly` is the read-only check.

CLI (`tts.py` / `tts.cmd`) is a **stdlib client**. It does not start the
heavy server.

---

## 3. Directory tree

### 3.1 Product source

| Path | Purpose |
| --- | --- |
| `app.json` | Launcher + fail-closed setup |
| `app_intents.md` | Architecture / operating contract (source of truth) |
| `PORTABILITY.md` | Move/copy contract |
| `API_REFERENCE.md` | Full HTTP map (~87 endpoints) |
| `CLI.md` | CLI + discovery |
| `bridge.py` | WebView proxy on 9300 |
| `tts.py` / `tts.cmd` | Windows CLI |
| `Start-TTSServer.cmd` / `.ps1` | Host preflight |
| `server/tts_api_server.py` | FastAPI gateway, jobs, setup, SRT |
| `server/tts_worker.py` | One-model inference process |
| `server/config.py` | Paths, env containment, **MODEL_SETUP catalog** |
| `server/worker_manager.py` / `worker_registry.py` | Process + GPU + VRAM reserve |
| `server/job_manager.py` | Atomic manifests, recovery, retention |
| `server/text_utils.py` | Engine-aware chunking |
| `server/audio_processing.py` | Effects, loudness, stretch |
| `server/audio_assembler.py` | Concat / convert |
| `server/audio_editor.py` | Non-destructive edits |
| `server/audio_profiles.py` | Named process profiles |
| `server/discovery.py` | AppHub publish (E-local registry) |
| `server/pathsafe.py` / `sidecar_paths.py` | Path + sidecar safety |
| `server/setup.sh` | Base venv + apt |
| `server/install_model.sh` | Per-engine packages + selected HF files |
| `server/static/` | Complete WebView UI |
| `skills/use-tts-server/` | Agent skill (md + py + yaml) |

`server/static/` files: `index.html`, `style.css`, `app.js`,
`tab-jobs.js`, `tab-log.js`, `tab-server.js`, `tab-setup.js`,
`tab-testing.js`, `tab-voices.js`.

### 3.2 Windows-visible user state (keep)

| Path | Role |
| --- | --- |
| `voices/` | Reference WAVs + optional `.txt` transcripts (~20 stock voices) |
| `output/jobs/` | Temporary jobs (wav/srt/json) |
| `output/delivered_jobs/` | Completed job json |
| `output/run/` | api_token, registry, live logs |
| `output/logs/` | Rotated logs |
| `projects_output/` | Named persistent projects (dozens of engine battery runs) |
| `secrets/hf_token` | Hugging Face token |
| `cache/` | **WebView2 profile**, not model weights |

Stock voices include: angie, bill_boerst, british p225/p226/p227,
caro_davy, daniel, emma, f5_english_ref, freeman, geralt, halle, lj,
manchester p236, pat, peter_yearsley, tom, weaver, william.

### 3.3 Linux-private state (inside VHDX)

All under `/opt/tts_server`:

| Path | Role |
| --- | --- |
| `venv/` | Shared base Python |
| `overrides/` | Isolated engine site-packages (coqui, f5, higgs, voxtral, …) |
| `repos/` | Pinned git checkouts (fish-speech, OuteTTS, …) |
| `data/` | Model weights + HF hub/datasets/modules/torch/coqui |
| `cache/` | pip, XDG, tmp, numba, triton, cuda, torchinductor, matplotlib, synthetic HOME |
| `env.conf` | Written by setup.sh |
| `server` | **symlink** to `/mnt/e/tts_server/server` |

Unlike Omni, TTS does **not** copy server code into ext4. It symlinks
back to the Windows tree. Runtime *data* stays on ext4.

### 3.4 Packaged runtime (not Python source)

| Path | Size (Windows Length) |
| --- | --- |
| `wsl/ext4.vhdx` | ~411 GiB |
| `linux/rootfs.tar.gz` | ~10.1 GiB (fallback only; does not replace a live VHDX) |
| `linux/ubuntu-base.tar.gz` | 28.6 MiB |
| `linux/bzImage`, `initramfs.cpio.gz`, `bbl64.bin`, `rootfs-riscv64.ext2` | QEMU leftovers |

### 3.5 Disposable

`__pycache__/`, `output/run/` diagnostics (except token/registry),
`.playwright-mcp/`, agent scratch. Do **not** delete `output/`,
`projects_output/`, `voices/`, model data, overrides, or the VHDX
just because they are generated.

---

## 4. Runtime and portability

### 4.1 Hard contract (`PORTABILITY.md` + `config.py`)

Bound to:

- Windows root `E:\tts_server`
- Distro name `linbox-TTS_Server`
- VHDX `E:\tts_server\wsl\ext4.vhdx`
- Linux-private `/opt/tts_server`
- Host-visible `output/`, `voices/`, `projects_output/`, `secrets/`
- Discovery `E:\tts_server\output\run\registry` — **not** `%LOCALAPPDATA%`

Startup refuses if:

- `WSL_DISTRO_NAME` ≠ `linbox-TTS_Server`
- app not at `/mnt/e/tts_server`
- registered BasePath ≠ `E:\tts_server\wsl`
- any host-visible path escapes the app tree
- any Linux-private path escapes `/opt/tts_server`

To move: copy the entire tree including the VHDX, keep it at `E:\tts_server`,
run `Start-TTSServer.cmd`.

This is the **least portable** of the four apps. A merged product that
relocates it must rewrite `EXPECTED_APP_DIR`, `EXPECTED_WSL_DISTRO`,
`EXPECTED_WSL_BASE_PATH`, `app.json` setup, and the PowerShell preflight
together.

### 4.2 Environment containment

`app_environment()` replaces PATH, HOME, XDG, HF, Torch, Coqui, tempfile.
Missing Linux tools fail visibly instead of falling through to `C:` or
another Linbox app. `/usr/lib/wsl/lib` is kept for `nvidia-smi`.

HF/cache mapping:

```
HF_HOME / TRANSFORMERS_CACHE / HUGGINGFACE_HUB_CACHE -> /opt/tts_server/data/hub
TORCH_HOME -> /opt/tts_server/data/torch
COQUI_TTS_CACHE / TTS_HOME -> /opt/tts_server/data/coqui
PIP_CACHE_DIR -> /opt/tts_server/cache/pip
HF_HUB_DISABLE_XET default 1
```

### 4.3 Ports

| Port | Process |
| --- | --- |
| 8300 | FastAPI gateway (`tts_api_server.py`); `app.json` binds `0.0.0.0` |
| 9300 | `bridge.py` WebView proxy (`BRIDGE_PORT`) |
| **8101–8200** | Worker pool (100 slots, RR). **8200 is also Omni’s gateway.** |
| CORS only | 9091 and 8100 (peer UIs; not bound here) |

`TTS_SERVER_GPU_RESERVE_GB` default **1.5**. Loads serialize per `cuda:N`.
Workers stay loaded until unload/kill (`WORKER_AUTO_SPAWN=True`). Scale
0–16 per engine. Unload can drop VRAM or kill the process group.

**Proven peer hook:** `deliver_to` copies the finished WAV (+ optional
SRT) to an absolute path. Video Maker already uses
`/mnt/e/video-maker-editor/cache/generated/tts/...`. Artifact URL:
`tts://jobs/{job_id}/output`.

3090-measured residencies (skill docs, not the planner table): Higgs
~14.8 GiB, Qwen int4 ~7 GiB (22 GiB RAM spike; 4-bit if VRAM < 28 GB),
Voxtral ~19.5, VibeVoice ~5.9, Fish ~4.4, CSM ~3.8, Orpheus ~6.65,
OuteTTS ~2.1, Parler ~1.75. **Voxtral is CC BY-NC 4.0.**

CORS allowlist includes `localhost/127.0.0.1` on 9300, 8300, **9091**,
and **8100** (legacy peers).

Registry JSON advertises both `api` (9300) and `gateway` (8300). TQ
should call 8300. The bundled CLI prefers the registry file.

---

## 5. Dependencies

### 5.1 Base venv (`server/setup.sh`)

Created at `/opt/tts_server/venv`. Required imports before "already
ready": torch, fastapi, uvicorn, pydantic, httpx, numpy, scipy, librosa,
soundfile, huggingface_hub.

Installs:

| Package | Pin |
| --- | --- |
| pip/setuptools/wheel | `setuptools<81` |
| **torch + torchaudio** | `>=2.2,<2.8` from `https://download.pytorch.org/whl/cu121` (or cpu) |
| transformers | `>=4.40` **no upper bound** |
| accelerate | `>=0.26` |
| huggingface_hub[hf_xet] | `>=0.23` + `hf_xet` |
| fastapi / uvicorn / pydantic 2 | floors only |
| librosa, soundfile, scipy, numpy | floors |
| noisereduce, pyloudnorm, pydub, pyrubberband | audio FX |
| openai-whisper | `>=20231117,<20260101` **`--no-deps`** (uses shared torch) |
| tiktoken, more-itertools, regex, numba | whisper deps |
| edge-tts | on first Edge install |

System apt: ffmpeg, espeak-ng, sox, git, libsndfile, portaudio,
rubberband-cli, python3-venv, python3-dev, build-essential.

After success, pip cache is **purged**. Models are not. Stamp:
`output/run/setup_complete.stamp`. `TTS_FAST_START=1` (default) exits
immediately on later launches.

There is **no lock file**. setup.sh itself warns that open ranges
re-resolve on every cold provision.

### 5.2 Per-engine overrides (`install_model.sh`)

Large/conflicting stacks go in `/opt/tts_server/overrides/<name>` via
`--target` staging + atomic swap. Shared override `coqui` is kept while
any of Bark / XTTS / VITS still needs it.

| Engine | Override | Extra packages / pins | Weights (selected files, not full repos) |
| --- | --- | --- | --- |
| kokoro | none (base) | `kokoro>=0.3.4` | `hexgrad/Kokoro-82M` ~300 MB |
| dia | `dia` | **`torch==2.6.0` torchaudio 2.6 triton 3.2.0** + nari-labs/dia `@876125e` | `nari-labs/Dia-1.6B-0626` + local DAC ~6.45 GB |
| fish | `fish` | **`torch==2.8.0` transformers==4.57.3 pydantic==2.9.2** + lightning/hydra + fish-speech repo | `fishaudio/openaudio-s1-mini` ~3.4 GB |
| f5 | `f5` | **`torch==2.8.0` torchaudio 2.8 torchvision 0.23** + f5-tts | `SWivid/F5-TTS` v1_Base only ~1.35 GB |
| bark | `coqui` | **torch 2.8.0** + `coqui-tts[all]` + transformers `>=4.47,<5` | `erogol/bark` + `suno/bark` speaker_embeddings/v2 only |
| xtts | `coqui` | same Coqui stack | `coqui/XTTS-v2` ~1.8 GB |
| vits | `coqui` | same; weights on first use | ~150 MB |
| chatterbox | `chatterbox` | chatterbox-tts, `setuptools<81` | ResembleAI 5 files only |
| qwen | `qwen` (minimal) | `bitsandbytes==0.50.0`, `torchvision==0.20.1` (comment: match shared torch 2.5.1) | **`Qwen/Qwen2.5-Omni-7B`** selected snapshot ~21 GB |
| vibevoice | `vibevoice` | transformers **4.51.3**, tokenizers 0.21.4, hub 0.30.2, accelerate 1.6.0, diffusers 0.33.1 | `microsoft/VibeVoice-1.5B` + `Qwen/Qwen2.5-1.5B` tokenizer |
| higgs | `higgs` | transformers **4.46.3**, tokenizers 0.20.3, hub 0.26.5, plus einops/omegaconf/… | boson 3B + tokenizer + `bosonai/hubert_base` ~12 GB |
| whisper | none | preinstalled | `openai/whisper-base` into `data/whisper` |
| speecht5 | none | sentencepiece, pyarrow | `microsoft/speecht5_tts` + hifigan + `Matthijs/cmu-arctic-xvectors` parquet pin |
| parler | `parler` | **torch 2.8.0** + parler-tts `@d108732…` | `parler-tts-mini-v1.1` + `google/flan-t5-large` tokenizer |
| outetts | `outetts` | transformers **4.52.3**, descript-audio-codec 1.0.0, … | `OuteAI/OuteTTS-1.0-0.6B` + `ibm-research/DAC.speech.v1.0` |
| edge | none | `edge-tts` | cloud, no weights |
| voxtral | `voxtral` | **`vllm==0.21.0` + `vllm-omni==0.20.0` + mistral_common 1.11.2** + local patches | `mistralai/Voxtral-4B-TTS-2603` ~8 GB |
| voxcpm2 | `voxcpm2` | `voxcpm==2.0.3`, einops 0.8.1 | `openbmb/VoxCPM2` ~5 GB |
| csm | none | native Transformers `CsmForConditionalGeneration` | `sesame/csm-1b` ~7.15 GB |
| orpheus | `orpheus` | `snac==1.2.1`, einops | `unsloth/orpheus-3b-0.1-ft` + `hubertsiuzdak/snac_24khz` |

Installer usage: `bash install_model.sh <id>` or `all`.

### 5.3 VRAM planning estimates (`MODEL_VRAM_ESTIMATE_GB`)

```
edge/vits: 0
kokoro/speecht5: 1
parler: 2
f5/xtts/outetts: 3
chatterbox: 4
fish/csm: 5
bark: 6
vibevoice: 7
dia/voxcpm2/orpheus: 8
whisper: 10
higgs/qwen: 16
voxtral: 20
```

These are planner hints, not CUDA hard limits. Callers must still read
`/api/devices` free VRAM.

---

## 6. AI / GPU / inference architecture

```
tts_api_server.py   (light; jobs, HTTP, setup)
        |
        | spawn one process per loaded engine
        v
tts_worker.py   (--model X --device cuda:N --port P)
        |
   MODEL_OVERRIDE_MAP decides PYTHONPATH
        |
   engine adapter inside tts_worker.py
```

Rules (from `app_intents.md`):

- Gateway stays light. Each engine or Whisper size is its **own process**.
- Unload kills the full process group (not just `torch.cuda.empty_cache`).
- GPU availability is refreshed immediately before load.
- Loads are **serialized per device**.
- A VRAM reserve is enforced.
- Cleanup is app-scoped (`posix_fadvise` only on that model's files).
- No VM-wide `drop_caches`.

This is the same "process IS the instance" pattern Omni copied for
`omni_worker.py`.

Ready workers can be reused for batches. Policy advertised on
`/api/capabilities` includes
`reuse_ready_workers_for_batches` and
`unload_workers_after_final_artifacts`.

---

## 7. HTTP API (families)

Auth on all `/api/*`. Public: `GET /health`.

The authoritative maintained read-only TTS schema-inspection routes are:

- `GET /api/schema/tts`
- `GET /api/schema/tts/{model}`

| Family | Examples |
| --- | --- |
| Health | `/health`, `/api/live`, `/api/ready?model=&timeout=` |
| Catalog | `/api/models`, `/api/models/status`, `/api/capabilities`, `/api/devices`, `/api/about`, `/api/diagnostics` |
| Workers | spawn / unload / restart / logs / scale / load |
| Whisper | `/api/whisper/{size}/load|unload` |
| Transcribe | `/api/transcribe`, upload, voice sidecar |
| TTS | sync + async submit, schemas, voices, dry-run, cancel |
| Jobs | status, output, chunks, recovery, rerun, zip, SSE, SRT |
| Voices | upload, play, metadata, rename, delete, transcribe |
| Audio edit | effects, peaks, render artifacts |
| Projects | named bundles under `projects_output/` |
| Setup | install / uninstall / cancel / HF token |
| Maintenance | logs, disk, env, cleanup, shutdown |

### 7.1 `GET /api/devices`

The maintained response is a JSON object with a `devices` collection. Each
device exposes these fields:

| Field | Type | Meaning |
| --- | --- | --- |
| `id` | string | Stable device identifier |
| `name` | string | Human-readable device name |
| `vram_total_mb` | non-negative integer | Total VRAM in megabytes |
| `vram_free_mb` | non-negative integer | Currently free VRAM in megabytes |
| `workers` | list of strings | Worker identifiers (`worker_id` strings) associated with the device |

The byte-based aliases `total_vram_bytes`, `free_vram_bytes`, and
`used_vram_bytes` are obsolete and are not maintained response fields.

Full field-level map: `E:\tts_server\API_REFERENCE.md`.

Discovery file:
`E:\tts_server\output\run\registry\tts_server.json`
(legacy schema: token inline, no `schema_version` / `instance_id`).

---

## 8. Jobs, projects, subtitles

- Jobs = atomic JSON manifests. Temporary jobs expire; named projects do
  not.
- Startup indexes both trees and can resume the first incomplete chunk.
- SRT uses Whisper word timing.
  - Source-guided: keep the script, use ASR as the clock (not forced
    alignment; not "mathematically perfect").
  - ASR-only: caption only what Whisper heard.

Outputs: WAV (lossless) or MP3, optional SRT + timing JSON.

---

## 9. Integration

How peers should call it:

1. Read `output/run/registry/tts_server.json` or probe `127.0.0.1:8300`.
2. Send `X-TTS-API-Token` from `output/run/api_token`.
3. Prefer async submit for long text.
4. Reuse a ready worker; unload after final artifacts if VRAM is tight.

TQ already has `speech_media` + `media_mesh_tts_setup`.
Video Maker has `bridge_tts*.py` and treats TTS as an optional companion
(`http://127.0.0.1:8300`).

Omni also does TTS (MOSS, Qwen Omni talker, MiniCPM). Those are
**different engines**. Do not delete TTS Server because Omni can speak.

---

## 10. Merge notes specific to TTS

**Must preserve**

- Fail-closed path/distro checks until they are rewritten as a unit
- Override isolation (especially `coqui`, `voxtral`, `f5`, `higgs`)
- Selected-file HF downloads (full suno/bark or Canopy Orpheus training
  trees are tens of GB of waste)
- Worker-per-engine process model
- E-local registry (do not fall back to `%LOCALAPPDATA%`)
- Voice library and project battery outputs if the user still wants them

**Biggest share opportunities**

| Weight | Also in | Share method |
| --- | --- | --- |
| `Qwen/Qwen2.5-Omni-7B` | Omni `qwen_omni_7b` | **Same repo.** TTS keeps a selected snapshot under `data/qwen-omni`; Omni under `/opt/omni_studio/models`. Bind/symlink the snapshot. |
| Whisper | Omni transcribe | possible shared weights |
| HuBERT / DAC / SNAC / descript-audio-codec | Omni Audio Lab / ACE / Oute | same families, different pins — share *files* only after hash check |
| `transformers` / `huggingface_hub` / torch wheels | Omni + TQ | share a **wheel cache**, not a venv |

**Do not share venvs with**

- Omni (torch 2.6–2.7 vs TTS cu121 `<2.8` vs several engines **2.8.0**)
- TQ (torch 2.11 + Python 3.13 + vLLM 0.24)
- Voxtral's **vLLM 0.21.0** (TQ is 0.24.0; different ABI)

**Hardcoded E: paths** are everywhere: `app.json`, `setup.sh`,
`config.py`, `PORTABILITY.md`, Start-TTSServer.ps1. A unified installer
that puts the app under `E:\AgentRocko\...` will not boot until those
are parameterized.

See [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md).
