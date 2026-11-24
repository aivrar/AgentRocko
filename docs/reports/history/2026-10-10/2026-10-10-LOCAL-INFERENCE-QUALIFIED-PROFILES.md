> Historical through C948. For the completed C949-C956 optional-runtime integration and newer profile results, use [the current status](2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md). Rotor, Prism, SGLang and independent vLLM are now source options; old deferred/private-only dispositions below are superseded.

# Local inference: current choices and qualification boundaries

This is the short selection guide for the C891 operation, through C948. The detailed history is in [execution progress](2026-10-10-LOCAL-INFERENCE-PROGRESS.md); the remaining work is in its current work-item snapshot. These are observed configurations on the RTX3090 24 GiB + RTX3060 12 GiB / 64 GiB host, not automatic defaults for other machines. No model is left loaded by these tests.

## What to use or investigate next

| Need | Current choice | Evidence and limit |
| --- | --- | --- |
| Established GGUF baseline on the 3090 | Installed stock llama.cpp, Qwen3.8-27B Q4_K_M, two 16K slots | Two protocol/source tasks completed in 14.97 s. Actual occupied context was about 6.3K per request, not 16K. This run accepted the existing download identity; later four-slot runs freshly verified the same complete weights. |
| Four concurrent GGUF slots with somewhat lower GPU use | Installed Buun turbo4, same Qwen, four 16K slots | Four protocol/source tasks in 31.00 s, sampled whole-GPU peak18,612 MiB. Stock b11429 q8 used19,448 MiB and30.31 s. Buun saved836 MiB here; it did not demonstrate a throughput win. |
| New stock llama candidate | Private b11429, same Qwen | Two-slot and four-slot checks pass. These tasks do not establish a reason to replace the installed stock binary yet. The private candidate is not an installed update. |
| Faster small native worker candidate | Ornith1.5 9B AWQ + matching DFlash draft under isolated vLLM | Two-slot protocol phase10.44 s versus29.77 s for target alone. V2 runner and pinning also changed: the2.85x ratio is not a controlled draft-only speedup. One actual worker produced edits passing13 frozen tests; independent review was unavailable and a large-integer money-formatting edge case remains. |
| Normal UI use of that DFlash pair | Typed vLLM options, one32K slot | Model Library acquisition, Load & Place, two exact Playground tool-protocol calls and Release have source-UI evidence. The second answer correctly used the supplied tool result. Operator protocol test, not autonomous tool execution. Durable installed delivery is still open. |
| Smaller footprint27B experiment | Exact Bonsai PTQ1_0+MTP file and private compatible kernel | Four32K protocol slots passed at about26.4K occupied context and11.37 GiB sampled GPU use. MTP on/off was approximately tied on the shorter task. This is a promising density result, not a general coding qualification. |
| A worker on the3060 while retaining desktop use | Bonsai experiment only | The32K profile fit with whole-device peak10,229 MiB, but the actual worker exhausted its output allowance before editing. Do not recommend it as a reliable coder on the strength of fitting in memory. |

The two-slot Qwen run completed about0.134 fixtures/s; the four-slot runs completed about0.129–0.132 fixtures/s. More slots increased simultaneous capacity without increasing throughput in this small fixture. Prefer the simpler two-slot baseline when extra simultaneous slots are not needed. This is an operator recommendation from sparse measurements, not a statistically qualified online concurrency policy.

## Exact identities and source records

- Qwen: `bartowski/Qwen3.8-27B-GGUF`, revision `f0eec4a4bb4975114a030d048952d83c0a53c034`, `Qwen3.8-27B-Q4_K_M.gguf`,17,772,537,440 bytes, SHA256 `e103abf9d914d1d7b2f2592f055f2759a71195c350a01c135f71aaae86bca52b`. [Measured profiles](artifacts/maintenance/local-inference-profile-baseline-20261010/profile-summary.json).
- Ornith target: `cyankiwi/Ornith-1.5-9B-AWQ-INT4`, revision `cacab98cede368fca72a795946ec26545c58bb6d`. Draft: `ornith-ai/Ornith-1.5-9B-DFlash`, revision `21be3446a606afa67e20c33e68ca37396499248f`. [Comparison](artifacts/maintenance/local-inference-ornith-qualification-20261010/comparison.json), [worker boundary](artifacts/maintenance/local-inference-ornith-dflash-worker-20261010/README.md), [normal UI evidence](artifacts/maintenance/local-inference-dflash-ui-qualified-20261010/manifest.json).
- Bonsai: `sudoingx/Ternary-Bonsai-2-27B-PTQ1_0-MTP-GGUF`, revision `f04a3bd22b7b482675663e99efaba6719347b419`,7,012,820,512 bytes. Private compatible engine source285542d, CUDA12.4 sm86/sm89. [3090 worker caveat](artifacts/maintenance/local-inference-bonsai-worker-20261010/README.md), [3060 result](artifacts/maintenance/local-inference-bonsai-3060-worker-20261010/README.md). Exact archive/model digests and commands remain in the sealed candidate packet and C899 evidence referenced by the progress report.

GPU measurements are sampled whole-device totals, not exclusive reservations or universal memory requirements. Context figures distinguish configured from actually occupied. Warm filesystem-cache load times must not be compared with cold verification as engine speed claims. vLLM keeps `VLLM_PLUGINS=""`; creative Omni patches must not enter inference qualification.

## Finite candidate decisions for this operation

| Candidate | Disposition | Reopen only for |
| --- | --- | --- |
| Stock + Buun | Retain the core comparison | A distinct measured context, quality, memory or throughput improvement; do not replace binaries simply because a newer build exists. |
| Bonsai-compatible Prism/sudoingX kernel | Keep private experimental staging | Reliable worker behavior and a supported typed/durable component path. The current private command wrapper is not product integration. |
| Rotor | Defer another runtime build | A supported format/cache feature absent from stock/Buun with an identified workload. Generic README claims do not establish that benefit. |
| SGLang | Private protocol qualification complete; no promotion | Isolated Python3.12/206-pin wheel closure passed Ornith2x32K short tool/source checks.121.595s includes first-use work; no speed advantage established. BF16 kernel reuse independently passed with SGLang compilation forbidden. Shared Python3.14 is unchanged. |
| Strata | Defer large-model acquisition on this host | A memory/disk plan that preserves desktop/WSL headroom and a concrete role needing it. The inspected setup's large host-memory and weight requirements make it a poor next experiment alongside this operation. |
| ExLlamaV3 / ik_llama.cpp | Defer extra integration | A demonstrated core-engine bottleneck their distinct format/offload behavior addresses. |
| DeepGEMM-Ascend | Out of scope for the available NVIDIA hardware | Actual compatible Ascend hardware and serving stack. It is not a CUDA optimization for the3090. |
| LittleBit / paper2506.13771 | Research reference | Available redistributable model/runtime, compatible kernels and verified quality; the paper alone supplies no deployable AR endpoint. |

These are finite dispositions, not claims that the projects are ineffective. Research sources and snapshots are indexed in the [original work plan](2026-10-10-LOCAL-INFERENCE-RESOURCE-ADAPTIVE-WORK-PLAN.md) and its upstream evidence. No additional model download is justified by these decisions today.

## Latest resource and worker qualification

C923-C932 add configured-ceiling pressure reduction/recovery, consistent effective capacity through primary/harness/vision/UI and route selection, and cancellable bounded startup admission. HTTP request expiry applies before child spawn; the owned engine then retains its startup deadline while explicit Stop remains effective. These are source-qualified controls, not a learned performance tuner or permission to increase configured slots.

C931's one32K Qwen worker made two correct edits. It spent two working rounds on rejected CRLF searches and reached the answer-only eighth turn without running tests. Separate operator13 tests and a Grok saved-code review passed. This is useful worker evidence with a concrete completion limit; it is not an autonomous-task pass. First hash201.28s, plan203.03s, load257.46s and worker144.06s were measured separately. All owned model/reviewer processes and leases were released.

Learned profile selection is deliberately deferred until real cold/warm pairs at multiple supported concurrencies share exact model/runtime/hardware/task/prompt/quality identities. The finite advice here remains useful without installing an empty evidence store. No universal best concurrency is inferred from heterogeneous protocol and coding tasks.

The [durable delivery review](2026-10-10-LOCAL-INFERENCE-DELIVERY-REVIEW.md) identifies the remaining vLLM boundary. The required185 roots and26 wheel inputs already match the installed plan, but the immutable component selection omits inference.vllm and current constraints change the graph identity. No build or activation has begun. Four absent historical model packs are excluded from the prospective retained selection.

C934 source-qualifies native update/removal ownership: durable per-engine uses, exact spawn/cleanup exclusion, and existing maintenance staging survive controller restart. Unknown pre-binding children remain held. This adds no model-quality or installed-delivery claim.

C935 closes the narrow Qwen worker test-invocation gap on the same frozen invoice task: one write,13 model-run tests passing against exact final bytes,106.24s worker time and separate Grok approval. No general autonomy claim: the intentionally unavailable reviewer keeps the original probe workflow blocked. Full-file LF output means model line-ending preservation was not demonstrated.

C939 adds two concurrent Qwen read/claim-check workers and an independent Grok review in165.71s; both outputs correct, files unchanged, clean GPU/process/lease release. The isolated interactive process budget was too small for final delivery, so this is accepted worker/review evidence with failed notification qualification. Two short read-lock collisions caused extra model turns; that focused fix follows. No general local-orchestrator or automated profile-selector claim.

C942 demonstrates supported recovery of C939's pending completion after correcting the helper's chat process request to the product's one-slot count. Original broker/history and accepted work remain intact; one Grok call, clean release. Operator assistance is explicit. The test owner lacked orchestrators.read, so its honest final message reports accepted status without the detailed answers; final-summary usability and local lead planning remain unqualified.

## Remaining delivery and qualification boundaries

1. **Installed runtime delivery:** native vLLM works in the source-development setup, but the immutable selection omits inference.vllm. A reviewed candidate and normal startup/load/stop qualification remain. No build or activation is running.
2. **Deliver related source changes together:** fleet/update ownership, lease recovery and capacity consumers must share the qualified implementation. Private stock/Bonsai archives remain private candidates.
3. **Keep optional claims bounded:** learned optimal profile selection, general local lead/reviewer ability, other hardware and broad reliability are not proven. These need distinct evidence when their actual use is prioritized, not repetitions of completed fixtures.
4. **Current assessment:** see [the L01-L12 source/live/delivery assessment](2026-10-10-LOCAL-INFERENCE-OPERATION-ASSESSMENT.md). The user decision on a separate candidate build is pending; the full installed operation is not complete.

## C947 runtime update

See [SGLang evidence](artifacts/maintenance/local-inference-sglang-wheel-preflight-20261010/README.md) for the passing short protocol, first-use compilation cost and cache-persistence check. It remains private experimental. Current Buun d2407c33 completed its build/linkage checks and two-slot Bonsai protocol:34.124s concurrent work,6756MiB sampled GPU, clear cleanup. This is compatibility evidence without a demonstrated speed win; the private CUDA launcher and build0/commit-unknown caveat remain. Installed stock/Buun selections remain unchanged.

## C948 current Buun boundary

[Qualification summary](artifacts/maintenance/local-inference-buun-refresh-20261010/qualification-summary.json) and [evidence](artifacts/maintenance/local-inference-buun-refresh-20261010/README.md) retain the failed pre-load admission and successful follow-up separately. Both answers pass; final occupancy6597 tokens per configured16K slot. The follow-up needed no admission retry, so it does not prove that branch or resolve intermittent Windows counter delays. Keep the current installed engines; no additional fork/default promotion follows from this small result.
