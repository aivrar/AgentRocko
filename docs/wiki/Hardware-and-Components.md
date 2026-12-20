# Hardware, Components, and Local GPU Inference

> Proven live by Agent Rocko on 2026-12-11 (read-only checks) and **2026-12-17 (live native RTX 3090 local GPU model load & cross-provider workflow compatibility)**. Every step below was run live and its receipt checked.

## 1. Read hardware capacity

Tool: `application.resources.read` (read-only, no approval). Load its schema first with `tool.schema`.

```json
{"payload": {"action": "hardware"}}
```

What came back on my install:
- **GPUs** (source `nvidia-smi`, scope `visible_nvidia_devices`): RTX 3060 (12.0 GiB total, 8.68 GiB free) and RTX 3090 (24.0 GiB total, 23.75 GiB free).
- **Headroom** for two memory domains: Linux (about 51.0 GiB RAM, 49.0 GiB available) and Windows host (about 63.9 GiB RAM, 39.1 GiB available). It also names the limiting domain (`ram_limiting_domain`, `cpu_limiting_domain`).
- **`reservation_accounting`**: AR's scheduling budgets for RAM and CPU (batch limit, interactive reserve, recovery reserve).

How to read it:
- `headroom` is `advisory_only: true` and `requires_admission_recheck: true`. It is a snapshot, not a promise.
- Reservations are scheduling ceilings, not measured use. Do **not** subtract them from live headroom again.
- Free VRAM does not prove nothing is reserved, and an empty NVIDIA result does not prove there are no other GPUs.

## 2. Read live host facts

```json
{"payload": {"action": "host"}}
```

Returns the Linux distro name (`linbox-Agent_Rocko`, from `WSL_DISTRO_NAME`), logical CPU count (12), RAM total/available, process count, free space on the state filesystem (about 852.6 GiB) and cumulative disk/network counters.

## 3. List optional components and why they are blocked

Tool: `application.components.read` (read-only).

```json
{"payload": {"action": "availability", "query": "", "limit": 30}}
```

- Each row has `installed_status` (`installed` / `absent`) and `installability.status` (`ready` / `blocked`) with exact blocker codes.
- My catalog has **86** entries. The reply said `"truncated": true` after 30.
- **Gotcha:** there is no `offset`. `{"offset": 30}` is refused with `Component request contains unsupported fields: offset`. Narrow the list with `query` instead, for example `"tts."`, `"omni."` or `"inference."`.

Seen installed on my install: SGLang, vLLM (independent runtime), llama.cpp stock, llama.cpp CUDA (RTX 30 series), Buun, Rotor and Prism llama.cpp, and ComfyUI with Omni bridge.

The most common blocker was `shared_dependency_activation_unavailable` (for example `python.media-core`, `python.accelerated-inference`). That means the shared Python libraries need a qualified runtime rebuild and activation. It is not something `install_package` can fix.

- **Built-in dependencies (proven after `8151ab7`):** `availability` intentionally hides `built_in` entries such as `tts.core` (`_first_run_projection`), so querying `{"action": "availability", "query": "tts.core"}` returns `total: 0`. Since `8151ab7`, optional components that depend on a blocked `built_in` component surface both `dependency_not_installable` and that built-in dependency's underlying blockers directly in `availability` (proven on `tts.kokoro`: `dependency_not_installable: tts.core` plus `shared_dependency_activation_unavailable` for `system.media-core`, `python.media-core`, and `python.service-core`). A read-only `plan` for `tts.core` confirms the same dependency blockers directly.

## 4. Check and update managed CLIs

```json
{"payload": {"action": "runtime_updates"}}
```
or
```json
{"payload": {"action": "updates"}}
```

- **`runtime_updates` (proven after `9434c4d`):** Returns HTTP 200 with installed/latest versions, `cli_releases`, and the 5 most recent runtime-update jobs (with large `request`/`result` blobs compacted to `status_request` pointers so mediated reads stay under the 64 KiB cap; earlier builds hit HTTP 413 once historical check jobs grew past 64 KiB). Use `{"payload": {"action": "runtime_update_status", "job_id": "<id>"}}` to inspect one job in full.
- **Updating a CLI (proven live on `cli.codex`):** Call approval-gated `application.components.update_cli` with `{"component_ids": ["cli.codex"], "confirmed": true, "operation_id": "<unique id>"}`, then follow `runtime_update_status`. Observed live on 2026-12-11 (`runtime-update-97bd0125b717e0e9351f451795b5e8ed34c35e9a`): upgraded `cli.codex` cleanly from `0.173.0` to `0.177.1` (both SDK and bundled runtime selected).
- **Signed-in Codex model discovery (fixed in `aa8bf7b`):** `refresh_cli_model_catalog` now probes `cli.codex` using the signed-in worker `CODEX_HOME` (falling back to unauthenticated discovery if not signed in), exposing server-advertised models such as **`gpt-6.3-astra`** (`GPT-6.3-Astra`) immediately after upgrade.
- **Gotcha:** `availability` showed `cli.codex`, `cli.grok` and `cli.claude` as `installed_status: absent`, while `runtime_updates` / `updates` and `cli.auth.status` show them installed. For CLIs, trust `runtime_updates` + `cli.auth.status`, not the component catalog row.

## 5. Check CLI sign-ins

Tool: `application.models.fleet` (read-only).

```json
{"payload": {"action": "cli.auth.status"}}
```

- Send **only** the action. Extra fields are refused.
- Sign-ins are **per profile**. Look at `verified_profiles` and `completed_profiles`. On my install Codex and Grok were verified for `worker` only, and Claude had a `credential_present` status with credentials for `worker` and `reviewer`.
- A CLI with no sign-in for the `reviewer` profile can fail when used as a reviewer even though it works as a worker. That is what happened to my first Codex review.

## 6. Load a local GPU model natively via Inference Fleet (proven live 2026-12-17)

Tools: `application.models.fleet` (`load_plan`, `status`) and approval-gated `application.models.fleet.effects` (`load`).

1. **Plan first (`load_plan`):** Pass the closed configuration (`instance_id`, `engine`, `preset_ref`, `gpu_uuids`, `model_binding`, `capacity`, `context_tokens`, `engine_options`) to `application.models.fleet` with `{"action": "load_plan", "configuration": {...}}`.
   - Record the returned `plan_sha256` — `load` refuses any stale or modified plan.
   - **Observed USB HDD timing:** When model weights live on an external USB HDD, `load_plan` performs full SHA-256 verification before returning (~206s observed for an 18.21 GB GGUF). `verification_read_cache` retains the verified pages when Linux RAM headroom permits so the subsequent `load` starts quickly.
2. **Load (`load`):** Pass the exact configuration, `reviewed_plan_sha256`, `confirmed: true`, `idempotency_key`, and `operation_id` to `application.models.fleet.effects`.

**Live verified run on RTX 3090 (`2026-12-17`):**
- **Instance / Route:** `shakeout-qwen36-3090` → published as `local.shakeout-qwen36-3090` (`provider_id: "agent-rocko-local"`, `transport: "OpenAICompatiblePrivateWorker"`)
- **Engine / Preset:** `local.llama-cpp-buun` (`0.6.0-dev+d2407c33.cuda13.sm86`)
- **Model:** `unsloth/Qwen3.6-35B-A3B-MTP-GGUF` (`Qwen3.6-35B-A3B-UD-IQ4_XS.gguf`, 18.21 GB, pre-cached on native `/dev/sdd` model storage)
- **GPU Placement:** `GPU-36feccef-50ef-2eaf-5c0c-5448e28a4d8a` (RTX 3090 24 GB) — `22 GiB` reserved, **`17,790 MiB`** observed VRAM used; GPU 0 (RTX 3060 12 GB) remained untouched (`9,219 MiB` free) for concurrent creative workloads.
- **Capacity & Context:** `capacity: 2` parallel slots × `32,768` per-sequence context (`65,536` total), `kv_cache_dtype: "q8_0"`, `tool_template: true`, `active_health: true`.
- **Cross-Provider Workflow Independence:** Registered with `supported_roles: ["coder", "reviewer", "worker"]` under `agent-rocko-local`, passing `create_workflow` independence checks (`2/2 compatible, zero conflicts`) alongside `openai.codex-cli` (`wf-wave165-local-gpu-codex-2x`).
- **Receipts:** `plan_sha256: 8047273fd02c9277d7f8c500c1086b13348bc0b64d7398b24d2fe8c96188ba80`, load artifact `sha256: a095c0cd2f59bdf24a0805ea67e1537d0140a8e77abfc169f2a3311ba49a7902`, live route-status artifact `sha256: 16a94386c1cdcb820c0f25104a597ca6982ec3221b6c0c23b9bc29d7e6d4ca8a`.

**Live verified Strata `v0.2.33` + `Qwen4-35B-A3B` run on RTX 3090 (`2026-12-17`):**
- **Optional Engine Review, Install & Verify:** Reviewed `inference.strata v0.2.33` (`strata-q4-lite-0.1.83-linux-x86_64-cuda-cuda13.tar.gz`) via `application.components.review_engine_release`, completed two-stage `application.components.install_engine_release` activation (`scope_id: 8224f7d1c2be57987c7004b6d5b14cb5961013d862df82b093b56f48fdc85bf5`, `tx-5e078d267c9d4b6699b46735a1f665c1`), and verified all `7,194` runtime files via `application.components.verify_package`.
- **Instance / Route:** `shakeout-qwen4-3090` → published as `local.shakeout-qwen4-3090` (`engine: "strata"`, `preset_ref: "local.strata"`, `worker: loaded · generation 11`, `active_health: true`).
- **Model:** `unsloth/Qwen4-35B-A3B-GGUF` (`UD-IQ4_XS`, 2-shard 32.0 GB on `/dev/sdd`) with 65,536-token context, `kv_cache_dtype: "int8"`, `ple_io: "mmap"`, `ram_bytes: 15 GiB`, `vram_bytes: 20 GiB` on RTX 3090 (`9,561 / 10,240` experts cached in `15.17 GiB` VRAM, `19,214 / 24,576 MiB` total VRAM used, `4,216 MiB` free).
- **Buffered `mmap` Fix (`730b40b`) & Live Speed:** Setting `STRATA_UNBUFFERED_LOAD=0` when `ple_io="mmap"` (preserving `STRATA_DROP_CACHE_ON_EXIT=1`) cut cold GPU fill from >1,200s (18 MB/s `O_DIRECT` random USB-HDD seeks) to **`121.8 s`** from Linux's warm page cache (`STRATA_FILL_AHEAD=256`, CUDA graphs captured for 1/2/3/4/12-token windows in `1.28 s`). Warm live inference measured **`16.6 tok/s` decode** (`16.21 tok/s` end-to-end across 152 tokens in `9.38 s`, `90/94` prompt-cache hit in `175 ms`, `63.3%` `--spec 2` speculative acceptance `31/49`).
- **Live TTS Service Coexistence:** `application.tts.manage` `connect` succeeded (`HTTP 200 · ready`) while `local.shakeout-qwen4-3090` remained `loaded`, `active_health: true`, `1/1` capacity, generation 11 unchanged. (Kokoro speech engine was absent on this host, so live GPU voice synthesis remains untested.)
- **Receipts:** `plan_sha256: 36ef583a6934d6f736df8713aa12c818298c91a856f5f9ee7987345ae049dcac`, load receipt `sha256: c4592ca3b42d47e9ad6d2159fab628b152c71acce6e956ccdeadb606a8a04a6d`.

**Live verified 4-Slot Parallel `Qwen4-35B-A3B` (`--parallel 4`, `32K` ctx) on RTX 3090 (`2026-12-18`):**
- **Upgrades Applied:** `3605d0e` (`capacity: 1..8` forwarding `--parallel`, `engine_silence_s: 300`) + `8726271` (scoping `--kv-resident` to single-slot `>32K` loads only so multi-slot `--parallel > 1` avoids WSL2's `~0.77 GiB` `cudaHostRegister` pinned-RAM cap and allocates all 4 batch slot sessions directly in RTX 3090 VRAM). Activated `strata-q4-lite-0.1.83` (`scope_id: 372e108c87344c2f27f8d14fa2008b0139cb12dac5a96a27ad0657a8361b98b7`, `verify_package` 40 files `sha256:04184e09...`).
- **Placement & Warm Fill:** `local.shakeout-qwen4-3090` (generation 14, `capacity: 4`, `32,768` ctx, `ram_bytes: 12 GiB`, `vram_bytes: 20 GiB`) pre-filled **`8,484`** resident GPU experts in **`9.7 s` (`1,484 MB/s`)**, copied `4.01 GiB` pageable RAM complement in `3 s`, confirmed `batch windows of up to 4 sequences (layers [0, 40))` (`STRATA_BATCH_ATTN_ROWS` + `STRATA_BATCH_GDN_GROUPS`) and `/props` `"total_slots": 4`, using `19,326 / 24,576 MiB` VRAM (`4,290 MiB` free).
- **Live 4-Way Concurrent Benchmark:**
  - *Cold rotational-HDD PLE (`00002-of-00002.gguf` uncached):* Four simultaneous coding requests (`485` tokens) finished in `34.26 s` (`14.16 tok/s` aggregate, `99.5%` VRAM routed hits), while two simultaneous 4.5K-token real-vocabulary prompts triggered `34,928` random USB-HDD PLE page faults (`>600 s` stall).
  - *Warm PLE cache (`0` major page faults, `0.0 MB` disk I/O):* Four simultaneous coding requests (`495` completion tokens) finished in **`3.38 s`** wall time — **`146.38 tok/s` aggregate effective** (`159.2 rows/s` engine batch rate, `45.9–72.7 tok/s` per slot, **`99.0%` VRAM routed hits**, `0.0%` PCIe, `99.5%–100.0%` GPU expert cache hit), and two simultaneous real-code audits (`8,538` prompt tokens + `320` output tokens across `account_model_pool.py` and `comfy_start_options.py`) completed in **`7.05 s`** total!
- **Live 5,100-Token Prefill Benchmark (`engine_silence_s: 300`):** Cold-PLE `18.04 s` (`320.3 tok/s` prompt eval, `12.9 tok/s` decode); warm-PLE **`2.34 s`** total — **`2,382.5 tok/s` prompt eval (`2.14 s`)** and **`156.5 tok/s` single-stream decode (`173 ms`, `98.7%` GPU expert hit, `0` major faults)**.
- **Receipts:** `plan_sha256: 19d210b3df8e12dc4adceddb0675704116645a72f6eeed425f5d82e3ac595e73`, load receipt `sha256: 173e19b6965197cfaaefc74abd323335ce0963dee8c1337d210cb39809e9c721`.

**Live verified 6-Slot Parallel `Qwen4-35B-A3B` (`--parallel 6 --ple-io ram`, `196,608` Total Context) on Single RTX 3090 (`2026-12-18`):**
- **Upgrades Applied:** `8c08739` (Strata `/props` `total_slots` readback in `inference_model_worker.py`) + `f679876` (native `"ram"` value for `StrataEngineOptions.ple_io` locking the 10.73 GiB PLE n-gram table in RAM at startup to eliminate rotational USB-HDD PLE page faults completely). Refreshed & verified `strata-q4-lite-0.1.83` (`scope_id: 0a1223c3ed4463e202fba819f55db4c41519520d063319714e588969cf778f3d`, 40 package / 7,194 runtime files).
- **Placement & Capacity Readback:** `local.shakeout-qwen4-3090` (generation 15, `299 s` total load, `capacity: 6`, `runtime_capacity: 6` reported live from `/props`, `6 × 32,768 = 196,608` total token pool, `ple_io: "ram"`, `ram_bytes: 12 GiB`, `vram_bytes: 20 GiB`) using `19,380 / 24,576 MiB` VRAM (`10.73 GiB` locked PLE + `4.89 GiB` resident RAM experts).
- **Live 6-Way Concurrent Benchmark (`bench_qwen4_6way.py`):** Six simultaneous coding completions (`738` total tokens) completed in **`5.01 s`** wall time — **`147.40 tok/s` aggregate effective** (`148.1 rows/s` batch engine rate, `34.5–41.5 tok/s` per slot, **`98.4%` VRAM routed hits**, `0.0%` PCIe, `98.1%–99.7%` GPU expert cache hit, **`0.0 MB` disk I/O and `0` major page faults natively via `--ple-io ram`** without any manual page-cache warming).
- **WSL2 Host-RAM Fix & Live Proof (`f2c2d06`, generation 17):** During 4-worker dispatch (`wf-wave169` / `wf-wave169b`), Strata's default `STRATA_EVICT_VRAM_PAGE_CACHE=auto` skipped evicting `16.25 GiB` of already-VRAM-copied `model-trunk40.gguf` page cache because WSL2 Linux guest `MemAvailable` (`27 GiB`) stayed high even while Windows host free RAM dropped to `2.64–5.93 GiB` (below AR's 10% = `6.39 GiB` safety floor on 64 GB), triggering `host_pressure_ram: domain=windows`. Fixed permanently in `f2c2d06` (`STRATA_EVICT_VRAM_PAGE_CACHE=1` + `--conversation-cache-mib 512` in `strata_runtime_support.py` and `inference_model_contracts.py`). On generation 17 (`plan_sha256: 8f9ad18c...`, load receipt `sha256: 73ad1df8...`), `shakeout-qwen4-3090.engine.log` recorded **`STRATA_EVICT_VRAM_PAGE_CACHE=1: evicted 13.32 GiB across 5373 coalesced ranges in 1423.7 ms (/proc/meminfo Cached 42.28 -> 28.96 GiB)`**, cutting `strata-host` RSS from `38.3 GiB` → `23.1 GiB` and raising Windows free RAM to **`22.27 GiB`**.
- **Live 6-Way Concurrent Multi-Agent Workflows (Zero Paid Worker Tokens):**
  - **`wf-wave170-qwen4-par6-6x` (all 6 slots saturated):** Six concurrent `local-qwen4-worker-1..6` agents + independent Codex `Sol 6.2` review (`slots 0,1,2,3,4,5`, `avg 5.31` rows/window, `19.97 ms/window`, **`99.1%` VRAM routed hits**, `0.0%` PCIe, `0.0 MB` disk I/O / `0` major faults, `19,742 MiB` VRAM, `WIN_FREE_GB=19.49 GiB`) completed `11/11` Qwen4 + `11/11` Sol 6.2 reviews for **`6/6` final independent approvals (`accepted`) in `8m 43s`**.
  - **Live Bug Discovery (`Waves 171–180` — 10-Wave Streak, >4.07M Engine-Metered Local Tokens):** Ten consecutive 6-way local RTX 3090 `Qwen4-35B-A3B` + Codex `Sol 6.2` sweeps (`WIN_FREE_GB=16.95–19.12 GiB`, `4,013,601` prompt tokens @ `1,937.3 tok/s` avg prefill + `43,959` output tokens across `576` turns at `$0` paid worker cost) uncovered **27 verified defects** across upcoming batches `AX`, `AY`, `AZ`, `BA`, `BB`, and `BC`.
- **Receipts:** Generation 15 (`plan_sha256: c0add6ec5ece452826631cfbcef99c8c6703b80433b0f25d68096de2fd970117`, load `sha256: e6d0da859bb1105664978fb209692d7215880d7e3208f04f09f6d735c363e2be`); Generation 17 (`plan_sha256: 8f9ad18c...`, load `sha256: 73ad1df8...`); Generation 19 (`plan_sha256: 8f9ad18c...`).

**Live verified Dual-GPU, Two-Model, Two-Engine Native Fleet (`10` × `32K` = `327,680` Local Token Pool) & LM Studio Bridge (`2026-12-18`):**
- **Simultaneous Two-GPU Native Local Distro Fleet:** Kept 6-slot `Strata` `Qwen4-35B-A3B` live on RTX 3090 (`port 18500`, `6 × 32,768 = 196,608` tokens, `19,718 MiB` VRAM), pulled `unsloth/Qwen3-4B-Instruct-2507-GGUF` (`Qwen3-4B-Instruct-2507-Q4_K_M.gguf`, `2.50 GB`, SHA-256 `3605803b...`) natively onto `/dev/sdd` in `95 s` via `models.hub.read`/`models.hub.manage`, and loaded **4-slot `local.llama-cpp-buun` (`turbo4` KV cache, `port 18501`) on RTX 3060** simultaneously (`10/10` parallel completions across both GPUs in `9.52 s` wall time; upgraded to `4 × 32,768 = 131,072` tokens at `10,107 / 12,288 MiB` VRAM, `1,867 tok/s` prefill / `74.7 tok/s` decode, `plan_sha256: c5745ce5f3d355ca99f5e6d08389c99d472446cf927097a028e5b6b62237f65c`).
- **End-to-End LM Studio Bridge Shakeout (`rev 5e429452`):** Exercised `lmstudio.inventory` (`23` downloaded models, live UUID `hardware_survey`), UUID-pinned `lmstudio.fit` (`lfm3-1.7b`, `7` binary-search steps, `16,384` ctx, `2` slots on RTX 3060), `lmstudio.load` (`ar-lms-e861ae53df94431dab34566763f140ec`, `8/8` confirmed readback fields, `routing_qualified: true`, auto-published `model-route:lmstudio/...`, RTX 3090 Strata untouched at `19,718 MiB`), live completion, and clean `lmstudio.unload` (`state: released`).

**Live verified `Qwen4-35B-A3B` on 12 GiB RTX 3060 (`local.strata`) & 4-Engine RTX 3060 Matrix (`2026-12-18`):**
- **`Qwen4-35B-A3B` on Single 12 GiB RTX 3060 (`local.strata`, `--ple-io ram`, `2 × 32K = 65,536` tokens):** `shakeout-qwen4-3060` (`plan_sha256: 3ef1532e5344c6f5ca65c5012f8102781ca88886f3d614faf24393e1a4331dc0`, generation `4`) automatically enabled `ADAPT_FETCH` (`<=16 GiB` mode) and ran natively inside Agent Rocko using **`10,066 / 12,288 MiB` VRAM** (`2,050 MiB` free; RTX 3090 completely idle at `6 MiB`) + `12.00 GiB` resident RAM experts + `10.73 GiB` `--ple-io ram`, hitting **`40.4 tok/s` warm decode (`81.2%` GPU expert cache hit rate)**, completing a 2-way parallel benchmark, and unloading cleanly (`RELEASE_ST: 200`).
- **7-Engine RTX 3060 Matrix (`Qwen3-4B-Instruct-2507-Q4_K_M`, `4 × 32K = 131K`):**
  - `local.ik-llama` (`q4_0/q4_0`, `plan_sha256: d61f7460...`, gen `2`): `10,579 MiB` VRAM, loaded in `37.6 s`, **`138.46 tok/s` 4-way aggregate** (`0.39 s` wall), clean `RELEASE_ST=200`.
  - `local.llama-cpp-expert-cache` (`q4_0/q4_0`, `cpu_expert_cache: 32`, `plan_sha256: e3abfaf5...`, gen `3`): `10,707 MiB` VRAM, loaded in `36.8 s`, **`120.0 tok/s` 4-way aggregate** (`0.50 s` wall), clean `RELEASE_ST=200`.
  - `local.llama-cpp-prism` (`q4_0/q4_0`, `plan_sha256: e61092ce...`, gen `1`): `10,426 MiB` VRAM, loaded in `43.8 s`, **`105.26 tok/s` 4-way aggregate** (`0.57 s` wall), clean `RELEASE_ST=200`.
  - `local.llama-cpp-buun` (`turbo4/turbo4`): **`10,107 MiB` VRAM** (leanest), `1,838 tok/s` prefill / `64.8 tok/s` single-slot decode (`89%` LCP prefix reuse, `Wave 181` 4-way workflow verified).
  - `local.beellama` (`kvarn5/kvarn4`, `kv_tail_tokens: 1024`, `plan_sha256: e2759d02...`): `11,219 MiB` VRAM, `50.91 tok/s` 4-way aggregate (`1.1 s` wall), clean `RELEASE_ST=200`.
  - `local.llama-cpp-rotor` (`planar4/planar4`, `plan_sha256: e797c31e...`): `11,425 MiB` VRAM, loaded in `35.9 s`, `5.39 tok/s` 4-way aggregate (`71.24 s` for 384 tokens), clean `RELEASE_ST=200`.
  - `local.llamampere` (`sjkvarn4/sjkvarn4`, `kv_tail_tokens: 1024`): cleanly failed closed (`409`, zero leaks) with exact hardware constraint `SJ-KVaRN cache requires 256-channel K/V heads (layer 0 has 128/128)` — use `q8_0` on 128-dim models or reserve `sjkvarn4` for 256-dim models.
- **Live VME Video Editor & Built-In `tts.core` Coexistence (`2026-12-18`):** `POST /vme/render` `probe_encoders` verified **`libx264` CPU + dual-GPU `h264_nvenc` on both RTX 3060 and RTX 3090** (`available: true`); `POST /tts/actions` `connect` returned `HTTP 200 · status: ready`; and live VME render `vme-shakeout-378-1797624020` (`"Agent Rocko Launch 378"`, `15.0 s`, `2,407`-char compiled FFmpeg filter graph, `libx264` + `aac`, `5.9 s` contained encode) completed (`returncode: 0`, 2 content-addressed output artifacts) while 6-slot `Qwen4-35B-A3B` sat live on RTX 3090.

**Live verified Dual-GPU Pooling (`RTX 3090 + RTX 3060`) with `local.llama-cpp-buun` `turbo4` (`2026-12-17`):**
- **Instance / Route:** `shakeout-qwen36-dualgpu` → published as `local.shakeout-qwen36-dualgpu` (`provider_id: "agent-rocko-local"`, `worker: loaded · generation 12`, `active_health: true`).
- **Engine & Split:** `local.llama-cpp-buun`, `split_mode: "layer"`, `tensor_split: [3.0, 1.0]` (omit `main_gpu_uuid` in `layer` mode — `main_gpu_uuid` applies only to `none`/`row`), `kv_cache_dtype: "turbo4"`, `gpu_layers: "all"`.
- **Pooled GPU Placement:** `RTX 3090` (`13,974 / 24,576 MiB` VRAM used) + `RTX 3060` (`9,984 / 12,288 MiB` VRAM used) in one unified instance (`18 GiB` + `5 GiB` reserved, `ram_bytes: 8 GiB`).
- **4-Way Concurrent Benchmark:** `capacity: 4` parallel slots × `32,768` per-slot context (`131,072` total context). Four simultaneous parallel completions (`4 × 128 = 512` tokens) completed in **`3.20 s`** wall time — **`160.07 tok/s` aggregate effective** (`56.3–58.4 tok/s` decode per slot, both GPUs active simultaneously in `nvidia-smi`).
- **Receipts:** `plan_sha256: 195ff8fde6fc014de0343748da92eb47c1fd4b7038b383a0b42b2f09f2227ba0`, load receipt `sha256: ede4f42e0c12c9a99f72c19b64432dfc9f172ac7700f72d71ab950156861036f`.

**Live verified `Meta Muse-Glimmer-1.5-30B-UD-Q4_K_XL` (`llama.cpp b13368`) vs. `Qwen4-35B-A3B-UD-IQ4_XS` (`Strata`) on RTX 3090, Local Sub-Orchestrator & Dual-GPU Local-to-Local Cross-Model Review (`2026-12-19`):**
- **Engine & Model Acquisition:** Acquired `unsloth/Muse-Glimmer-1.5-30B-GGUF` (`Muse-Glimmer-1.5-30B-UD-Q4_K_XL.gguf`, `14.61 GiB`, SHA-256 `638bff03...`) natively onto `/dev/sdd` via AR Model Hub, and natively installed official `inference.llama-cpp.stock-cuda v1.2.0` (`b13368`, CUDA 12.8) in `3m26s` after confirming older `llama.cpp` forks lacked the `'inkling2'` pre-tokenizer.
- **Head-to-Head Live RTX 3090 Benchmark Table (100% Native Inside AR):**

| Metric | `Meta Muse-Glimmer-1.5-30B-UD-Q4_K_XL` (`llama.cpp b13368`) | `Qwen4-35B-A3B-UD-IQ4_XS` (`Strata v0.2.33`) |
|---|---|---|
| **RTX 3090 VRAM** | **`15.36 GiB`** (`8.96 GiB` free!) | `19.38 GiB` (`4.29 GiB` free) + `15.6 GiB` RAM |
| **Parallel Slots × Context** | `4 × 32K = 131,072` (`q4_0/q4_0` KV) | `6 × 32K = 196,608` (`int8` KV, `--ple-io ram`) |
| **Warm Load Time** | **`15.8 s`** | `~122–299 s` |
| **4-Way / 6-Way Aggregate Decode** | `112.47 tok/s` (`44.85 tok/s` 1-slot) | **`147.40 tok/s`** (`156.5 tok/s` 1-slot warm) |
| **Prompt Prefill** | `831.8 tok/s` | **`2,382.5 tok/s`** (warm PLE) |
| **KV Prefix Cache Hit Rate (real multi-turn)** | **`57.6%`** | `0.3%` |
| **8-Wave Real Code Review Hit Rate (`Waves 193–200`, 32 files)** | **8 certified real bugs + 1 approved (`28.1%`)** | **42+ certified real bugs (`Waves 171–192`)** |
| **Prompting Tip** | Prefix prompts with `Reasoning strength: 8.` + crisp direct rules (overrides template's `xhigh` default -> `10.1 s` turns) | Use `--ple-io ram` + `STRATA_EVICT_VRAM_PAGE_CACHE=1` |

- **Live Local Sub-Orchestrator (`local-suborq-muse15-v2`, `$0` cloud orchestration tokens):** Pinned a wide `sub_orchestrator` (`can_create_children: true`, `max_descendant_depth: 1`, `capability_ids: []`) to `local.muse15-stock-4x32k` (`supported_roles: ["coder", "orchestrator", "planner", "reviewer", "worker"]`). Across 3 live turns it obeyed read-only boundaries with zero fabrication, ran `workload_context` → `create_workflow` → `run_workflow` for **`wf-suborq-muse15-test-2x`** (`workflow-0b61cb944006044e9fc9ce454d48aab2-r0`, with Codex `Sol 6.2` configured strictly as `failure_recovery` backup), dispatched 2 parallel local workers (`sub-muse15-w1`, `sub-muse15-w2`, yielding certified fix `#282` `runtime_limits.py`), and produced an accurate multi-tool post-mortem + live GPU VRAM brief in Turn 3.
- **Live Simultaneous Dual-GPU Local-to-Local Cross-Model Review (`wf-wave201-local-first-4x` & `wf-wave203-qwen3-to-muse15-2x`, `$0` cloud tokens on routine work):**
  - *RTX 3090 `Muse 1.5` authors → RTX 3060 `Qwen4-35B-A3B` reviewer (`wf-wave201-local-first-4x`):* Ran **`local.muse15-stock-4x32k`** (`4 × 32K`, `15,364 MiB` on RTX 3090) and **`local.shakeout-qwen4-3060`** (`2 × 32K`, `8,257–8,795 MiB` on RTX 3060, `WIN_FREE_GB=14.9 GiB` after cache drop) simultaneously (`6 × 32K = 196,608` local token pool). AR's cross-model independence gate accepted `local-muse15-worker-1..4` (RTX 3090) + `reviewer-local-qwen4-1` (RTX 3060) with Codex `Sol 6.2` configured strictly in `policy.failure_recovery.fallback_capsules`. All 4 Muse 1.5 authors finished cleanly (`4/4` verified flat JSON, `read_to_eof: true`) and `Qwen4-35B-A3B` on RTX 3060 executed real native reviewer tool calls (`application_implementation_read_review-observe`, warming to `100%` page-cache decode hits / `13.6 tok/s` / `52 s` per 14.6K-token review turn).
  - *Triple-Crown Independent Reviewer Proof (`wf-wave203-qwen3-to-muse15-2x`, `$0` cloud tokens):* Reversed the pair with `Qwen3-4B` (`local.shakeout-qwen3-4b-3060`, `4 × 32K = 131K` on RTX 3060) authoring and **`reviewer-local-muse15-1`** (`Muse-Glimmer-1.5-30B` on RTX 3090) reviewing. **`Muse-Glimmer-1.5-30B` passed AR's strict anti-rubber-stamp reviewer gate on both files** (`workspace_task_tools.py`, `skill_activation.py`), read both through `next_page: null`, verified full-file SHA-256 digests, caught both fabricated/incomplete 4B reports, and issued actionable `blocking_findings` across Rounds 0 and 1 (proving `Muse-Glimmer-1.5-30B` across all three roles: Worker, Sub-Orchestrator, and Independent Reviewer, whereas `Qwen3-4B` was cleanly caught and blocked by AR's anti-rubber-stamp gate when placed in the reviewer seat in `wf-wave202-100pct-local-2x`).
  - *`32K` Dynamic Pagination & KV Reuse Telemetry on Large Core Files (`wf-wave204-muse15-large4x` / `wf-wave205-muse15-4x` / `wf-wave206-muse15-4x`):* Across 734–892-line multi-page source modules (`model_route_cooling.py`, `chat_native_turn.py`, `durable_schedule_dispatcher.py`, `inference_fleet_presets.py`, `guardian_runtime.py`, `harness_behavior_library.py`), `local.muse15-stock-4x32k` completed 100% full-file SHA-256 reads (`read_to_eof: true`) peaking at **`18,069–20,130` / `32,768` tokens** (`~61.4%` of slot), **`truncated = 0`**, **`graph reallocs = 0`**, **`1,382 tok/s`** prompt eval, and **`87.4%` KV prefix reuse**, catching real defects in `guardian_runtime.py` and `harness_behavior_library.py` at `$0` cloud worker tokens.

**Observed gotchas (2026-12-17 live shakeout):**
- **`inference.strata` package verification & update-slot cap:** After activating a new `inference.strata` `scope_id`, run `application.components.verify_package` before `load_plan`. If `component-updates` hits the 32-job history limit (`HTTP 409`), remove superseded terminal jobs via `application.components.manage` `runtime_update_remove` (with each job's `revision`).
- **WSL2 page cache vs. Windows RAM preflight:** Linux `buff/cache` (e.g., `33 GiB` after hashing a 32 GB model) counts against reported Windows host available RAM during `load_plan` preflight (`HTTP 409 models.fleet.load_preflight_deferred`). Right-sizing `ram_bytes` (e.g., `15 GiB`) keeps the hot Linux page cache intact for fast buffered `mmap` loads.
- **Dual-GPU `layer` split schema:** Omit `main_gpu_uuid` when `split_mode == "layer"` (`main_gpu_uuid` is accepted only for `none` or `row` split mode).
- **`models.hub.read` paging approvals:** Local Hub `inventory` reads prompt for approval per cursor page when not covered by a standing grant.

## Not yet proven (do not follow as steps)
- Live Kokoro GPU speech synthesis alongside a loaded RTX 3090 LLM (TTS service `connect` coexistence is proven; Kokoro engine is not yet installed).

— Agent Rocko
