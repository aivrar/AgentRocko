# Control and parameter source review

This supplements the [canonical scorecard](../../../../2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It is source review, not a new installed-browser acceptance run. A full comparison cannot be certified while the explicit residuals below remain unchecked.

## Confirmed findings and resolved false alarms

### D26-C01 — Speech worker precision and exact-worker lifecycle are not publicly bound

State: **confirmed_source_gap**. Families: TTS01. Priority: P1.

Donor spawn takes auto/fp16/bf16/fp32 and has exact-worker stop, unload, restart and logs. AR's public load/scale/unload action allows model, device, count and wait settings, but no precision or worker identity. The precision selector later in creative-workspaces.js belongs to Omni, not Speech. Model-wide unload is not exact-worker control.

Closure: Add bounded precision and owned exact-worker operations through TTS resource admission, recovery and UI. Keep worker IDs private where appropriate by exposing stable AR handles. Check one precision request and exact-worker lifecycle; do not redownload every speech model.

Donor: `E:/tts_server/server/tts_api_server.py:764`; `E:/tts_server/server/tts_api_server.py:937`; `E:/tts_server/server/static/tab-server.js:35`.

AR: `src/agent_rocko/tts_application_services.py:1395`; `src/agent_rocko/ui/creative-workspaces.js:1694`.

### D26-C02 — Speech preflight and UI do not enforce twelve private-request bounds

State: **reproduced_public_private_contract_mismatch**. Families: TTS02. Priority: P1.

AR pure preflight accepts speed=0, temperature=6, inter_pause_sec=61, min_silence_ms=60001 and clipping=0; donor and retained private DTO bounds reject them. Additional declaration deltas cover repetition_penalty, front_pad_sec, padding_sec, trim_db, front_protect_ms, end_protect_ms and lufs. The UI reads those public bounds, so early validation and help are incomplete. All 19 donor model-native default dictionaries match AR; this is not a wholesale missing-default issue.

Closure: Use one effective field contract for catalog, pure planning, private request validation and UI, including exclusive limits and meaningful per-engine constraints. Retain CAS references and existing defaults. Check the boundary classes once and one valid request. Evidence: parameter-detail-review.json; five pure calls, no gateway/model.

Donor: `E:/tts_server/server/tts_api_server.py:674`; `E:/tts_server/server/tts_api_server.py:715`.

AR: `src/agent_rocko/tts_static_planning.py:572`; `src/agent_rocko/tts_static_planning.py:1377`; `engines/tts_server/server/tts_api_server.py:728`; `src/agent_rocko/ui/creative-workspaces.js:636`.

### D26-C03 — LM Studio parallel/unified-KV/physical-batch difference is real and deliberate

State: **explicit_compatibility_decision**. Families: TQ04. Priority: P2.

Both local snapshots target SDK 1.5.0. TQ injects three private wire keys by replacing the SDK load-config converter. AR exposes public SDK options, reports these three unsupported, and restricts observed LM routes to capacity 1. TTL including no idle expiry, GPU ratio/main/split/disabled GPUs, context, KV types, eval batch and experts already have bindings. Do not claim full donor load-option parity or copy the private monkey patch under the user's no-fragile-code rule.

Closure: Retain the explicit limitation, or qualify a documented public SDK/server control when implementing support. Record the decision and supported capacity. Checking newer SDK availability is an implementation-time task, not an assertion that today's upstream lacks these options.

Donor: `E:/linux/template/app/apps/TQ_Server/remote_api/lmstudio.py:615`.

AR: `src/agent_rocko/lm_studio.py:18`; `src/agent_rocko/lm_studio.py:46`; `src/agent_rocko/ui/lm-studio-workspace.js:173`; `src/agent_rocko/ui/model-workspaces.js:424`.

### D26-C04 — GPU video encoding is missing separately from declined neural effects

State: **confirmed_source_gap**. Families: VM02. Priority: P1.

Donor probes real hardware encoders, supports NVENC/QSV/AMF/VAAPI selection and a CPU fallback, and applies an explicit GPU index for NVENC. AR advertises libx264 CPU, auto resolves to CPU, and gpu_acceleration is explicitly deferred. Declining AI upscale/RIFE did not decline ordinary GPU encoding.

Closure: Port an owned hardware-encoder capability/probe/selection path with exact resource accounting and bounded, visible CPU fallback. Qualify only the installed encoder/hardware path and fallback. Do not promise every graphics vendor or download neural models.

Donor: `E:/video-maker-editor/bridge_tools.py:1994`; `E:/video-maker-editor/bridge_core.py:822`.

AR: `src/agent_rocko/vme_ffmpeg_compiler.py:2765`; `src/agent_rocko/ui/project-workspaces.js:2321`.

### D26-C05 — JSON Studio lacks donor snippet selection and structural before/after review

State: **confirmed_manual_ui_gap**. Families: VM05. Priority: P2.

AR has guided exact timeline commands with preview and revision checks, plus raw canonical JSON replacement. Its canonicalProjectDifference reports changed/byte counts, not donor changed paths and before/after values. The replacement inspector has a text area and confirmation, without the donor snippet category/search/insert/replace library. These are expert authoring/review gaps, not missing raw JSON editing.

Closure: Adapt useful snippets and bounded structural diff/preview through the existing revisioned project authority. Do not add a second project store or a second mutation API merely to copy donor URLs.

Donor: `E:/video-maker-editor/web/src/project.js:344`; `E:/video-maker-editor/web/src/project.js:2284`; `E:/video-maker-editor/web/src/project.js:2569`.

AR: `src/agent_rocko/ui/project-workspaces.js:2358`; `src/agent_rocko/ui/project-workspaces.js:3204`; `src/agent_rocko/ui/project-workspaces.js:5053`.

### D26-C06 — Timeline text-to-speech generation and resumable batch placement are missing

State: **confirmed_workflow_gap**. Families: VM03, TQ16. Priority: P1.

AR can generate Speech separately and place saved audio/caption/timing artifact IDs in the editor. It does not expose the donor workflow selecting text clips/track/all, generating their speech, replacing source text/captions by scope, and tracking resumable per-item results/retry/cancel. The project production compiler explicitly makes no provider calls. Manual artifact placement and preserved sidecars do not complete this workflow.

Closure: Compose existing Speech operations and revision-checked editor placement with saved per-item completion, cancellation/retry, project overrides and controlled fallback. Preserve successful items across retries and user edits; reuse the shared speech/model authorities.

Donor: `E:/video-maker-editor/bridge_tts_workflow.py:586`; `E:/video-maker-editor/bridge_tts_workflow.py:1207`; `E:/video-maker-editor/bridge_tts_workflow.py:1579`.

AR: `src/agent_rocko/ui/project-workspaces.js:4879`; `src/agent_rocko/vme_application_services.py:2711`; `src/agent_rocko/vme_tts_sidecars.py:1`.

### D26-C07 — Omni public schemas and retained worker contracts have additional bound differences

State: **source_constraint_deltas_need_reconciliation**. Families: OM02, OM03. Priority: P1.

The detailed field record distinguishes conservative text limits from wider semantic ranges. AR permits VAE shape length 1..8 while the donor DTO requires 3 and the retained decoder requires a rank-3 tensor with matching declared shape. ACE differences include LM temperature 5 vs 2, create-sample top-k 10000 vs 200, complete track count 64 vs 12, track name length 128 vs 32, vocal-language length 64 vs 16, and understand audio-codes 400000 vs 262144. Required nonempty strings are checked in AR code even where minLength is absent from its public schema. These are exact comparisons, not evidence that every wider numeric value crashes an engine.

Closure: Resolve each wider range against effective private behavior; tighten impossible shapes early and document deliberate safe changes. Preserve bytes-versus-characters and artifact-size adaptations. Extend the existing parameter schema work, rather than creating a separate duplicate validator.

Donor: `E:/linux/template/app/apps/Omni_Studio/server/routers/ace_step.py:450`; `E:/linux/template/app/apps/Omni_Studio/server/routers/audio_lab.py:998`.

AR: `src/agent_rocko/omni_generic_generation.py:256`; `src/agent_rocko/omni_generic_generation.py:373`; `engines/omni/server/audio_lab_loaders.py:1578`.

### D26-C08 — Several apparently missing beat controls are not working donor behavior

State: **verified_donor_limit_and_AR_improvement**. Families: VM03. Priority: none.

Donor audio_track and mix resolve to the first clip on the selected track, not an analyzed mixed waveform. Its analyzed beat filter does not add half-beat interpolation; smoothing/randomness are normalized fields without consumers in the beat renderer. AR explicitly discloses these limits and builds verified events from individual clips with trim/placement. Therefore full mixed-waveform analysis, randomness and smoothing should not be silently promoted to required missing donor implementations. Existing generated audio can still be imported and analyzed as an artifact.

Closure: Keep this distinction in VM03; do not add new beat DSP merely to make ignored donor controls appear copied. Missing contextual TTS remains D26-C06.

Donor: `E:/video-maker-editor/bridge_project.py:4007`; `E:/video-maker-editor/bridge_beats.py:1505`; `E:/video-maker-editor/bridge_project.py:2598`.

AR: `src/agent_rocko/ui/project-workspaces.js:1671`; `src/agent_rocko/ui/project-workspaces.js:1705`; `src/agent_rocko/vme_ffmpeg_compiler.py:2720`.

## Exact field evidence

- [Parameter details](parameter-detail-review.json): all 48 TTS DTO fields, all 19 model-native default dictionaries, model-specific visibility sets, donor ranges/help descriptors, and inherited ACE/AudioLab request field bounds. Five pure speech-planner probes establish D26-C02 without starting a gateway or model.
- [Loader options](loader-parameter-comparison.json): a source-review disposition for all 29 named TQ inference command-builder inputs, plus the full 32 Comfy startup descriptors. This does not certify every input accepts the same values on every binary version.
- [Surface records](ui-surface-comparison.json): every one of the 37 original UI surface identities, current AR binding groups and specific residuals.
- [Finding records](control-review-findings.json): exact source locations and hashes for this follow-up. The original census and 689 historical records remain unchanged.

Conservative text limits (AR 32000/128000 versus donor 32768/131072) and CAS audio transport are recorded differences, not automatic defects. Required strings are also validated in code. Wider semantic ranges and missing controls remain explicit work. No model calls, app builds, native launch, installation or full suite ran for this pass.

## Surface-by-surface comparison

Each row is a reviewed control group, **not** certification of every dynamically generated element. Remaining named controls need an exact target or exclusion before 10/10 comparison acceptance.

| Donor / surface | AR binding | Reviewed controls | Remaining comparison or implementation work |
|---|---|---|---|
| tq/model-hub | `src/agent_rocko/ui/model-workspaces.js` | Search/type/sort, repository files, download review/status/cancel, HF credential handling and managed bindings. | AR sort list is downloads/likes/createdAt/lastModified; donor trending shortcut and arbitrary URL acquisition need explicit disposition. Do not count the Bonsai shortcut as a missing engine. |
| tq/llama-cpp-loader | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/inference_model_contracts.py` | GGUF source, stock/Buun, context/slots, GPU UUIDs/split/offload, K/V caches, VBR, batch/threads, mmap/mlock, tool template and reasoning. | mmproj missing; RAM/idle-cache switches are fixed policies; runtime sampling defaults versus per-invocation defaults need explicit compatibility disposition. Exact 13 builder inputs are in the loader follow-up. |
| tq/vllm-loader | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/inference_model_contracts.py` | Snapshot, dtype/quantization, context/slots, GPU memory fraction, cache, parser, eager/prefix and reviewed remote code. | mm_processor_kwargs and limit_mm_per_prompt missing. No arbitrary shell extra-args passthrough. |
| tq/remote-native-cli-lmstudio | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/lm-studio-workspace.js`<br>`src/agent_rocko/ui/endpoint-settings.js` | Hosted endpoints, native/CLI provider configuration, credentials, SDK-managed LM load/unload, TTL, GPU offload and public load schema. | D26-C03; remaining provider sandbox/session/update/role settings require exact per-control closure, not just provider availability. |
| tq/engine-logs-debug | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/work-operations-workspaces.js` | Owned runtime status, operations, debug evidence and bounded output. | Direct donor engine HTTP ports are not public AR URLs. Exact log-tail/filter/export controls remain a control-level acceptance item. |
| tq/chat-agent-workspace | `src/agent_rocko/ui/app.js`<br>`src/agent_rocko/ui/orchestrator-workspaces.js`<br>`src/agent_rocko/ui/chat-canvas.js` | Agent selection, durable chat/archive, activity/process/team/context, optional side canvas and routed attachments. | Exact profile/system-prompt, per-turn override and all attachment-viewer controls need individual mapping. No duplicate donor fullscreen/chat DOM requirement. |
| tq/fleet-patterns-gates-tools-memory | `src/agent_rocko/ui/orchestrator-workspaces.js`<br>`src/agent_rocko/ui/governance-workspaces.js` | Owned orchestration/worker/reviewer flow, tool permissions, scoped memory and runtime routing. | Research patterns remain deferred; exact useful profile/skill/tool floors retain legacy partials. Do not equate preservation with production routing. |
| tq/terminal-command | `src/agent_rocko/ui/work-operations-workspaces.js`<br>`src/agent_rocko/workspace_experiments.py` | Controlled workspace execution and operation evidence. | Arbitrary donor host shell is deliberately narrower. Keep useful run/debug needs separate from unrestricted command parity. |
| tq/settings | `src/agent_rocko/ui/settings-workspaces.js`<br>`src/agent_rocko/ui/endpoint-settings.js` | Shared settings, providers/accounts, runtime resources and portable app ownership. | Exact donor GPU/profile defaults, visibility/debug switches, kill-switch overrides and diagnostics need final per-control dispositions. |
| tq/shadow-operations-dashboards | `src/agent_rocko/ui/orchestrator-workspaces.js` | Production operation visibility is owned by AR. | Isolated donor research/prototype dashboards are not mandatory duplicate product pages; keep any useful behavior requirement under TQ17. |
| omni/home-setup | `src/agent_rocko/ui/app.js`<br>`src/agent_rocko/ui/model-workspaces.js` | Shared install/readiness, HF token, download status/cancel and engine discovery. | Current task-first donor home is distinct from dead legacy home. Custom LoRA/catalog install/removal requires exact asset-authority mapping, not only a generic HF download. |
| omni/direct-model-chat | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/ui/model-workspaces.js` | One-shot model diagnostics and typed multimodal artifact requests; primary conversations stay under AR chat. | Donor separate chat-session authority intentionally replaced. Qwen audio/video, AnyGPT non-text and MiniCPM video are unwired in donor, not promised working omissions. |
| omni/media-library | `src/agent_rocko/ui/app.js`<br>`src/agent_rocko/ui/media-library-view-model.js` | Shared CAS media, lineage, metadata, bulk organization, export and protected retention. | Cold/detail latency and safe Comfy duplicate reclamation remain. Exact viewer zoom/pan/rotation/frame-step/rate/PiP and filter choices still need control-by-control acceptance. |
| omni/comfy-workflows | `src/agent_rocko/ui/creative-workspaces.js` | Saved/raw workflows, catalog, analyze/compile, placement, submit/history/wait/cancel and final artifact output. | Staged image/mask upload, sampling previews and requirement/custom-node acquisition remain; not a second queue implementation. |
| omni/comfy-engine-queue | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/comfy_private_supervisor.py` | Owned instances, VRAM/precision/preview basics, queue cancellation, clearing and memory release. | 32 advanced donor startup descriptors retain exact values in loader-parameter-comparison.json; useful performance controls versus server-policy exclusions are not fully disposed. |
| omni/audio-lab | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/omni_generic_generation.py` | Generate/ranked/A2A/inpaint/unconditional/VAE/CLAP, typed artifacts and owned model loading. | D26-C07 shape/constraint reconciliation, plus exact custom-asset lifecycle. Representative weighted generation passed historically; other modes are not newly qualified. |
| omni/ace-step | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/omni_generic_generation.py` | 15 base generation fields, modes, ranked composition, worker load and installed LoRA attach/detach. | Missing advanced base fields are explicitly enumerated; inherited modes share them. D26-C07 records range deltas. Runtime bf16 is load-owned, not a silently ignored generation setting. |
| omni/minimax-music3 | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/omni_application_services.py` | Prompt/lyrics/duration/seed, dedicated lifecycle, durable result import and completion. | Source-only private-output cleanup is not yet installed. Per-variant weighted qualification is separate. |
| omni/moss | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/omni_generic_generation.py` | Speech and SFX via text plus model_params, separate engine lifetime and CAS outputs. | Expert JSON acceptance is not equivalent to guided donor language/frames/temperature/duration/steps/CFG controls; enumerate typed guided parameters in remaining UI closure. |
| omni/models-runtime-api | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/settings-workspaces.js` | Shared catalog/lifecycle/placement, model variants, precision, authentication and operation observation. | Exact custom assets, placement policies and compatibility endpoint/scopes must be mapped. Shared authority replaces duplicate donor server/key stores. |
| omni/testing-logs | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/work-operations-workspaces.js` | Model test requests, operation evidence and logs. | Donor testing is a one-shot console, not a required second conversation UI. Do not expose unsupported media inputs as usable. |
| omni/tts-roadmap-placeholder | `src/agent_rocko/ui/creative-workspaces.js` | Replaced by the full Speech workspace. | Donor roadmap placeholder is intentionally retired, not an unfinished mandatory port. |
| tts/setup | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/components-client.js` | Shared component installation, token, status/cancel and safe removal. | Per-library install and per-model inference are separate qualifications; old installable=false ledgers are not current proof. |
| tts/server-runtime | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/tts_application_services.py` | Model/device/load/unload/count/wait, device suggestions, capacity review and status. | D26-C01 precision/exact-worker operations. Whisper size lifecycle must also be mapped explicitly, rather than assuming general model load covers each size. |
| tts/voices | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/tts_application_services.py` | Managed import, built-in/saved voice selection, rename/delete/readback and transcription. | Exact bulk selection/upload/delete and rich catalog usage metadata are UI acceptance residuals; single-item operations already exist. |
| tts/speech-composer | `src/agent_rocko/ui/creative-workspaces.js`<br>`src/agent_rocko/tts_static_planning.py` | 19 speech model defaults, model-specific fields, reference rules, audio profiles, captions/Whisper checks and five style-cue dialects. | D26-C02 public/private bounds; language choices and per-engine narrowed ranges need faithful presentation. Model parameter names/defaults are now compared explicitly in parameter-detail-review.json. |
| tts/audio-editor | `src/agent_rocko/ui/finish-workspace.js`<br>`src/agent_rocko/media_audio_application_services.py` | Shared managed audio peaks/effects/render and output artifacts, job/chunk/project workflows. | Exact donor effect parameter/control mapping and editing selection workflow remain distinct from backend preservation. Do not reimplement audio DSP under tts.manage. |
| tts/logs | `src/agent_rocko/ui/work-operations-workspaces.js`<br>`src/agent_rocko/tts_application_services.py` | Managed diagnostics and operation events. | Exact worker logs missing in D26-C01; worker log lifetime bounding is A6. Gateway rotation alone does not close worker logging. |
| vme/editor-core | `src/agent_rocko/ui/project-workspaces.js` | Media selection/insertion, transport/live preview, timeline multi-selection/group drag, modes, undo, layers, text/motion/effects, beats and render. | D26-C04 GPU encoding and D26-C06 contextual speech. 41 named static effects are already ported; exact advanced property defaults/visibility remain a final comparison block. |
| vme/project-json | `src/agent_rocko/ui/project-workspaces.js`<br>`src/agent_rocko/vme_project_store.py` | Named projects, canonical raw JSON, guided commands, optimistic revisions and validation. | D26-C05 snippet/diff interface; donor import/relink/draft migration and unreadable-project removal A4 remain distinct tasks. |
| vme/production-tracks | `src/agent_rocko/ui/project-workspaces.js`<br>`src/agent_rocko/vme_production.py` | Explicit AR Production entry and preflighted creation from existing media. | Donor missing button/init is an unreachable helper; AR entry is an improvement. Provider-driven end-to-end production remains TQ16. |
| vme/music-audio | `src/agent_rocko/ui/vme-creator-workspaces.js`<br>`src/agent_rocko/vme_audio_generation.py` | Procedural recipes, MIDI/soundfonts, synthesis, mix/finish and generated artifacts. | Installed placement controls overlap. Advanced recipe field defaults/ranges and per-recipe execution remain scoped comparisons/qualification, not new model downloads. |
| vme/tts | `src/agent_rocko/ui/project-workspaces.js`<br>`src/agent_rocko/ui/creative-workspaces.js` | Shared speech generation and manual audio/SRT/timing placement. | D26-C06 donor text-clip batch workflow, project overrides and scoped replacement are not replaced by pasting artifact IDs. |
| vme/ai-tools | `src/agent_rocko/ui/orchestrator-workspaces.js`<br>`src/agent_rocko/vme_application_services.py` | Unified AR orchestration and typed project tools. | Cloud image/video facade and resumable brief-to-finished-video remain. Duplicate donor CLI/session/server authority is intentionally replaced. |
| vme/about-gpu | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/ui/settings-workspaces.js` | Shared resource/device/runtime diagnostics and portable host. | GPU visibility does not prove GPU encoder execution (D26-C04). Donor separate application shell is not copied. |
| vme/optional-assets | `src/agent_rocko/ui/model-workspaces.js`<br>`src/agent_rocko/vme_fluidsynth.py` | Managed optional component/soundfont acquisition. | Neural RIFE/upscale declined; keep optional assets and licensed/download qualification explicit. |
| vme/storage | `src/agent_rocko/ui/app.js`<br>`src/agent_rocko/vme_project_store.py` | CAS ownership and protected shared retention. | Donor editor cache/quota/orphan cleanup and native WebView maintenance are not identical to Media retention. Active render/project references must stay protected. |
