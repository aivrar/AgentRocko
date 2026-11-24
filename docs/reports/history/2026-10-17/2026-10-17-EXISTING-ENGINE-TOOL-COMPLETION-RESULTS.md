# Existing local engine tool-call completion

Completed the nine remaining AR presets using the current discovery 72 object-input path. C1223's ten earlier successful profiles remain sealed and were not rerun. This gives 19 successful preset/model bindings across the two slices. It does not qualify every model or hardware configuration.

## What is finished

- The shared object-input implementation from C1223 covers the local OpenAI-compatible adapters. Models supply the tool name and a structured `payload`; AR serializes and validates the service request. No guessed JSON repair, Markdown stripping or permission relaxation was added.
- Restored Rotor, llamAmpere, BeeLlama, the expert-cache option and HyperQwen through the visible source UI's normal reviewed component installer. These remain optional. HyperQwen's 200 remote inputs were reused from verified local caches; no new model download was required.
- Completed a real endpoint and AR tool-runner case for each remaining preset, with exact nested input, one dispatch and the correct final answer. The case includes quotes, a newline, Unicode, an array and a boolean. It requires native `arguments.payload` equality, preserving boolean/integer distinctions.
- Every completed case used two returned task-provider calls and released its task lease. All native attempts, including failed startup attempts, finished with zero active/cleanup-required/process/activity counters and no tracked children.
- No product source change remains in this continuation. The attempted SGLang text-only option was unsupported by the installed runtime for the selected hybrid architecture and was completely withdrawn. All 41 C1223 source/test/config/asset fingerprints still match.

## Measured successful cases

Each row has a separately declared startup allowance and a bounded task allowance. Startup includes first-use native setup/JIT where applicable; the two call times are inference requests only. Runs were serial, on different model/cache states. These figures are not a controlled engine speed ranking.

| Preset | Model binding | Startup seconds | Task call seconds | Exact tool + final |
| --- | --- | ---: | --- | --- |
| local.ik-llama | Qwen/Qwen3-30B-A3B-GGUF | 210.72 | 2.16 / 0.58 | Pass |
| local.llamampere | bartowski/Qwen3.8-27B-GGUF | 274.21 | 4.68 / 1.09 | Pass |
| local.vllm-throughput | cyankiwi/Ornith-1.5-9B-AWQ-INT4 | 422.10 | 10.82 / 2.87 | Pass |
| local.llama-cpp-expert-cache | Qwen/Qwen3-30B-A3B-GGUF | 206.13 | 39.14 / 12.18 | Pass |
| local.llama-cpp-rotor | Qwen/Qwen3-8B-GGUF | 76.09 | 1.90 / 0.29 | Pass |
| local.beellama | Qwen/Qwen3-8B-GGUF | 10.02 | 2.61 / 0.83 | Pass |
| local.llama-cpp-stock | Qwen/Qwen2.5-3B-Instruct-GGUF | 28.02 | 60.84 / 37.60 | Pass |
| local.sglang-throughput | Qwen/Qwen3-30B-A3B-GPTQ-Int4 | 434.35 | 58.40 / 27.58 | Pass |
| local.hyperqwen | dbirks/Qwen3.8-27B-W4A16-AutoRound | 836.29 | 70.04 / 6.89 | Pass |

HyperQwen's normal installed-runtime and original-model verification took 454.93 seconds before native startup. Its table startup includes the managed private preparation and server initialization. These are separate from task-call inference.

## Corrections and retained failures

- The first IK run had an unknown fixture coordination failure before any task request. Native cleanup was verified, but the original Windows WSL-client exit observation timed out and its primary error was not retained. That historical custody gap is preserved rather than assigned a fabricated exit code. The final live Windows-client inventory is separate and clean. The corrected, independently checked driver and fresh IK identity passed with complete exit custody.
- The driver now guarantees owned stop/wait cleanup even if post-launch diagnostic persistence fails. The CPU fixture now derives GPU visibility and claims from its configuration, making no GPU query or reservation for a true CPU run. The queue checks the preceding terminal cleanup and does not kill a controller with an outer timeout. These are qualification-fixture corrections, not shipped product-source changes.
- The expert-cache profile uses its previously qualified 24 GiB RAM reservation. A newly assumed 32 GiB reservation had refused admission before launch; it was not a tool-call failure.
- The CPU case completes with its declared 240-second task budget. The earlier 100-second result remains a partial result in C1223, not a silently rewritten pass.
- Base vLLM passed using its existing image/video-zero text-only controls. Its earlier startup outcome remains retained.
- SGLang's hybrid 9B warmup did not qualify. The unsupported `language-model-only` prototype was reverted byte for byte. That hybrid binding remains unqualified by this work.
- The supported Qwen3 text-MoE cold attempt finished 486.18 seconds of loading too near its startup deadline to complete warmup. A same-budget cached attempt loaded in 36.07 seconds, then reached actual inference and failed a concrete precision assertion: BF16 activations against FP16 GPTQ MoE scales. The checkpoint itself declares FP16. The corrected cold FP16 attempt loaded in 486.97 seconds and reached its selected 600-second native warmup timeout during first-use JIT work, with zero task calls. The final cached follow-up uses the existing FP16 dtype and 900-second watchdog/warmup controls, with real readiness checks. The original code already couples those two native deadlines correctly; no patch was needed. Reusing a cache directory does not imply FP16 kernels reuse every BF16 specialization. The pass does not qualify a completely empty first-use kernel cache within 600 seconds. The working binding-specific recipe is preserved in its actual configuration, not promoted into a blanket rule for other models.
- HyperQwen resolves the normal installed runtime and the original retained Hugging Face snapshot, then uses the pinned managed private preparer. The legacy manually transformed directory is not treated as a valid managed prepared-cache proof. Original weights are preserved.

Complete failed logs, resource/admission refusals and helper corrections are retained beside the passing cases. Neither an HTTP listener nor a model-info response is counted as successful SGLang readiness.

## Self-audit and proof limits

`final-profile-self-audit.json` reconciles the exact native request envelope, dispatch, final answer, model/privacy identity, resource claims, leases and native/controller cleanup for all nine passing cases. `final-reconciliation.json` verifies all C1223 delivered-file hashes and retains each native log against its terminal receipt. `SELF-AUDIT.json` records acceptance and evidence hashes. The independent shadow reviews also reconcile all nine successful chains, the source rollback and HyperQwen preparation metadata. Selected bounded reviews are retained under `shadow-reviews/`; full review history remains in the dated shadow-auditor directory.

The withdrawn prototype's 47 Python / 95 UI / 17 API runs are not counted as delivered-source test results. No unchanged successful suite or prior passing engine case was rerun. The byte-exact source restoration preserves C1223's prior tests and historical-catalog proof; this continuation does not claim a fresh catalog-combination sweep.

The visible UI was an isolated source-development composition using actual installed dependencies and AR's own governed Playwright/Edge path. This does not qualify the installed/native application or a fresh machine. Native fixtures use the real AR turn runner, adapter, mediated executor, resource admission/pressure checks and process containment with one inert scoped read-only service. CPU/RAM/VRAM claims are recorded; the direct-native fixture reserves 48 containment process slots for engine/support instrumentation, rather than claiming to reproduce the entire fleet admission request. They prove tool-request I/O for these bindings, not autonomous coding, large-context accuracy, GPU saturation or concurrent swarm throughput. XeStrata and in-place managed catalog-target adoption are outside this finite preset matrix; no new engine was added.

## Resources and portability

No AR application/distro image build, hosted inference, CLI inference or credential use was needed. No new model was downloaded. The normal optional package installs are distinct from an application build. The models and optional runtime/preparation data stay on AR's separate Linux model volume and are absent from the base application payload.

Native model jobs and the visible source UI/browser were stopped through owned paths. The exact private Hugging Face bind was removed. The model volume was detached after idle/ownership checks; no foreign distro/process, global WSL shutdown, global cache drop, force-unmount or weakened pressure guard was used. Retained optional installations and useful model caches were not deleted as trash.

## References

- Plan: `2026-10-17-EXISTING-ENGINE-TOOL-COMPLETION-PLAN.md`.
- Current packet: `artifacts/maintenance/existing-engine-tool-completion-20261017/`.
- Prior sealed implementation and ten passes: `2026-10-17-MANAGED-ENGINES-AND-TYPED-TOOLS-RESULTS.md`, C1223.
- Primary current evidence: `SELF-AUDIT.json`, `final-profile-self-audit.json`, `final-reconciliation.json`, `final-owned-cleanup.json`, `hyperqwen-config-provenance.json`, `hyperqwen-preparation-proof.json`, `sglang-precision-correction.json`, native logs, per-profile configuration/result/tool-matrix records, UI command/journal records and `evidence-manifest.json`.

The focused remaining setup/tool-input qualification is complete for the nineteen tested bindings. Broader engine/model/hardware and full-task capability claims remain bounded by the evidence above.
