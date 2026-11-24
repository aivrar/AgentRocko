**Current checkpoint: C976.** Bounded Strata retry finished; no Strata method passed tool/answer qualification. Hybrid WSL allocation checks and private native/telemetry guards are corrected and tested. See [measured results and remaining limits](2026-10-12-STRATA-METHODS-REPORT.md). No new preset, app build or activation. Earlier checkpoints below are historical.

**Current checkpoint: C975.** Portable memory/CPU optimization is complete in source. See [changes, checks and qualification limits](2026-10-12-PORTABLE-MEMORY-OPTIMIZATION-REPORT.md). Physical RAM, Windows commit and visible Linux cgroup limits are separate; CPU pools follow reservations; verification cache retention is bounded and expires. Existing saved budgets and OS settings remain unchanged. C974 engine options and earlier measurements remain below. No app build or activation.

**Current checkpoint: C974.** The eight passing candidate engines are now optional managed source choices, bringing the total to 16 presets. See [user options, instructions and exact qualification limits](2026-10-11-PASSING-LOCAL-INFERENCE-OPTIONS.md). All eight installation checks passed; NInfer, ExL3 and HyperQwen also passed managed serving/cleanup. No full app build or activation.

The C973/C956 account below is retained as historical evidence; its eight-preset and private-only counts are superseded by C974.

**Latest checkpoint: C973 (handoff); C972 (final trials).** The finite expanded trial is closed. See the [measured comparison and limitations](2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md). No full app build or activation.

# Local runtime options: current status

**Expanded candidate wave closed:** [C972 comparison](2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md) covers every shortlisted candidate with actual successes, failures or explicit exclusions. [Itemized results](artifacts/maintenance/local-inference-all-candidates-20261011/progress.json). C956 below remains the earlier managed-option slice; private candidate passes are separate.


Historical follow-on evidence: C957-C963; current per-candidate outcomes are in the live progress file above.

Earlier completed source/live checkpoint: **C956**. This is the current index for the October 10-11 local-runtime operation; earlier implementation checkpoints remain historical. The bounded source option slice is complete. Installed-app delivery and the explicit qualification gaps below are separate.

## What users can do in source

AR offers eight selectable presets: stock CPU, stock CUDA, Buun, Rotor, Prism/Bonsai, legacy shared-Python vLLM, independent vLLM and SGLang. The native archives and independent Python environments have reviewed optional installation, exact package identities, resource admission and owned cleanup. Independent Python packages do not replace the creative-stack environment.

Manual Models controls and Rocko's chat tools use the same discovery, review, setup, status, model-load and release services. Model acquisition stays in Model Hub. Long component installation runs in a bounded background job and can be queried or cancelled. It does **not** automatically send chat a completion message. The real SGLang installation needed operator continuation after approval/network/interruption failures, so one-prompt unattended installation is not proven.

Load controls expose immutable model binding, context, concurrency, GPUs and memory reservations. SGLang/vLLM context is per request; llama.cpp divides its total context across slots. Configured capacity is not proof of occupied context. Existing pressure handling can lower effective concurrency or refuse admission, without increasing the user's configured ceiling.

## Engine and model evidence

| Option | Working evidence | Limits |
| --- | --- | --- |
| Stock CPU / CUDA llama.cpp | Earlier qualified baseline load/tool/cleanup; stock CUDA Qwen concurrency | The newer private stock comparison did not justify replacing the baseline. Current archive/hardware qualification is not universal. |
| Buun fixed TurboQuant 4 | Normal public fleet path: Qwen 27B, four concurrent configured 32K slots, **two GPUs**, all strict tool/source-answer checks pass; clean shutdown | Public calls occupied about 6.2K each. A separate private trace occupied about 26.7K each with positive model/KV allocations on both GPUs. Keep these proofs distinct. |
| Buun other TQ / TCQ / VBR | Optional typed controls checked against the exact installed binary; earlier single-GPU fixed/VBR comparisons retained | Only fixed turbo4 K/V, exact qualified lock, exactly two GPUs and layer split have the new multi-GPU gate. VBR/TCQ and other split modes are not covered. |
| Rotor | Official Qwen3 8B Q4_K_M, q8 KV, default reasoning: two configured 16K slots, about 6063 occupied tokens each, both strict protocols pass | Planar4 two 32K slots fit at 11,906 MiB but both first calls failed; no deep fixture was delivered. Six 32K Planar4 slots exceeded the 12 GiB guard. Retain these as experimental failures, not working agent profiles. |
| Prism | Optional native installation proven in visible UI; same Qwen3 8B/q8/default-reasoning profile passes two configured 16K slots and both strict protocols | Bonsai2 ternary repeated output, including a one-slot test. Standard-model success does not qualify that model/kernel profile. |
| Independent vLLM 0.31 | Normal owned Python installation and managed Ornith two-slot/32K short tool/source protocol pass; plugins disabled; clean cleanup | No full-window or other-GPU claim. Earlier DFlash and UI results retain their exact separate scope. Legacy shared-Python delivery is not automatically replaced. |
| SGLang 0.5.21 | Normal owned installation; Ornith two-slot/32K protocol pass at 6,209 prompt tokens per final call. Visible UI also passed one 26,371-token direct request in 27.97 s | Managed request readback is 32,762, six tokens below configured 32,768. One deep UI request does not prove both full windows or autonomous coding. Cold kernel compilation remains expensive. |

Thinking-disabled Rotor/Prism controls loaded but repeated the file read. One follow-up with default reasoning passed, without changing the 2,048-token output cap. These are useful working profiles, not a controlled proof that every earlier failure had one cause.

## Resource and speed findings

- SGLang managed profile: verification 544.84 s, startup 319.37 s, concurrent protocols 49.96 s, sampled whole-GPU peak 15,903 MiB. The separate cold visible UI load took 1,060.99 s from click to saved readiness. Different filesystem/kernel caches make these different conditions, not a regression benchmark.
- Rotor/Prism standard protocols: 38.86 s / 23.59 s concurrent phase; peaks 7,324 / 7,242 MiB. Rotor Planar4 final attempt: startup 98.39 s, failed protocol phase 87.65 s, peak 11,906 MiB. More compressed cache did not establish a usable quality improvement here.
- Rotor's pinned planar/iso K path retains full-precision prefill keys beside compressed keys. The new load preview warns about this peak; bit width alone is not a memory estimate. Logical and allocated KV diagnostics overlap and must not be added as physical use.
- Explicit UI model loads now allow 30 min in server and client; review stays 15 min and other effects retain their limits. The live cold test used old imports and recovered its still-owned worker through status after the 15 min UI wait. The scoped fix passed 40 Python and 93 UI tests; it was not followed by another unchanged cold cold load. Equal browser/native ceilings are separate clocks, so uncertain outcomes still require status, not duplicate loading.
- 18 GiB SGLang and 14 GiB native RAM reservations included the unchanged helper's extra 6 GiB cushion. These are operator-sized test profiles, not an automatic optimizer. Product resource guards and Windows-counter freshness were not weakened.
- Integrity reads use bounded request-local page-rounded cache advice. Retirement is an OS hint, not measured RAM reclamation. No global cache drop, unrelated termination, automatic model deletion or stop-time shared-cache eviction was introduced.

## Visible UI and chat acceptance

All eight presets are discoverable. Prism and SGLang installation, exact controls and installed states were exercised in isolated source state. Official Qwen3 8B was searched, reviewed and downloaded through visible Model Hub. No hidden model download was substituted.

The SGLang load was completed and the direct Playground request returned the frozen correct answer 15 from 26,371 prompt tokens. Its stored invocation matches the DOM receipt. The screenshot at the form bottom alone does not show that answer; the exact stored result and saved DOM do.

A plain-language **gpt-6.1-sol** chat found the idle loaded SGLang route, requested its exact release approval, stopped it and verified cleanup. It also corrected its own older single-GPU Buun description using current controls. No IDs, tool names or command sequence were supplied in the retry. The first attempt expired because the operator missed approval while reading audit mail; the fresh retry took 188.96 s, 15 tools and one approval. Existing conversation context and operator assistance are recorded.

The source app and both visible browser controllers exited normally. The app/model listeners closed; the route is stopped; no active or cleanup-required resource lease remained ; 3090 returned to 6 MiB. The 3060 desktop was left alone. The final independent Rotor trial also released every tracked child/lease and returned the GPU to 6 MiB. WSL was not globally shut down.

## What remains unqualified or separate

1. **Installed app:** no whole distro/rootfs build or activation occurred. Deliver the related source, catalogs, package definitions and lifecycle changes together through a separately authorized update. Frozen installed binaries do not gain these features from source tests.
2. **Experimental profiles:** Rotor Planar4 and Prism Bonsai2 failed on the recorded model/build. OtherTQ/TCQ/VBR multi-GPU combinations, all cache codecs, other model architectures and other GPUs need their own checks. They are not silently called qualified.
3. **Autonomy:** setup is available through chat with exact approvals and background status, but automatic installation completion delivery and one-prompt unattended cold setup remain unproven. General local-lead quality and arbitrary autonomous coding are separate from these engine protocols.
4. **Optimal sizing:** no learned universal selector or all-slots-full-window guarantee. User-selected ceilings and pressure-aware effective concurrency work; measured tuning for other machines remains future evidence, not another mandatory repetition of these fixtures.

## Reference files

- [C956 source/live evidence and exact source list](artifacts/maintenance/local-runtime-options-20261010/checkpoint-C956/README.md)
- [C956 immutable manifest](artifacts/maintenance/local-runtime-options-20261010/checkpoint-C956/manifest.json)
- [Implementation history](2026-10-10-LOCAL-RUNTIME-OPTIONS-IMPLEMENTATION.md)
- [Prior public two-GPU Buun and Model Hub proof](artifacts/maintenance/local-runtime-options-20261010/checkpoint-C955/README.md)
- [Terminal manual/chat acceptance](artifacts/maintenance/local-runtime-options-20261010/ui10-terminal-acceptance.json)
- [Self-review](artifacts/maintenance/local-runtime-options-20261010/C956-self-review.md)
- [Earlier measured profiles, historical through C948](2026-10-10-LOCAL-INFERENCE-QUALIFIED-PROFILES.md)

The current-status file supersedes old deferred/private-only Rotor, Prism, SGLang and independent-vLLM selection notes. Historical evidence and failures remain unchanged.
