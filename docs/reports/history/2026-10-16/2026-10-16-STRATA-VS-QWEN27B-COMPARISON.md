# Strata versus dense Qwen: actual local comparison

2026-10-16. **Strata works and is competitive on this small suite. It was faster at sustained original generation, while dense Qwen was substantially faster at long-prompt processing and the coding loop. This does not establish that either model is generally smarter.**

Evidence: [comparison packet](artifacts/maintenance/strata-vs-qwen27b-20261016/), especially [metrics](artifacts/maintenance/strata-vs-qwen27b-20261016/metrics.json), [raw Strata calls](artifacts/maintenance/strata-vs-qwen27b-20261016/strata-benchmark.json), [raw dense calls](artifacts/maintenance/strata-vs-qwen27b-20261016/dense-benchmark.json), and [UI review](artifacts/maintenance/strata-vs-qwen27b-20261016/ui-evidence/review.json).

## Results

| Check | Strata Flash-Next IQ2_XS | Dense Qwen3.8-27B Q4_K_M |
|---|---:|---:|
| Sustained original generation, 1,024 output tokens | **56.7 tokens/s** | 41.8 tokens/s |
| Same generation, full request time | **19.981 s** | 24.666 s |
| Fresh 12,948-token document, prompt processing | 336.0 tokens/s | **939.8 tokens/s** |
| Document extraction, complete request | 40.090 s | **14.318 s** |
| Exact repeated document request | 1.247 s | **0.694 s** |
| Code repair, model-call time | 23.846 s, 5 calls | **8.224 s, 4 calls** |
| Independent coding checks | **40/40** | **40/40** |
| Code writes / model-requested test runs | 1 / 2 | 1 / 1 |
| Complete native suite, summed request time | 117.448 s | **77.749 s** |
| Peak sampled 3090 memory | 21,894 MiB | **17,940 MiB** |

Both gave substantively correct answers on the duplicate-event accounting, unknown-status judgment, constrained scheduling, document extraction, and coding fixture. This is five small task types, not a broad benchmark or a statistical reliability estimate. Repeating the document is a cache test, not another independent quality pass.

Formatting remained imperfect. Both wrapped their correct JSON object and arrays in Markdown fences, so the preserved strict JSON scores fail. Dense Qwen also explained the correct scheduling answer instead of returning only the integer; Strata returned just `11`. The separate semantic review does not overwrite those failures. No constrained `response_format` was requested in these benchmark calls.

The story was intentionally capped at 1,024 tokens to measure sustained decoding. Both reached the cap; neither is credited with completing the requested twelve-scene story. The headline generation rates exclude prompt processing and come from native endpoint timings; full request times are shown separately.

## Real AR UI run

Through a visible Edge window controlled by AR's own browser tool, I searched the model hub, filtered the exact draft filename, reviewed and downloaded it, connected the local endpoint, restarted the isolated source app, and sent:

> Check which local model engines are installed and give me a short list. Do not install or start anything.

Strata completed this single-prompt task without approvals or follow-up prompts. Its answer matches the saved tool results: the **isolated test state** had zero installed inference components and sixteen catalog candidates. This says nothing about the normal installation's actual installed engines. Strata itself was the separately governed external endpoint, outside that isolated component registry.

The run took **4 minutes 50 seconds**, eight model calls and fourteen tool calls: ten successful and four failed reads. It guessed unsupported `list`, `examples`, and `status` actions, and sent an invalid `catalog` payload with `limit: 200`; it then recovered using the supported availability search. All calls were reads; nothing was installed or started. This is a real completion, but inefficient and close to the turn deadline. Dense Qwen did not receive this separate UI inventory test, so it is not a head-to-head UI comparison.

[Final UI screenshot](artifacts/maintenance/strata-vs-qwen27b-20261016/download-browser/strata-finished-answer.png) and [saved activity view](artifacts/maintenance/strata-vs-qwen27b-20261016/download-browser/commands/038.result.json). The packet retains all 73 private UI events and 32 referenced artifacts, totaling about 266 KB of artifact content. Their payload hashes and stream links were checked; event hashes were not independently recomputed.

## Settings and fairness

- Both endpoints used the same RTX3090, one 16,384-token sequence, four physical cores (logical IDs 0, 2, 4, 6), normal AR native containment and admission, niceness 10, and the existing host memory/CPU pressure safeguards. Two physical cores remained outside the comparison affinity. The desktop 3060 was not used for inference.
- Identical frozen user prompts, tool definitions, test source, output ceilings and scoring were used. Three reasoning questions enabled thinking with a 1,024-token budget; story, context and coding tools disabled thinking. Different native chat templates account for a small difference in the initial coding prompt token counts.
- The coding test used a private endpoint test driver with actual structured read/write/test calls. Writes update its isolated source fixture in memory, and the final source is retained as a file. Independent checks execute the constrained pure function in a child interpreter. It is **not** an AR workspace-permission, reviewer or campaign-loop qualification.
- Quantizations and architectures differ: official ISTA GSQ/RCO IQ2_XS versus the existing bartowski dense Q4_K_M. These are practical deployment choices, not a controlled comparison of intrinsic model quality at equal precision.
- Dense runtime: installed llama.cpp CUDA build 10621, commit `c1d0e7a00`, with native MTP, Q8 KV and flash attention. Strata: v0.1.44.1, commit `296b59d2f73c8f04a805df29c2fa97655adace78`, with the previously reviewed private Linux memory-probe correction, INT8 KV, pageable RAM complement and quality-first `STRATA_ROUTE_TAIL_SKIP=0`.

## The important Strata setup improvement

The previous successful profile had suffix speculation but **no MTP draft**. This run added the compatible stock draft, speculation 4 with minimum probability 0.5, upstream `prefill auto`, and better physical-core placement. These changes were grouped; this is not an A/B experiment attributing the gain solely to MTP.

AR's UI downloaded only `mtp-q2_0.gguf` (889,017,216 bytes) from `SC117/Qwen3.8-Flash-Next-GSQ-RCO-abliterated-GGUF`, pinned at `eec4e10a2c29b440a2ae85591fa11569ce752963`. Its SHA-256 is `a22206a4d74eafbf31063a84610292535fb3b49af9a339963817fd04aed81e4d`. The repository's draft is documented as extracted from the **stock** Qwen checkpoint; the abliterated trunk was not downloaded or used. The official ISTA main-model shards and native pack remain unchanged.

The pinned upstream `mtp_rt.py` prepared the runtime files, and the pinned current draft vocabulary was applied. [Preparation evidence](artifacts/maintenance/strata-vs-qwen27b-20261016/mtp-prepared.json). The verified runtime remains in the private SSD ext4 volume for reuse. [Upstream Strata details](https://github.com/Niko1221/Strata/blob/296b59d2f73c8f04a805df29c2fa97655adace78/docs/DETAILS.md) describe the options; local outcomes above are our measurements, not upstream performance claims.

## Startup, resources and operator corrections

Strata reached READY in 146.079 seconds from the SSD working volume; dense Qwen took 248.197 seconds from the original HDD model volume. **Those startup times are not a fair engine comparison.** Warm inference is reported separately. No additional giant model copy, main-model download, inference rebuild or app/distro build was performed.

Strata retained at least 15.21 GiB of combined RAM headroom above the safety floor; dense Qwen retained 22.73 GiB. Peak sampled Windows CPU busy fraction was 72.6% and 38.9%, respectively. Neither triggered a pressure stop. These are sampled observations, not guarantees against every brief peak.

Before inference, the draft card's folder name differed from the repository listing, and its conversion tool needed the already-present pinned `gguf-py` path set explicitly. The browser helper needed duplicate-control selection, and one unsupported automation action was refused. After Strata stopped, the baseline's first port check encountered the old port's TIME_WAIT state; it stopped before any engine spawn or model call. Dense Qwen used a fresh port. Shutdown clicks while the activity drawer was open were refused; closing the drawer allowed normal shutdown. These were operator setup issues, not model failures or reasons to repeat inference.

## Conclusion and remaining limits

The advertised speed was **not reproduced as a general rate**: sustained original text was about 57 tokens/s, and the large prompt processed at 336 tokens/s. Very short or special reasoning calls produced different rates; they are not a substitute for the sustained sample. Exact prefix reuse was effective on both engines.

Strata is now a demonstrated optional local worker candidate. Dense Qwen remains the more efficient choice in this particular tool/context-heavy suite, despite losing the original-generation throughput sample. Neither result proves general superiority. Larger coding projects, vision, very long context, multiple concurrent sequences, native Windows execution and durable managed Strata installation/update remain unqualified.

The source-development UI used isolated state and a recorded dependency-check fixture; installed/native app startup is not qualified. No existing accounts or credentials were copied. No production source or permissions were changed.

Both engines, the source app, browser and sampler were stopped. Native leases and tracked native processes are zero; the 3090 returned to 6 MiB. Both model VHDs detached and passed exclusive Windows opens. Model assets and the new MTP draft/runtime are retained. [Closure proof](artifacts/maintenance/strata-vs-qwen27b-20261016/closure.json).
