# GPTQ loading qualification: C885

The selected **disposable** GPTQModel 4.2.5 / Optimum 2.0 candidate now passes an actual quantized Qwen2.5-Omni thinker checkpoint round trip and a tiny 3090 forward pass under AR's installed Torch/Transformers. This is a synthetic 485,654-byte checkpoint, not the complete 7B model, media-quality qualification, installed backend, or full-mode closure. Six optional gates remain; Moshi is deferred.

## Verified changes

- Product source: the early GPTQ prerequisite guard now compares normalized public versions and refuses the specifically verified Optimum 2.1.0/2.2.0 with GPTQModel 4.2.5, alongside the existing Optimum 2.3.0 minimum. Four regressions failed before; **14 focused cases pass on final source**, including preview/public/direct refusal without starting workers or reserving resources. Ruff passes. No broader suite was rerun. Unknown releases are not invented as compatible or incompatible.
- Candidate only: Optimum passed `desc_act, sym` in the reverse order expected by TorchQuantLinear. Real conversion reproduced the swap; keyword arguments fix all four combinations. The official 7B checkpoint has both flags true, so this swap alone would not change that specific checkpoint's flags.
- Candidate only: a malformed quantized tensor was accepted by HF loading because its generic shape check deliberately excludes quantized models. The Torch backend now records its constructor's expected buffer shapes and checks them before kernel initialization. The same malformed shape is refused with a clear ValueError. This is a selected shape check, not validation of every possible malformed quantization value or backend.
- The earlier three official initialization-import corrections remain applied only to scratch GPTQ sources. Shared installed dependencies remain unchanged.

## Final native evidence

`artifacts/maintenance/creative-backend-quantized-path-20261010/seventh-result.json` records exit 0, no timeout, 117.257 seconds including preparation and cleanup. The exact child source was saved and executed from the temporary directory; its hash is `adec6d30a53a50111895365287ecb739c941ad4f3378a615a4fd3a4c2de6cc3d`.

The synthetic checkpoint uses the [official 7B configuration](https://huggingface.co/Qwen/Qwen2.5-Omni-7B-GPTQ-Int4/raw/main/config.json)'s 4-bit GPTQ-v1 format, group size 128, symmetric quantization and activation ordering. Its nonidentity group indices and unequal scales exercise that ordering. It contains seven quantized thinker linear layers, tiny audio/vision modules, an empty synthetic speaker map and no talker. It tests text forward operations, not audio/vision inference.

- Explicit GPTQ/Optimum availability and quantizer construction pass without the C884 metadata-discovery substitution.
- Packed CPU output matches the exact-grid dense reference with maximum error 0.
- HF reload preserves all **96 state_dict tensors** exactly: parameters and persistent buffers. No parameter or buffer remains meta.
- Reloaded FP16 logits differ from the manually half-converted fixture by at most 0.00048828125, within the existing dense-reference tolerance (rtol/atol 0.002). Nonpersistent positional/rotary buffers have observed FP16-versus-FP32 differences; these are recorded, not called byte-identical. This observation is consistent with the small output difference, not a controlled causal experiment.
- Six named Torch initializer functions and PreTrainedModel.init_weights retain their exact identities after import, successful load, failed load and the GPU forward. This does not exercise unrelated GPTQModel direct-loader APIs or all possible failure points.
- Malformed qweight shape [63,256] versus expected [64,256] is refused; the good and malformed checkpoints are separate files.
- The tiny 3090 forward matches the loaded CPU result exactly. Peak Torch allocation is **9,813,504 bytes**; process maximum RSS is **1,722,332 KiB**. These are tiny-fixture figures, not a full-model estimate or total GPU-driver memory.
- Torch compile-disable is true, Dynamo counters are empty, and the Inductor cache contains no files. The upstream log still says compilation triggered when its wrapper is entered; that log is not proof of compilation. No native compiler or app build was invoked.
- All probe children were waited for and all their temporary Linux folders removed. Final process inventory contains no Python worker; the 3090 returned to 6 MiB. The 3060 desktop remains in use and was not targeted.

## Self-audit: retained failures and efficiency

Seven bounded attempts are preserved; only the seventh is a complete pass. Early attempts exposed mistakes in this test setup: a flat Linear fixture was not traversed by the replacement routine; dequantization was requested before post_init; runtime shared bit-shift buffers could not be saved as a normal checkpoint. The fourth required unjustified bitwise FP16 output equality despite exact loaded weights, later narrowed to the already-used numerical tolerance with nonpersistent-buffer differences explicitly measured. The fifth exposed the real missing shape refusal. The sixth reached the successful GPU comparison but failed an overstrict empty-cache-directory assertion; the seventh checks actual cache contents and graph counts instead. These retries cost time and are not seven separate qualification successes.

A broad artifact-file search was also unnecessary and was stopped after confirming its exact process command. Future probes should establish fixture serialization, numerical tolerances and exact immutable launch inputs before paying the native import cost. Standard imports still take tens of seconds; no startup speedup is claimed. No successful unrelated model generation or suite was repeated.

The two new Windows pytest temporary folders are retained; the three older C884 folders remain after the earlier automatic approval rejection, without an alternative deletion attempt. Native scratch cleanup is separate and succeeded.

## Audit, source integrity and next boundary

Fully read and archived letter 015039 and `C884_BACKEND_REPAIR_AUDIT.md`. Version aliases and known 2.1/2.2 pairs are fixed; buffer wording is narrowed; immutable launch identity is used in the final probes. Earlier helper hash fields are completion-time fingerprints, with their retained source copies; no past evidence was rewritten.

Only omni_engine_catalog.py and its existing prerequisite test changed in product source. Unchanged lines retain their bytes/endings. The candidate's precise import, keyword and shape patches are retained separately; an unpatched package or arbitrary local version label must not be treated as this candidate. AR uses the HF/Optimum loader, not GPTQModel's separate global-initializer-patching load APIs; those remain unqualified if exposed later.

Next: obtain the complete intended checkpoint through AR's UI, establish its actual cold-memory requirement under the existing admission policy, and qualify bounded text/media inference. The selected eager Torch backend must be explicit; automatic selection of an untested native/Triton kernel is not covered. Package delivery/provenance, shared dependency closure and installed operation remain separate from this disposable test. No admission margin was reduced, dependency installed, model weights downloaded, credential copied, app packaged, or installation activated in C885.

Evidence index: `artifacts/maintenance/creative-backend-quantized-path-20261010/manifest.json`.
