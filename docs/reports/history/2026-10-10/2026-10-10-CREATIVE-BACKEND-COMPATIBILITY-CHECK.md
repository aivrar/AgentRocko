# Optional Qwen backend compatibility check: C882

**A dependency-compatible candidate was found, but no new runnable backend was qualified.** GPTQModel 4.2.5's actual source requirements, paired with Optimum 2.3.0 and a bounded selection of missing helpers, have no declared version conflict with AR's currently installed stack. Two isolated CPU-only import attempts did not finish within their deadlines. No package was installed into AR, no shared dependency changed, and no separate production Python environment was introduced.

## What was checked

- Read current AR distribution metadata without importing frameworks: Python 3.14.7, Torch 2.13.0, Transformers 5.15.1, NumPy 2.4.6, protobuf 6.33.6, bitsandbytes 0.50.2 and Accelerate 1.14.0.
- Scanned public PyPI metadata for 44 non-yanked stable GPTQModel releases at or above Transformers' minimum 1.4.3. Older metadata frequently lists only optional extras: an empty conflict list there is **incomplete metadata, not compatibility**.
- Inspected the exact published GPTQModel 4.2.5 source archive, verified against PyPI SHA-256 `0fd26e68d71b9930142384d881637a06feb6e2f1e7601a21bbdd1b86b0559396`. Its source requirements accept AR's NumPy and protobuf; its model definitions explicitly include Qwen2.5 Omni. Its setup reads requirements conditionally, explaining why the PyPI requirement list alone was insufficient.
- Evaluated 33 applicable requirement edges in one candidate selection, preserving already-installed versions. Selected missing helpers include device-smi 0.4.1, tokenicer 0.0.14, logbar 0.0.4 and Optimum 2.3.0. The first greedy selection picked an incompatible pytest 9; the corrected selection uses 8.4.2 to satisfy random-word's declared dependency. Nothing in that selection was installed. This is not an exhaustive dependency solver or binary/kernel qualification.
- Source inspection alone did not prove a missing Transformers symbol: `no_init_weights` is mentioned but not locally defined in modeling_utils, so absence of a local AST definition was deliberately not reported as an import defect.

## Actual import checks and limits

Six hash-verified helper archives (4,934,519 bytes total: three wheels and three source archives) were unpacked only under this investigation's test folder. GPTQModel source was inspected/staged as data; no setup script, pip install, native build or application build ran. Test paths were used only by an independent disposable probe, never by an AR app or worker. No model weights or credentials were read or downloaded.

Both child processes had CUDA/HIP visibility disabled, two-CPU affinity, two numerical-library threads, lower scheduling priority, offline Hugging Face settings and disposable home/cache folders. The first import check timed out at 90 seconds without progress output. A single diagnostic retry copied the exact inputs into Linux temporary storage and added progress markers. It imported Torch, then timed out during the GPTQModel import at 150 seconds. Total retry elapsed was 155.643 seconds including setup/cleanup. The captured stdout identifies the import stage, not its inner cause. This is **not** evidence of a proved incompatibility, successful import, kernel operation or full Qwen loading.

Both timed-out children were terminated and waited for by the probe; temporary Linux folders were removed. A subsequent Python-process inventory contained no Python process. Source app, browser and models were not launched. Package source and small helper artifacts remain as recorded evidence, not installed runtime bloat. No GPU-memory or hardware-speed claim follows from these CPU-only probes.

## Practical conclusion

| Path | Result | What remains |
| --- | --- | --- |
| GPTQModel 7.5.0 / other inspected recent releases | Incompatible protobuf requirement with AR's audio/CUDA-DSL packages | Do not blindly install or override requirements. |
| GPTQModel 5.0-5.7 releases inspected | NumPy 2.2.6 pin conflicts with installed 2.4.6 | Do not downgrade the shared stack for this optional mode. |
| GPTQModel 4.2.5 + Optimum 2.3.0 candidate | Declared dependency fit; native import unresolved | Capture the blocked import stack before any further timed run; then qualify an actual supported kernel/backend and checkpoint. Stock setup can build CUDA extensions, so the metadata result is not a no-build installation promise. |
| Existing bitsandbytes NF4 | Already installed; declared requirements accept existing Torch/NumPy; AR already has a Qwen7B dynamic-NF4 branch | Full Qwen7B content/cold-memory/load path remains unqualified. Tiny earlier checks and installed package presence do not clear it. GPTQ weights are not interchangeable with this path. |

An additional separate runtime has **not** been shown necessary. There is no reason from this check alone to change AR's one-direct-Python architecture. The six active optional engine/mode gates stay open, Moshi stays user-deferred, and operation_complete remains false. Existing media, prior evidence, permissions and resource admission are untouched.

## References and handoff

- [GPTQModel 4.2.5 source requirements](https://github.com/ModelCloud/GPTQModel/blob/v4.2.5/requirements.txt) and [published package metadata](https://pypi.org/pypi/gptqmodel/4.2.5/json). The exact PyPI source, not only the Git tag or metadata, was checked.
- [Optimum 2.3.0 metadata](https://pypi.org/pypi/optimum/2.3.0/json).
- [Transformers 5.15.1 GPTQ validator](https://github.com/huggingface/transformers/blob/v5.15.1/src/transformers/quantizers/quantizer_gptq.py).
- Evidence: `artifacts/maintenance/creative-backend-candidate-search-20261010/manifest.json`, with release scan, actual installed metadata, source/archive identities, candidate closure and both native import outcomes.
- The complete shadow C881 audit and letter 004524 were read and archived byte-for-byte. It accepted C881's narrow prerequisite checks and requested no additional production change.

Self-review: no compatibility pass is inferred from missing metadata; no timer expiry is labelled a package bug; no third blind import retry; no test-suite rerun because application code did not change. Initial helper mistakes (starting comparison before the metadata process ended, PowerShell inline quoting, assuming all helpers supplied wheels, and missing progress markers) were corrected in the diagnostic work and did not mutate AR. The final staging print says archives rather than incorrectly calling all six inputs wheels; it was not used to claim a new runtime test.
