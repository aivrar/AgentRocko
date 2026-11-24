# Claude audit brief: creative orchestration, C432–C441

Please audit all recent work on **Rocko's ability to operate AR's creative services and deliver finished media**, from planning C432 through C441. Cover the entire batch, not only the latest lighthouse video. Review implementation, integration boundaries, saved live evidence, reported qualifications and the proposed next steps.

Work from `E:\AgentRocko`. This is a read-only audit: write your report and new audit evidence separately. Do not modify production code, the ledger, planning documents or sealed packets. Do not build, install, activate, download models/dependencies, access credentials, make paid calls, run models, start AR/WSL/LM Studio, or disturb Omni. Use the saved screenshots, projects and media first. If final-source coverage is missing, run only necessary offline targeted tests in temporary state; preserve source bytes/line endings and avoid caches in sealed folders. Never rerun one-time edit, launch, recording or cleanup scripts from an evidence packet.

## Read first

1. `E:\AgentRocko\2026-10-04-CREATIVE-INDEPENDENT-STORY-RESULT.md` — current product, assistance, failures, cleanup and next actions.
2. `E:\AgentRocko\2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md` — ten stable work blocks, measurable gates, permissions/resource limits and reference map. The latest C441 checkpoint supersedes older running-process/next-command notes.
3. `E:\AgentRocko\2026-10-03-CREATIVE-NARRATION-PROGRESS.md` — the progression and open CN01–CN03 usability issues.
4. `E:\AgentRocko\2026-10-03-CLAUDE-CREATIVE-PLAN-C432-REVIEW.md` and `E:\AgentRocko\2026-10-03-CREATIVE-PLAN-REVIEW-FOLLOWUP.md` — your earlier recommendations and their dispositions.
5. `E:\AgentRocko\2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md` and `E:\AgentRocko\docs\reports\audits\2026-09-26-four-donor\work-ledger.json` — historical authority and receipts C432–C441. Earlier donor closure is not evidence that every creative engine is live-qualified.

## Evidence packets

Every path below is under `E:\AgentRocko\artifacts\maintenance\`. Read its `manifest.json`, then recorded originals/final source, tests, relevant receipts and screenshots. Avoid repeatedly auditing duplicate snapshots; follow the per-file changes to the final current version.

- `creative-orchestration-plan-20261003\` — C432 source inventory and initial plan.
- `claude-creative-plan-c432-review-20261003\README.md` — C433 prior independent review.
- `creative-plan-review-followup-20261003\` — C434 dispositions and revised reference/authority boundaries.
- `creative-feedback-20261003\` — C435 Speech import/state fixes, wait feedback and discovery/delivery examples.
- `creative-editor-sync-20261003\` — C436 two-view live editor changes, draft/undo protection, assisted narration and transcription.
- `creative-catalog-baseline-20261003\` — C437 Omni idle discovery, procedural audio, live weight-free symbolic Comfy execution/import and shutdown.
- `creative-speech-recovery-20261003\` — C438 owned Speech history, pagination/privacy and model-owned read.
- `creative-media-delivery-20261004\` — C439 explicit chat/team artifact navigation.
- `creative-assembly-20261004\` — C440 production-builder serialization, focused editor examples, editable welcome project and operator-rendered video.
- `creative-independent-story-20261004\` — C441 recipe-preview serialization/examples and model-generated/model-rendered lighthouse product. Read its `README.md`, `qualification.json`, `completed-render.json`, `product-verification.json`, transcript and approval evidence.

`E:\AgentRocko\artifacts\maintenance\creative-narration-20261003\` is the mutable execution workspace and contains additional receipts, probe scripts, screenshots and analyses. Prefer sealed copies for integrity claims. Probe scripts are records, not instructions to run them. No credentials were copied into the new packet. The isolated source state remains at `/var/tmp/ar-creative-narration-20261003`, but do not start WSL to inspect it for this audit.

## Actual changes to review

The following paths are relative to `E:\AgentRocko\`; all exist. Manifests identify exact revisions and corresponding originals.

Production/services:

- `src\agent_rocko\job_document_store.py`
- `src\agent_rocko\tts_application_services.py`
- `src\agent_rocko\vme_production.py`
- `src\agent_rocko\creator_production.py`
- `src\agent_rocko\served_ui.py`

UI:

- `src\agent_rocko\ui\app.css`
- `src\agent_rocko\ui\app.js`
- `src\agent_rocko\ui\saved-chat-activity.js`
- `src\agent_rocko\ui\tts-client.js`
- `src\agent_rocko\ui\creative-workspaces.js`
- `src\agent_rocko\ui\project-workspaces.js`
- `src\agent_rocko\ui\chat-artifact-actions.js`

Published API:

- `config\product\api-examples-v1.json`
- `contracts\product\agent-rocko-openapi-v1.json`
- `contracts\product\agent-rocko-api-manifest-v1.json`

Tests:

- `tests\foundation\test_api_contracts.py`
- `tests\foundation\test_tts_operation_history.py`
- `tests\foundation\test_vme_production_registry.py`
- `tests\foundation\test_creator_production_examples.py`
- `tests\ui\saved-chat-activity.test.mjs`
- `tests\ui\speech-lazy-runtime.test.mjs`
- `tests\ui\tts-client.test.mjs`
- `tests\ui\vme-live-revision.test.mjs`
- `tests\ui\omni-idle-discovery.test.mjs`
- `tests\ui\chat-artifact-actions.test.mjs`
- `src\agent_rocko\self_build_tests\test_chat_markdown.py`

Trace the affected callers and existing services as necessary: `orchestrator_fabric.py`, `orchestrator_application_services.py`, `mediated_application_services.py`, `mediated_model_tools.py`, `vme_application_services.py`, `vme_render_runtime.py`, `vme_project_store.py`, `vme_speech_runtime.py`, `product_artifacts.py`, `tts_private_api.py`, `comfy_symbolic_compiler.py`, `comfy_workflow_runtime.py` and `omni_application_services.py`, all under `src\agent_rocko\`. These are dependencies/reference code, not a claim that every file was changed in this batch. The plan's reference map covers remaining creative/library/resource modules and the donor sources.

Donor references, only for a concrete parity question:

- TTS Server: `E:\tts_server` (not the TTS module).
- Omni Studio: `E:\linux\template\app\apps\Omni_Studio`.
- Video Maker Editor: `E:\video-maker-editor`, including its AI production bridge and skills.
- TQ Server: `E:\linux\template\app\apps\TQ_Server`, especially creator/media-mesh recipes.
- Broader harness research: `E:\AgentRocko\side_auditor\START_HERE.md`. Do not reopen the entire historical harness audit or undertake unrelated exploration.

## Claims and weak points to check

1. **Permission and ownership boundaries.** Models still need exact approvals for creative effects; helpers/reviewers have not gained generation permissions. History is read-only, bounded and owner-scoped. Chat artifact navigation does not automatically load/play media, bypass access checks or accept forged links. Check replay, private Speech retention receipts, artifact verification and other-owner refusals.
2. **Editor integration.** External revisions reach two open views without silently discarding dirty drafts, applying stale undo or overwriting intervening edits. Confirm subscription/refresh cleanup and revision/token validation. Model-selected compact parameters are compiled by AR, rather than treating arbitrary full project/workflow JSON as trusted.
3. **Serialization and API consistency.** C440/C441 use existing container thawing at real registry boundaries, retaining unchanged finite/size guards. Validate examples against handlers and named/current selector rules, package regeneration, list/response caps, and the exact final version tested. Focused recipe examples are not a new permission or runtime.
4. **Truthful wait feedback and cleanup.** Indicators report real waiting/running/final states and respect reduced motion. Source shutdown and independently owned browser shutdown are distinct; no native/installed shutdown qualification is claimed. Verify saved process identities/listeners, worker/resource release and cancellation/error paths.
5. **What was actually autonomous.** C440's nine-second welcome reel had operator-supplied artifact IDs and operator rendering. C441's 18.5-second lighthouse video had model-chosen assets, narration, project and render; no operator artifact/operation ID handoff or editing instructions. However, it needed four continuation prompts plus approvals. Four of five chat requests timed out, and the model never reported the completed render. Do not conflate product completion with one-prompt autonomy, reviewer/tasklist qualification or overall creative completion.
6. **Find the smallest useful remedy for that last failure.** The C441 capsule omitted `orchestrators.read`, `history.read` and `operations.read`. Direct render lookup requires an exact operation ID and has no history action. Assess whether the normal master's existing saved-receipt access already solves this before recommending a new API. Separate test-setup mistakes, model choices, operator delay and actual product defects. The five-minute chat deadline includes approval waits. Check how the existing durable recipe could avoid this problem while retaining exact approvals/cancellation; propose bounded fixes rather than larger limits or a second scheduler.
7. **Quality and efficiency.** C441 is simple text/background storytelling, not generated scenic artwork or continuous verbatim subtitles. Video playback, title/three captions and technical format were checked. Independent listening, transcription accuracy of this new story, mix/sync/loudness review and creative reviewer approval remain open. The model read the new durable recipe examples but used direct tools: the recipe is source-tested, not live-qualified here. Look for avoidable discovery/approval/retry cost; do not recommend repeating successful generation just for proof.
8. **Coverage of all creative capabilities.** Speech, procedural music, a weight-free real Comfy graph, editor assembly and delivery have evidence. Weighted Omni/Comfy image/video/music, extensions/updates, native-template conversion, multi-GPU/offload placement, broader cancellation/crash recovery, music-video review/repair and skill utility are still pending. Confirm that the plan/status does not overstate these. No new skill was learned/published in C441. Models choose known nodes/parameters and code builds/validates executable JSON; valid JSON alone is not media-quality proof.

## Requested output

Save `E:\AgentRocko\2026-10-04-CLAUDE-CREATIVE-C432-C441-AUDIT.md` and any new evidence under `E:\AgentRocko\artifacts\maintenance\claude-creative-c432-c441-review-20261004\`.

Report confirmed defects with severity, exact file/line references, minimal fixes and useful regressions. Separate bugs from setup mistakes, claim corrections, unqualified behavior and optional improvements. State which existing results you verified without rerunning tests, which additional tests were necessary, and what remains unverified. Give a short prioritized next slice toward minimal-prompt creative completion using the existing services. Review rigorously without repeating already-proven work or expanding into unrelated redesign.
