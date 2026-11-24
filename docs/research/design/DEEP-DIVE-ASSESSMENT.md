# AgentRocko Suite Deep-Dive Assessment

Date: 2026-08-14  
Scope: TQ Server, Omni Studio, TTS Server, Video Maker Editor, supporting native runtime, reports, documentation, source, tests, runtime contracts, and cross-application integration.

## Executive assessment

The four-application architecture is substantially more developed than the reports alone suggest, but the suite-wide coordination layer is one generation behind the individual applications.

- **TQ Server** is the control plane and agent harness. It contains durable managed operations, leased turns, task ownership, evidence gates, independent review, bounded repair, memory/workspace graphs, provider routing, and a restartable coding kernel. This is genuinely rival-class harness architecture, not merely a chat interface with tools. See [`managed_operations.py`](E:/linux/template/app/apps/TQ_Server/agent/managed_operations.py) and [`workflow.py`](E:/linux/template/app/apps/TQ_Server/tq_coding/workflow.py).
- **Omni Studio** is the model and media execution laboratory: ComfyUI, multimodal workers, audio systems, model placement, and GPU-aware staging.
- **TTS Server** is a broad specialist speech service with isolated per-model workers.
- **Video Maker Editor** is the durable production and editorial layer. It should coordinate media jobs while allowing Omni and TTS to continue owning their respective engines.

That separation is correct. The applications should share weights, caches, discovery contracts, and resource coordination, but their Python and Torch environments should remain isolated. Their dependency stacks are deliberately incompatible, as documented in [`05-SHARED-DEPENDENCIES-AND-MERGE.md`](../../../05-SHARED-DEPENDENCIES-AND-MERGE.md).

## Multi-GPU findings

Omni Studio has several materially different multi-GPU mechanisms.

### ComfyUI component placement

Omni can route independent MODEL, CLIP, VAE, and audio-encoder objects to different GPUs. This is component routing, not tensor or layer sharding of one model. A documented live Krea run routed its 12.9 GB diffusion component to an RTX 3090 and its 5 GB text encoder to an RTX 3060.

### Staged ComfyUI execution

Omni's staged H3, LTX, and VAE nodes load a component, execute it, move intermediates to CPU, and unload the component before the next heavyweight stage. This can run workflows whose total weights exceed simultaneous VRAM, provided each heavyweight loader genuinely participates in the staged contract. See [`docs/comfy-api.md`](E:/linux/template/app/apps/Omni_Studio/docs/comfy-api.md) and [`server/comfy_placement.py`](E:/linux/template/app/apps/Omni_Studio/server/comfy_placement.py).

The placement planner separately accounts for resident components, the peak of unload-separated stages, CPU-offload budgets, host model-mapping limits, current cgroup pressure, and per-device VRAM.

### Standalone model sharding

Compatible standalone Hugging Face models support automatic or manual layer/expert placement using:

- Stable GPU UUID selection.
- Primary-first GPU pools.
- Physical-to-logical CUDA mappings.
- Per-GPU VRAM budgets and reserves.
- Explicit CPU-spill budgets.
- Hugging Face `device_map` and `max_memory` contracts.
- Current host/cgroup memory-pressure checks.
- Hard-stop validation before process creation.

The current standalone sharding allowlist includes Qwen2.5-Omni, AnyGPT, Qwen3-Omni, and Nemotron Nano Omni families. A Qwen 3B base checkpoint completed a bounded two-GPU load and inference. Qwen GPTQ automatic multi-GPU placement is deliberately blocked after an Accelerate meta-device dispatch failure. See [`server/omni_placement.py`](E:/linux/template/app/apps/Omni_Studio/server/omni_placement.py).

### TQ local model fleet

TQ independently supports genuine multi-GPU model execution:

- llama.cpp uses layer splitting and a tensor split calculated from current free VRAM unless the operator supplies an explicit split.
- vLLM uses tensor parallelism across the requested GPUs.
- Load safety includes model weights, projector weights, KV cache, runtime/workspace overhead, per-card safety floors, current host pressure, pending in-flight loads, architecture checks, WSL CUDA checks, and a final race recheck before spawning.
- Full GPU membership is retained in endpoint state and routing decisions.

See [`shared/fleet_controller.py`](E:/linux/template/app/apps/TQ_Server/shared/fleet_controller.py).

### Parallel independent work

Independent Omni workers can occupy separate GPUs concurrently. TTS Server can also spread independent model workers across different cards, and Video Maker Editor can run multiple bounded GPU jobs. However:

- A TTS worker sees exactly one physical GPU through `CUDA_VISIBLE_DEVICES` and cannot shard one model across multiple cards.
- One VME FFmpeg/NVENC render uses one GPU. Multiple independent renders or inference jobs can be distributed, but one render is not accelerated by combining cards.

## Main suite-wide GPU gap

There is no suite-wide GPU resource broker.

Each application detects and schedules resources locally. As a result, the individual engines understand more about GPU placement than the creator-facing coordination paths can express:

- TQ's typed `comfyui_instance` tool accepts one `device`, not Omni's `gpu_pool`.
- TQ's typed `comfyui_workflow` tool cannot carry an Omni placement policy or preserve it in saved workflow metadata.
- TQ's generic exact-contract creator request can technically reach richer routes, but it is not the ergonomic default agent path.
- VME's Omni adapter selects the smallest single GPU that safely fits and drops the richer standalone `placement` object before calling Omni.
- VME's high-level workflow path similarly does not expose Omni's Comfy placement policy.
- TTS defaults to a single selected device and has no shared lease with TQ or Omni.

See [`tools/comfyui_tools.py`](E:/linux/template/app/apps/TQ_Server/tools/comfyui_tools.py), [`bridge_omni_tools.py`](E:/video-maker-editor/bridge_omni_tools.py), and [`server/worker_manager.py`](E:/tts_server/server/worker_manager.py).

The engines can cooperate across GPUs, but the easiest agent-facing paths currently prevent that capability from flowing end to end.

## What "use all GPUs" should mean

The correct objective is to keep all useful hardware productively occupied, not to force every card into every model execution.

1. Shard a model when its engine, checkpoint, GPU combination, and interconnect make sharding beneficial.
2. Use Comfy component placement when independent components can reside on different cards.
3. Use staged execution when strict unload boundaries allow a workflow to fit within limited aggregate VRAM.
4. Run independent TTS, rendering, model, and media-generation workers on otherwise-idle GPUs.
5. Use bounded CPU offload only when the current host/cgroup budget proves it safe.
6. Treat `require_all` as an explicit user constraint or qualification mode, not the normal optimization strategy.

For mixed cards, synchronous tensor parallelism can be limited by the weakest GPU or the slowest PCIe path. Uneven llama.cpp layer splitting may work better than vLLM tensor parallelism for heterogeneous consumer cards. Component placement, staged loading, or parallel independent jobs may be better still.

## Recommended shared GPU broker

The next major subsystem should be a shared, UUID-based GPU planning and lease service used by all four applications.

Its inventory should include:

- Stable GPU UUID and physical index.
- Architecture and compute capability.
- Total, free, reserved, and resident VRAM.
- PCI bus and interconnect topology.
- NVLink, PCIe, peer-to-peer, and NUMA relationships where available.
- MIG identity and capacity where applicable.
- Current managed and foreign compute processes.
- Host RAM, cgroup limits, reclaimable cache, and swap policy.
- Engine, model-family, precision, and checkpoint compatibility.

Its planner should choose among:

- Single best-fit GPU.
- Uneven llama.cpp layer split.
- Homogeneous vLLM tensor or pipeline parallelism.
- Comfy component placement.
- Comfy staged placement.
- Hugging Face automatic or manual device maps.
- Independent replicas and concurrent jobs.
- Explicit, bounded CPU offload.

Reservations should be atomic, revalidated immediately before spawn, converted into leases after successful process creation, and released on failure, cancellation, or cleanup. This would prevent TQ, Omni, TTS, and VME from independently approving loads against the same apparently free VRAM.

The existing source generally supports arbitrary local GPU counts in pieces: Omni permits pools of up to 64 devices, TQ accepts arbitrary GPU lists, and TTS allows up to 16 concurrent inference workers. The present design is nevertheless single-host. A high-end multi-node laboratory would additionally require node identities, network topology, bandwidth/latency awareness, failure domains, distributed leases, and recovery after node loss.

## TQ Server maturity assessment

TQ has the architectural foundations to rival Hermes Agent or Pi. Its strongest distinguishing feature is its trust architecture rather than any single prompt or model:

- Durable, explicitly user-started managed operations.
- Fresh, leased supervisor turns rather than one indefinitely growing context.
- Strict task contracts, owned paths, dependencies, and acceptance criteria.
- Server-observed tool receipts and verification evidence.
- Verification invalidation when later work overlaps a proven boundary.
- Formal phase-review gates and independent reviewer reports.
- Bounded repair rounds and stagnation detection.
- Cancellation, recovery, and child-process cleanup.
- Operator-gated publication.
- An owning conductor with exclusive completion authority.
- Event-sourced kernel contracts and typed runtime effects.
- A restartable coding workflow with leases, idempotent transitions, approvals, retries, evidence bundles, and integrity diagnostics.

This is a real harness, not a scheduling facade.

It should still be described as a serious system under construction rather than a fully proven peer today:

- A qualified local coding worker performed strongly, but a separate Bonsai supervisor trial reached its 900-second deadline without one durable tool action. See [`docs/local_worker_model_qualification.md`](E:/linux/template/app/apps/TQ_Server/docs/local_worker_model_qualification.md).
- The learning system currently has zero production-active learned rows, so safe admission exists but production learning quality is not yet measurable. See [`docs/harness_coding_and_learning_assessment.md`](E:/linux/template/app/apps/TQ_Server/docs/harness_coding_and_learning_assessment.md).
- Cold-start latency remains material.
- Recovery of very large operations is not yet exhaustively qualified.
- Local-model performance varies substantially by model, quantization, prompt, and role.
- Broader autonomous self-development is not yet proven to the same level as bounded coding exercises.
- The creator-suite GPU contracts need to catch up with Omni.

The internal 8.9 coding and 8.7 learning ratings are useful self-assessments, not neutral comparative benchmarks.

## Application-specific observations

### Omni Studio

Omni has the strongest detailed GPU placement design in the suite. It differentiates component placement, true standalone sharding, staged loading, and independent workers instead of presenting them as one generic multi-GPU feature. Invalid plans hard-stop before spawning.

Current limitations include incomplete model-family qualification, checkpoint-specific loader failures, no topology/interconnect-aware planning, and intentional 501 responses for unwired modalities. Examples include Qwen audio/video and native speech output, MiniCPM video, and several ACE-Step modes.

### TTS Server

TTS Server has a broad engine and API surface with isolated worker processes, fresh VRAM checks, per-device load locks, a default 1.5 GB safety reserve, robust process cleanup, and bounded chunk parallelism.

Its limitations are:

- No single-model multi-GPU sharding.
- Default CUDA selection tends toward `cuda:0` rather than a global best-fit plan.
- A much thinner automated test surface than TQ or Omni.
- Fixed dependency on `E:\tts_server`, `linbox-TTS_Server`, and the matching WSL BasePath.
- Worker ports 8101-8200 include Omni's gateway port 8200, creating a collision if namespaces are consolidated.

### Video Maker Editor

VME is a mature native Windows production boundary with immutable versioned installs, data preservation, rollback, loopback authentication, discovery publication, and extensive release/smoke tooling. It correctly avoids embedding Torch or duplicating companion AI engines.

Its GPU detection is richer than the other applications in some respects, including UUID, PCI bus, utilization, power, and temperature. However, its actual render and companion placement remains single-device. Its strongest reusable suite contribution is the schema-v2 AppHub discovery contract with relative token-file references and safe instance publication/removal.

### Cross-application discovery

Discovery is currently fragmented:

- VME publishes the strongest schema-v2 contract.
- Omni and TTS retain older inline-token or app-specific conventions.
- TQ's generic app capability reader supports inline registry tokens only.
- TQ's media-mesh layer knows specific Omni and TTS token-file locations and VME page fallback, but it does not generically resolve schema-v2 `auth.token_file` references.

The VME schema-v2 pattern should become the shared AppHub discovery standard.

## Documentation reliability and confirmed drift

The reports dated August 13, 2026 are valuable inventories, but current source and newer qualification notes must remain authoritative.

Confirmed drift includes:

- TQ documentation/defaults refer to vLLM 0.24 while the inspected live VHDX reported vLLM 0.26.
- TQ documents disagree on 58 versus 59 profiles.
- A TQ roadmap describes session/history graph work as deferred, while newer architecture documentation and source describe it as implemented.
- VME documents mention 148 or 158 routes while the generated current contract contains 159.
- Omni's confidence table calls MOSS-TTS Grade B, while the newer audio guide says fresh inference is currently blocked by a CUDA/dxgresource failure. The newer failure report should win.
- Omni documentation references a missing `server.json` and describes an older startup arrangement; current `app.json` launches the bridge directly.
- TQ's creator-suite integration reference is already behind VME's current route count and still documents a token-file interoperability gap that remains present.
- TTS CLI-era documentation is older than its current API reference and source.

TQ and VME also have large working-tree changes beyond their current Git heads. For present behavior, working source and current tests are more reliable than the historical commit snapshot.

## Priority order

1. Build the shared GPU inventory, planning, reservation, and lease service.
2. Carry Omni placement contracts end to end through TQ and VME typed tools.
3. Adopt AppHub schema v2 and generic relative token-file resolution across the suite.
4. Add topology-aware strategy selection for mixed local GPUs.
5. Create a repeatable qualification matrix covering single, uneven split, tensor parallel, component, staged, CPU-offload, and concurrent-worker modes.
6. Add multi-node identity and distributed scheduling as a separate scale-up stage for large laboratories.
7. Resolve TTS portability and the potential port-8200 collision before consolidating runtime namespaces.
8. Keep the separate process and dependency boundaries; share data and coordination contracts rather than merging environments.

## Final view

The suite already has impressive execution machinery and a credible agent-harness foundation. TQ can realistically grow into a Hermes/Pi-class harness, and Omni already contains meaningful multi-GPU capability. The limiting factor is no longer whether the individual applications can use multiple cards. The limiting factor is whether one suite-level planner can see every card, reserve resources safely, choose the correct execution strategy, and carry that decision unchanged through TQ, Omni, TTS, and VME.

Solving that coordination layer would make the same architecture useful both to a user with 16-48 GB of mixed consumer VRAM and to a high-end laboratory with many heterogeneous GPUs.

## Audit conditions

This was a read-only audit. No source files in the four applications were changed, no models were loaded, and no live runtime state was altered.

Omni repository runbooks used during the audit:

- [`omni-capability-audit`](E:/linux/template/app/apps/Omni_Studio/skills/omni-capability-audit/SKILL.md)
- [`omni-gpu-orchestration`](E:/linux/template/app/apps/Omni_Studio/skills/omni-gpu-orchestration/SKILL.md)
- [`omni-comfy-api`](E:/linux/template/app/apps/Omni_Studio/skills/omni-comfy-api/SKILL.md)
- [`omni-comfy-testing`](E:/linux/template/app/apps/Omni_Studio/skills/omni-comfy-testing/SKILL.md)
- [`omni-audio-api`](E:/linux/template/app/apps/Omni_Studio/skills/omni-audio-api/SKILL.md)
- [`omni-model-api`](E:/linux/template/app/apps/Omni_Studio/skills/omni-model-api/SKILL.md)
