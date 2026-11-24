# Local inference operation: source, live evidence and delivery

Checkpoint through **C948, 2026-10-10**. This is the current decision summary; the chronological receipts and sealed evidence remain unchanged. The operation is **not an installed-release completion**. The user has authorized inference-engine/library updates and builds, checking compatible prebuilt packages first. The AR app distro build and activation remain unauthorized. The authorized bounded engine/library comparison is now complete; delivery and broader qualification remain explicit deferrals.

Start with this file, then [the measured profiles](2026-10-10-LOCAL-INFERENCE-QUALIFIED-PROFILES.md), [delivery review](2026-10-10-LOCAL-INFERENCE-DELIVERY-REVIEW.md) and [progress ledger](2026-10-10-LOCAL-INFERENCE-PROGRESS.md). The original scope is [L01–L12](2026-10-10-LOCAL-INFERENCE-RESOURCE-ADAPTIVE-WORK-PLAN.md). Do not infer qualification from an engine being present on disk.

## What is usable and what was demonstrated

| Area | Result | Boundary |
| --- | --- | --- |
| Qwen 27B coding worker | One real edit and one real test invocation; all 13 frozen tests pass on the exact final file. Separate Grok review approves it. | Small bounded task, operator-selected settings; private stock b11429. Not a general autonomous-programming score. |
| Concurrent local workers | Two Qwen workers independently read a copy, calculate the correct answers and reject two false claims. Grok reads the source and approves. Workflow accepted in 165.71 seconds after Run. | Two 16K slots, actual requests substantially smaller than 16K, one 3090 and four CPU threads. No scaling distribution or local-lead claim. |
| Completion recovery | Existing pending-request replacement delivered the saved accepted status using the original broker and history. No worker or reviewer rerun. | Operator corrected an oversized test request. Test owner lacked workflow-read capability, so its final answer contains status, not the detailed results. |
| GGUF density | Stock and Buun both pass the bounded four-slot protocol/source fixture. Buun saves about 836 MiB compared with stock q8 in that run. | Approximately equal task throughput; more slots did not establish a speedup. |
| Small vLLM worker | Ornith 9B AWQ with its matching DFlash draft completes a useful small worker fixture; typed UI load/tool/stop paths have source evidence. | One formatting edge case and limited broader role evidence. DFlash comparison also changed runner/pinning, so its ratio is not a controlled draft-only gain. |
| Low-footprint 27B | Exact Bonsai PTQ1_0 plus compatible private kernel fits four 32K protocol slots at about 26.4K occupied context and 11.37 GiB sampled GPU memory. | Assisted 3090 coding result; 3060 task exhausted output before editing. Experimental, not the default coding worker. |

The Qwen parallel workflow's two brief current-file lock failures cost extra turns. C940 repairs acquisition contention with a bounded cancellable read wait. Its affected 60 tests pass on Windows and the same 60 pass on Linux. The live workflow predates that fix; no second model run is claimed for the repaired path.

## Resource behavior now in source

- Fresh admission checks cover Windows and WSL memory/CPU, selected GPU headroom, and existing reservations. Model residency and per-request capacity are separate.
- Early no-effect refusals avoid hashing a large file when a load already cannot fit. Actual admission checks still run; an early healthy sample is not reusable permission.
- A temporary pressure refusal can wait within a bounded startup budget. Stop, request expiry and exact attempt ownership are retained before dispatch. A late acquired resource token is cleaned up exactly.
- Measured physical pressure reduces future dispatch capacity below the configured ceiling; healthy observations restore slots slowly. Unknown sampling does not pretend to be measured pressure. Active context, model identity and precision do not change silently.
- Primary, harness, vision, UI and route selection use the effective capacity. Physical server slots and work that can start now remain different facts.
- Exact process/group identity controls release and recovery. Unknown children retain reservations. Native component uses prevent replacement/removal while in use; interrupted updates retain recoverable ownership.
- Parallel workspace reads can wait briefly for the same exclusive lease. Writes, tests and maintenance remain excluded. The protected read body is not retried.

These are source qualifications and bounded live observations. They are not hard operating-system memory caps or proof that AR can control unrelated host applications. The 3060 desktop allocation was preserved, and the recorded owned model/CLI jobs finish with no active processes or leases.

## Speed findings and choices

1. **Do not load every engine or model.** Keep stock and Buun as the GGUF core, with native vLLM for its distinct serving/model path. Keep experimental ternary support visibly separate.
2. **Choose useful concurrency.** The two-slot and four-slot synthetic Qwen trials completed roughly the same total work per second. Four slots buy simultaneous capacity, not a demonstrated throughput improvement. A 32K coding slot and two 16K reading slots serve different needs.
3. **Keep cold preparation separate.** The latest 17.77 GB Qwen verification took 206.81 seconds and load/readiness took 233.22 seconds. The actual parallel worker/review workflow took 165.71 seconds. Warm-cache measurements cannot be advertised as cold-start speedups.
4. **Preserve content verification.** Same-process bounded POSIX proof reuse avoids redundant plan/load hashing when identity is unchanged. Windows does not receive a metadata-only shortcut. No persistent unverified proof cache was added.
5. **Avoid new machinery for marginal gains.** C941's two host-counter calls took 1.37 and 1.62 seconds. Type compilation was 264 ms in one instrumented call; fresh samples were 111–118 ms. Process/PowerShell overhead is material, but a persistent Windows helper needs its own lifecycle and failure handling. It is deferred; freshness is unchanged.
6. **Stop wasting model turns on setup.** C939's test requested four chat process slots against a two-slot interactive partition. The product default is one. C942 used the existing pending-request replacement to correct this. Future qualification setup must check phase resources and owner read capabilities before model loading.

No universal automatic profile optimizer is claimed. The current pressure controller and exact routing are integrated; a learned performance selector needs matched hardware/model/runtime/task evidence before it can responsibly recommend an optimum. The current small measured profile set is useful without that extra subsystem.

## L01–L12 disposition

| Item | Current state | Remaining work or explicit boundary |
| --- | --- | --- |
| L01 inventory | Complete | Installed, source and private candidate identities separated; no duplicate model acquisition. |
| L02 resource/lifecycle | Source qualified; selected live checks pass | Installed delivery remains separate. General hardware/creative coverage is not inferred from the local probes. |
| L03 stock/update lifecycle | Source qualified; current Buun private protocol passed | Built/linkage-checked d2407c33 supports the short Bonsai fixture. No speed win or installed replacement; private loader path needs delivery work. |
| L04 cache/context profiles | Finite comparison recorded | No exhaustive matrix or universal shared-versus-isolated ranking. Duplicate full Qwen weights are not a sensible two-instance 3090 default. |
| L05 Bonsai/MTP | Experiment completed; integration deferred | Useful density, insufficient reliable role evidence for default worker promotion. MTP did not show a useful gain on the short matched task. |
| L06 vLLM | Source/native UI qualified; delivery open | Immutable installed selection omits inference.vllm. A reviewed candidate build and normal startup qualification are required. |
| L07 DFlash/SGLang | DFlash source/UI evidence and private SGLang protocol complete | SGLang isolated206-pin closure and exact kernel reuse passed. No demonstrated SGLang advantage, full32K quality or managed integration. Keep experimental. |
| L08 other challengers | Finite dispositions complete | Strata needs a suitable RAM/disk plan; Ascend is the wrong hardware here; LittleBit is research; other forks need a distinct demonstrated gap. |
| L09 dynamic dispatch | Source qualified; learned optimizer deferred | Pressure reduction/recovery and effective route capacity are integrated. More hardware/throughput evidence is required for learned recommendations. |
| L10 agent/UI evidence | Bounded worker, parallel review and source UI evidence recorded | Operator assistance is retained. Detailed final-summary usability, local lead planning and general local reviewer ability are not qualified by this operation. |
| L11 cold/warm and portability | Costs measured; targeted correctness/efficiency fixes qualified | Fresh native-tree proof serialization and a persistent host observer remain deferred optimizations; installed startup is not qualified. |
| L12 final disposition | Bounded authorized comparison complete | Delivery, promotion and absent-hardware/stronger-role qualification explicitly deferred. No installed-release completion claim. |

## Remaining decisions and checks

**Immediate delivery choice:** the supported proposal adds `inference.vllm` to the nine currently retained component selections. It excludes the absent ACE-Step, Chatterbox, F5 and Parler packs. The selected 185 Python roots and 26 wheel inputs match the recorded installed plan, but changed constraints alter the graph identity. Old build proof cannot simply be reused.

C944 records the clarified boundary: engine/library builds and updates may proceed, prebuilt-first; a whole-app distro build is still excluded. This immutable vLLM delivery path is therefore separate from authorized engine experiments. No installed metadata or build proof may be rewritten to pretend delivery occurred.

If a candidate is authorized: refresh exact installed identities and source/request fingerprints, run supported candidate/base checks, qualify normal startup and one bounded existing-model vLLM load/tool/stop, then separately review activation. Native/guardian/base mismatches must be reported before substituting a larger build. No new model is needed for that check.

Future harness role tests should use a normal owner with the required read capabilities and a preflighted resource partition. They should be distinct tasks, with frozen expected results and a strict attempt limit. Do not reload Qwen just to repeat the already-correct C935/C939 tasks or hide the setup errors.

## Recent evidence and ongoing audit

- [C935 coding worker](artifacts/maintenance/local-inference-qwen-worker-completion-20261010/README.md)
- [C939 concurrent workers/review and original limits](artifacts/maintenance/local-inference-qwen-parallel-review-20261010/README.md)
- [C940 read contention fix](artifacts/maintenance/local-inference-workspace-read-contention-20261010/README.md)
- [C941 host observer timing](artifacts/maintenance/local-inference-host-observer-cost-20261010/README.md)
- [C942 pending completion recovery](artifacts/maintenance/local-inference-completion-recovery-20261010/README.md)

Shadow replies through20261010_192930 and their full linked reports were read and archived. Prepared postbuild proof/serial/original-state gaps are corrected in source; the auditor reviewed those corrections. The later successful cache canary is producer evidence, not yet independently replayed. C946 preserves source lifecycle qualifications; C947 seals the private SGLang outcome. C948 seals the completed private Buun build, linkage and short Bonsai result.

C947 records why wheel installation is not necessarily zero-compilation: the exact BF16 kernel took669.907s to prepare; fresh reuse passed in91.679s without SGLang recompilation. Model verification, startup, first-use work and task latency remain separate. No whole-app build or activation.

## C948 closing result and what remains

Current Buun built successfully; both Bonsai tool/source pairs pass at two16K slots,34.124s concurrent work and6756MiB sampled3090 use. Final occupancy6597 tokens. Model verification181.064s and load10.288s remain separate; one full weight hash was reused through normal same-process plan/load handling. Cleanup is complete. Earlier failures stay recorded, including late resource observation and missing private CUDA lookup. No app source changed in C947/C948.

Remaining work is concrete: (1) durable installed vLLM selection/source delivery needs a separately reviewed app build; (2) private candidates need supported portable packaging and normal installed acceptance before promotion; (3) absent hardware, general local orchestration/review and broader coding quality need distinct future workloads; (4) recurring Windows counter latency deserves measurement in normal use, without weakening freshness guards. The successful final run needed no deferral retry and is not a fix for that latency. No new download, fork or repeat benchmark is justified now.
