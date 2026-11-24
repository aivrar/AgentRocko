# tqLLM and Magnitude: completed optional-engine trials

2026-10-16 local date; observations finished 2026-10-17 UTC. User authorized trying both engines, inference-library builds and model downloads through AR's visible UI.

**Both engines worked with AR's existing compatible endpoint connector and completed the frozen coding task. tqLLM is the stronger next managed-integration candidate for this 3090. Neither has been added as a qualified one-click component/preset by this experiment.** These are useful experimental endpoints, not a claim of universal hardware support or a finished portable installer.

No app/distro image was built. No product Python, UI, settings defaults, permissions, tool catalogs or installed-user connections were changed. No hosted model/account was used. Changes are research, qualification scripts and evidence only.

## Results

Same retained Qwen3.8-27B Q4_K_M target, same 3090, temperature zero, thinking disabled in the endpoint fixtures. tqLLM additionally used a TQ3 DFlash2 drafter/vocabulary; Magnitude used its standalone-model configuration and reported draft counters without an external companion supplied. These are different execution configurations, not a controlled proof of identical numerical output or an engine-wide speed ranking.

| Check | tqLLM | Magnitude |
| --- | --- | --- |
| Real AR source-UI chat | Correct JSON; screenshot inspected | Correct JSON; screenshot inspected |
| Frozen coding/tool task | 40/40 cases on one-slot and two-slot profiles | 40/40 cases on standalone configuration |
| Model-requested actions | One read, one edit, one test per coding run | One read, one edit, one test |
| Sustained 1,024-token reply, client elapsed | 12.947 s | 22.458 s |
| Two concurrent 1,024-token replies, combined elapsed | 17.398 s | 25.357 s |
| Aggregate completion throughput, two clients | 117.711 tokens/s | 80.766 tokens/s |
| Engine-reported single decode speed | 81.590 tokens/s | 51.649 tokens/s |
| Fresh / exact-repeat 12,948-token document | 15.560 / 0.519 s | 13.067 / 0.626 s |
| Peak sampled total GPU memory | 21,578 MiB, two-slot profile | 22,364 MiB |
| Peak sampled descendant RSS | 1.67 GiB, two-slot profile | 2.54 GiB |

Client elapsed includes work beyond the server's decode timer; do not mix these definitions to calculate a speed multiplier. Sustained-generation output caps were intentional throughput probes, not failed autonomous jobs. The three coding runs reuse the same 40-case oracle: 120 case executions, **40 distinct cases**.

All coding runs made real tool calls and passed an independent final check. These endpoint fixtures execute only the bounded qualification file/test tools; they do not demonstrate a complete AR worker/reviewer campaign. The two AR chat checks used the normal saved connection, restart and visible chat path. Both screenshots were opened and inspected.

Eight document answers contained the correct checksum values but wrapped their requested JSON in Markdown. They remain **strict-format failures**. No AR parser, acceptance check or permission was loosened. Magnitude's two concurrent document questions had different expected answers and returned the corresponding distinct values. Only the exact-repeat document demonstrated cache reuse; its changed-question partner reported no cached tokens. Do not claim arbitrary cross-request prefix sharing from this run.

## tqLLM configuration and limits

- Pinned [source](https://github.com/turbo-tan/tqllm/tree/23af3c9a228c4b00a631f1b2444bf9eb15aa35ea): `23af3c9a228c4b00a631f1b2444bf9eb15aa35ea`. Native binary SHA-256: `177b4cb8dba107d81cc110a12478d0735d4510203b4643cfe0386fffc29348fa`.
- Native build used two CPU cores, explicit CUDA sm86, and privately staged exact NVIDIA libraries. Missing profiler headers and a cuBLAS/cuSOLVER ABI mismatch were corrected without replacing shared Strata, Python or creative dependencies. Successful build work was reused.
- Retained target: 17,772,537,440-byte bartowski GGUF. AR's visible Model Library downloaded only `YTan2000/Qwen3.8-27B-TQ` revision `4a74bae323adaab36d40d4b8e49b5a1b02a6faf6`: the 785,487,488-byte TQ3 draft and 389,623-byte vocabulary. Their verified SHA-256 values are recorded in `trial-inputs.json`, `draft-metadata.json` and the UI download snapshots. No second main-model copy.
- One 16K slot cold startup: 336.132 s. Two slots, 32K total / 16K each: 188.091 s on a later load. Both health responses reported an empty fit-change string. Do not call the later load another independent cold-storage result.
- Explicit q8 KV, bounded 32-graph cache, 256-token prefill chunk, 2,048-row GEMM blocks, 2,048 MiB GPU headroom and refusal of fit-limit reductions. Prompt cache was enabled only for the single-slot profile. Actual server `busy=2` was observed in the concurrent document run.
- The fast vocabulary head is not certified full-vocabulary argmax parity. The earlier stock llama.cpp 41.8 tokens/s measurement is historical context, not proof of a lossless multiplier. Other quants, architectures, GPUs, maximum contexts, vision and JSON-schema constraints remain unqualified here.
- This private build still references the trial toolchain's CUDA runtime. A distributable addon must close that dependency with relative paths and be re-qualified after relocation. No machine-specific test path has been added to product code.

## Magnitude configuration and limits

- Used the [released 0.2.9 assets](https://github.com/magnitudedev/magnitude/releases/tag/%40magnitudedev/cli%400.2.9), not the unfinished V4 prototype. CLI release source: `954d677da7bc5e248775f0e0a4e6ed3c1872b578`. The native ICN reports `0.1.0+src.c9f7af8e83994159ad99e00c`; that is a native build identifier, **not a verified Git commit**. Exact release archive hashes are saved.
- Staged CLI/ACN for feasibility, then ran the released ICN directly in a private foreground profile. Its installation declaration was made from its actual release build identity. No desktop, boot service or Magnitude automatic updater was installed.
- CUDA detected the selected 3090. WSL Vulkan reported no driver; CUDA testing succeeded without adding Vulkan. CPU, AMD/Intel, Windows-native and other OS performance were not tested.
- Broad cache discovery did not finish in the short initial observation. A narrowed cache view used a hard link to the retained target, with no copied weights. Its inventory read through the target file before publishing the model. Slow discovery is a measured cost here; the exact internal reason is not proven by the public release-source inspection.
- Preview selected the correct GPU and estimated 20,332,072,446 bytes. The loaded instance reported a 262,144-token serving context with GPU allocation fields saved in `magnitude-load-result.json`. Only approximately 13K prompt tokens and two concurrent clients were exercised: **262K capacity was not qualified**.
- One load submission timed out at the operator client's 30-second bound. It was not resubmitted. The existing instance continued loading and was observed Ready. Normal instance stop returned HTTP 204 and `Stopped / user_stop` before whole-service cleanup.
- Its catalog-configured external DFlash2 companion, broader autotuning, maximum session count and automatic context/VRAM behavior across other hardware remain unqualified. The standalone result must not be presented as its fastest possible configuration.

## Resources, footprint and cleanup

Resource admission, CPU containment, host-pressure checks and owned child cleanup used AR's existing authorities. Over-large private trial reservations were refused **before model startup**; corrected trial budgets added descendant RSS checks. Completed runs had no pressure stop. This is not a change to AR's resource defaults.

All model reads stayed inside Linux's separate model volume. The 3060 was not selected or evicted. Completed controllers released every lease and descendant, and the 3090 returned to 6 MiB. The visible browser, source UI and Windows counter stopped. Both model/toolchain volumes detached successfully, and the owned AR WSL distro is stopped.

The private trial occupied 5.19 GiB before final residue cleanup, excluding the existing main-model hard link. This includes downloads, expanded runtimes, build/cache data and the new draft. Source-UI startup also fetched 654 MB of unused CLI-update payloads into its isolated test state; those were removed. The ACN doctor's incidental 5.7 MB ripgrep helper was removed. The temporary main-model alias was unlinked, retaining the original file. No model library was deleted and no global cache drop was issued. Remaining optional trial material is approximately 4.6 GiB, **not added to the app image**.

The final Windows counter showed 39.18 GB physical RAM available. File-specific idle-cache advice and volume detach were used; no Windows page-file policy, global WSL setting or foreign model was changed.

One transient Linux cleanup-check process was stopped prematurely by the operator's distro termination. No result was claimed from it. Final verification instead checks the stopped distro and the completed volume, native-owner, browser and counter receipts; see `cleanup-verified.json`.

## Decision and remaining integration

The **try-both slice is complete**. Both are useful optional user-managed endpoint candidates and neither replaces existing engines. tqLLM earns the first managed-integration slot for this NVIDIA worker workload; Magnitude also merits an optional release-backed integration.

Still required before advertising one-click managed install/load:

1. Small catalog/recipe records, on-demand dependency acquisition and a complete portable runtime closure; no large unselected engine payload in the base image. tqLLM needs a pinned source-build or separately published binary route; Magnitude can use its released ICN assets.
2. Normal AR-owned lifecycle, model/draft identity, actual context/capacity and reservation mapping through the existing fleet. Keep manual compatible endpoints available. Do not add another scheduler.
3. A focused install/load/unload/relocation check on the final package. Existing model-task checks need not be repeated unless the runtime/configuration changes.

Do not label either candidate as a fully qualified managed preset yet. No broad test suite was run because product source did not change. No shadow-auditor mail was read or sent.

## Evidence

- Initial assessment: [source-pinned candidate review](side_auditor/2026-10-16-tqllm-magnitude-engine-assessment.md).
- Plan: [qualification sequence](2026-10-16-TQLLM-MAGNITUDE-QUALIFICATION-PLAN.md).
- Packet: [README](artifacts/maintenance/tqllm-magnitude-qualification-20261016/README.md), containing setup corrections, raw requests/responses, frozen oracle, build logs, resource records, browser journals/screenshots and cleanup receipts.
- Self-audit: [claims and scope checks](artifacts/maintenance/tqllm-magnitude-qualification-20261016/SELF_AUDIT.md).
