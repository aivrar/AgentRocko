# Local inference readiness: source work and observed runtime matrix

2026-10-03. This is the current operation; the preceding harness closing pass remains separate.

## Scope and current status

Use the existing portable runtimes to qualify a small useful set for concurrent local workers. No app packaging, activation, replacement distro, new fork or donor credential/state copies. All results below use real installed runtimes through AR's fleet, containment and resource broker. These are tool protocol and long-input concurrency checks, not proof of autonomous coding or reviewer quality.

Stock CUDA and Buun concurrency checks are complete. Rocko downloaded the complete small Qwen checkpoint through visible Chat/Model Hub approvals, then verified all nine completion receipts after a restart. vLLM live loading is blocked by AR component qualification/install state, not missing weights. No vLLM live qualification is claimed.

## Observed configurations

Qwen3.8-27B Q4_K_M, RTX3090 24 GB, RTX3060 12 GB, about 51 GB WSL RAM. The 3060's existing workload was preserved. Each worker made one genuine read_file call and returned its own exact marker from the tool result. All tested markers were correct; all owned processes and resource leases were cleared after each case.

| Runtime / KV | Workers x per-request budget | Prompt per worker | Concurrent job wall time | Peak GPU use | Load time |
|---|---:|---:|---:|---|---:|
| Stock CUDA / f16 | 2 x 16K | ~6.9K | 15.9 s | 3090: 18,751 MiB | 242 s cold |
| Buun / turbo4 | 2 x 16K | ~6.9K | 17.5 s | 3090: 17,657 MiB | 294 s cold |
| Buun / turbo4 | 4 x 16K | ~6.9K | 34.6 s | 3090: 18,663 MiB | 14.2 s warm |
| Buun / VBR, 2 GB KV target | 4 x 32K | ~20.9K | 130.1 s | 3090: 20,315 MiB | 11.9 s warm |
| Stock CUDA / f16, layer split 3:1 | 4 x 32K | ~20.9K | 96.6 s | 3090: 18,659; 3060: 8,770 MiB | 18.0 s warm |

GPU values are sampled total device use, not incremental allocations. Split-load 3060 use includes its existing ~1.9 GB workload. Different prompt lengths make the 16K and 32K rows unsuitable for direct speed comparison. VBR and split use the same long fixture; VBR reclaimed idle slots under pressure. Four near-full 32K prompts have not been proven. Warm loads benefit from a running distro and OS file cache; they are not a cold-start guarantee. RSS high-water was about 17.3 GB on the last three cases. Keeping shared weights loaded avoids repeating the cold load; four isolated copies of 27B Q4 weights would require about 68 GB before KV/workspace memory.

## Smallest useful runtime set

- Stock llama.cpp CUDA: baseline, standard KV formats, layer splitting across both GPUs.
- Buun: retain for measured single-GPU compressed KV / VBR density. It saves memory here, not universal latency. Keep the qualified single-GPU TurboQuant restriction until a newer binary is separately qualified.
- vLLM: retain as an optional safetensors/batched runtime. Installed 0.28 has native TurboQuant formats, so donor legacy source-patch recipes are unnecessary. Complete small checkpoint downloaded; live loading is pending qualified component delivery.
- Rotor and Prism: leave optional and visibly unqualified. Build only for a chosen model/cache format the retained runtimes cannot serve. Standard Q2_0 Bonsai weights do not themselves require Prism's PQ2_0 fork.

## Material source fixes

1. Expose the installed vLLM native TurboQuant formats and explicit float16/bfloat16 KV in validated backend options and the Load UI.
2. Make prefix caching false send --no-enable-prefix-caching; omitting it left the installed runtime's default enabled.
3. Reject known hybrid/recurrent native-TurboQuant configurations before startup; ordinary KV remains available.
4. Refuse config-only or incomplete indexed HF checkpoints before reserving/loading a worker.
5. Carry the native fleet's saved model-content fingerprint into model routes and saved model-call metadata, so a new alias/port cannot prove independent review of identical weights. Native receipts without that identity cannot prove independence from another native load, while a saved primary remains discoverable before load and binds the exact fleet identity at dispatch. Completed results remain stored.

No tool-catalog, routing policy, dependency or component lock changes. Source changes have targeted regression tests. The final 14-file source/test inventory is final-source-changes.json; final-source-review.diff and self-audit.json record the closing review.

## Primary upstream and donor references

- Stock release: https://github.com/ggml-org/llama.cpp/releases/tag/v0.4.1
- Stock server controls: https://raw.githubusercontent.com/ggml-org/llama.cpp/v0.4.1/tools/server/README.md
- Buun: https://github.com/spiritbuun/buun-llama-cpp/blob/master/README.md
- Rotor: https://raw.githubusercontent.com/johndpope/llama-cpp-turboquant/feature/planarquant-kv-cache/README.md
- Prism: https://raw.githubusercontent.com/PrismML-Eng/llama.cpp/prism/README.md
- vLLM native cache definitions: https://github.com/vllm-project/vllm/blob/main/vllm/config/cache.py
- vLLM TurboQuant backend: https://github.com/vllm-project/vllm/blob/main/vllm/v1/attention/backends/turboquant_attn.py
- Quantization hardware support: https://docs.vllm.ai/en/latest/features/quantization/
- Donor: E:/linux/template/app/apps/TQ_Server/vllm_services/services.py, vllm_services/setup_vllm.sh, shared/fleet_controller.py, setup.sh. Donor legacy patch scripts were read, not executed.

Current stock v0.4.1 changed load flags; updating a qualified old binary requires argv requalification. AR uses its exact existing locked builds in these tests, not the latest GitHub source. Newer Buun capabilities are research, not proof about AR's older locked binary.

## Evidence and continuation

All current evidence: artifacts/maintenance/local-inference-readiness-20261003/. Five case JSON files contain configuration, real tool replies, timing, GPU samples and cleanup. source_launch.py and ui_console.py record the source-only visible UI composition; ui-commands/ and operator-ui/ retain user prompts and exact approval observations. The first download attempts timed out while approval waits consumed the immutable five-minute chat budget. No download or successful autonomous setup is inferred from those attempts.

## Verification so far

- vLLM cache/control contracts, snapshot resolution and llama options: 103 unique passing cases across python-tests.txt and the four-case python-followup.txt. The initial three setup errors came from an oversized pytest parameter label; short labels fixed the test setup.
- Checkpoint completeness: 20 passed after the final resolver edit (8 new cases plus 12 related existing cases), completeness-tests.txt.
- Load UI: 55 existing cases passed; the new native cache/plan round-trip case passed separately on final bytes (56 unique cases), ui-tests.txt and ui-native-cache-test.txt.
- Native identity/primary integration: 46 passed on final source/test bytes, native-final-integrated-tests.txt. The earlier fleet/provider run had 54 passing cases and two failures from a fixture missing native per-slot context; the corrected new cases pass. A source self-check caught and fixed the cold-primary equality integration before delivery.
- Ruff checks are clean. Saved-original comparison confirms every unchanged source line keeps its exact bytes and line ending.

Operator/test mistakes are retained in the evidence, not attributed to AR. The initial native test's --basetemp parent was missing; a byte-replacement assertion stopped an intermediate edit; and a native recovery fixture lacked request_context_tokens. These were corrected. No failing intermediate stage is described as delivered.

## AR-led model acquisition and completion check

Visible Grok-led Chat selected Qwen/Qwen2.5-0.5B-Instruct at exact revision 7ae557604adf67be50417f59c2c2f167def9a775. It used Model Hub search, info, review, and the approved plan digest to start all nine files. The weights are 988,097,824 bytes; full resolved snapshot is about 999.6 MB, including small receipt metadata. checkpoint-download-verified.json records every actual file hash and exact shared-cache path. Existing Qwen 27B and its vision projector were retained.

This was assisted setup, not a seamless autonomous first-start claim. Initial broad turns expired while operator approval delays consumed the immutable 300-second chat deadline. One info call also included an invalid extra field and was refused. Splitting repository inspection from the exact approved transfer allowed the transfer to start; the transfer finished even though that chat turn expired before reporting.

A follow-up exposed missing discoverable status guidance. Added two examples to the existing API example catalog: model-hub-download-status for current-process activity, and model-hub-local-inventory for durable completion receipts. Activity is bounded, expires, and disappears after restart; an empty activity list cannot prove missing files. Inventory checks receipts and file sizes, not a fresh content hash. Loading verifies the model content. No product permissions, tool definitions, networking or download behavior changed.

The final normal UI prompt explicitly asked for completed local inventory after restart. Rocko independently looked up the example, requested exactly action=inventory/limit=200, and after UI approval reported all nine pinned files and the retained 27B/projector. It took about 124 seconds, five tool calls and one rejected discovery call. This qualifies the assisted inventory route, not fully unassisted recovery from any earlier error. inventory-run-saved-pages.json exports only that new request's saved activity; inventory-retest-result.png records the visible UI.

## vLLM delivery blocker and bounded next step

The installed rootfs contains vLLM 0.28 and its qualified python.vllm-runtime dependency group. However, inference.vllm itself is absent in component state. The fleet refuses before creating a worker: InferenceRuntimeUnavailable: engine component is not installed. The Install UI shows qualified_component_lock_missing and whole_product_replacement_driver_unavailable. Its Load UI accurately shows Partial and exposes the new native KV choices; selecting an option does not install or start the engine.

This is the existing immutable shared-Python/rootfs delivery boundary. No install-state edits, unqualified raw server launch, source patching of installed packages, app build, package installation or activation was used to bypass it. vllm-4x16k-auto.json records the refusal and clean resource release. A second TurboQuant load would hit the same guard, so it was not repeated.

Next: prepare and qualify the optional vLLM component through the existing rootfs lifecycle, then deliver it with explicit build/activation authorization. Once the component is genuinely installed, run the already prepared vllm_probe.py for auto and turboquant_4bit_nc, four 16K requests, using the downloaded small checkpoint. Test the two fixed configurations once; expand only for a material failure. Do not redownload the checkpoint or add another fork. A small-model runtime test will not establish Qwen 27B coding quality.

## Final focused verification and handoff

- API example/contract lookup: 20 existing cases passed; the two final status/inventory tests passed on final bytes. The new inventory regression uses a real completion receipt and a new manager, proves no network/start side effects, and excludes a removed file.
- Existing runtime/control suites and final native identity tests are listed above; no full suite or repeated successful GPU matrix was run.
- Final source has 14 changed/new files, including all four new test files and the changed UI test. Originals, final hashes, preserved unchanged line endings, and the complete diff are indexed in final-source-changes.json.
- Self-audit distinguishes transport readiness, known attention compatibility, measured tool/concurrency performance, stable model identity, cache receipts and actual model content. It does not claim every model architecture, near-full four-slot context, native TurboQuant kernel, installed app or reviewer quality is qualified.
- Report, PLAN.json and work-ledger receipts C421-C422 are the continuation entry points. The earlier core-harness closing assessment remains separate and its open qualifications are retained.

Final own-resource shutdown was clean with no survivors. The governed browser also stopped cleanly. Final device totals were 3090: 0 MiB and 3060: 1,867 MiB. No global WSL shutdown or other-distro termination was issued. The small checkpoint remains in shared distro cache. The source-only test did not change the installed app.
