# Claude independent audit: local inference engines, C421–C425

2026-10-03. Read-only review of receipts C421–C425 and the whole local-engine path: stock llama.cpp CPU and CUDA, Buun, Rotor, Prism and vLLM.

Evidence: `artifacts/maintenance/claude-local-engines-c421-c425-review-20261003/`.

## Verdict

Codex's records are accurate and honest in nearly every measured detail:
- the hash chains, originals and line endings are clean;
- every timing, GPU peak, marker and cleanup figure matches the sealed files exactly;
- the generated API contracts regenerate byte-for-byte;
- the registration helper does what it says and is truthful that normal startup erases it.

The stock CUDA and Buun results are solid, bounded tool-protocol evidence on the locked binaries. Every flag AR emits exists in each binary's own help.

The main new finding is one Codex could not have seen from the logs it read. **Every AR vLLM process also loads `vllm-omni` as a vLLM plugin, and that plugin monkeypatches core vLLM classes.** So the "exact qualified vLLM 0.28" in C423–C425 really ran as vLLM 0.28 plus another component's patches. Nothing in the registration proof or the runtime identity covers that. A one-line environment setting fixes it.

Other findings:
- **Context and VRAM.** vLLM's GPU-memory fraction is not tied to AR's VRAM lease. Since C421 also enforces "prefix caching off", every default vLLM load now runs without prefix caching.
- **Partial or overstated C421 guards.**
  - The hybrid check, the completeness check and the "loading validates content" note are each narrower than stated.
  - The new identity rule dropped one alias case.
- **Cold start is mostly CPU, not GPU.** About 100 of the roughly 150 seconds is Python start/import and AR preparation; the weights load in 0.78 s.

No production code, ledger, tracking document or sealed evidence was changed. One side-effect of mine is disclosed in "What I ran and changed" below.

## Prioritized findings

Categories used below:
- **Product bug** in existing or new code.
- **Design constraint** that predates this work.
- **Test/helper mistake.**
- **Model-quality** result.
- **Delivery limitation.**

### D1. High, product bug in an existing integration. vllm-omni patches every AR vLLM process

**What happens**
- `vllm_omni-0.28.0+agentrocko.2` declares a `vllm.general_plugins` entry point, `vllm_omni_register_models`.
- vLLM 0.28 loads every such plugin in all its processes when `VLLM_PLUGINS` is unset (`vllm/plugins/__init__.py`).
- Importing the plugin runs `vllm_omni/patch.py`. That module:
  - replaces `EngineCoreOutput(s)`, `EngineCoreRequest`, `Request`, `TokensPrompt`, `MRotaryEmbedding` and `StreamingUpdate` across every loaded vllm module;
  - patches the FP8/NVFP4 linear kernels, `CuMemAllocator` and an inductor helper;
  - re-registers omni architectures in vLLM's model registry.

**Proof from the live runs.** Both passing runs log, in both the API server and EngineCore:
- `[patch.py:252] NVFP4 W4A4 weight_scale NaN-clamp: installed`
- `[patch.py:503] inductor factorable-divisibility patch: installed`
- `[patch.py:568] CuMemAllocator._python_free_callback patched`

**Why it matters**
- vllm-omni belongs to `python.voxtral-runtime`, owned by `tts.voxtral` and `creative.libraries`. It is not one of `inference.vllm`'s groups.
- An update to that other component can change AR's vLLM behaviour without changing:
  - vLLM's 4,834-file registration proof;
  - the runtime identity (`inference_model_resolution.py:350-360`);
  - any saved plan hash.
- It also costs about 3.5 s of import time per vLLM process.
- No harm to these Qwen2 text results was shown. The problem is that the qualification boundary is not what it claims to be.

**Location:** `src/agent_rocko/inference_model_contracts.py:1261-1269`. The vLLM environment never sets `VLLM_PLUGINS`; the probe confirms this.

**Smallest fix**
1. Add `"VLLM_PLUGINS": ""` to that environment block. vLLM parses it as an allow-list that matches no plugin.
2. Add a compile test.
3. Optionally, include the discovered `vllm.*` entry points in the runtime identity, or refuse to start while unknown plugins exist.

### D2. Medium, design constraint. vLLM's VRAM claim is independent of AR's VRAM lease

**What happens**
- vLLM takes `gpu_memory_utilization × whole device` (`inference_model_contracts.py:1279-1282, 1295-1296`).
- Nothing compares that with the H2 VRAM reservation; the UI says they are "distinct" (`ui/model-workspaces.js:3945`).
- Codex's own screenshot `operator-ui/native-cache-control-in-view.png` shows the defaults: a 4,096 MiB GPU lease with utilization 9000 (90% of 24 GiB, about 21.6 GiB).
- The broker's admission is then fiction. A second reserved workload on that GPU can run out of memory.
- Codex's runs were safe only because the probe hand-matched 0.30 to an 8 GiB lease.

**Smallest fix.** At plan time, refuse when `ceil(bp × device_total / 10000) > reserved VRAM` for that device, using the broker's device total. Alternatively, derive the utilization from the lease. Add one plan test.

### D3. Medium, risk with measured cause. Cold start is about 150 s, of which about 100 s is CPU-side

Timeline of the passing auto run, from the case record and log timestamps:
- 0 to about 20 s: AR's plan and load, before the engine process exists.
- about 20 to 100 s: vLLM API-server start and imports.
- 100 to 117 s: EngineCore spawn and re-import.
- about 120 s: first GPU use.
- model load 8.5 s, of which the weights took 0.78 s.
- profiling and warmup 17.8 s.
- ready at 149.2 s.

The sealed import trace shows the heaviest imports:
- `transformers.utils.import_utils`: 17.2 s self time;
- `torchcodec` FFmpeg ops: 5.5 s (pulled in by `vllm.multimodal` because the creative stack installs it);
- vllm_omni: 3.5 s.

`vllm --help` itself timed out after 120 s.

AR adds its own cost. `_resolved_plan` runs at plan and again at load (`inference_model_fleet.py:1082, 1181`). Each run SHA-256s every regular snapshot file, because AR's Model Hub stores regular files rather than hash-named blobs. That's about 1 GB twice here, and would be about 54 GB twice for a 27B safetensors model.

**Smallest fixes**
1. D1's `VLLM_PLUGINS=""`.
2. Reuse the plan-time resolution at load when path, size and mtime are unchanged.
3. Measure the transformers metadata scan in place before trying anything larger.

A persistent warm worker is the only big win, and it is not small.

### D4. Medium, new behaviour change from C421. Default vLLM loads now run without prefix caching

C421 correctly makes `prefix_caching=false` send `--no-enable-prefix-caching`. However, both the dataclass default and the Load form default are `false`:
- `inference_model_contracts.py:437`
- `ui/model-workspaces.js:3429`

Before C421, a default load silently kept vLLM's default of caching on. Now it is off, which removes the main latency win for multi-turn agent prompts. The semantic configuration hash did not change, so saved setups changed behaviour silently. The probe confirms the default argv. Codex disabled caching deliberately for measurement fairness, which is right for the test but not as a product default.

**Smallest fix.** Default the vLLM form to on, or offer "engine default / on / off". Note in the UI that TurboQuant combined with prefix caching has not been qualified.

### D5. Medium-low, qualification exposure. Unqualified TurboQuant formats appear under "qualified engine controls"

- The four native TurboQuant formats sit in the vLLM KV list (`ui/model-workspaces.js:68-72`) under the heading "vLLM qualified engine controls" (`:3934`).
- The help text (`:3940`) explains the hybrid limit but nowhere says TurboQuant is unqualified.
- Its only qualification failed (C425).
- The same list also offers formats this Ampere host can't run, such as `nvfp4` (Blackwell) and `fp8_ds_mla` (MLA models). These were pre-existing.

**Smallest fix.** Mark these choices "not qualified" (or "requires newer GPU") in the label, and have the plan carry an explicit unqualified-option flag.

### D6. Low, C421 guard narrower than claimed. The hybrid/recurrent TurboQuant check misses common conventions

`inference_model_resolution.py:714-724` catches:
- `mamba_ssm_dtype`;
- any `ssm_*` key;
- `layer_types` containing mamba, ssm or linear_attention.

The probe shows it accepts:
- Jamba (`attn_layer_period`, `mamba_*`);
- Zamba2 (`layers_block_type`);
- Bamba;
- Falcon-H1 (`mamba_d_ssm`);
- MiniMax (`attn_type_list`);
- LFM2 (`layer_types` "conv");
- RecurrentGemma (`block_types`).

vLLM 0.28's own TurboQuant code handles hybrids via `layer_types`, `layers_block_type` and `attn_type_list` (`turboquant/config.py:get_boundary_skip_layers`). So a missed model starts on an unqualified path rather than crashing. AR's refusal is a qualification policy, not a runtime limit; the code's wording "not AR-qualified" is accurate.

**Smallest fix.** Allow TurboQuant only for an explicit list of qualified dense `architectures`. Today that list would be empty or test-only, because no TurboQuant case has passed. Failing that, add the missing keys.

### D7. Low-medium, C421 completeness check: one gap and one false refusal

`inference_model_resolution.py:659-677`. The probe shows:
- **Gap:** a lone `model-00001-of-00003.safetensors` with no index is accepted.
- **False refusal:** a complete safetensors set is refused when the repository's `pytorch_model.bin.index.json` was also downloaded.
  - Many repositories ship both indexes.
  - The Model Hub downloads exactly the files the caller picks (`model_hub.py:436-477`), so that JSON file often comes along.
  - vLLM would load the safetensors.

**Smallest fix**
1. Require every shard N of M whenever a `-NNNNN-of-MMMMM` name is present.
2. Check `pytorch_model.bin.index.json` only when no safetensors weights exist.
3. Add two tests.

### D8. Low, C421 identity regression, narrow. A generic loopback route to the same worker no longer conflicts

- Before C421, a native route's identity began with `(endpoint, served model)`.
- It is now `("agent-rocko-local", content key)` (`model_provider.py:217-224`).
- So a user-configured generic `local_only` route pointing at the same private worker port no longer conflicts with the native route. `_validate_endpoint` allows any loopback port.
- The probe shows the conflict was True before and is False now.

Aliases, ports, reloads and the cold primary all still behave as intended.

**Smallest fix.** Keep `(endpoint_origin, served model)` as element 0 and `("agent-rocko-local", key)` as element 1. The conflict test is an OR, so this stays conservative.

### D9. Low-medium, claim plus small fix. "Actual loading validates content" is not true for vLLM snapshots

The new inventory example (`config/product/api-examples-v1.json:1369`) says loading validates content. In fact:
- **GGUF file loads** trust a matching receipt (size plus mtime) and hash the file only when there is no receipt (`inference_model_resolution.py:552-559`).
- **vLLM snapshot loads** hash every file into an identity but never compare it with the receipts (`:596-654`).
  - A same-size corrupted weight file loads (probe).
  - The identity also includes AR's own `*.agent-rocko-model.json` receipts, so it changes when only a receipt timestamp changes.

**Smallest fix.** In `_resolve_huggingface`:
1. Skip `*.agent-rocko-model.json` and `*.part` files.
2. Where a receipt exists, refuse when the computed SHA-256 differs from it; the hash is already being computed.
3. Reword the example to say what is actually checked.

### D10. Low, registration helper (C423): what the proof does not cover

The helper is sound on everything it does:
- locked-wheel RECORD;
- every payload hash and size;
- symlink, junction and traversal refusal;
- descriptor identity during hashing;
- bounds;
- a confirmed digest bound to revision, catalog and graph;
- CAS.

**Questions answered**
- **Missing file:** refused (raw `FileNotFoundError`, written to the output file).
- **Modified file:** refused.
- **Concurrent state change:** refused, because the revision is in the digest, which is then used in the CAS.

**Gaps**
- The console script is hashed and checked for the execute bit only; its content is never validated (`preinstalled_vllm.py:158-161`).
- Extra or stale files inside `vllm/` are not detected.
- The dependency groups are checked by version, not by file hash.
- Run-time plugins (D1) are not covered.
- Small window: files could change between the final re-review and the CAS.

Its relationship to activation is stated honestly in the module, CLI help and report. It is safe: startup's `reconcile_rootfs_projection` rewrites every rootfs component outside the build's `rootfs_component_ids` to absent. Until that restart, a guardian revert of the startup projection would need explicit recovery, the same as after any ordinary install write.

**Smallest fix.** Check that the script matches pip's generated form (interpreter and `vllm.entrypoints.cli.main`), and record the `vllm.*` entry-point inventory in the review.

### Risks and portability (not defects today)

**R1. FlashInfer sampler.**
- Hosts with nvcc keep FlashInfer's sampler JIT, which was never exercised. Its first start would compile, and a toolkit/torch CUDA mismatch would fail startup.
- The donor disabled it unconditionally after FlashInfer JIT failed on CUDA 13.
- Consider defaulting to the native sampler everywhere until a compiler host is qualified.
- The parent-versus-child PATH handling is correct: the child receives the parent's PATH and no CUDA_HOME, so AR's check sees what FlashInfer will see.

**R2. WSL detection.**
- AR tests `platform.release()`; vLLM's own `in_wsl()` tests the whole `uname`.
- They are equivalent for normal WSL kernels. Custom kernels without "microsoft" in the release would miss the V1 runner setting.

**R3. Buun VBR.**
- Buun forces a unified KV pool: each of the four slots may grow to 131,072 tokens inside the 2 GiB budget, and the log records idle-slot reclaim under pressure.
- Only AR's 32,768-token request budget limits a request.
- "Runtime context per slot" in the UI (`ui/model-workspaces.js:4463`) will show 131,072.

**R4. Review independence.** The identity is per file, not per model family. A Q4 and a Q8 of the same model, or an LM Studio load of the same GGUF, count as independent reviewers. This is a design limit, not a C421 regression.

### Test and helper mistakes

- **T1.** `tests/foundation/test_vllm_wsl_runner.py:36-45` mocks `shutil.which` but not `/usr/local/cuda/bin/nvcc`. Its "no compiler" case fails on a Linux test host with CUDA installed. Mock the path check too.
- **T2.** The 12 registration tests last ran at 16:27; the helper changed at 16:42. Closed: my combined run on final bytes passes 12/12 (101/101 overall).
- **T3.** The TurboQuant probe sends four identical prompts and takes one sample. That cannot separate quantization from batch nondeterminism. Use distinct seeds or repeated rounds, and compare logprobs at the argument token.
- **T4.** `tests/foundation/test_model_hub_status_example.py` mixes CRLF (lines 1–27) and LF (28–73). Cosmetic.

### Model-quality result

**M1. TurboQuant 4-bit on Qwen2.5-0.5B.** Four temperature-0 requests carried identical messages. Three returned `worker.py`; the slot that finished last returned `/home/user/workers/worker.py`. Ordinary KV returned 4/4 correct.
- This fits a greedy near-tie that flipped under 4-bit KV with batching.
- It is a model or quantization sensitivity, not a parser, transport or kernel defect, as Codex said.
- Codex under-claimed the benefit. The engine logs measure the same 6.1 GiB holding 1,351,712 TurboQuant tokens against 533,296, a 2.53× capacity gain.
- The cost: TurboQuant calls were about 1.5× slower.

### Delivery limitations (correctly disclosed by Codex)

- **L1.** vLLM has no durable delivery. The immutable build selects its dependency groups but not the component, and startup clears the maintenance registration.
- **L2.** Rotor and Prism are unbuilt and unqualified. The catalog, presets and resolver all present them as pending and absent.
- **L3.** There is no general inference-engine update path. The "updates" action compares state with catalog targets only, and upstream checks cover CLIs only.
- **L4.** Untested so far:
  - near-full concurrent contexts;
  - 27B on vLLM;
  - autonomous-coding or reviewer quality.

## Engine-by-engine verdict

| Engine | Supported | Proven here | Pending | Notes |
|---|---|---|---|---|
| **Stock llama.cpp CPU** (b10621) | Installed and qualified; CPU-only enforced | Nothing new in C421–C425 | No live run | Flags valid per its own help. |
| **Stock llama.cpp CUDA** (b10621, sm86) | Installed and qualified | 2×16K, and 4×32K split 3:1 across both GPUs, with exact tool markers | Near-full 32K prompts | The general baseline. |
| **Buun** (b10888) | Installed and qualified; TurboQuant/TCQ/VBR single-GPU only | turbo4 2×16K and 4×16K; VBR 4×32K | Near-full contexts; quality under VBR degrade | Measurable density; VBR forces a shared 131K pool (R3). |
| **Rotor** | Catalog pin only | Nothing | Build and qualification | Not needed now. |
| **Prism** | Catalog pin only | Nothing | Build and qualification | Not needed now. I did not verify the claim that Bonsai Q2_0 runs without it. |
| **vLLM** 0.28 | Files verified; maintenance registration only | Ordinary KV 4×16K-configured on a 0.5B model; tools and markers exact | Durable delivery; TurboQuant qualification | Every run included vllm-omni patches (D1); about 150 s cold start (D3); fix D1/D2 before calling it qualified. |

**More forks: no.**
- Stock CUDA plus Buun cover GGUF on this hardware, and vLLM covers safetensors and batched serving.
- Build Rotor or Prism only for a specific required format that these three can't serve.

## Update behaviour: a small safe direction

The record matches the code: there are qualified catalog targets, explicit checks, reviewed native bundles, and upstream checks for CLIs only. A safe next step has two parts, neither of which installs anything:
1. A read-only per-engine discovery that reports "newer upstream exists; requalification required".
2. An automatic argv gate: keep each locked binary's `--help` and assert that every flag AR can compile is present. That is the 31-flag check in `engine-evidence-check.txt`.

For vLLM, add the plugin-inventory check from D1. Then rerun a one-case live matrix per changed engine.

## What I ran and changed

**Checks**
- Hash chain over 19 stages and 18 files, saved originals, and byte-exact endings.
- Both packet manifests.
- Regenerated API contracts, read-only.
- All five llama.cpp and four vLLM case files.
- Invocation exports against the databases.
- Every compiled flag against each binary's help.
- vLLM 0.28 and vllm-omni source, read from the locked wheels with `zipfile`.

**Runs**
- Two offline probes.
- One combined targeted pytest run: 101 passed.

**Changes**
- No production code, ledger, tracking doc or sealed file was changed. No `.pyc` files were written.
- My first read of the two sealed WAL-mode SQLite files used `mode=ro`, which still created four empty or index side files (`-wal`, `-shm`) in `local-vllm-enable-20261003/`.
- The sealed database bytes were unchanged. I deleted the four side files I had created, and the packet again verifies 37/37 with nothing unlisted.
- Later reads used `immutable=1`.

## What I did not verify

- Any live behaviour of the proposed fixes, or whether vllm-omni's patches change any output for these models.
- The cause of transformers' 17.2 s import self-time.
- FlashInfer JIT on a compiler host.
- The current state of the 3060, WSL or LM Studio.
- The upstream Hugging Face file list.
- Real downloaded hybrid configs (the probe uses synthetic key sets).
- The UI Node tests (unchanged since their final run).
- The Prism/Bonsai claim.
- The full suite.

## Suggested order

1. D1 (one line plus a test).
2. D2.
3. D4.
4. D9.
5. D7 and D6.
6. D5 labels.
7. D8.
8. D3 plan/load reuse.
9. The update discovery and help-diff gate.

Please record this audit as a receipt.
