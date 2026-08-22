# Video Maker Editor — full inventory

**Surface catalog:** [appendices/VME-COMPLETE.md](appendices/VME-COMPLETE.md)
(all 159 routes, 46 orchestrator tools, recipe list, **clip/track `$defs`**).
Machine SHA: `contracts/generated/http_routes.v1.json`.

---

**Indexed:** 2026-08-13  
**Authoritative source:** `E:\video-maker-editor`  
**Product version:** `1.2.0`  
**Supported runtime:** **native Windows portable**. The leftover
`linux/` + `wsl/` tree is lineage, not the product.

---

## 1. Identity

| Field | Value |
| --- | --- |
| Display name | video-maker-editor |
| Distro name (legacy) | `linbox-video-maker-editor` |
| Role | Offline personal NLE: timeline, FFmpeg export, AI production |
| Windows exe in this tree | `video-maker-editor.exe` (244,736 bytes) + `webview.dll` — **legacy Linbox child, not the product** |
| Supported product host | `VideoMakerEditor.exe` in `E:\video-maker-editor-portable-test` |
| Sealed build (handoff) | `vme-1.2.0-c864fc28bfeccc488169` / source `f53105728a0702668ff16bb957f7db26f6f33e1e` |
| Start in `app.json` | `python3 -B -u bridge_watchdog.py` |
| Preferred port | **8764** (not guaranteed; launcher may pick another) |
| Auth | per-launch `X-Bridge-Token` |
| Python | `>=3.11,<3.14` (pyproject); no runtime deps declared |

`app.json` still looks like a Linbox child (setup only installs ffmpeg).
The **current architecture doc** is explicit: native Windows is the
product; WSL/QEMU backends are not imported by the native launcher.

---

## 2. Workspace ownership (non-negotiable)

There are **four** related trees. Only the first is source.

| Root | Owner | Role |
| --- | --- | --- |
| `E:\video-maker-editor` | Git / source | Canonical Python, web, contracts, docs, tools |
| `E:\video-maker-editor-windows` | Build system | Launcher, seed, stage, release, updater |
| `E:\video-maker-editor-portable-test` | User install | Persistent personal install; **never wholesale replace** |
| `E:\video-maker-editor-data` | Source-run data | Dev projects, exports, models, settings, cache |

Plus `E:\video-maker-editor-portable-backups` for pre-promotion backups.

A staged `VideoMakerEditor_Data\app` tree is a derivative. Do not edit it
as source. Updates install a new immutable version and flip a pointer.

Source-run data defaults to the **sibling** `-data` directory, not this
checkout. That matters for a merge: projects/exports may not live inside
the source folder you are copying.

---

## 3. How it launches (supported)

```
VideoMakerEditor.exe  (stable portable host)
  -> .vme-update/current.json + versions/<build-id>
  -> versioned bootstrapper
       packaged Python + FFmpeg + FFprobe + WebView2
       exports VME_* env
  -> bridge_watchdog.py
  -> bridge.py on 127.0.0.1:<selected-port>
  -> WebView2 (persistent profile)
```

TTS and Omni are **optional processes**. The editor does not start them
unless an explicit suite workflow says so.

Legacy Linbox start (`app.json`) still exists for the old WSL path and
is not the release path.

---

## 4. Directory tree

### 4.1 Product source (this repo)

**Bridge / backend (top-level `bridge_*.py`):**

| File | Owns |
| --- | --- |
| `bridge.py` | HTTP server, bytecode/env policy, dispatch |
| `bridge_watchdog.py` | Supervise bridge |
| `bridge_core.py` | Paths, logging, DATA_DIR |
| `bridge_runtime.py` | Process/runtime |
| `bridge_portable_env.py` | E-local env containment |
| `bridge_project.py` | Project model / CAS revisions |
| `bridge_tools.py` | Tool dispatch + render preflight |
| `bridge_render_contract.py` | Render contract v2 |
| `bridge_reliability.py` | Bounded executors, admission, jobs |
| `bridge_storage.py` | Storage reports / cleanup |
| `bridge_cache.py` | Preview / analysis cache |
| `bridge_gpu.py` | **nvidia-smi only** (never imports torch) |
| `bridge_models.py` | RealESRGAN / RIFE ONNX registry |
| `bridge_acquisition.py` | Bounded HF/file downloads |
| `bridge_beats.py` | Beat analysis + reactors |
| `bridge_anim.py` | Animation helpers |
| `bridge_ai.py` / `bridge_ai_media.py` / `bridge_ai_production.py` / `bridge_ai_skills.py` | AI surfaces |
| `bridge_llm_*.py` | Providers, credentials, JSON, settings |
| `bridge_openai_transport.py` / `bridge_xai_transport.py` | Paid media APIs |
| `bridge_codex_*.py` / `bridge_grok_*.py` | Agent connections + login jobs |
| `bridge_orchestrator.py` + `bridge_orchestrator_tools.py` + `bridge_orchestrator_tool_worker.py` | Multi-agent plan loop |
| `bridge_model_worker.py` | Isolated model/ONNX worker |
| `bridge_tts.py` + `bridge_tts_providers.py` + `bridge_tts_settings.py` + `bridge_tts_workflow.py` | TTS companion + timeline jobs |
| `bridge_omni_tools.py` | **Allowlisted Omni HTTP** |
| `bridge_suite_companions.py` | TQ / TTS discovery + health |
| `bridge_api_contract.py` + `bridge_api_ai_xai_contract.py` + `bridge_generated_contracts.py` | Route/schema facades |
| `discovery.py` | AppHub schema-v2 publisher (best in the suite) |

**Packages:**

| Path | Role |
| --- | --- |
| `bridge_http/` | Controller registry + domain routers |
| `bridge_services/` | `ffmpeg.py`, `orchestrator.py`, `projects.py`, `render_jobs.py` |
| `audiogen/` | Full offline music/SFX engine (51 recipes) |
| `web/` | WebView UI |
| `contracts/` | Versioned JSON contracts + generated route registry |
| `docs/` | Architecture, HTTP, TTS batch, storage, release |
| `tests/` | Small focused pytest set |
| `tools/` | Huge quality/remediation/smoke catalog (200+ scripts) |
| `agent-tools/codex-browser-control/` | Codex browser harness |
| `pyproject.toml` / `package.json` | Quality tooling only |

**Frontend (`web/`):**

- `index.html`, `style.css`, `types/editor.d.ts`
- `web/src/app.js` boot
- `api.js`, `vme_registry.js`
- `project/` (state, persistence, serialization, drafts, presentation)
- `timeline/` (schema, operations, commands, drag/trim, keyframes, transitions, view)
- `player.js`, `render.js`, `media-library.js`, `gpu.js`, `storage.js`
- AI/TTS panels: `ai_panel.js`, `ai_production_panel.js`, `ai_settings.js`,
  `ai_xai_panel.js`, `tts_panel.js`, `tts_settings.js`, `ttsgen.js`,
  `audiogen.js`, `production_tracks.js`
- `contracts/typed_contracts.js` + `generated/contracts.js`

### 4.2 `audiogen/` (no GPU, no torch)

51 recipes: 36 NumPy + 15 FluidSynth; 44 music + 7 SFX.

```
audiogen/
  public.py, compose.py, form.py, harmony.py, events.py, humanize.py
  recipes/numpy/*   (synthwave, techno, dnb, trap, acid, …)
  recipes/midi/*    (folk, jazz, orchestral, piano, …)
  recipes/sfx/*     (riser, impact, whoosh, rain, wind, vinyl, drone)
  synth/            (subtractive, FM, physical, pad, perc, wavetable)
  synth/effects/    (filters, dynamics, modulation, time)
  midi/engine.py + render.py   (FluidSynth)
  setup/            (install, soundfont, jobs, paths)
```

Windows music runtime is vendored at
`models/music-py-win-cp313-x86_64/`:

- numpy 2.4.4
- scipy 1.17.1
- mido 1.3.3
- pyfluidsynth 1.3.4

Linux twin: `models/music-py/`. Empty stub: `music-py-win-cp313-unknown/`.

SoundFonts: default `FluidR3Mono_GM.sf3` (23,712,790 bytes, SHA-256
`2aacd036…`, MuseScore MIT, pin `1a4bd0feb9378cd145418dbcb40246980ca1013d`).
Canonical install is `<data>/models/soundfonts/…`, not the checkout copy.

This stack is **self-contained**. It must not be replaced by Omni ACE-Step
or MiniMax; those are different products (neural music vs symbolic).

### 4.3 Local quality models (ONNX, not PyTorch)

`bridge_models.py` registry:

| Id | Task | Repo | Pin | Bytes | SHA-256 |
| --- | --- | --- | --- | --- | --- |
| `realesrgan-x4plus-onnx` | 4× upscale | `tamnvcc/RealESRGAN-onnx` | `9db3ad96…` | 33,606,180 | `0a06c68f…` |
| `rife-fp32-onnx` | frame interp | `FuryTMP/RIFE_fp32` | `e780e811…` | 21,604,631 | `6a31074c…` |

Runtime: **onnxruntime** in a worker process. The bridge never imports
CUDA/torch. Live TQ qualification noted these can be missing; FFmpeg
Lanczos + `minterpolate` are the fallbacks.

Present in this source tree under `models/realesrgan-x4plus-onnx/` and
`models/rife-fp32-onnx/`. `models/hf-cache/` is a small unused/partial
HF cache (logs + CACHEDIR.TAG). `models/quality/` is empty (install
target for versioned copies).

### 4.4 Generated / evidence (do not merge as product)

| Path | What |
| --- | --- |
| `audit-remediation-evidence/` | Phase 00–15 dumps: thousands of dll/png/wav/json. **Not source.** |
| `cache/`, `exports/`, `projects/`, `output/`, `logs/`, `state/`, `downloads/` | Dev-run data that *should* live in `-data` |
| `reports/` | PNG/JSON/MP4 evidence |
| `node_modules/typescript/` | Dev typecheck only |
| `linux/` + `wsl/ext4.vhdx` (~1.06 GiB) | Legacy Linbox payload; checksummed until explicit removal |
| `codex/video/` | Sample mp4s |

`pyproject.toml` `dependencies = []`. Runtime is assembled by the
Windows release builder, not pip.

`package.json` only has TypeScript 5.9.3 as a devDependency.

---

## 5. Runtime and portability

### 5.1 Native portable rules

- Loopback only.
- Per-launch session token.
- Persistent data roots on E: projects, exports, models, settings,
  state, cache, logs, extensions, downloads.
- Immutable version directories under the install; updater never overlays
  the active version.
- `bridge_portable_env.py` + Grok/Codex workers force `HOME`,
  `LOCALAPPDATA`, temp, XDG onto E-local dirs.

### 5.2 Ports

| Port | Meaning |
| --- | --- |
| **8764** | Preferred native bridge |
| other | Chosen if 8764 is taken |
| 9764 | Historical Windows→WSL portproxy to 8764 (legacy) |

`BUILTIN_COMPANIONS` is only **TQ** (`:10090`, Bearer `env:TQ_AUTH_TOKEN`)
and **TTS** (`:8300` / UI `:9300`). **Omni is not builtin.**
`bridge_omni_tools.py` looks up AppHub id `omni_studio` (historical
ports 8200 / 9200 / 10200). VME never starts those processes.

Local TTS fallbacks when the companion is down: `windows`,
`edge_online`, `piper`. Default order:
`tts_server → edge_online → windows`. Default profile is still
`provider=tts_server`, `model=edge`, `voice=en-US-JennyNeural`.

Hidden legacy LLM alias: `llama_cpp` → `http://127.0.0.1:18570/v1`
(so old settings still load).

Some generated catalogs still default TQ to **9090**. Current TQ is
**10090**. Discovery must win. VME never kills a process occupying 8764.

### 5.3 Discovery (schema v2 — suite baseline)

`discovery.py` is the most complete AppHub client:

- `schema_version: 2`
- `instance_id`
- endpoint roles (primary / loopback / WSL / LAN)
- `auth.token_file` (relative, not inline secret)
- PID-safe unpublish

TQ, Omni, and TTS still publish older shapes. A merged app should adopt
this schema.

---

## 6. Dependencies (tight)

### 6.1 Always required

- Packaged CPython
- FFmpeg + FFprobe (`bridge_services/ffmpeg.py`) — NVENC used when
  present (`-gpu N`)
- WebView2
- stdlib + the vendored numpy/scipy/mido/fluidsynth for audiogen

### 6.2 Optional

| Dep | When |
| --- | --- |
| onnxruntime | RealESRGAN / RIFE |
| nvidia-smi | GPU panel (CSV only) |
| TTS Server | narration / SRT |
| Omni Studio | Comfy / ACE / Audio Lab / omni workers |
| TQ Server | fleet / orchestration companion |
| `openai-codex` hashed wheels | Codex SDK connection |
| `grok.exe` | Grok Build connection |
| xAI / OpenAI API keys | Imagine / GPT Image / Sora |

No PyTorch, no transformers, no vLLM in the editor process. Keep it
that way. Importing torch in the bridge would steal VRAM.

### 6.3 AI provider matrix

| Provider id | Surface | Media? |
| --- | --- | --- |
| `openai_compat` | generic HTTP | no |
| `openai_api` | official API | GPT Image + Sora (Sora marked deprecated, shutdown 2026-09-24) |
| `lm_studio` | local OpenAI HTTP | no |
| `openrouter` | hosted router | no |
| `xai_api` | xAI | Imagine image/video |
| `tq_server` | companion | provider-specific |
| `codex_sdk` | OpenAI Codex CLI | no media |
| `grok_build` | Grok Build CLI (sterile, no tools) | no Imagine |

---

## 7. Architecture

```
WebView UI  (web/src/*)
    |
  GET/POST 127.0.0.1:8764  + X-Bridge-Token
    |
bridge.py  -> generated route registry (contracts/generated/http_routes.v1.json)
    |
  domain controllers (bridge_http/domains)
    |
  +-- projects / CAS revisions
  +-- FFmpeg render jobs
  +-- audiogen
  +-- beats / keyframes / effects
  +-- TTS workflow  ----optional----> TTS :8300
  +-- Omni tools   ----allowlist----> Omni :9200
  +-- suite companions -------------> TQ :10090
  +-- xAI / OpenAI media
  +-- Codex / Grok agent connections
```

Generated registry now: **159 routes** across 12 domains. Older docs say
140, 148, or 158 — treat `contracts/generated/http_routes.v1.json` as
authority. `docs/http_api.md` is stale.

Domains (current inventory): `ai` 52, `tts` 28, `system` 17, `project` 17,
`audio` 10, `media` 8, `models` 6, `render` 6, `beats` 6, `storage` 4,
`tools` 3, `gpu` 2.

Discovery still publishes version **`"1.0.0"`** while the product is
1.2.0. Registry name is `video_maker_editor` (underscores). Watchdog
still reads leftover parent names `TQ_APP_DIR` / `TQ_BRIDGE_LOG_DIR`.

Render contract v2 + project schema v1 live under `contracts/` and
`docs/`. Optimistic concurrency uses `change_token` /
`expected_change_token`.

GPU: FFmpeg NVENC with explicit `-gpu` index. AI upscale/RIFE only if
the ONNX models are installed. Bridge itself allocates no VRAM.

---

## 8. Omni / TTS allowlists (already designed for a suite)

`bridge_omni_tools.py` is **not** an open HTTP proxy.

Read routes include `/api/live`, `/api/session`, `/api/capabilities`,
devices, workers, workflows, outputs, jobs, Comfy instances/models/nodes,
ACE-Step and Audio Lab status/state/jobs.

Action routes: worker spawn/stop, job cancel, workflow run, ACE-Step
load/unload/generate, Audio Lab load/unload/generate.

Timeouts: probe 0.75s, default 3s, action up to 600–900s. Response cap
512 KiB. Loopback hosts only. Token redacted before it reaches prompts.

TTS is a first-class editor feature (28 routes) that can talk to the
companion or other providers. Batch contract: `docs/tts_batch_contract.md`.

---

## 9. Existing docs (index)

Under `E:\video-maker-editor\docs\`:

| Doc | One line |
| --- | --- |
| `current_architecture.md` | Native Windows product architecture |
| `architecture_boundaries.md` | Frontend/backend dependency direction |
| `http_api.md` | Auth, bounds, jobs |
| `generated_http_routes.md` | Generated route dump |
| `project_api_schema.md` / `project.schema.json` | Project contract |
| `render_contract_v2.md` | Export |
| `audiogen.md` | 51-recipe music engine |
| `tts_batch_contract.md` | Timeline TTS |
| `ai_provider_and_media_integrations.md` | Codex/Grok/xAI/OpenAI |
| `ai_provider_routing.md` | Presets |
| `ai_orchestrator_*.md` | Orchestrator API |
| `storage_lifecycle_contract.md` | What may be deleted |
| `native_windows_support.md` / `CODEX_WINDOWS_PORTABLE_HANDOFF.md` | Port + build |
| `application_directory_and_data_preservation_report_2026-07-20.md` | **Do not destroy portable-test** |
| `legacy_linux_archive.md` | Why linux/ still exists |
| `release_qualification.md` | Phase 15 promotion |

---

## 10. Merge notes specific to Video Maker

**Must preserve**

- Native Windows host + immutable version + shared data roots
- `E:\video-maker-editor-portable-test` and `-data` as distinct from source
- Generated HTTP contracts
- Schema-v2 discovery
- Audiogen (offline, no GPU) as a local fallback when Omni is down
- ONNX upscale/RIFE pins + hashes
- Allowlisted Omni/TTS clients
- "Bridge never imports torch"

**Already a suite companion.** The merge should keep VME as the
timeline/render process, not fold Omni/TTS into `bridge.py`.

**Do not copy into the unified app**

- `audit-remediation-evidence/` (gigabytes of dll/png leftovers)
- `node_modules/`
- leftover `linux/` + `wsl/` unless the user explicitly wants the archive
- `tools/` smoke scripts (keep a curated subset for qualification)

**Port / URL drift**

Fix generated TQ default 9090 → 10090 (or drop the default entirely).

**FFmpeg** is this app's heavy binary, analogous to torch in the others.
Share one packaged FFmpeg with the suite rather than three copies.

See [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md).
