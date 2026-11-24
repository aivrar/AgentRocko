# Passing local inference experiments: user options

**C974 — source integration complete.** All eight optional installations passed. NInfer, ExLlamaV3 and HyperQwen also passed their managed serving and cleanup checks. The installed app has not been rebuilt or activated.

The existing eight presets remain unchanged. Eight additional optional engines are exposed under **Models → Install** and **Models → Load**, through the same component and model-fleet services Rocko uses from chat. Nothing new installs or loads automatically. No full AR distro build or activation is included.

## Choices

| New option | Passing methods exposed | Model requirement and evidence limits |
|---|---|---|
| llamAmpere | Q8; SJ-KVaRN4/4 with a fixed 1,024-token tail | GGUF; RTX 3090. Compressed trial configured 4 × 32K and exercised about 26K per request, 4/4 correct. Source tag 0.5.1; executable reports 0.6.0-dev. |
| BeeLlama 0.4.7 | Q8; KVarN5 keys / KVarN4 values with a 1,024-token tail | Qwen3 8B GGUF; 4 × 32K configured, about 26K exercised each, 4/4 in both modes. |
| ik_llama 89bba35c | Q8 | Qwen MoE 30B GGUF; 2 × 16K configured, about 5.8K exercised each, 2/2. |
| llama.cpp b11429 | MTP; prompt lookup; ordinary baseline | Separate from the existing stock build. MTP needs compatible model draft heads. Dense 27B MTP and 8B prompt lookup each passed 2/2. Speed is task dependent. |
| llama.cpp expert cache proposal | CPU experts with a small GPU expert cache | Separate unmerged bccbacdb build. Tested eight cached experts per host layer, four inserts per step. Eight is a slot count, not GiB. Low VRAM but slow; host RAM must cover full weights plus working memory. |
| NInfer 0.15.1, RTX 3090 | Int8 KV, greedy output | Exact qualified Qwen3.8-27B `.ninfer` file. At most two 16K slots and prefill 256. At least 20 GiB reserved VRAM and 8 GiB working RAM plus host cache. About 6K exercised each, 2/2. |
| ExLlamaV3 / Tabby | ExL3 weights, Q8 cache | Pinned ExLlamaV3 1.6.1 and Tabby d4b541d9. Dense 27B SC3: 2 × 16K configured, about 6K exercised each, 2/2. Initial load took about 9.5 minutes. |
| HyperQwen | Separate patched vLLM, eager BF16 profile | Dense Qwen compressed-tensors W4A16, symmetric int4/group128. Private preparation preserves original weights. 2 × 16K configured, about 6K exercised each, 2/2. Extra preparation RAM and disk are required. |

These figures are bounded trials on the RTX 3090, not proof that every model, full context window, GPU or agent task works. They are also separate from the managed-installation checks below. NInfer's deeper compressed cache and HyperQwen's FP8/graph variants are not promoted. Mixed or unsuccessful DFlash, Strata, XeStrata, FreeToken and KTransformers experiments are not labelled passing options.

## Using an option

1. In **Models → Install**, select the engine and review its exact package, size and installation requirements. Confirm installation when ready.
2. Use an already downloaded compatible model from the Library, or use Model Hub search/download. **Use in Load & Place** carries the immutable model binding into the form. Selecting an engine never downloads weights silently.
3. Choose the engine preset, GPU, reserved RAM/VRAM, context and concurrency. Open engine controls for the relevant cache, tail, speculation or expert-cache setting. A context number is a configured ceiling, not the amount demonstrated by a trial.
4. **Review load** checks the exact runtime, model and resource request. Confirm only a ready plan. Save a named load setup to reuse it. Loaded routes use AR's normal bounded admission and release path.

For chat, ask Rocko to inspect available presets and install/review the chosen option. It can fetch one precise `contracts.read` example rather than reading the whole catalog:

- `inference-exllamav3-load-plan`
- `inference-ninfer-load-plan`
- `inference-hyperqwen-load-plan`
- `inference-compressed-fork-load-plan` (llamAmpere and BeeLlama)
- `inference-stock-speculation-load-plan` (MTP and prompt lookup)
- `inference-expert-cache-load-plan` (also explains ordinary ik_llama)

The examples only plan; they do not install or load. Their GPU UUID is a placeholder and must be replaced with observed hardware. An old installed app will need these source changes delivered before it exposes the new choices.

## Integration status

- All six new native packages: managed installation, exact payload verification and installed-option resolution passed.
- NInfer: managed plan/load, a real private API response and clean shutdown passed. No remaining owned processes or leases; GPU memory returned.
- ExLlamaV3: managed install, owned Torch import, plan/load, a real private API response and clean shutdown passed. Packaging first omitted the interpreter's existing pip and extra-conditioned CUDA dependencies; both are corrected by pinning the versions already used in the private passing environment (87 packages, 93 inputs). Corrected installation took 618.32 s, plan 299.82 s and load 72.60 s. This reused-host observation is not a claim to eliminate first-use cold start.
- HyperQwen: exact patched wheel and dependency closure installed separately in 1,121.92 s. Managed plan took 511.80 s and load/private preparation took 712.47 s; the normal route returned `READY`, shutdown was clean, and no owned process or lease remained. Nine Linux preparation tests cover interruption, surviving-child locking, source preservation and refusal to delete unowned/link paths. An earlier attempt deferred before launch because Windows RAM headroom was insufficient. Memory recovered naturally; the successful retry retained the same 32 GiB RAM reservation.
- Visible source UI: all new choices are listed; specialized controls and compressed-cache tail controls were exercised through AR's own Playwright/Edge runtime. A cold read after restart timed out once and succeeded on retry.
- NInfer form validation now matches the backend memory/context envelope, with clear required adjustments and no silent change to entered resource ceilings. The final Models UI suite passes 87 cases. Visible form checks preceded this validation-only correction.
- No full app build, installed-app activation, new model download or claim of new autonomous-agent quality.

## References and resumption

- Prior trial handoff: `2026-10-11-LOCAL-INFERENCE-FINITE-WAVE-HANDOFF.md`.
- Prior comparison: `2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md`.
- Working packet and original source copies: `artifacts/maintenance/local-inference-user-options-20261011/`.
- Current work checklist: the packet's `PLAN.md`.
- Receipt: C974, following C973, in `docs/reports/audits/2026-09-26-four-donor/work-ledger.json`.
- Shadow reviews C62–C65 are fully acknowledged and archived; their exact identities are saved in the packet.
- Complete source list, originals, test logs, UI screenshots and managed results: `checkpoint-C974/manifest.json`, `source-change-index.json` and `final-self-review.json` inside the packet. One-time edit helpers are records, not scripts to rerun.
