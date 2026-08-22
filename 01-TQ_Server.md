# TQ Server — full inventory

**Surface catalog:** [appendices/TQ-COMPLETE.md](appendices/TQ-COMPLETE.md)
(every agent module, profile, skill, `tq_coding` map, test name).
**Every HTTP path:** [appendices/TQ-HTTP-COMPLETE.md](appendices/TQ-HTTP-COMPLETE.md).
**All 59 profile floors:** [appendices/TQ-PROFILE-FLOORS.md](appendices/TQ-PROFILE-FLOORS.md).
**All first-party test names:** [appendices/TQ-TESTS.md](appendices/TQ-TESTS.md)
(569 `test_*.py` + 105 `live_*.py`).
**Live VHDX (`/opt/models`, torch 2.11.0+cu130, vLLM 0.26.0):**
[appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md).
**Env encyclopedia:** `docs/env_vars.md` (do not invent `TQ_*`).

---

**Indexed:** 2026-08-13  
**Authoritative source:** `E:\linux\template\app\apps\TQ_Server`  
**This directory is its own Git repository.** Do not treat the surrounding
Linux template as part of TQ.

---

## 1. Identity

| Field | Value |
| --- | --- |
| Display name | TQ Server |
| Package name | `tq-server` |
| Version | `0.1.0.dev0` (`pyproject.toml`) |
| Distro | `linbox-TQ_Server` |
| Role in the suite | Local-first agent workbench and **suite coordinator** |
| Windows exe | `linux_template.exe` + `webview.dll` |
| Python | **exactly 3.13.\*** at `/opt/tq-python` |
| uv | **exactly 0.11.28** |
| Setup | `bash /opt/app/scripts/ensure_setup.sh` |
| Start | `bash /opt/app/scripts/start_tq.sh` → `bridge_watchdog.py` |
| Declared port | **10090** (`app.json` `port` and `bridge_port`) |
| Auth | `Authorization: Bearer <TQ_AUTH_TOKEN>` (deny-by-default) |
| Snapshot | `false` |

`app.json`:

```json
{
  "name": "TQ Server",
  "distro": "linbox-TQ_Server",
  "setup": "bash /opt/app/scripts/ensure_setup.sh",
  "start": "bash /opt/app/scripts/start_tq.sh",
  "port": 10090,
  "bridge_port": 10090
}
```

What it is: a verification-first agent harness. It runs coding, research,
browser automation, multi-agent orchestration, durable artifacts, Canvas UI,
local llama.cpp + vLLM fleets, LM Studio, hosted providers, and native
Codex SDK / Grok Build CLIs. It already has typed adapters for Omni, TTS,
Video Maker, and Media Buddy.

What it is not: a media generator. It must not duplicate Omni's Comfy/audio
orchestrator or TTS's engine workers.

---

## 2. How it launches

```
Windows: linux_template.exe + webview.dll
  -> WSL distro linbox-TQ_Server  (disk: E:\linux\template\app\apps\TQ_Server\wsl\ext4.vhdx)
    -> scripts/ensure_setup.sh
    -> scripts/start_tq.sh
         exports BRIDGE_PORT from app.json (10090)
         creates/reads .setup_state/bridge_token as TQ_AUTH_TOKEN
         exec /opt/tq-python/bin/python3 -B bridge_watchdog.py
           -> updates Codex SDK + Grok Build (scripts/update_cli_sdks.py)
           -> starts bridge.py (singleton lease keyed by TQ_APP_DIR)
```

Development entry points: `bridge.py`, `bridge_watchdog.py`, `tq.py`.

`tq.py` is a small argparse CLI (no click/typer). Today it only has
`agent wake-up` — a compact local memory dump for pasting into another
agent. It does not start the server.

Watchdog + bridge hold a kernel-backed singleton lease. A second launch of
the same child tree exits cleanly.

---

## 3. Directory tree (source vs state)

### 3.1 Product source (keep)

| Path | Purpose |
| --- | --- |
| `app.json` | Launcher contract |
| `AGENTS.md` | Agent work rules for this repo |
| `README.md` | Product intro + setup |
| `pyproject.toml` | Canonical Python declaration |
| `uv.lock` | Canonical resolver lock |
| `requirements.txt` | Deployment floor for `setup.sh` |
| `requirements-lock.txt` | pip-export of the lock |
| `regenerate_lockfile.py` | stdlib-only lock exporter (requires uv 0.11.28) |
| `bridge.py` / `bridge_common.py` / `bridge_watchdog.py` | HTTP UI + API + supervision |
| `runtime_singleton.py` | Singleton lease |
| `tq.py` | Local CLI |
| `setup.sh` | WSL provision: llama.cpp forks, vLLM, Python, Node |
| `ui.html` + `pages/` + `styles/` | Served UI |
| `agent/` | Agent harness (109 modules, 58 profiles) |
| `shared/` | Ports, fleet, hub, proxies, model recipes, credentials |
| `llama/` | GGUF listing, llama.cpp proxy, service lifecycle |
| `vllm_services/` | vLLM setup, TurboQuant patches, proxy |
| `remote_api/` | OpenAI-compatible / OpenRouter / LM Studio / Codex worker |
| `tq_kernel/` | Event-sourced kernel (SQLite store, projections, SSE) |
| `tq_runtime/` | Runtime coordinator, tools, write gateway, artifacts |
| `tq_coding/` | Coding workflow, patch, review, verifier, LSP |
| `tq_eval/` | Isolated evaluator / red-team / scoring |
| `tools/` | Agent tools including creator-suite adapters |
| `proto/` | gRPC `agent.proto` + generated stubs |
| `scripts/` | Bootstrap, start, Node/Python runtime, smoke gates |
| `docs/` | Evergreen product docs + ADRs |
| `tests/` | Large pytest tree (hundreds of tests) |
| `hooks/` | Session save scripts |
| `subject_adapters/` | TQ turn / coding workflow adapters |
| `telemetry/` | OTel spans + query CLI |
| `presets.json` | Operator presets (runtime state that lives next to source) |
| `app_integrations.json` | Companion app map |
| `app_integrations.example.json` | Template |
| `generate_tq_metadata.py` | TurboQuant metadata helper |
| `test_tq.sh` / `test_vllm.sh` | Shell test drivers |

### 3.2 `agent/` (the product core)

109 modules. Generated inventory: `app_modules_inventory.md` (do not
hand-edit; regenerate with `tools/gen_module_inventory.py`).

Notable subsystems:

- **Loop / orchestration:** `agent_loop.py`, `agent_orchestrator.py`,
  `agent_dispatch.py`, `agent_router.py`, `agent_pool.py`,
  `agent_cascade.py`, `agent_committee.py`, `agent_triad.py`,
  `agent_leadteam.py`, `agent_dual_system.py`
- **Memory / RAG:** `agent_memory.py`, `agent_rag.py`,
  `agent_embeddings.py`, `agent_embedding_indexes.py`,
  `hindsight_memory.py`, `hindsight_context.py`
- **Skills:** `agent_skill_library.py`, `agent_skill_router.py`,
  `agent_skill_forge.py`, `curated_skills/` (33 JSON),
  `native_skills/` (17 md + 6 yaml), `skills/` (learned runtime, ignored)
- **Sandbox / git:** `agent_sandbox.py`, `agent_sandbox_backends.py`,
  `agent_sandbox_shell.py`, `agent_worktrees.py`,
  `workspace_control*.py`, `managed_git_publication.py`
- **Local models:** `agent_model.py`, `agent_model_capabilities.py`,
  `agent_lora_pipeline.py`, `agent_prm.py`, `agent_prm_trainer.py`
- **Connectors:** `connectors/` (GitHub CLI, providers, SDK, runtime)
- **Profiles:** 58 markdown profiles including suite specialists:
  `orchestrator`, `speech-specialist`, `omni-technical-specialist`,
  `comfyui-specialist`, `video-editor-specialist`,
  `video-editor-technical-specialist`, `audio-creator`, `image-creator`,
  `video-creator`, `real-media-specialist`

### 3.3 `shared/`

| File | Role |
| --- | --- |
| `ports.py` | Canonical port ranges |
| `fleet_controller.py` | llama/vLLM load/unload/health |
| `hub.py` + `hub_download_worker.py` | Hugging Face downloads |
| `model_recipes.py` | Named load recipes (`POST /api/fleet/load`) |
| `model_browser.py` / `model_inspector.py` / `model_artifacts.py` | Model FS + GGUF inspect |
| `proxy_base.py` / `proxy_routes.py` | Streaming proxies |
| `service_base.py` / `service_facade.py` / `service_handlers.py` | Process lifecycle |
| `credentials.py` | Vault |
| `config_engine.py` | Config |
| `event_bus.py` | Internal events |
| `artifact_store.py` | Content-addressed artifacts |
| `trust_remote_code_gate.py` | HF `trust_remote_code` allowlist |
| `port_kill.py` | Port reclaim |

### 3.4 `tools/` (suite-facing)

These are the merge-critical adapters:

- `media_mesh_tools.py` — suite status, readiness, TTS/Omni setup, video recipe
- `creator_suite_tools.py` / `creator_suite_contracts.py` / `creator_media_tools.py`
- `app_capability_tools.py` — generic discovered-app client
- `suite_app_runtime_tools.py` — start/stop native companion windows
- `comfyui_tools.py` / `comfyui_compiler.py` — Omni ComfyUI
- plus browser, canvas, connectors, memory, web search, workspace index

### 3.5 Runtime / generated (do not treat as source)

| Path | What it is | Notes |
| --- | --- | --- |
| `wsl/ext4.vhdx` | Live WSL disk | ~537 GiB apparent; **not a cache** |
| `linux/ubuntu-base.tar.gz` | Distro bootstrap | 28.6 MiB |
| `linux/rootfs.setup_hash` | Setup stamp | 8 bytes |
| `.setup_state/` | Runtimes, tokens, stamps | Preserve |
| `memory/models/` | Bundled ONNX NLP | embedding + NER + NLI |
| `prm_models/` | Trained PRM `.npz` snapshots | operator learning state |
| `cache/` | Small tool-format cache | rebuildable |
| `isolated_side_work/` | Side Next.js labs | each has its own huge `node_modules` (~17k files). **Not product runtime.** |
| `tests/` | ~680+ pytest modules | keep |
| `codex/` | Test scratch | ignore as product |
| `__pycache__/` | bytecode | ignore |
| `linux_template.exe`, `webview.dll` | Windows host | keep packaged |

`code_critic/` and `workflows/` exist but are empty of source files.

### 3.6 Bundled local NLP (no download)

`memory/models/`:

- `embedding/` — `model.onnx` + `tokenizer.json` + `vocab.txt`
- `ner/` — `model.onnx` + `vocab.txt`
- `nli/` — `model.onnx` + `merges.txt` + `vocab.json`

These are ONNXRuntime + tokenizers, not PyTorch. They are the one model
set that already lives in the Windows source tree.

---

## 4. Runtime and portability

### 4.1 Layout inside WSL

| Linux path | Role |
| --- | --- |
| `/opt/app` | Live source (this repo, typically bind/copied) |
| `/opt/tq-python` | Pinned CPython 3.13.14 |
| `/opt/tq-tools` + `/opt/node` | Official Node **22.23.1** (SHA-checked) |
| `/opt/models` | GGUF / safetensors / vLLM weights (`TQ_MODELS`) |
| `/opt/llama-stock` | llama.cpp upstream |
| `/opt/llama-buun` | buun fork |
| `/opt/llama-rotor` | TurboQuant / RotorQuant fork |
| `/opt/llama-prism` | Prism fork |
| `/var/lib/tq-server/agent_runtimes/codex` | Codex HOME (default) |
| `/opt/app/.setup_state` | stamps, tokens, selected vLLM version |

`TQ_MODELS_HOST` can bind a host folder onto `/opt/models`. This is the
intended hook for a shared **weight** store (GGUF/safetensors).

TQ’s Hugging Face / torch / vLLM **blob caches** are separate:

```
HF_HOME / HF_HUB_CACHE     /var/cache/tq-bridge/huggingface[/hub]
TRANSFORMERS_CACHE         /var/cache/tq-bridge/transformers
TORCH_HOME                 /var/cache/tq-bridge/torch
VLLM_CACHE_ROOT            /var/cache/tq-bridge/vllm
```

SQLite memory prefers `/var/lib/tq-bridge/memory/` (Linux ext4). The
in-repo `memory/` tree is last-resort; DrvFS SQLite corrupts.

Baked ONNX sources if missing: `sentence-transformers/all-MiniLM-L6-v2`,
`dslim/bert-base-NER`, `valhalla/distilbart-mnli-12-3`.

`linux/rootfs.setup_hash` = `96dc96f5`. Grok baseline CLI **0.2.103**.
Grok media path uses `ffmpeg`, but `setup.sh` does **not** apt-install it.

### 4.2 Portability contract

- Application-owned source, models, caches, credentials stay in this
  child repo or its E-backed VHDX.
- WSL2 is **not** a sealed GPU box: CUDA uses the Windows driver; mmap
  pages appear in `vmmem`.
- TQ refuses unsafe local loads before spawning an engine (weights +
  vision projector + worst-case KV + reserve).
- It does **not** silently shrink the requested context.
- `BRIDGE_PORT` default in `docs/env_vars.md` is still written as `9090`.
  **The installed `app.json` is 10090.** Video Maker's generated TQ
  default still says 9090 in some catalogs. Discovery must win.

### 4.3 Ports (`shared/ports.py`)

| Range | Default | Env override | Use |
| --- | --- | --- | --- |
| Bridge / UI / API | **10090** | `BRIDGE_PORT` | Single process |
| Fleet (llama.cpp) | 8080–8119 | `FLEET_PORT_MIN/MAX`, `LLAMA_PORT_MIN/MAX` | Real listeners |
| vLLM proxy window | 8000–8119 | `VLLM_PORT_MIN/MAX` | Covers legacy `vllm serve --port 8000` plus fleet |
| Remote-API virtual | 9100–9199 | `REMOTE_API_PORT_MIN/MAX` | **Not bound.** Addressing keys for `/api/remote/proxy/<port>/` |

No collision with Omni 8200/9200, TTS 8300/9300, or Video Maker 8764,
except the historical 9090 default that some peers still assume.

### 4.4 Key environment variables

Full list: `docs/env_vars.md`. Merge-relevant subset:

| Var | Default | Meaning |
| --- | --- | --- |
| `TQ_AUTH_TOKEN` | from `.setup_state/bridge_token` | Required unless `TQ_AUTH_DISABLED=1` |
| `BRIDGE_PORT` | app.json / 9090 docs | Bind port |
| `TQ_MODELS` | `/opt/models` | Weight root |
| `TQ_MODELS_HOST` | empty | Host path to mount onto `TQ_MODELS` |
| `TQ_PYTHON` | `/opt/tq-python/bin/python3` | Sole interpreter |
| `TQ_VLLM_VERSION` | empty | Highest-precedence vLLM pin |
| `TQ_DEFAULT_VLLM_VERSION` | **0.24.0** | First-install fallback |
| `TQ_CLI_SDK_AUTO_UPDATE` | `1` | Update Codex + Grok at start |
| `TQ_HUB_MAX_CONCURRENT_DOWNLOADS` | 4 | HF download slots |
| `TQ_HUB_MEMORY_LIMIT_BYTES` | 4 GiB | cgroup ceiling for hub workers |
| `TQ_USE_LOCKED_DEPS` | `auto` | lock vs floor |
| Feature flags | `.bridge-flags` next to `bridge.py` | `VAR=VALUE` via setdefault |

Launcher does **not** honor `VAR=value` in `app.json`'s `start` string.

---

## 5. Dependencies

### 5.1 Python product extras (`pyproject.toml`)

Requires Python `==3.13.*`.

**Core:** cryptography, huggingface-hub, keyring, `lmstudio==1.5.0`,
`openai-codex==0.144.4`, pydantic 2.x, PyYAML, urllib3.

**Optional extras:**

| Extra | Packages | Why |
| --- | --- | --- |
| `local-models` | **`torch==2.11.0`**, safetensors | Metadata / optional local workflows. **This is not the vLLM torch.** |
| `nlp` | numpy, **onnxruntime**, tokenizers `>=0.22,<0.23` | Bundled ONNX memory models |
| `grpc` | grpcio, protobuf | Generated agent stubs |
| `browser` | camoufox, browserforge, playwright, psutil | Camoufox automation |
| `documents` | pypdf | RAG / docs |
| `mcp` | mcp | Optional MCP server |
| `analytics` | duckdb | Trajectory query |

`setup.sh` installs **all extras** into the one `/opt/tq-python` environment.
There is no second product venv.

### 5.2 Lock / setup policy

- Canonical declaration: `pyproject.toml`
- Canonical lock: `uv.lock`
- Deployment lock: `requirements-lock.txt` (generated, never `pip freeze`)
- `requirements.txt` must stay a subset of pyproject names
- `torch==2.11.0` forces `setuptools<82` (advisory PYSEC-2026-3447 is
  fixed in setuptools 83 — do not override)
- A torch upgrade is a **coordinated vLLM + TurboQuant migration**

### 5.3 Native / compiled stacks (the heavy ones)

Built by `setup.sh` into the VHDX, not declared in pyproject:

**Four llama.cpp trees, SHA-pinned:**

| Name | Path | Repo | Pin (default) |
| --- | --- | --- | --- |
| stock | `/opt/llama-stock` | `ggml-org/llama.cpp` | `571d0d540df04f25298d0e159e520d9fc62ed121` |
| buun | `/opt/llama-buun` | `spiritbuun/buun-llama-cpp` | `dd48dd86b69bae756daeb439fbb2c45b7d51fee5` |
| rotor | `/opt/llama-rotor` | `johndpope/llama-cpp-turboquant` @ `feature/planarquant-kv-cache` | `fc3d1b6566fa37be532e1153e11c35ceabc13f84` |
| prism | `/opt/llama-prism` | `PrismML-Eng/llama.cpp` @ `prism` | `7529fdaaf99ffdc5ca71ace9c7409a56b27ad92f` |

Each is CMake-built with CUDA. Rotor/buun get `-DGGML_CUDA_FA_ALL_QUANTS=ON`.
The only spawned binary is `llama-server`.

**vLLM + TurboQuant:**

- Script: `vllm_services/setup_vllm.sh`
- Default version: **0.24.0**
- Selected version persisted at `/opt/app/.setup_state/vllm_selected_version`
- Setup also pins **`transformers>=5.5.1,<6`** (vLLM 0.24 wants `>=5.5.3`),
  FlashInfer + matching cubins from `https://flashinfer.ai/whl`, and
  re-pins `huggingface-hub>=1.5,<2`. That is **incompatible** with Omni’s
  `transformers>=4.45,<5` and `huggingface_hub<1`.
- Patches in `vllm_services/turboquant/`:
  - `triton_attn_modified.py`
  - `triton_turboquant_decode.py`
  - `triton_turboquant_kv_update.py`
  - `turboquant_kv_cache.py`
  - `turboquant_metadata.py`
- Prelude: `vllm_services/prelude/sitecustomize.py`

**Other provisioned tools:**

- `bubblewrap` (`bwrap`) — required by Grok 1.x denied-path rules
- Node 22.23.1 official Linux x64, SHA-256 verified
- `scripts/native_agent_bin/{node,npm,npx}` shims prefer `/opt/node`
- Codex SDK + Grok Build updated every clean start

The lock **does not** pin CUDA driver, llama.cpp binaries, GGUF files,
mmproj files, or the WSL base image.

### 5.4 What is downloaded at first run vs baked

| Item | When |
| --- | --- |
| Ubuntu base + VHDX | Packaged |
| Python 3.13, Node, bubblewrap | `setup.sh` |
| Four llama.cpp clones + CUDA builds | `setup.sh` (hours on cold CUDA) |
| vLLM + TurboQuant | `setup.sh` / UI update |
| Codex SDK / Grok Build | every start (non-fatal if offline) |
| Playwright / Camoufox engines | separate, not in Python lock |
| GGUF / safetensors / Hub models | operator download into `/opt/models` via Hub UI |
| Bundled ONNX memory models | already in `memory/models/` |

---

## 6. AI / GPU / inference

### 6.1 Engines

| Engine | How loaded | Weights |
| --- | --- | --- |
| llama.cpp (`llama-server`) | fleet spawn, one binary per endpoint | GGUF under `/opt/models` |
| vLLM | fleet spawn, TurboQuant patches | HF / safetensors / NVFP4 under `/opt/models` |
| LM Studio | `remote_api/lmstudio.py` + Windows loopback relay | LM Studio's own store |
| Hosted OpenAI-compat / OpenRouter | virtual ports 9100–9199 | none local |
| Codex SDK / Grok Build | native CLI runtimes | none local |
| ONNX (embedding/NER/NLI) | onnxruntime in-process | `memory/models/` |

### 6.2 Named recipes (`shared/model_recipes.py`)

Recipes are the canonical `POST /api/fleet/load` bodies. Ready / local
examples (paths are under `/opt/models`):

| Recipe id | Engine | Notes |
| --- | --- | --- |
| `gemma-4-31B-NVFP4` | vLLM | Hopper-only (sm_90+). Refused on 3090/3060. |
| `qwopus-3.5-27B-FP8` | vLLM | 24 GB, Hermes tools |
| `qwen3.5-35B-A3B-Q4` | llama.cpp | MoE + mmproj; superseded |
| `qwen3.6-27B-Q4` | llama.cpp | April 2026 multimodal flagship |
| `qwen3.6-27B-Q3-2x32K` | llama.cpp | Qualified secondary coder |
| `qwen3.6-27B-NVFP4-vllm-1x16K` | vLLM | Incompatible with Ampere |
| `ternary-bonsai-27B-AWQ-vllm-2x16K` | vLLM | **Primary local coding worker (8/10)** |
| `ornith-1.0-9B-Q4-4x32K` | llama.cpp | Fast narrow worker |
| `nanbeige4.2-3B-Q8-6x32K` / `nanbeige4.1-3B-Q4-8x32K` | llama.cpp | High-concurrency readers |
| `ui-tars-1.5-7B`, `holo2-4B`, `dots-ocr-1.5` | local vision | UI / OCR |
| plus external/cloud: `qwen3-coder-480B`, `glm-5.1`, `deepseek-v3.2-NVFP4`, `llama-4-scout/maverick`, `kimi-k2.5`, `deepseek-v4`, `ui-tars-2` | external / blocked | not local 36 GB |

Hardware assumed in docs: RTX 3090 24 GB + RTX 3060 12 GB.

### 6.3 GPU policy

- Fleet load/unload with VRAM drain waits (`TQ_VRAM_DRAIN_*`).
- Admission accounts for weights, mmproj, KV, engine overhead, host
  pressure, explicit GPU reserve.
- Heavy suite stages (Omni / TTS / Comfy) are serialized unless the
  operator picks a concurrent layout.
- `GET /api/gpus/stream` SSE for the UI.

TQ does **not** run ComfyUI, Stable Audio, or TTS engines itself.

---

## 7. Architecture

```
WebView (ui.html, pages/dashboard.html, pages/settings.html)
        |
   bridge.py  :10090   (auth, static, API, AppHub publish)
        |
  +-----+------+-----------+------------+--------------+
  |            |           |            |              |
tq_kernel   tq_runtime   agent/     llama/vllm     remote_api
events       tools        loop       fleet          OpenAI proxies
  |            |           |
  +------------+-----------+---- tools/creator_suite_* ----> Omni / TTS / VME
```

- `tq_kernel`: SQLite event store, projections, backups, SSE.
- `tq_runtime`: policy, providers, write gateway, artifacts.
- `tq_coding`: typed coding workflow (plan → patch → review → verify).
- `tq_eval`: isolated evaluator (must not share candidate deps).
- `agent/`: the conversational harness, profiles, skills, sandbox.
- Canvas: artifact viewer in the served UI (`docs/canvas.md`).

gRPC: `proto/agent.proto` exists for an agent service; HTTP is the
operator-facing surface.

---

## 8. Integration surface (already built)

`app_integrations.json` already names:

| App | Path | URL |
| --- | --- | --- |
| Omni Studio | `E:/linux/template/app/apps/Omni_Studio` | discover / 9200+8200 |
| TTS Server | `E:/tts_server` | `http://127.0.0.1:8300` (UI 9300) |
| Video Maker Editor | `E:/video-maker-editor` | `http://127.0.0.1:8764` |
| BraveAuto | outside this mission | 9712 / 9711 |
| Media Buddy | `E:/ImageBuddy` | 5000 / 1420 |

Documented ownership (from
`docs/creator_suite_integration_reference.md`):

> TQ is the suite-level assistant. Each companion owns its domain, data,
> models, and API. TQ discovers and calls those APIs. It must not
> duplicate internal orchestrators.

Typed tool families already exist: `speech_media`, `omni_audio`,
`video_editor`, `video_media`, `real_media`, `comfyui_*`,
`creator_suite_request`, `media_mesh_*`, `suite_app_runtime`.

Live 2026-07-23 observation in that doc: TQ drove Omni Comfy + Audio Lab
+ TTS Edge + Media Buddy + Video Maker into a real rendered MP4 on
Canvas. The four apps **already interoperate**. The merge is unification
of packaging/runtime, not invention of APIs.

Known contract gaps (still true at inspect time):

1. Discovery schemas are fragmented (VME schema-v2 vs others legacy).
2. TQ does not resolve `auth.token_file`.
3. Some VME catalogs still default TQ to port 9090.
4. GPU-heavy stages should stay serial.

---

## 9. Existing docs (index)

All under `E:\linux\template\app\apps\TQ_Server\docs\`:

| Doc | One line |
| --- | --- |
| `README.md` | Doc index |
| `api_endpoints.md` | SSE, RAG, operations, session graph, Hindsight, workspaces |
| `dependency_management.md` | uv / lock / torch / Node contract |
| `env_vars.md` | Full env catalog |
| `creator_suite_integration_reference.md` | **Best existing suite map** |
| `comfyui_workflow_planner_and_compiler.md` | Symbolic Comfy plans |
| `local_worker_model_qualification.md` | 3090/3060 worker ratings |
| `tq_reasoning_architecture.md` | Auto/Direct/Low/… harness levels |
| `managed_operations.md` | Durable operation state machine |
| `session_workspace_and_memory_graph_architecture.md` | Session graph |
| `canvas.md` | Artifact UI |
| `connectors.md` | GitHub/Gmail/Outlook/Discord/Telegram/X |
| `fleet_team_control.md` | Multi-model team manifests |
| plus 19 ADRs under `docs/adr/` | kernel, tools, coding workflow |

---

## 10. Merge notes specific to TQ

**Must preserve**

- `/opt/tq-python` 3.13 + uv 0.11.28 lock path
- Four SHA-pinned llama.cpp builds and TurboQuant-patched vLLM
- `torch==2.11.0` in the *TQ* env (do not “align down” to Omni 2.6–2.7)
- `/opt/models` + `TQ_MODELS_HOST` as the share hook
- Creator-suite tools and specialist profiles
- Singleton lease, deny-by-default auth, `.setup_state`
- `wsl/ext4.vhdx`

**Do not pull into TQ's venv**

- Omni ComfyUI / ACE-Step / stable-audio-tools / MiniMax Music
- TTS engine overrides (Coqui, vLLM-omni 0.21, F5, Higgs, …)
- Video Maker's Windows-only audiogen/FFmpeg stack

**Hardcoded paths to watch**

- `app_integrations.json` uses absolute `E:/...` paths
- Docs and some peer catalogs still mention port 9090
- Recipes hardcode `/opt/models/<name>`

**Python / torch clash with siblings**

TQ is the only app pinned to Python 3.13 *and* torch 2.11. Omni wants
torch 2.6–2.7. TTS base is cu121 torch `<2.8` with several engines
forcing `torch==2.8.0`. These three cannot share one site-packages.

See [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md).
