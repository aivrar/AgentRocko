> **Resumed 2026-09-27:** User authorized the remaining operation. [Audit3 review and repairs](artifacts/maintenance/four-donor-audit3-followup-20260927/RESULTS.md); [current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). The earlier pause is historical.

# Claude handoff - four-donor port paused at 50%

Updated 2026-09-27. **STOPPED at the user-requested threshold.** Do not resume automatically. The next assistant should review this handoff and the remaining work with the user.

## 1. Exact stopping point

- Latest instruction: "when it hits 50% stop and leave artifact handoff info for claude to look over the rest".
- The acknowledged denominator is the 65 non-audit implementation/repair/decision/qualification/delivery tasks. 33 are closed (50.8%); 32 remain (2 in progress, 30 open). This is an unweighted task count, not 50% of engineering effort, a product-quality score, or installed completeness.
- Including the already completed 42 source-audit tasks: 75/107 closed. Comparison artifact rating remains10/10 only for the recorded comparison scope. It does not certify universal parity, weighted execution or absence of bugs.
- Last receipt C044. No unfinished edit, running build, download or test command at this boundary. Ledger renderer and validator passed after all 44 receipts were recorded.
- No new build, installation or activation during this implementation checkpoint. Source-test success and source UI screenshots do not mean the installed app contains these changes.

## 2. Read first / authority

1. [Current scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md): current overview and paused checkpoint.
2. [WORK-BLOCKS](docs/reports/audits/2026-09-26-four-donor/WORK-BLOCKS.md): stable item IDs, closure requirements, dependencies and statuses.
3. [COMPLETION-LOG](docs/reports/audits/2026-09-26-four-donor/COMPLETION-LOG.md):44 receipts, evidence and delivery state. The corresponding [JSON ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) also carries before/after source SHA256 chains and added-file identities.
4. [FEATURE-COMPARISON](docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md), [API/control review](docs/reports/audits/2026-09-26-four-donor/API-AND-CONTROL-REVIEW.md), [findings](docs/reports/audits/2026-09-26-four-donor/COMPARISON-FINDINGS.md): precise donor differences and owners.
5. [REFERENCE-INDEX](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md): complete older research, route/control inventories and historical artifacts. Claude report section6 remains a useful older file index; its old "source backlog closed" statements are superseded.
6. [CURRENT-USER-DIRECTIVES](CURRENT-USER-DIRECTIVES.md), [build entry](START-HERE-FULL-BUILD.md), and rules below. Latest user instructions prevail over old notes.

Ledger fields distinguish status, source_status, verification_status and delivery_status. A closed source item can depend on open B10 delivery; do not call it shipped. Append receipts; do not rewrite historical evidence or refresh audit source fingerprints to hide intentional changes. Edit the ledger and render it; generated Markdown is not a separate task authority.

```powershell
python artifacts/maintenance/four-donor-source-truth-20260926/render_work.py
python artifacts/maintenance/four-donor-source-truth-20260926/validate_work.py
```

Reconciliation validator also exists in that directory; do not rerun it merely to repeat an unchanged successful check. One-time publishers/edit scripts under maintenance are records, not replayable migrations.

## 3. Rules and accepted scope

- Implement directly; AR is not being asked to build or repair itself in this phase.
- "Speed is King, Quality is God." Robust portable code, no fragile workaround, arbitrary argv, source-index bypass or unowned process.
- Deep reasoning where it prevents omissions/rework; smallest complete change. Important in-scope regressions belong on exact scorecard owners. No speculative refactors, modernization, cleanup or unrelated feature work.
- Gather related context before editing. Targeted rg searches/file spans; avoid repeatedly rereading unchanged files, guessing paths, huge scans or truncated output.
- Targeted meaningful behavioral checks. Do not duplicate successful tests/builds without relevant changes or an unresolved failure. No full-suite rerun for an isolated feature. No per-edit builds; one necessary combined B10 delivery.
- No subagents for work the main assistant can do efficiently; this runtime additionally forbids spawning unless specifically authorized. No active subagents at pause.
- Use the actual native UI and screenshots. Source-only fixtures must be explicitly labeled; they are not real model qualification. Avoid Chrome. Preserve drafts, original page and app state; no toast-driven interface.
- Workspace npm preview/extra listeners intentionally rejected. Referenced generated outputs retained. Neural RIFE/AI upscale declined; CPU interpolation/HQ scaling retained. Scoped memory/FTS retained. Vanilla/Buun only; VBR single GPU. No new llama forks.
- Use Grok/local/LM Studio where appropriate; Codex fallback permitted. Later instructions authorized local models and OpenRouter tests (previous stated budget $4, check remaining before spending). No model runs needed for UI-only validation.
- TTS donor is the whole TTS Server distro, not merely a TTS module. Preserve its acquired/model/gated-token/voice/workflow scope.
- Native Claude audit fixes remain required. Do not revert them just to use a faster build path. No process moves/deletes outside verified intended absolute paths; PowerShell end-to-end on Windows. Hidden background launches. Use -UseBasicParsing for Windows PowerShell web requests.

## 4. Donor roots and delivery baseline

| Donor | Source root |
|---|---|
| TQ Server | E:/linux/template/app/apps/TQ_Server |
| TTS Server | E:/tts_server |
| Video Maker Editor | E:/video-maker-editor |
| Omni Studio | E:/linux/template/app/apps/Omni_Studio |

Installed baseline remains [PORT19 final delivery](2026-09-26-PORT19-FINAL-DELIVERY.md): `build/portable/AgentRocko-0.1.0-20260926-082339`, build ID `build-c2963d5c4ece320e954ce726a59b88f450e315c276f4cebdda2d2e8758ea9a6f`. Frozen 2994-file manifest SHA256 `bf9f69df938923e72f3287c631295d05963b09892ed12b13b08ad9e58058ef3a`. Retained-state transaction `rootfs-replace-102e536e6028bf8f83d298be72e75a3d` completed. Older paragraphs in that delivery note record its earlier pending states.

The build took 31.1 min; retained-state activation later took 171.7 min with roughly 105 GB of state. Do not casually replay these. Claude audit/native fixes and new C013-C044 work are source-only. B10 includes full native rebuild/link/tests/startup because native C files changed; an old compile-only check is not final qualification. TTS engine changes alter component identity at the next catalog update.

## 5. What changed / exact source review map

B01 safety/reliability, B02 acquisition/loading, B04 Speech and B05 Omni are source-closed. B06-01/02/05 are source-closed; B08-02/04 and B07-03/04/05 just closed. B03 retains substantial partial work. Read each receipt instead of assuming a whole parent family is complete.

| Receipt | Items | Change and evidence |
|---|---|
| C013 | B01-01, B01-02, B01-04 | Repair TTS cleanup ownership, retain private recovery data, and bound worker logs [Evidence](artifacts/maintenance/four-donor-b01-tts-20260926/RESULTS.md) |
| C014 | B01-03 | Completion-delivery recovery and actionable UI health [Evidence](artifacts/maintenance/four-donor-b01-delivery-20260926/RESULTS.md) |
| C015 | B01-05 | Comfy cache-safe private-output cleanup [Evidence](artifacts/maintenance/four-donor-b01-comfy-20260926/RESULTS.md) |
| C016 | B01-06 | Confirmed removal of unreadable Video Editor projects [Evidence](artifacts/maintenance/four-donor-b01-vme-20260926/RESULTS.md) |
| C017 | B01-07 | Durable recovery of generic Omni worker results [Evidence](artifacts/maintenance/four-donor-b01-omni-20260926/RESULTS.md) |
| C018 | B02-02 | Bounded vLLM multimodal load controls [Evidence](artifacts/maintenance/four-donor-b02-loaders-20260926/RESULTS.md) |
| C019 | B02-03 | Public LM Studio alternatives and explicit unsupported-extension disposition [Evidence](artifacts/maintenance/four-donor-b02-loaders-20260926/LM-STUDIO-DISPOSITION.md) |
| C020 | B02-01 | Managed llama.cpp projector loading; image request integration remains open [Evidence](artifacts/maintenance/four-donor-b02-projector-20260926/RESULTS.md) |
| C021 | B02-04 | Durable saved load setups and explicit cache/sampling/fleet-replay policy disposition [Evidence](artifacts/maintenance/four-donor-b02-presets-20260926/RESULTS.md) |
| C022 | B02-05 | Trending, bounded model cards and paged repository files [Evidence](artifacts/maintenance/four-donor-b02-hub-20260926/RESULTS.md) |
| C023 | B02-05 | Selected component-pack installation through the existing sequential reviewed transaction [Evidence](artifacts/maintenance/four-donor-b02-bulk-20260926/RESULTS.md) |
| C024 | B02-05 | Reviewed direct URL acquisition into the shared artifact store with bounded transfers and pinned public TLS destinations [Evidence](artifacts/maintenance/four-donor-b02-url-20260926/RESULTS.md) |
| C025 | B02-05 | Manual qualified package-file import completes Model Hub and acquisition source parity [Evidence](artifacts/maintenance/four-donor-b02-manual-20260926/RESULTS.md) |
| C026 | B03-03, B02-01 | Artifact-backed image requests, constrained-context inference and confirmed screen-bound browser grounding [Evidence](artifacts/maintenance/four-donor-b03-vision-20260926/RESULTS.md) |
| C027 | B03-01 | Six focused donor workflow procedures; complete routing catalog persists within a dedicated bounded policy-event allowance [Evidence](artifacts/maintenance/four-donor-b03-procedures-20260926/RESULTS.md) |
| C028 | B03-02 | Shared workspace index browsing, summaries, incoming references, related tests and stale-source guards [Evidence](artifacts/maintenance/four-donor-b03-index-20260926/RESULTS.md) |
| C029 | B03-02, B03-01 | Explicit fresh, sterile, history-fork and verified-summary conversations; recoverable creation and bounded lineage [Evidence](artifacts/maintenance/four-donor-b03-conversations-20260926/RESULTS.md) |
| C030 | B04-01 | Per-engine Speech precision, exact worker matching/restart, capacity review and manual/tool controls [Evidence](artifacts/maintenance/four-donor-b04-precision-20260926/RESULTS.md) |
| C031 | B04-04 | Align twelve Speech bounds, publish per-engine controls, preserve VoxCPM2 leading design [Evidence](artifacts/maintenance/four-donor-b04-bounds-20260926/RESULTS.md) |
| C032 | B04-02 | Exact Speech worker maintenance, synthesis targeting, bounded diagnostic tails and selected batches [Evidence](artifacts/maintenance/four-donor-b04-workers-20260926/RESULTS.md) |
| C033 | B04-03 | Exact managed Whisper size status/load/unload with no implicit downloads; unknown-state recovery and served worker-module registration repaired. [Evidence](artifacts/maintenance/four-donor-b04-whisper-20260926/RESULTS.md) |
| C034 | B04-05 | Bounded voice multi-file/artifact import, exact selected deletion and cancellable audition through existing consent, operation and artifact authorities. [Evidence](artifacts/maintenance/four-donor-b04-voices-20260926/RESULTS.md) |
| C035 | B04-06 | Mapped Speech administrative operations to exact AR owners; rejected broad state/model/cache wipes and unnecessary donor path rebasing for stable Linux-managed storage. [Evidence](artifacts/maintenance/four-donor-b04-maintenance-20260926/RESULTS.md) |
| C036 | B05-01, B05-03 | ACE advanced generation controls now flow through typed inherited/ranked contracts and guided UI; untouched boolean options preserve engine defaults. [Evidence](artifacts/maintenance/four-donor-b05-ace-controls-20260926/RESULTS.md) |
| C037 | B05-03 | Aligned ACE track/language/code limits and Audio Lab tensor shape constraints; expose exact loaded model samplers/backend controls without effects and preserve UI drafts. [Evidence](artifacts/maintenance/four-donor-b05-constraints-20260926/RESULTS.md) |
| C038 | B05-02 | ACE reference/finishing fields, bounded sequential batches, reference-aware ranking and single-operation Simple Mode are wired through public controls and private generation. [Evidence](artifacts/maintenance/four-donor-b05-ace-composition-20260926/RESULTS.md) |
| C039 | B05-05, B05-06 | MOSS inner fields now have typed guided controls and effective speed conversion; MiniMax has guided GPU/precision/offload/memory/reserve settings with an invalidatable load review. [Evidence](artifacts/maintenance/four-donor-b05-guided-20260926/RESULTS.md) |
| C040 | B05-04 | Managed custom Omni assets and startup LoRAs now connect pinned Hub files to exact loaders with safe single-copy registration/removal. [Evidence](artifacts/maintenance/four-donor-b05-assets-20260926/RESULTS.md) |
| C041 | B06-01, B06-02 | Comfy memory/cache, per-component precision and execution controls now use typed donor options, exact launch review and AR policy. [Evidence](artifacts/maintenance/four-donor-b06-startup-20260926/RESULTS.md) |
| C042 | B06-05 | Manual Comfy image and channel-mask bindings reuse immutable operation-owned PNG staging. [Evidence](artifacts/maintenance/four-donor-b06-inputs-20260926/RESULTS.md) |
| C043 | B08-02, B08-04 | Music placement no longer nests cramped grids; queued audio effects support in-place editing and reversible bypass. [Evidence](artifacts/maintenance/four-donor-b08-layout-effects-20260926/RESULTS.md) |
| C044 | B07-03, B07-04, B07-05 | Video Editor gains structural JSON review, supported donor snippet library and revision-aware browser draft recovery. [Evidence](artifacts/maintenance/four-donor-b07-json-20260927/RESULTS.md) |

Latest review priorities for Claude:

- C040: `omni_model_assets.py`, Omni private worker/application services and UI. Registered custom snapshots/auxiliary assets/LoRAs use exact completed Hub file bindings, SHA checks and hardlinks; one same-engine mutation reservation prevents start/delete races. No arbitrary path/model-code/download. AudioLab standalone LoRA was an unused donor field, not invented as a working port.
- C041: `comfy_start_options.py`, supervisor, services/client/UI. All32 descriptors accounted (24 guided, 8 fixed AR policies). Installed parser flag compatibility checked with AST. Per-component precision overrides replace inherited flags. GPU reserve headroom floor cannot be reduced by user zero. Reserve-vram is engine guidance, not a physical GPU quota. Optional attention dependencies still need real qualification.
- C042: `comfy_api.py`, `comfy_workflow_runtime.py`, `creative-workspaces.js`. LoadImageMask shares existing verified PNG input staging/reference/replay/cleanup. Transparency means 1-alpha; RGB intensity direct. Manual fields edit exact graph and submit exact CAS selectors. No mutable donor upload-mask overwrite; use immutable PNG or mask channel. Actual inference remains B09.
- C043: `creative-workspaces.js`, `finish-workspace.js`. Placement/load sections use full-width settings container; audio cards support in-place parameters and reversible bypass. Only original type/params contract reaches shared DSP. No DSP changes.
- C044: `vme-json-studio.js`, `vme-json-snippets.js`, `project-workspaces.js`, `served_ui.py`. Full source editor native check passed. 111 snippet choices (24 effect, 6 stack,35 beat,42 keyframe,2 project,2 output). JSON review is bounded and exact-revision guarded. Browser recovery keeps incomplete JSON/base proof; explicit restore/review, bounded 8 projects/2 MiB, no eviction. Applied timeline edits remain in canonical server revisions. Browser recovery is not guaranteed crash storage; uncommitted widget values are not full project mutations. Detailed edge cases/test artifacts in C044 RESULTS.

Known review limitations: source browser checks use fixture services, including a fixture project authority. They do not qualify installed endpoints or GPU/model execution. Static snippets reuse existing supported renderer behavior; broader VME keyframe/UI/default gaps stay B08-05. No real model work occurred in C040-C044. Historical qualification of one AudioLab variant does not qualify all Omni libraries.

## 6. Every remaining non-audit item (32)

These are the authoritative current closures, not newly inferred side tasks. Both in-progress B03 items have prior receipts; do not restart them from zero.

### B03 - Assistant tools and workflows

- **B03-01 (in_progress): Profiles and skill production routing.** Resolve each retained exact-role/procedure partial into prompt, phase, tool floor, permission, reviewer and active route or explicit replacement/deferment.
- **B03-02 (in_progress): Workspace index, describe and run/debug.** Close useful index/summary/run/debug differences with existing owned workspace execution. Keep rejected dev-server preview excluded.
- **B03-04 (open): Search providers and news workflow.** Provide useful provider choice and bounded multi-outlet extraction with cancellation and visible provider failures; do not call browser primitives the finished workflow.
- **B03-05 (open): Canvas artifact and owned URL handoff.** Complete intended artifact-to-canvas handoff and dispose owned-loopback cases without arbitrary listeners or unowned processes.
- **B03-06 (open): Resumable cross-creator production.** Compose model setup, generation, review, project, render and cleanup with durable stage results, cancellation and resource release; project compilation alone is insufficient.
- **B03-07 (open): Host diagnostics and acquisition boundaries.** Explicitly dispose useful donor process/port/cache/diagnostic/profile controls and narrow scope; do not silently add host-wide effects.
- **B03-08 (open): Managed operation plan revisions and reviewer-task acceptance.** Dispose each useful donor operation edit action: contract/checklist update/refine/append, explicit acceptance of reviewer tasks/advisories, operator workspace-change receipts and review/supervisor policy changes. Reuse AR versioned plans, evidence and scope grants; preserve pause/cancel/repair semantics and never silently widen reviewer authority.
- **B03-09 (open): Native CLI user-control dispositions.** Compare donor service tier, session, turn/deadline, web/skill/tool-profile, sandbox/network and helper controls against AR outer authority. Expose useful supported options with provider capability checks; explicitly reject duplicate native-team/bypass authority and donor fixed best-of1. Keep CLI update-at-startup behavior.

### B06 - Comfy

- **B06-03 (open): Comfy extension lifecycle.** Implement reviewed install/update/enable/disable/reinstall/fix/uninstall using component identity, dependency handling, progress/cancel, rollback and restart ownership.
- **B06-04 (open): Comfy assets and requirements workflow.** Bind node/model/Manager/blueprint/template requirements to reviewed acquisition and instance availability; preserve existing model binding.
- **B06-06 (open): Owned Comfy sampling previews.** Expose bounded live preview/progress tied to the exact operation, with cancellation/subscription cleanup and unchanged final-artifact import.
- **B06-07 (open): Comfy workflow GPU placement policy.** Adapt donor typed saved/per-run single/auto/manual placement with eligible/primary GPUs, per-device headroom, overrides, require_all and CPU rules. Analyze exact graph host-weight/offload/GPU fit and apply a valid plan at submit; retain existing nodes and broker ownership. Component routing is not model sharding.

### B07 - Video Editor

- **B07-01 (open): Hardware video encoding.** Probe effective encoders, expose compatible GPU selection, resource ownership and explicit CPU fallback. Qualify one available encoder and fallback.
- **B07-02 (open): Existing donor project import and relink.** Import bounded existing projects into CAS, report missing assets, relink with revision/conflict protection and preserve originals.
- **B07-06 (open): Contextual timeline Speech batch.** Select clips/track/all, apply project overrides, synthesize with resumable per-item results, cancel/retry and revision-safe audio/caption placement.
- **B07-07 (open): Editor storage categories and quotas.** Map cache/intermediate/orphan/incomplete-install/trash/log/export/WebView categories to owners with safe plan/execute, active-reference protection and reclaim estimates.
- **B07-08 (open): Hosted image/video provider facade.** Adapt configured media credentials, current provider capabilities, inputs, bounded jobs/poll/cancel and CAS results; CLI subscriptions are not media API credentials.

### B08 - Media, audio and visible usability

- **B08-01 (open): Media cold/detail latency.** Trace one cold/detail request, repair the demonstrated cause and verify responsiveness; do not assume indexing is the cause.
- **B08-03 (open): Media viewer and filter parity.** Resolve exact zoom/pan/rotation/frame-step/rate/PiP and filter/list-selection differences, keeping browser capability gating visible.
- **B08-05 (open): Video properties and procedural audio controls.** Finish exact effective property/recipe/default/visibility comparison and implement only confirmed useful gaps; preserve 41 effects and existing beat limits.
- **B08-06 (open): Long-form multi-segment audio composition.** Adapt ordered trimmed/gained audio segments, triangular crossfades, sample rate/bit depth and optional master loudness through verified CAS inputs and one durable cancellable CPU operation. Reuse shared FFmpeg and artifact authorities; do not introduce arbitrary path/URL access.

### B09 - Qualification and measured performance

- **B09-01 (open): Per-library and model capability evidence.** Reconcile library/install/weights/load/inference/output/cleanup per intended capability; retain existing successes and explicit gated/resource blockers. Do not download every model.
- **B09-02 (open): HF gated access and interruption recovery.** Use latest recorded evidence for token authorization, protected downloads and interruption/resume; check only unresolved cases.
- **B09-03 (open): Legacy harness recovery and portability residuals.** Resolve each still-open legacy acceptance using latest evidence; keep cold start, role fit, introspection, backup/restore and crash recovery distinct.
- **B09-04 (open): Known-suite baseline failures.** Classify retained failures as stale test, environment, timing or product regression; repair relevant product defects without repeating unchanged broad suites.
- **B09-05 (open): Conversation replay and remaining performance findings.** Rank the 18 original performance findings by measured impact; investigate F15 conversation replay growth without weakening durable verification or doing fourteen speculative refactors.
- **B09-06 (open): QEMU fallback deadline.** Record a supported, verifiable bounded deadline fix or explicit unused-backend limitation; never call it repaired from a compile-only check.
- **B09-07 (open): POSIX-only native finding.** Keep audit F22 separate from Windows fixes and qualify on a supported target before claiming closure.

### B10 - Combined delivery

- **B10-01 (open): Review and deliver Claude audit source fixes.** Keep the reviewed 33 production files, eight native files and reported scoped tests tied to exact source identity. Do not revert native safety fixes to obtain a faster delivery.
- **B10-02 (open): Native link, tests and startup.** Link the modified Windows host, run relevant native tests and verify startup/shutdown at the next real delivery; compile checks alone do not close it.
- **B10-03 (open): Combined build and activation.** Freeze one coherent required source batch, verify component identities, build once and record exact activation result without replaying completed transactions.
- **B10-04 (open): Targeted installed acceptance and final handoff.** Verify changed manual/tool paths and affected UI screenshots, preserve existing data, record installed identity and resource cleanup, then update each delivered item and checkpoint.

## 7. Sensible next work after review/resume

1. Remaining Comfy workflow layer: B06-06 bounded operation-owned previews; B06-04 requirements/acquisition; B06-03 supervised extension lifecycle; B06-07 graph GPU placement. Reuse ownership, reservations and exact model bindings. Do not blindly proxy the donor unrestricted Manager or 64 MiB preview socket.
2. B08-03 media filters/viewer and B08-01 observed cold-load/audit latency. Existing player already has zoom/rotate/rate/frame/PiP; missing pan/bounds and exact source/prompt/date/sort filters are recorded. Trace one actual request before choosing a performance architecture.
3. Continue other exact B03/B07/B08 closures by dependency. B09 qualifies weighted/runtime behavior; B10 freezes the combined source, builds once, runs required native checks and delivers. Do not substitute source fixtures for these.

Recon only, no partial patch: Comfy preview currently has no public websocket client dependency in pyproject. Donor proxies a 64 MiB websocket; AR should bound exact-operation previews and clean subscriptions without weakening final CAS imports. Existing Comfy progress polling and lifecycle remain. No preview implementation was started.

## 8. Tests and UI evidence at pause

- C042: 16 Python API/runtime cases, one JS case, lint and native source image/mask UI. C043:five JS cases, no-overlap/draft/edit/bypass checks and four screenshots. C044: 64 existing workspace cases + three new diff/snippet/draft cases, served module graph, real backend blank-template validation, lint and full source editor native workflow/screenshots.
- Last checker: `python artifacts/maintenance/four-donor-source-truth-20260926/validate_work.py` passed: 107 items,44 receipts,75 closed/2 in_progress/30 open, all links/receipt chains checked. It is a ledger validator, not a product test suite.
- Current targeted tests: `tests/foundation/test_comfy_api.py`, `tests/foundation/test_comfy_workflow_runtime.py`, `tests/ui/comfy-input-artifacts.test.mjs`, `tests/ui/audio-effect-chain.test.mjs`, `tests/ui/finish-workspace.test.mjs`, `tests/ui/vme-json-studio.test.mjs`, `tests/ui/project-workspaces.test.mjs`, and `tests/foundation/test_served_ui.py::test_browser_module_dependency_graph_is_served`. Do not rerun unchanged passing suites by default.
- Screenshot/script directories: `artifacts/maintenance/four-donor-b06-inputs-20260926/`, `four-donor-b08-layout-effects-20260926/`, `four-donor-b07-json-20260927/` (all under artifacts/maintenance). Earlier receipts link corresponding native evidence.

## 9. Runtime / safe continuation

At pause Windows process inventory: AgentRocko guardian PID 27056, native Runtime PID 13476, WebView root PID 28900 and its children. These were already running; left open. Native URL `http://localhost:10190/#/create/audio`, WebView CDP `http://127.0.0.1:9229`. All temporary source frames/routes removed; feature storage backed up/restored. No active helper, model test, build/download command or subagent remains from this checkpoint. Installed backend continues under the app; stopping work is not an app shutdown request.

Native UI fallback uses Python Playwright connect_over_cdp, selecting the existing 10190 page. Never call browser.close() on the connected app. Source preview mounts an isolated temporary iframe and routes its JS/CSS from source; fixture transport avoids real effects. Finally remove routes/frame and restore storage/URL. If screenshot times out, check whether native window is minimized (it happened); restoring it solved that. Keep computer-use skill instructions in force.

Environment: Windows PowerShell, Python 3.13, Node 24. Scripts should use UTF-8 explicitly. PowerShell piping literal Unicode into Python can corrupt it; use ASCII or Unicode escapes. No Unix recursive-delete emulation. Avoid rg wildcard path arguments; use directory plus -g. Distinguish command output failures from a later command returning exit 0.

## 10. Verified reference index

- [2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
- [docs/reports/audits/2026-09-26-four-donor/WORK-BLOCKS.md](docs/reports/audits/2026-09-26-four-donor/WORK-BLOCKS.md)
- [docs/reports/audits/2026-09-26-four-donor/COMPLETION-LOG.md](docs/reports/audits/2026-09-26-four-donor/COMPLETION-LOG.md)
- [docs/reports/audits/2026-09-26-four-donor/work-ledger.json](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)
- [docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md)
- [docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md](docs/reports/audits/2026-09-26-four-donor/FEATURE-COMPARISON.md)
- [docs/reports/audits/2026-09-26-four-donor/API-AND-CONTROL-REVIEW.md](docs/reports/audits/2026-09-26-four-donor/API-AND-CONTROL-REVIEW.md)
- [docs/reports/audits/2026-09-26-four-donor/COMPARISON-FINDINGS.md](docs/reports/audits/2026-09-26-four-donor/COMPARISON-FINDINGS.md)
- [CURRENT-USER-DIRECTIVES.md](CURRENT-USER-DIRECTIVES.md)
- [START-HERE-FULL-BUILD.md](START-HERE-FULL-BUILD.md)
- [CURRENT-ACCEPTANCE-PLAN.md](CURRENT-ACCEPTANCE-PLAN.md)
- [HARNESS-MASTER-OVERVIEW.md](HARNESS-MASTER-OVERVIEW.md)
- [TQ-BASELINE-AND-AR-ACCEPTANCE.md](TQ-BASELINE-AND-AR-ACCEPTANCE.md)
- [2026-09-06-OVERALL-READINESS-SCORECARD.md](2026-09-06-OVERALL-READINESS-SCORECARD.md)
- [2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md](2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md)
- [2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md](2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md)
- [2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md](2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md)
- [2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md](2026-09-26-PORT19-CLAUDE-AUDIT2-HANDOFF.md)
- [2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md](2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md)
- [2026-09-26-PORT19-FINAL-DELIVERY.md](2026-09-26-PORT19-FINAL-DELIVERY.md)
- [2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md)
- [01-TQ_Server.md](01-TQ_Server.md)
- [02-tts_server.md](02-tts_server.md)
- [03-video-maker-editor.md](03-video-maker-editor.md)
- [04-Omni_Studio.md](04-Omni_Studio.md)
- [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md)
- [artifacts/maintenance/four-donor-source-truth-20260926/render_work.py](artifacts/maintenance/four-donor-source-truth-20260926/render_work.py)
- [artifacts/maintenance/four-donor-source-truth-20260926/validate_work.py](artifacts/maintenance/four-donor-source-truth-20260926/validate_work.py)
- [artifacts/maintenance/four-donor-source-truth-20260926/validate_reconciliation.py](artifacts/maintenance/four-donor-source-truth-20260926/validate_reconciliation.py)

Additional machine-readable pause inventory: [pause-summary.json](artifacts/maintenance/four-donor-50pct-handoff-20260927/pause-summary.json). All listed reference paths verified at handoff creation. Source-before hashes and per-receipt after hashes live in the ledger/artifact directories, preserving review provenance.

No further implementation is authorized by this checkpoint itself. The user requested this pause for Claude to inspect the remainder.
