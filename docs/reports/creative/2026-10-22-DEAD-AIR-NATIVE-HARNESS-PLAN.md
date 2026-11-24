# Dead Air — native creative harness operation

Date:2026-10-22. Final status: bounded production delivered; measured evidence and unqualified scenarios are mapped in `docs/reports/creative/2026-10-23-DEAD-AIR-AFTER-OP-REPORT.md`. This plan remains the original intended coverage, not a claim that every proposed scenario passed. Main project only. The user authorized optional creative installations/model downloads, per-workflow multi-GPU placement and CPU offload. Work continues through questions/FYIs unless explicitly paused or the operation is complete.

## Product and user request

Make a30-second vertical horror music short, working title **Dead Air**. A radio turns itself on; its rhythm becomes knocking at the door; a final visual/sound reveal loops into the opening. Original dark music, distinct timed SFX,4–6visual sections including at least3different generated motion clips, readable restrained titles and a deliberate ending. Aim for a strong first2seconds and an unsettling payoff. Viral is a creative intention, not a promised audience result. No social publication is part of this operation.

Deliver an MP4 playable in AR Media, thumbnail, editable Video Editor project, reusable source assets/music/SFX, saved workflows and a resource/model recipe. Target720x1280,30fps delivery, H.264/yuv420p/AAC48kHzstereo/faststart,30seconds±0.25s. Record native generated resolutions/fps separately from final resizing/resampling. Consider a1080x1920 derivative only if useful and economical after acceptance.

Starting natural-language request (no tool names, job IDs or canned node graph):

> Make a30-second vertical horror music video called Dead Air, with original music, timed sound effects, several generated motion shots and an unsettling loop ending. Check ComfyUI and its available workflows, update or install what is needed, and choose models that fit my GPUs. Keep agent LLM inference remote. Demonstrate a workflow split across my GPUs and a CPU-offload setup. Show a task list/progress, review and fix the result, and save the finished video and editable project in my library.

Record what AR discovers and does, every approval/follow-up/operator intervention and every failed attempt. A prepared/assisted run must not be called fresh one-prompt autonomy. Assets made outside AR are not evidence that AR made them.

## Runtime and resource policy

- Actual visible native AR app, existing10190/WebView9229. Use its UI and normal service/tool paths. No Chrome-only substitute, alternate source server, old qualification bypass, image/release rebuild or publication.
- Grok4.7 as creative director where its configured CLI works; GPT6.1Sol as independent technical reviewer and an available supported fallback. Hosted vision/audio review only on a verified route. Do not infer that a text CLI saw frames or heard sound. Preserve and disclose any manual model switch.
- No local agent LLM or LMStudio prediction load. Creative model encoders/internal components count in the creative budget. Prefer instrumental music without an extra optional language planner.
- Expected hardware from prior evidence:24GiB3090,12GiB3060,~64GiBhost RAM. Fresh AR detection/physical UUID mapping is authoritative, not remembered CUDA ordinals. The3060 also serves the desktop. Recheck usable per-card memory, Windows+WSL RAM/commit,CPU,free disk and active owned/unowned jobs.
- Start with video/diffusion on3090; eligible secondary components/audio on3060 only if current capacity admits them. Serialize cold loads when RAM/I/O requires it. Preserve interactive/recovery headroom and UI responsiveness. CPU offload may trade speed for capacity; aggregate36GiB is not a universal single-model pool.
- Reuse verified model files. New acquisitions go through AR's visible search/download controls into portable Linux model storage, with exact repository/revision/files/size/hash/license recorded. Existing stored credentials are used without printing keys. No C:bulk staging. Preview incremental and temporary disk needs; avoid downloading duplicate variants.
- Use request-scoped finite Full auto. Production progress/status reads should not need repeated approvals. Where AR still has separate install/update permissions, use the concrete bounded review under the user's authorization and count it honestly; do not widen global roles or hide operator approvals. Paid hosted creative/partner nodes remain outside this local-media test.

## Phase1 — AR-led inventory and compatibility

Have AR inspect its actual Comfy installation: core revision,Python/Torch/CUDA, frontend, template/docs package versions, enabled/failed custom nodes, installed model bindings, output/input formats, supported start/placement controls and running-instance ownership. Compare with current official upstream releases. Updating core alone does not guarantee new templates: templates/frontend/docs are separate dependencies. Stage only compatible required updates through AR's managed review/install/activation path, preserve rollback, recheck imports/nodes/templates and one small useful graph before accepting the replacement. Do not blindly pip-upgrade the shared creative stack.

The old creative report covered selected source-app paths; it did not qualify every installed native dependency. Inspect the old recovery-group findingCA01 against current bindings before intentional interruptions. Current source now contains process_group_id assignments; this is not by itself a native recovery pass. Preserve uncertain holds.

Map manual controls and model actions for inspect/update, search/download/bind, templates/nodes, structured workflow construction, GPU/CPU selection, submit/status/preview/collect/cancel/recover, audio generation, editor edits/render and Media playback. Fix missing relevant parity in the shared service/UI path; keep unrelated optional-engine work out of the operation.

## Phase2 — select and prove fitting creative models

Prefer installed useful models, current native templates and a small dependency closure. Candidate video: Wan2.2TI2V5B; compare a newer/better native option only if its actual resource/dependency estimate justifies it. Candidate images: an installed suitable native checkpoint, upgraded only for a measured quality need. Music: a currently working ACE-Step/AudioLab/MiniMax path, or current compatible ACE-Step1.5 native route if available. SFX: qualified MOSS-SFX/AudioLab or another fitting declared audio workflow. These are candidates, not preselected passes or instructions secretly injected into AR.

One low-cost keyframe and one short motion draft establish load time, first-progress latency, inference time,peakGPU/RAM and prompt adherence. Short subject-first prompts; respect the selected text encoder's actual limits. Do not put desired subjects/objects into the negative prompt. Use a small candidate batch only when its activation memory fits. Validate media bytes instead of assuming PNG from a descriptor.

**Required placement demonstrations:**

1. A single real Comfy workflow with its heavy model on one selected GPU and a compatible encoder/VAE/other component on the other. Use existing Omni routing/staged nodes and live schemas. Record one workflow/job identity, policy, UUID-to-visible-device map and actual component placement/device observations. Reserved VRAM, a preview plan or two unrelated busy GPUs alone are insufficient. Label component splitting separately from tensor/layer sharding of a single diffusion model.
2. A real supported GPU+CPU configuration: selected component execution on CPU or verified weight offload, with exact placement/type clearly stated. Capture GPU/RAM peaks and timing, verify usable output, and show whether it enables a larger/higher-quality configuration within the host budget. Ordinary CPU activity or disk-mapped weights do not prove CPU inference/offload. If the selected larger configuration is impractical, retain the evidence and use the fitting configuration for the film.

No OOM/timeout retry loops. Inspect fatal errors immediately. Quiet phases trigger checks of heartbeat, progress counters, CPU/GPU and logs; they are not automatically failures. Set realistic phase limits after the draft measurement. At most one diagnosed repair and one alternative configuration per newly failing path before recording its boundary.

## Phase3 — production through the harness

AR owns the project/task list and durable job IDs. Use one focused production owner if helpful and independent final review; avoid deep LLM hierarchies for routine job polls. Start background production early enough that model thinking/foreground chat limits cannot lose completed work. Use compact relevant recipes and saved records instead of rereading full catalogs. Size finite effect grants to the stage plan with headroom.

Generate original music and at least3different SFX cues (e.g.radio static,knocks,stinger), keyframes and at least3distinct short motion shots. Keep successful outputs immutable and repair only failed/weak sections. Show current stage,actual model/reasoning where available, download/load/generation progress, elapsed time and truthful estimate/unknown state. Test a bounded video+audio overlap only after the isolated split-workflow proof and fresh RAM admission; useful safe concurrency is the goal.

Rocko chooses known nodes, connections and parameters. AR compiles/validates/serializes the workflow and verifies live node/model bindings. Native UI templates need real export, including subgraphs where applicable. Rocko does not have to author opaque workflow JSON. Use typed project/timeline commands for editor assembly; keep live updates visible and the user's project editable.

## Phase4 — exact final-product acceptance

- Complete decode; correct aspect/format/duration; actual Media playback through ended, with seeking and sound available. Project opens with live preview, separate editable music/SFX/visual/title tracks and no missing assets.
- Strong opening and discernible motion/story progression; review full-size selected frames/contact sheet and short motion sections for artifacts/consistency. Unexpected black/frozen sections are failures; deliberately short black beats are documented. Avoid duplicate titles/subtitles. If speech is added, transcribe the final mix and check caption timing rather than calling titles subtitles.
- Final mix target-14LUFS±1, true peak≤-1dBTP, no unintended clipping/silence; SFX intentionally audible, not buried. Confirm planned sound/cut sync within one output frame where specified. Numeric levels are not proof of pleasant music or perceptual review.
- Finish audio before independent final review. Bind approval to exact project revision/rendered artifact hash. Supply actual frames and supported audio/analysis to the reviewer; record unavailable perception explicitly. A later edit invalidates old approval. One focused repair if needed; stop polishing once agreed checks pass.

## Phase5 — control, recovery and reuse checks

After the primary product exists, use a retained copy for bounded tests: a user-style revision preserving unaffected assets; manually change one supported workflow/project parameter and verify AR reads the new revision; model-driven cancellation of an exact draft music job while a separately admitted sibling continues. Observe cancellation-to-release and sibling output identities. Do not cancel another owner's job.

One inexpensive controlled interruption/resume test after the recovery preflight: durable assets retained, no duplicate submission after an unknown response, automatic continuation/delivery or an explicit supported uncertainty state. Prefer a cheap saved-project/render stage; do not deliberately destroy the primary render or repeatedly crash long model loads. These are separate scenario prompts, not hidden assistance counted as the primary one-prompt result.

Capture an inactive, provenance-backed production-skill proposal after accepted work, with dynamic device/model parameters and limitations. Demonstrate discovery/reuse when practical without claiming a controlled learning benefit or silently publishing/activating it.

## Finish and evidence

Keep final assets/projects/models, stage/review revisions, prompt/seed/settings, exact model/template/extension identities, code/test diffs, human assistance, timings, peaks, costs/unknowns and final media hashes. Clean only owned disposable staging/temp data and release owned workers/leases. Preserve desktop/user jobs, archived history and uncertainty fences. Leave the native UI showing the final playable product.

Use artifacts/maintenance/dead-air-native-creative-20261022 for this operation. Send shadow-auditor file mail after meaningful findings/diffs/evidence, periodically read all incoming replies plus linked reports, and archive exact read incoming letters with hashes. Prior unrelated mail is historical. Ask for focused review of placement truth, resource admission, update compatibility, job ownership/renewal/recovery, final media quality and autonomy claims.

Completion means a playable accepted music/horror short plus the bounded placement/offload/control evidence, parity repairs and a clear remaining-boundary report. A model/capacity boundary is reported honestly after the bounded alternatives; it is not converted into a pass. Estimate production duration from the first real draft and download inventory, not from a speculative blanket promise.

## References inspected for this plan

- docs/reports/history/2026-10-10/2026-10-10-CREATIVE-CAPABILITIES-AFTER-OP-REPORT.md: selected32weighted paths, source/native delivery limits and CA01–CA23 boundaries. Do not reopen every historical receipt.
- src/agent_rocko/comfy_placement.py, comfy_start_options.py, comfy_templates.py, comfy_symbolic_compiler.py, comfy_application_services.py; creator_production.py/vme_production.py and resource authorities as needed for actual faults.
- [Official template documentation](https://docs.comfy.org/interface/features/template): native and custom-node examples; separately versioned workflow-template dependency.
- [Current official release](https://github.com/Comfy-Org/ComfyUI/releases/latest): resolved to v0.42.1 on2026-10-22; check again at execution rather than hardcode this as the next install target.
- [Official Wan2.2 native workflows](https://docs.comfy.org/tutorials/video/wan/wan2_2):5B is documented to support native offload on8GB; this is candidate feasibility, not our measured result.
- [ACE-Step1.5 GPU compatibility](https://github.com/ace-step/ACE-Step-1.5/blob/main/docs/en/GPU_COMPATIBILITY.md): hardware-dependent offload/configuration; AR compatibility must still be verified.
