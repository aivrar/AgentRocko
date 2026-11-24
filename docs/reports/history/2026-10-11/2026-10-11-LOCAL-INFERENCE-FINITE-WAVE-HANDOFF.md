# Local inference candidate wave: final handoff

## Status and scope

The finite October11 candidate wave is complete: every shortlisted group has a measured trial or an explicit hardware, resource or research disposition. This does not mean every runtime passed, every context was filled, or all candidates were integrated into AR. C972 seals the final trials; C973 records this handoff and the C61 guard-review closure. No full AR build or activation occurred. Production source remains at C962; later changes are private experiment helpers, isolated dependencies and evidence.

## What is useful now

- Existing AR source offers eight managed presets: stock CPU/CUDA, Buun, Rotor, Prism, shared Python vLLM, isolated vLLM and SGLang. Their manual/chat/UI evidence is in C956 and the current-status document.
- New private llamAmpere v0.5.1/SJ-KVaRN4/4: four correct concurrent dense27B source/tool tasks at about26.2K actual input each;19,388MiB sampled peak. Strongest new deep dense-model result in this wave.
- BeeLlama Qwen3-8B: ordinary Q8 and compressed KVarN5/4 both pass four deep tasks. Compression saves3,660MiB, with slower final calls in this sample.
- ExL3: two correct dense27B baseline tasks,12,224MiB sampled peak. Stock MTP: two correct tasks and faster exact-copy workload with extra VRAM. These are workload-specific results.
- ik_llama: two correct source/tool tasks at5,801 input tokens each,274.54s startup,19,589MiB peak. Expert cache-on passes one task with only3,319MiB GPU use, but is slow under this machine's bounded CPU setting. Prompt lookup also has a clean finite pass.

## Limits retained

- DFlash: only1/2 exact source answers, despite faster copying. NInfer deep profile:3/4; its separate correct edit passed frozen tests only after operator repair of the test helper. Neither is a blanket autonomous-coding pass.
- Strata: ready, then host-memory floor stopped the first task. XeStrata: build/help/synthetic GPU smoke only; no complete-model or numerical proof. DeepGEMM-Ascend needs different hardware; LittleBit remains research/checkpoint work.
- FreeToken canonical5: no task call. The private staging correction passes the former dense-reader boundary, then CUDA host registration fails during expert-bank setup. No memory-floor breach; cleanup clean. No general model-quality or numerical-equivalence conclusion.
- KT canonical7: kernel, matching CUDA12.8 JIT toolchain and WSL driver PATH corrected. No readiness within900s after CPU/GPU expert setup. A NUMA-mask warning and a read-only process snapshot are preserved; the cause is not established. Cleanup clean. Do not relabel this as a wrong model answer or retry it unchanged.
- HyperQwen passed its conservative eager profile; upstream graph/FP8 throughput was not qualified. Other hardware, all cache codecs, full-window occupancy, local-lead autonomy and arbitrary coding remain separate claims.

## Setup mistakes, review and verification

Historical failures remain immutable. The corrected ik port failure, missing KT common_ops, missing CUDA compiler and the producer's missing WSL driver PATH are reported separately from task quality. A successful compiler import is not a numerical or model-task pass. Cold start is recorded, not another optimization project.

C60 found that future retries needed an explicit check tying current compiler configuration to the successful probe. The new unlaunched helper adds that check before native start.22 offline cases cover the actual matching tuple and21 refusals. C61 independently closes the source finding. The running canonical7 used the earlier helper; its actual recorded configuration matches the probe in C972's retrospective check. No model was repeated to test that guard.

C972 preserves97 hashed entries, verified once after sealing, strict task/oracle recomputation, actual token/timing/resource records, exact logs, private dependency provenance and source identity checks. Existing passing app suites and candidates were not repeated. A compiler-only probe and direct driver lookup are explicitly scoped setup evidence.

## Cleanup and remaining work

Final check: no matching private processes, both trial ports closed,3090 at13MiB/0% utilization;3060 desktop untouched. About45.5GB host headroom remained after the configured margin. All owned leases/activities/process counters closed. Models and reusable environments were retained; no global WSL shutdown or cache purge. UI/controllers had already been closed cleanly.

No mandatory trial remains in this finite wave. The next product slice is selective integration of worthwhile private profiles into AR's existing reviewed optional install/load/manual/chat path, starting with llamAmpere if selected. ExL3 and Bee offer different memory/model tradeoffs. Integration must preserve known-good presets and distinguish experimental settings; it needs its own targeted checks. A full app/distro delivery remains separately authorized. Do not automatically start another benchmark, add candidates, raise limits or retry the unresolved offload profiles.

## Read-first reference index

- [Measured comparison](2026-10-11-LOCAL-INFERENCE-CANDIDATE-COMPARISON.md)
- [Existing managed options and qualification boundaries](2026-10-11-LOCAL-RUNTIME-OPTIONS-CURRENT-STATUS.md)
- [Research and exact upstream sources](2026-10-11-LOCAL-INFERENCE-NEXT-METHODS-REVIEW.md)
- [Itemized outcomes](artifacts/maintenance/local-inference-all-candidates-20261011/progress.json)
- [C967 compressed context and real edit](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C967/README.md)
- [C968 HyperQwen/Bee](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C968/README.md)
- [C969 stock speculation](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C969/README.md)
- [C970 builds and outage continuation](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C970/README.md)
- [C971 expert cache and prompt lookup](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C971/README.md)
- [C972 final results/source list](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C972/README.md) and [exact97-file manifest](artifacts/maintenance/local-inference-all-candidates-20261011/checkpoint-C972/manifest.json)
- [Final resource check](artifacts/maintenance/local-inference-all-candidates-20261011/final-candidate-resource-check.json)
- [C61 independent guard closure](shadow_auditor/2026-10-11_kt_jit_guard_192755/KT_JIT_GUARD_AUDIT.md)
- [Work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)

Scripts in evidence are one-time execution records, not instructions to rerun. The ACTIVE-CONTINUATION history is historical after this handoff.
