# Optional creative backend readiness: C881

2026-10-09 local / 2026-10-10 UTC. **Moshi live two-way voice is deferred by the user's explicit decision.** Its native operation remains unavailable; this is a scope disposition, not a pass. Six other optional engine/mode cases remain active.

## What changed

Quantized Qwen 7B selections could look ready despite missing native backend packages. Both the public Analyze/worker-start path and direct manager start now check optional distribution metadata before starting a process, reading cold-load inventories or claiming resources. Missing packages produce specific blockers; GPTQ also checks its native minimum versions and malformed version metadata. Base models keep their existing behavior. Passing this prerequisite does not certify kernels, model compatibility, memory use or weighted inference.

39 focused tests pass on final bytes. Three before-fix integration cases demonstrate the false-ready behavior and verify the corrected refusal has no process, pending-worker, configuration or lease effect. Ruff passes; unchanged historical line endings are preserved. There are no API-schema, catalog-definition, permission or resource-budget changes and no UI changes to qualify.

## Concrete remaining paths

| Item | Current finding | Required next step |
| --- | --- | --- |
| Qwen Omni 7B | Official GPTQ weights exist, but the backend is absent. Current GPTQModel 7.5.0 declares protobuf >=7.34.0; AR audio pins 6.33.6 and installed CUDA DSL libraries require <7. The inspected older 5.7.0 instead pins NumPy 2.2.6 versus AR's 2.4.6/CPython3.14 stack. | Qualify a compatible shared dependency closure or a demonstrated existing NF4 load path before downloading/installing alternate weights through AR UI. A blind pip upgrade would violate existing package requirements. |
| Qwen3 Omni chat/caption (2) | No qualified lower-memory backend/checkpoint path was established. The current native 60000 MiB check counts the full admitted placement budget, including CPU offload. | Qualify a bounded full-model load and content/backend pair; do not merely lower the estimate or infer impossibility from 36 GiB VRAM. |
| Nemotron Omni | Native BF16/FP8/NVFP4 paths have different budgets, plus external vision-code/dependency requirements. Current BF16 content/backend closure remains unqualified. The placement check can also include CPU offload. | Complete native dependency and checkpoint closure and verify the selected quantization actually supports the two Ampere GPUs before acquiring more large content. |
| ACE Lyric2Vocal / Text2Samples (2) | Prior bounded official inventory found no compatible mode-specific adapter. | Identify a real compatible release. Ordinary music generation is not evidence these distinct modes work. |

The source supports aggregate CPU/GPU placement checks; earlier shorthand calling these fixed VRAM-only gates was too strong. The host cold-load guard still applies separately. No physical-memory claim or admission margin was weakened here.

The current isolated state has no published Qwen7B/Qwen3/Nemotron model view, so this pass did not pretend an already-installed full checkpoint could be tested. Existing model/media/project state was read only. The backend work is not finished by downloading weights alone. Metadata checks identify a concrete compatibility task; they do not establish that no compatible release or engineering solution exists.

## Sources and exact evidence

- [Official Qwen 7B GPTQ checkpoint](https://huggingface.co/Qwen/Qwen2.5-Omni-7B-GPTQ-Int4).
- [GPTQModel 7.5.0 release metadata](https://pypi.org/pypi/gptqmodel/7.5.0/json) and [5.7.0 metadata](https://pypi.org/pypi/gptqmodel/5.7.0/json), captured in candidate-metadata.json. Installed requirements are in installed-metadata.json. Neither package was installed.
- [Transformers 5.15.1 GPTQ prerequisites](https://github.com/huggingface/transformers/blob/v5.15.1/src/transformers/quantizers/quantizer_gptq.py) and [AWQ backend](https://github.com/huggingface/transformers/blob/v5.15.1/src/transformers/quantizers/quantizer_awq.py).
- Current itemized authority: 2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md. Exact 39-mode census is engine-mode-dispositions.json in this packet: 31 historical selected checks, one strict-spelling speech caveat, six active optional gates and one user-deferred mode. operation_complete remains false.
- New source/test paths: src/agent_rocko/omni_engine_catalog.py, src/agent_rocko/omni_application_services.py, src/agent_rocko/omni_private_worker.py, tests/foundation/test_omni_quantized_prerequisites.py.
- Full shadow report 001834 accepted the previous C877-C879 source fixes. Letter and complete linked report were read; exact archived identities are in auditor/read-archive.json.

No model calls, downloads, installed-app build/activation, dependency mutation or live UI pass in this receipt. Existing source app/browser remained stopped; named WSL distro was used for read-only metadata. A WSL DNS failure was observed during the first metadata network probe; Windows-side public metadata lookup worked. No unrelated distro was started/stopped. No existing media, projects or prior sealed evidence were edited.

Evidence: artifacts/maintenance/creative-native-backend-compatibility-20261009/manifest.json. Tests, byte-preserving diffs, source fingerprints, dependency metadata and self-review are included. Preserve the MiniCPM Rocko/Rocco exact-word failure, independent listening/other-platform/delivery limits and the old unknown ASR; none was relabelled as passed.

