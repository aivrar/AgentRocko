> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

**PORT19 independent review of Claude's Grok audit fixes, 2026-09-26 (source-only).** Reviewed 31 changed production files against saved originals; 14 focused Python and 45 focused UI checks passed independently. Five review items remain OPEN: CR1 reverb rounded-key collisions make eviction change output; CR2 expiry of a disconnected OAuth account raises; CR3 log-monitor thread-start failure escapes best-effort cleanup; CR4 QEMU blocking reads precede its deadline; CR5 native tail framing assumes WSL newline trimming. CR1-CR3 have executable reproductions; CR4-CR5 are static inactive-fallback findings, not active-WSL failures. These qualify Claude's closure counts, not five new donor features. No production source edits, builds, activation, restarts or downloads in this review; audit fixes are still absent from the active image. Existing measured Media/audit latency and placement-layout findings stay open. Exact findings, evidence and next bounded steps: [independent review](2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md), [updated handoff](2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md).

**PORT19 combined delivery + representative Omni acceptance completed, 2026-09-26.** One image build, three qualification profiles and retained-state activation passed. Native Export/Storage cleanup panels passed with screenshots. Stable Audio Lab verified install, RTX 3090 model load, one 3-second generation and clean worker stop passed; artifact hash/audio structure verified. This is one variant/mode, not blanket Omni or full-scorecard completion. New observed follow-ups remain: Media request/audit latency and overlapping worker-placement labels; low-step PCM-limit measurements are recorded without a quality claim. Claude owns the external source audit; no concurrent production edits or second build were made. Evidence and next boundary: [final delivery](2026-09-26-PORT19-FINAL-DELIVERY.md), [installed findings for Claude](2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md).

**PORT19 installed follow-up, 2026-09-26.** New image activation and exact restored component-state verification passed. Native Export/Storage cleanup panels passed with screenshots and a non-mutating protected-media preview. Initial library load and selected-item details hit timeouts; artifact observability/audit events show multi-second overhead. This remains open for Claude?s source audit, with measured evidence in [2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md](2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md). Representative Audio Lab verified download is underway; no weighted execution is claimed.

**PORT19 combined image fully qualified and activated, 2026-09-26; installed UI acceptance in progress.** Fixed the obsolete qualified-base source size limit (the verified wheel/browser bundle now exceeds 512 MiB); finite 1 GiB limit and early size rejection are tested. Frozen the reviewed donor batch and successfully prepared the 22-definition catalog transition using copied state. Python locks and native sources are unchanged. One qualified-base image build passed in 31.1 minutes, and Fresh/Relocated/Mixed qualification all passed. Catalog adoption passed at revision 40; replacement preparation, registration and arming passed, and the one retained-state activation completed in 171.7 minutes. Exact build readiness and restored installed-state hash passed. First Media Library load timed out after startup; one follow-up returned HTTP 200 in 4.988 seconds. This latency observation remains recorded for follow-up. No model download has occurred. Installed panel acceptance and representative Omni activation remain open. Exact findings, tests, inputs and continuation: [2026-09-26-PORT19-FINAL-DELIVERY.md](2026-09-26-PORT19-FINAL-DELIVERY.md).

**PORT19-08/12/15 archive/lifecycle follow-up review, 2026-09-26 (source-only).** Reviewed Claude report sections 4-6 and preserved all four approved scope decisions. Repaired Comfy process-generation checks, cancellable ZIP verification, ZIP timestamp bounds, retention ID preflight, unbounded preview row materialization and incomplete protected counts, stale cleanup controls/messages, and manual export-size/name controls with stricter client truth checks. Corrected stale Omni ZIP/retention ledger wording; status remains partial for installed acceptance. 67 distinct targeted checks pass. Full source app now exercises real UI-session/CSRF ingress to export/download/verify a ZIP and preview/confirm exact reference-safe cleanup; 1441/900/480 screenshots pass with no page errors/overflow. Media source-browser acceptance is complete, while installed smoke and final combined delivery remain pending. No build, activation, model download or installed-state change. Complete findings/reference index and continuation boundary: [2026-09-26-PORT19-POST-CLAUDE-REVIEW.md](2026-09-26-PORT19-POST-CLAUDE-REVIEW.md).

**Port decisions, 2026-09-26 (user-approved Claude recommendations).** Workspace preview is intentionally rejected (no npm dev servers or extra listeners; TQ ledger updated, pins re-run). Retention stays reference-safe for generated outputs. RIFE/AI upscaling declined (CPU minterpolate and Lanczos/HQ scaling remain). AR's permission-scoped memory model is kept (decisions recorded on the memory records). Remaining source backlog from these items is closed; what remains is installed acceptance (incl. Media Library Export/Storage cleanup UI), PORT19-06 Omni activation, and the final combined build/qualification/activation. Details: [Claude report §5.4](2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md).

**PORT19-08/12 + Omni archive, Claude 2026-09-26 (source-only).** Comfy `forget_history` (exact upstream history for finished, cleaned-up owned runs; AR record stays the archive) and `free_memory` (idle AR-dedicated instance only) with UI; fixed a real cancellation defect (bundled ComfyUI answers POST /queue, /interrupt, /history, /free with an empty 200 body; AR parsed JSON and reported failure after the effect; interrupt now names the exact prompt). Omni output archive adapted as `artifacts.manage` `export_bundle` (verified ZIP artifact) and preview-first `retention_preview`/`retention_apply` (never referenced/pinned/lineage-parent media), with Media Library Export selected and Storage cleanup. Tests pass; Media Library panels still need an installed/browser check. Open user decisions: workspace preview (no npm in AR) and whether retention may release operation-owned output references. Details: [Claude report §5](2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md).

**PORT19-08/12/15/26 Comfy queue controls, 2026-09-26 (source-only).** Added bounded queue observation (one snapshot per instance for 1-25 explicit AR runs), pending-only removal, and Check queue/Clear pending/Cancel listed UI controls. Pending removal never interrupts running work; start/finish races are skipped without resource/input cleanup or output import, and lost replies remain uncertain. Fixed recursive queue identity parsing and ordinary cancellation falsely succeeding when a pending job started during deletion. Seven new behavioral cases, five existing execution/batch regressions, 53 UI/client checks and ten contract/index checks pass. Real-service source UI checks at 1441/900/480 pass with screenshots, no errors/overflow and no global interrupts; duplicate cancellation controls removed. Donor global selection is adapted to the visible/selected owned scope, not wildcard cancellation or whole-history discovery. Upstream history cleanup/model unloading and installed qualification remain open; donor record stays partial. No build, activation or model work. Current checkpoint: [2026-09-26-PORT19-COMFY-QUEUE.md](2026-09-26-PORT19-COMFY-QUEUE.md).

**PORT19-08/12/15/26 Comfy bounded waiting, 2026-09-26 (source-only).** Ported donor wait_job as comfy.workflows wait over exact AR-owned operations, with 1-600s waits, 0.5-10s polling, cancellable deadline-bound HTTP, bounded responses, process-generation/revision checks and old-runtime history/queue fallback. Wait neither writes run state nor imports outputs; the separate refresh/Collect outputs action handles persistence. UI adds Stop waiting, timing choices and retained Last observed feedback. Fixed explicit failure evidence being masked by a contradictory completed flag. Eight new behavioral Python cases, three existing runtime regressions, three API checks, seven donor-index checks and 51 UI/client checks pass; real-service source browser checks pass at 1441/900/480 with screenshots, zero errors/overflow and one submission. No build, activation, model work or installed/native acceptance. The donor record stays partial for queue selection/history cleanup/model unloading; other backlog remains open. Current checkpoint: [2026-09-26-PORT19-COMFY-WAIT.md](2026-09-26-PORT19-COMFY-WAIT.md).

**PORT19-10 analyzed beat editing, 2026-09-26 (source-only).** Beat tools now select BPM grid or a verified analyzed audio-clip/audio-track source. Minimum strength and timing shift expose the donor trigger adjustments for grid and analyzed sources. All four tools use qualified, trim/offset-aligned timeline markers; the new bounded service read verifies artifact lineage/integrity and project concurrency before/after projection. UI and client reject stale or incomplete marker data; collisions merge deterministically and empty maps never fall back to BPM. Four new behavioral tests plus 37 existing VME service checks pass; 23 distinct beat/client JS checks and Ruff pass. A source browser using the real VME service confirms suggestions, snap, revision invalidation, split and undo, with zero errors and an inspected screenshot. No image build, activation, installed/native claim or model work. This supersedes the analyzed-editing-open wording below. RIFE/AI upscale, owned workspace preview, Comfy lifecycle/queue/wait, Omni archive export/retention and final installed qualification remain open. Details/evidence: [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md).

**PORT19-10 CPU frame interpolation, 2026-09-26 (source-only).** Continued the review batch with the donor FFmpeg minterpolate path, now selectable as Motion interpolation (CPU) in Command > Set Output. Auto stays off. Known lower-FPS video gets motion-compensated frames; images/already-fast video use ordinary FPS conversion; unknown FPS is rejected. End padding/trim preserves the tail. The governed render request reserves source-sized interpolation buffers and retains existing admission/cancellation/thread limits. Ten focused output/compiler checks include real FFmpeg frame-count/pixel/tail validation and buffer budgeting; one existing render runtime integration, 67 project/creator UI checks, Ruff and a real source UI selector-to-command screenshot check pass. Guided selects received exact accessible labels. No model downloads, image build, activation or native installed claim. Supersedes the minterpolate-open wording immediately below; analyzed beat editing, RIFE/AI upscale and wider backlog remain open. Detailed evidence: [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md).

**PORT19-10 editor review and group dragging, 2026-09-26 (source-only).** Reviewed Claude's latest text/motion/media/beat/effect/edit-mode additions. Fixed indexed clip undo (including layer/media cascades), order-dependent Insert placement, stationary-drop side effects, split minimum mismatch, locked-layer text placement, short animation bounds, stale media-duration identity/cache cleanup, reentrant metadata-probe cleanup, busy drag controls, and montage source/timeline bounds. Added atomic group dragging with preserved offsets, layer/type/lock validation, shared single/group edit modes, and gap-preserving Overwrite. 47 distinct targeted UI checks and 61 editor service checks pass; source browser clickthrough including group drag/undo passes with screenshots and no errors. No full-suite rerun, image build, activation, download or installed/native acceptance. Review/evidence/resume detail: [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md).

**Remaining editor boundary.** Beat tools still use BPM grids; connecting verified analyzed maps is open. RIFE/AI upscale remain open. Correct the previous blanket download blocker: the donor FFmpeg minterpolate path needs no neural weights, but still needs bounded AR compiler/runtime integration and qualification. Wider workspace preview ownership/lifecycle, Comfy wait/queue/lifecycle, Omni archive export/retention and final installed acceptance remain open. The latest editor batch does not claim four-donor completion or change the source-ledger percentages/counts.

**Continuation boundary, 2026-09-25.** Current changes are source-only. Canvas dispatch/approval preservation, Comfy selected-run cancellation, image validation and generated API contracts have passed their focused checks; Comfy source UI screenshots cover 1441/900/480 px. The pytest lastfailed cache still lists two obsolete VME test IDs that no longer exist (echo budget and keyed fadeblack); current tests are named test_echo_transition_preroll_is_rejected_before_unbudgeted_filters and test_keyed_color_fades_change_subject_without_covering_lower_track. Do not treat stale cache entries as new failures or rerun unchanged renders for them. The old LM Studio rejection entry is separate. Next substantive donor gap inspected: workspace_preview_start/status/stop in retained tools/browser_tools.py:2604 onward starts an existing package.json script, caps initial/status waits to 25 seconds, binds the exact ready loopback URL, and stops the preview on turn close. AR still needs that ownership/lifecycle/browser-navigation composition; resource_governed_native_process.py provides the existing broker/containment execution base, but no preview authority was added in this batch. Do not substitute an unmanaged HTTP process. Also retain Comfy wait/queue-selection/lifecycle reconciliation and Omni archive-export/retention gaps. No final packaging, activation, installed UI verification, GPU load or download has occurred.

**PORT19-12/24/26 image metadata validation, 2026-09-25 (source-only).** Added artifacts.read image_validate over the existing exact artifact GET route. It verifies CAS integrity, the donor 20 MiB bound, and PNG/JPEG/GIF/WebP/BMP signatures; it returns only identity/type/size, never base64 or host paths. Exact donor review corrects the old ledger claim that this utility decoded images/reported dimensions; the deprecated read_image_as_base64 is the same metadata-only behavior. Media Library Check image uses this service for supported bounded images; other files retain Verify integrity. Starting a new verification clears the old success badge. Focused spoofed PNG/WebP, oversized-before-I/O, corruption and client-contract checks passed. The initial guessed client route was rejected by generated-API validation and corrected to the existing identity route; an authenticated HTTP regression now exercises that exact path. API contracts and ledger pins regenerated. Current TQ source totals: 31 composed +148 conditional =179 equivalents, 121 partial, five deferred/out-of-scope missing. This is source transfer, not installed acceptance or a completion percentage. Evidence: tests/foundation/test_image_artifact_validation.py, tests/ui/artifact-client.test.mjs; artifacts/maintenance/port19-image-check/ledger-update.json. Media UI/native screenshot acceptance remains for final coherent delivery; no image build, activation or model load occurred.

**PORT19-08/12/15/26 Comfy batch cancellation, 2026-09-25 (source-only).** Added cancel_batch for 1-25 explicit distinct AR operation IDs, validating every identity before effects and retaining exact prompt/process-generation fencing. Each selected run returns its operation or error; a failed cancellation does not hide successful siblings. Saved runs now has selection checkboxes, terminal-state disabling and inline per-run outcomes. Foreign/missing/duplicate/excessive identities, refusal to interrupt sibling work, successful queued cancellation, unselected preservation and terminal replay are covered by three focused runtime/API checks; 14 Comfy client checks pass. Source Chromium screenshots at 1441/900/480 verify two selected IDs, partial-failure feedback, terminal disabling, unselected preservation, paging and no overflow/page errors. A grid keeps long run names aligned with their checkbox. Effect remains approval-required; API examples expose the new action. Evidence: tests/foundation/test_comfy_batch_cancel.py; artifacts/maintenance/port19-comfy-batch/{source-comfy-batch-check.json,source-comfy-batch-*.png,ledger-update.json}. Ruff found only the already-known E731 at comfy_application_services.py:187. No native start, model work, build or activation. The Comfy execution ledger stays partial for the explicitly listed remaining semantics.

**PORT19-24/26 Canvas integration finalized, 2026-09-25 (source-only).** Supersedes the experimental split-tool note below: the existing application.canvases.manage tool identity and effect approval remain unchanged. Draft compilation/preview now uses canvases.read through POST /api/v1/canvases/preview (UI) or the model read tool; mutation actions are rejected there. Real service dispatch exposed immutable nested mappings/tuples that direct handler fixtures missed; the bounded shared compiler now normalizes those forms after size/depth checks. Ten compiler/Canvas checks and one authenticated HTTP/read-scope regression passed. API contracts and donor-index catalog hashes are regenerated. No deployment or native acceptance is claimed.

**PORT19-24/26 registration integration correction, 2026-09-25 (source-only).** The new Canvas read/write tool split initially retained mutation action apply as its default. A real mediated-registry test rejected that policy before deployment; default now points to read-only manifest.compile. The regression test proves the read tool cannot dispatch create/apply/transition. Constructed the entire current mediated catalog successfully (126 tools across 60 capabilities) without invoking any handler, process or model. Browser action dispatch also now rejects non-text actions explicitly before set membership, returning a bounded request error rather than a Python type failure. Existing images remain untouched.

**PORT19-01/23/24 memory ledger reconciliation, 2026-09-25 (existing implementation/evidence; no new memory code).** Exact donor memory_tools review and current capsule_memory/orchestrator services confirm eight formerly partial records already have typed AR equivalents: knowledge save/list, archival note save, episode save/search, and block read/get/list. Existing source333?338 permission, revision, quota, episode, model-tool and native UI evidence is retained rather than rerun. Replaced the stale claim that no model-callable memory mutation exists. Kept real remaining differences explicit: embedding/meaning-based ranking, block-specific description/size/keeper semantics, and shared global namespace/all-agent summary versus AR's explicit capsule grants. The four-donor endpoint directory's sole stated gap was out-of-scope Media Buddy; that record now reflects actual in-scope coverage. Nine partial records -> conditional; current TQ source totals: 31 composed, 146 conditional (177 equivalents), 123 partial, five deferred/out-of-scope missing, 43 intentional retirements/rejections, one implementation-only. This is semantic reconciliation, not nine newly built features or a completion percentage. Evidence: docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md; tests/foundation/test_{capsule_memory,memory_metadata,memory_episodes}.py; artifacts/maintenance/port19-memory-reconciliation/ledger-update.json. Older report A337-03 claiming missing checkpoint prepare/compare/review UI is also stale: current ui/workspace-checkpoints.js exposes all three; do not implement them again. General project preview-server authority remains a separate partial gap.

**PORT19-08/12/15/26 Comfy saved-run history, 2026-09-25 (source-only).** Added comfy.workflows history through the existing durable operation store, bounded to 10 rows by default/25 maximum with keyset paging. It returns normalized observations without contacting, starting or replaying the private Comfy runtime. Restarted unconfirmed work stays indeterminate until explicitly refreshed. Workflows > Saved runs can reopen a prior run, open saved Media output, read events, refresh or use the existing exact cancel control. Terminal runs disable Cancel. A persisted-run test with the private server closed passes; 27 related UI checks pass. Real source screenshots at 1441/900/480 px exposed long-ID overflow in the new run button; wrapping was fixed and the same bounded UI check passed with no overflow/page errors, correct paging and output handoff. Evidence: tests/foundation/test_comfy_history.py; artifacts/maintenance/port19-ace-ranked/{source-comfy-history-check.json,source-comfy-history-*.png,comfy-history-ledger.json}. Ruff reports only the pre-existing unrelated E731 at comfy_application_services.py:187; no speculative cleanup performed. No native/image/inference work. Comfy batch cancellation and upstream cleanup/model-lifecycle equivalence remain explicitly partial.

**PORT19-01/12/24/26 typed browser and Canvas draft validation, 2026-09-25 (source-only).** Four retained donor compile/preview utilities now use one small shared module backed by the existing JSON Schema library. browser.control plan.compile/plan.preview and canvases.manage manifest.compile/manifest.preview validate closed typed drafts, insert valid declared optional defaults, and return canonical input/schema/payload digests with an optional bounded diff. They neither execute nor publish; schema validity is not authority. Finite fractional/negative controls are admitted for AR geometry; external schema references, regex patterns, unknown keywords, excessive depth/count/bytes and nonfinite values are refused. Post-default validation catches enum conflicts. Manual controls are in collapsed Canvas Browser tools > Plan validation, with Browser/Canvas selection and stale-result clearing. Canvas create/apply/transition remain effect-gated. Nine focused compiler/Canvas checks, three permission-projection checks, five Canvas UI checks, source controls in real isolated Chromium and Ruff pass. No image build, model work or installed/native claim. Evidence: src/agent_rocko/typed_artifact_plans.py; tests/foundation/test_browser_plan_compile.py; artifacts/maintenance/port19-browser-extras/{plan-ledger-update.json,canvas-plan-ledger-update.json,observation-check.json,source-plan-480.png}. TQ source disposition: 31 composed + 137 conditional = 168 composed equivalents, 132 partial, five deferred/out-of-scope missing, 43 intentionally retired/rejected, one implementation-only. Counts measure uneven semantic records, not app completion percentages. Next: continue genuine remaining partial equivalents (Comfy management/execution and ordinary project preview/creative flows need exact reconciliation); generated/true-mixed beat waveforms remain an explicit AR enhancement beyond the donor first-clip fallback. Keep final build/qualification/activation deferred until the source scope is complete; no repeated successful weighted trials.

**PORT19-01/12/26 historical browser observations and layout inspection, 2026-09-25 (source-only).** Added snapshot.save/load/list through the existing browser service and artifact store, plus bounded layout.inspect adapted from TQ. Saved observations are owner-scoped, persist across session/store restart, and omit input values, URL queries and reusable click refs; loading never changes the live page. Layout inspection exposes geometry/fixed computed styles for at most 12 selectors and four matches each, with no arbitrary script input. Collapsed Canvas controls expose both features. Three new service/persistence/bounds checks, ten existing browser extras checks, five Canvas checks and real isolated Chromium geometry/selector/error cases pass. Inspected source screenshots at 900/480 px, no overflow or page errors. TQ partial 139 -> 136; composed/conditional equivalents 161 -> 164, with the same five explicitly deferred/out-of-scope missing records. Evidence: artifacts/maintenance/port19-browser-extras/{observation-check.json,source-observations-*.png,observation-ledger-update.json}. No installed/native qualification, image build or model work. ACE ranked UI integration also corrected the strict client response contract and verifies exact scorer identity; eight Omni client checks pass, and real source workspace screenshots at 1441/900/480 px show visible candidate/scorer controls and disable generation for an unloaded scorer. Evidence: artifacts/maintenance/port19-ace-ranked/{source-ui-check.json,source-ranked-*.png}. Remaining work continues against genuine partial equivalents; unchanged successful tests/builds are not being repeated.

**PORT19-06/12 ACE-Step ranked generation, 2026-09-25 (source-only).** Reconciliation of the partial Omni audio record found one concrete missing donor path: ACE candidate generation followed by CLAP ranking on a separate Audio Lab worker. AR now composes this through its existing ranked-operation persistence, candidate artifacts, progress, recovery and cancellation, with an explicit loaded-scorer dropdown. Both workers are locked in deterministic order under one deadline; partial acquisition releases all locks, and cancellation reaches either active worker. Candidate generation remains sequential to bound VRAM. Seven focused ACE/worker-session checks, 21 related UI checks, eight engine-catalog checks and the additional ambiguous-score recovery case passed; nine existing ranked/schema checks passed before the final schema-label-only change. The recovery fixture initially supplied an unsupported engine_id to the existing operation-only recover contract; corrected the fixture, not the API. No weights downloaded, GPU inference, image rebuild or native acceptance is claimed. New source: tests/foundation/test_omni_ace_ranked.py; adapted omni_application_services.py, omni_generic_generation.py, omni_private_worker.py, ui/creative-workspaces.js and config/product/omni-engines.json. Older ledger wording that all ranking/scoring/inpainting/cover/sampler functions are absent is stale; the remaining exact action matrix is being reconciled before changing that partial disposition.

**PORT19-10 keyed transition composition, 2026-09-25 (source-only).** Removed the AR-only rejection of key_color clips in paired transitions. Standard premultiply/xfade/unpremultiply filters preserve the key mask and avoid dark fringes; black/white midpoint fades stay inside that mask, and non-normal blending carries the transition alpha. Four actual FFmpeg pixel regressions verify normal/screen crossfade, black/white midpoint colors and lower-layer visibility; 64 neighboring key-color/transition compiler checks pass. The first fixture used a donor-clamped 1.0s transition and therefore sampled away from its true midpoint; corrected the fixture to an unclamped, frame-aligned 0.5s interval rather than loosening pixel tolerances. No image rebuild or native installed claim. Changed source: src/agent_rocko/vme_ffmpeg_compiler.py; regression tests: tests/foundation/test_vme_keyed_transitions.py and test_vme_ffmpeg_compiler.py. Browser ledger/source checks also passed: 49 ledger/index/mediation tests and the targeted current self-awareness count (161 TQ composed/conditional equivalents). Remaining partial ledger records still need reconciliation against current implementations; for example Omni ranking/scoring exists despite older partial wording. Next: reconcile material partial equivalents, then implement genuine remaining gaps without treating donor aliases or intentionally excluded behavior as missing features.

**Browser port continuation, 2026-09-25 (source verified; not installed).** Added bounded explicit downloads, redacted HAR and Playwright trace exports, immutable owner-scoped HAR recipes (derive/list/get/preview), and collapsed manual Canvas controls for these plus existing upload/device/journal/route/codegen features. Real isolated Chromium verified capture redaction, exact downloaded bytes, oversize rejection, restored download prohibition and temporary-file cleanup. Source screenshots at 1441/900/480 px show no overflow or page errors; recipe edits remove stale URL previews. Meaningful service regressions cover ownership, stale references, exact parameters and persistence. Fixed failed-upload reference invalidation and portable default upload filenames. Ledger missing count 13 -> 5 (8 conditionally composed source equivalents); installed acceptance remains pending final coherent delivery, not complete production qualification. Evidence: artifacts/maintenance/port19-browser-extras/{capture-check.json,source-tools-check.json,source-tools-*.png,ledger-update.json}; tests/foundation/test_browser_{capture,recipes,control_extras}.py. VME live-preview integration remains source verified in artifacts/maintenance/port19-vme-live-preview/. No image rebuild, activation, model download or native app start was performed. Continue remaining VME/scorecard gaps, then one final build/qualification/activation. Saved recipes do not auto-execute; login/signup and Media Buddy remain deferred/out of this four-donor scope.

**PORT19-10/11/15 live-preview integration, 2026-09-25 (source-only).** The previously unbound donor player is now imported by the Video Editor, registered in served assets, mapped to immutable media artifacts and the existing server render contract, and offered as Timeline alongside Source/Rendered. Playback owns its listeners, timers and animation loop; disposal releases video/audio sources, and inactive audio clips release decoder resources. Real source-browser checking caught donor metadata repair expanding explicit trims; AR now preserves saved clip timing. A transferred strict-mode directive also prevented module import and was removed. Focused project/preview tests pass 67/67; VME client checks passed 13/13. A real Chromium fixture plays across two clips, retains two one-second trims of a longer source, seeks to 1.5 seconds with matching displayed time, releases inactive audio, and proves disposed controls cannot restart playback. Inspected 1441/900 screenshots; no page errors or overflow. The actual served-UI loader includes both modules. No image build or installed/native acceptance is claimed. Evidence: `artifacts/maintenance/port19-vme-live-preview/{source-preview-check.json,source-preview-1441.png,source-preview-900.png}`; `tests/ui/vme-live-preview.test.mjs`. Browser export/recipe work continues in source; general VME effects/layered final-render parity remains in the existing rows.

**Independent Claude-session extent review, 2026-09-25 (assessment only; no product changes or delivery).** Verified the handoff against the pre-takeover snapshot, current source, ledgers and saved receipts: 73 changed and 69 added files within the selected source/config/test roots, including 22 new managed-content pack definitions; all nine TTS and five Omni recorded merge hashes match. The current four-donor loader validates 412 records (72 composed, 141 conditional, 139 partial, 13 missing, 46 intentional retirements/rejections and one implementation-only). This is source disposition, not installed completion. **PORT19-10/11/15:** the newer 3,897-line `ui/vme-live-player.js` is unbound: no editor import/call or served-asset registration; the handoff omits it. New layer UI remains unaccepted in the native app. **PORT19-01/26:** browser upload is implemented with focused tests but still listed as missing; reconcile its record and stale web-research wording. **PORT19-26:** the handoff's latest scope includes trace/HAR, bounded downloads and saved recipes, contradicting its older optional-work list; retain these agreed items. **PORT19-12/15/26:** Canvas lacks dedicated controls for new browser extras. **PORT19-04/05/06:** pack definitions and import-only checks do not prove installed model workflows. **PORT19-24:** routing 2.37.0 loads at 63,941/65,536 bytes. Existing 36-row statuses are preserved; no duplicate tickets, rebuilds, model downloads or repeated test suites. Detailed evidence and remaining-work distinctions: [Claude-session extent review](docs/reports/audits/2026-09-25-PORT19-CLAUDE-EXTENT-REVIEW.md).

**Takeover progress — connector specialist, browser journal/codegen/upload, search freshness, donor audit repairs, 2026-09-25 (source only).** **Routing 2.37.0:** `worker.connector-observer` with `connectors.observe` and `connector.github-operations` (adapted TQ GitHub/mail/communications/readiness runbooks) on `operation.connector-observation.worker` / `operation.connector.github.worker`, read-only projection `application.connectors.invoke.observe` (35 projections); connector writes stay master/API approval-gated. TQ ledger missing 34 -> 13 (connector skills conditionally composed; profiles partial because the AR specialist is observation-only). **Browser:** the donor *action* journal (redacted password/OTP fills, role/name/nth locators) plus `codegen.export` (Playwright Python/JS/Gherkin artifact), approval-gated `journal.clear`, and artifact `upload` (1-4 artifacts, 32 MiB, real file-input check); verified with a real Chromium session. **web.search** adds day/week/month/year freshness via reviewed fixed-query targets (live-checked). **Donor audit reports:** TTS `CODE_AUDIT_FINDINGS.md` (F001-F141) — AR runs the donor gateway/worker as its private TTS engine, so the repairs were three-way merged (base = preserved donor source) into `engines/tts_server/server` keeping AR's content authority, VibeVoice artifacts and project assignment; inference never installs. Adapted donor suite in the AR distro 47 passed / 9 N/A (bridge, CLI, file-heuristic readiness); AR TTS suites 588/588 (same as before the merge). The same editor repairs (streaming peaks with tail, stereo renders, full-cut rejection, unique temp files, M4A) went into AR's shared `src/tts_audio_core` behind `media.audio`/VME waveforms. Omni report — AR carries only the worker/loaders/config; five files merged conflict-free (ACE LM device/reattach, Audio Lab bounds and explicit-zero controls, stream-abort ownership, MiniMax reset); gateway/Comfy/UI/CLI findings were checked against AR's own services (exact-identity cancel, live Comfy validation, containment-verified signals, lifecycle state machine) and do not apply. Evidence: `artifacts/maintenance/port19-{connector-specialist,browser-extras,tts-audit,omni-audit}/`, handoff `2026-09-25-PORT19-CLAUDE-SESSION-HANDOFF.md`.

**Takeover progress — TQ web search and browser extras, 2026-09-25 (source only).** **Web search:** new `src/agent_rocko/web_search.py` transfers the donor DuckDuckGo HTML parser behind AR's reviewed, pinned `MediatedWebRequestRunner` target (`html.duckduckgo.com` only, 2 MiB read cap); the tool `web.search` is approval-gated `external_effect`, returns only structured title/url/snippet results marked untrusted (raw HTML never reaches the model), unwraps DuckDuckGo redirect links, drops non-public/credentialed/script links, supports up to 5 `site:` domain filters, and reports a bot challenge instead of silently returning nothing. The target carries the donor's browser user agent because DuckDuckGo answers AR's default agent with an HTTP 202 challenge; every other reviewed target keeps `Agent-Rocko-bounded-web/1`. Freshness filters and other engines remain partial. **Browser extras:** `browser.control` gains `extract_html` (scripts/styles/inline handlers removed, byte-bounded, untrusted), a bounded console/request-failure `journal` that records origins only (never paths or queries), per-session `route.set` host blocking that can only narrow AR's navigation policy, and six reviewed Playwright device presets (`devices`, `session.open` with `device`). Reads (`devices`, `journal`) are read-only; page effects remain approval-gated. The four donor tab tools are intentionally retired (AR sessions stay single-page). TQ ledger: missing 44 -> 34; four-donor index basis re-derived (specialist read projections 34) and validated. Evidence: `tests/foundation/{test_web_search,test_browser_control_extras}.py`, `artifacts/maintenance/port19-browser-extras/`, `artifacts/maintenance/port19-connectors/ledger_tools.py`. Stale pinned counts refreshed in the ledger, index and orchestrator self-awareness/service-domain tests; the other orchestrator-fabric failures (routing policy 2.14 vs 2.36, mailbox, cancellation signature, self-build capsule) are older stale tests outside this work.

**Takeover progress — VME editing, TQ connectors, repairs, 2026-09-25 (source only).** Per the user's direction, long downloads/GPU trials are skipped; one final image will carry all ported code. The earlier content-pack image built successfully (`build/portable/AgentRocko-0.1.0-20260925-084639`, 3,439.7 s) but was deliberately not qualified/activated; Rocko was cleanly shut down with idle resources after the copied-state catalog review, and the user's donor HF token is stored in AR's encrypted Hub credential (status only recorded). **PORT19-10/15 Video Editor editing:** new `src/agent_rocko/ui/vme-timeline-edits.js` gives direct move, edge-trim handles, split at playhead (one compound command with renderer-exact keyframe boundary values), delete, frame/second nudge, snapping to clip edges/playhead (Alt disables), audio-clip waveforms from `media.audio` peaks, a known-source-length trim bound, and undo/redo built only from server-issued inverses anchored to the exact revision (history clears if the project changes elsewhere); keyboard shortcuts and a visible hint; 12 focused tests. **PORT19-26 TQ connectors:** donor adapters for GitHub, Gmail, Outlook, Discord, Telegram and X transferred (`src/agent_rocko/connectors/`, source hashes recorded); tokens use AR's encrypted vault (never in SQLite or responses); OAuth PKCE redirects return through the single ingress at `/api/connectors/oauth/callback` with constant-time single-use state; `connectors.manage` is local-UI only and `connectors.invoke` exposes 67 exact provider operations (40 read / 29 approval-gated effects), each account read-only by default; the donor GitHub workspace publisher is intentionally retired for AR's reviewed Git publication; Settings -> Intelligence -> Accounts panel added. TQ ledger: missing 114 -> 44 (69 conditionally composed, 1 retired); four-donor index re-derived and validated. **Repairs found by the full suite:** new UI modules were missing from the served-asset allowlist (would have broken the editor in-app); Python `write_text` had converted 15 LF files to CRLF (restored from byte comparison against the pre-takeover snapshot; helper scripts now force LF); first-run offer schema lacked `python_bundle`; racy Speech UI assertion; a date-bombed schedule test; 30+ stale expectations. Remaining full-suite failures on Windows are the pre-existing POSIX-only set. Evidence: `tests/ui/{vme-timeline-edits,connector-accounts}.test.mjs`, `tests/foundation/test_connector_application_services.py`, `artifacts/maintenance/port19-connectors/update_ledgers.py`, `artifacts/maintenance/port19-content-image/{build-result.json,native-shutdown.json,hf-credential.json}`.

**Takeover resumed — PORT19-04/05/06 batched content packs, 2026-09-25 (source only, nothing installed).** Resumed on the user's instruction to complete the four-donor port. Pre-work safety: full source snapshot outside the repo (`E:/AgentRocko-source-snapshots/ar-source-20260925-pre-takeover.tar.gz`, SHA-256 `3d24493d…4891401`) because only 47 of 471 source files are tracked in git. Verified the shared-dependency goal: 503 distinct packages across all `qualified-*-cp314.lock` files with zero version conflicts (one torch 2.13.0, transformers 5.15.1, numpy 2.4.6) and all 49 optional components mapped onto 11 shared groups. **Throughput decision:** because the source-only guard correctly refuses catalog identity changes, remaining model packs are authored together and delivered in one qualified image build instead of one ~3 h cycle per engine. `artifacts/maintenance/port19-content-batch/` surveys exact pinned Hub content read-only (LFS SHA-256 from metadata; small files downloaded and matched to Git blob SHA-1; no weights downloaded) and composes validator-accepted pack candidates in `candidate/` (not yet in `config/product`). **19 candidates:** tts.dia (incl. hashed DAC release asset), tts.qwen, tts.vibevoice, tts.higgs, tts.outetts, tts.voxtral, tts.orpheus, tts.bark, tts.xtts, omni.qwen-omni-3b, omni.qwen-omni-7b, omni.minicpm-o, omni.moshi, omni.anygpt, omni.moss-tts, omni.moss-sfx, omni.qwen3-omni, omni.nemotron-nano-omni, omni.minimax-music3. All 18 tts.qwen files are byte-identical to omni.qwen-omni-7b files, so CAS keeps one copy. Stable Audio Open 1.0 drops its unread duplicate native checkpoints (−10.3 GB). **Blocked:** tts.fish, tts.csm and omni.audio-lab need the user's HF token for a few gated small files; tts.vits needs exact archive-member acquisition (Coqui ships a zip). **Source fix:** standalone Omni engines, MOSS weights, Audio Lab and MiniMax still read donor `MODELS_DIR` paths; `engines/omni/server/config.py` now resolves each engine's atomically published pack view (ACE pattern) with legacy fallback; 10 new focused checks plus 54 Omni checks pass; Omni transfer/inventory digests re-recorded (including a pre-existing stale `ace_step_loaders.py` digest). **Linux runtime check** (stopped AR distro, offline, no GPU/weights; caches removed afterwards): pinned configs/processors/tokenizers and loader imports pass for bark, xtts, tts.qwen, qwen-omni-3b/7b, anygpt, qwen3-omni and nemotron (repo code imports); MiniCPM-o repo code imports `WHISPER_ATTENTION_CLASSES`, removed in Transformers 5 — a real adaptation item; Orpheus needs a rerun with its LFS `tokenizer.json`. Windows-host suite: 7,273 pass; failures are mostly POSIX-only (`getpgid`, `fcntl`, bubblewrap) plus 13 pre-existing stale expectations to fix before the next image. Evidence: `artifacts/maintenance/port19-content-batch/{survey.json,build-summary.json,linux-runtime-check.json,candidate/}`.

**Paused for assistant takeover, 2026-09-25.** The current planning table has 36 PORT19 rows: 12 Done, one Done (visible limits), four Open, 15 Verify and four Later. Latest installed image is `build-5ba51166c6f3051976f7dbf2d533c79e78cf6aea85ee9b91e1c4ca0378de13b5`; the subsequent browser-control source refresh is installed and native accepted. The newer scrollable-browser-preview edit in `canvas-workspace.js` and `app.css` is **source-only and not installed**. The user requested a full stop and takeover: Rocko was cleanly shut down with zero owned resources, no AR host process and no running AR WSL distro; no build, install, model, render or QA operation is in flight. Continue only after renewed instruction. Detailed state, rules, evidence and safe resume path: [2026-09-25-PORT19-DONOR-PORT-TAKEOVER.md](2026-09-25-PORT19-DONOR-PORT-TAKEOVER.md); clean stop receipt: `artifacts/maintenance/port19-takeover-20260925/clean-shutdown.json`.

**Current PORT19-06/10/15/28 accepted checkpoint, 2026-09-25.** The qualified route-and-blend image reached native Ready on exact build `build-c81d24ff320ce439a5096ff4d72c09009d72d1edbdb67755dc3f8c28bcf0b933` after one 6,461.918-second guarded launch. The guardian preserved all 90,011,392,000 retained-state bytes, verified its recovery image, imported the new rootfs and restored the state without replay. One reviewed ACE v1.5 core worker on `cuda:1` started and loaded with `bf16: true`; one five-second generation returned 200 and saved a hash-verified 5.12-second stereo 48 kHz WAV with nonzero samples (RMS 2866.1). The native Media player loaded that exact artifact for 5.12 seconds without error. One Unload and Stop released the worker; the broker then showed zero active resources, activities, processes and cleanup needs. The first read-only player QA script raced the Media route render after the WAV readback; a separate read-only continuation waited for the exact artifact and passed without repeating generation. Installed Video Editor showed all six clip blend modes; selecting Screen produced a 200 preview command with the saved project unchanged and no 1441 px overflow. The broad Omni/video donor-family rows remain Open for their other explicitly stated boundaries. Evidence: `artifacts/maintenance/port19-ace-route-blend/{native-start.json,bf16-worker-plan.json,bf16-worker-start.json,bf16-worker-load.json,bf16-generation-plan.json,bf16-generate.json,bf16-output.json,bf16-output-continue.json,bf16-output.wav,bf16-cleanup.json,native-blend-preview.json,native-blend-selector.png}` and guardian-state/operations.jsonl.

**Current PORT19-15 Audio Studio source refresh, 2026-09-25.** The frozen three-file overlay passed a 2,876-row copied-source/dependency preflight. Clean shutdown found the runtime idle; source-only install passed in 73.902 seconds with packages and component state unchanged, and one normal relaunch reached Ready in 140.542 seconds. Native 900 px checks show prompt, lyrics and duration visible, secondary ACE fields collapsed under “More sound controls,” the status panel close below the actions, no page error and no horizontal overflow. Error/uncertain-outcome feedback beside actions and collapsed diagnostic IDs passed the focused 22-test suite; no new native failure was induced solely to retest the banner. Broader UI acceptance remains Verify. Evidence: `artifacts/maintenance/port19-audio-feedback/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-layout.json,native-audio-top-900.png,native-audio-actions-900.png}`.

**PORT19-15 failed-job feedback, historical 2026-09-23 observation.** After the real Chatterbox synthesis job failed and its worker was unloaded, the native Speech page still showed the last global notice as “Speech operation submitted” and the Runtime panel as “Action completed.” Source529 later closed the Speech-local failure banner and linked-operation gap, including 1441/900 px native acceptance; the broader whole-app incident view remains Verify in PORT19-15. Do not replay this older observation as a fresh missing Speech control. Evidence: `artifacts/maintenance/port19-image498/native-chatterbox-wait-output.json`, `artifacts/maintenance/port19-image500/native-build-concurrency.png`, and `artifacts/maintenance/port19-source529/native-speech-feedback.json`.

**PORT19-05 image498 weighted Chatterbox finding, 2026-09-23.** The qualified image498 replacement passed Fresh, Relocated and Mixed qualification, guardian health, exact retained-state restore, and native Ready. Installed Chatterbox's seven files verified; GPU Review showed 10,428 MiB free versus 5,632 MiB required, and the real cuda:0 model loaded in 104.153s without a page error. One short native synthesis job failed all three chunk attempts before audio output: Triton reported `Failed to find C compiler`. The job is failed, its resource lease released, and the Chatterbox worker was explicitly unloaded with owned resource/activity/process/cleanup counts zero. The cause is concrete: the portable recipe removes `build-essential` and leaves no `gcc`, `clang`, or `cc`, while Triton builds a launcher C extension at first inference. Frozen source499 retains only `gcc` and `libc6-dev` for runtime and qualifies Triton's C module/CUDA driver build; its source, copied-state dependency review, fixed request and approval left the live app unchanged. The qualified-base fast image build correctly refused new system packages, so the same reviewed source/request is now in a full immutable image500 build. No weighted output is yet proven. Do not replay the failed operation; a new exact synthesis request is required after qualified delivery. Evidence: `artifacts/maintenance/port19-image498/{native-install-feedback.json,native-chatterbox-load-review.json,native-chatterbox-load.json,native-chatterbox-generate.json,native-chatterbox-wait-output.json,native-chatterbox-unload.json}`; `artifacts/maintenance/port19-image499/{source-manifest.json,preparation.json,build-result.json,build.log}`; `artifacts/maintenance/port19-image500/{preparation.json,build-result.json}`.

**PORT19-28 image498 retained-state I/O, 2026-09-23.** The guardian completed image498's 4,256.4-second normal replacement and health-verified native launch after marking a 48,082,851,840-byte retained-state archive data-preserved; this is 9,068,472,320 bytes larger than image490's 39,014,379,520-byte archive. The new image import and retained restore passed without skipped state. Preserve all retained data. Archive growth and a 71-minute normal replacement remain an efficiency/feedback gap; the present record does not establish that any retained cache is disposable. Evidence: `artifacts/maintenance/port19-image498/normal498-start.json`, guardian-state/operations.jsonl, transaction rootfs-replace-4aa597bbebfd9416ca1954017a0e2a6f.

**PORT19-15 Install UI observation, 2026-09-23.** Installed image498 screenshots at 2200px and 1441px show no horizontal overflow or page error; the catalog is 565px wide and the detail 1,319px wide at 2200px, and the panels stack at 1441px. A one-result filter still leaves a redundant catalog panel and overly technical labels. Pending source hides that panel only when the single matching package is already selected, and shortens the Install search/catalog/detail labels. Native acceptance of that pending UI change remains open; the review's unknown-time estimate cards and bounded per-file download progress remain separately open. Evidence: `artifacts/maintenance/port19-image498/{native-install-layout.json,native-install-wide.png,native-install-narrow.png,native-install-verifying.png,native-install-verified.png}`.

**Current delivery checkpoint, 2026-09-23 (source493 installed and native accepted).** Image490 retained-state activation passed with 474 installed packages; replacement/startup took 3,594.298s, including a measured 39,014,379,520-byte retained-state archive. Source491 installed the bounded Video Editor upload server, but its first native import exposed a missing UI client method. Source492 corrected that wiring and installed stopped-runtime TTS capacity Review; the guarded source refresh verified 2,193 source files, all 474 packages and unchanged component state, then restarted in 133.636s. Native WebView accepted a 5,763,167-byte project import and exact inverse/QA-artifact cleanup, read-only Whisper/cuda:0 Review with 10,432 MiB free versus 11,776 MiB required and Load disabled, and visible Moshi/MiniCPM-O modality limits. No TTS or Omni model was loaded and no page error occurred. The 20 model estimates match the actual E:/tts_server donor distro. Evidence: artifacts/maintenance/port19-delivery490/normal490-start.json; artifacts/maintenance/port19-source491/installation-recovery.json and native-large-import-diagnosis.json; artifacts/maintenance/port19-source492/{installation.json,native-start.json,native-large-import.json,qa-artifact-cleanup.json,native-tts-review.json,native-omni-limit-check.json} and native screenshots. PORT19-05/07/10/11/15 and broader donor parity remain open or Verify by their stated boundaries.

**Source494 TTS donor contract/UI correction, 2026-09-23.** The donor is the full `E:\tts_server` distro, not `tts_module`. A static comparison found all 20 model IDs, VRAM estimates, defaults, field maps and parameter ranges carried over; Higgs alone intentionally uses AR's native Transformers model/codec path instead of the donor's legacy Boson stack. The AR catalog had exposed the ordered VibeVoice-only reference-artifact input for every speech engine even though static planning rejected it outside VibeVoice. Catalog 1.5.1 excludes that field from the other 18 synthesis engines. Eighty-five focused checks and Ruff passed. A dependency-guarded source refresh installed 2,193 files with 474 packages and component state unchanged, then restarted in 217.611s. Native Bark/VibeVoice forms show the correct 29/30 advanced-option counts and consent only for VibeVoice, with no page errors or horizontal overflow. The three stale scanline ledger assertions uncovered by the focused checks now match the qualified GEQ frame-time implementation. This fixes catalog/UI truth, not untested engine installation or output quality. Evidence: `artifacts/maintenance/port19-source494/{preparation.json,installation.json,native-start.json,native-reference-control.json,native-bark.png,native-vibevoice.png}`.

**PORT19-05/15 Chatterbox acquisition and Install layout, 2026-09-23 (source495 installed; dependency rebuild pending).** The first native, license-approved Chatterbox pack acquisition reached the UI's 300-second total limit: three exact blobs were verified into CAS, the fourth in-progress part was cleaned, the H2 resource was released, and the browser received only a generic 503. Source495 gives total-deadline expiry its own safe error code/message and logged reason, separates a per-connection network timeout from the total deadline, and defaults reviewed pack downloads to the UI's supported 895-second maximum while retaining user control. The native Install screenshot also exposed a blank left column at 1441 CSS pixels when its short catalog scrolled out beside a long review; source495 stacks the two panels at 1700 pixels or less and keeps the catalog visible on wider windows. Twenty-two focused acquisition checks, Ruff and JS syntax passed. A dependency-guarded offline refresh verified 2,193 source files, 474 unchanged packages and unchanged component state; restart took 133.476s. Native screenshots at 1441 and 2200 CSS pixels show no horizontal overflow or page errors, and the reviewed form displays the 895-second default. The longer approved retry completed in 549.899s with all six locked files verified (three CAS hits, three new downloads), and the separate native Install completed in 154.069s using shared hardlinks, without live Python mutation or GPU execution. Chatterbox/cuda:0 load Review had 10,396 MiB free against 5,632 MiB required, but its first weighted load failed after 101.376s: installed resemble-perth1.0.1 imports the removed pkg_resources module, silently leaves PerthImplicitWatermarker as None, and fails during model construction. A source-isolated correction and a versioned/hash-bound Perth wheel both constructed the bundled watermarker; the qualified foundation and creative-library locks, graph and TTS status are updated, with 44 focused graph/TTS checks passing. The first candidate dependency update stopped before staging because its append-only guard correctly rejected migration of retained resemble-perth; the supported full immutable-image build497 assembled in 3,629.549s, but Fresh qualification correctly stopped when published OpenAPI lacked live vme.media_upload. The generated OpenAPI and manifest are corrected; all 60 catalog capabilities now match and 82 focused API/service checks pass. Source498 freezes those documents plus the reviewed wide Install ratio and corrected video-ledger notes; its full candidate build passed in 3,057.756s and all 2,188 shipped source files match the frozen manifest; Fresh, Relocated and Mixed qualification all passed in 372.930s, 359.054s and 511.760s; the guarded catalog transition committed approved state revision31, but the delivery script stopped on a raw-byte comparison against a differently formatted prospective JSON file. A read-only recovery checked exact semantic equality, the durable approval/review journal, candidate qualification binding, old active build and closed runtime; it recorded the committed transition without replay. Replacement preparation, qualified handoff registration and guardian arming all passed; normal retained-state replacement is running. No native UI acceptance is claimed yet. Candidate qualification, catalog transition, native reload and Chatterbox output remain open. The in-progress panel still reports only generic busy/cancel feedback, so an accurate bounded per-file progress projection remains open under PORT19-15. Evidence: `artifacts/maintenance/port19-tts-chatterbox/{native-acquire.json,native-acquire-retry.json,native-install.json,native-load-review.json,native-load.json,perth-wheel-build.json,perth-wheel-verification.json,native-layout-check.json,native-install-wide-fixed.png,native-install-narrow-fixed.png}`; `artifacts/maintenance/port19-source495/{preparation.json,installation.json,native-start.json}`.

**Source493 UI copy accepted, 2026-09-23.** The guarded source refresh installed 2,193 source files with 474 packages and component state unchanged, then restarted in 126.996s. Native Speech Runtime now explains that Review checks GPU headroom while Speech is idle; the Video Editor explains subtitle timing in user terms and no longer exposes internal contract jargon in its import/loading feedback. Served UI hashes, visible labels, no horizontal overflow and no page errors passed. Evidence: artifacts/maintenance/port19-source493/{installation.json,native-start.json,native-copy-check.json,native-speech-copy.png,native-video-copy.png}.

**PORT19-28 measured image490 replacement phases, 2026-09-23.** Guardian events show persistent-state archiving took 21m57s (39,014,379,520 bytes), rootfs import 6m08s, and state restore 17m32s; the full normal start took 59m54s. Current retained content measures about 17.1 GB in /var/lib/agent-rocko, 21.6 GB in /var/cache/agent-rocko and 76 MB in /var/log/agent-rocko. The archive and restore are the dominant measured costs. Cache content has not been qualified as disposable, so no data was skipped or deleted. The guardian records only a start and completed archive phase, with no interim byte progress; replacement responsiveness/feedback remains open. Evidence: guardian-state/operations.jsonl for build-464ba6ad and native/windows_guardian/src/main.rs archive_wsl_persistent_state/restore_wsl_persistent_state.

**PORT19-11 saved upload resume accepted, 2026-09-23.** A controlled second-chunk network failure left a single active 4 MiB staged part. After reloading, reopening the same named project and reselecting the original file, the native UI resumed it without duplicating media. The inverse restored media bin, timeline and output exactly at revision45, and the unreferenced QA artifact was removed. The first continuation script incorrectly expected the named project to remain selected after reload; it did not mutate the project, and the corrected continuation followed the intended All Projects path. Evidence: artifacts/maintenance/port19-source492/{native-upload-resume.json,native-upload-resume-finish.json,qa-resume-cleanup.json,native-upload-resumed.png}.

**New in-scope findings and repairs, 2026-09-23.** The source491 delivery script staged the pre-build source manifest instead of image490's qualified envelope, so setup changed the Linux build marker to the older image. Installed-package verification correctly rejected it. A guarded one-time recovery restored the exact qualified marker and manifest without replaying setup; preparation and installation now check the envelope/build match before future refreshes. Source491 native Video Editor showed deps.apiClient.invoke is not a function; source492 passes the existing application client and native import succeeded. Image490 TTS Review had used a stubbed private capacity route and returned unavailable while Speech was stopped; source492 reads GPU headroom locally without starting a worker, preserving the worker's load-time recheck. Speech Runtime had one stale explanatory line claiming Review needs a ready runtime; source493 installed corrected copy and native checked it alongside clearer Video Editor labels with no page errors or horizontal overflow. These findings are not reasons to repeat the qualified image build.

**Previous delivery checkpoint, 2026-09-22 (image490 qualified; retained-state activation then in progress).** Frozen source490 combines the 22 explicit-zero TTS parameter repairs, live GPU capacity Review preflight, and a Hub download-worker correction: an unhashed partial now restarts instead of mixing bytes from different responses. The dependency-qualified candidate build passed once in 1,608.261s; Fresh, Relocated and Mixed qualification all passed. Normal retained-state activation is running and has not yet passed. The native app is intentionally stopped for that transaction. Focused Hub/Xet and TTS tests passed before freezing. Separately, frozen-but-uninstalled source491 Video Editor work adds authenticated bounded 4 MiB media chunks, restart-safe upload state, hash checks, an 8 GiB maximum, CAS publication and project registration without caller paths. The restarted UI can resume after reselecting the original file; focused backend and 56 UI checks pass, including a replay-slot reserve that keeps ordinary UI requests available during large transfers. It is not in source490 and has no installed/native acceptance. PORT19-05/11/17 remain open or Verify until those distinct delivery checks finish. Evidence: `artifacts/maintenance/port19-delivery490/{source-manifest.json,build-result.json,qualification-progress.json}`, `artifacts/maintenance/port19-source491/{overlay-manifest.json,checks.json}`, and `tests/foundation/test_vme_application_services.py`.

**PORT19-10 donor source finding, 2026-09-22.** The Linux Video Maker Editor accepts `generated` and `mix` beat-source names, but its render preparation gives `mix` only the first audio clip on the chosen track and gives `generated` no audio path. The beat compiler returns zero effect when neither an injected map nor an audio path is present. These donor names therefore do not establish real mixed-waveform or generated-audio beat behavior. AR's current UI accurately marks those modes unavailable. If implemented, bind exact generated artifacts and a genuinely composed mix rather than copying the donor's misleading first-clip fallback. This is a source finding, not a completed AR implementation or weighted acceptance. Evidence: `E:\video-maker-editor\bridge_project.py` (`prepare_render_payload`, `_normalize_beat_source`) and `E:\video-maker-editor\bridge_beats.py` (`_beat_map_for_source`, `_analyzed_envelope_expr`).

**PORT19-28 replacement I/O observation, 2026-09-22.** During image490 retained-state activation, the complete persistent-state tar under `guardian-state/wsl-replacement` reached 39,014,379,520 bytes; the older retained tar from September9 is 2,900,510,720 bytes. The launcher then moved to `wsl --import` of the qualified rootfs. The data growth materially increases replacement time and temporary disk use; the transaction has not finished, so no final startup duration or bottleneck attribution is claimed. Preserve all live data while assessing any future backup optimization.
**Previous checkpoint, 2026-09-22 (installed source489 on qualified image477).** Source488 exposes exact Hugging Face repository config/GGUF architecture. Live Qwen3.8-27B GGUF declares Dense and Qwen3.5-35B-A3B declares MoE; unrecognized families remain unknown without filename guesses. Source489 makes Browse exact files reveal the repository immediately. Eight focused Python and 40 UI checks passed; both guarded offline installs verified 2,191 files with all 474 packages and component state unchanged. Native source488/489 screenshots show the declaration and visible repository with no page errors. Installed manifest: 59b3ef05a20d87164c52eec28616da7e5ab8b2732b9dd0e6a2c99576db08e36b. Evidence: artifacts/maintenance/port19-source488/native-hub-architecture-final.json and port19-source489/{installation.json,native-hub-browse-final.json,native-browse-observation.png}. PORT19-17 remains Verify for gated access and interruption/resume; direct Video Editor import over 5 MiB remains open under PORT19-11. A settled native Video Editor read at 1441×901 had no horizontal overflow or page errors; the first capture was normal asynchronous loading and is not layout evidence (`port19-source489/native-video-followup-settled.json/png`). The installed source475 acceptance already proves all 41 named donor video effects have compiler support and manual controls, with a real render/reopen/preview/inverse cycle; remaining waveform, sidecar, dynamic composition and large ingress gaps must not be conflated with named-effect coverage. LM Studio's published Python SDK load configuration still exposes no per-instance parallel-session setter, while its REST list can report a `parallel` readback; AR truthfully limits each SDK-owned instance to one active request and permits multiple owned instances, rather than inventing a control. See [SDK load configuration](https://lmstudio.ai/docs/typescript/api-reference/llm-load-model-config) and [REST model list](https://lmstudio.ai/docs/developer/rest/list).

**Workspace-only TTS Review repair, not installed.** The private speech worker now exposes a no-effect capacity observation using the same fresh GPU estimate and reserve gate as Load. `tts.manage` Review reads it when the runtime is ready; the UI shows the result inline and disables Load for a currently blocked GPU. A stopped runtime remains a valid no-effect review with an unavailable-capacity explanation; Load rechecks capacity under its device lock. Three focused backend checks and eight TTS client checks pass; Ruff passes for affected Python. One grouped concurrent-gateway fixture observation saw only one of two expected JSONL lines, then its isolated retry passed; this is not evidence of a product load failure and was not pursued as a new implementation branch. The changed `engines/tts_server/server/{worker_manager.py,tts_api_server.py,tts_worker.py}` files require one dependency-qualified image delivery together; the source-refresh guard must not be bypassed. No installed/native acceptance is claimed for this repair.

**Previous source487 checkpoint, 2026-09-22 (installed source487 on qualified image477).** Media Library now uses an indexed (created_at_ns, artifact_id) newest-first keyset. Source486 passed 47 focused Python and 13 client checks, the dependency guard, offline install, native restart, and a 24-card/server-page identity comparison. Its screenshot exposed stale "Sorted by artifact ID" copy; source487 corrected that one line and passed another guarded install, restart, and native screenshot check. Final manifest: dcf6e9dfa434e5f588531ec5e9b0ba8d72bd6e00f67f678ed3222cca58f1224e; 2,191 files verified, 474 packages/component state unchanged, no native page errors and final resources idle. The first source487 QA check overlapped an unrelated automatic CLI updater and was a test-assumption failure. Evidence: artifacts/maintenance/port19-source486/{installation.json,native-media-check.json,native-media-newest.png} and port19-source487/{installation.json,native-media-final.json,native-media-final.png}. PORT19-15 Media order/copy is closed within the broader Verify row. Direct Video Editor import over 5 MiB remains open under PORT19-11 for authenticated bounded streaming ingress.

**Previous checkpoint, 2026-09-22 (installed source485 on qualified image477).** Two focused UI edits passed 69 existing creative-workspace checks, the source dependency guard, offline install and native restart. The Video Editor's 22 exact MIME types are under Supported formats; the default hint is “Audio, image, or video · up to 5 MiB.” Speech Review now states accurately that GPU capacity is checked during Load. Native WebView checks exercised the closed/open format disclosure and a read-only Whisper/cuda:0 Review; no model load occurred, no page errors appeared and owned resources stayed idle. Installed manifest: `f68f56dd9d4fff0e0751bad28939ee02f3f2cddcbf57e8dbe42490940fc5a43a`; 2,191 files verified, 474 packages/component state unchanged. Evidence: `artifacts/maintenance/port19-source485/installation.json`, `native-start.json`, `native-ui-copy-check.json`, `native-compact-import.png`, and `native-speech-review-copy.png`. Exact live GPU admission at Review remains open for the next qualified-image TTS batch.

**Previous source484 checkpoint.** The repeat-transcription artifact collision is fixed without relaxing immutable artifact identity: stored JSON now includes its operation ID, and VME verifies that marker while accepting older markerless transcripts. Two focused regression tests pass. Source-only preparation passed the dependency guard; install verified 2,191 files, preserved all 474 packages and component state, and restarted the native app. Installed manifest: `be5a1d19b50f745fe4f76826882a78caaab97a15f7c4cefb95933ea9ca614ecc`. The pre-fix failed request correctly returned `tts.indeterminate_prior_attempt` on exact retry without changing project revision38. Through the native UI, Edit settings then issued one new Whisper Base request against the same WAV; the server completed it at revision39. A browser-origin probe hid that successful response, the page reloaded, and exact retry returned the same operation/revision, cleared the saved request and showed persistent inline completion feedback. The inverse changed only the new subtitle; audio registration was removed and media bin, timeline and output matched the pre-test revision37 content at revision41. Whisper unloaded; resource/process/cleanup counters are idle. Evidence: `artifacts/maintenance/port19-source484/installation.json`, `native-start.json`, `native-prior-request-check.json`, `native-subtitle-response-recovery.json`, `native-subtitle-restore.json`, `native-whisper-unload.json`, and `native-subtitle-retry-success.png`.

**Previous source483 checkpoint.** Source481 compacted Media and passed native 1441px/900px checks. Source482 moved shared subtitle placement above audio transcription, collapsed the formerly 12-row empty SRT editor, and corrected the oversized checkbox. Native measurement: SRT editor 110px when opened, checkbox 18px, no horizontal overflow or page errors. Source483 fixed an external Media handoff that wrongly copied an existing video's `.mp4` name onto a WAV, and adds persistent inline subtitle completion feedback. Its two overlays passed 55 focused UI tests, the dependency identity guard, installed source verification (2,191 files), and native served-file check. All 474 packages and installed component state stayed unchanged. Installed manifest: `0d297c72b076d496c4a47e61602427f9dad4504d2e329276136188673702b90a`. Evidence: `artifacts/maintenance/port19-source481/native-media-layout.json`, `artifacts/maintenance/port19-source482/native-subtitle-layout.json`, `artifacts/maintenance/port19-source483/installation.json`, `native-start.json`, and `native-final-ui.json`.

**Representative native subtitle roundtrip accepted.** An existing 3.464s F5 WAV was selected from Media and registered into the QA video project. Installed Whisper Base loaded on AR's `cuda:1` RTX3090; one native UI request added one typed text clip at revision35. The model rendered the spoken name as `Rocco` instead of `Rocko`, so this is workflow proof, not transcription accuracy proof. The returned subtitle inverse affected only the new clip; after undo and audio removal, the media bin, timeline and output matched the revision33 baseline exactly (history advanced to revision37). Whisper was unloaded and owned resources returned idle. No inference should be repeated for this acceptance. Evidence: `artifacts/maintenance/port19-source482/native-whisper-load-3090.json`, `native-subtitle-transcribe.json`, `native-subtitle-inverse-preview.json`, `native-subtitle-restore.json`, `native-whisper-unload.json`.

**Open observations for PORT19-05/11/15/28.** AR's runtime correctly refused Whisper on `cuda:0` RTX3060: 10.2 GiB free was below the 11.5 GiB estimate plus reserve, and no worker started. The preceding Review action checked request shape only and did not surface that capacity blocker. Exact live admission feedback needs a read-only capacity preflight in the private TTS worker; batch its qualified-image delivery with the pending numeric fixes instead of inventing a stale UI-only hard blocker. The old failed operation remains indeterminate by design and was replaced through Edit settings after exact retry confirmed 409; no automatic inference replay is claimed for it. Source484 closes the repeat-transcription collision and native lost-response/page-reload retry, including inline success feedback. The initial five-second Media metadata timeout remains unexplained. Media Library newest-first indexed keyset paging is installed/native accepted in source487. Broader donor parity remains open. The 22 explicit-zero TTS parameter fixes in `tts_worker.py` remain workspace-only and UNINSTALLED until a dependency-qualified image update; do not weaken the guard.

**Screenshot finding.** A whole-window capture before maximizing showed a white background belonging to another desktop window outside Rocko; the maximized Rocko capture and the source483 WebView capture show a dark UI using the available width (`2195px` viewport and document width), with no internal white region on the inspected Models/Video Editor views. The source483 whole-window desktop capture was occluded by other windows and is not UI evidence. See `artifacts/maintenance/port19-source481/native-maximized-window.png` and `artifacts/maintenance/port19-source483/native-final-ui.png`. The user reports the white area has cleared; its cause was not established.

**PORT19-05/12 numeric parameter defect, repaired in pending478:** explicit
zero-valued controls were silently replaced by defaults.22 numeric defaults
across10 inference paths now distinguish omitted/null from zero, without changing
seed conventions or existing engine-specific limits.16 distinct actual-function
boundary checks pass: F5/Chatterbox8 in0.86s, XTTS/Parler8 in0.74s. The other
eight inference paths receive the same direct correction; no all-model weighted
acceptance is claimed. Numeric range qualification remains separate. Evidence:
artifacts/maintenance/port19-source478/inference-parameter-checks.json and
numeric-default-changes.json. Native F5 acceptance remains pending.

**PORT19-11/12 pending source480:** the editor now exposes audio-to-subtitle
conversion through the existing shared Whisper/timeline service. Supported source,
model size, language/task and existing placement controls are available. The submitted
request is frozen for exact retry; Stop waiting preserves it, Edit settings explicitly
starts a separate request, and a request for another project cannot be retried here.
Each asynchronous attempt owns its completion flag. Focused request/inspector checks
pass; native transcript/stop/retry acceptance is pending. No new runtime/backend.
Pending identity is now saved before submission and rehydrated from bounded,
versioned UI storage. Invalid recovery data blocks a blind retry. Three focused
request/inspector/storage cases pass; native page-restart/lost-response acceptance
remains OPEN. No native restart success is claimed. Evidence:
artifacts/maintenance/port19-source480/checks.json. This is separate from frozen479.

**Previous source479 checkpoint, 2026-09-22.** Qualified image477 and source-only479 are installed and running. Image activation passed Fresh, Relocated and Mixed; source479 kept all474 packages and the installed component state unchanged. The source479 manifest is 9ae3ad5a6aa5813d021f45699c51c30ded68affefb37265b299d404691e2766e. Native Media search found an item beyond page1, tested audio/empty/clear/exact-ID navigation; four new grade curves rendered and the QA video project was restored exactly. F5's1.403GB managed pack installed through the UI; one worker loaded, an authorized synthetic reference imported, one3.464s mono24kHz WAV generated and played, and the worker unloaded with owned resource counters0. These are representative F5 acceptance, not all-engine or perceptual-quality proof. Evidence: artifacts/maintenance/port19-source479/native-search-acceptance.json, native-grade-finish.json, native-f5-install.json, native-f5-wait-output.json, native-f5-playback.json and native-f5-unload.json. Do not repeat successful renders, imports, or generation. An initial five-second Media metadata timeout remains unresolved; the following read recovered and was kept as separate evidence.

The approved dependency guard excluded engines/tts_server/server/tts_worker.py from source479; its22 explicit-zero parameter repairs and their test remain implemented but UNINSTALLED pending a proper dependency-qualified image update. The original20-overlay batch and guard diagnosis remain frozen. Do not bypass the guard or claim this parameter repair is installed. Source481 is a four-overlay follow-on from accepted480 audio-to-subtitle UI/storage proof plus a compact Media layout. Its source stage/qualification and native subtitle/layout acceptance are the next work. Newest Media ordering, broader donor parity and other scorecard rows remain open. Speech device IDs must be read from AR's own runtime: its cuda:0 F5 worker was on the RTX3060 even though an isolated PyTorch process enumerated the3090 first. Do not infer AR placement from that isolated probe.



**PORT19-05/15 speech-form repair, pending478:** exact transcript help replaces
misleading Optional wording. F5 now marks its reference voice required and shows
Choose a reference voice instead of offering an unusable no-voice default; the
existing Voices import path is explained. Syntax check passed, native F5 workflow
pending. No inference or extra model request. Media global search is now implemented in pending479 with focused checks;
native acceptance and newest ordering remain open.

**Pending source478, after the building477 image.** Four additional donor grade
curves are implemented: brightness_contrast.strength, exposure.strength,
saturate.strength and hue_shift.strength. One160-frame Windows render verifies
neutral/changed frames, donor override semantics and constant incoming pre-roll;
focused compiler/UI checks pass. PORT19-15 bug found and fixed in this pending
source: new animated effects were appended after active color keys, which made
the renderer reject their order; they now insert before the key. Linux checks now pass(3 cases,19.15s); native
acceptance remains pending. Pre-key grading is qualified by a mask-changing pixel
check. Other unsupported animation/key combinations are explained and blocked
before preparation; inherited-key ordering remains guarded. Evidence: artifacts/maintenance/port19-source478/.
Do not mutate the immutable477 build source or repeat accepted older renders.

**Next combined delivery477 is staged; installed app remains accepted476/image472.**
Three exact managed speech packs are added: F5 with local Vocos(1.403GB),
Chatterbox English(3.192GB), and Parler Mini1.1 with local description tokenizer
(3.767GB). These sizes are offered downloads, not already downloaded checkpoints.
F5 now explicitly selects the owned local vocoder; both vocoder files are checked
before allocation. Parler requires tokenizer/generation metadata so missing files
cannot silently change defaults. Real installed F5 API and Chatterbox/Parler local
tokenizer/API checks pass; weighted native acceptance is still pending. Focused
content/planning checks pass; no new Python dependencies. Media header copy is
simplified in this batch. Evidence: artifacts/maintenance/port19-delivery477/.
Do not rerun completed source476 audio/curve or source475 Kokoro/video checks.
PORT19-04/05 remains open until deployment and representative weighted acceptance;
Parler's nested config-type warning is retained for that qualification.

**Current installed/native-accepted source476 on image472.** The audio-player
padding defect is fixed: native controls are visible at1441px and900px viewport
widths, with no horizontal overflow; audio viewport87px instead of430px. Existing
Kokoro playback advances. Strobe-rate and zoom-blur animation controls and the
clearer clip-removal label are visible. No new generation/render/project change;
no page errors and all owned resource counters0. Installation74.863s,
restart135.36s. Evidence: artifacts/maintenance/port19-source476/checks.json.
PORT19-15/28 follow-up: the first saved-audio metadata request timed out; native
Retry recovered in0.902s. Preserve the failure and recovery receipts; do not
claim a diagnosed or repaired cause. The Media header still exposes unnecessary
implementation terminology; consolidate this into the existing UI-copy work.
Next: qualify F5's explicit local vocoder and managed content; entire scorecard
remains open. Source475 Kokoro and video acceptance below remains valid.

**Kokoro normal-app acceptance completed on source475/image472.** Native review,
license acknowledgments, verified download and managed installation passed. One
CPU load88.809s and af_heart English synthesis produced a hash-verified182,012-byte
mono24kHz WAV,3.791s, RMS1784.40. Native playback advanced; explicit unload returned
resource/activity/process/cleanup counts to0, with no page errors. No all-language,
all-voice or perceptual-quality claim. Keep the managed weights and saved output.
Evidence: artifacts/maintenance/port19-source475/native-kokoro-acceptance.json.
The observed audio-player padding/layout bug is fixed in pending UI-only476.

**PORT19-15 observed audio-player bug, repaired in source476:** native inspection
confirmed a56px border-box audio element with28px padding above and below,
leaving no height for its built-in controls. Audio also inherited a430px video
viewport. The pending CSS fix removes that padding and makes only audio panels
compact. Download feedback/cancel text and the raw remove_clip label are also
simplified. Native wide/narrow verification remains pending; no backend change
or repeated model generation is required. Evidence: port19-source475/native-audio-
layout-before.json and port19-source476/. The installation screenshot caught the
catalog before its existing asynchronous refresh; source already marks stale
and rereads it, so no unproven catalog-refresh fix was added.

**Current installed/native-accepted source475 on image472.** All41 named donor
effects have compiler support and manual controls (25 older types gained controls
in475). The combined native review/apply/render/reopen/preview/inverse check passes:
seven effect edits, one2s640x360 MP4,131,081 bytes,48 decoded frames, original QA
project restored at revision28, no page errors and all owned counters0. Source
installation92.606s; restart133.576s;2,185 product files and36 native source files
verified;474 packages/component state unchanged. The observed nonvisual-effect
validation repair is included. Broader waveform, sidecar, dynamic effect and video
roundtrip boundaries remain open; named effect coverage is not whole video parity.
Kokoro managed acquisition/install and CPU synthesis/unload are in progress.
Evidence: artifacts/maintenance/port19-source475/native-video-acceptance.json.

**PORT19-22 closed by reconciliation and installed native readback.** Process and
Team preserve accepted workflow409, its completed worker/reviewer task list,
Rocko ownership, delivered completion, clear resources and retained mailbox.
Earlier65 repair execution remains evidence; no new model trial was needed.
The separate provider, broader UI, self-install and recovery boundaries remain open.

Current continuation: image472 retained-data restore completed; native launcher
is verifying the image before startup. Do not replay activation. Pending source475
combines checked474 with25 older effects' manual controls and a validated fix for
visual effects silently ignored on audio/text. Six UI checks and21 validation
checks pass. Let queued474 Linux checks finish, then run475 prepare -> native
shutdown ->475 install ->475 launch. This skips an intermediate474 install/restart.
Native combined editor acceptance and Kokoro managed install/synthesis/unload remain
pending. Frozen receipts: artifacts/maintenance/port19-source475/.

**PORT19-12/15 manual effect controls, source475 pending:** reconciliation found25
older renderer effects still required raw JSON for manual parameters. The existing
collapsed Visual effects inspector now exposes their numeric ranges, mode choices,
colors and grain switches. Automatic values remain blank to preserve strength-derived
behavior; exact instances, metadata, drafts and key-color ordering are retained.
Six focused UI checks pass. Renderer unchanged; native delivery pending. Frozen474
and its queued checks remain unchanged. Evidence: artifacts/maintenance/port19-source475/.

**PORT19-22 reconciliation narrowed:** current source preserves direct simple
work, opt-in task lists, caller-selected teams (concurrency1..16), verified bounded
reviewer suggestions, retained child return, repair and generic inbox lifecycle.
Accepted65/409 evidence is retained; no model trials or old suites were replayed.
The remaining present-day check is native readback of restored workflow/team
ownership and accepted status after472/474. Broader provider fit remains21;
operator UI remains15; deployed self-install/rollback/resume remains27/29.
Evidence: artifacts/maintenance/port19-orchestration-reconciliation-20260921.json.

**Source474 numeric animation follow-up also passes:** bounded strobe.rate and
zoom_blur.zoom now use the existing curve contract, exact effect identities,
per-property bounds and manual point controls. Incoming zoom curves freeze at
local zero while preserving the main curve. All25 affected Windows checks pass
(10.08s), including real pixels and registry edits;6 animation UI checks pass.
The section is now labeled Visual effects to cover motion as well as textures.
Previous frozen manifest retained;11 overlays now form the one pending update.

PORT19-28 measured replacement progress: retained-data backup was18,541,496,320
bytes at17:37UTC, with tar waiting on page I/O; launcher ~4MB RAM. It is advancing,
not a proven deadlock. Keep observing the issued472 transaction; do not replay it.

**2026-09-21 source474 supersedes uninstalled473; all41 named donor video
 effects now have source implementations.** The final11 types have bounded manual
controls: strobe, glitch, VHS, six camera pan/push variants, shake and zoom blur.
Windows pixel/frame/transparency/resource/compositor checks pass, plus4 UI checks.
Linux and native acceptance remain pending. Installed472 replacement is running;
apply one combined474 source refresh afterward, avoiding a redundant473 restart.
No new image rebuild is required. Evidence: artifacts/maintenance/port19-source474/.

This is named-effect coverage, not complete video parity: strobe.rate and
zoom_blur.zoom numeric curves, additional beat targets, key-color/composition,
waveform sources and sidecars remain open. Camera paths use bounded GEQ sampling
to preserve alpha and frame count; smear fixes donor amplification and reserves
its history buffers. VHS/glitch/strobe correct the donor clock-evaluation defects.

**PORT19-10 remaining donor-effect audit (not implemented yet):** VHS uses
`drawgrid`/`drawbox` coordinate `t` as if it were frame time; glitch does the same
in `drawbox`. These share the scanline defect already repaired in473 and must
use an actual frame-time evaluator when ported. Camera-motion smear also uses
`tmix scale=frame_count`, sharing the echo over-amplification defect; port with
normalized weights and include retained buffers in admission. These findings
apply to the remaining11 types, not new scope. Source: retained donor
`config/product/donor-source/vme-backend/bridge_tools.py` lines2580-2700.

**2026-09-21 delivery472 qualification passed; activation underway.**
Fresh399.208s, Relocated360.441s, Mixed612.138s all passed. Candidate native
activation is running through the existing guarded catalog/replacement flow.
Source473 remains pending installation and combined native acceptance.

Transition resource audit: the compiler already rejects incoming echo/jitter
pre-roll because those temporal effects cannot be frozen. The suspected duplicate
buffer omission is therefore not reachable; no extra accounting layer was added.
One meaningful regression now preserves that rejection (0.82s). Product overlays
remain unchanged. Evidence: port19-source473/checks.json; prior manifest retained.

PORT19-10 remaining base effect types are now enumerated directly from the donor:
11 of41 named types remain (camera pan4, push2, shake; strobe; zoom_blur; glitch;
vhs_damage). Source473 supports30; installed471 supports28. This is type coverage,
not all dynamic parameter combinations. New donor defect recorded for the strobe
port: its brightness `eq` omits `eval=frame`; FFmpeg defaults to init evaluation,
so cyclic white/black brightness must be corrected when that type is ported.
Evidence: artifacts/maintenance/port19-scanline-motion/effect-coverage.json and
ffmpeg-eq-help.txt.472 Fresh399.208s and Relocated360.441s pass; Mixed is in progress.

Source473 final review also prevents the two new temporal effects from being
silently ignored on audio/text clips: nonvisual use is now rejected explicitly.
Four rejection checks plus the compositor check pass (1.41s). The initial overlay
manifest is retained; two files were refrozen before delivery. Normal image472
build passed in1707.25s; Fresh/Relocated/Mixed qualification is in progress.

**Next source refresh473 is frozen (10 overlays), not installed.**
After the qualified472 image/catalog update, install473 over that exact basis,
then do one combined native acceptance of Kokoro content/synthesis/unload and the
new texture/trails controls/render/inverse restore. Do not rerun earlier accepted
SpeechT5/Whisper/Edge/Comfy model checks.473 adds memory admission for echo buffers,
the two effects, scanline motion repair and manual controls. All focused checks
pass; see artifacts/maintenance/port19-source473/checks.json and overlay-manifest.json.
The one472 build remains in progress; normal AR is shut down, no model is loaded.

**Temporal resource admission closed in source:** echo trails now declare the
RAM for their retained full-resolution frame buffers before FFmpeg admission.
The compiler pins four8-bit planes, budgets padded strides, includes style
buffers and skips disabled/zero-mix effects; each filter instance is accounted
for. Final6 Linux changed echo/budget/compositor checks pass (19.36s), in addition
to retained jitter/scanline checks. One existing full render-operation check also
passes. UI2 checks pass. No native deployment yet;472 remains in its one image
build. Receipt: artifacts/maintenance/port19-scanline-motion/source-checkpoint.json.

**PORT19-10/15 follow-on source work after frozen472:** RGB jitter and echo
trails now have bounded compiler paths and a collapsed Texture and trails editor
shared with scanlines. All effective numeric and mode controls are exposed;
existing metadata, repeated-instance identity, dirty drafts and key-color-last
ordering are preserved. Donor echo trails multiplied by the weight sum, which
blew out brightness; AR uses normalized weights. Ghost mode now preserves initial
frame count and local timestamps. Eight focused Windows temporal checks pass,
including actual encoded project composition/full decode; two focused UI checks
pass. The earlier scanline11 Windows +3 Linux checks pass. Linux temporal/native
acceptance remains pending; these changes are not in the already-building472.
Evidence: artifacts/maintenance/port19-scanline-motion/ and the targeted tests.

**PORT19-10 patterned defect found and repaired in source after472 was frozen:**
Scrolling scanlines repeated the donor drawgrid `t` (thickness) versus frame-time
mistake. Nonzero motion now uses bounded GEQ frame time T, floor-based wrapping
for both directions and preserved alpha; static lines remain on drawgrid. Flicker
and RGB split retain a consistent frame gate.11 targeted Windows checks pass,
including actual pixels proving positive/negative movement and flicker. Linux
pixel checks and native delivery are pending. No render or model trial was replayed.
Files: vme_ffmpeg_compiler.py; test_vme_scanline_motion.py; affected existing
scanline expectations; creative-donor-transfer.json. Evidence: artifacts/
maintenance/port19-scanline-motion/.472 is still building; it excludes this fix.

**PORT19-04/05 next delivery472: staged Kokoro managed content; not installed yet.**
Source471 remains the installed/native-accepted basis. Direct Codex change adds an
exact Kokoro1.0 pack:54 voices,26 offline English language-data files,355,485,634
remote bytes and15,284,462 bundled bytes,84 total locked files. No new Python
libraries or runtime downloads during inference. Three focused readiness/content
checks pass (0.95s); existing language-library qualification is reused. Native
managed install, one CPU synthesis/playback, explicit unload and resource cleanup
remain pending. The ordinary qualified-image/catalog replacement is required;
source-only catalog guards remain intact. Evidence: artifacts/maintenance/
port19-kokoro-pack/ and port19-delivery472/. SpeechT5's stale missing-pack diagnostic
is corrected in the same batch; do not repeat its accepted weighted runs.

Read-only471 reconciliation: all36 nonempty Python root scopes across43 historical
component rows match the installed474-package inventory. Seven rows declare no
Python roots; this does not claim every engine/model is runtime-qualified.
Receipt: artifacts/maintenance/component-roots-reconciliation-source471.json.

**CURRENT ACCEPTED BASIS: source471 on qualified image455.**
Manifest `c7b0a61735adb6e43aed4ad0f5f45d48dd7e43193d9e2ab0fe4504437f6a4f0e`.
Source-only install79.899s; normal restart127.196s.2,157 product files and36 native
source files verified,474 installed packages and component state unchanged.
No image rebuild, new model download or agent authoring was used in470/471.

PORT19-10 milestone: all five background patterns, five motions, grain, color,
base/pattern opacity, speed and both bounded numeric opacity curves are installed.
Direct donor improvements correct frame-time motion, actual dots/diagonal/checker
patterns and double attenuation of keyed pattern opacity. Existing background beat
pulses remain ordered and accepted. Native review/apply/render/playback/reopen/
inverse restore passes: one2s640x360 MP4,39,917 bytes,48 fully decoded frames,
QA Creative Video 20260905 restored exactly at revision20; all owned counters0.
23 focused Windows/UI checks and18 Linux checks passed on470; no render/backend
checks were repeated for the471 UI corrections.

PORT19-15 milestone: background controls now use a compact responsive grid;
1441px native and900px emulated viewport previews fit without overflow and keep
drafts. Installed wide grid is1118px client/scroll,590px tall with curves expanded.
Media now opens an exact full artifact ID from any page with Open ID or Enter.
Native page1 -> prior page6 VAE -> Player/Load media passed in0.914s, with no catalog
pagination requests or new generation. Player main client/scroll both1199px.
Actual screenshots were inspected. The app remains Ready on that retained image,
no pending model/operation/test/delivery processes, resource/activity/process/
cleanup counts0. Read-only and discarded UI drafts did not modify the QA project.

Evidence: `artifacts/maintenance/port19-source471/native-ui-accepted.json`,
`native-background-layout.png`, `native-exact-id-library.png`,
`native-exact-id-player.png`;470 `native-background-finish.json`,
`native-background-preview.png`, `linux-checks.json`. Preserve the failed preview
helper setup and the corrected label association; neither caused a render replay.

Remaining: full scorecard still open. Continue managed creative model-pack and
Omni-family qualification, remaining VME waveform/sidecar/key-color/effect gaps,
and broader controls/harness/UI reconciliation. Recent ordering/global Media
search remains distinct from the now-accepted exact-ID lookup. Cold startup/read
latency remains open (470 restart218.087s,471127.196s); no timeout increases.
New reconciliation lead: tts-engine-lock-status.json still labels SpeechT5's
already-qualified pack missing. Inspect its consumers/derivation before updating
that diagnostic and other stale library boundaries; do not reinstall accepted
SpeechT5/Whisper/Edge or repeat their weighted runs. Kokoro's library/language
checks exist, but its managed trained-content pack is still missing; no Kokoro
weights downloaded or loaded in this slice.

**Source470 installed/native functional acceptance passed; UI follow-up471 in progress.**
Manifest7c869554a03c231ed1928d29440811807302d3573873e2ad7de0b969e7b04046;
source-only install180.256s, normal restart218.087s,2,157 product files verified,
474 packages unchanged. Native background controls review/apply, one2s640x360
render,48 decoded frames,39,917-byte verified MP4, rendered playback at1.75s,
saved curves reopen and exact inverse restoration pass. QA project restored at
revision20; all resources0; no page errors. Screenshot inspection found the new
background fields missing a responsive grid. Fix471 also adds Open ID/Enter for
exact off-page Media lookup through the existing Player route; no catalog crawl,
new endpoint or new render. Screenshot/native471 acceptance pending. The recorded
218s cold startup remains PORT19-28, with no timeout or updater-policy change.
Evidence: `artifacts/maintenance/port19-source470/native-background-finish.json`.

**PORT19-10/15 source470 in delivery: complete background controls and rendering.**
Direct Codex change adds the five donor patterns, five motions, grain, color/base
and pattern opacity, speed, and both numeric opacity curves (two curves,64 points
each) through the existing timeline preview/apply and FFmpeg authority. Closed
material donor bugs: drawgrid `t` is line thickness rather than frame time (motion
was static); dots/diagonal/checker were grid approximations; keyed pattern opacity
was attenuated twice. AR uses bounded fixed pixel geometry, frame-time motion and
absolute opacity; no caller filter expressions, new runtime or worker. Existing
beat brightness/color pulses retain their order. The editor uses collapsed
Background/Opacity animation panels, range help, preserved drafts and stale-edit
rejection.23 focused Windows/UI checks pass,18 Linux checks pass. A test bootstrap
initially lacked pytest; existing isolated QA dependencies resolved it without any
product package change. Installation/native acceptance pending. Evidence:
`artifacts/maintenance/port19-source470/`. Preserve469 as accepted until native
acceptance470 passes; no model generation repeated.

PORT19 ledger reconciliation: installed455 shared speech dependencies, native
SpeechT5/Whisper/Edge acceptance, Comfy checkout/activation/weighted VAE and448
FluidSynth are no longer labeled missing.459/460 saved preview is accepted. Native
Omni inference and individual untested model packs remain open. Generalized
beat-driven color/black/invert/cyclic flashes are an AR enhancement, not missing
donor parity: donor bridge_beats also constructs only a white flash target.

**CURRENT ACCEPTED BASIS: source469 on qualified image455.**
Manifest `0c893011abc120bf476e5444b9f4d676a97b2de770edebc0f220a0e0922c286a`. Source-only installation
77.505s, normal restart133.476s;2,156 product files and36 native
source files verified,474 packages and installed component state unchanged.
No full image build. The native app remains Ready on the retained VAE image in
Media Player; all active/resource/process/cleanup counters are0.

PORT19-08 milestone: native Hub search and exact download, review/bind to Comfy,
one-copy inode proof, real weighted OmniStageVAEDecode, PNG publication with exact
workflow provenance, native Open output/Load media, full image decode, exact Stop
and credential/resource cleanup now pass. VAE: stabilityai/sd-vae-ft-mse, revision
31f26fdeee1355a5c34592e401dd41e45d25a493, SHA
a1d993488569e928462932c8c38a0760b874d166399b14414135bd9c42df5815,
334,643,276 bytes. Keep the download and binding; no repeat is needed on resume.
Accepted operation: comfy-ui-operation-fdc36a6c-153c-4e19-90b6-fc33ef90484f.
Output: sha256:f81bfd8961ed86e7ec918a15234333efb191b23ee633dc3be3616d98170b9f0b,
64x64 RGB PNG,6,440 bytes. CPU startup87.610s; execution/capture14.639s.
The initial467 weighted attempt exposed an absent donor-only VAE reload helper.
468 directly repaired optional-helper compatibility; exactly one changed-code
retry passed. Prior failed receipts remain retained; no automatic model retry.

UI improvements: durable-in-view workflow status/failure feedback, direct Open
output, terminal Cancel disabled, more editor width and wrapped Media provenance.
Installed469 Media main client/scroll widths both1199px; long fact values fit.
The native screenshot is checked.33 focused check passes across467/468 (including
two manifest checks rerun for changed payload), one focused CSS preview and native
acceptance; older successful suites/render/install evidence were reused.
Evidence: `artifacts/maintenance/port19-source469/native-media-accepted.json`,
`native-media.png`;468 `native-weighted.json`, `native-output-verified.json`;
467 `native-bind.json`, `single-copy.json`, `native-download-accepted.json`.

Remaining boundaries: this proves weighted staged VAE decoding, not full
text-to-image/video generation, all multi-GPU paths or native Omni inference.
Four staged H3 nodes still require missing upstream MiniMax core functionality.
Reconcile the conservative creative transfer ledger with465/468 receipts before
new family trials; continue remaining PORT19-04..07,10..12 and broader15 work.
PORT19-15 follow-up: page-only Media search and hash ordering make recent untagged
outputs awkward to reopen (this artifact was on page6). Exact-ID/recent-output
navigation remains to address. PORT19-28: first Media detail read after469 restart
timed out; the existing visible Retry succeeded in0.905s. Preserve that failure;
do not label cold-read latency closed or increase timeouts without diagnosis.
No model is loaded and no operation, test or delivery process remains pending.

**PORT19-08 weighted path ACCEPTED on source468; small Media CSS fix469 pending.**
One actual staged VAE decode now completes14.639s after87.610s CPU Comfy start.
The64x64 RGB PNG (6,440 bytes) is hash-verified, its embedded graph matches the
submitted workflow, native Open output navigates to Media, explicit Load media
shows it, and Pillow fully decodes it. Exact Stop/credential cleanup passes;
all resource/activity/process/cleanup counters0. The one downloaded335MB model
and Comfy binding share one inode/two hard links. Source468 installed241.505s,
normal restart140.434s,474 packages unchanged and2,156 product files verified.
This qualifies weighted staged decoding, not text-to-image/video generation,
native Omni model inference, all multi-GPU modes or the four unavailable H3 nodes.
Evidence: port19-source468/native-weighted.json, native-output-verified.json and
native-output.png; port19-source467/single-copy.json. The first467 weighted failure
is preserved and directly repaired; there was exactly one retry after code changed.
33 focused check passes across467/468 (including two manifest checks rerun because
the payload changed); earlier successful suites were reused. No broad suite run.

PORT19-15 observed Media details overflow with long operation/job IDs: main1199px
wide had1209px scroll width.469 constrains only Media detail grids and wraps long
values. Native same-origin CSS preview brings both widths to1199 and every fact
inside its column. Preview was removed; install469 through supported source refresh.
The first screenshot helper checked document rather than workspace overflow; its
claim is narrowed to output correctness. Another helper initially omitted explicit
Load media, then used a raw fetch which the first-party boundary correctly rejected.
Corrected verification used the existing authenticated content API, without a new
render. Inline CSS and expression-string helpers were rejected by CSP; use function
predicates and same-origin stylesheet responses without weakening the policy.
Next: install469 once and inspect the same saved artifact. No repeated inference.
Follow-up PORT19-15 usability observation: Media text search is page-only and
ordering is artifact hash, so an untagged recent output is awkward to recover
after a restart. Keep exact-ID/recent-output navigation on the remaining UI list;
do not rebuild the gallery or add another model trial for this CSS correction.

**PORT19-08 source467 weighted failure / source468 repair in progress:** source467
is installed, native binding accepted, one verified 334,643,276-byte VAE downloaded
through AR Models > Library and linked without duplication. Installation81.389s,
restart133.318s,474 packages unchanged,2,156 source files verified. CPU Comfy starts
in81.204s. The single weighted graph failed in6.484s: donor _load_disk_vae assumed
comfy.sd.load_vae_patcher existed, but qualified upstream0.20.1 does not expose it.
The VAE itself loaded successfully before that optional reload-hook assignment.
Native exact Stop passed and all resource counters are0; no work remains active.
468 keeps normal upstream VAE behavior when the optional donor helper is absent.
Five focused backend/manifest checks pass. The same small graph will run once
more after delivery because the relevant compatibility code changed.
Additional observed PORT19-15 gaps: generic workflow failure omitted node/type;
completed outputs have no direct Media control, and event reads replace completion
feedback. 468 adds bounded node/type failure context without tracebacks/private
inputs, retains operation feedback, disables terminal Cancel, opens exact outputs
in Media and gives the editor more width. Two focused UI regressions pass.
The initial467 screenshot helper matched both download activity and local inventory;
its read was corrected with no duplicate download or action. Evidence is retained.
Broader creative/VME ports remain open. Weighted success is NOT claimed yet.

**PORT19-08/15 source467 pending delivery:** exact completed Hub downloads can now
be reviewed, hash-verified once, and hard-linked into managed Comfy model folders.
The shared cache keeps one copy; no new downloader, arbitrary import, automatic
load or copy fallback. Removal retains the download and is blocked during any
Comfy startup/live instance. UI and mediated tools share the same service.
26 focused checks pass: binding integrity/recovery/cancellation, startup exclusion,
read-only tool boundaries, UI review invalidation and strict response identity.
The first cancellation regression exposed InterruptedError being caught as OSError;
fixed directly and reran only that failed check. Four garbled gateway labels are
corrected without changing node IDs; both payload/inventory hashes are current.
Next: install this source-only batch once, native binding acceptance, one actual
weighted staged VAE decode and exact cleanup. No full image rebuild. The selected
public VAE is being downloaded through native Models > Library, exact revision and
SHA recorded in port19-source467/native-download.json. No inference yet.
Observed PORT19-15 label debt: Hub's Safetensors / vLLM format label misleadingly
implies a single runtime, although creative safetensors are supported. Use All
model formats for the current trial; general Hub copy refinement remains open.

# Agent Rocko readiness scorecard

**CURRENT ACCEPTED BASIS: source466 on qualified image455.** Manifest
`446c30187ccc4750948ca65201574bd6bda1308fa5d6a7cfe57cd0f896c1afc5`;
installation85.050s, normal restart140.710s,2,155 verified product files and474
unchanged packages. Both changed UI assets match the installed source. Native UI
acceptance passes with the saved real32-node search response: readable count and
expandable matches, no inline/page errors or horizontal overflow. The original
465 search exposed all24 adapted nodes among32 legitimate substring matches.
Source465 real CPU Comfy startup82.535s, exact Stop/credential cleanup and immutable
13-file post-runtime verification passed. The isolated real HTTP callback ran
exactly once. No weighted inference is claimed.36 focused checks pass across the
activation, catalog repair, UI/client and inventory batch; accepted older checks
are reused. Native source466 state is restored to the REAL empty instance list;
all resource/activity/process/cleanup counters are0.
Evidence: `artifacts/maintenance/port19-source466/native-node-response-resume.json`,
`native-node-matches.png`, `native-resources.json`;465 runtime/callback receipts
remain the evidence for process and transport behavior. The initial466 replay
helper used the external API prefix instead of the first-party UI prefix; no
reads were intercepted and no runtime effect occurred. Its failed receipt is
preserved. The corrected helper performed only one instance and one search replay.
Next PORT19-08: connect exact shared downloaded-model bindings to Comfy's managed
model folders, then qualify a representative weighted workflow/output and its
cleanup. Model Hub already supports immutable safetensors downloads; do not add a
second downloader or copy arbitrary files into the installation. Four staged H3
nodes still explicitly require absent upstream MiniMax core support.
New PORT19-15 observation: four retained Omni gateway display labels have garbled
arrow text. Correct these literals with the next coherent payload batch; this is
cosmetic and does not invalidate the accepted node identity/transport checks.
Broader creative/VME gaps remain PORT19-04..12. Full port completion is not claimed.


**PORT19-08/15 source466 UI repair pending delivery:** source465 is installed
(81.348s;474 packages unchanged; startup135.471s). Native Comfy start82.535s,
all24 adapted nodes returned and exact Stop/resource cleanup pass. Post-runtime
13-file verification also passes. However the screenshot revealed that the UI
rejected the valid search response: multiline descriptions and repeated positional
output types were incorrectly disallowed.466 repairs both, adds a readable match
count/list, and updates the inventory's payload-manifest digest.13 focused checks
pass, including the captured real32-node response and rejection of malformed data.
No inference/render is repeated. Native466 UI acceptance will replay this saved
read-only response; it will not claim another runtime or weighted-model trial.
465 QA corrections: an old disclosure label failed before Start; then an overly
strict exact-result assertion rejected legitimate additional substring matches.
Saved server data was reused and the SAME running instance stopped successfully.
Preserve all receipts; `port19-source465/native-comfy-finish.json` accepts runtime
registration/cleanup only, not the previously failing UI presentation.
Next after466: supported shared-model-to-Comfy binding and representative weighted
workflow; H3 native-core limits and broader creative/VME ports remain open.


**PORT19-08 source465 prepared for delivery:** the managed launcher omitted the
adapted custom-node directory. It now adds only the qualified bundled payload
through upstream extra paths, leaves external checkout overrides alone, validates
source/dependency qualification hashes and rejects inconsistent activation claims.
Comfy bytecode stays out of immutable source. A real CPU server exposed a missing
optional `clip_projections` lookup that hid one H3 node; repaired without bypassing
the explicit missing-native-H3 gate.23 focused checks pass.
Isolated real-server qualification exposes all24 nodes and completes exactly one
process-bound AR HTTP callback, then stops with0 survivors and revoked credentials.
Evidence: `artifacts/maintenance/port19-comfy-activation465/candidate-catalog-fix.json`.
This uses a deterministic worker fixture, not model inference. The first fixture
omitted `abort` before any process started; the next attempt discovered the real
catalog bug before workflow submission. Both failed receipts are preserved.
Normal installation/native activation and representative weighted execution remain
pending. No whole-image build or model download is needed for this source batch.


**Current installed/native accepted basis: source464 on image455.** Manifest
`b5c9efa7893d60f013bbd472563271134b4af48fe842321b71682bafa4977dc0`;
installation82.787s, restart135.449s,2,155 verified product files and474 unchanged
packages. Native draft editing now removes stale graph content and its Complete
badge; read-only Analyze refreshes the graph and keeps Run disabled without a
ready Comfy runtime. No page errors or cleanup debt; only the automatic CLI updater
was active. The changed regression passes;31 unchanged UI checks are reused.
Native463 catalog save/edit/node-search/reopen/delete and1250/1100 viewport proof
remain accepted. No runtime/model/render trials or whole image builds were repeated.
Receipts and reviewed screenshots: `artifacts/maintenance/port19-source464/`.
Next PORT19-08 work is installed custom-node/callback and weighted qualification;
this UI batch does not close that broader item or the remaining creative/VME ports.
The separately measured guardian startup cost remains open under PORT19-28.

**PORT19-08/15 native463 accepted:** source463 installed in81.406s, restarted in
133.788s, with all474 packages unchanged. Native continuation reopened462's exact
revision1, saved revision2, found it by node-class search, reopened the exact graph,
then deleted revision2 (tombstone3). The original create was never replayed; the
catalog is restored to empty. Delete/History disable on a changed draft identity.
Screenshots confirm readable search controls at native width, two columns at1250px
and one at1100px, with no document overflow. No page errors or cleanup debt; only
the expected startup CLI updater was active. Evidence: `port19-source463/`.
Screenshot review also found that typing JSON left a stale graph marked Complete.
Source464 replaces that old projection with explicit Analyze-to-refresh feedback
on the first edit (no timer/per-keystroke graph rebuild), and states deletion
plainly. The one changed regression passes;31 unchanged checks are reused.

**PORT19-08 native462 Save mismatch / source463 repair:** the server committed
QA workflow `qa-port19-workflow462` at revision1, but the UI rejected the response:
Save returns detailed class/model analysis while its validator expected the compact
list shape. The old mocked Save fixture hid this mismatch. Source463 selects the
existing detailed validator; a captured installed response now proves acceptance
and continued rejection of inconsistent counts/unknown fields.10 client checks
pass;462's22 checks are reused. No save is replayed. The next native check must
load that exact existing revision, update/search/reopen it, then remove only that
QA entry. Preserve `port19-source462/native-workflow-catalog-resume.json`.
The first helper stopped on a label-selector mismatch before any catalog write;
it is separate from this genuine product defect.463 is preparing for delivery.

**PORT19-08/15 source462:** the native workflow screen now has labeled, full-width
search fields, Enter-to-search, responsive one/two/three-column layout, shorter
copy and collapsed technical results. Functional fixes enable Save as required
fields are entered, preserve the management disclosure, keep backend node/model
search hits, bind pagination to the original query, and disable deletion if the
draft identity differs. Run starts disabled, requires execution-ready valid
analysis and is revoked immediately on graph/instance edits.22 distinct UI checks
pass; the three new tests initially omitted a required fixture discovery callback,
which was corrected without product changes. Only those failures were rerun.
Installed in84.542s with2,155 verified files and474 unchanged packages. Single
native launch and temporary catalog roundtrip acceptance are pending under
`artifacts/maintenance/port19-source462/`. No weighted-workflow claim is made.

**461 native acceptance / PORT19-28 local-read fix:** installation68.004s and
restart133.889s; all474 packages unchanged. First directory/editor/catalog visits
took0.168s/0.940s/0.127s; observed service calls7â€“98ms, all200, no UI errors and
unchanged request deadlines. The first helper's final resource assertion caught
the normal cli.grok startup updater, not an editor/catalog worker leak. Separate
`port19-source461/native-resource-reconciliation.json` verifies all counters0.
The partial cold-read receipt is preserved; no cold test/effect was replayed.
This closes that observed read timeout, not the separately recorded guardian
startup cost or every possible slow read.

**PORT19-08/15 workflow UI findings:** native screenshot shows search and tag
fields squeezed almost shut in the catalog sidebar. Code review also finds Save
stays disabled when the required fields are typed, server node-class search hits
are filtered out locally, and page cursors can be reused with edited search
criteria. Direct UI repair and focused catalog interaction acceptance are next.

**PORT19-28/15 source461, local read audit repair:** extend the existing local-poll
collection policy to a conservative host-classified list of mixed-capability
editor/catalog reads. Their rotated logs remain; effects, unknown actions, failed
or rejected calls, remote callers, operation-owned reads, internal/model/tool
calls and log-failure fallback retain permanent telemetry. Caller payload cannot
set the classification; no raw action/payload is copied into the audit record.
No queue, retry, deadline increase, PRAGMA or durability-setting change is added.
70 focused checks pass. One stale catalog assertion (58 vs installed59, including
the already-existing comfy.bridge) was corrected; only that failure was rerun.
The changed product files differ from installed460 only by this policy. Canonical
preflight passed; idle shutdown completed and offline installation is issued.
Next is one first-load native editor/catalog check. `port19-source461/` holds receipts.

**PORT19-08 reconciliation correction:** Comfy bridge source, CLI composition and
its59-capability catalog are already present in the installed basis. Earlier
blanket wording that all bridge composition is unbound is stale. Reconcile exact
node/weighted-workflow acceptance before treating it as missing implementation.

**Current installed460 acceptance:** installation76.437s, normal restart133.408s;
all2,155 source files verify,474 packages and component state unchanged. Exactly
two native2s renders completed in11.804s and3.682s. They have identical immutable
video content and distinct operation receipts; the original creator metadata is
preserved. Native current-revision composed preview follows the playhead, the
selected mode is highlighted,1100px layout has no document overflow, and switching
back releases the video. QA project stays at18, resources all0, no page errors.
Evidence: `port19-source460/native-duplicate-render-resume.json`,
`native-current-rendered-preview.png`, `native-preview-1100.png`.
The first native helper reached an editor request timeout before any render;
its requests/renders arrays are empty. A read-only revisit recovered. This is an
open cold-read responsiveness failure under PORT19-28/15, not a passing first-load
claim. No app timeout or persistence guarantee was weakened. Do not replay tests.

**PORT19-01/10 baseline clarification:** the retained donor
`vme-backend/bridge_project.py:4007` resolves both audio_track and mix to
`candidates[0]`; `bridge_beats._beat_map_for_source` analyzes that one path. This
path does not implement mixed-waveform analysis. AR's verified multi-clip event
combination already improves on the first-clip behavior, but is also not waveform
mixing. Keep true mix analysis listed as an AR extension/donor limitation rather
than claiming a complete existing waveform-mixing implementation was lost in port.
The generated-mode lifecycle still needs separate reconciliation; no completion
or implementation claim follows from an enum being present.

**460 duplicate-output repair, delivery issued:**11 backend checks cover identical
bytes with distinct operation receipts/references, incompatible MIME, corruption,
cancellation and existing CAS/recovery fences;11 client checks pass, including
original-creator reuse and crossed project/operation/output rejection. Three new
test-draft failures were tuple/state assumptions; corrected tests preserve the
existing recovery-required behavior, and only those failures were rerun. Fresh
outputs keep their single normal CAS hash; duplicates alone need the extra
streaming hash. Canonical preflight verified2,155 installed files and unchanged
dependencies. Idle shutdown passed; offline installation is issued under
`port19-source460/`. Native verification is planned as exactly two2s renders of
the unchanged QA project, with no model/library work.460 also highlights the active
Source/Rendered choice, following screenshot review. No full video port claim.

**459 accepted / new PORT19-11 output bug:** native saved-render preview passes:
640x360/2s decoded output, older-revision notice, no current playhead movement,
keyboard Source switch and detached/paused/source-cleared video. The project is
unchanged at revision18; resources0 and no page errors. No new render or edit.
Installation65.868s, startup133.437s; all474 packages unchanged. Evidence:
`port19-source459/native-rendered-preview.json/png`.
The follow-up code review found that identical render bytes conflict with original
CAS creation metadata, and the UI wrongly expects that original creator to equal
the new operation. Direct repair is in progress outside frozen459: verified reuse
of identical content, per-operation receipt/reference ownership, and matching UI
operation/project/output checks. Never overwrite the original artifact metadata.

**PORT19-11/15,459 delivery:** a four-overlay source batch adds Source/Rendered
preview selection inside the editor, a direct saved-output action, exact project
matching and an older-revision warning. Current render playback follows timeline
time; older render playback does not move the current timeline. The prior
completed output remains available while a new render is pending; no automatic
render, polling or additional worker is added.41 focused UI checks pass. Qualified
dependencies are unchanged. Idle shutdown passed and offline459 installation is
issued; native acceptance is pending. This is a saved composed-output preview,
not a live compositor. Evidence: `artifacts/maintenance/port19-source459/`.

**458 native acceptance complete:** installed source458 is Ready on image455;
normal restart133.444s. CPU Edge load31.087s retains visible ready feedback during
catalog refresh. Existing completed457 job status and imported output identity
verify, with readable summaries and collapsed technical details. Open audio reaches
the exact Media artifact; explicit Load media decodes4.121s with native controls.
The first QA helper omitted that existing activation button; the follow-up checks
the already-open player without repeating import or synthesis. Native unload
passes, all owned resource counters0, no page errors. Receipts under
`artifacts/maintenance/port19-source458/`: `native-start.json`, `native-edge-load.json`,
`native-saved-edge-output.json` (partial/helper failure retained),
`native-audio-player-acceptance.json`, `native-edge-unload.json`.
No whole-port completion is claimed. PORT19-11 still lacks an in-editor composed
preview; current preview displays the selected source rather than render output.
The Media player also retains developer-facing copy and redundant navigation;
recorded under PORT19-15 for its next material UI batch.

**PORT19-28 startup code finding:** `windows_guardian::launch_runtime` calls
`verify_active`, which hashes all envelope files including the14GB recovery image
on ordinary startup. Validate import/recovery verification boundaries before any
optimization; no guard or native code has been changed.458's133s and457's327s
observations show variable total startup time, not a proved isolated hash duration.

**Current delivery458:** the follow-up Speech UI repair is installed (76.526s),
with2,155 source files verified, all474 distributions/component state unchanged.
13 affected UI tests pass; no image/library rebuild. It keeps confirmed model-load
feedback visible while catalog refresh is pending or fails, puts operation status,
progress and failure reasons outside technical details, and adds Open audio for
an imported result. This corrects a457 presentation regression: generic operation
status became too hidden with collapsed details. One normal restart is issued;
inspect `port19-source458/native-start.json`. Next native acceptance reads the
saved Edge job/output and opens its existing audio; no new synthesis is planned.

**Edge normal-app acceptance on457:** native installed catalog confirms tts.edge;
no reinstall was needed. One CPU load completed in140.851s; its successful receipt
preceded the UI confirmation by more than5s because catalog refresh temporarily
hid the runtime panel (fixed in458, pending native acceptance). The exact worker
was reconciled without reloading. One native synthesis with en-US-JennyNeural
produced a197,852-byte WAV: mono24kHz,98,904 frames/4.121s, peak14,831 and RMS1783.47.
Artifact identity/hash and PCM are verified; perceptual review is not claimed.
Native unload passed, all owned resource counters0, no page errors. Evidence:
`port19-source457/native-edge-loaded-observation.json`, `native-edge-generate.json`,
`native-edge-wait-output.json`, and `native-edge-unload.json`. The first output
observation found the job still running and imported nothing; only one synthesis
was issued. These records supersede the Edge-pending note below.

**457 installed/native runtime UI accepted:** source-only installation passed
in215.024s, with2,155 source files verified and all474 packages/component state
unchanged. The original launch observer expired at186.227s; the same launch later
reached Ready (observed326.894s after launch), with both changed served UI files
verified. No relaunch occurred. Use `port19-source457/native-start-observed.json`,
not its failed initial observation, as readiness evidence. Native dry review
verifies CPU suggestions/exact device retention, status above the form, expandable
collapsed details, no model load, resources0 and no page errors:
`native-speech-review-verified.json/png`. Two preceding QA-helper observations
stopped before any effect: initial catalog not yet displayed, then a label-text
locator mismatch; the final check uses the observed accessible combobox name.
Readable transcript behavior passes focused UI tests; no second Whisper inference
has been run for this presentation change.

**PORT19-28 fresh observation:**457 normal startup took more than five minutes.
Guest process snapshots showed page-I/O waits first in configure_resources.py,
then run_service.py (about90MB of read I/O at the sample). Windows still had about
45GiB physical memory free; memory exhaustion is not supported by this observation.
This is a responsiveness issue, not an installation verification failure. Keep
startup I/O investigation open; no durability guard or timeout in the app changed.

**PORT19-04/05 Edge:** native installed catalog confirms tts.edge is already
installed on455; no duplicate installation was issued. One native CPU Edge load
is now pending under `port19-source457/native-edge-load.json`. Its prior candidate
voice/output proof is retained; normal-app output acceptance is not yet claimed.

**PORT19-15,457 delivery in progress:** the observed Speech UI issue is repaired
in a three-file source-only batch: readable/wrapped transcript and completion
summary, honest pending/failure presentation, retained collapsible technical
details, runtime status/errors before the form, shorter labels and CPU/observed
GPU suggestions without changing exact device selection.16 distinct affected UI
checks pass; the final device change passes11 affected Speech checks. Preparation
verified all2,155 installed basis files and immutable dependencies. Native idle
shutdown passed and offline457 installation is issued; inspect
`artifacts/maintenance/port19-source457/installation.json`. Native457 acceptance
is pending. The455 inference and456 video acceptance below remain valid.

**Current checkpoint, September21 UTC (September20 local):** source456 is installed
and native accepted on qualified455. Offline install74.709s, native restart131.973s,
2,155 source files verified, all474 distributions and component state unchanged.
The native Grain Kick preset roundtrip passed: fractional-bar inline rejection,
saved3/4 time signature, source cutoff/offset, track override, reopened preset and
one real2-second640x360/24fps render. Its artifact hash and all48 decoded frames
verify. The exact inverse restored the QA project to its original contents at
revision18, resources all0, no page errors. Screenshots and receipts:
`artifacts/maintenance/port19-source456/native-beat-apply.json` and
`native-beat-finish.json`. No whole video-port completion is claimed.

**455 installation and speech acceptance:** qualified455 is
installed and Ready. Fresh/Relocated/Mixed qualification and guarded replacement
passed; all10 critical installed/runtime/served files match. The normal inventory
has474 distributions and the shared Python environment reports ready. Retained
state backup/import/restore completed without deleting data or replaying actions.
This supersedes the interim455 delivery/Whisper-pending statements below.

**PORT19-05 acceptance:** native CPU Whisper load passed in47.269s. One transcription
of the retained SpeechT5 audio passed in28.043s, with a persisted/hash-verified
transcript and word timings: "Agent Rocco is ready. The music and video tools are
working together." Word agreement is11/12; the name spelling differs. Native
unload passed, all owned resource counters0 and no page errors. Receipts and
screenshots: `artifacts/maintenance/port19-delivery455/native-whisper-*.json/png`.
Other speech variants remain open; this does not claim all models are usable.

**PORT19-10/12 delivery:**456's five actual Linux pixel checks passed in1.69s;
all frozen source hashes and immutable dependencies verify. Two QA-only setup
failures preceded execution (production intentionally lacks pytest; the separate
QA copy initially omitted pytest's py.py compatibility module). Their logs remain
saved. No production package was added and no product regression was found.
Normal native shutdown passed with resources idle; offline456 source installation
is now issued. Inspect `port19-source456/installation.json` before restarting.
Native editor/preset/render acceptance is still pending.

**PORT19-15 observed usability gap:** native455 transcription succeeds, but its
result is presented mainly as expanded JSON, and runtime readiness feedback falls
below the first viewport. Retain technical details in a disclosure, add a readable
transcript/result summary, and make current activity/status easy to see. The
screenshots above are functional acceptance, not approval of this presentation.

**Resumed September 20 at the user's direction.** The saved pause is complete.
455's persistent-state backup completed at33,332,807,680 bytes. The guardian
recorded `verified-recovery-image`, then `importing-image` at02:10:32UTC September21.
The existing replacement is progressing; no retry/relaunch was issued. Exact
native readiness/source verification and Whisper acceptance are still pending.

**PORT19-28/29 backup observation:** during455's WSL replacement the Windows
directory entry still showed a zero-length open archive, but a bounded guest
probe proved tar had read11,405,905,920 bytes and written11,352,739,840 bytes to its
output pipe. Its current handles were in retained self-build candidate workspaces.
Guest commands respond in about1s; more than98% of guest RAM was available and
swap was unused. This was active archive work, not a confirmed hang. Avoid using
the open Windows file's directory size as sole progress evidence. Reference-safe
candidate retention/pruning and streamed backup progress remain under28/29;
no data was deleted and the active backup was not interrupted. Receipts:
`artifacts/maintenance/port19-delivery455/wsl-backup-probe.json` and
`wsl-backup-io.json`. `/proc/pressure/io` is unavailable in this guest.

**455 delivery progress:** all three image profiles passed (Fresh356.751s,
Relocated351.497s, Mixed552.382s). Catalog transition, replacement preparation,
registration and arming passed. One normal launch is issued; its guardian has
switched all six envelope files and is verifying the result. No native readiness
or Whisper success is yet claimed. Inspect the existing activation transaction.

**PORT19-28 measured replacement cost:** guardian17432 had read72,534,506,296 bytes
and used348.625 CPU seconds before normal readiness, against a14,116,894,720-byte
candidate archive. This is replacement I/O, not a fresh measurement of ordinary
startup. Source and installed imports already use Windows BCrypt SHA-256 with1MiB
buffers. Repeated full-image checks are the code-path lead; the process counters
are not a per-file trace. Preserve safeguards and profile necessary versus duplicate
passes before changing them. No new benchmark/rewrite was started. Evidence:
`artifacts/maintenance/port19-delivery455/replacement-io-observation.json`.

**456 source frozen:** eight VME source/test/ledger overlays, manifest
`fb8920b666bd397f33d651f0c77f7a00ee0342b163719cc193a1e685cb3cbe31`,
under `artifacts/maintenance/port19-source456/`. It adds the beat targets/presets
below and the missing beats-per-bar, source-cutoff and track-beat inheritance
controls.39 UI checks pass; the final inheritance change passes19 affected checks.
Linux pixel verification, offline installation and native editor acceptance remain
pending the455 installation. Its staging/install helpers are prepared, not issued.
No second dependency/image build is needed for this VME-only batch.

455's qualified-base build passed in1653.806s without changing live state.
Fresh/Relocated/Mixed qualification is now issued once; inspect
`artifacts/maintenance/port19-delivery455/qualification-progress.json` before
activation. No normal455 launch or native Whisper acceptance yet.
Fresh qualification passed in356.751s. The existing qualification waiter runs the
remaining profiles once. An activation waiter is now issued; it verifies all three
passes before catalog/prepare/register/arm/launch and exact installed-source checks.
If any step fails, inspect its receipt instead of replaying it.

PORT19-10/12 follow-up outside455: Focus Blur and Grain Kick now retain the whole
donor preset, with six manual/analyzed-source and donor-contract checks passing.
The existing beat inspector now permits create/edit/remove of supported presets,
source/timing/response adjustments, and switching back to single-effect controls.
Numeric drafts and each pattern's intensity are retained; future/unsupported
bindings remain untouched. All38 affected UI checks pass in0.267s. This closes a
source/UI-control gap, not installed acceptance. Updated hashes and exact scope:
`artifacts/maintenance/port19-vme-gated-beats.json`; preset checks:
`port19-vme-gated-presets.xml`. Color-key help now correctly permits opacity and
position animation. Cold audit-write latency remains open; durability is unchanged.

**PORT19-10/12, next source batch outside frozen455:** five donor beat targets now
compile through the existing VME path: blur, grain, scanline opacity, pixelation
and glow. Each keeps its own raw beat gate, maximum and reactor order. The existing
inspector exposes the targets, peak controls and concise explanations of donor
fixed-peak semantics. Five real Windows lossless renders verify both independent
pulses and inactive frames; five bound/order checks and the capability check pass
(11 checks2.32s). Eight affected UI checks pass; seven existing negative cases
still reject unsupported configuration (1.14s). Linux/native delivery remains
pending; no complete VME port is claimed. Evidence:
`artifacts/maintenance/port19-vme-gated-beat-checks.xml`,
`port19-vme-gated-rejection-checks.xml` and `port19-vme-gated-beats.json`.
New PORT19-04 delivery issue: qualified-base preflight's old256MiB bundle limit
rejected454 before any WSL import or installation. The retained vLLM wheel alone
is314,500,280 bytes; the exact bundle is454,866,339 bytes. The finite limit is now
512MiB, with unchanged manifest/dependency/identity checks. A real-file boundary
check accepts exactly512MiB and rejects one extra byte (1 passed in13.56s).
455 carries only that two-file correction over the saved454 batch, reusing the
unchanged reviewed dependency request. Its build is issued under
`artifacts/maintenance/port19-delivery455/`; inspect its receipt before continuing.
The next delivery batch is source454:19 pending changed files plus three additions
over recovered453. Existing Python locks are unchanged; the Edge group is additive.
Use the supported qualified-base DependencyUpdate path with a newly reviewed
immutable request; keep live component state unchanged until image qualification.
Receipts: `artifacts/maintenance/port19-delivery454/`. Native Whisper acceptance
still awaits delivery. Reuse passed tests and actual SpeechT5/Comfy output receipts.

**Paused at the user's request, September 19 local / September 20 UTC.** Read
[the pause/restart checkpoint](docs/reports/2026-09-19-PAUSE-CHECKPOINT.md) before
continuing. AR shut down idle; all17 shutdown participants succeeded with zero
survivors/resources. No automatic resume. The PORT19 action index below remains
the authority; older issued-launch prose is superseded.

Latest boundary: recovered453 retains UI repairs on qualified448 (474 packages),
but two immutable TTS engine files were restored to exact451 bytes after startup
correctly rejected their incompatible fast source update. This delivery-path gap
is tracked under PORT19-04/27: a canonical dependency preflight is implemented and
tested, pending qualified delivery with the engine fixes. No qualification guard
was bypassed. Exact installed identity: `port19-source453/recovery-manifest.json`.

New PORT19-08/15 gap: Comfy Start now passes native; exact Stop actually cleans all
resources, but the installed client rejects nanosecond timestamps larger than the
JavaScript safe-integer range. Source repair accepts finite integer timestamps
while keeping identity/counter checks exact; nine Comfy client tests pass. Delivery
and native UI acceptance remain pending. PORT19-05 CPU Whisper output also remains
pending the qualified engine fix. Measured cold observability/read latency remains
open under PORT19-28/15. Details, evidence, installed-versus-source boundaries and
ordered restart steps are in the checkpoint; no whole-port completion is claimed.

## Consolidated remaining work - 2026-09-19

**This is the current action index.** Older status blocks below are evidence and
history, not competing next-action lists. Codex will implement the remaining donor
ports directly; AR self-building is a capability to validate, not a prerequisite
that holds up the rest of the app. Direct implementation and focused verification
are now authorized; entries remain open until their stated outcome is verified.

Status meanings: **Done** = stated boundary verified with evidence; **Open** = concrete unresolved work; **Verify** = reconcile older
evidence with current source/installed behavior before coding; **Later** = retained
improvement or conditional platform work, not a blocker for the Windows/Linux-distro
donor port. All entries retain their originating issue/requirement references.
Close an entry only with evidence for its stated outcome, or an explicit accepted
scope decision. A retired donor architecture is not permission to discard its useful
behavior. Optional models need an explicit disposition, not silent omission.

### Baseline and installation truth

| ID | Status | Required outcome / completion boundary | Source |
| --- | --- | --- | --- |
| PORT19-01 | Open | Seven current production-basis donor-index checks pass and the six older failures no longer reproduce. The historical 412-item snapshot contains 114 missing, 137 partial and 47 conditional states; these are not current completion counts. In that snapshot, the 46 Linux VME orchestrator tools are 31 composed, 13 conditional and two retired. Missing entries cluster heavily in optional connectors, browser extras and web search. Reassess each old missing/partial/conditional equivalent against the present installed source before publishing new counts. | BUG19-03; [current checks](artifacts/maintenance/port19-donor-index-checks.json); [audit](docs/reports/audits/2026-09-19-DEAD-CODE-AND-DEFERRED-WORK-AUDIT.md); [412-item snapshot](artifacts/maintenance/todo-reconciliation-20260919-donor-items.json) |
| PORT19-02 | Done | Six-file cleanup is included in qualified installed437; installed source identity verified with the implementation bundle. | DC19-01..07; `artifacts/qa/harness-readiness-20260907/install-preflight437.json` |
| PORT19-03 | Done | Initial acceptance matrix covers all 43 retained components with nine distinct status dimensions and 39 hashed evidence sources. Its54-package normal baseline is historical: installed448 now has474 packages. Library presence remains separate from model usability. | [component matrix](docs/reports/creative/2026-09-19-COMPONENT-ACCEPTANCE-MATRIX.md); `artifacts/maintenance/port19-library-delivery448/installed-python-inventory.json` |
| PORT19-04 | Open | Finish exact portable install/activation paths for retained optional components: resolved compatible dependencies, files/hashes/licenses/SBOMs, progress, cancellation, retry/resume, verify, release, and restart. Investigate the saved F5 datasets/PyArrow/fsspec conflict only if still applicable. Built-in TTS/Omni core must not become fake optional packs. | [creative remediation](docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md); [HF/F5 checkpoint](docs/reports/creative/2026-09-05-HF-ACCESS-XET-CHECKPOINT.md); creative transfer ledger |

### TTS, Omni, Comfy and Linux video-editor completion

| ID | Status | Required outcome / completion boundary | Source |
| --- | --- | --- | --- |
| PORT19-05 | Verify | All 20 retained TTS/Whisper descriptors' shared Python roots match the installed 474-package image without graph blockers; source489 native Speech Runtime lists all 20 choices. Edge, SpeechT5, Kokoro, F5, Whisper, Chatterbox, Parler and VoxCPM2 have separate native weighted output/unload evidence; F5's 1.403GB managed pack and synthetic reference voice were used in source479. VoxCPM2's 4.96 GB donor-pinned pack passed native acquisition, installation, nine-file verification and one 48 kHz output on cuda:1. This establishes library presence and eight representative engines, not whole-engine usability. Reconcile accepted per-engine inputs/voices/reference-audio parameters, managed model packs, cancellation and perceptual quality; report other variants as untested until qualified. The 22 explicit-zero TTS parameter fixes are installed in image490. Source492 installs a stopped-runtime GPU capacity Review that reads current free VRAM without starting the gateway; native Whisper/cuda:0 Review correctly blocked 10,432 MiB free against 11,776 MiB required. Source494 catalog 1.5.1 and native UI remove the unsupported VibeVoice reference-artifact control from the other 18 synthesis engines. The full `E:\tts_server` distro is the donor; its Higgs model differs intentionally from AR's native Transformers integration. Other engine variants remain untested. | `artifacts/maintenance/component-roots-reconciliation-source471.json`; `port19-source489/native-speech-catalog.json`; `port19-source479/native-f5-wait-output.json`; `port19-image500/native-chatterbox-wait-output.json`; `port19-source503/native-parler-acceptance.json`; [component matrix](docs/reports/creative/2026-09-19-COMPONENT-ACCEPTANCE-MATRIX.md); [TTS side audit](side_auditor/TTS-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md) |
| PORT19-36 | Done | Parler's managed pack installed and verified, then the corrected whole-model dtype placement passed a fresh native cuda:0 load, style-prompted synthesis, exact completed operation status, hash-verified 4.367 s 44.1 kHz WAV readback, and clean unload with zero owned resources. The first image500 half/float failure is retained as regression evidence. This qualifies one Parler workflow, not every engine variant. | `artifacts/maintenance/port19-image500/native-parler-*.json`; `artifacts/maintenance/port19-source503/native-parler-acceptance.json` and WAV/screenshots |
| PORT19-06 | Open | Complete retained Omni/ACE-Step/Audio Lab library installation and managed activation; qualify representative text/audio/image/video workflows with valid artifacts and resource cleanup. Retain donor family-specific controls and exact compatibility failures. | `config/product/omni-comfy-lock-inventory.json`; [Omni side audit](side_auditor/OMNI-DONOR-PORT-COMPLETENESS-AUDIT-2026-09-04.md); creative transfer ledger |
| PORT19-07 | Done (visible limits) | The transferred worker still lacks AnyGPT audio/image/video, MiniCPM-o video input and Moshi live two-way audio. AR does not advertise these as working: source528 native Specialist Text explains AnyGPT text-only scope; source539 native Image & Video explains MiniCPM-o's video limit; source492 native Music & Audio displays Moshi's unsupported-operation reason and no Generate action. This closes the explicit limitation-presentation requirement, not model-pack installation, weighted inference or full donor modality parity; those remain PORT19-06/12/15. | GAP19-03/04/05; `artifacts/maintenance/port19-source528/native-text-workspace.json`; `port19-source492/native-omni-limit-check.json`; `port19-source539/native-ui-check.json` |
| PORT19-08 | Verify | Qualified checkout/dependencies,24 adapted nodes and AR callback transport are installed.467/468 native exact Hub download/shared Comfy binding and one real staged weighted VAE decode now pass, including CAS PNG/embedded graph provenance, Open output and exact Stop/cleanup.469 fixes Media fact overflow. Preserve missing-native-H3 and native Omni inference limits; reconcile cancellation/family coverage and the conservative transfer ledger against accepted evidence before declaring the whole family complete. | GAP19-06; `artifacts/maintenance/port19-source467/`, `port19-source468/`, `port19-source469/`; payload and creative transfer ledgers |
| PORT19-09 | Done | Shared FFmpeg/FFprobe and MIDI libraries retain qualified identities. Normal448 installed the bundled exact FluidSynth archive through native review/Install; the existing SoundFont is installed. One native acoustic-folk recipe produced a hash-verified three-second stereo PCM WAV, with zero remaining resources/processes and no page errors. Existing NumPy/candidate evidence is retained. Historical dependency metadata and the source optional-dependency ledger are reconciled; the qualified native pack and SoundFont remain accurately marked installable. | `artifacts/maintenance/port19-library-delivery448/native-fluidsynth-install.json`, `native-fluidsynth-render.json`, `native-animation-finish.json`; `config/product/vme-optional-dependencies.json` |
| PORT19-10 | Open | All 41 named donor video effects have compiler support and manual controls; installed source475 accepted a real 2s render, 48 decoded frames, reopen, preview and inverse restore with zero owned resources. The donor names generated and mix do not supply a generated waveform or a true mix: preserve visible unsupported status rather than copying the donor first-clip fallback. A real generated/mixed waveform remains a scoped AR enhancement. Source521 accepts typed CAS Speech audio/SRT/timing placement, render dependencies, and exact inverse with synthetic artifacts; fresh model-to-editor continuation and speech quality remain untested. Reconcile generated/mix waveform, keyed/animated transition-pair combinations, optional-pack activation and other explicitly unbound donor behavior against actual working donor paths. One plain fade pair passed native command, render, preview and inverse restore; keyed clip blends and color endpoints are accepted in their qualified scope. Source534 binds all donor effect-beat names and rendered keyframe names; eight registry-only keyframe declarations remain intentionally unsupported. 470/471 background patterns/motion/grain/two opacity curves and compact controls are installed/native accepted; generalized beat flash modes are an AR enhancement, not donor parity. Exact empty/multiple-clip analyzed-event membership is implemented; it is separate from mixed-waveform analysis. Reuse completed club_strobe/drop_flash, repeated numeric flash/vignette, four static key modes/spill and background pulses. | GAP19-07; `artifacts/maintenance/port19-source475/native-video-acceptance.json`; exact remaining-feature record in `config/product/creative-donor-transfer.json`; native446 receipts; `artifacts/maintenance/port19-voxcpm2-lock/native-transition-pair-final.json` |
| PORT19-11 | Verify | Saved composed preview is installed/native accepted in459/460, including stale/current revision behavior and duplicate-output reuse. Source484 closes one native Media→Whisper→subtitle roundtrip and page-reload/lost-response exact retry. Source489 settled native Video Editor at 1441×901 has no horizontal overflow or page errors; the initial loading-state screenshot was not counted. Source492 native accepted bounded editor import of a 5,763,167-byte PNG through the authenticated 4 MiB chunk route, CAS publication and project registration; exact inverse restored the original media bin, timeline and output, and the unreferenced QA artifact was removed. Native source492 also accepted a controlled second-chunk failure after exactly 4,194,304 bytes, page reload, named-project reopen, original-file reselect, resumed completion and exact inverse; the unreferenced QA artifact was removed. The 8 GiB ceiling remains untested; source507 accepted a native 38,345,753-byte H.264/AAC import, exact project inverse and QA-artifact cleanup. A plain fade transition pair passed native command, render, preview and exact inverse restore at revision 51. Source548 reopened that completed render by saved operation ID after restart, followed its Open video action to the exact Media artifact, and observed the download route. Source550 native downloaded the saved MP4 with the expected .mp4 name and exact 15,311-byte SHA-256, so physical export is accepted for this video. Reconcile remaining timeline/clip controls, background jobs and legacy-owner recovery against existing evidence before adding code. Windows VME remains outside the agreed donor scope. | [four-distro status](FOUR-DISTRO-STATUS.md); [video campaign](docs/reports/creative/2026-09-05-CREATIVE-AND-VIDEO-CAMPAIGN.md); source459/460 and source484 native receipts; `artifacts/maintenance/port19-source489/native-video-followup-settled.json`; `src/agent_rocko/ui/project-workspaces.js`; `src/agent_rocko/vme_application_services.py` |
| PORT19-12 | Verify | Every retained donor behavior and user parameter has an AR-native manual control and, where intended, a callable orchestrator tool/skill. The retained 46 Linux VME tool records currently split 31 composed, 13 conditionally composed behind Omni/TTS readiness, and two intentionally retired. Nine VME prompts split seven composed, one conditional Omni, one intentionally rejected raw JSON builder; the seven Omni/TTS skill packages split three composed and four conditional. Current AR routing contains the VME specialist skills. Verify these existing equivalents against installed manual controls and downstream Omni/TTS activation before closure; avoid donor servers and raw aliases. | `config/product/four-donor-behavior-dispositions.json`; `config/migration/ui-control-transfer-ledger.json` |

### UI, model management and ordinary user workflows

| ID | Status | Required outcome / completion boundary | Source |
| --- | --- | --- | --- |
| PORT19-13 | Done | Recent-workflow focus, exact off-page agent lookup and global work navigation are repaired and installed. Native437/438/440 checks retain workflow opening, cross-owner navigation, drafts/disclosures and stale-review invalidation. Broader UI acceptance remains PORT19-15. | A414-02, A434-02; `artifacts/maintenance/native437-workflow.json`, `native438-agent-identity.json`, `native440-process.json` |
| PORT19-14 | Done | Installed437 has exact schedule create/edit and optional goal-deadline controls. Native create/edit roundtrip retains all nanoseconds and 60.000000001-second interval; test reminder remains paused. Existing bounded dispatch is unchanged. | GAP19-01; `artifacts/maintenance/native437-reminder.json`; `port19-ui-checks.json` |
| PORT19-15 | Verify | Finish native-app usability acceptance across changed surfaces: responsive window resizing, optional resizable Chat/Canvas, useful browser side panel, readable concise labels, progressive disclosure, keyboard access, clear failures/tool progress/cancellation, tasteful informative animation and no obstructive toasts. Source487 closes Media Library newest-first page/copy mismatch with native 24-card readback. Source489 closes the observed Hub Browse result hidden below 20 cards; its installed native screenshot shows the exact repository and declared architecture in view. Source493 native checked concise Speech/Video Editor copy with no page errors or horizontal overflow. Source494 native checked that the VibeVoice-only reference control is absent on Bark and present on VibeVoice. Source506 accepted the balanced Install layout; source522/523 accepted plain saved Chat/Render failures and collapsed diagnostics at 1441 px. Source525 makes the Video Editor project card a compact full-width status row above the inspector; native 1441/900 px screenshots have no unused right rail or horizontal overflow. Source526 adds bounded file/byte feedback during reviewed pack acquisition; its active projection is concurrency tested and native inactive route/UI are accepted, while VoxCPM2 completed a fresh 4.96 GB native reviewed download with progress. Source548 native saved-history reveal and visual-only transition draft pass at 1441/900 px with no overflow or page errors. Broader UI remains Verify for remaining surfaces and progress. | HOV-13; [UI blueprint](docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md); `artifacts/maintenance/port19-source487/native-media-final.json`; `port19-source489/native-hub-browse-final.json`; `port19-source525/native-layout-final.json`; `port19-source526/native-progress-read.json`; UI transfer ledger; user directives |
| PORT19-16 | Done | Installed446 native gallery saves/reloads tags (including a comma), collection, notes and pin; draft survives Grid/List change and exact organization values are restored. Existing396 cancellation/concurrency/retry regression evidence is retained; no new native cancellation trial is claimed. | [gallery repairs](docs/reports/creative/2026-09-15-MEDIA-GALLERY-REPAIRS.md); `artifacts/maintenance/native446-gallery-roundtrip-finish.json` |
| PORT19-17 | Verify | Saved encrypted HF token synthetic save/remove/reload, candidate Xet transfer, and an exact ungated 319 MiB Hub download/progress/reuse are accepted. Installed image477 has huggingface-hub1.29.0 and hf-xet1.6.0. Source489 native search returned 20 Qwen3.8 GGUF repositories and Browse displayed exact repository config architecture; live exact reads identify the declared dense Qwen3.8-27B GGUF and MoE Qwen3.5-35B-A3B. Unknown families stay unknown rather than being inferred from filenames. No expert count is claimed. Gated download still needs a legitimate token/model; reconcile interruption/resume before closure. | [HF/Xet checkpoint](docs/reports/creative/2026-09-05-HF-ACCESS-XET-CHECKPOINT.md); `artifacts/maintenance/port19-source467/native-download-accepted.json`; `port19-source488/native-hub-architecture-final.json`; `port19-source489/native-hub-browse-final.json`; [Qwen dense](https://huggingface.co/docs/transformers/main/model_doc/qwen3_5), [Qwen MoE](https://huggingface.co/docs/transformers/v5.6.2/en/model_doc/qwen3_5_moe); A416-01, A355-05/06 |
| PORT19-18 | Verify | Reconcile complete Buun/vanilla and LM Studio controls: GPU UUID/placement, supported split modes, offload choices/help, context, slots/sequences, KV/cache, reasoning and load/unload options. Use LM Studio SDK lifecycle and endpoint inference. The published SDK load config has no parallel-session setter; the REST list reports `parallel` readback. AR currently enforces one active request per SDK-owned instance and supports multiple owned instances. Expose only parameters actually supported by the selected route, preserving working Buun four-slot evidence and the one-GPU TurboQuant/VBR constraint; no new llama forks. | A355-02/05/06; [local-runtime audit](docs/reports/runtime/2026-09-14-LOCAL-MODEL-RUNTIME-AND-CONTEXT-AUDIT.md); [SDK load config](https://lmstudio.ai/docs/typescript/api-reference/llm-load-model-config); [REST list](https://lmstudio.ai/docs/developer/rest/list) |

### Harness outcomes retained within the full-app plan

| ID | Status | Required outcome / completion boundary | Source |
| --- | --- | --- | --- |
| PORT19-19 | Done | Installed context13 allocates exact archive pages within actual encoded next-turn capacity, preserving cursors, permissions, mixed-batch ordering and old replay. Saved435 reproduced offline: 43,726 bytes becomes31,039 within31,050 at unchanged16K; crash/restart and8K/16K tests pass. No new model-authoring success is claimed. | A435-02/A424-01; `artifacts/maintenance/port19-context-checks.json`; installed437 |
| PORT19-20 | Done | Installed discovery25/routing2.35 clarifies restricted regex syntax; discovery1-24 and old context contracts remain available for replay. | A435-01; `artifacts/maintenance/port19-context-checks.json`; installed437 |
| PORT19-21 | Verify | Validate useful Grok/local mixed-role work, reviewer fit, bounded retry and early failure detection. Distinguish model failure from harness/test setup errors. Reuse current Qwen/Grok evidence; use Codex fallback when needed, not repeated identical failed trials. | A355-03, A350-04/A355-04; Final435; Grok/Qwen reports |
| PORT19-22 | Done | Current source semantics and retained65 repair/409 live evidence reconciled. Installed472 native Process reopens the accepted409 workflow with completed worker/reviewer tasks, Rocko ownership, delivered completion and clear resources; Team restores174 direct reports and the bounded private inbox. No new model trial or old suite replay. Provider fit, broader UI and deployed self-install/recovery remain separate rows. | `artifacts/maintenance/port19-orchestration-reconciliation-20260921.json`; `artifacts/maintenance/port19-delivery472/restored-workflow-acceptance.json` |
| PORT19-23 | Verify | Preserve complete searchable archives alongside bounded working context. Source290/295 accepted explicit permission-scoped parent block inheritance and worker/reviewer per-attempt snapshots, including nested-parent continuation; no automatic cross-agent federation is claimed. Native source536/548 search and saved-message readback pass. Reconcile CLI/native context ownership, retained capsule/stream lifetime, metadata and opt-in capture; semantic ranking and reference-safe reclamation remain open. | HOV-03/04; A250-01/A336-01, A237-04/05; [memory port](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md) |
| PORT19-24 | Verify | Reconcile all retained TQ tool/profile/skill semantics, including 59 profiles, with actual role/tool-floor and procedure selection. Keep descriptions concise and load skills only when relevant. Missing/partial historical records are investigation leads, not automatically 252 fresh implementation tickets. | HOV-05; exact donor snapshot; [skills audit](skills_report/gpt6_astra_skills_audit.md) |
| PORT19-25 | Verify | Close remaining general-project workspace/index/preview/run/debug behavior and manual patch parity; preserve review, checkpoints, comparison and controlled Git publication. Ordinary project work needs evidence beyond editing AR fixtures. | HOV-08; A350-02; [completion gate](docs/reports/harness/2026-09-13-TQ-HARNESS-COMPLETION-GATE.md) |
| PORT19-26 | Verify | Reconcile browser automation/search, artifact/file work and intended connector/account/credential workflows, plus supported MCP/ACP/SDK/headless surfaces. Observational recursive routes are not effect-capable automation. Implement selected retained equivalents without adding every historical competitor feature. | HOV-10/14; TQ dispositions and source inventories |
| PORT19-27 | Verify | Keep installed self-awareness mappings accurate and complete the present-day candidate/check/review/install/health/rollback/original-task-resume chain. Distinguish candidate authoring from successful deployed self-building. This remains a capability goal, not a prerequisite for Codex finishing the ports. | HOV-07/09; transactional self-build reports and recent installed receipts |

### Reliability, resource use and maintenance

| ID | Status | Required outcome / completion boundary | Source |
| --- | --- | --- | --- |
| PORT19-28 | Verify | Recent normal native restarts took 133.505s (source486), 140.687s (487), 140.689s (488), and 140.473s (489); these are observations, not a controlled cold-start diagnosis. Source487's first UI check overlapped an automatic CLI update lease, while final Media acceptance was idle. Measure current cold startup, responsiveness, concurrency and retained-state I/O without repeating unchanged load tests. Keep foreground UI responsive, bound work/memory and reclaim owned CPU/GPU/process resources. Reconcile automatic CLI update fallback/reachability without pinning stale releases. | HOV-11; COLD-STATE-AUDIT-DEADLINE-223, A364-02; `artifacts/maintenance/port19-source486/native-start.json`, `port19-source487/native-start.json`, `port19-source488/native-start.json`, `port19-source489/native-start.json`; startup/runtime reports |
| PORT19-29 | Verify | Close reference-safe storage reclamation, retained ownership/lifetime and runtime backup/disaster recovery gaps. Never delete referenced archive artifacts or blindly replay ambiguous effects. Workspace cleanup is not runtime recovery acceptance. | HOV-12; A237-04/05; RETAINED-RUNTIME-BACKUP, HISTORICAL-INTERPRETER-CRASH |
| PORT19-30 | Done | Maintenance pruning preserves current/rollback/pending build identities, including copied generations, plus registered WSL roots, disks and linked paths. Six isolated PowerShell behavior checks pass; no real cleanup performed. Native backend comments are corrected and compiled. | BUG19-01/02; `artifacts/maintenance/port19-build-retention-checks.json` |

### Retained improvements and conditional work

| ID | Status | Outcome / scope boundary | Source |
| --- | --- | --- | --- |
| PORT19-31 | Later | Granular sample resynthesis remains explicit future creative work. Do not claim it is implemented or use it to block unrelated donor parity. | GAP19-02 |
| PORT19-32 | Later | POSIX native HTTP bridge TLS if that native host/platform path enters supported scope. Windows WinHTTP is unaffected. | GAP19-08 |
| PORT19-33 | Later | Useful learned-procedure promotion and fair competitive benchmarking; adapt selected research to AR's existing authorities. No new frameworks or research side quest is required to finish current donor workflows. | HOV-15; master overview's competitor table |
| PORT19-34 | Later | Optional removal of unused native stub with regenerated build provenance, and separation of inert TTS installer evidence from runtime files. Keep guards and evidence until an explicit archival/rebuild change. | DC19-08/09 |
| PORT19-35 | Done | Installed source504 exposes an explicit **Connect for status** action on idle saved Speech work. It starts only the owned gateway, then owner-checked status and verification read the exact retained completed Parler job; no model load or worker occurred. Native narrow/wide UI, zero broker resources, normal gateway shutdown, and final Ready relaunch passed. It does not claim offline terminal snapshots after the donor job itself expires. | `artifacts/maintenance/port19-source504/{preflight.json,installation.json,native-acceptance.json,native-cleanup.json,native-final-start.json}`; PORT19-05/15 |

### Execution order and evidence rules

**Whisper placement follow-up/source453:** before weighted CPU acceptance, source
inspection found that `tts_worker.transcribe()` called Whisper's lazy weight loader
without the worker's resolved device. That could allocate CUDA weights despite a
CPU worker reservation. It now explicitly forwards `_device`; two CPU/GPU behavior
checks verify placement, per-request authorization and cache reuse, and the existing
local-only loader guard passes (three checks0.44s; Ruff clean).452 installation
passed in77.094s with474 packages unchanged but was deliberately not launched.
453 installed only this worker/test follow-up in75.623s over the installed452
batch. All2,153 source files and474 unchanged packages verified; one native restart
is now issued to qualify both. No CPU transcription success is claimed yet. Conservative
Whisper family GPU admission also remains an explicit limitation: the base request
was rejected at11.5GiB required despite its smaller content; do not bypass reserves.

**Source452 frozen/install issued:** nine exact source/test overlays, manifest
`98109b8e60035b76f9f9eb99655947e8804d4a1c2e993c37184d978e7811e9cd`.
23 distinct focused checks pass across the related runs; no full image/library
build. Native451 also exposed an unload review mismatch: the UI retained its CPU
device selection while the unload wire contract intentionally targets all model
workers and returns device:null. The client now compares the actual submitted
device identity; one lifecycle regression passes with retained CPU selection.
A successful load also clears a stale startup-status error (pending-status
regression updated/passes). The prior native failure is preserved separately.
Clearing that old UI-only device draft allowed one actual native SpeechT5 unload
to pass, without reloading or regenerating. Native451 then shut down idle. See
`port19-source451/native-speech-unload-cleared-device.json` and
`port19-source452/native-shutdown.json`. Inspect452 installation before restart.

**Source451 native acceptance and bounded452 repair batch:**451 installed offline
in84.925s and restarted in143.85s; all474 packages and component state unchanged.
Comfy review now succeeds. Its first real CPU start reached ready in85.326s, but
the UI expected the launch ID where the backend returns the prefixed worker ID.
The same mismatch would misaddress Stop after a successful start. Source now
checks both exact runtime/worker IDs and reviewed port/dedicated placement,
converts only an owned selected worker to its launch ID for Stop, and consumes
the start review before issuing the effect. Native Supervisor status followed by
Stop cleaned the existing worker with zero resources; no Start replay occurred.
Receipts: `port19-source451/native-comfy-lifecycle-after-refresh.json` and
`native-comfy-stop-reconcile.json`. Installed acceptance of the repair is pending.

**PORT19-05/12 Whisper manual lifecycle and truthful verification:** auxiliary
Whisper was omitted from Runtime's synthesis-only model list. Source now includes
catalog auxiliaries in lifecycle choices without adding them to synthesis, and
preserves auxiliary selection after load/status refresh. Eight speech UI checks
pass. Native451 SpeechT5 CPU load passes in26.026s with the selected Runtime view
and effect observer retained. A native Whisper transcription attempt failed before
inference because automatic cuda:0 placement had9.8GiB free against11.5GiB required;
retain `native-whisper-roundtrip.json`. Next use the new manual CPU placement;
do not lower memory reserves or blindly replay the failed operation. Also repaired:
the donor gateway returned success/1.0 when requested Whisper verification hit an
ImportError. It now raises an actionable failure; one direct regression passes.
These source repairs await452 installation. Managed Whisper installation itself
already passed on450; weighted transcription remains pending.

**PORT19-28/15 Comfy cold-read diagnosis, open:** native451's first catalog read
completed server-side in6361.824ms after the UI deadline. Existing append timings
attribute the delay to serialized synchronous observability writes: started-audit
3383.937ms and completed-audit2969.808ms; catalog work between them was about6ms.
The completed append spent2350.434ms committing and444.821ms waiting for the lock.
One explicit native Try again recovered. No mutation was replayed, no durability
setting weakened, and no speculative storage rewrite or timeout increase made.
`port19-source451/cold-read-correlated.json` retains all16 correlated log events.

**PORT19-08 native review JSON ordering, repaired/source451 installing:** native450
Check start returned a valid CPU plan, but ComfyClient compared raw serialized
object ordering against its request, rejecting the server's alphabetically ordered
JSON. Start remained disabled; the saved request list proves zero effectful Start
requests. Source now reuses the existing validated launch normalizer, including
canonical GPU-budget key order; GPU sequence order and all setting identities stay
strict. One regression accepts reordered keys and rejects five actual setting
changes. A bounded search of other UI client JSON comparisons found no other raw
object equality of this kind. `port19-source451` contains only the client/test
overlay over accepted450; offline installation is issued. No full image build.

**PORT19-05 Whisper managed activation:** native450 review, download and Install
pass with no page errors (`port19-source450/native-whisper-install.json`). This
qualifies managed content activation; weighted transcription is the next boundary.
Normal450 then shut down idle through its native control, with zero active broker
resources. Source451 restart and Comfy native lifecycle follow installation.

**Source450 UI follow-up, installed and running:** native449 exposed a material
workspace remount bug: Speech's unhandled product-state update disposed a pending
load and later cleared the selected synthesis operation. The worker itself loaded
successfully; a read-only observation confirmed `speecht5-1` ready on CPU, without
reissuing Load. Speech, Omni and Comfy now retain their own mounts and explicit
status controls across product pulses. Three focused pending-operation tests pass.
The stale idle prompt during load is removed (one regression passes), and the
Install error names the actual Refresh button. Artifact transcription now uses
the existing bounded effect deadline instead of the30s read deadline (one focused
client check passes). These six source/test overlays are installed in
`port19-source450`: offline install84.932s, one-shot restart146.558s, all three
changed UI assets verified. All474 libraries and installed component state are
unchanged; no image or library rebuild. One native Comfy lifecycle is issued in
`native-comfy-lifecycle.json`; inspect before any continuation.

**PORT19-05 native SpeechT5 output:** after the repaired native download/install,
one native generation and output import produced a hash-verified5.64s mono16kHz
PCM WAV (`56e61e8f24d8cba46e117b02522eb73b9ca71c2c2cd9e96a0c10b6462789a397`).
RMS2217.63/peak19846 confirms non-silent output, not perceptual approval.
`port19-source449/native-speech-generate.json`, `native-speech-output.json` and
`native-speech-load-observation.json` preserve actual backend success separately
from the original load-response observer, which was stopped after the UI remount.
Do not replay that successful synthesis. Whole-app native shutdown subsequently
unloaded the worker and gateway and verified zero survivors, leases, activities,
process bindings or cleanup debt. The shutdown browser closed before its response
body could be captured; `port19-source450/native-shutdown.json` retains that
observer error and reconciles the exact successful durable shutdown, without replay.
Whisper roundtrip, direct unload/restart controls and broader engine acceptance
remain open.

**Source449 installed and running:** the existing offline source
installer completed in91.398s, without rebuilding the448 library image. All2,153
installed source files match the prepared manifest;474 distributions and installed
component state are unchanged, and native coherence/runtime integrity checks pass.
`port19-source449/installation.json` records the exact boundary and rollback copy.
The one-shot native launch passed in157.388s; `native-start.json` binds all six
served UI assets. Native SpeechT5 review/acquisition/install now passes with no
page error (`native-speecht5-install-after-refresh.json`); one CPU load is issued
in `native-speech-load.json`. HF redirect, Comfy startup Stop/status/deadline, keyed animation and
UI feedback fixes are installed; native acceptance follows. Edge/Comfy catalog/
graph/SBOM changes remain outside this source-only batch. Do not replay the
successful installer, library qualification, music render or animation render.

**PORT19-28/15 first Install catalog read, open:** on source449's native restart,
the first catalog read timed out. The install driver consequently found no Search
control and stopped before any component request; this was not an acquisition
failure. One native Refresh recovered immediately. Saved native screenshots/ARIA
are `port19-library-delivery448/native-source449-install-screen.json` and
`native-source449-install-refresh.json`. The error help also names an obsolete
"Refresh authoritative state" control while the visible button is "Refresh".
Investigate the material cold-read delay; do not retry successful downloads.

**PORT19-06 MOSS source activation:** normal448's native review and Install passed
for `omni.moss-source`, with no download or model load and no page error. Both
MOSS synthesis weight packs remain separately blocked/unqualified; this is shared
source activation only. Evidence: `port19-library-delivery448/native-moss-source-install.json`.

**Source449 delivery preparation:** the accumulated runtime/UI repairs can use
the existing offline `setup.sh` source-refresh mode, retaining the qualified448
libraries, rootfs and unchanged catalog/graph. No new full image build was issued.
Edge/Comfy catalog/graph/SBOM metadata changes remain a separately tracked delivery
batch. The read-only preparation first caught uppercase envelope SHA representation,
then eleven intentionally excluded host-only files and the builder-generated native
receipt. These were maintenance baseline assumptions, not application failures;
`port19-source449/baseline-inspection.json` confirms2,141 source matches and the
single published native receipt difference. Preparation resumes with the real
published receipt and normal builder's explicit file boundaries. Do not treat the
source patch as a newly built portable image or replay an issued installation.

**PORT19-08 startup deadline mismatch:** preflight inspection of native448's
Workflows controls found ComfyClient used its30s effect timeout for Start, although
the existing supervisor permits600s and the retained cold qualification took213s.
No native Start was issued into that known mismatch. Later source gives startup
its own660s transport deadline (600s readiness plus cleanup), while status/planning
and other controls retain their short limits. This aligns existing lifecycle
boundaries; it adds no model retry, new supervisor, or longer backend startup limit.
Normal Start/Stop acceptance remains pending the combined post448 installation.

**PORT19-09 normal activation accepted:** native448 FluidSynth review/install and
one acoustic-folk generation pass. Output is132,300 stereo PCM16 frames at44,100Hz
(3s), hash `6d0c0788320e306660a3dd6ea89fd5b60b01fcd28644889f5edb6a5902b2c7e4`;
active leases, activities, processes and cleanup debt are all zero. The preexisting
SoundFont was observed installed and reused. No reinstall or duplicate render.
The older optional-dependency ledger and assertions incorrectly retained the
pre-qualification FluidSynth gate; that gate and six stale source hashes are now
reconciled to the exact installed448 manifest. Five distinct dependency checks
pass across the original run and the two corrected checks; failed receipts remain.
See `vme-dependency-ledger-reconciliation.json` in the448 evidence folder.

**PORT19-15 composer follow-up:** native output said Audio ready but offered no
player action; status was disabled while generation was pending, and Recover was
enabled after success. Later source adds Open audio via the existing Media player,
independent status inspection with stale-response rejection, and recovery only for
an observed indeterminate operation. One focused pending-generation/UI regression
passes. Composer copy is shorter; install-review technical identities are collapsed
under Review details while readiness, download/disk size and approvals stay visible.
These UI changes are not installed448. Explicit mid-render audio cancellation is
still absent from its application action contract; do not advertise a Cancel control
until an owned backend cancellation path exists.

**PORT19-04 redirect repair verified in source:** all22 focused acquisition checks
pass. One234-byte live HTTPS fetch through the repaired downloader verifies the
exact failed file hash and relative query redirect, without a cache or installation
mutation. See `pack-redirect-checks.xml` and `pack-redirect-source.json` in the448
folder. The full managed SpeechT5 acquisition still requires the next installed batch.

**Native448 continuation (September20 UTC):** the normal native editor's numeric
flash animation passed preview, apply, one Linux render and exact inverse. Project
`QA Creative Video 20260905` is restored at revision16; the other track-events
project remains revision7. Decoded output shows the intended middle pulse, no
page errors, and zero active/resource-cleanup counts. Reuse
`port19-library-delivery448/native-animation-apply.json` and
`native-animation-finish.json`; do not replay those edits or render. The compact
animation-point layout is a later source-only UI fix: its first native CSS preview
reduced row height159.6 to101px without overflow; removal of the repeated hint
followed that measurement and is not an installed acceptance claim.

**PORT19-04/05 acquisition defect:** the first normal SpeechT5 review passed, but
its one acquisition failed before any blob completed; installation was not issued.
The downloader mistakenly rejected HF's same-host `etag` query redirect and also
lacked its signed CDN transport host. Read-only response metadata confirms both
redirect forms and exact expected lengths. See `native-speecht5-install.json` and
`speecht5-redirect-diagnosis.json` in the448 folder. Source repair preserves immutable
query-free lock URLs, exact byte/hash checks, cancellation and lease cleanup, while
allowing transient signed queries only on qualified HTTPS hosts. The observed HF
CDN is admitted only when an HF source is in the reviewed bundle. Fixed safe
transport diagnoses now reach the UI/log instead of an opaque generic failure;
signed URL values remain private. This belongs to the uninstalled post448 batch;
normal acquisition/installation and weighted speech acceptance remain open.

**Installed448 (September20,02:58UTC):** the qualified replacement completed once
and the exact expected build is Ready. Normal CPython3.14 inventory contains474
distributions; all nine requested shared groups match their exact pins. The
activation observer measured3451.146s including the retained-data replacement.
Native WebView is connected and displaying the normal app. This closes delivery
of that shared-library batch, not managed model activation or weighted usability.
See `artifacts/maintenance/port19-library-delivery448/installed-python-inventory.json`
and `activation-resume-progress.json`. Native acceptance is in progress; no repeat
build, qualification or launch is needed. Post448 source fixes remain separate.

**Donor-index reconciliation (PORT19-01):** current policy2.35.0 and service
bindings already match the retained production basis. All seven existing checks
pass in32.87s, including fail-closed rejection of stale policy evidence. No code
change or weakened validation was necessary. This closes the old six-failure
sub-item, not semantic parity across the412 donor records; historical disposition
counts remain unchanged. Evidence: `artifacts/maintenance/port19-donor-index-checks.json`.

**Current build checkpoint (September19):** the combined source445 dependency
build stopped after440.908s: `spacy-pkuseg==1.0.1` and `mojimoji==0.0.13` require
`g++`, absent from the qualified lean base. The older library qualification
environment did contain the compiler. This is a real environment mismatch, not
a package-version conflict. Both unchanged releases now have exact compiled
Linux CPython3.14 wheels: native imports and normalization passed in98.622s;
four platform/interpreter checks and23 delivery/root checks passed. Source446
(1,929 files; nine overlays) freezes this correction. Its separate build passed
in1,809.491s (started18:43:24UTC), including exact122-root dependency verification
and a9,848,780,800-byte image. Attempt2 passes Fresh344.390s,
Relocated396.450s and Mixed554.478s against that same image. The reviewed catalog
transition to revision16, preparation, registration and arming have completed.
The one-time normal launch at20:03:36UTC switched Windows files and began retained
Linux data preservation; exact installed health completed21:32:46UTC, and native
UI acceptance subsequently passed (details below).
No compiler is added to the product. Sources443/444 were frozen
preparation snapshots, not separate full portable builds. Source445 contains
1,927 files and combines the shared creative/Comfy dependency closure, VoxCPM
inference library, video controls, Projects readability changes and qualified
guardian fixes. The builder now accepts an explicitly hash-bound qualified
guardian/source bundle; otherwise it preserves the base guardian. Its focused
checks passed (44 collected cases plus54 subtests, including imported duplicate
fixtures; this is not44 distinct tests). The prior normal runtime was442 with
the separately qualified guardian maintenance update. Build requests were initially
prepared against copied state; the exact live transition was applied only after
qualification. Do not replay activation. Preserve
the failed445 build receipt; the next changed attempt needs separate evidence.
Evidence:
`artifacts/maintenance/port19-shared-runtime/source445-qualification.json`,
`artifacts/maintenance/port19-guardian-release/qualification.json`, and
`artifacts/maintenance/port19-library-delivery445/build-result.json`,
`artifacts/maintenance/port19-library-delivery445/native-wheel-build.json`, and
`artifacts/maintenance/port19-library-delivery446/build-result.json`.
Batch related changes, run targeted checks first, then package and verify the
installed result. Do not rebuild for each small edit or repeat passed checks
without a changed dependency or a concrete failure.

**446 qualification setup correction (PORT19-28):** the first Fresh check
stopped before candidate startup because normal AR still occupied10190; WSL
distros share loopback ports. This was an operator/test orchestration error,
not a library failure. The324.159s attempt is preserved. The Windows qualifier
now rejects occupied required ports before image hashing/import; six focused
checks pass, and the real busy-port refusal took1.84s without stopping its owner.
Normal AR was then shut down through its native button with all resource counts
zero. Separately named attempt2 passed all three profiles on the same image; no rebuild or live
catalog change. Evidence: `port19-library-delivery446/fresh-port-preflight-checks.json`
and `qualification-attempt2-progress.json` under `artifacts/maintenance`.

**Background-pulse delivery (PORT19-10/15):** both existing Linux FFmpeg pixel
cases pass, verifying timeline timing, first-binding precedence, unchanged tail
and unaffected foreground. Their three source/test hashes match frozen446, so no
additional build is needed. The native446 acceptance now also covers the visible
background controls and exact inverse restoration. The first Linux attempt
collected no tests because the isolated runtime did not include pytest; its failed
receipt is retained. Temporary pytest tooling was then installed outside product
packages and removed after the two cases passed (27.73s;83.716s including tooling).
This is source rendering acceptance, not installed UI acceptance. Evidence:
`artifacts/maintenance/port19-vme-background-beats/linux-pixel-checks-attempt2.json`.

**MOSS source activation (PORT19-04/06, source only):** the loader's old
`components/omni-moss/source` directory did not match the general pack manager's
`component-pack-views/components/<id>` projection. A small explicit
`omni.moss-source` content pack now carries37 unchanged qualified upstream files,
Apache license and SBOM (456,161 bytes total), with no network, venv or model
weights. Loader paths now agree with the installer and verify the locked source
before importing it. Offline install/verify/release, packaging inclusion, source
tamper/extra/missing/link refusal and transfer/inventory checks pass (12 distinct cases).
The first same-size tamper fixture accidentally wrote the same first byte;
its corrected byte-flip case passed separately without rerunning the ten passes.
This is an additional source component, not a newly completed model engine.
It was implemented after446 froze and is **not in that running build**.
Managed normal-app installation and trained-model synthesis remain pending.
Evidence: `artifacts/maintenance/port19-moss-source/source-pack-checks.json`.

**Comfy source follow-through (PORT19-08, source only):** the previously exercised
0.20.1 archive is exactly preserved as817 unchanged files (39,246,870 bytes) under
`engines/comfy/upstream`, including empty Python initializers and GPL license.
It uses the existing immutable bundled-source delivery; the artifact/CAS database
is unchanged. The supervisor now resolves that real source path and passes
upstream's persistent base/user-directory controls. A small generated path config
retains checkout custom nodes while models stay in shared persistent state.
Three focused checks pass in8.04s, including the actual upstream path parser and
existing private process start/stop; Ruff passes. The real supervised startup
then exposed a missing persistent `custom_nodes` directory (22.94s, exact cleanup
verified). The supervisor now creates it; the strengthened upstream path check
passes separately in3.58s. Attempt2 timed out during startup in130.565s and
verified process/port cleanup. That probe imported source from the Windows mount,
unlike packaged Linux execution. Attempt3 uses an exact Linux-owned source copy
with the same120s startup deadline to distinguish setup latency from product
startup behavior. Attempt3 also timed out (150.277s total including21.707s source
staging), progressing through Torch/CPU attention initialization. Owned process
and port cleanup passed. The mounted filesystem is therefore not the sole cause.
Keep startup latency open; isolate the slow import after image qualification
finishes instead of repeating full startup or increasing the deadline. All three
attempts are retained; no passing runtime claim yet.
The first import-only diagnostic captured Torch's optional device-backend
`importlib.metadata.entry_points()` scan at30s, then exited because the diagnostic
caller had not created its requested user directory. The corrected diagnostic
creates that directory and measures the remaining stages without starting a
service or model. This setup error is retained separately from product failures.
The corrected import diagnostic measures `comfy.utils`52.833s and
`execution`62.161s. Its direct `server` import then fails on `utils.install_util`;
that diagnostic does not follow all of `main.py`'s prior initialization and must
not be treated as a demonstrated normal-start failure. The smoke's120s total
startup limit was inadequate for the measured115s first two stages; the product
already defaults to600s. Next actual-main acceptance must use the product policy
and preserve import/exit feedback, without changing production timeouts. Cold
library metadata scanning remains a measured optimization lead, not a model issue.
See `startup-import-profile-attempt2.json` and its traceback log.
Source-only follow-up uses PyTorch's own `TORCH_DEVICE_BACKEND_AUTOLOAD=0` default
for Comfy's built-in CPU/CUDA launch, while preserving explicit overrides. The
installed Torch source confirms this controls external-device plugins only.
Ruff passes; this is not a measured speed improvement.
No import cache, monkeypatch, production timeout change or new runtime fork added.
These changes are after frozen446. Normal-app delivery, AR bridge-node activation
and weighted workflows remain open; no source-only engine completion is claimed.

**Comfy runtime and shared startup repair (PORT19-06/08/28, next source batch):**
actual-main attempt4 reached a serving Comfy instance but AR rejected readiness
because its30-second listener reservation expired during cold imports. It also
reported a SQLite path still pointing into the immutable checkout. Cleanup
passed; this is a product startup defect, separate from the earlier test setup
errors. The supervisor now renews its existing listener/resource leases during
startup without advertising readiness, and routes the database into persistent
per-instance user state. Five targeted cases pass in13.27s, including delayed
startup, H2 renewal refusal/cleanup and upstream database-path parsing.
Actual-main attempt5 then passed in219.181s: ready, persistent SQLite integrity,
exact64x48 output pixels, owned process cleanup and closed port. The installation
was concurrent;213.125s readiness is an observation, not a latency benchmark.
The same startup-renewal omission was found and repaired in TTS, generic Omni
and MiniMax; the local-model worker already protected its startup listener but
needed resource renewal. Six related ownership/start/recovery checks pass in7.89s
and the real MiniMax startup/cleanup fixture passes in9.31s. No new framework,
model load, extended startup deadline or build was added. These fixes are not in
frozen446. Evidence under `artifacts/maintenance/port19-comfy-source`:
`supervised-runtime-attempt4.json`, `supervised-runtime-attempt5.json`,
`startup-lease-and-database-checks.json` and `related-startup-lease-checks.json`.
Evidence: `artifacts/maintenance/port19-comfy-source/source-layout-checks.json`
and `supervised-runtime-attempt3.json` in the same folder.

**OuteTTS compatibility work (PORT19-05, next source batch):** donor-pinned
revision `f5eac6e70d792844c6a6959d900a47af2c061a5b` imports unused optional
backends eagerly and globally replaces Transformers generation behavior. The
staged HF/V3 adaptation defers backend/playback/transcription imports until use,
uses a per-call public logits processor for the existing64-token repetition
window, and preserves caller generation settings and new-token budgets. It uses
the already-qualified shared DAC library; no donor custom DAC loader replacement
is copied. Pristine source, archive hash and every changed file are retained in
`artifacts/maintenance/port19-outetts-source`. The candidate is not installed:
isolated Linux import/generation/audio qualification is in progress, with no
pretrained weights or GPU allocation. Source staging alone does not qualify the
engine or close PORT19-05. The AR worker also replaced explicit zero temperature
and top-k settings with defaults. It now defaults only missing/null settings;
three worker regressions and Ruff pass (`worker-controls-checks.json`). This
worker correction is after frozen446. The first isolated Linux candidate passed
six checks (dependency compatibility, imports without global mutation, windowed
penalty, actual offline tiny-model generation, bilingual tokenization and audio
resampling), then exposed non-finite samples when normalizing silence. The
candidate now preserves audio below the loudness gate and rejects empty or
non-finite input. Only this changed codec path is being rechecked; all other
package payload files must match the prior candidate exactly before reusing the
six passing checks. Original failed receipt: `linux-runtime.json` (320.778s,
concurrent installation I/O; not a performance benchmark). The repaired codec
passed finite-sample/length checks for short/full-length silence, quiet signals
and sine waves, plus rejection of empty/non-finite inputs in306.291s. Six earlier
checks are reused against byte-identical package files. The exact
`outetts-0.4.4+agentrocko.2` wheel and MeCab1.0.12 pin are integrated into the next
shared graph without changing existing dependency versions. Evidence:
`linux-runtime-repaired.json`, `staging2.json`, `source-integration.json`. Native
installation and model/DAC asset activation remain pending; no new image build
was started for this change.

**Dia library completion boundary (PORT19-05, next source batch):** donor-pinned source
`876125e461a03b157ec905b0fe8b57a0f8b9e7a0` is preserved unchanged under
`artifacts/maintenance/port19-dia-source`. Its package pins Torch/Torchaudio2.6
and Triton3.2 and includes a Gradio demo dependency. Shared-runtime inference
compatibility now passes four actual Linux checks: declared dependencies,
inference imports without Gradio, local tiny-checkpoint roundtrip and real
encoder/cross-attention/cached-decoder agreement with causal batch inference.
All donor model code is unchanged. The inference wheel keeps Gradio as an
optional demo dependency and uses the existing exact shared Torch stack. The
278.073s run includes slow native-library loading observed by one diagnostic
trace; it is not a model-performance benchmark. Exact
`nari-tts-0.1.0+agentrocko.1` is integrated into the next graph, and two graph/wheel
checks pass in7.75s. No pretrained weights, GPU, normal-product mutation or new
image build. Evidence: `linux-runtime.json`, `staging.json`,
`source-integration.json` and `graph-checks.json` in that source folder.

**Fish library and ownership repair (PORT19-05/28, next source batch):** donor-pinned revision
`781bf1cd7afef831fc58928a6444a2161449dae5` is preserved unchanged in
`artifacts/maintenance/port19-fish-source`. Concrete activation blockers found:
the model thread never signals its initialization event after a load exception;
AR launches that thread before validating/loading the codec, so a partial load
can leave it outside `_model_obj` cleanup; AR passes the precision setting string
instead of the resolved Torch dtype into `TTSInferenceEngine`; the reference
loader calls removed `torchaudio.list_audio_backends`; and the codec module
requires a checkout-level `.project-root` marker at import. These are repaired
in exact `fish-speech-0.1.0+agentrocko.1` and the AR worker. The library now
propagates startup exceptions through a standard Future, retains/joins its model
thread, uses current audio decoding, and defers training/demo imports. AR owns
the codec/engine before launching that thread, forwards the resolved Torch dtype,
and retains a failed-shutdown owner instead of claiming success or stacking a
replacement. Six bounded Linux checks passed in97.593s: dependencies, installed
imports/config/checkpoint boundary, actual audio decoding/resampling, tiny real
DualAR cached/batch agreement, startup-error propagation, and joined request-thread
cleanup/model release. No trained weights or GPU used. Nine lifecycle/precision
checks, two source-shadowing checks,13 runtime-content checks, exact wheel delivery,
graph schema/hash validation and Ruff pass. All are source-only, pending image
delivery and managed pretrained activation; do not claim synthesized-speech quality.

Integration also exposed old Fish/OuteTTS source-folder injection and source-file
requirements that could shadow the qualified shared wheels. Both now use the
exact shared graph, while model-file and installed-group authorization remain
required. The new regression checks verify the old folders are ignored and a
disabled shared group still blocks activation. Evidence: `linux-runtime.json`,
`worker-checks.json`, `source-integration.json`, `staging.json` in
`artifacts/maintenance/port19-fish-source`. Existing normal446 remains unchanged.
Follow-up output review also found the AR Fish adapter discarded the codec's
sample rate and labeled every result24kHz, despite the pinned codec being44.1kHz.
It now preserves the actual rate and rejects mixed-rate concatenation; three
focused output regressions pass in0.91s. This prevents incorrect playback
speed/duration without adding a resampling pass. Weighted speech remains pending.

**Kokoro library/controls (PORT19-05, in progress):** official Kokoro/Misaki0.9.4
wheels exclude Python3.13+ in metadata. The preserved inference candidates extend
that bound for actual3.14 qualification. Misaki's automatic English model download
is replaced with explicit local data and a clear missing-data error; Japanese
uses the existing UniDic Lite dictionary, with optional OpenJTalk loaded only
for its own path. AR's voice-language dispatch also ignored the language because
KPipeline has no per-call language parameter. It now builds the selected language
pipeline while reusing the one speech model, and retains only the current pipeline.
Eight worker/content checks pass in0.94s, including preserved ownership on language
initialization failure, no duplicate speed application, and missing English-data
refusal. Upstream small English3.8.0 data (12,806,118bytes) is preserved for offline
pronunciation qualification, not installed into the product. The first Linux
check stopped before library tests in14.558s because the test setup confused a
constraint pin with installed `language-tags`. The corrected setup checks actual
installed versions and the complete selected extras; omitted Jieba is staged as
an unchanged portable wheel. Do not attribute that setup error to Kokoro or claim
weighted speech. Evidence: `artifacts/maintenance/port19-kokoro-source`.
The corrected attempt2 passed five library boundaries in113.181s: exact selected
dependencies, explicit missing-English-data failure, all nine offline language
pipelines, local voice loading/cache, and actual tiny ALBERT/text-encoder execution.
Thirty new exact roots and three wheels (Kokoro/Misaki adaptations plus unchanged
Jieba0.42.1) are staged without changing old shared pins. Two graph/hash/wheel
checks pass in1.40s. English pronunciation assets and speech/voice weights remain
managed-pack work; the library probe does not close full synthesis or normal-app
installation. Current446 is unchanged and no new image build has started.

**Higgs native runtime (PORT19-04/05, next source batch):** current Transformers5.15.1
already provides the speech model, processor and codec. AR now uses those public
classes with owned local assets, avoiding the incompatible legacy Boson dependency
stack, global patches and separate HuBERT download. Native processor construction
explicitly supplies AR's local codec rather than following its embedded HF repo.
The actual AR adapter passes offline text-only and local-reference generation,
finite decoding and local checkpoint roundtrip in91.411s;25 worker/content checks
pass in1.50s. Context capacity, temperature/top-k zero, reference cleanup, seed,
device/precision and actual sample rate are covered. The first85.98s probe also
passed real tiny codec encode/decode, but uncached generation failed in upstream
Transformers5.15.1 with a matrix-shape mismatch. The adapter explicitly uses cached
generation; no framework workaround or unsupported uncached control was added.
Official native speech/codec refs replace old asset layouts in the pending catalog;
the prior donor entries are preserved in the integration receipt. Normal446 is
unchanged. Full asset hashes/licenses/SBOM, managed activation and trained speech
remain open. Evidence: `artifacts/maintenance/port19-higgs-native`.
The lock/catalog check exposed two stale test expectations: the old32-root shared
plan and omission of the prepared SpeechT5 content lock. Tests now compare exact
selected lock contents and keep prepared content distinct from qualified synthesis.
Six checks passed initially and the two corrected cases pass in0.82s. Receipt:
`port19-higgs-native/catalog-checks.json`. Current Transformers5.15.1 does not yet
include native VibeVoice TTS (only its ASR/tokenizer); newer online documentation
must not be mistaken for the installed API. VibeVoice's donor compatibility remains
under review without changing shared pins.

**VibeVoice compatibility (PORT19-05, in progress):** retained source631804b9
collides with native codec registration in Transformers5.15.1; older generation
cache APIs and eager ASR imports also require a direct TTS-library port. The
candidate constructs its own codec/head classes, uses current cache/weight-tying
contracts and leaves neural layers/diffusion mathematics intact. No shared
framework monkeypatch or package downgrade is used. Ten worker checks pass
in0.75s for owned tokenizer paths, selected precision, context capacity, invalid
outputs and reference cleanup. The initial89.801s probe used a whitespace-dropping
synthetic tokenizer inconsistent with Qwen's newline-token assumption; that test
fixture was corrected. Attempt2 passes the actual tiny batched reference/CFG/
diffusion/codec loop (12/16 samples), including mixed negative-cache updates,
but fails local checkpoint reload because scheduler constants were created on
the meta device. The confined CPU scheduler-initialization fix is being checked
against generation from the reloaded checkpoint. These are source/library checks,
not pretrained speech or normal installation. Exact source and failed receipts:
`artifacts/maintenance/port19-vibevoice-source`.
Attempt3 passes all four boundaries in92.377s, including actual generation from
the reloaded checkpoint. The scheduler fix initializes only its constants on CPU;
no library-wide workaround. Exact MIT-licensed VibeVoice0.1.0+agentrocko.1 wheel
(58,168bytes, SHA256`7048d4403af14b2dd00219db1b9872f3888abb4a99a52650896936ad58424bc8`)
is staged in the next shared image without changing existing pins. Trained speech,
managed model/tokenizer activation and normal delivery remain open. The final
legacy TTS source-path injection was removed; qualified shared wheels own imports.
Five package/graph/content/planning checks pass in1.63s and Ruff passes. The source
graph has18 exact local wheels totaling31,591,313bytes; source446 remains untouched.

**Voxtral dependency boundary (PORT19-05, next source batch; activation open):** current package metadata
is now recorded rather than assumed from old donor pins. vLLM0.28/0.29 match the
shared Torch2.13/Torchaudio2.11 versions, and mistral-common1.11.7 supports3.14.
Upstream vLLM-Omni0.28 declares Python<3.14 and Transformers<5.15; its adapted
metadata now has measured library compatibility below. The installed native Voxtral classes
serve transcription/audio understanding, not the retained4B TTS model. No false
substitution, forced live install or silent model omission. Evidence:
`artifacts/maintenance/port19-voxtral-runtime/package-boundaries.json`.
The first dry resolver stopped in12.236s on another exact conflict:
vLLM0.28 requires setuptools<81, while AR has84. Source review found no vLLM
runtime imports of setuptools/pkg_resources; its bound is retained build-tool
metadata. Isolated metadata-only vLLM/vLLM-Omni candidates preserve every code and
binary file and test the current shared versions. Attempt2 resolves108 exact
wheels in32.363s without changing shared pins. The subsequent isolated runtime
check passed in222.884s: exact installation, CUDA native extension loading,
public Omni/Mistral speech interfaces, tiny feed-forward and batched audio/context
boundaries. No trained weights or GPU inference were used.
Worker review also found swallowed Voxtral shutdown errors, seed0 replaced by42,
and missing nonfinite-audio rejection. Source fixes retain failed-cleanup ownership
and block replacement until cleanup succeeds, preserve the seed and reject invalid
audio. Five initial focused cases and the corrected cleanup fixture pass; Ruff
passes. Receipts: `port19-voxtral-runtime/worker-checks.json`. Upstream's two-stage
deployment's80%+10% GPU fractions still need AR resource-budget review before
weighted activation. AR now overrides32 sequences to1 for its serialized private
worker, applying to both stages. Physical GPU selection is already
isolated by the existing worker manager's CUDA_VISIBLE_DEVICES mapping.
All108 exact dependency wheels installed successfully in the disposable target.
The161.015s first probe then stopped on a test error: it requested the old
`vllm._C` module, whereas this exact CUDA wheel provides `_C_stable_libtorch`.
The module name was verified from upstream platform code and wheel contents before
the corrected probe. This is not evidence of a broken native binary. The failed
receipt is retained and the installed app is unchanged.
Packaging review found a second cv2 owner: vLLM-Omni's Cosmos3 dependency brings
opencv-python alongside AR's opencv-python-headless. Cosmos3 video is outside this
speech activation; its guardrail package is retained as an explicit `cosmos3`
extra, with every code/data file and existing missing-guardrail failure unchanged.
The changed speech closure resolves in40.792s without the duplicate provider.
Metadata-only wheels vLLM0.28.0+agentrocko.1 and vLLM-Omni0.28.0+agentrocko.2
are now in source,321,428,754 bytes total. Eleven new exact constraints compose
with existing shared versions; ordinary vLLM stays separate from the speech
extras. Delivery accepts the actual Linux stable-ABI tag and a512MiB wheel bound;
hashing remains streamed. Twenty-six wheel/platform/graph/loader checks pass.
Two catalog-test assumptions (underscore spelling and new groups) were corrected;
their first results remain recorded. Managed asset hashes/licenses/SBOM, normal
image delivery, GPU admission and real synthesis remain open. Evidence:
`port19-voxtral-runtime/source-integration.json`, `linux-runtime-attempt2.json`,
`speech-resolution-result.json`. No weighted-readiness or full-port claim.

**Moshi library reuse (PORT19-06/07, next source batch):** the old PortAudio
blocker is superseded: normal446 reports libportaudio2:amd64=19.6.0-1.2build3,
and its setup source matches the current source exactly. Retained64.974s candidate
evidence already passes six API modules, streaming convolution, tiny codec and
WAV/Opus boundaries. All Python files in the exact111,208-byte Moshi wheel were
compared with the upstream archive: only version metadata and the necessary
server main guard/no_grad decorator differ. No neural code changes or repeat model
test. The exact Moshi/sounddevice/sphn pins are now in the creative source graph.
Managed trained assets, the AR duplex path and normal delivery remain open.
Evidence: `artifacts/maintenance/port19-moshi-source/source-integration.json`.

**Next image delivery constraint (PORT19-04):** the fast DependencyUpdate mode
intentionally accepts only additive pins and retains existing graph locks.
This source batch changes the creative root lock and vLLM's local package version;
it requires the supported full rootfs build path. Do not weaken the retained-version
guard or silently relabel artifacts to use the additive shortcut. No build has been
started for this batch, and installed446 remains unchanged.

**ACE resource-control repair (PORT19-06/12/28, next source batch):** the native loader
ignored its bf16 choice, while native and Diffusers INT8 paths silently fell back
to higher-memory precision. The Diffusers path imported bitsandbytes but actually
used CPU dynamic Torch quantization; its CPU-offload failure was also suppressed.
Source now preflights the requested TorchAO weight-only mode before evicting the
current model, rejects failed quantization/offload, and records the partial owner
before setup so the existing failure cleanup can reach it. Eight focused cases
pass in0.82s, Ruff passes, and two exact transfer/inventory checks pass in1.69s.
The retained ACE handler/LM API and all six model variants also pass a104.168s
offline CPU check, including tensor/NumPy audio processing and tiny diffusion
timestep computations. This does not qualify complete model forward/generation.
A confined inference wheel adds explicit initialization dtype and refuses requested
quantization fallback; two native dtype-forwarding checks pass in0.45s. Model loading
now binds one of six reviewed bundled classes, reads only local weights and does not
auto-sync checkpoint Python through the managed-asset symlink. The actual handler
precision/failure boundaries and read-only code selection pass. Neural mathematics
and learned weights are unchanged; model initialization required a separate repair.
The first tiny tokenizer checkpoint reload failed on FSQ construction under the meta
device. CPU construction removed that failure but two preserved retries exposed
uninitialized nonpersistent RoPE/FSQ buffers. Diagnosis confirmed identical learned
parameters. The confined initialization now restores the small buffers using their
own library constructors, preserving RNG. The final fresh tiny checkpoint reproduces
finite output and every buffer after reload (0.102s in the reused diagnostic
interpreter); the interpreter and owned temporary checkpoint were then released.
Actual TorchAO0.18 weight-only INT8, LyCORIS4 LoKr apply/restore and diskcache reopen
passed CPU checks in15.970s. Exact nano-vLLM source and its saved142.913s runtime proof
were reused. ACE1.5.0+agentrocko.1, nano-vLLM and three exact dependency pins are now
integrated. Five final graph/wheel/transfer checks pass in1.90s; final wheel dependency
resolution passes in11.061s. No normal image, pretrained music generation, GPU INT8
kernel or managed model activation is claimed. Failed probes remain in the evidence
folder; no global Torch/Transformers patch, live pip mutation or framework downgrade.
Evidence: `artifacts/maintenance/port19-ace-source`.

**Installed-library upgrade gap (PORT19-04, source repaired; delivery pending):** the combined source447
dependency preflight passes (180 roots,23 exact local wheels,145.253s); no image
build started. Copied-state preparation stopped before any live mutation because
the metadata-only catalog transition rejects changed installed `creative.libraries`.
That guard remains unchanged for metadata adoption. Source448 now has a separate
review tied to the exact independently qualified replacement image, preserving old
installed identities until verified runtime reconciliation. The upgrade permits only
qualified immutable Python targets/dependency selections, preserving structural,
built-in and native definitions. It retains the existing CAS and guardian recovery.
48 catalog/upgrade/recovery cases pass across the original33 passes,13-case corrected
retry and two added crash/different-image cases; two graph checks also pass. The final
active-build rejection was rechecked after moving it ahead of expensive image reads.
Ruff passes. Tests exposed two integration regressions, both repaired: the earlier
Voxtral integration had added consumers to the single-owner vLLM root, breaking
ordinary vLLM requests; the first upgrade refactor bypassed the normal public commit
entry point. Neither guard was weakened. All failures remain recorded.
Frozen448 contains the repair and pins the sole unconstrained resolved transitive
package, tomlkit0.15.1, to the existing resolver result. Its actual copied-state
preparation passes against normal446 with the real catalog/installed rows unchanged.
The request also includes the already-qualified MIDI group. Source447 is retained
as preparation history, not a built image. The next action is one full448 image,
independent candidate qualification, then qualified catalog upgrade/activation and
native UI acceptance. Evidence: `artifacts/maintenance/port19-library-delivery448`
and `artifacts/maintenance/port19-shared-runtime/source447-upgrade-checks-attempt1.json`.

**448 build and qualification passed, activation underway:** the single full build was issued
September20 at00:31:07UTC from the frozen manifest and exact reviewed request and
passed in3,350.482s. Preparation and incremental MIDI dependency preflight pass;
the installed446 catalog was unchanged at build completion. The delivery wrapper opened the shutdown
dialog without confirming it; its occupied-port guard stopped before qualification.
The open dialog was confirmed once, zero active resources and ingress closure
verified, then Fresh/Relocated/Mixed qualification started against the same image.
Normal446 stays stopped for these checks. Observe `port19-library-delivery448`
`build-result.json`, `qualification-progress.json` and `qualification-resume.json`;
do not replay the build or completed steps. No image activation is claimed yet.
Fresh passed in402.744s, Relocated396.053s and Mixed540.452s, all on their first
attempt against this image. Activation started01:51:42UTC. Its catalog commit
passed, but the maintenance caller compared JSON bytes against a differently
formatted preparation file and stopped afterward (135.288s). Read-only inspection
proves the complete parsed states identical, installed component/group rows
unchanged, and recovery/intent/qualification journals exact. This was a delivery
script error, not a runtime or catalog-authority failure. The commit was recorded
without replay; the separate resume driver issues only previously unissued phases.
Prepare passed in179.929s. Inspect `activation-resume-progress.json` and phase
receipts before action. Original failed driver/inspection receipts are retained;
no rebuild or catalog effect replay. Subsequent-source UI changes remain separate
in `port19-post448-ui-checkpoint.json`.

**Installed446 track-event acceptance (PORT19-10/15):** a dedicated native QA
project imported one pulse WAV and placed two differently trimmed audio clips.
Actual Beat Analysis produced two events; native track-attachment and background
pulse controls prepared, previewed and applied both revision-checked commands.
One CPU render completed in about1.7s. Its30 decoded frames show pulses at0.25s
and1.15s, matching both verified source events after trim/placement, with an
unaffected gap. Both commands were undone; project content is restored at revision7
and the original creative QA project stays at14. Final broker active/cleanup counts
are zero; no page errors. This closes installed multi-clip track-event acceptance,
not mixed-waveform/generated-source parity. Evidence: `artifacts/maintenance/native446-track-events-pixels.json`,
`native446-track-events-render-status.json` and `native446-track-events-final-undo.json`.
Two driver selectors were corrected before mutations; a driver comparison wrongly
included revision/timestamp metadata after undo and was corrected before further
writes. Each failure is preserved. No analysis, render or applied edit was repeated.

**Native feedback issues found (PORT19-15, open):** completed beat/render operations
still offer Cancel/Recover; render completion is hidden inside raw result details,
and completed analysis announces "submitted." Expert command JSON collapses across
an asynchronous editor redraw (observed during the second undo). Track analysis
attachment requires manual map/receipt hashes for every clip; add a convenient
verified-result selection while retaining manual input. Beat header jargon and a
possible engine-label encoding issue also require a focused readability correction.
These are subsequent-source changes, not edits to the running frozen448 build.

**Native feedback repair, source-qualified:** beat/render status now survives event
inspection; completed/failed/cancelled operations disable effect actions, recovery
stays available for indeterminate work, and changing a render ID disables stale
output/actions until that identity is read. Render completion is visible with an
Open video action; completed beat analysis reports completion. Expert command JSON
retains its disclosure across asynchronous redraws; beat header jargon is shortened.
Three focused real-DOM behavior checks pass with mocked service responses and zero
renderer errors (`port19-native-feedback-source-check-attempt3.json`). No product
requests/writes occurred during those source checks. The first two setup attempts
failed before checks (CSP rejected a blob import; a route callback used the wrong
argument); their evidence is retained, CSP unchanged and temporary fixtures removed.
Installed visual acceptance, convenient analysis selection and the possible engine
label issue remain open. Do not rebuild448 for these subsequent-source edits.
The suspected engine-label encoding issue is not a product defect: loaded native
DOM contains the correct middle dot and no replacement characters
(`native446-audio-label-loaded.json/png`, screenshot inspected). Music/visual engine
labels and setup descriptions are shortened in subsequent source; technical badges
move under Engine details, preserving every control. Syntax check passes; installed
visual acceptance is pending. The Omni operation controls show the same unconditional
Cancel/Recover pattern; verify their terminal-state behavior with managed activation
instead of assuming the VME repair also covers Omni.

**Gallery live acceptance (PORT19-16):** the new QA video artifact's tags, collection,
notes and pin were edited through Review changes/Save changes, reloaded, and restored
through the same controls. A comma remains inside one tag; the draft survives a
Grid-to-List change. Manifest bytes/identity remain unchanged, no page errors occur,
and the saved-state screenshot was inspected. Existing regression evidence covers
cancellation and request overlap; those unchanged tests were not repeated. The first
driver selector used an unescaped slash and was corrected before writes; the next
assertion wrongly expected input tag order although the contract sorts tags. Only
the unissued validation/restoration was resumed, with no duplicate save. Evidence:
`native446-gallery-roundtrip-attempt2.json`, `native446-gallery-roundtrip-finish.json`
and `native446-gallery-saved.png` under `artifacts/maintenance`.
That screenshot also exposed a real inspector width defect (PORT19-15): long
operation/job IDs expanded its fact grid, forcing horizontal scrolling at normal
window width. A scoped minimum-zero grid column and wrapping artifact ID fix it
in source. The native CSS preview reduced scroll width493px to the394px panel width;
the screenshot was inspected and temporary styles removed. Evidence:
`native446-gallery-overflow-preview.json/png`. Installed acceptance remains pending
with the other subsequent-source UI changes; this is not a reason to rebuild448.

**Network-only speech activation gap (PORT19-04/05):** Edge's inference package is
already pinned in the creative library group and its worker explicitly needs no
model weights. However, `tts.edge` remains an unqualified component, references only
the media group, and the TTS lock inventory assumes every installable engine has a
content pack. Finish a qualified library-only activation path and honest dependency
reporting; avoid inventing a model pack or requiring the entire accelerated creative
bundle for this lightweight network client. Existing voice/synthesis evidence can be
reused. This diagnosis did not change the running448 build or installed state.

**Edge activation source correction (PORT19-04/05):** a one-root
`python.edge-speech` group selects the already-qualified `edge-tts==7.2.8` client
with shared CPU media/service dependencies, without selecting accelerated or
creative bundles. The existing immutable dependency installer accepts that exact
component/root identity. The TTS inventory now distinguishes network speech from
local model-content requirements through the same small runtime policy; it rejects
fabricated packs, missing client groups, pending targets, wrong pins and mismatched
target versions/hashes. Existing local-engine pack guards remain intact. Sixteen
distinct affected checks pass (14 initial, eight after strengthening identity checks
including two new cases); Ruff passes. Reuses the prior322-voice/5.328s real Edge
output, without another service request. No installed-state mutation, package
download or model load. This source is outside448; normal manual/tool activation,
output and release remain pending. Evidence:
`artifacts/maintenance/port19-edge-activation-source.json`,
`port19-edge-lock-checks.xml`, `port19-edge-identity-checks.xml`.

**Omni operation feedback correction (PORT19-15, subsequent source):** the panel
previously disabled every operation control behind the long generation request,
offered Cancel/Recover after completion, and used the currently selected engine
when cancelling an older operation. A separate instance of the existing request
lifecycle now handles explicit status/cancel/recover without aborting generation.
Actions bind the retained exact operation and engine; only known reserved work can
be cancelled and only indeterminate work recovered. Visible status/failure survives
other panel actions, older revisions cannot replace newer status, and a new
generation waits for an outstanding operation control. Normal generation return
requests status once; no timer, effect retry, toast, new framework or model call.
Two targeted renderer behavior checks pass, including in-flight cancellation,
recovery, stale-response ordering and request disposal. These use mocked services
and a small DOM fixture, not installed generation acceptance. The final creative
workspace hash is in `artifacts/maintenance/port19-omni-operation-feedback.json`;
it supersedes that file's earlier hash in the four-file post448 checkpoint.

**Comfy metadata reconciliation (PORT19-08/01):** the retained optional catalog
still calls `omni.comfyui` an unqualified Git checkout, and its static lock inventory
still reports the source absent/unresolved. Exact bundled0.20.1 source and its
qualified library/supervisor evidence now exist. Normal448 activation will exercise
that implementation; reconcile the stale install/catalog records with the existing
immutable delivery rather than downloading another checkout or inventing a model
pack. No Comfy catalog or runtime behavior changed during this diagnosis.

**Comfy catalog alignment (PORT19-08/01, subsequent source):** the existing
`omni.comfyui` selector now uses the qualified `python.comfy-stack` bundle and exact
0.20.1 runtime, with the already-bundled source. No new installer, checkout, content
copy, library version change or model download. Existing dependency review accepts
the bundle and rejects a mismatched root hash. The static inventory now records
Comfy core as bundled source and binds retained manifest/supervised-output evidence;
it retains explicit normal activation, weighted-workflow and source-SBOM boundaries.
Its older test also expected unresolved Comfy libraries; that expectation now
matches the qualified graph. Nine distinct affected checks pass. One initial
failure exposed an omitted existing conflict: donor `ema-pytorch==0.2.3` versus
qualified0.8.3. The inventory was corrected and only that failed check rerun;
no dependency or environment was changed. This is outside448. The final catalog
hash and overlay on the earlier Edge catalog are recorded in
`artifacts/maintenance/port19-comfy-catalog-alignment.json`.

**VME ledger reconciliation (PORT19-01/10):** the product transfer ledger no
longer labels empty/multiple-clip event attachment and the two background pulse
targets as unimplemented. Its remaining record still excludes generated/mixed
waveform analysis and the unbound dynamic effects. The existing ledger test also
contained older transparent-only/no-spill and single-binding/canonical-intensity
claims despite the later proven implementations. Those stale expectations were
aligned with current scope; the retained test now passes. Three unsuccessful
maintenance check receipts are preserved (including my missed wording corrections);
no runtime/render code changed and no image/render/model trial was repeated.
Evidence: `artifacts/maintenance/port19-vme-ledger-alignment-accepted.xml`.

**Donor generated/mix boundary clarified (PORT19-10):** the retained donor
`bridge_project.py` render preparation selects only the first concrete clip for
both `audio_track` and `mix`; it does not compose a mixed waveform there. Its
`generated` source mode is declared but has no project audio-path resolution in
that preparation loop. `bridge_beats.py` requires an explicit `_audio_path`/path or
existing map to analyze non-manual sources. AR's exact per-clip analyzed-event
combination therefore already improves that project-track behavior. Proper mixed
waveform/generated-project integration remains an explicit AR improvement to
complete, rather than a claim that a fully working donor mixer was omitted. Do
not reintroduce the donor's silent first-clip selection or its BPM fallback for
excessive analyzed events. This inspection made no rendering-code changes.

**Comfy startup cancellation gap (PORT19-08/15):** direct source inspection
confirmed that the supervisor holds its lifecycle lock throughout cold readiness
waiting, and Stop waits for the same lock. Its UI also disables Stop/status behind
Start. A cold load can therefore keep the user waiting until readiness/timeout
before stopping. Correct cooperative startup interruption while retaining one
owner for process/resource cleanup; expose separately observed exact-instance
status/stop in the existing UI. Do not optimistically report cancellation for an
unknown/unreserved instance or abort/reissue the original start effect.

The source correction is complete outside frozen448: Stop signals the running
startup before waiting for its ownership lock, and the existing cleanup still
reaps the exact process and releases its listener/H2 lease. Two focused real-child
checks pass (22.54s), including cancellation, zero resource/process residue and a
subsequent explicit restart. The workflow UI has an independent status/Stop request
and requires observation of the exact pending worker before enabling Stop. Its
focused renderer check passes (196.6ms); an initial fixture setup failure omitted
the required discovery callback and was corrected without product changes. The
renderer check confirms no start-request abort/replay and handles a late response
by reading the actual directory. Ruff and JavaScript syntax checks pass. Installed
acceptance remains pending. Evidence: `artifacts/maintenance/port19-comfy-start-cancellation.json`.

**Speech load status feedback (PORT19-05/15):** the optional wait-for-load request
also blocked Refresh status on the same UI request controller. Status now uses a
separate existing lifecycle controller, so it can report loading/failure while
the original request remains pending. A request epoch discards observations from
before a changed selection or completed/failed action. All seven focused speech UI
checks pass (194.5ms), including pending-load observation without abort/replay and
a stale failure response after successful load. No loading limits, retries or
backend effects changed. This is outside448 and awaits installed acceptance;
`artifacts/maintenance/port19-speech-load-feedback.json` records the latest shared
creative-workspaces.js hash, superseding the Comfy source checkpoint for that file.

**Existing effect-animation work reconciled (PORT19-10/15):** numeric keyframes
for light_flash.strength (white/black/color/invert) and vignette.strength already
have implementation, bounded repeated-effect identity, an editor inspector and
retained pixel/registry evidence in `port19-vme-effect-animation-checks.json`.
The remaining-feature note overstated those as missing; it now distinguishes
this work from still-unbound generalized beat-driven flash modes. The render
contract hash still matches that original evidence; the compiler includes later
qualified static-key/beat changes and matches frozen448. Installed animation UI
acceptance and one representative Linux render are still required; don't repeat
the earlier Windows render suite. See `port19-vme-animation-ledger-reconciliation.json`.

**Comfy bundled-source inventory (PORT19-04/08):** the missing source SBOM is
now supplied as `config/product/comfy-source-sbom.cdx.json`, covering all817
unchanged upstream files with their exact SHA256 hashes, source commit, manifest
hash and declared package license. This source-only inventory explicitly leaves
Python/native dependencies under their existing separate graph/build receipts.
Eight affected source/inventory checks pass in28.95s, including full retained-file
coverage and exact inventory evidence hashes. The source-SBOM blocker is removed;
managed activation and weighted-workflow acceptance remain open. This metadata is
outside448; see `artifacts/maintenance/port19-comfy-source/sbom-checks.xml`.

**Keyed-clip fade and position (PORT19-10/15):** both compiler and inspector
rejected every animated keyed clip, including opacity/position already handled by
the existing alpha-preserving compositor. Their guard now permits only opacity,
transform.opacity, transform.x and transform.y. Seven focused checks pass in3.44s:
four tiny real renders verify keyed/matte pixels while both opacity controls and
X/Y positions change; three cases preserve rejection of key-parameter, rotation
and scale curves. Thirteen existing non-render guard checks pass in1.71s, three
affected inspector checks pass in212.2ms, and Ruff passes. No new renderer, filter
syntax or timeout is introduced. Static key parameters, normal blend and cut
endpoints remain required; other key animation/composition remains open. This is
post448 source work, pending installed acceptance. Receipts:
`artifacts/maintenance/port19-keyed-clip-animation.xml`,
`artifacts/maintenance/port19-keyed-clip-guards.xml`.

**Inherited Omni limitations (PORT19-07):** AST comparison shows identical donor
and AR MiniCPM chat, Moshi batch and AnyGPT inference functions. The donor already
rejects MiniCPM video and Moshi batch requests; its AnyGPT path handles text only.
AR adds explicit guards for unwired media rather than silently ignoring it. These
remain open improvements/visible limitations, not missing working donor routes.
No model test was run for this read-only comparison. Evidence:
`artifacts/maintenance/port19-omni-inherited-limits.json`.

**446 activation setup:** the first maintenance catalog caller omitted the
authority's required `journal_root`, raising before transition mutation. The
caller now supplies a Linux-owned review journal. The qualified image is unchanged;
see `artifacts/maintenance/port19-library-delivery446/catalog-setup-failure.json`.
The corrected catalog transition completed with exact prospective revision16,
state SHA256`16f4449cff0eb59919fce9c28f46d8f7d16705c9ea250768c43bf513df8c42e7`.
Host replacement preparation passed in219.719s; Linux proof registration and
guardian arming also passed. The one-time normal launch was issued20:03:36UTC for
transaction `rootfs-replace-fa532d5010d01c1b00ebdf0e14d77b4c`, candidate
`build-bd0dd16126805b53aa08360adc27c95e15e42a9f43c5406df323d81abb749217`.
Observe `artifacts/maintenance/port19-library-delivery446/normal446-start.json`.
Do not replay completed phases. Installed health and native UI acceptance are
now complete; the following timestamps retain the replacement history. The
30,914,119,680-byte retained-data archive completed20:47:14UTC; the guardian
verified and reused the prior recovery image instead of exporting another full
distribution. The new image imported and data restoration began20:53:43UTC.
Retained-data replacement completed21:22:43UTC. Exact normal health and the
guardian transaction completed21:32:46UTC, on the expected build. Installed
CPython3.14.7 has326 distributions, including Torch2.13, Transformers5.15.1,
FastAPI/Pydantic/Uvicorn, creative libraries and the Comfy dependency stack.
The installed inventory does not include the later OuteTTS/Dia source batch;
MIDI Python activation is also still pending. See `installed-python-inventory.json`.

**Installed446 UI acceptance and follow-up (PORT19-10/15):** native WebView checks
pass for saved Projects status/collapsed details,15 video beat choices with
signed rotation draft retention, four color-key modes/spill, and both background
pulses. Color-key and background changes were each prepared/previewed/applied
through visible controls, then exactly reversed; QA revision10 became14 with
the original whole timeline restored. No page errors or active/cleanup-required
resources. Four screenshots under `port19-library-delivery446` were inspected.
They exposed excessive form length and technical sidebar wording, despite
functional correctness. The next source batch now keeps primary beat controls
visible, puts timing/range/response in a persistent disclosure, and hides raw
project identity/events under Technical details while retaining visible recovery
warnings. The initial33-case UI run passed31; two help-text assertions required
wording corrections. Three affected checks then passed, including disclosure and
draft persistence. This follow-up is source-only and still needs delivered
native visual acceptance; do not confuse it with the passing installed446 UI.
Evidence: `artifacts/maintenance/port19-vme-ui-readability/source-checks.json`.

**Live replacement checkpoint (September19,17:27UTC):** final442 passed exact
Fresh/Relocated/Mixed qualification. The normal reviewed upgrade was issued once
at12:46:30UTC and completed Windows file switching. Its30.93GB persistent archive
completed13:28UTC. The separate old-distro export completed at81,276,436,480 bytes
around17:01UTC. The new image imported, retained-data restoration completed at
17:20:55UTC, runtime started17:24:37UTC, and health/handoff completed17:27:12UTC.
No new activation or restart was issued.
Exact runtime health and the guardian transaction now pass. Dependency projection
and installed UI acceptance remain under verification. Do not replay activation. Receipts:
`artifacts/maintenance/port19-shared-runtime/final442-{prepare,register,arm}.json`
and `artifacts/maintenance/native442-launch.json`.
The earlier30-minute and2-hour readiness observation windows expired during
migration; both failed receipts are preserved. A continuation controller waits
for the same completed build and native UI, then runs the two previously prepared
beat/gallery checks once and stops on failure. It issues no install/restart or
model operation. Current controller receipt:
`artifacts/maintenance/native442-resume-ui-after-upgrade.json`.
The controller stopped on the first project's initial read timeout before any
mutation. Its failed receipt remains intact. A later native Projects navigation
loaded in2.952s and confirmed QA revision8. A single separate beat-check attempt2
passed validation, preview/apply and exact inverse restoration at revision10;
page errors and active resource leases were zero. Native gallery single/batch
review invalidation also passed without saved mutations. Both screenshots were
inspected. Evidence: `native442-beat-controls-attempt2.{json,png}` and
`native442-curation-feedback.{json,png}`. This accepts installed442 controls,
not later source-only inspectors or the unresolved initial cold project read.

**Current implementation checkpoint (September19, installed441):** donor metadata
matches routing2.35.0/discovery25/context13; all seven donor-index tests pass.
This fixes BUG19-03, not the remaining412-record semantic reassessment. The43-row
component matrix retains prior F5/Coqui/Parler/Moshi/Comfy/FluidSynth/SpeechT5 evidence;
the old F5 conflict is resolved in the candidate. Normal creative activation is
still missing. A real32-root shared-runtime build started09:49:25UTC in isolated
`build/portable/AgentRocko-0.1.0-20260919-024926`; native host tests passed.
The build completed in2563.617s with rootfs `689e70f48914bd6a5e1b0ca59e0d8ddc27e09b835377cc53ec0b201efba4e112`.
Exact-image relocation passed (337.449s including import/cleanup; backend5.525s).
It is not fully qualified or active. This candidate retains its staged438 source
basis; later source fixes must not be lost when it is eventually activated.
Exact request, logs and preparation: `artifacts/maintenance/port19-shared-runtime/`.

Native437 accepted exact reminder creation/editing, workflow opening/recent focus,
and light-flash preparation, preview, apply and inverse restoration on the saved
QA video project. Native438 verified corrected flash presentation and persisted
original effects after restart, plus exact off-page identity-only agent lookup.
The test reminder remains paused; no model work was dispatched. Screenshots and
exact responses are `artifacts/maintenance/native437-*` and `native438-*`.

Installed438 includes exact donor club_strobe/drop_flash presets (both passed
full Linux CPU renders), geq opacity correction, identity-only agent reads,
proof-bound native-media dependency projection and the policy-rebind fence repair.
Its5 Linux integration checks passed; other unchanged qualified evidence was reused.

Newly identified material issues and remaining delivery boundaries:

- **PORT19-06 MOSS current library primitives, candidate passed:** exact retained
  source passes streaming API validation, real SFX scheduler processing, and a
  tiny local Transformer forward/gradient check under the current seven shared
  pins. The isolated candidate had older orjson3.11.4; a byte-recorded3.12.0 wheel
  was supplied only to a temporary probe directory and removed afterward. Neither
  the normal app nor candidate shared environment was changed. The first110s run
  passed runtime/streaming checks but timed out before completing the remaining
  stages; those two stages passed separately in92.767s. The first failure remains
  a failure. Managed source installation/path activation and trained-model work
  remain open. Combined evidence:
  `artifacts/maintenance/port19-moss-source/combined-library-validation.json`.
- **PORT19-28 creative first-import latency, observed:** isolated candidate Torch
  import/runtime setup took about32s, and initial MOSS model-module checks took
  60â€“71s; the tiny Transformer computation itself took0.619s. Keep this startup
  work outside foreground UI requests and retain informative progress. Do not
  treat an import timeout as model reasoning failure or repeatedly rerun completed
  stages. These timings do not yet isolate all disk/import contributions.
- **PORT19-05 VoxCPM library primitives, candidate passed:** the exact staged
  wheel passes real Linux imports without optional demo/training dependencies,
  cached decoder versus causal batch equivalence, and finite16kHz-to48kHz AudioVAE
  processing in71.307s. All12 required shared pins match. No trained checkpoint,
  GPU or normal product installation was used. Exact wheel and probe hashes:
  `artifacts/maintenance/port19-voxcpm-inference/linux-runtime.json`. Packaging,
  managed activation and representative weighted synthesis remain open.
  Source integration now adds this exact wheel to the creative library graph,
  with37 roots/nine reviewed wheels, and binds both catalog references to the
  updated lock. Existing pins are unchanged; only VoxCPM's exact pin was added.
  All30 relevant dependency/delivery checks pass in6.51s. The engine/model pack
  remains explicitly unqualified. `source-integration-checks.json` records final
  hashes after the shared catalog-group ref was brought into agreement.
- **PORT19-15 Projects readability, source edit after444:** the native screenshot
  exposed a repeated oversized heading, implementation terminology and hashes
  competing with project actions. The source removes that repeated header, uses
  Project name/Saved/Recovered, formats dates for the user, and puts byte counts,
  change tokens and recovery source under Details. Navigation descriptions now
  describe editing and exports. Syntax checks pass; these source-only presentation
  changes still need installed visual acceptance, not another backend test suite.
  Observed screenshot: `port19-guardian-recovery/normal-restart-ui.png`.
- **PORT19-28 restart after guardian update, observed:** normal startup passed
  in76.182s including launcher preparation; native runtime-start to ready was
  30.567s. The first saved-project read completed in0.756s, retained revision10,
  and produced no page errors. The Projects screenshot was inspected. Initial
  post-migration timeout remains recorded; no repeated cold-start campaign is
  required from this one observation. Evidence:
  `artifacts/maintenance/port19-guardian-recovery/normal-{updated-guardian-start,restart-ui}.json`.
- **PORT19-29 guardian recovery/update, installed maintenance boundary:** real
  isolated WSL image recovery passes in49.117s with exact retained data and prior
  build identity; the owned test distro is removed. The exact catalog helper also
  passes on Linux-owned fixture state, including durable restore, repeat recovery,
  abort fences, Windows active.guard path propagation and refusal of later writes.
  A small stopped-update maintenance tool reuses the native installation mutex,
  refuses active guardian/runtime processes, binds the candidate to its exact
  passing native qualification, atomically replaces only the guardian and retains
  its prior binary. Seven focused Windows checks and a real executable handoff,
  runtime-ready/clean-exit and repeat-update check pass. The normal update completed
  in0.995s; installed SHA256 is `508ce7ad77352cad6faa662403ce144dd2ba1f1a7e6a18ca72b8f363d6c8bc19`.
  Restart was issued once; inspect its receipt before any retry. The runtime's
  six-file envelope and saved state were not changed by this handoff. Its packaged
  guardian manifest remains historical; the separate `guardian-state/guardian-updates`
  journal is the exact installed guardian proof. Automated in-app guardian updates
  and next catalog-changing app activation remain separate work. Earlier pending
  statements below describe their older checkpoints. Evidence:
  `artifacts/maintenance/port19-guardian-recovery/{real-wsl-result,linux-catalog-result,stopped-update-native-accepted,normal-stopped-update,normal-updated-guardian-start}.json`.
  The native fixture's initial receipt parser used `event` instead of `event_type`;
  its failed receipt is retained, and correction read the existing successful
  native events without replaying the update/start. The first shutdown click only
  opened an HTML confirmation; the subsequent confirmed action shut down normally.
- **PORT19-04 installed dependency projection verified:** final442 now reports118
  Python packages, component revision15, and the requested accelerated-inference,
  media-core, service-core and speech-transcription groups installed. This replaces
  the earlier normal54-package observation, not the broader creative-engine gates.
  Exact inventory: `artifacts/maintenance/native442-installed-inventory.json`.
- **PORT19-28-first project read, open:** the first native VME project load after
  final442 startup exceeded the ordinary5s client deadline. Other product-state
  requests subsequently complete in tens of milliseconds; later native Projects
  navigation succeeds. Do not erase the initial failure, increase the deadline
  without diagnosis, or claim cold-path repair from a warm read. The saved QA
  project remains revision8 before the separate acceptance attempt. Evidence:
  `artifacts/maintenance/native442-beat-controls.{json,log}` and
  `native442-{first-read-diagnostic,project-read-followup}.{json,png}`.
- **PORT19-12-color-key controls, source-qualified after444:** a collapsed manual
  inspector now exposes all four existing static key modes, the color picker,
  tolerance, edge softness, spill suppression and enable/removal. Per-instance
  drafts survive redraw; changed effects require reload; unsupported fields are
  preserved. Known effect-order/animation conflicts receive an inline explanation.
  Three focused UI cases and an actual JS/client/registry preview-save-compile-undo
  loop for all four modes pass. Existing renderer/composition limits are unchanged;
  native screenshot/installed acceptance remains pending. Evidence:
  `artifacts/maintenance/port19-key-color-controls-checks.json`.
- **PORT19-06-MOSS, exact source staged:** the retained MOSS wheel contains
  dependency metadata only, so repinning it alone cannot install the runtime.
  The37 files needed for the retained Local v1.5/SoundEffect v2 source trees and
  license are staged from the exact archived commit (441,777 bytes), all identical
  to the previously exercised source. No new metadata-only wheel, alternate
  Python or demo/build dependency installation was added. Current shared-library
  qualification and a managed source pack remain required; the loader's existing
  `components/omni-moss/source` path also needs alignment with its eventual exact
  catalog entry. The retained small API/decoder/scheduler checks are prepared
  against current pins, with no trained checkpoint or GPU. Evidence:
  `artifacts/maintenance/port19-moss-source/{source-manifest,staging}.json`.
- **PORT19-12-motion/text controls, source-qualified after444:** the renderer's
  six opacity/transform properties and two text properties had no guided beat
  controls. The inspector now exposes all17 supported clip beat properties with
  per-target signed bounds, donor Add/Multiply defaults, preserved drafts and
  position/scale/rotation help. Text clips receive the beat/track inspectors with
  only applicable targets. Review also caught an earlier UI mismatch: RGB jitter
  offered editable intensity although the renderer requires1. That value is now
  fixed and explained; invalid preparation is rejected.29 UI checks and one real
  JS/client/registry preview-save-compile-undo loop across all17 targets pass.
  Native visual acceptance remains pending; frozen444 is unchanged. Evidence:
  `artifacts/maintenance/port19-beat-motion-text-controls-checks.json`.
- **PORT19-05-VoxCPM, dependency candidate staged:** exact upstream2.0.3 wheel
  `24da58a30d094a9e9a7ead450ae9cffda0d31eaeba620b61ad99179dd87e486b`
  was downloaded and inspected. The conflicting Datasets<4 import is confined
  to training; optional normalization/denoiser imports are already lazy and are
  not used by AR's existing local-only eager adapter. A candidate wheel moves
  training/demo/normalization/denoiser dependencies into explicit extras, adds
  the directly imported NumPy requirement, and preserves all34 upstream Python
  files and the license unchanged. Its12 base requirements fit current pins;
  all41 wheel RECORD entries verify. This is metadata/package integrity only,
  not runtime qualification or installation. One CPU-only real decoder/cache
  and AudioVAE check is prepared for Linux after migration; no model download
  or inference was issued. Candidate SHA
  `8f1732715989c904c5c790a9c96349fe55662ed7e9e6d2c6d36c605d118a90fd`.
  Evidence: `artifacts/maintenance/port19-voxcpm-inference/{upstream-receipt,staging,static-checks}.json`.
- **PORT19-27/29-catalog-rollback, open activation boundary:** offline review of
  the actual442/443 catalogs proves that the prospective state can be prepared
  without touching live state. Existing guardian migration deletes the old WSL
  backup before runtime health/handoff, and subsequent rollback carries newer
  catalog state into older code. Do not arm a catalog-changing upgrade until that
  recovery boundary is safe. A narrow pre-runtime abort is now source-qualified:
  it restores only the exact unchanged metadata transition, rejects intervening
  writes/generation changes, survives interruption, and durably prevents forward
  replay of the aborted operation.21 focused cases pass; this does not qualify
  automatic post-start rollback. Evidence: `port19-catalog-transition-safety-audit.json`
  and `port19-catalog-abort-checks.json` under `artifacts/maintenance`.
  Startup projection now also records one bounded latest-generation before/after
  journal under the existing component-state lock. Exact interruption recovery,
  inverse/CAS refusal and the existing forward/lean/older-build return cases pass.
  This removes the state-loss ambiguity in the Python authority; guardian wiring
  and actual Linux recovery acceptance still remain. No live state changed.
  Evidence: `artifacts/maintenance/port19-projection-recovery-checks.json`.
  Guardian integration is now source-qualified: a fixed embedded helper restores
  only the reviewed metadata/startup transition, bound to both qualified builds
  and the exact unchanged state. Later component writes refuse automatic undo;
  durable abort fences survive each interrupted write.40 focused Python cases
  and8 native replacement cases pass. Actual Linux/hook acceptance and the
  separately qualified guardian executable update remain pending. Ordinary
  six-file replacement cannot update its running guardian (ADR0025).
  Evidence: `artifacts/maintenance/port19-guardian-catalog-integration-checks.json`.
  The compiled407,552-byte guardian also passes the actual Windows fixture's
  replacement, acknowledged handoff, rollback, tamper rejection and safe-mode
  checks (20 native unit cases;31 durable events). Its source and binary are frozen
  at `artifacts/maintenance/port19-guardian-qualified-source/qualification.json`;
  binary SHA `508ce7ad77352cad6faa662403ce144dd2ba1f1a7e6a18ca72b8f363d6c8bc19`.
  The first attempt hit a concurrent fixture-directory timestamp collision;
  an atomic fixture sequence fixes that test setup. Both attempts are retained.
  This Windows fixture did not start WSL and is not Linux recovery acceptance.
- **PORT19-29-interrupted-WSL-import, source-qualified guard:** failure or power
  loss after distro removal could leave no registered distro, allowing a later
  host to import an empty image without restoring retained data. The guardian
  now persists a recovery marker before unregister, retains archives on ambiguous
  unregister/import/recovery failure, and blocks runtime startup until recovery
  is resolved. This is a safe stop, not automatic interrupted-migration recovery.
  The focused native guard check passes; deployment and recovery acceptance
  remain open. Evidence: `port19-guardian-catalog-integration-checks.json` above.
- **PORT19-28-current export delay, observed:** the older running guardian's
  whole-distro rollback export reached33.02GB at15:13UTC. A bounded1MiB tail
  inspection found valid tar headers under
  `/tmp/ar-harness-hardening-20260907-142/`, including old test-build contracts.
  It is copying disposable historical test trees as well as retained user data;
  this is not a new test loop or model trial. The qualified-image recovery change
  avoids this duplicate whole-distro export on future matching upgrades. The
  current transaction is preserved; no live WSL files or archives were deleted.
- **Next-source integration:** source443 is frozen (1,913 files,85 qualified
  overlays) with manifest `bd28fb2d7cabda1788daa36941782a6cd91722cd7b4d04016e0a12194d187474`.
  Its changed Python files parse and retained native input provenance matches.
  Linux integration, final-image qualification and installed acceptance remain
  pending. Later background-beat and catalog-abort changes are deliberately
  separate; no frozen input was silently modified.
  The combined follow-on source444 is now frozen separately:1,924 files,
  25 qualified overlays, manifest
  `8bd49dadc7cdc0ba9f74048d987c8e13398f2e8d512bb0420db761a5cc4207f7`.
  All16 changed Python files parse. It adds the reviewed background/nine-target
  controls and catalog/projection/guardian recovery changes;443 is untouched.
  Source444 remains unqualified on Linux and uninstalled. The refresh builder
  still retains its base guardian, so source presence does not deliver guardian
  fixes without a separately qualified update. Exact selection and gates:
  `artifacts/maintenance/port19-shared-runtime/source444-preparation.json`.
- **PORT19-12-beat-target-controls, source-qualified:** the manual inspector now
  exposes all nine already-supported color/effect beat targets instead of two.
  Qualified scalar targets expose Override/Add/Multiply; ordered targets retain
  their supported mode. Per-effect drafts survive selection/redraw, and fixed RGB
  jitter settings have clear help plus editable timing/intensity.27 UI checks and
  a real inspector/client/registry preview-save-compile-undo loop for all nine
  targets pass. Native installed acceptance remains pending. This adds no new
  renderer semantics or unqualified targets. Receipt:
  `artifacts/maintenance/port19-beat-target-controls-checks.json`.
- **PORT19-28-duplicate-distro-export, source repair awaiting Linux acceptance:**
  normal upgrades preserve user data and then export the entire old WSL distro,
  duplicating retained data and copying disposable runtime files. The staged
  guardian can instead use its already-retained, independently reverified prior
  portable image plus the required persistent-data archive. It requires the
  exact activated transaction, prior installed build and content-addressed image;
  legacy/unrelated identities retain the old export path. Four selection/failure
  cases and eight recovery-marker checks pass, with Clippy clean. One isolated
  real WSL recovery test is prepared; no live guardian change or measured speed
  claim yet. Receipt: `artifacts/maintenance/port19-guardian-export-reduction-checks.json`.

- **PORT19-04-dependency-selection, open:** mixed dependency review excludes
  native-archive components, preventing the qualified FluidSynth pack from
  requesting its shared MIDI library. Resolve dependency-only selection without
  claiming the separately installed native payload is present. Common creative
  library delivery must also remain distinct from unqualified model weights.
- **PORT19-04-additive-constraints, later source qualified:** dependency updates
  now accept newly added exact package pins while retaining every existing pin;
  both host and guest bind old/new lock bytes to their respective requests.
  SourceRefresh remains byte-strict. Twelve focused test methods qualified,
  including ambiguous pins, version changes and identity drift rejection.
  `artifacts/maintenance/port19-additive-constraints-checks.json`.
- **PORT19-04-library-bundles, integration underway:** eight exact compatibility
  wheels and177 additional constraints preserve all268 existing pins. The combined
  planned runtime has122 unique roots. Explicit creative/Comfy library bundles are
  being added instead of falsely marking model families or arbitrary single-package
  anchors as complete. Library qualification remains separate from image execution,
  model weights and engine activation. `port19-creative-library-batch/validation.json`.
- **PORT19-04-library-install-controls, open product boundary:** the current
  component API explicitly advertises whole-product replacement installation as
  unavailable. Native/content-pack controls work through separate authorities,
  but shared Python libraries still require the maintenance reviewed-image builder.
  Source and image delivery alone do not close the user's manual/orchestrator
  library-install requirement. Compose a bounded product path from existing host
  execution and replacement authorities; do not add arbitrary shell execution.
- **PORT19-05/06-incompatible-libraries, confirmed remaining work:** the eight
  missing TTS engines cannot be added unchanged under the fixed shared stack.
  MOSS has an exact orjson conflict; Moshi still needs its native PortAudio closure
  and duplex implementation; ACE's TorchAO is optional for nonquantized operation.
  VoxCPM's donor Einops pin is unnecessary, but its published datasets constraint
  still conflicts. Preserve exact compatibility evidence and adapt only verified
  inference paths; do not override pins and call import success full usability.
- **PORT19-07-Moshi-loader, source defect found:** the worker imports LMGen from
  nonexistent `moshi.models.lm_gen` and suppresses the failure. The retained qualified
  API defines it in `moshi.models.lm`. Correct that loader independently of the
  still-unsupported duplex execution path; installing the library cannot resolve501.
- **PORT19-09-SoundFont-compatibility, source repair underway:** the installed
  qualified SoundFont retains legacy `donor_transfer` catalog metadata although its
  actual lock is a managed-content view. Dependency-only review now validates that
  exact pack identity and content semantics; arbitrary donor transfers remain
  rejected. Preserve the installed row and catalog-transition guard rather than
  discarding state to normalize a label. Native/content payload status is unchanged.
- **PORT19-10-geq-time-variable, installed438:** dynamic alpha used `t` where
  FFmpeg geq requires `T`; corrected only at that filter boundary and rendered.
- **PORT19-04-native-projection, installed438:** verified system.media-core was
  omitted from atomic installed state. V2 now projects only the exact proved
  identity; V1/unrelated groups are preserved. Actual image activation is pending.
- **PORT19-13-identity-read, installed438:** exact agent lookup unnecessarily
  serialized its entire mailbox. Identity-only requests retain content permissions.
- **PORT19-28-rebind-fence, installed438:** inactive controls could race policy
  commit after operation lease probes. Nonblocking session/operation fencing fixes
  that race; active cancellation remains interruptible.14 targeted checks passed.
- **PORT19-28-process-secondary-reads, installed439/440:** native438 measured operations16.084s and
  canvas directory timeout5.001s. Primary controls now mount before optional reads,
  with independent retry; targeted backend operation replay checks passed.
  Native440 primary controls appeared in0.211s. This is responsiveness evidence,
  not proof that all cold secondary reads are fixed.
- **PORT19-13-owner-drafts/global-work, installed440:** source retains bounded data-only
  owner drafts, invalidates stale approvals and adds indexed Newest plans plus
  runtime-owned Active now. Native440 verified tab/owner draft retention, stale
  approval invalidation and cross-owner workflow opening. First global-page read
  was260.4ms. `artifacts/maintenance/native440-process.json` and screenshot retain evidence.
- **PORT19-16-unicode-filter, installed439:** native438 saved/reloaded gallery metadata, then
  exposed a remaining locale-lowercase filter validator rejecting a valid Unicode
  casefold result. Source now reuses the existing Unicode16 contract for both tag
  and collection checks. Real backend-page integration and9 client tests pass;
  native439 verified the actual Unicode/comma filter, restored prior curation and
  retention pin, then reloaded successfully. Receipts:
  `artifacts/maintenance/native438-gallery.json` and `native439-gallery-resumed.json`.
- **PORT19-13-served-module, installed440:** native439 caught a missing HTTP asset allowlist entry
  for the new global-work module, preventing Process from mounting despite its
  on-disk module tests. Route repaired; a real HTTP dependency-graph regression
  passed. Corrected installation and native draft/navigation acceptance passed.
- **PORT19-28-startup-observation:** native439 reached Ready but the initial
  acceptance snapshot still had one active process. That check remains failed;
  the later gallery snapshot has all activity/process/cleanup counts zero. This
  concurrent-build startup is not an isolated cold-start benchmark.
- **PORT19-18-load-options, installed440:** typed Flash Attention, physical batch,
  mmap/mlock, GPU split and stable-UUID main GPU controls passed63 Python and40 UI
  checks; native controls/choices passed without loading a model. Defaults remain
  byte-compatible. Locked pages require full-file RAM admission and sufficient
  inherited OS limit. Sampling and artifact-bound projector support remain separate.
- **PORT19-18-LM-idle, installed440:** explicit No automatic unload maps API0 to
  SDK `ttl=None`; positive1..604800 and exact-owned shutdown/restart behavior remain.
  Four backend/one UI checks plus native mode/field-retention checks passed.
  Receipts: `port19-llama-options-checks.json`, `port19-lm-ttl-checks.json`,
  `native440-model-controls.json` under `artifacts/maintenance`.
- **PORT19-04-native-build-provenance:** completed portable builder copied the old
  native build receipt despite rebuilding the binary and omitted its manifest
  binding. The real fresh native build receipt is retained and matches staged
  sources/binary. Repair packaging and derive one coherent image containing later
  qualified fixes; do not forge receipts or activate a source regression. Reuse the
  completed dependency image instead of another cold Python/dependency build.
- **PORT19-08-Comfy-bridge, source ready:** process/generation-bound callbacks now
  use recorded parent/node/loaded-worker grants and the existing Omni authority.
 165 focused checks passed, including changed-media replay, rejected input-pin
  cleanup, unknown-outcome retention, sanitized errors and exact shutdown when
  credential revocation storage fails.24 nodes imported in model-free candidate
  smoke; latent/reference helpers passed. Installed callback qualification and
  custom-node activation remain pending. Four H3 staged nodes require native core
  support absent from the current qualified Comfy checkout. Existing synchronous
  workers lack an in-flight abort primitive; pre-effect cancellation is enforced.
  `artifacts/maintenance/port19-comfy-bridge-validation.json` retains the boundary.
- **PORT19-10-key-color, installed439:** binds all four static donor key modes and
  bounded spill;27 targeted checks and5 installed-Linux pixel cases pass. Dynamic,
  transition and non-normal-blend restrictions remain explicit.
- **PORT19-04-catalog-transition, source ready:** explicit reviewed transitions now
  bind old/new catalog identity and state revision while preserving unchanged
  installed rows. Busy state, removed/changed retained definitions and unrelated
  writes with stale catalog identity are rejected.33 targeted checks passed;
  no live catalog migration was performed. `port19-catalog-transition-checks.json`.
- **PORT19-10-beat-controls, source ready:** bounded numeric flash/vignette.radius
  and response intensity0..2 preserve each repeated binding's independent raw beat
  gate and donor order.52 targeted compiler/analyzed/pixel checks passed on Windows;
  Linux rendering/installation remain pending. `port19-beat-controls-checks.json`.
- **PORT19-12-beat-controls-UI, source ready:** a collapsed clip inspector adds
  manual flash/vignette binding controls through existing prepare/preview/apply.
 14 UI checks and actual UI-payload?timeline?compiler checks passed. Manual-only
  controls exclude unsupported strong filtering/thresholds; inherited, preset,
  analyzed and other target editors remain outside this bounded slice.
- **PORT19-10/12-undo, source441 qualified:** update_clip inverse previously mapped
  an originally absent field to null, making new beat-array undo fail compilation.
  Validated inverse removals now restore exact absence and preserve actual prior
  nulls.12 targeted regressions and actual UI add/undo payload compilation passed.
  Source441 also passed two real Linux FFmpeg pixel checks; native acceptance pending.
- **PORT19-04-fresh-qualification-cycle, source442 qualified:** Fresh qualification starts a marked
  image before its independent qualified record can exist; normal startup correctly
  rejects that missing record. Added a strictly isolated, identity-bound Fresh core
  qualification context with component activation deferred, preserving normal
  fail-closed reconciliation. Fresh portable first use separately lacks delivery of
  the external qualified record; it cannot be embedded inside its own hashed image.
  The isolated profile passed15 focused checks; the Mixed Windows driver passed6
  checks with failure/cleanup cases. Final-image runs remain pending. First-use
  bootstrap remains separate; no qualification proof was fabricated.
- **PORT19-04-import-source-integrity, native source built/checked:** a verified new image import lacks its
  build identity marker before setup, allowing normal setup to copy mutable workspace
  source over the qualified installed image. Initialize the exact already-verified
  image identity in the replaceable host under the guardian's verified identity,
  then execute immutable installed setup/start.13 helper checks and3 native checks
  passed; guardian source/binary unchanged. The refreshed image includes the exact
  native receipt `7e83833bad00e2b082d9746f951be2535dfc9925616f6544b28602a173aaa43d`.
  No candidate activation has yet been issued.
- **PORT19-04-cross-OS-journal, repaired/activation pending:** real Windows-to-WSL
  probes reject both fsync and byte locking with errno22; direct UNC journal writes
  and locked component reads cannot be used. Windows prepares its own genuine
  proof; Linux independently rehashes the candidate, checks unchanged approved
  state/graph/build and durably retains that exact proof with Linux locks/fsync.
 44 affected lifecycle checks plus7 real Linux handoff cases passed. A fresh
  Linux-owned state observer replaces unsafe Windows UNC locking (one focused
  freshness/failure regression passed). No retained-state CAS approval is reused
  for pristine first use. `port19-retained-handoff-checks.json` and
  `port19-host-state-observer-checks.json` under `artifacts/maintenance`.
- **PORT19-04-Fresh-contract, unchanged image now passed:** final442's
  isolated startup passed its new identity context, then the legacy Fresh probe
  rejected `tts.synthesize.accepts_requests=true`. Current TTS intentionally permits
  static planning with degraded/stopped/partial status while execution remains
  disabled. Correct the probe to distinguish planning from execution and retain
  health/process/cleanup checks; do not weaken product gating. Failed evidence is
  `docs/qualification/final442-fresh-20260919.json` (181.323s including import/cleanup,
 11.447s guest check). A hash-bound external Fresh qualifier tested the unchanged
  image successfully in199.146s, including import and cleanup. Ten real TTS binding/
  planning/execution checks and18 driver checks plus two subtests passed before the
  rerun. `final442-fresh-attempt2-20260919.json` preserves the successful receipt;
  the initial failure remains retained. Relocated also passed in180.935s. Mixed and
  normal activation remain separate gates.
- **PORT19-04-first-use, later source qualified:** a detached qualification envelope
  delivers the actual final-image proof without a self-referential image hash.
  Bootstrap requires pristine component state and independently checks exact image,
  catalog, graph and immutable source; retained-state CAS approvals are never replayed
  as fresh-install approval. Twelve meaningful checks and native syntax verification
  passed. Native rebuild and actual pristine first-use acceptance remain pending.
  `artifacts/maintenance/port19-first-use-qualification-checks.json`.
- **PORT19-04-build-reuse, later source qualified:** the existing portable builder
  now has an explicit additive dependency-update mode using a qualified base and a
  newly reviewed request. Exact Python, retained package versions/groups and locks
  must remain unchanged; missing prerequisites fail rather than compiling Python
  again. This admits request-bound SpeechT5 packaging changes without loosening
  SourceRefresh. Twenty-one tests and syntax/lint checks passed; a real new build is
  still required. `port19-qualified-base-dependency-update-checks.json`.
- **PORT19-28-large-image-verification, measured investigation:** normal442 replacement
  accumulated217s of guardian CPU before launching the native runtime. Source review
  finds10 full rootfs byte-verification passes on replacement plus generation change
  (three prior-image and seven new-image passes), versus one on ordinary launch.
  Windows BCrypt already hashes1MiB chunks; this is not an unoptimized custom digest.
  Identify redundant adjacent checks without weakening candidate/staging/backup/final
  identity or crash recovery. WSL archive/import time is separate. No persistent
  metadata-only trust cache or interrupted replacement is authorized by this finding.
- **PORT19-10/12-undo-registry, source repaired:** native441 revealed the service
  registry freezes arrays into tuples before command validation. The new removal
  list accepted lists only; it now accepts both validated sequence representations.
 9 targeted tests pass, including preview/apply through the actual frozen registry.
  Native441 manual bounds/prepare/preview/apply succeeded, inverse preview failed
  honestly, and the original QA clip was restored via reviewed JSON replacement
  at revision8. `native441-beat-controls.json` and `native441-beat-restored.json`.
- **PORT19-16-review-feedback, source repaired:** native screenshot review found
  stale Ready to save / batch reviewed badges after edits invalidated the approval.
  Both now hide immediately alongside the disabled Save control. Exact-module
  preview in AR's native WebView passed both flows with no saved mutations/errors;
  final installation remains pending. `native441-curation-feedback-preview.json`.
- **PORT19-10/12-track-events, source442 qualified:** explicit per-clip verified
  beat-map/receipt attachments now combine every trimmed/placed member of an audio
  track; donor first-clip-only behavior is improved. Empty/silent gaps are inactive,
  aggregate events/expressions remain bounded, and CAS retention/undo are exact.
  Actual UI-payload-to-registry-to-compiler integration and one CPU pixel render
  passed. Native wide/narrow source preview passed without mutations. Full receipt:
  `artifacts/maintenance/port19-vme-track-events-checks.json`. Generated is a donor
  no-op with no resolved map. Donor Mix analyzes only the first audio clip in the
  selected track; it does not mix waveforms. Preserve that distinction when
  completing the improved AR track path. Installed multi-clip acceptance remains pending.
- **PORT19-10-background/unbound-targets, donor audit:** two background and16
  effect targets remain unbound. Donor background.opacity means brightness/contrast
  pulsing; pattern_opacity means brightness/saturation pulsing, including without
  a pattern. Preserve saved semantics and name controls honestly. Five gated
  targets can reuse bounded static filters; camera/glitch/VHS/zoom-blur/echo targets
  require their underlying effects. Manual inspector parity also lags supported
  compiler targets. Background bindings are the next bounded implementation.
- **PORT19-10-effect-animation, later source qualified:** bounded clip-local numeric
  curves now drive flash strength in all four modes and vignette strength, including
  explicit repeated-effect identities and transition pre-roll freezing. Eighteen new
  and18 existing backend checks, five UI checks, actual UI-to-registry integration
  and one120-frame CPU render passed. Background and other unsupported effect targets
  remain explicit; this source is outside442. `port19-vme-effect-animation-checks.json`.
- **PORT19-09-FluidSynth, source442 gated adapter:**18 meaningful backend checks
  and the client capability case passed. Uses the existing contained native process
  runner, bounded MIDI/PCM, timeout/cancel and indeterminate-process retention.
  Native relocatable payload/license/SBOM closure, python.vme-midi graph activation
  and production CLI composition remain open; no15-recipe rerun or activation.
  `artifacts/maintenance/port19-fluidsynth-validation.json`.
- **PORT19-09-FluidSynth-plugin-closure, open:** the retained Ubuntu binary's
 65-file relocated ELF closure passed dependency listing and one contained render,
  but runtime tracing revealed undeclared host PipeWire plugin loading. No qualified
  archive/lock or activation was emitted. Use a standard offline-render build with
  device backends disabled, or explicitly qualify the complete plugin closure;
  do not hide discovery with environment workarounds. Preserve the failed probe.
- **PORT19-09-FluidSynth-offline-pack, later source qualified:** the standard
  offline-only build now has17 ELF libraries/executables and23 exact payloads in a
 6,663,579-byte bundled archive. One contained44.1kHz stereo render and relocation
  trace passed without host plugins; owned resources were released. Forty-three
  focused renderer/acquisition/composition/integrity tests passed. Catalog target,
  bundled delivery and gated production composition are staged, not installed.
  The next reviewed image must include `python.vme-midi`; managed native/SoundFont
  installation and one installed manual/tool render remain open. Evidence:
  `artifacts/maintenance/port19-fluidsynth/validation.json`.
- **PORT19-05-SpeechT5, subsequent source staged:** exact managed14-file652.7MB
  content pack and a memory-mapped16.2MB bank preserve all7,931 speaker rows, avoiding
  runtime PyArrow and fixing numeric voice0.23 targeted checks pass. Current32-root
  dependencies suffice, but two request-bound engine files and packaging changed;
  these are deliberately outside442 and require the next reviewed revision/catalog
  transition. No live synthesis/installation is claimed. Exact hashes/licenses:
  `artifacts/maintenance/port19-speecht5/validation.json`.
- **PORT19-05-private-gateway-control, open:** normal `start.sh` defaults
  `AR_ENABLE_EMBEDDED_ENGINES=0`; CLI only constructs/starts the private TTS
  supervisor when that environment flag is enabled. Static planning works, but
  installing a qualified model pack does not provide a manual/tool gateway-start
  action in the current TTS management surface. Complete explicit, resource-owned
  start/stop or qualified lazy-start controls, preserving lean idle startup and
  safe concurrency/shutdown. A special test launch flag alone would not close
  normal user usability. Do not advertise planning readiness as synthesis readiness.
- **PORT19-05-private-start-cleanup, new repair boundary:** lazy service integration
  exposed failed-TTS-start cleanup stopping unrelated MiniMax work, a MiniMax
  publication/start race against shutdown, and post-reservation directory/log errors
  outside cleanup protection. Repair exact-owned cleanup, cancellation/shutdown
  ordering and pre-spawn failure release; retain focused evidence. New UI load
  availability must use structured runtime control metadata rather than comparing
  human-readable explanation sentences. Installed acceptance remains separate.
- **PORT19-15/16-gallery-layout, installed441 verified:** wide catalog/details scroll
  independently, narrow views stack, named keyboard regions and shorter labels
  retain review/deletion safeguards. Native wide/narrow viewport, keyboard scroll,
  draft retention, stale save invalidation and new-selection scroll reset passed.
  Screenshots inspected; no saved mutation/page errors and resources0. The first
  QA attempt used a CSP-incompatible wait expression; only that predicate was
  corrected. `native441-gallery-layout.json` retains the successful evidence.
- **PORT19-24-profile-reconciliation:** all59 retained TQ profile memberships are
  reconciled in `docs/reports/harness/2026-09-19-TQ-PROFILE-AND-SKILL-RECONCILIATION.md`.
  A stale phase-presence flag is corrected with its focused check. Recursive browser
  effects, child creative effect/resume authority, account connectors and autonomous
  memory distillation remain explicit gaps; old252 leads are not a fresh TODO count.
- **PORT19-30-pruner, source repaired:** exact build-name selection preserves
  native/unknown generations; registry-owned WSL trees, disks, junctions and hard
  links are retained.4 focused tests passed9.13s plus corrected junction fixture
 3.47s; actual repository preview only, no deletion. Fresh native compilation
  passed corrected backend comments; deployment of that envelope remains pending.
  Follow-up closes the copied-generation gap: current/rollback identities and
  pending/incomplete transaction builds are explicitly retained even without
  shared hard links. Unidentified portable generations are retained when an
  installed identity exists; ambiguous ownership stops cleanup. Ownership is
  rechecked before removal. All6 isolated PowerShell checks pass20.59s; no real
  build or WSL deletion was run. The maintenance script is available directly
  in this repository; this final change is outside frozen444. Evidence:
  `artifacts/maintenance/port19-build-retention-checks.json`.


The dependency activation audit confirms exact Whisper/NumPy roots and FFmpeg in
this image; the retained SoundFont is already installed in normal saved state.
MIDI/FluidSynth is separate remaining work: this build excludes python.vme-midi,
no native app-local FluidSynth payload/lock is qualified, and production deliberately
rejects its15 recipes. Preserve earlier candidate outputs, but do not claim runtime
activation or repeat the entire36-recipe NumPy sweep. After activation, use one
Whisper transcription, NumPy recipe and VME render with cleanup checks.

The shared runtime's independent qualification, retained lifecycle registration,
normal replacement and UI/tool component activation remain open. Candidate package
presence alone does not satisfy PORT19-04..09. Native backend comment fixes have
now passed a fresh native build; that new envelope has not been activated.

1. Reconcile PORT19-01/03 against current code and installed state, producing a
   truthful component/behavior matrix. Do not rewrite production ledgers merely to
   make tests pass or carry September6 installed-state counts forward as current.
2. Implement dependency/install and creative vertical slices (04-12) with their
   manual/tool controls and UI acceptance (13-18). Repair harness issues when those
   flows depend on them; the PORT19-19 local-author context defect is now repaired.
3. Address the remaining harness/operational rows using existing accepted evidence.
   No abstract 10/10 rating or successful AR self-authoring is a gate on direct work.
4. For each slice: change only what is needed, run affected checks, inspect changed
   native UI, qualify representative outputs, and verify resource cleanup. Reuse
   successful unchanged tests; do not download every model or run broad repeated
   sweeps. Record exact blocked/unverified outcomes and source versus installed state.

**Reconciliation coverage:** 322 Markdown documents (including side audits,
skills research and top-level QA notes) were scanned for unfinished-work leads,
alongside current structured donor/component/UI records and the September19 code
audit. [Method and dispositions](docs/reports/audits/2026-09-19-TODO-RECONCILIATION.md).
This is a documentation reconciliation, not a fresh live audit of all features.

The saved donor ledger contains 412 semantic records: 114 missing, 137 partial,
one implementation-only, 47 conditional, 72 composed and 41 intentional decisions.
Its 293 non-composed aggregate includes those 41 retire/reject decisions. Therefore
**293 is not a current TODO count**, and 252 gap leads are not a current port-completion
percentage. The recorded routing basis has been reconciled from2.13.0 to installed
2.35.0; PORT19-01 still requires semantic reassessment. All exact record IDs, gaps and decisions
are preserved in the linked snapshot; none are silently dropped.

**Already closed, do not reopen from stale notes:** DC19-01..07 source cleanup;
HF token/Xet implementation (gated live acceptance separate); Media Gallery396
repairs (ordinary live curation separate); completed431-436 harness repairs;
September4 donor encoding/core-pack/skill remediation and earlier successful
workflow/repair trials. A237-09 was the only additional named issue absent from the
scorecard's keyword scan, and its source records it as completed documentation work.
Older paused/running candidate records do not authorize replaying their actions.


## 2026-09-19 authorized dead-code cleanup

DC19-01 through DC19-07 are removed from six source files (142 net lines).
Provenance-bound DC19-08/09 and all bugs/features are unchanged. Source cleanup
only; installed runtime was not replaced. 47 backend and 54 UI checks passed,
along with JS syntax and focused Ruff checks.

BUG19-03 remains open: six four-donor behavior-index tests reject the current
policy/service basis. The exact pre-cleanup module reproduces the same six test
failures and assertion messages; the cleanup did not introduce them. Do not mark
this suite green or expand this cleanup into a policy repair. Evidence is in
`artifacts/maintenance/dead-code-cleanup-20260919-*`; see the linked audit below.


## 2026-09-19 codebase cleanup audit ? findings only

[Full dead-code and deferred-work audit](docs/reports/audits/2026-09-19-DEAD-CODE-AND-DEFERRED-WORK-AUDIT.md).
No product code was removed or fixed, no live qualification rerun, and no readiness
rating increase is claimed. DC19-01 through DC19-07 identify eight symbols in seven
small cleanup groups; DC19-08/09 require native-provenance or donor-evidence handling.

Recorded pending items: BUG19-01 broad build-pruner retention/registered-WSL risk;
BUG19-02 stale native backend comments; GAP19-01 schedule create/update UI;
GAP19-02 granular audio synthesis; GAP19-03 AnyGPT multimodal inputs;
GAP19-04 MiniCPM-O video; GAP19-05 Moshi full-duplex streaming;
GAP19-06 Comfy custom-node activation; GAP19-07 remaining video-production bindings;
GAP19-08 POSIX native HTTP bridge TLS. The report distinguishes explicit unsupported
features, preserved donor code, and genuine cleanup candidates. These are not all
harness launch blockers and must not turn this audit into an expanded repair task.
Existing A435-02/A424-01, A435-01, A434-02, and A414-02 remain open.


## Final435: owner reporting works;16K author paging remains blocked

Installed source436 / native197 / guardian171 / routing2.34.0 / discovery24 / context12.
71 distinct affected backend checks and120 UI checks pass. Native acceptance passed;
master Rocko is accessible despite the bounded large-directory scan. Rating remains
8/10 capability and7/10 dependable unattended operation; no10/10 or full port claim.

435 ran once using native Run after role-tool preflight passed. Qwen made11 model
calls and28 tools in243.717s:1 catalog,3 schemas,3 source ranges,7 searches and14
archive reads. The12-turn policy was actually recorded. Before turn12, its latest
batch of exact archive pages could not fit16K, so the harness correctly failed with
context_budget_exhausted. No assess/propose/prepare, candidate, qualification or
independent review; both dependent Grok assignments failed dependency without running.
98 events and52 referenced artifacts verify. Increasing turns alone did not solve
local coding; repeated inspection and archive reads also consumed the allowance.

A435-02 / A424-01, OPEN and next priority: context.read_tool_result currently returns
up to each requested character limit independently. Several2048-character pages in
one model turn, with JSON encoding, required schemas and immutable instructions,
can exceed the next request's actual capacity. V12 correctly preserves those newest
exact pages and refuses overflow; it cannot make the batch fit. Add deterministic,
versioned page allocation against the available next-turn budget (with truthful
next_offset/complete fields), preserve old replay contracts, and reproduce435's
saved failure offline before another coding trial. Do not raise context, deadline
or model turn limits again as a substitute, silently truncate archived evidence,
or redispatch435. This repair is not yet implemented or qualified.

A435-01, OPEN tool guidance: repository.search labels its regex mode restricted but
its schema omits the prohibition on alternation/grouping/repetition.435 repeated
430's rejected alternation once, then recovered with literal queries. Clarify future
versioned schema guidance without weakening the regex/resource guard. Several
searches for nonexistent openWorkflow also wasted model effort; do not conflate
that behavior with successful coding or with a provider transport failure.

The corrected Grok4.6 xhigh owner completed in94.755s using4 model calls and5 actual
application.orchestrators.read calls: workflow, operation and all three assignments.
It truthfully reported the context blocker and skipped dependent checks, with no
catalog loop or unauthorized extra work.33 events/11 artifacts verify. This is live
saved-evidence reporting credit; it is not authoring or independent-review credit.

Final435 resources1/0/1/0 represent only healthy BUUN generation9, four free16K slots
and unchanged configuration08d6272cff0ee679b3df009e96e40fc679e721df87b42a71268b2373bb84146c.
Owner delivery is delivered; workflow blocked with clear resources; native UI shows
its truthful report. No temporary grants, active trial, model inference, cleanup
debt or candidate exists from435. Receipts: capabilities435-final-checkpoint.json,
capabilities435-final-native.png and operation-audit-capabilities435[-owner].json.
Do not reload the healthy pool or replay any issued operation merely to resume.

## Completed repairs431-436 (qualification history)

This block supersedes the430 next-action list below. Codex directly repaired the
harness. Source436 is installed and native accepted (native436-settled-acceptance.json):
master selectable, conversation open, zero page errors and zero resources. 435 is terminal as documented above. BUUN restoration completed in234.219s.

- A430-02: repository authors on new routing2.34.0 receive12 turns, ordinary roles
  and historical bindings retain8. Resource reservations use the same versioned
  limit. Saved run limits still win on reconstruction, output/context bounds and
  the300-second task deadline remain. Regression completes after turn8 and replays
  exactly. Live candidate preparation remains unproven until435 actually runs.
- A430-03/A421-02: owner guidance now reports absent orchestrators.read instead of
  demanding its schema/catalog repeatedly. Prior base, workflow-focused and429
  reader-guidance context hashes reconstruct unchanged.435's unissued owner has
  orchestrators.read plus self_build.manage; installed-code tool projection and
  actual service/capsule availability must pass before dispatch. Do not credit
  older owners with saved-result inspection they could not perform.
- A426-01: queued accepted/unresolved notifications now expose Stop and cancel the
  exact retained request, suppress duplicate cancellation, retain draft text and
  rehydrate canonical status. Existing remote ordinary turns remain read-only.
  Backend cancellation429 remains in place. Targeted UI checks pass; no live
  cancellation435 has been performed or claimed.
- A430-01: successful workflow POSTs through any first-party client in the same
  page invalidate the selected visible workflow. Normal own-panel sends retain
  their existing refresh; hidden/disposed/unrelated views do no work. No extra idle
  polling. External processes/tabs are not covered by this page-local notification.
- A434-01, fixed436 and native verified: three continuation
  pages ended before master rocko in the large retained test-agent directory. Chat
  omitted the master and automatically selected an unrelated unreadable agent.
  Master discovery now supplies its navigation option independently of directory
  pages, with no invented resource metadata or bypass of read authorization.
  Paging limits remain unchanged. Native434-selector.json/png preserve evidence.
- A434-02, open UI follow-up: the bounded selector still lacks navigation/search
  for arbitrary agents beyond its directory page limit. Keeping master available
  fixes startup access; it does not claim complete large-team directory usability.
- Qualification maintenance:431 caught a missed routing-version ledger update.
  432/433 caught pre-existing stale discovery16 and unsupported-version17 fixture
  assumptions; both now match discovery24 and retained legacy mappings. Failed
  receipts are preserved; no model was used in these checks.434 passes107 UI checks;
  436 passes13 focused directory checks;71 distinct backend checks pass across
  these receipts. No additional fork, download, endpoint or model was introduced.
  BUUN was released once normally; its exact configuration is now restoring.

Native434 reached Ready97.363s with zero page errors; the first check observed a
transient startup process. The second confirmed zero resources and exposed the
master-selector defect. Neither failed acceptance is a successful native receipt.
436 repairs it before restoring the pool; do not replay any previously issued trial.

The following430 checkpoint is retained history. Final435 above is current. Earlier checkpoint claims are historical;
[the complete previous scorecard is preserved here](docs/reports/history/2026-09-13-READINESS-SCORECARD-HISTORY.md).
Moving a record to history does not close its issue or revoke a user directive.

[The harness master overview](HARNESS-MASTER-OVERVIEW.md) now maps the complete
intended assistant/coding/orchestration/self-awareness/self-build program, recovered
competitor research and acceptance boundaries. Use it for scope and this scorecard
for current issues. The [361-file index](appendices/HARNESS-RESEARCH-FILE-INDEX.md)
locates the underlying reports; it does not add a second readiness rating.

**Current baseline:** source429 / native197 / guardian171 / routing 2.33.0 / discovery24 / context12,
portable E:\AgentRocko, AR-owned Python 3.14.7. Codex builds the harness directly.
**Rating:** 8/10 capability; 7/10 dependable unattended operation. No 10/10 or
complete four-distro-port claim. Creative completion remains a later workstream.

Final430: workflow blocked with clear resources; owner report delivered. Native
UI shows the report. Healthy BUUN generation8, four free16K slots, counts1/0/1/0.
No app candidate or independent review. Preserve capabilities430-final-checkpoint.json
and capabilities430-final-native.png; no replay or pool reload to resume.

Historical final426 cleanup: all four trial workflows remain truthfully blocked with resources
clear.425/426 owner delivery is canonically cancelled;421/424 owner delivery failed.
Only BUUN generation7 remains (counts1/0/1/0), healthy with four free16K slots and
reasoning_budget1024. Receipt capabilities426-final-checkpoint.json and native
screenshot capabilities426-final-native.png. Do not rerun completed trials or
release/reload this healthy pool merely to resume.

## Current open work

**430 terminal â€” retention improved; coding still incomplete:** Qwen ran eight
model turns and13 tools (4 distinct source reads,5 searches including one rejected
regex,2 schemas,1 catalog,1 status). V12 retained2â€“3 earlier source excerpts on
turns5â€“8. No context overflow or repeated exact source reads occurred. On the
mandatory final turn it truthfully reported that it had not assessed/proposed/
prepared a candidate. The workflow blocked on CandidateHandoffError; dependent
Grok checking/review never ran.60 events/33 artifacts verify.

**A430-02, open â€” authoring workflow is constrained to seven tool rounds:** the
global mediated-turn ceiling is8, including the required final answer.430 spent
those rounds on discovery/source inspection and stopped before the three-step
candidate handoff. This is now a specific measured limit, not context overflow
or evidence of incapable coding. Consider an explicitly bounded author allowance
within the existing task deadline, and reduce avoidable discovery. Preserve old
run limits, resource reservations and context bounds; do not silently resume430.

**A430-03, corrected future trial configuration; owner-read validation still open:**
My operator-created completion owners421/424/425/426/430 had only self_build.manage,
so application.orchestrators.read was correctly absent from their catalogs. This
is a trial configuration error and limits earlier conclusions about Grok owner
ability.430's Grok owner finished a truthful three-bullet report in131.610s,
explicitly identifying the missing reader; it made3 schema/7 catalog calls and
did not start repairs.45 events/12 artifacts verify. It did not actually inspect
saved assignments/outputs. Future completion owners must explicitly include
orchestrators.read and validate role-visible evidence tools before dispatch.
The new host guidance still needs alignment with unavailable capabilities; do
not call this a successful saved-evidence owner review. No Codex model fallback.
All430 work is terminal and resources1/0/1/0; only the healthy resident pool remains.

**A430-01, open â€” Process can retain a Ready snapshot after external dispatch:**
430 was prepared visibly, then dispatched once through the native first-party
client. The operation API reported Qwen running while the already-open Process
panel still showed Ready/pending. Refresh/open must reconcile that state; examine
cross-client invalidation without adding aggressive idle polling. Future trial
dispatch should exercise the panel's Run control itself. Preserve the first
native screenshot and API observation rather than calling them live UI agreement.
Evidence:capabilities430-first.json/png; no second dispatch was issued.

**429 installed and native accepted â€” direct context/completion repairs:**
Codex found that425's v11 context discarded prior source text while retaining
roughly10K spare bytes. V12 retains exact hash-checked prior excerpts when they
fit, newest first, without displacing required context/fresh answers or reviving
old tool calls and their schemas. Duplicate prior excerpts receive one text copy.
The complete originals remain archived. Offline comparison of the actual425
messages retains2â€“3 earlier excerpts on turns5â€“8 within the same byte budgets;
no model calls or canonical state writes were used for that comparison.
This addresses A425-01 context loss, but does not establish local author success
or close A424-01's broader adaptive-output/page-sizing gap.

Completion-owner host context now names the actual workflow/operation/result
reader, clarifies that failed or skipped work can be reported, and avoids source
investigation merely to summarize execution. Existing admitted contexts retain
their exact hashes. This is guidance for A421-02; live behavior remains unproven.

A426-01 has a direct repair: a deferred accepted notification can be cancelled
under the existing session lease, with a distinct durable notification-cancel
receipt. No fictitious model start/cancellation or conversation rollback. Pending
unadmitted resource graphs close normally, transcript shows cancelled, delivery
reconciles and refuses dispatch. Existing publish authority remains required.
131 focused checks pass across428/429 on identical final product bytes.427 caught
a new reader-definition construction error (frozen schema needed a plain copy);
428 caught a new test using a cleanup helper that incorrectly required settled
quota history to disappear. Both are preserved and corrected.93 already-passing
checks were retained;429 reran the corrected case and38 remaining checks only.
No new AR model run, app candidate or unattended readiness claim yet.
Evidence: linux-preflight427/428/429 and source-retention429-comparison.json.
Installation31.254s verified1,191 source/35 native files. Native Ready78.770s,
acceptance102.679s, no page errors/resources0. Identical BUUN restoration is in
progress before one fresh bounded mixed-model coding trial430.

**Latest outcome426 â€” mixed-model authoring remains unproven:** no candidate was
prepared in any of421/424/425/426, so no focus fix was installed and no dependent
checker/reviewer ran. Grok4.6 xhigh's426 author made17 successful tools, reached
assessment, and hit the300s task deadline. The final two observed model calls took
149.690s and105.782s.61 events/24 artifacts verify; neither proposal nor candidate
preparation ran. This does not demonstrate incapable reasoning, but this harness/
model combination did not finish the bounded coding task. Do not increase budgets
blindly or present these source-read trials as successful self-building.
423's grammar fix is live-proven by Qwen's subsequent inference/tool calls;419's
source-review route passes its focused tests but live independent review remains
unexercised.425/426 owner follow-ups were explicitly cancelled once active through
normal UI services; temporary operator grants were revoked.424's owner repeated
the421 investigation pattern (35 tools,97 events/35 artifacts) and timed out.

**A426-01, backend repaired429; UI control still open â€” deferred completion cancellation:**
429 adds and verifies the durable pre-model cancellation path through the existing
chat service. UI inspection found another part of this gap: ConversationClient.cancel
accepts its local live turn or a waiting-approval turn only; a queued background
notification has neither. Expose cancellation of the exact queued follow-up in
the UI with the same publish permission. Do not claim full UI closure from the
backend tests. The original426 reproduction follows.
425's completion delivery waited for resource capacity after its author failed.
Direct chat cancel first correctly required publish_content (these trial capsules
were shared read-only). With an explicit temporary operator grant, cancel still
failed: `chat turn has no cancellable model execution`. The grant was immediately
revoked; no additional model authority was granted. Provide a durable cancellation
path for that exact queued notification before inference, without forging a model
execution or changing prior failed-work evidence. Evidence: capabilities425-
deferred-cancel-result426.json and stop-with-grant-result426b.json. The first grant
attempt was caught client-side for an unsafe JavaScript nanosecond number; its
corrected decimal-string request succeeded. These setup errors are preserved.

**A425-01, open â€” local author repeats reads and exhausts its turn allowance:**
425 avoided424's immediate context rejection using4K output and smaller excerpts.
It then repeated the same source sections, attempted unsupported regex alternation,
and ended after eight turns in about110s without assess/propose/prepare or a
candidate.61 events/28 artifacts verify. Do not promote this local configuration
to unattended author. Inspect context retention and role/tool guidance before
adding turns or making identical retries.426 instead tries Grok author, Qwen's
narrower fixed qualification role and independent Grok review; no Codex model role.

**A424-01, open â€” source paging plus output reserve does not fit local author context:**
With423 installed, Qwen's coding grammar works: four real inference calls and nine
successful tools completed. It requested the first256 lines of both files, then
two2048-character saved-result pages together. AR rejected the next turn because
the latest exact reader responses and required context could not fit with the8K
output reserve in a16K slot. No candidate exists and no source edit occurred.
40 events/19 artifacts verify.425 is one targeted adjustment:4K output reserve,
small relevant source ranges and at most one512-character saved page per turn.
Keep exact-result preservation and the hard context boundary; do not silently
truncate evidence or interpret this as another grammar failure.

**A421-02, open â€” Grok completion owner did not finish its bounded summary:**
After Qwen's immediate runtime rejection, the dedicated Grok owner made21 tool
calls, including three oversized repository searches, and exhausted its300s task
deadline without a saved final summary. Four observed Grok4.6 calls returned
tool calls; a fifth was stopped. This is separate from the local grammar failure.
Inspect completion instruction/role alignment before claiming owner readiness;
do not increase deadlines or silently replace Grok and call the trial a success.
Evidence: operation-audit-capabilities421-owner.json (65 events,23 verified artifacts).
All work resources settled before the normal423 installation.

**A421-01, fixed423 and live verified424/425 â€” local coding schemas exceed runtime grammar limits:**
421's Qwen author failed within seconds before a tool call or source edit. The
BUUN engine log shows `char{0,32768}`/`char{1,32768}` generated from coding fields,
then rejects the grammar's repetition count. This is adapter/runtime compatibility,
not context overflow or a measured Qwen reasoning failure. Project large string
lengths into descriptive hints on known local-provider wire schemas; retain the
unchanged authoritative host validation and all execution/approval boundaries.
41 focused checks pass in7.61s.422's new test incorrectly assumed required-property
ordering;423 corrects that test, preserving the failed receipt. Source423 installed
in32.384s with1,191 source/35 native files verified; native acceptance passed with
no page errors and all resource counts zero. Exact BUUN restoration completed in
225.710s; Qwen's following inference/tool calls demonstrate the grammar rejection
is resolved. Later context/turn failures are separate issues.
No blind model retry. Evidence: runtime421-diagnostics.json and verified
operation-audit-capabilities421.json (14 events,2 artifacts). Grok checker/reviewer
did not run because the author failed; completion goes to the dedicated Grok owner.

**A420-01, corrected setup421 â€” coding trial requires completion ownership:**
The operator-prepared420 workflow disabled Return results to agent to avoid a
default Codex owner call. AR correctly rejected its build grant before inference;
no model or candidate failed.421 uses a dedicated Grok owner with completion
delivery enabled, Qwen author and separate Grok checker/reviewer. The exact same
bounded focus task is now running. Do not weaken this authorization/lineage guard.
BUUN restored its reviewed configuration in225.571s, generation6, four free16K
slots before dispatch. No download, new fork or reasoning-setting change.

**419 qualified, installed and native accepted â€” direct A414-03 routing repair:** policy2.33 adds the
explicit operation.repository-tool.reviewer phase using the existing bounded
repository readers and independent-review contract. Plain repository-analysis
reviews retain their previous evidence-only tool selection. Reviewers share only
read authority; candidate authoring/execution remains denied. Guidance requires
a missing-evidence verdict instead of invented candidate IDs/repeated discovery.
This is not a new automatic loop detector. Focused tests cover actual catalog
visibility, exact source reads, path escape denial, write denial, legacy routing
and workflow verdict compatibility.417 found a new-test frozen-schema setup error;
418 found phase-ledger ordering. Both were corrected before any installation.
All35 focused checks pass. Installation34.116s verifies1,191 source/35 native
files. First acceptance caught a transient process; same-launch settled acceptance
passed with zero resource counts and no page errors. Both receipts are preserved.
Seedocs/reports/harness/2026-09-15-SOURCE-REVIEW-AND-LOCAL-CODING.md for the current checkpoint.
Next live trial: Qwen authors the confirmed app focus repair, Grok checks and
independently reviews it; Codex continues to repair the harness directly.

**A416-01, open â€” model architecture visibility in Hub search:** native search
and exact-file browsing work, but their cards do not identify Dense versus MoE.
This made the resident Qwen variant unclear to the user.416 verified the loaded
GGUF name/architecture and official model card: Qwen3.8-27B is already dense.
Expose trustworthy architecture/base-model metadata or an explicit unknown state;
do not infer it from an arbitrary served alias. No download failure or new model
load occurred. Keep this a bounded model-selection UI improvement.

**A414-02, open â€” keyboard focus when changing recent workflows:** Qwen's actual
414 source inspection identified that rememberView rebuilds every recent button
when the selected workflow changes. The411 guard only handles the unchanged
newest workflow. Native keyboard reproduction confirms Enter on a different
recent view ends with BODY focused (`capabilities414-cross-workflow-focus.json/png`),
without overflow or workflow mutation. Preserve the user's keyboard position on
navigation without stealing focus from other controls; retain the unchanged-head
guard and bounded owner-scoped recent history. This is an app accessibility issue,
not permission to redesign the harness or a claim that Qwen authored a fix.

**A414-03, open â€” source-inspection reviewer routing/evidence mismatch:** the
generic operation.repository-analysis.reviewer phase does not grant repository.read
or repository.tool-inspect. In414 Grok looked repeatedly through tool catalogs
and tried application.self_build.review_file, although no candidate exists for
this read-only task. The test setup asked for independent source verification
without supplying a usable source-read surface/packet to that reviewer. Do not
interpret this as a clean model reasoning failure. Provide the narrow read-only
evidence path for this review type; do not grant worker write authority or fabricate
a candidate. The repeated discovery behavior also needs a truthful early blocker.
Codex cancelled the review after about182s. Audit414 verifies90 events/26 artifacts:
11 catalog reads,8 schema reads and4 failed candidate file/provenance reads by
Grok. No review verdict exists. All transient work/process resources settled;
only the healthy resident pool remains (1/0/1/0), with four slots available.

**A412-01, mitigated414 for bounded inspection; broader role fit open â€” Qwen final-answer budget exhaustion:**
The operator-prepared native workflow native-grok-qwen-capabilities-20260915-412
actually dispatched both Grok4.6 xhigh and resident Qwen27B/BUUN as repository-tool
workers. Both completed the same two scoped source reads. Grok returned accurate
findings in about166s; Qwen's follow-up used all8,192 completion tokens in224.287s
with no final content (`finish_reason:length`). Its input was5,409 tokens, total
13,601 within the confirmed16K slot: this was not context overflow or failed tools.
AR correctly blocked the dependent reviewer and retained successful read receipts;
no candidate or code was changed. Increasing the earlier4K output allowance alone
did not solve final-answer completion. Check the existing reasoning-budget control
before an evidence-based retry; do not promote this configuration to author or
orchestrator readiness or repeat identical requests. Audit:40 events,10 verified
artifacts, operation-audit-capabilities412.json. Grok's accurate source-worker
result is not a new author/orchestrator qualification.

414 follow-up: the existing BUUN reasoning-budget flag was verified from the
installed executable. The exact native pool released cleanly (all resource counts
zero) and reloaded in9.924s, changing only reasoning_budget from null to1024.
Generation5 retains four confirmed16K slots. With the exact same task and8K output
limit, Qwen finished in about57s and produced useful findings, including the
native-confirmed A414-02. This resolves this observed completion failure for a
bounded inspection, not general coding-role readiness. See the
[capability trial report](docs/reports/harness/2026-09-15-GROK-QWEN-CAPABILITY-TRIAL.md).

**A405-01, repaired408 â€” resident model publication after sleep:** the resumed404 UI
advertised pool397-buun as ready/healthy with four free slots while its exact
H2 lease was cleanup_required (`lease_expired_cleanup_required`). PID294 survived;
no new inference was dispatched. Fleet publication checked H1/process identity
but omitted H2 admission; worker HTTP health ignored its lease. Lease reads also
need to reject elapsed expiry before broker maintenance persists expiration.
The shared heartbeat reset its failure count before the renewal callback, so
repeated renewal failures never degraded an otherwise HTTP-ready worker. Codex
fixed publication/dispatch, active health and the failure counter directly;
recovery retains valid adoption through durable intent.58 backend/39 UI checks
pass; completed46-case evidence was reused by hash. Native408 accepted with no
page errors/resources0 (Ready94.050s, total115.887s); install33.864s verifies1,190
source/35 native files. The expired route released once with exact cleanup. Its
identical reviewed BUUN configuration restored in223.813s: generation3, healthy,
four16K slots,18,351MiB3090 VRAM, resident counts1/0/1/0. No automatic lease revival,
reload loop, new fork or unrelated sleep/OS investigation. See the
[repair report](docs/reports/harness/2026-09-15-SLEEP-RESUME-HARNESS-REPAIR.md).

**A408-QA, closed â€” stale preset-count expectation:** a status projection test
still expected five presets, although the catalog already contains six. It now
asserts the relevant contract: presets remain available without optional runtimes.
All12 projection tests pass. No runtime/fork/catalog change was made for this test.

**409 accepted/delivered;411 installed â€” bounded AR Process navigation:** submitted through native
Chat as chat-1367528b-a788-4552-bb38-7296a7e862ed. Scope: direct owner-scoped workflow
opening and at most8 successful recent views in this panel's lifetime. Main must
create/run its task list; existing Codex author, Grok checker and independent
Codex reviewer. This does not claim global recent/active workflow discovery or
close all of A384-03. Main created/ran in2 tools. Codex authored; Grok4.6 xhigh
qualified95 candidate/6 host checks; independent Codex approved. Accepted/delivered
653.238s, audit217 events/79 artifacts. No in-workflow retry or steering. Wide/
narrow native preview passed. Source411 includes the direct focus correction
below and installed in34.532s,1,191 source/35 native files verify. Same-launch
settled native acceptance and installed served hashes/controls/focus pass, no
page errors. BUUN restored in223.478s: generation4, healthy/four16K slots,
18,351MiB3090 VRAM, resident idle counts1/0/1/0. App is open on Process with the
completed task list and new controls visible. No further smoke/reload is needed.
See the
[navigation report](docs/reports/ui/2026-09-15-PROCESS-NAVIGATION-SELF-BUILD.md).

**A409-01, corrected411 â€” recent-view focus lost on refresh:** native
inspection of the accepted AR409 candidate confirmed that an unchanged successful
workflow refresh replaced all recent buttons, dropping keyboard focus to BODY.
Wide/narrow layout, direct opening and guarded reads passed. AR's author and
independent reviewer missed the focus defect. Codex added a simple unchanged-
head guard and an identity regression before installation; the immutable original
AR candidate/review remain intact. Native410 focus passed; two packaged checks
and29 UI tests pass. Evidence: candidate409/410-focus.json. Future UI
reviews must inspect focused-control retention across refresh, not just draft text.

**A411-QA, closed â€” legacy workflow fixture assumptions:** new navigation adds a
second form and uses ordinary DOM style properties. The old workflow UI mock
omitted style and selected any form/Workflow ID. Scoped New workflow selectors and
the DOM style stub restore all29 checks. This is test compatibility, not evidence
that the shipped native controls were broken.

411's first quiet-start assertion sampled one temporary resource/process after
Ready78.758s. The next read was all zero without cleanup/restart; same-launch
settled acceptance passed6.392s with no page errors. Preserve both receipts;
settled timing is not another cold-start measurement or a new source change.

**Previous accepted work,404 (preserved in408):** BUUN397
four-slot service passed; AR400 Process code passed94 candidate/6 host gates and
native1441/920px preview. After Grok's review deadline,403's independent Codex
review approved the saved candidate without rerunning checks: accepted/delivered
216.638s, audit123 events/41 artifacts. Exact three AR files and the direct Codex
handoff diagnostic repair were installed404 in33.494s;1,190 source/35 native files
verify.32 focused harness cases pass across401/402. A398-03 and A399-03 fixes are
installed. Native acceptance passed (Ready100.765s, total125.759s), with zero
resource/cleanup counts and no page errors. Installed served hashes and actual
task disclosure/wrapping controls pass. BUUN restored with identical configuration
in223.558s: generation2, published/healthy,4 available slots,16,384 tokens per slot,
18,356MiB VRAM on3090. Resident idle counts1/0/1/0 are expected, not leaked work.
Native app remains open on Loaded Models. No further trial is required for this slice.
No general coding/unattended/long-context claim follows from this bounded recovery.
See [pool and Process report](docs/reports/harness/2026-09-15-POOL-AND-PROCESS-TRIAL.md).

The native release observer used the wrong request action name and missed the
successful response. A read-only recovery verified the retained release receipt,
exact stopped instance/configuration and all-zero counts; no release replay.
This QA defect is corrected. Pool was temporarily unloaded for the normal restart
and is now restored. Final evidence: native404-pool-ready.json/png.

**Pool397, BUUN four-slot service acceptance on installed396:** user requested
Grok plus locals and then explicitly skipped LM Studio Flash. Cached Qwen27B
Q4_K_M loaded once on RTX3090 with BUUN turbo4,65,536 shared tokens/four slots.
Runtime properties confirm16,384 tokens per slot and capacity4. Four distinct
AR-native requests answered correctly with peak active4, backend timing overlap,
and7.041s observed wall (includes status sampling). VRAM18,356MiB before inference;
RTX3060 remains available for the desktop. Initial load about221s was model disk
read, not a demonstrated stall. No extra forks/downloads/vanilla reload or LM
load were issued. Retain the resident route local.pool397-buun for bounded app
work; a resident process/lease is expected. Evidence: pool397-buun-load-response.json,
pool397-parallel-result.json, pool397-four-slot-loaded.png. This is concurrency
service acceptance, not long-context saturation or coding-role qualification.

LM Studio inventory again shows the Flash MTP head (A368-05 diagnosis identifies
it), not a standalone5GB Flash model. Do not reopen or blindly retry that finding.
SDK1.5.0 still has no public parallel-load option; A368-03 remains open, despite
the current lms CLI offering --parallel and LM Studio supporting batching. A
read-only CLI estimate for the separately downloaded DeepSeek/Qwen8B was taken;
user steering now defers LM Studio testing. Next AR app slice addresses only the
task-instruction readability portion of A384-03; recent-work navigation remains.

**A397, Grok author timeout repeats A390's role/efficiency limit:** native workflow
native-main-process-pool-20260915-397 was created/run by main without steering.
The Grok author stopped at its300s task deadline; dependent Qwen checking and
Grok review did not execute. Public operation workflow-5c60b80b5475736626887645c690822e-r0
reports executor_error:task_timeout, not GPU exhaustion. Partial-work receipts
retain successful source searches/reads. Inspect complete saved actions before
replacement work; do not infer no effects from lack of final output. Authorized
next recovery uses Codex author, retains Grok review and the existing resident
Qwen pool, and preserves this blocked workflow. Native inspection reproduced
the seven-page navigation/7,310-character task-list clutter under A384-03.
QA initially tried navigation through an open activity dialog and then used an
unscoped duplicate Next-page selector; these were tester mistakes, corrected
without app edits or workflow replay. The completed native inspection passes.
Terminal audit397 verified151 events/59 artifacts. Grok completed20 read-only
tool calls in four model exchanges; no assessment/proposal/candidate exists to
recover. Main created the four capsules/workflow in13 tools; completion delivered
at534.522s observation with only the expected resident model lease/process left.
Fresh recovery native-main-process-pool-codex-20260915-398 now requests Codex
author and reuse of existing Qwen checker/Grok reviewer capsules. Source396 stays
fixed; no model reload or old-request replay. See autonomy397-analysis.json.

**Recovery398 history:** Codex author created a candidate and both BUUN Qwen
workers entered running state concurrently (qualification and read-only UI review).
GPU observation18,420MiB/85% utilization; only the one resident process remains
while native inference activities run. This is actual mixed CLI/native workflow
dispatch, not final qualification/review acceptance yet. Main independently
corrected three assignment-read inputs using limit16384 where that endpoint
allows16000; provenance's separate16384 limit had been copied to the wrong read
action. The next model turn corrected all three. Keep distinct limits explicit;
this recovered model input error is not evidence of a failing lifecycle guard.

**A398-01, saved success survives local final-output failure (open role fit):**
AR Codex authored candidate-plan-3de24f8c5bdd0adf92104b4bc276d593. Qwen called
application.self_build.qualify correctly: all three gates,94 candidate/6 host
tests passed with cleanup complete. Its next exchange consumed4096 output tokens
and ended length/output_budget_exhausted rather than returning candidate_id JSON.
Prompt6064 + output4096 =10160 actual tokens, below the16K slot; not a context
overflow or VRAM failure. Preserve and reuse completed checks; never rerun them
solely to repair a missing final response. Initial Qwen tool call933 output tokens
and64.930s; final exhausted exchange170.408s. Full audit199 events/68 artifacts.

**A398-02, tester assigned the wrong analysis profile; corrected next scope:**
operation.repository-analysis.worker analyzes supplied material and has no tools.
Codex's test prompt incorrectly asked that Qwen worker to retrieve candidate
diffs/provenance without supplying them. Qwen honestly reported the missing
evidence, not fabricated acceptance. This does not measure Qwen tool-review fit.
Use an actual tool-enabled profile for fetching evidence, or supply the exact
bounded inspection. The old result remains truthful evidence of the setup error.

**A398-03, native preview caught unwrapped full instructions (closed404):**
Candidate398 reduces the four-task visible copy from7233 to1077 characters;
all four task disclosures start closed. Expanded pre elements use default
white-space:pre; one1102px-wide area has17003px of content. Native acceptance
fails, so do not install or call this candidate fully reviewed. No page errors
or installed source changes. Ask AR to carry its exact candidate changes into
one new candidate with scoped instruction wrapping; do not repeat authoring
from scratch. Keep the actual94/6 check evidence and failed visual receipt.
Evidence: candidate398-export.json, native398-candidate-preview.json,
candidate398-collapsed.png and candidate398-expanded.png. Recovery398 ended
blocked/delivered at682.379s; only resident pool resources remain1/0/1/0.
AR400 added scoped wrapping; Codex review403 approved, and native404 installed
controls pass. Old398's failed visual evidence remains intact.

**A399-01, bounded main planning stops before dispatch (open orchestration limit):**
Main created repair workflow399 but reached its eight-model-step execution bound
after16 tools (including two corrected assignment-page inputs). It truthfully
reported saved/not run, with has_run_request=false. Codex verified that state,
then clicked native Run once, run-e7a56d10-a6b1-472c-baae-973a15cbb698. The saved
workflow started its existing author/qualification/reviewer plan. This is an
operator-assisted continuation, not unattended success, a replay or a new grant.
Future work should improve the bounded planning/dispatch handoff without hiding
effect uncertainty or blindly increasing every model budget. The QA observer now
ends explicitly on completed main + saved/unrun workflow instead of waiting for
its outer timeout. Evidence: process399-operator-run.json and activity repair-setup.
Installed source396 remained unchanged during candidate work.

**A399-02, tester recovery requested a reviewer-only author tool (corrected input):**
Terminal audit399 verified133 events/49 artifacts. The author requested
application.self_build.review_provenance because Codex's test prompt told it to.
The author profile correctly hides that reviewer tool. Discovery returned a
recoverable LookupError; the model continued six successful reads and truthfully
reported the missing saved proposal. The failed schema receipt was not the fatal
exception. No assessment/proposal/candidate or checks were created by399.
Recovery400 supplies the exact saved proposal artifact, verified SHA256
93abadc2af3a8b39e59c0e88fbf1e658622fc7489f8715c2489e0508b1c77560, in the original
request. Existing Codex author/Grok checker/Grok reviewer are reused. No authority
is expanded and the old candidate remains intact. This is assisted recovery.

**A399-03, generic ValueError hides candidate handoff failure (closed404):**
The author's final blocker prose failed the strict candidate_id JSON contract,
correctly preventing dependent execution. The public failure only said ValueError,
making it look like a host/tool crash. Codex added a ValueError subclass specifically
for malformed candidate handoffs; the existing supervisor preserves its safe type
without copying model/private text. No fabricated candidate, automatic retry or
weakened validation. Focused401/402 qualification passed32 cases; installed404
after saved-candidate review403 completed against unchanged396. Raw model evidence is
already preserved in the execution archive; public raw blocker text is not added.

**A401-01, stale staged-profile test expectation (closed404):** focused401
passed29 checks, including the new real-supervisor diagnostic/cleanup/no-replay
case, then hit a test still expecting discovery22 instead of current24. The
installed profile is correctly24. Update the test to24 and explicitly preserve
reviewer-only provenance exclusion from author/validation.402 runs that case and
the two remaining real staged candidate/forged-handoff cases; do not repeat the
29 unchanged passing cases. No profile authority or runtime behavior is changed
by this test-only correction. Retain linux-preflight401 as the original failure.
402's remaining3 cases passed in101.22s, including actual contained preparation,
separate validation/review and forged-handoff rejection. No leftover test threads.

**Recovery400:** main created and dispatched the existing three-role team in6
tools/103s without an operator Run click. Codex prepared
candidate-plan-6e13d15be9c7c35ed9d5a739c5e6cb47; exact prior JS/regression hashes
are preserved, plus8 scoped CSS lines. Grok qualification completed94 candidate/
6 host tests with clean containment. First native preview failed because the tester's Playwright
callback bound Request into its bytes argument. Correct the helper signature and
repeat visual inspection only; no code/model rerun is justified by that QA error.
Corrected native preview passed at1441 and920px: full-text widths/scrollWidths
1102/1102 and581/581; exact prompt preserved, default disclosures closed, no page
errors. Screenshots inspected. Qualification and visual acceptance are actual;
independent review and installation remain separate.

**A400-01, Grok reviewer deadline (open role/efficiency limit):** Grok xhigh read
summary, all three diffs, proposal/preparation and three extra context pages,
then hit300s without recording a candidate review/verdict. No tool failure or
GPU issue was observed in that role.207 events/72 artifacts verified; workflow400
blocked/delivered at743.736s observation. Successful candidate and94/6 checks
are retained. Recovery403 uses existing Codex evidence/reviewer capsules with
max_candidates0 and exact review_candidate_ids only. No baseline/qualification
permission, new code or model loads. This is assisted saved-candidate recovery,
not unattended success.403 finished accepted/delivered216.638s and exact app files
were installed404. Grok's bounded reviewer role-fit limitation remains open.

**Direct repair396:** the user explicitly requested Codex to fix these app issues.
All A393-M1..M7, A393-H1 and A393-H2 repairs are installed and accepted396.
[Repair details and AR prevention](docs/reports/creative/2026-09-15-MEDIA-GALLERY-REPAIRS.md).
23 focused Python/10 UI checks,93 candidate/6 host sandbox tests and four packaging
checks pass. Installed verification covers1,189 source/35 native files. Existing
resource limits, backend atomicity/revision guards and model routes are unchanged.
Installed UI hashes, inline batch progress and Cancel passed; no page errors and
all resource counts0. Initial Ready observation had one tracked process; the same
launch subsequently settled to0 and passed acceptance. No second restart or model
trial. Evidence: native396-settled-acceptance.json and native396-media-installed.json.

**A393-H2, repaired396 after direct repair installation exposed it:** source-only JavaScript
regression helper passed the behavioral sandbox but was absent from the installed
Python package. Installation verification correctly stopped395 before native launch.
Codex added its explicit setuptools package-data declaration and a host-owned
product qualification check for missing/excluded non-Python regression helpers.
The corrected package passes exact installed-file checks. The new gate rejects the
actual faulty395 source and accepts396. Native restart and settled acceptance pass. Do not call395
fully installed or rerun models. This repair adds early detection rather than relying
only on late installation verification.

**Media Gallery audit (September14 local / September15 UTC):**
[Full findings, reproductions and repair criteria](docs/reports/creative/2026-09-14-MEDIA-GALLERY-CODE-AUDIT.md).
The recent donor adaptation is primarily Omni/shared-media behavior, not TQ.
The audit covers356/375/393 Media changes, their adjacent organization/lifecycle
paths and392 reviewer provenance. It is not a full four-distro completion claim.

- **A393-M1, closed396:** independent request ownership fixes refresh/selection and
  preview/detail overlap. Suspension clears verification busy state and batch progress.
- **A393-M2, closed396:** draft filters, focus/caret and disclosure survive redraw;
  server filter application stays explicit.
- **A393-M3, closed396:** generated complete Unicode16 casefold matches Python;
  real backend previews and exhaustive nonidentity casefold vectors pass.
- **A393-M4, closed396:** one label per line preserves commas; editor limits include
  separators for maximum valid tag/collection lists.
- **A393-M5, closed396:** single and batch submissions retain the same command ID
  through uncertain failures/retries; changed submissions receive a new identity.
- **A393-M6, closed396:** at most4 parallel metadata reads,30s shared deadline,
  inline progress and cancellation; backend atomic batch authority is unchanged.
- **A393-M7, closed396:** unavailable controls are neutral and use not-allowed;
  explicitly busy controls use progress. Reviewed-preview gating remains intact.
- **A393-H1, repaired and installed396:** provenance read verified
  the entire sealed candidate twice per page. Codex removed the redundant scan;
  journal hashing and one full tree verification remain. Four regression cases
  failed before; all17 provenance tests pass after (7.38s). No authority/cache change.

The original native audit ended with no page errors and all resource counts0.
The subsequent direct repairs are installed396. No live artifact mutations,
model calls/loads or new AR operation. Native acceptance and installed UI checks pass.
AR's existing candidate suite now covers these integration cases; reviewer guidance
explicitly distinguishes copy/callback assertions from complete UI evidence.
Patterns: transient state lost by redraw, shared request invalidation, duplicated
client/server rules, and small responses hiding serial or repeated expensive work.

**393 acceptance milestone:** The fresh main-owned workflow completed accepted/
delivered472.973s; resources0. Main created its team/task list/dispatch in2m10s.
Codex author prepared candidate-plan-334aa213e0ced6a494954525347df457; Grok xhigh
called qualify once and completed in two model exchanges39.789/10.155s. All three
checks passed (92 candidate/6 host). Independent Codex made8 successful reads/review
calls, including all four new provenance documents, verified matching current base
and exact diffs, then approved candidate and workflow. Main delivered the saved result.
This is assisted recovery of AR's own retained edits, with no tester-created team or
mid-run steering. It establishes this complete bounded chain, not general10/10.

Native393 preview passed the changed copy, real64-item batch interpolation, search/
Escape and selection outside the current page; screenshots inspected. The first
preview stopped on a QA scroll handle replaced during rendering; action-time DOM
resolution fixed the helper, with no product change. The exact accepted two files
were adopted and frozen using existing hash-bound qualification, no rerun. Installation
verified29.594s; final native393 restart passed (Ready89.979s/total113.296s).
Installed app.js SHA matches the exact approved candidate, visible copy confirmed,
no page errors and all resources0. App remains open on Media Library.
207 events/73 immutable artifacts audited. Evidence: autonomy393-analysis.json,
operation-audit-autonomy393.json, native393-media-candidate-v2.json,
ar393-qualified-candidate.json, native393-acceptance.json and
native393-installed-media.json under artifacts/qa/harness-readiness-20260907.

One author safe_regex_v1 search used unsupported alternation and failed explicitly;
the same task corrected to literal searches and finished. No retry budget increase
or new harness workaround. This is a recovered input mistake, not an open blocker.
UI follow-up: existing technical organization headings remain, and the screenshot
shows Apply reviewed batch appearing enabled at0 selections. Inspect its affordance
and gating in the next bounded AR UI task; this copy-only candidate did not change it.

**A391, candidate preparation evidence unavailable to independent reviewer (fixed392; accepted393):**
391 reached all stages: Codex main created/dispatched its own team in1m51s,
Codex prepared candidate-plan-c92f360107454b0cb96b56068dcaa827 and Grok xhigh
qualified it once. All three checks passed (92 candidate/6 host behavior tests).
The independent Codex reviewer verified both full diffs and found the exact requested
edits, but rejected because the role's tools expose neither saved assessment/proposal
bodies nor their preparation linkage/current-base observation required by this task.
No code defect or failed integrity check was observed. Terminal blocked/delivered
433.664s, resources0. The immutable rejection cannot be overwritten; do not rerun
checks or claim this candidate accepted. Codex is adding bounded, candidate-scoped
preparation evidence reads to the harness, preserving existing authority and history.
Native plan/round screenshots and operation-audit-autonomy391.json retain evidence.

392 directly implements candidate-scoped provenance pages for assessment, exact
proposal, immutable preparation and read-time source identity. Existing hashes,
read authority and immutable review decisions remain enforced. Legacy typed-proposal
blobs are readable by the candidate's exact request hash; absent legacy bytes are
explicitly unavailable. New preparations retain exact proposal metadata. Assessment
reads now enforce their64KiB bound before allocation. Discovery24/routing2.32 enroll
the new read tool; older projections do not advertise it.33 focused frozen tests
pass22.62s; all69 historical catalogs checked unchanged in2.041s. Initial development
failures were test fixture assumptions (manifest requires a binding; workflow review
requires its real orchestration.v2 contract), corrected before frozen acceptance.
Installation verified33.647s (1185 source/35 native files). Native392 accepted:
Ready90.391s/total113.605s, no page errors, resources0. Native392 successfully read
all four real391 documents, one page each, and accurately reported changed source.
The idle main's native routing rebind succeeded.393 then completed on unchanged392
after preimage checks: Codex author/main, Grok xhigh checks, independent Codex review.
Request chat-488ef788-5f07-4861-9a24-297e164d9bf5 is terminal; see accepted milestone above.
The first routing UI helper timed out before asynchronously loaded controls appeared;
a bounded30s wait completed the same native reviewed action, no duplicate submission.

**A390, Grok author deadline after successful reads (open role/efficiency limit):**
Current-base trial390 is terminal blocked/delivered497.147s, all resource counts0.
Codex main created its own team/task list/run in about2m19s. Grok xhigh author
completed14 successful tools (status, two hashes, six searches, four reads and
assessment), but no proposal/preparation. Three completed exchanges consumed
75.840/72.840/100.893s; the fourth hit the existing300s task deadline. Saved
assessment media390-current-base-20260914 is retained. No candidate was created,
so checker/reviewer did not run.129 events and immutable artifacts were audited.
This does not establish a new harness exception or universal Grok incapability.
Do not enlarge deadlines or rerun unchanged. Authorized fallback391 uses Codex
author/main, Grok xhigh fixed checks and independent Codex review on SAME source389.
Preimages were rechecked unchanged before dispatch. Maximum1 new candidate;
original AR-authored edits only. Native inspection and terminal receipts retained.

**A389b, real recovery blocker is stale source; do not weaken the integrity guard:**
On unchanged source389, Codex main dispatched in2m02s. Grok4.6 xhigh successfully
found/read the candidate and invoked qualify once (4 exchanges/4 tools). Exact
saved-check authorization therefore works through the live harness. Qualification
correctly rejected before checks: source repository changed after candidate preparation.
The candidate was sealed on384, before the required harness repairs. Its before-side
app.js diff likewise failed source SHA verification. Codex independently returned
a strict blocked:harness verdict rather than approving absent qualification.
No tests or candidate approval occurred. Main delivered the blocked result; observer
terminal334.690s.129 events/41 artifacts verified; all resources0, no local load.
Preserve candidate-plan-3bdb5254d83172ca7234e8725b397b56 and all issued IDs.

QA should have preflighted that source eligibility BEFORE model recovery trials;
prepared/sealed does not mean it remains qualifiable after an installation. This
was avoidable testing overhead. Qualification reads the current base, so fresh
explicit check permission cannot make an old-base candidate eligible. Do not remove
that check or reconstruct unavailable before content. Next390 carries AR's exact
saved literal edits into one new current-base candidate, preserving old evidence
and intervening harness changes, then checks/reviews without updating source again.
Read-only preflight must verify each old edit occurs once before spending models.
This is explicitly new current-base work, not replay or mutation of the old candidate.

Native Round Inspect exposed actual worker completion and reviewer tools/failures,
but the updated details remain far below the button. Add reveal/focus behavior to
A384-03's later AR UI task. No separate speculative UI refactor is started here.

**A389, invalid-action recovery proved live; Qwen tool discovery still blocks (open):**
On installed389, Codex main again created/saved/dispatched its own recovery team
in2m16s (5 exchanges/7 tools). Qwen16K/2048 completed8 exchanges/9 tool requests:
6 catalog searches, one wrong author-wrapper request for a candidate read, schema
lookup and successful author_state candidate read. The wrong call now receives
durable invalid_arguments, and Qwen continued in the SAME task without approval,
reauthoring or a new budget. This closes A387-01's incorrect approval stop in live
use. It nevertheless exhausted8 turns before qualification. Exact qualify lookup
returned the tool; broad multiword queries produced empty/unhelpful matches.
No invisible qualifier or context/output overflow is established. Five saved
policy11 rollovers at turns4-8 kept actual prompts5,464-10,506 and outputs59-856
within the16K/2048 limits, with immutable projection/source artifacts verified.
Do not increase limits or blindly retry Qwen; improve local selection efficiency
in later focused work. Use the existing Grok-checker/Codex-reviewer routes now.

Workflow native-main-media-recovery-codex-20260914-389 is terminal blocked; Grok
review never ran. Main delivered accurate saved failure evidence (3 exchanges/5
tools); observer terminal313.973s. Operation workflow-d0143eb0754cc70ac6ea2827c5996d02-r0;
121 events/50 immutable artifacts verified. Exact LM
ar-lms-63ea64a650964fd5ae6b8848dd79eac5 released/all resources0. No qualification,
review or candidate mutation. Native Process active/task-list screenshot retained,
directory page5. Preserve the existing candidate and all issued IDs. One fresh
CLI fallback389b uses source389 without another install or local load.

**A387-01, wrong tool action becomes approval pending; repair installed389:**
Codex-main recovery387 autonomously created the correct two-agent team, saved the
requested task list and dispatched in2m30s (5 model exchanges/7 tools). Qwen ran
at16K with2048 output, using5,212/6,424 prompt and132/613 output tokens in two calls
(7.664/16.499s). It read self_build.status, then called self_build.author with
action=candidate to READ the saved candidate. This is an invalid wrapper/action,
not an attempt evidenced to rewrite code. Task authority returned no approval,
and the worker stopped as RuntimeError instead of receiving actionable invalid
input feedback. The guard prevented effects, but recovery was unnecessarily lost.
The new16K runner regression reproduced pending approval before the repair.388
validates the author wrapper's fixed actions first and uses the existing durable
invalid_arguments path, with exact author_state/qualify guidance. No auto-approval,
redirection, new retry or deadline reset.388 passed9 durable denial/approval checks;
the continuation test recovered successfully but asserted approval_id on compact
feedback, which omits it. Corrected the assertion to inspect the full receipt.
389 passed that test and12 wrapper checks (13 in1.58s), reusing the9 passing checks.
No surviving threads. Installed1184 source/35 native files verified in29.108s;
native389 accepted (Ready81.800s, total100.430s, no page errors/resources0). Fresh
recovery389 issued as chat-cb726faa-e22e-41ad-a6f2-cd6d5ed2cb14; observe without replay.
No new role or contract version.

Workflow native-main-media-recovery-codex-20260914-387 is terminal blocked; Grok
review did not execute. Main read saved evidence and delivered an accurate blocked
report (3 model exchanges/5 tools, including one unavailable qualifier-schema lookup).
Observer terminal251.984s, operation workflow-ce2e1489897235d31a310c1ce794c9e4-r0,
delivery workflow-completion-536ad331acfe421a34add767821de6d289e606fff05d6f7212bc4b2c6c428505.
89 events/28 immutable artifacts verified. Qwen instance
ar-lms-60624578c87d40cfaafa6d9748575e3d released/all resources0. The saved candidate
is still unqualified/unreviewed; preserve it and all terminal IDs. Native Process
showed actual running work/task list on page6, reaffirming A384-03's navigation
and long-prompt readability follow-up. A384-01's undersized working output did
not recur. The broader combined-role authoring instructions remain a tuning
concern; do not add a speculative role/harness redesign before testing this exact fix.

**A386-01, recovery capsule guidance mismatch corrected387; live acceptance pending:**
Post-fix Grok4.6 xhigh request chat-3473351a-d447-4716-adce-4f7b0cf4c014
created two agents and attempted workflow native-main-media-recovery-20260914-386.
The combined repository-self-build phase requires capsule_kind=sub_orchestrator,
even for saved checks. The new guidance said validation worker without stating that
kind; Grok created a plain worker. Existing validation correctly rejected the plan
before saving, but its error also misleadingly called the required capsule an author.
387 states the exact capsule kind, workload role and no-descendant configuration,
omits new-author instructions when max_candidates=0, and corrects the error text.
No permission/routing guard is relaxed.37 focused checks pass (63.32s), including
saving the supported plan without an author dependency or model execution, with
no surviving threads. Installed1184 source/35 native files verified in30.411s.
Native387 accepted: Ready81.761s, total100.508s, no page errors/resources0 before
loading Qwen. Authorized Codex-main recovery387 is issued as
chat-f8a76da4-a04d-41f5-8e9a-546577d583e4; observe without replay.

Trial386 hit its deadline with no workflow or local inference. Four Grok exchanges
took78.001/33.598/63.431/103.477s;16 tools included7 discovery calls, two agent
creations, an unnecessary read of the nonexistent workflow, and a qualification-log
read without its required digest. The actual plan retained2048 Qwen/4096 reviewer
output budgets and the requested scope.55 events/17 immutable artifacts verified.
Observer terminal323.391s. Exact LM instance ar-lms-c3533931f88445e2b5318fd06baa7451
released, all four resource counts0. Preserve the failed IDs and original candidate.
This is mixed guidance/role-efficiency evidence, not proof Grok cannot orchestrate.
Use the authorized Codex-main fallback after this focused repair; retain Grok review.

**A386-02, legacy tool budget hint still needs alignment (open):**
The saved create_workflow schema says typically800 for a small check. Source386's
request guidance and UI correctly explain per-call reasoning/tool output; trial386
used the requested2048/4096. Update the legacy schema hint when advancing discovery
contracts with preserved historical hashes. Do not change retained catalog bytes
in place or enforce an arbitrary output floor. This did not cause trial386's stop.

**A386, explicit saved-candidate check recovery installed; live acceptance pending:**
The user authorized continuing the operation and retesting Grok main after fixes.
Task options now accept qualify_candidate_ids for exact saved qualification and
baseline checks, independently of review_candidate_ids. Existing review grants
retain their old meaning. max_candidates=0 permits no assess/propose/prepare work;
the new recovery UI can select Saved work only and explicitly enable checks.
Chat draft state survives view changes, is scoped to one request, and clears
after sending. Manual workflow controls and public request schema expose the
same options. Existing principal, expiration, task lineage, exact-candidate,
independent-review and no-promotion boundaries remain enforced.

Coordinator guidance and manual output-limit help now explain that reasoning and
tool calls consume output budget before the final handoff. Recovery uses the
existing operation.repository-self-build.worker, avoiding the author dependency
required by the new-author validation phase. No new role, guessed retry, deadline
extension or relaxed JSON validation.42 authority/manual checks passed; frozen385
passed10 backend/API and142 UI checks before two test-only failures (the new
conversation fixture lacked canonical completed history, and one old test treated
zero as invalid). Corrected386 passed115 affected client checks in0.270s, reusing
the passing panel checks. Installed source files1184/native35 verified in30.110s.
Native startup accepted: Ready86.118s, total104.081s, no page errors/resources0.
The fresh Grok xhigh trial exposed A386-01 before dispatch; preserve candidate
candidate-plan-3bdb5254d83172ca7234e8725b397b56 and all prior terminal IDs.

**A384, autonomous planning/dispatch and candidate preparation now observed:**
Fresh Codex-main request chat-6c2a12e7-bf37-4c68-83f5-95451d81ff1c created its own
three-agent team, saved the requested task list and ran workflow
native-main-media-codex-20260914-384. Main finished in3m24s (8 model exchanges,
29 tools). Codex author prepared candidate-plan-3bdb5254d83172ca7234e8725b397b56
through assess/propose/prepare_saved; only app.js and self_build_tests/
test_media_page_filters.py changed. No candidate code was authored by the tester.
The author completed6 model exchanges/17 tools. Qwen validation then failed before
any tool; dependent Grok review did not run. Main autonomously read saved evidence
and delivered an accurate blocked report (5 model exchanges/8 tools). Observer
terminal438.020s, delivery request
workflow-completion-e7a5c2ef341a544f61132ff08916a8c527074b2943c618084ce4b68d8854cc66.
208 events/79 immutable artifacts verified. No qualification, approval, repair,
installation or promotion occurred. This is a planning/dispatch/build milestone,
not a fully accepted unattended workflow. All QA models are released/resources0.

**A384-01, planner undersized a reasoning model's output allowance (open):**
The saved Qwen validator assignment explicitly set max_output_tokens=300.
LM Studio used3,984 prompt tokens and exactly300 completion tokens in8.890s,
finish_reason=length; the harness correctly reported output_budget_exhausted.
The actual16K context was sufficient. A tiny final candidate_id handoff does not
justify a tiny working budget for reasoning and tool calls. Improve planning
guidance/output-budget visibility and use adequate per-call output room on the
next local validation; do not increase advertised context or blindly replay the
failed workflow. The native endpoint guard correctly prevented a false success.

**A384-02, saved candidate recovery implemented386, live acceptance pending:**
Candidate-plan-3bdb5254d83172ca7234e8725b397b56 remains prepared and unqualified.
Before386, task_build_authorization tied qualify/baseline to the original task's
candidate reservation. A new task's review_candidate_ids only permits independent
review, explicitly excluding qualification/baseline/rebuild. That is a preserved
authority boundary, not a reason to discard the candidate or silently borrow the
old grant. Complete recovery with an explicitly supported exact qualification
authorization, then independent review, reusing the existing candidate. Source386
adds that explicit qualification permission; the live recovery is next (A386).

**A384-03, Process navigation/readability follow-up (partly closed411, app UI scope):**
The actual new workflow was on directory page7 (106 visible stored workflows).
The existing Next page/View controls work; the first QA attempt incorrectly
assumed page1 and was corrected. Screenshot native384-owned-workflow.png shows
accurate blocked/clear-resource/delivery status, but finding current work requires
paging and the original task rows displayed full worker instructions.404 completes
AR-authored concise summaries, expandable exact instructions, bounded retention
and wrapping, with native acceptance.411 adds direct known-ID opening and at most8
successful Recent views, with guarded owner-scoped reads. Global recent/active
workflow discovery and technical status copy remain open. The bounded Recent
views list is not a claim that every directory/search concern is finished.

**A383-01, nested CLI tool arguments repaired384 and live dispatch verified:**
Codex-main trial native-main-media-codex-20260914-383b failed at model exchange6
with ValueError: model tool arguments must be finite JSON. The source378 call-ID
repair re-created ModelToolCall from its recursively frozen arguments; nested
mappingproxy values cannot pass ordinary JSON encoding. This is a harness defect
affecting either CLI, not evidence of invalid Codex output. The focused nested
workflow regression reproduced the exact failure before the correction. Use the
existing as_dict JSON export when preserving arguments during call-ID scoping.
Source384 now does so without relaxing validation or removing request-scoped
identities.89 affected checks passed in3.79s, covering both CLIs, nested objects
inside arrays, exact retained arguments, immutable results and existing duplicate
label rejection. Installation verified1,184 source/35 native files in31.057s.
Native384 accepted: Ready83.718s, total102.284s, no page errors/resources0.
Live384 then created and ran a nested workflow and prepared a candidate. The
serialization defect is closed; the independent Qwen budget issue is A384-01.

Codex383b request chat-309ac2a5-3a4c-46f2-8389-f2a6c1ca1a84 created three agents
and completed20 tools (4 discovery,3 create,9 search,4 read_range) before the
exchange6 serialization error. Five completed model calls took22.489/24.065/
16.218/17.099/14.345s; reported input32,599 ->49,535. UI failure2m44s; observer
terminal190.529s. TQ agent_context.py was actually read, and VME/source searches
ran, but no workflow/candidate.64 events/26 artifacts verified. Qwen16K instance
ar-lms-2ab41557625e4b6b95308978cd9350b4 was released, all resource counts0.
This is a role substitution trial, not an isolated model benchmark: route context,
history and selected provider differ. One QA navigation timeout occurred before
any LM load was issued because two UI helpers overlapped; the subsequent single
load succeeded after they were serialized. It was not an LM Studio failure.

**A383, Grok main retry / Codex comparison:** user authorized retaining Grok where
capable and replacing it with Codex if failures persist. Fresh native trial
native-main-media-efficiency-20260914-383 used source382, Grok4.6 xhigh and the
same1908-character Media copy objective. Request chat-f7c9e537-9895-441b-a840-6b433209e6e6
hit the300s bound, creating its own three agents but no workflow, dispatch or
candidate. Three completed model exchanges took60.128/64.760/73.148s;
reported input25,140 ->42,876 ->47,609. Fifteen tool calls comprised10 discovery
calls, one correct orchestrators.manage examples query, one not-found workflow
read and three child creations. Correct examples usage is now observed; recovery
from the new unknown-capability error was not exercised. A379-01 remains open.
Terminal audit verified51 events/18 artifacts. Owned Qwen16K instance
ar-lms-3387c25b44a2407c8a82b81d9217d8c5 was released; all four resource counts0.
No workflow replay, model reasoning downgrade or new production source changes.
The authorized Codex-main comparison exposed A383-01, fixed384; its subsequent
live attempt reached authoring and A384-01. Keep Grok in capable roles. These
results do not attribute every planning failure solely to either model or harness.

**A379, combined efficiency/failure changes installed382, native accepted:** user approved
implementation while emphasizing reasoning quality. Keep Grok4.6 xhigh; no automatic
reasoning downgrade. New context policy11 caps optional schema pages at24KiB on
large routes, preserving required/promoted schemas, exact user messages, archive
readers and policy1-10 reconstruction. An additional host cue prioritizes supplied
schemas/context and the exact saved workflow evidence before further discovery.
CLI monitoring now recognizes supported terminal events independently of UI
streaming and retires owned processes before recording diagnostics; nonzero exits
also clean up descendants holding pipes rather than waiting for the full timeout.
Generic recoverable errors, quiet valid execution and Grok nested/foreign labels
must not trigger early failure. The installed Grok help confirms json-schema implies
JSON mode; streaming-messages-json is not substituted for constrained output.
Grok multiline terminal JSON still requires final parsing; no incremental parser
or idle-kill heuristic was added. Existing activity UI is reused.

Qualification379 stopped on a new test's wrong public observer method; the corrected
development checks passed10 real-child checks. Qualification380 passed133 affected
checks before an existing test pinned routing2.13 rather than current2.31. The
behavioral assertions are retained; qualification381 passed66 checks to complete that interrupted
scope and covers the small provider-specific label correction. New catalog checks
pass at8K/16K/128K, including exact constraints, promotion beyond the optional target,
and saved-run replay. Native381 accepted (Ready81.794s, no page errors/resources0).
Native382 also accepted (Ready84.074s, total102.694s, no page errors/resources0).
Installation verified1,184 source and35 native files; all QA model instances released.
The one live trial failed main planning; no prior workflow was replayed.

**A379-01, main discovery overhead still open:** fresh native request
chat-222586c6-3363-44b8-a0f6-ed7c0d61be18, intended workflow
native-main-media-efficiency-20260914-381, exhausted300s before saving a workflow.
Grok4.6 remained xhigh. It created media381-author (Codex), media381-validator
(Qwen27B16K) and media381-reviewer (Grok); none ran. Five completed CLI exchanges
took64.370/27.618/32.607/24.289/64.097s; the sixth hit the task deadline. Initial
reported input24,704 tokens grew to47,692. Earlier initial input30,038 is a useful
observation, not a controlled comparison: the new task prompt was shorter too.
Nineteen tools included12 schema/catalog calls, one read of the not-yet-created
workflow, three empty example queries and three child creations. No history refresh,
donor content read or candidate. Preserve all issued identities; no replay. The exact
LM instance ar-lms-014ba0f80c934bcb81e026e99052c172 is released; all resource counts0.
The existing native activity drawer displayed failed reads before the time limit.

**A379-02, misleading empty example lookup fixed382:** three queries supplied action
names as capability_id; contracts.read returned success with empty examples. Unknown
service IDs now receive contracts.unknown_capability with the correct service-ID
example orchestrators.manage; valid services without examples still return an empty
list. Nine targeted API/activity checks passed. Future live model recovery is pending;
do not claim this alone resolves main planning. The overall running-request label is
also corrected from Preparing your request to Request in progress.

**A379-03, QA cleanup payload corrected:** lm_cleanup381 initially sent unsupported
command_id to lmstudio.unload; the API rejected it before SDK dispatch. Corrected
confirmed:true request released only the exact idle trial model. Original/corrected
issued receipts and lm381-released.json are preserved. No product unload defect.
See [the combined implementation report](docs/reports/harness/2026-09-14-GROK-LATENCY-AND-EARLY-FAILURE-REVIEW.md).

**Combined Grok speed/failure review:**
[The checked recommendations](docs/reports/harness/2026-09-14-GROK-LATENCY-AND-EARLY-FAILURE-REVIEW.md)
join A375-01/A376-01/A376-06 into one bounded improvement sequence. Correction to
the initial advice: Chat already displays elapsed time, tool/issue counts and last
activity age after15s. Reuse it. Grok reasoning already has route configuration;
the current QA profile uses xhigh, and a controlled lower-reasoning comparison is
still pending. Reduce unnecessary context/inspection, then verify supported live
terminal signals without interrupting recoverable errors or quiet valid calls.
No additional inference, code change or installed-baseline change in this review.

**A376-06, supported early failures implemented381; Grok progress limitation remains:**
The existing process loop now stops on explicit supported terminal protocol failure,
independent of UI streaming, and cleans up before retaining diagnostics. Nonzero
process exits with descendant-held pipes also return promptly. Actual-child tests
preserve recoverable errors, quiet success, cancellation/cleanup and correct provider
status interpretation. Grok uses constrained final JSON: a complete first-line
terminal document is recognized early, while multiline output remains with final
parsing. No intermediate reasoning-progress contract is claimed or guessed. Existing
elapsed/tool/issue/last-activity feedback is reused; no idle kill or extra model polling.

**Autonomy trial376 / A376-01, partial planning and failed dispatch:** the user
asked AR itself to plan, inspect donor/source material, choose its team and own
review/repair. One native Chat request, chat-2f330054-2030-4093-8d67-7127fd461d2b,
asks the main Rocko to address A375-03 using workflow
native-main-media-autonomy-20260914-376, an explicit task list, at most two
candidates and one repair round. The tester supplied requirements, source roots
and available routes, but no patch, child identities, assignments or workflow.
Grok leads; full LM Studio Qwen27B is loaded at16K as
ar-lms-781856b2cc4942eca265777d665d47fe, with Codex fallback available.
Grok created media376-author (Codex), media376-validator (Qwen16K), and
media376-reviewer (Grok), then saved a valid three-stage task list with review
dependencies and one repair round. The main request exhausted300s before its
run_workflow call. No worker, candidate or qualification ran. Three Grok exchanges
took92.764s,112.936s and68.332s; prompt counts30,038/43,232/45,676. Eight tools
included unnecessary-for-this-request history refresh (12.5s), model-pool/status
reads, three successful child creations and the saved workflow. Checking the
not-yet-created workflow returned not-found and did not prevent later creation.
One audit verified37 events/11 artifacts. Preserve the issued request and plan;
do not recreate or silently dispatch it. This exposes planning latency and
missing unattended recovery to dispatch; no blanket time-limit increase is made.

A fresh, narrow native recovery request chat-6eaee6d0-e428-4671-ac72-f4d66d2b6149
asks Grok to run its exact unstarted plan, without repeating source/team planning.
This is explicit tester-assisted continuation, not an uninterrupted autonomous
pass. Those attempts ran on source375. Actual donor reads, qualified app changes,
independent approval and successful final completion were not established.

**A376-03, cross-task recovery guidance fixed and installed378:**
the second Grok request also reached300s. Its typed run call was rejected because
the workflow belongs to the original chat task. It changed run_id and retried,
then spent the remaining budget on discovery instead of requesting exact approval.
The generic application.orchestrators.manage effect tool already supports that
approval path; the error did not identify it. The direct harness change now names
the existing tool/payload, says to preserve IDs and confirms no run/control occurred.
One composed regression proves no dispatch before exact approval, then successful
execution of the original plan without changing its config/root/origin/expiry.
127 affected checks passed in46.42s, with no surviving test threads. No new tool,
authority bypass, automatic retry, deadline increase or catalog revision was added.
Evidence: linux-preflight376.json; recovery audit53 events/15 artifacts.

**376c blocked, explicit UI dispatch:** native Run started AR's unchanged plan once
as run-355647a4-65ea-4e4f-80e0-9f75190aaab5. The external tester clicked Run;
AR authored all three agents, assignments, dependencies and requested task list.
This separates the genuine main planning result from the failed unattended start.
No prior run/candidate existed to replay. The original request's build grant and
two-candidate limit are retained. The author failed after two exchanges; downstream
Qwen/review did not run. Main result delivery also failed. All work is terminal,
the exact LM instance is released and all four resource/cleanup counts are0.

**A376-04, CLI call identity fixed and installed378:**
Codex's first response requested three unsupported safe_regex_v1 alternation
searches. Its next response corrected them to literal searches but reused the
response-local labels donor_vme and donor_tq. The global mediated-run ID guard
then raised MediatedModelToolTurnIndeterminate before executing any corrected
call. No assessment, proposal or candidate existed. The CLI adapter now namespaces
each valid local label by its exact provider request. Same-request retries remain
deterministic, and duplicates within a single response still fail. The raw response
hash and existing runner replay/authority checks remain intact. Both CLI adapters
pass the new regression;58 affected checks passed1.33s with no test threads.
377's first qualification stopped on a new test fixture missing required:[];
378 corrects only that fixture and completes the previously interrupted checks.
No product change was made in response to that fixture error.

The author audit verified28 events/7 artifacts. Owner delivery audit verified72
events/27 artifacts; its last response also reused res-examples after a prior
exchange, after24 tool calls and6 observed model exchanges; no final assistant
summary was saved. Planning and completion efficiency
remain A376-01/A375-01. Restricted-regex usability remains open: the model corrected
the rejected syntax, but successful donor reads and the Media change are unproved.

**A376-05, recurring native status timeout:** the UI status observer again timed
out opening a new application-client session during result delivery. A later
read-only check recovered terminal status without replay. This reinforces
A373-03; cause is not established. Evidence: the retained376c observer interruption
and media376-final-status.png. Candidate/helper tests do not close this issue.

Source378 contains the two direct harness corrections over375. Source376
and378 qualification receipts are retained; installation verified1,184 source and35
native files in30.969s. Native restart accepted in94.349s, Ready at74.119s,
with no page errors and all four resource counts0. No live post-fix model trial
has run yet; do not equate adapter fixtures with full self-build acceptance.
See [the complete trial report](docs/reports/harness/2026-09-14-MAIN-LED-SELF-BUILD-TRIAL.md).
No new fork/model download, new dependency, broad provider sweep, budget increase
or AR-authored harness repair occurred in this slice.

**A376-02, QA observer corrected:** the existing observer waited for terminal
workflow status even when main had failed and its saved workflow was still ready
with has_run_request=false. Its read-only process was stopped; the original
snapshot is retained. The recovery observer recognizes this idle failure state
and separates deliberate resident-model ownership from active work. A mistaken
dialog Close locator was corrected before the recovery request was sent; there
was no duplicate dispatch. These are test-helper defects, not AR app fixes.

**Accepted mixed coding milestone:** workflow native-media-codex-lmqwen-20260914-375
prepared candidate candidate-plan-c7c99eba85ed15c8a484507ba51b712c against source374.
AR Codex authored the six-line Escape handler and its regression; full LM Qwen27B
at16K ran qualification once; Grok4.6 xhigh independently approved the candidate
and workflow. All three checks passed (including6 host/92 candidate behavior
tests). Workflow accepted at445.772s and Grok owner delivered at597.639s.
Qwen made2 exchanges with prompt counts5,272/6,573 and no context overflow.
148 events and50 immutable artifacts were verified in one audit. Native visual
acceptance passed, preserving page/family/layout/selection and measuring redraw
counts1,1,2,2 across Escape/empty/Enter/following-change cases. No app patch bytes
were authored by the supervising Codex; it adopted AR's exact reviewed files.
The owned LM instance is released and all four resource counts are0. Source375
contains these two app/test files over374;1,184 installed source files and35 native
source files match. Final native restart accepted (Ready100.692s), and an actual
installed Escape check passed with the exact served app hash, no page errors and
all resources0. Evidence: native375-acceptance.json and native375-installed-media.json/png.
No global
turn/time limit was increased, no new fork/model was downloaded, and no passing
qualification suite was repeated. This tester-created sequential team proves the
bounded mixed workflow, not autonomous team sizing or every coding task.

**A375-01, open efficiency follow-up:** the owner spent about152s delivering an
already accepted result, making18 read calls including assignment pages, candidate
diffs and duplicate qualification-log reads. It did not rebuild or rerun tests.
Reduce redundant completion inspection while retaining exact evidence references;
do not increase limits or assume xhigh is the right setting for every role.

**A375-02, QA measurement corrected:** the first native Escape count check ran
while model work was active and without awaiting selected-detail readiness. The
visible behavior assertions passed, but the redraw assertion failed without its
observed count being retained. That measurement is inconclusive. The preserved
v2 check waits for idle work and loaded detail, records actual counts, and passes
with the identical candidate. No production redraw defect or repair is claimed.

**A375-03, UI copy follow-up:** the native screenshot still exposes implementation
terms such as "caller-scoped curation index", "two-part revision proof" and
"bounded page" in Media Library. These labels remain an app usability cleanup
for AR to author, not evidence that broad UI polish is complete.

Evidence: media375-analysis.json, operation-audit-native-media375.json,
native375-media-candidate-v2.json, ar375-qualified-candidate.json and
lm375-released.json in artifacts/qa/harness-readiness-20260907. The actual accepted
screenshot is native375-media-escape-v2.png. Earlier373/373b failures are retained.

**373 installed and accepted:** A368-04 discovery uses all space-separated
keywords with exact IDs/suffixes first and retained description matches, under
new discovery23/routing2.31 only. Prior discovery versions remain unchanged.
The eight-turn/global time limits have not been increased. A368-06 now has a
typed SDK server-rejection path: require its server payload, then confirm the
exact instance absent before releasing its reservation. EOF, timeout, failed
confirmation, an instance still present and post-load readback failure remain
uncertain. Original server errors are retained.372's first qualification stopped
on a test assertion treating broker.snapshot() as an object instead of its dict;
that assertion was corrected in373. Qualification passed65 tests in25.24s;
88 old catalogs and66 old query-page hashes are unchanged. Native373 reached
Ready in97.935s, with matching source/native files, no page errors and all four
resource counts0. The idle main session was rebound to2.31 through native Manage;
history was preserved. No global turn/time limit increase or additional fork.
The corrected Grok-author/local-LM-Qwen-validator app trial reached the author's
300s deadline. This acceptance does not establish unattended authoring readiness.

**A373-01, open: Grok author latency after the corrected task.** The source373
trial supplied valid candidate paths, exact callback/helper/test source and
verified hashes. Grok4.6 at xhigh completed3 exchanges and9 read-only tool calls;
one exchange took203.393s. No assessment, proposal or candidate was newly written.
The prior saved assessment remains available.39 events and14 immutable artifacts
were verified once after the operation failed. Validator and reviewer did not run.
This failure no longer has the prior disallowed-test-path explanation. It shows
that this author configuration did not fit the existing300s bound, not that every
Grok role fails or that the global deadline should be expanded. The terminal
failure delivered at461.988s. Fresh Codex-author recovery373b exited before tools
because of the sign-in problem below. Never replay either failed workflow.
Evidence: media373-analysis.json and operation-audit-native-media373.json under
artifacts/qa/harness-readiness-20260907. A368-04's catalog defect is fixed, but
role/tool-budget and author readiness remain separate open acceptance work.

**A373-02, fixed in374: one CLI diagnostic stream excluded the other.** Codex
fallback373b exited1 before any model result or tool call. Its sanitized receipt
has7,781 stderr bytes and415 stdout bytes. Unstructured stderr consumed all32
parse attempts; stdout received0. The original provider cause cannot be recovered
from this metadata. The existing regression explicitly expected that exclusion,
so the coverage itself missed the usability defect. A small correction now
reserves16 attempts per stream when both have data, retaining32 total and the
existing byte/depth/private-text limits. Single-stream behavior keeps32 attempts.
81 focused checks pass in4.50s. Installed374 native acceptance reached Ready
in96.136s with no page errors and all four resource counts0. A subsequent short
diagnostic confirmed stderr used16 attempts while stdout retained its four
protocol labels (thread started, turn started, error, turn failed). No arbitrary
private text is added to product logs, and diagnostic labels do not authorize retries.

**A373-03, open observation: native status read timeout.** During373b result
delivery, the QA observer's new FirstPartyApplicationClient session timed out
at30s. A later read succeeded and confirmed delivery without replaying work.
The original interrupted observer is retained. Cause is not established.
Both373/373b workflows are blocked and delivered; the exact LM instance was
unloaded through native UI and all four resource/cleanup counts are0.
No app candidate was produced, and the dependent local validator did not run.

**A374-01, profile sign-in recovery:** the short operator diagnostic identified
Codex's refresh token as already used. The grok-codex profile selected the old
reviewer login (last refresh August27, access expired), while the existing AR
worker Codex login remained usable. Token/account values were not printed or
saved; only age and equality metadata were inspected. Using the supported
CLI_ROOT override to that existing AR home returned AR_CODEX_OK in10.326s.
No credentials were copied and no user logout/relogin was needed. The portable
grok-codex launcher now points Codex's reviewer/fallback role at that same existing
Codex home. Native restart accepted (Ready98.943s, no page errors, all resource
counts0); the running Python host's nonsecret environment confirms the exact
Codex CLI_ROOT. Source374 code is unchanged. The initial QA environment inspector
filtered cmdlines too narrowly; checking selected keys across processes confirmed
the host configuration without exposing other environment values.
The short probe was outside the app broker and does not prove the coding workflow.
Evidence: codex374-diagnostic.json, codex374-worker-diagnostic.json,
cli-auth374-metadata.json, native374-auth-acceptance.json and
native374-auth-profile.json in the QA directory. No models or workers remain active.

**A374-02, open follow-up:** provider sign-in management is not fully covered by
this QA-profile correction. Stable login selection across interchangeable roles,
clear sign-in/renewal UI and imported OAuth refresh-token ownership need their
own supported design. Do not automatically copy rotating tokens among separate
homes or report the broader CLI authentication lifecycle complete.

**A368-05 diagnosis:** the retained5.04GB file is
`mtp-Qwen3.8-Flash-Next-Q8_0.gguf`, an MTP component, not a standalone small
assistant. LM Studio's generic type/parameter metadata did not express that
distinction. The publisher's [MTP instructions](https://unsloth.ai/docs/models/qwen3.8-next#mtp-guide)
use the component as a draft alongside the full model. The full model's
[published architecture](https://huggingface.co/unsloth/Qwen3.8-Flash-Next-GGUF)
is125B plus51B n-gram embeddings and a4B MTP component. This resolves the
small-model assumption; it does not qualify the failed file/runtime combination.
Do not retry it as an independent pool worker or add the publisher's extra fork.
Keep the broader LM model-purpose metadata gap open; infer neither full-model
capability nor installability from an endpoint display name/size alone.

**A368-07, QA task defect and author-timeout observation.** The tester supplied
`tests/ui/media-search-escape.test.mjs` as the only permitted regression path,
but production self-build candidates admit tests under
`src/agent_rocko/self_build_tests/test_*.py`, with the owned JavaScript runner.
The Grok fallback searched the unavailable tests tree and existing permitted
test recipes before reaching its 300-second author deadline. Five completed
Grok exchanges and 25 tool receipts were retained; one assessment was saved,
but no proposal/candidate was prepared. This trial cannot isolate general
Grok coding ability from the incorrect task. The task generator now names the
allowed Python regression path and owned JavaScript runner. Correct future
trial setup before dispatch; preserve assessment `media-search-escape-clear-query`
and never replay uncertain work. Both blocked workflows delivered
their results. The observer's global idle condition also incorrectly expected a
resident model to have an active inference; the observers now check terminal
delivery independently of that count. Native final inspection confirmed both deliveries and released
the owned model; all four resource/cleanup counts were zero.

**A368-08, accepted in371.** Clearing a
GPU memory input invalidated the reservation and disabled the structured GPU
controls, while the editable raw field remained collapsed. Expose that existing
field with an inline correction message and preserve the invalid value; do not
silently reuse old memory amounts. The regression checks blocked stale review,
visible recovery and a corrected reservation, without loading a model. All38 UI
checks pass. The failed369/370 qualifications retain two test-fixture assertion
mistakes (unsupported getAttribute and numeric value coercion); neither was
installed. Source371 has the same product fix with corrected assertions.
Native blank-entry/error/correction checks pass with screenshots, no model
effects and all resource/cleanup counts0. The first startup acceptance recorded
Ready at95.327s but overlapped one active process reservation; the later native
check confirmed it had cleared. Preserve both receipts, and do not infer that
the unestablished startup overlap cause was fixed by this UI change.

**A368-01, accepted in368: GPU placement usability and two-GPU baseline.** Source367 required raw stable GPU
IDs and comma-separated tensor weights. TQ's UI offers device selection and
documents the single-GPU custom-cache restriction (ui.html, GPU Device and
MULTI_GPU_INCOMPATIBLE_CACHE). The added observed-device controls with explicit per-GPU
memory reservations and relative split helpers now preserve exact device order,
review invalidation and the existing cache guards.38 focused UI checks pass;
native1600/1000-width controls have no form overflow. Vanilla loaded the cached
Qwen27B Q4_K_M across RTX3090/3060 with F16 K/V, layer weights16384:7168,
32,768 shared tokens and2 slots, reporting16,384 actual tokens per slot.
Load223.835s; two independent arithmetic requests returned513 and731 in5.057s
together, with3.068s of overlapping backend execution. Observed VRAM including
desktop use:12,888MiB on3090 and9,090MiB on3060. This proves service concurrency,
not coding quality or sustained maximum throughput. Memory mapping/locking and other raw
donor flags are not claimed as fully ported; no additional forks are in scope.

**A368-02, open: AR-to-LM Studio connection.** Native inventory, options and
status reads timed out at30 seconds while Windows loopback API inventory
responded and listed qwen3.8-flash-next (Q8_0,5,041,433,120 bytes), unloaded.
The Windows application is available; AR's owned bridge/SDK path needs diagnosis.
These initial reads issued no load, unload or inference; the later Flash load is A368-05.
After normal restart, sequential native options/status/inventory reads passed
in0.707/1.293/8.301s. Cause of the earlier timeouts is unproven; do not call it fixed.

**A368-03, open: LM Studio per-instance concurrency.** The lifecycle options,
route publication and request admission currently expose one inference slot
per LM Studio instance. This is an AR capacity limit; it is not proof that the
installed LM Studio runtime/model cannot process more. Inspect the supported
SDK/runtime configuration and actual request behavior before publishing 2-4
slots. Keep this separate from llama.cpp's explicit parallel-slot setting.
The installed SDK1.5.0 schema explicitly reports numParallelSessions,
useUnifiedKvCache and physicalBatchSize unsupported; do not invent SDK parameters.

**A368-04, discovery fixed373; local author fit remains under A355-03.** Qwen27B
at16K completed8 model turns and12 read-only tool calls, then stopped with
MediatedModelToolTurnLimit before assessment/proposal/candidate creation. All
returned prompts stayed below8,470 tokens and no context overflow occurred.
Queries `read file`, `file`, then `repository` consumed discovery turns: catalog
search then used a literal phrase and gave name/category matches exclusive priority
over description matches. `file` therefore returned file_hash but omitted
read_range. Source373 fixes keyword discovery while preserving exact-ID priority
and old policy behavior. Author-stage budget/role fit remains; do not blindly raise all
limits. The completed round's55 events/28 artifacts were verified once.
Grok delivered the blocked result. The separate Grok-author trial also blocked;
A368-07 records its timeout and the tester's incompatible test-path instruction.
Neither trial reached dependent validation/review or produced a candidate.

**A368-05, open: LM Studio Flash model/runtime incompatibility.** The actual
qwen3.8-flash-next Q8_0 load returned a terminal LMStudioServerError after9.735s:
`check_tensor_dims: tensor 'output_hc_norm.weight' not found`. This does not prove
corrupt weights or identify which upstream version is responsible. Do not
repeat the same load or automatically download another copy. The Windows API
reported no loaded models. Native UI recovery verified this exact instance
absent and released its reservation, retaining the original failure.

**A368-06, fixed373 for confirmed SDK rejection cleanup.** The failed Flash load was
treated as uncertain and retained resources until explicit local operator
recovery. Source373 now handles a structured terminal SDK rejection followed by
confirmed exact-instance absence, retaining the original failure. Timeout, EOF,
failed confirmation and post-load inspection failure remain uncertain.65 focused
checks cover the adapter/lifecycle and discovery changes; no error substring
authorizes cleanup. This does not assert that every interrupted remote load is recoverable.

**A367-01, partly accepted: mixed-pool app building and GPU placement.**
User steering after source367 limits llama runtime work to Buun and vanilla;
additional forks, including Rotor/Prism, are deferred. Use AR on bounded
non-harness app work with local Qwen and Grok CLI, adding an installed LM Studio
Qwen when memory permits. Grok is preferred in capable roles; Codex CLI is
recovery after repeated Grok failure. Codex directly repairs harness defects.
The earlier single-slot smokes alone did not establish this workload. Trial375 now
accepts Codex author, LM Qwen16K validation and Grok review/completion for one
native app change, with clean resource release. Keep its limited scope explicit.

Acceptance: native UI selection and clear feedback for (a) one model split
across both GPUs and (b) separate models on individual GPUs; 2 concurrent slots
and then 4 where useful per-request context and memory allow; truthful runtime
capacity/context readback, tool/skill budgets, combined VRAM accounting, useful
concurrent work, completion/review/fallback handoff and clean cancellation/release.
Inspect the actual LM Studio model inventory before choosing the user-reported
small Qwen Flash. Test Qwen worker/validator work before promoting it to reviewer
or sub-orchestrator. Preserve successful work during fallback; no uncertain
mutation replay or repeated full provider sweep.

Source inspection: launch contracts and the UI already expose GPU reservations,
tensor split and concurrent capacity; multi-GPU compilation uses layer split.
The qualified TurboQuant/TCQ/VBR path currently requires one GPU. Source368
accepted ordinary two-GPU loading, two overlapping requests and the new placement
controls. Separate concurrent local model instances, four-slot usefulness and
coding with a simultaneous Buun/vanilla+LM Studio pool remain unaccepted.

Evidence for368/371 in `artifacts/qa/harness-readiness-20260907`:
`native368-dual-review.json`, `native368-dual-load.json`,
`native368-dual-concurrent-accepted.json`, `native368-dual-engine.json`,
`operation-audit-native-media368-author.json`,
`operation-audit-native-media368b-author.json`, `author368-analysis.json`,
`author368b-analysis.json`, `lm368-followup.json`, `lm368-load-response.json`,
`lm368-failure-cleanup.json`, `native368-final-cleanup.json`,
`linux-preflight371.json`, `native371-acceptance.json` (initial resource overlap),
`native371-followup-acceptance.json`, and `native371-reservation-recovery.json`.
Original failed responses and issued identities remain alongside accepted evidence.
Do not assume more sequences increase throughput or relax the cache guard
without runtime support. Keep the application portable.

**A366-01, closed in367: cold load review deadline.** After source366 restart, the no-effect
load review completed successfully in18.964s while the UI's ordinary10s read
deadline had already reported timeout. No model load was issued. Source367 gives
only explicit load review a120s limit and visible runtime/model-verification
feedback; ordinary status reads remain10s. Evidence:
`native366-plan-observation.json`. This is runtime-file verification latency,
distinct from the later17.8GB model-weight load.
The corrected native review completed in19.3s with visible verification feedback;
see `native367-turbo-plan-response.json` and `native367-turbo-verifying.png`.

**A364-03, closed in366: shared-capability listener generations/checkpoints.**
The new fixed Turbo4 instance exposed per-worker generation allocation against
H1's service/instance/capability counter. The regression also exposed checkpoint
decode rejecting distinct generations of one capability.366 allocates above both
the worker and H1 floors and checks duplicate reservation identity including its
generation. Existing port collision, stale-generation and duplicate generation
guards remain. Typed conflicts reach the API after verified compensation.
58 lifecycle/checkpoint/fleet tests pass, including concurrent capability peers,
released-port reuse, durable replay and restart. Native fixed Turbo4 works after
installation. Failed365 and original364 failed request remain in QA evidence;
no lifecycle record was repaired by hand and no failed request was replayed.

**A364-02, observed startup update-authority failure:** source364 reached native
Ready in89.149s. Both automatic CLI update checks reported authority-read failure
and retained installed Codex0.154.0/Grok1.0.30. No cause is asserted without the
underlying transport evidence. The first idle assertion observed one transient
lease/process; a read-only follow-up confirmed all four counts0 without stop or
restart. Preserve `native364-acceptance.json` and
`native364-followup-acceptance.json`; do not replay installations or provider
calls to work around an observation timing issue. Diagnose the update-authority
failure after the bounded Buun smoke; cached native installation is independent.
One later read of each public authority through the same bounded fetcher passed
(Codex1.094s, Grok0.423s,3s limit). This confirms current reachability, not the
cause of the startup failure; no update or install was retried.

**A364-01, closed in364/367: bundled TQ Buun runtime/control baseline.**
The actual b10888/2331c78d6 donor dependency closure is relocated with standard
Ubuntu patchelf, hash-bound and installed through AR's normal native transaction.
Finite streaming limits are1GiB per archive/file and2GiB per component tree.
Separate K/V choices, explicit VBR memory/floor/reclaim/prefix-reset controls,
single-GPU guards and CPU/all/custom GPU offload choices are present. Existing
saved configuration identities are preserved.118 backend/37 UI checks pass.
Qwen27B native VBR and fixed Turbo4 requests each returned the correct result:
2.861s and2.767s through the UI, with actual16,384-token
slot readback. Both releases return resource/activity/process/cleanup counts0.
Screenshots and layout bounds pass at1600/1000 widths. Broader A355-02 remains
open: this does not qualify every TCQ variant, sustained VBR degradation, newer
upstream codec/entry controls or the stockv0.4.1 loading interface. Additional
forks such as Rotor/Prism are now deferred by the user.
Redundant donor-transfer/staging/APT-index copies were removed after acceptance,
reclaiming1,881,714,755 bytes. The installed runtime, bundled archive and original/
packaged hash evidence remain; the donor was not changed.

**A362-03, closed in363: installation size label:** the summary calls a bundled package's size
a Download. It now says Package size; native installed-byte and label checks pass.
The first native screenshot was taken before the existing automatic catalog
refresh completed; Installed is subsequently correct. No catalog-refresh defect
was confirmed and no new refresh mechanism is required.

**A361-02, closed in362: adopted Linux process cleanup:** an adopted
worker has no Popen owner to reap its status after a successful exact group
SIGKILL. Zombie state was therefore retained as a survivor after execution ended.
The fix retains the leader identity through group escalation, then recognizes
Z/X/x as exited. Sleeping/stopped processes and inaccessible-state caution remain.
Focused identity, containment and real adoption/release tests pass. Native model release
also returns every resource/process/cleanup count to0.

**A361-01, closed in362: native bundled-runtime installation:** the native archive
contract previously required HTTPS, preventing honest registration of AR's local
CUDA build. It also capped expanded component trees at512MiB; the qualified CUDA
runtime contains833,908,672 bytes. The direct fix adds an explicitly versioned
bundled-source lock/review/acquisition path, reuses exact cache and transaction
verification, rejects missing/corrupt packages without network fallback, and uses
a finite1GiB expanded-tree bound with streaming verification. This is part of
A355-02. Native installation, GPU load, one request and exact release are accepted.

A357-01 is closed in installed360. A355-02's unrelated-catalog blockage is
fixed. Stock CUDA and the Buun VBR/Turbo4 baseline are accepted. Detailed evidence, rejected
QA assumptions and corrected card overflow are retained in the runtime audit.

Current installed/accepted baseline: **source367 / native197 / guardian171 /
routing2.30.0 / discovery22**. LM Studio, stock CUDA, Buun VBR and fixed Turbo4
have passed native pool requests. All QA model instances are stopped/unloaded.
The current Buun results, lifecycle repairs and cold-review acceptance are above;
the [runtime audit](docs/reports/runtime/2026-09-14-LOCAL-MODEL-RUNTIME-AND-CONTEXT-AUDIT.md)
retains earlier stock/LM Studio evidence and explicit limits. Reuse it.

**Next focused work:** A367-01 mixed-pool app work and usable GPU placement,
with local Qwen, LM Studio where memory permits, Grok first and Codex CLI recovery.
A355-02 covers Buun/vanilla controls and useful upstream load-mode adaptation;
additional forks are deferred by the user. TCQ variants and sustained VBR
degradation remain untested. A355-05 training-limit metadata/runtime introspection,
A355-06 candidate search, A355-03 local author fit, A350-04/A355-04 Grok reviewer
latency and A350-02 manual patch parity remain open. A364-02 tracks intermittent
startup update-authority reachability. Codex repairs the harness directly.
No full TQ/four-distro-port or10/10 claim is added.
A337-01 automatic portable build/guardian/health/rollback/resume, semantic memory,
reference-safe storage reclamation, specialist parity, general project/browser/tool
breadth, startup variability and donor reconciliation remain in the wider backlog.
No full TQ/four-distro parity or10/10 claim is added.

Source333 closes A330-01/A331-01/A332-01 and accepts opt-in automatic
memory archival. A250-01 remains partial for semantic ranking and reference-safe
reclamation. See the accepted milestone below; the broader issue table stays open.

**Refocus accepted by the user:** 10/10 means the complete adapted TQ **harness**,
ready to build the rest of AR. Coding64/65 are necessary evidence, not sufficient
proof of that full port. [The completion gate](docs/reports/harness/2026-09-13-TQ-HARNESS-COMPLETION-GATE.md)
records retained evidence, current scope and the first direct procedure adaptations.
Full runtime backup and unrelated app work do not replace this priority.

| ID | Priority | Remaining work / closure requirement |
|---|---|---|
| A355-06 | Closed in installed544 | Reviewer roles now have bounded literal `review_search` over exact hash-verified sealed candidate files, including unchanged supporting context. At most 20 excerpted matches are returned per page with continuation; independent review and approval rules remain unchanged. Routing 2.36.0/discovery26 exposes it only to eligible current roles. Source and installed service checks pass. The five sequential16KB CSS reads in the historical Grok trace are evidence of the original cost, not a repeated model benchmark. See source544 evidence below. |
| A357-01 | Closed in installed360 | Loaded now displays owned LM Studio model name, actual context, availability and activity, linking to existing management. One native Qwen16K response took2.834s; role publication and native wide/narrow cards verified. Fixed the observed card overflow with full-width cards. No new SDK polling or second lifecycle owner. |
| A355-01 | Closed in installed356 | Direct355 correction budgets llama.cpp total context per explicit parallel slot, preserves allocation, rejects sub512-token slots and keeps vLLM per-request semantics.27 backend/35 UI checks pass. Combined356 installation verified1,181 source/35 native files; actual native controls explain16K/four slots =4K and distinguish vLLM context. See [local audit](docs/reports/runtime/2026-09-14-LOCAL-MODEL-RUNTIME-AND-CONTEXT-AUDIT.md). |
| A355-02 | P2, stock CUDA and Buun baseline accepted; scoped parity open |362 accepts stock CUDA;364/367 install the portable15-file Buun b10888 bundle and typed K/V, VBR and GPU controls. RTX3090 Qwen27B16K passed native VBR and fixed Turbo4 inference/release;366 repairs shared listener generations/checkpoints. Remaining runtime scope is Buun/vanilla: useful cache/load controls and multi-slot/multi-GPU acceptance under A367-01. Additional forks including Rotor/Prism are deferred by the user; do not expand this work to install them. |
| A355-03 | P2, author fit open; validator proven | Qwen3.8 27B at16K exhausted4096 output tokens on355's first author request with no tools/candidate. Context did not overflow. In356, Qwen successfully qualified Codex's fresh candidate: two turns, one qualification call,28.520s model time, exact ID handoff. General local author readiness remains unproven; bounded local validation works. |
| A355-04 | P2, Grok role-fit latency open | Grok xhigh delivered355's failure slowly, then timed out at300s reviewing356. After the complete summary/diffs it read six file pages and another schema; request grew to163,243 bytes. Four observed calls consumed246.601s before the fifth timed out. Preserve candidate/Qwen qualification and recover saved review only with Codex in357. No author/test replay. A350-04 remains open. |
| A355-05 | P2, effective llama slot readback accepted; broader introspection open |362 reads bounded llama.cpp props at startup/adoption, checks capacity, caches by generation and limits requests to the smaller configured/observed slot budget. Missing readback prevents publication. Native Qwen reports16,384; restart/lower-budget checks pass. Training-context metadata, tokenizer introspection and actual vLLM readback are not claimed. |
| APP350-01 | Closed in installed356 | AR's Clear page filters action and concise adjacent wording are installed. Codex authored the exact saved layout patch, Qwen16K qualified it, Grok review timed out, and independent Codex recovery approved the saved candidate. Native checks confirm one redraw/no artifact requests, useful focus and preserved page/layout/organization/selection. Tester-managed fallback and installation remain explicit. |
| A350-02 | Closed by installed manual-client patch contract | Current `ui/governance-client.js` accepts add, replace, delete and bounded literal patch, requires the before SHA, optional after SHA, at most eight exact old/new edits and at most 32 KiB combined UTF-8 edit bytes; it rejects malformed patches before transport. The host `mediated_self_build.py` enforces exact preimage, unique old-text matches and file policy. The focused governance client suite passed 11/11 on source539. The earlier manual-client parity note was stale; no new code or install is required. |
| APP350-03 | AR automatic repair qualified | The first real Media candidate's JavaScript regression reused one VM context, so a second toolbar render redeclared const toolbar and failed. Host qualification rejected it; Grok recorded rejection and AR automatically repaired it with a per-render IIFE. The second candidate passes91 candidate tests and6 host checks. Codex has not edited the app candidate. Final review timed out; see A350-04. |
| A350-04 | P2, reviewer efficiency open | Grok4.6 xhigh received complete diffs for the repaired candidate, then paged broad unrelated portions of app.js and passing logs, including a mistyped log hash, until the300s reviewer limit. Original workflow correctly blocked, delivered completion and released all resources at1174.995s. Trace shows correct host pagination, not repeated identical returned pages. A fresh Codex reviewer recovered exact candidate approval; no author/qualification replay. Efficient reviewer behavior and automatic alternate-role recovery remain unproven. Evidence: native350-analysis.json and operation-audit-native-media350.json. |
| A350-05 | Closed in installed351 | The combined build role still asked for an ID and results, while349's final approval gate required exact candidate-ID JSON. Saved-review guidance omitted that requirement. A fresh Codex reviewer saved valid independent approval, but the descriptive evidence-worker handoff caused a late ValueError after review.351 makes role/coordinator instructions explicit and validates combined handoffs before dependent review.16 focused checks pass, including the real combined H4 composition and exact approval guards. No prose guessing or relaxed approval. Original recovery remains blocked; candidate approval is a separate valid fact. |
| APP350-06 | Closed in installed356 | The installed AR candidate groups Clear page filters/Refresh into the existing action container, preserving four direct toolbar items. Native1600/1000px checks show no toolbar overflow; keyboard/selection checks pass. The original rejected candidate remains rejected; fresh356 has its own Qwen qualification and independent357 review. |
| A351-01 | Closed in installed351 | The350 harness patch changed routing policy to2.29.1 but omitted its existing explicit discovery-version mapping. Focused composed qualification caught reviewer tools becoming unavailable.351 maps both2.29.0 and2.29.1 to unchanged discovery21 and checks that the production stage catalog binds21.16 focused checks pass. No new tools or authority; source349 installed app was unaffected. |
| A352-01 | Closed in installed354 | Exact retained harness log supplies the missing traceback: a stopped progress delivery left the stream sequence behind; the next pre-tool progress event raised ValueError.354 makes stream stop terminal and chat callbacks propagate cancellation before further effects. Active sequence checks remain strict. Composed tests cover disconnect at model completion/tool start, no following tool or replay, saved cancellation and zero resources; the connected path completes. The original stop trigger is not conclusively identified; native testing reloaded the UI during this period. Existing transport policy cancels disconnected chat. No provider retry or workflow replay was added. Evidence: dispatch353-harness-diagnostics.json and linux-preflight354. |
| A352-02 | Closed in installed354; app review completed357 | review_file reads exact unchanged supporting paths from the sealed candidate with side=after and existing manifest/path/size/hash checks. Native354 proved CSS access; both356's Grok and357's Codex reviewers used that access on the fresh candidate. Codex review357 approved it and source356 installs it. Original rejection stays immutable. A355-06 separately tracks efficient bounded search in these files. |
| A352-03 | Closed in installed354 | Classify review findings before applying the repair-round limit. New workflows preserve review_blocked:harness or review_blocked:authorization at zero budget; genuinely repairable work still reports repair_budget_exhausted. Durable repeat/no-repair and normal selective-repair tests pass. Historical workflow reasons are retained, not rewritten. |
| A348-01 | Closed in349, test alignment | The legacy combined-role regression adapter still read the retired qualify.qualification_outcome.accepted field.348 host qualification succeeded, then the simulated provider raised KeyError. 349 updates the adapter to documented qualify.accepted; the combined lane passes with no product response or routing change.348's21 passing checks are retained by exact hashes;349 adds7 passing checks. |
| A347-01 | Closed in349 | A real staged-workflow reproduction accepted a reviewer verdict despite no saved H4 candidate review (linux-preflight347: expected blocked, observed accepted). 349 enforces exact qualified candidate evidence before accepting either staged or combined-lane workflow approval; preserve ordinary rejection/repair and multiple independent workflow reviewers. |
| A347-02 | Closed in349 | Candidate prepare/qualify/review/handoff and baseline used separate read/write snapshots without a common candidate transaction lease. Concurrent same-candidate actions could overwrite saved evidence or conflicting reviews. 349 reuses the existing nonblocking OS execution lease per candidate; different candidates remain concurrent. Cross-instance collision and evidence-preservation checks pass. |
| A347-03 | Closed in349 | Candidate results were committed before H1 events, and replay did not repair interrupted event publication. 349 saves a pending event with the result and recovers the original session/idempotent command before acknowledgement. Linux journal-directory fsync is included. Before-append, after-append and acknowledgement fault tests pass without duplicate review/events. |
| A345-01 | Closed in346 | Screenshot review found that strict style-src self rejected a readiness inline style.346 uses the served stylesheet; native computed white-space pre-line, folded details and1600/1000-pixel screenshots pass with the original CSP. Backend345 evidence is unchanged. |
| A344-01 | Closed in345 | Source344 qualification caught a missing served-asset route for the new readiness module.345 registers it; the real import gate,11 UI tests and native startup/controls pass. Installed342 was unaffected. Evidence: linux-preflight344/345 and native345-readiness receipts. |
| A337-01 | P1 under A246-01/HOV-09, partial | Installed345 admits declared capsule-memory formats at source readiness/handoff and records exact declaration hashes; unsupported historical reads/new writes or missing declarations block a handoff. Real formats1â€“5 and source approval/rejection checks pass. Remaining: installed guardian enforcement for exact recovery/candidate bundles, other retained-store declarations and complete install/rollback/resume acceptance. No downgrade or data discard. See [docs/reports/harness/2026-09-14-RETAINED-DATA-SOURCE-ADMISSION.md](docs/reports/harness/2026-09-14-RETAINED-DATA-SOURCE-ADMISSION.md). |
| HARNESS-PROGRAM-RECONCILIATION / A258-01 | P1, partial | Recovered352 documents/catalogues and restored15 capability outcomes (HOV-01â€“15) in HARNESS-MASTER-OVERVIEW.md. Recent repair lists omitted a usable overview of retained sub-agent control, general coding/assistant work, self-awareness/install/resume, learned skills and the Hermes/pi/Prime research. September4's 10/10 covered only a defined core/21 TQ semantics. Remaining: reconcile each outcome and the historical349-entry ledger with current code/qualified evidence, giving actual gaps, unverified behavior and accepted equivalents distinct dispositions. The349-record overlay in appendices/TQ-HARNESS-RECORD-COVERAGE.md now links every record;255 remain historically assessed and the runtime ledger is unchanged. This is program traceability under A246-01, not a new runtime feature or a mandate to repeat passed trials. |
| TQ-HARNESS-PORT / A246-01 | P1, open | The concise issue index omitted still-unreconciled TQ harness breadth. Restore explicit coverage for profiles/procedures, memory/knowledge/shared-state semantics, workspace lifecycle, browser/web/tool extensibility and final installed coding/promotion. Reconcile actual outcomes against current source and evidence; do not count stale donor-file presence or a coding fixture as complete porting. See the completion gate. |
| TQ-CODING-PROCEDURES / A246-02 | P1, partial | Core procedures remain adapted from249. Installed261 adds explicit API-contract/completion review phases and detailed safety-review guidance, preserved through selective repair with unchanged authority.39 affected backend checks and7 UI checks pass; native choices and Rocko rebind accepted. Installed305 adds an explicit code locator, persistence review and UI/accessibility review using existing read/independent-review roles. Remaining: other specialist profiles and exact donor review/checklist output equivalence. Instruction delivery is not proof every model follows the procedure. See the specialist report. |
| RETAINED-CHILD-DISPATCH / A261-02 | P1, partial | Installed273 retains delayed workflows/shared handles and adds exact lifecycle retries and waiting-agent selection. One composed H1/H2 fixture proves a parent reusing its waiting team, delayed restart, original task-root budget and one return per workflow with no duplicate work/resources. Native pause/wake/retry/selection passed. Source303 adds one explicitly named inbox start with native controls and durable signal capture. Installed319 adds finite2â€“8-run sequential series under one task budget/deadline, exact restart/interruption recovery, per-run independent review, one nested return and native repeat controls. Installed329 adds finite1â€“8-message consumption from an authorized sender, durable capture/ack recovery and per-message review using the original task root. Native filters and receipt/result status accepted. Remaining scheduling reconciliation: legacy goal reminders need an explicitly authorized workflow to execute; finite consumer limits are intentional. Paused/passivated owners are not automatically woken. Broader retained-state lifetime remains A237-04. See the retained-work report. |
| TQ-MEMORY-PORT / A250-01 | P1, partial | Installed295 accepts opt-in main/sub-chat and worker/reviewer recall, explicit named-block inheritance, local overrides and exact source provenance. Scoped permissions, bounded capture and immutable accepted-attempt replay retain existing authorities; nested parents resume with their original memory after source edits. New plans reserve the context overhead; old plans keep no-recall behavior. Native control/startup checks pass;290 model inheritance and prior write-approval evidence are reused. Installed308 adds explicit expired/invalidated/low-confidence review and exact archival. Installed322 adds accepted-input usage reporting, visible capacity and exact policy preview/atomic batch archival. Installed333 adds opt-in automatic archival on the existing clock, immutable pass history and quota-reserved stop actions. Remaining: semantic ranking and reference-safe reclamation; archival retains history and consumes revision space. Wider profile catalogues remain under A246-02. No implicit grants or system-instruction authority. See the memory report. |
| A237-04 | P1/P2, partially addressed | Limits, warnings, pre-commit graph guards and verified paged archive search are implemented. Still needed: retained-capsule reclamation/segmentation with canonical searchable-history continuity and a global shared-stream lifecycle. Archived capsules still count toward 2,048; full verification remains bounded at 1M stream events. |
| A237-05 | P2, partially addressed | Immutable harness blobs now have a 2 GiB / 100,000-file reservation budget and visible pressure. Still needed: complete cross-authority reference ownership, reference-safe reclamation and aggregate accounting across candidate/product-artifact/creative stores. No published evidence is automatically deleted. |
| COLD-STATE-AUDIT-DEADLINE-223 | P1/P2, improved, still open | Source245 reached Ready without intervention in 60.975s; initial Settings read 250.6ms and supplemental read 316.7ms. Saved trace: 17.451s model-harness phase; listener at 27.202s of measured service startup. This is after installation/backup activity, not a controlled cold comparison. Further startup I/O reduction remains. Later operational launches reached Ready43.346s (265),210.817s (267) and61.210s (269) from launch, all clean; these are not controlled comparisons. Startup variability remains unresolved. Do not repeat broad cold smokes or weaken integrity. |
| RETAINED-RUNTIME-BACKUP / A245-01 | Separate completion work, capture blocked | Portable Backup/Verify/StageRestore tooling has five passing small fixtures. Real VHD export failed with Windows sharing violation; TAR export exceeded 600s at 4.75GB. No completed runtime backup or operational restore exists. Owned export clients exited; the incomplete copy was removed only after an exclusive-lock check, with logs retained. No unrelated distro shutdown or unregister. |
| HISTORICAL-INTERPRETER-CRASH | Monitor | Earlier Python 3.14.7 PGO/LTO SIGSEGV remains unreproduced. Current fault log is empty; bounded capture remains. No speculative runtime workaround. |

Native Windows host self-building is explicitly outside the currently supported
Python/UI coding lane. Legacy/unowned external Windows child-process recovery stays
unsupported; do not guess ownership. Model capability and tight-context reliability
remain role-dependent. Existing provider/recovery and coding64/65 evidence is reused;
no provider or universal small-model reliability claim was added in237.

## Retained-data source admission accepted in source345

Current installed/accepted baseline: **source345 / native197 / guardian171 /
routing2.29.0 / discovery21**. [Retained-data source admission](docs/reports/harness/2026-09-14-RETAINED-DATA-SOURCE-ADMISSION.md)
adds compatibility checks to source readiness and handoff. Candidate readers must
preserve historical memory formats; recovery readers must support candidate
writes. Missing declarations block handoff. The native UI explains this boundary
with inline feedback and folded evidence.25 backend and11 UI checks pass; native
legacy-candidate rejection and1600/1000-pixel screenshots are accepted. No model
calls, record changes, new grants or routing rebind. Ready Chat, empty draft,
zero resources. A344-01 (missing UI asset route) was caught and fixed before install.

A337-01 remains partial: source declarations currently cover capsule memory only.
Installed guardian enforcement and complete portable build/health/rollback/resume
still require work. Broader gaps remain semantic memory and reference-safe
reclamation, specialist parity, general project/preview/browser/tool coverage and
349-record reconciliation. Reuse338 memory/catalog evidence and342 workspace
controls. Ratings remain8/10 capability and7/10 unattended; no full-port or10/10 claim.

## Workspace candidate controls accepted in source342

Current installed/accepted baseline: **source342 / native197 / guardian171 /
routing2.29.0 / discovery21**. [Workspace candidate controls](docs/reports/harness/2026-09-14-WORKSPACE-CANDIDATE-CONTROLS.md) close
A337-03: prepare, compare, approve/reject with independent exact-hash review, and
read saved reviews. Uncertain writes preserve their identity and drafts block
navigation. Ten UI and16 workspace backend checks pass; native
preparation/comparison and author-review denial passed with screenshots inspected.
One QA checkpoint/candidate remain, no review/source edits/model calls. Ready Chat, empty
draft and zero resource counts. Memory/routing are unchanged from338; reuse its
episode/recall/catalog evidence. A340-01 closes verified-content reuse and interrupted-reference recovery. No rebind or new agent/grant.

Source338 closed A336-01/A337-02: typed episode quality/lessons/origin fields,
recently saved ordering and responsive controls. Its69 backend/14 UI checks,
60 historical catalog comparisons and native retention proof remain valid.
Broader gaps remain: A337-01 rollback data-format admission, semantic memory and
reference-safe reclamation, specialists, general project/preview/browser/tool
coverage, full installed build/resume and349-record reconciliation. These remain
explicit work, not closed by UI availability. Ratings remain8/10 capability,
7/10 unattended; no full-port or10/10 claim.


## Typed episodes and recent order accepted in source338

Installed **source338 / native197 / guardian171 / routing2.29.0 / discovery21**.
Codex directly authored the harness. **A336-01 closed** for dedicated typed fields
and recent ordering; broader A250-01 remains partial.

- Episodes now store quality score (0â€“1 or unknown), learnings (4 KiB UTF-8), and
  an optional known session ID. Quality is distinct from knowledge confidence.
  No random identity is substituted for an unknown origin; supplied session IDs
  are references, not verified ownership or permission. Outcome remains explicit.
- The UI exposes these fields only for episodes, beside the existing note editor.
  Manual/API/model writes share validation, read/publish permission, lock checks,
  immutable revisions, quota admission and exact command retry handling.
- Omitting episode data on an older request preserves it while the kind remains
  episode. Supplied metadata replaces it with explicit/default values. Changing
  kind removes typed episode metadata from the new revision; old history remains.
  Archival, restore and uncertain retries retain exact prior identities.
- Search indexes learning text with the existing FTS index. Results expose a
  bounded learning excerpt and truncation flag; memory_get returns the full record.
  Enabled recall includes outcome/quality/origin/lessons in the existing bounded
  excerpt. Limits remain8 candidates,4 KiB total and1 KiB per excerpt; no model,
  embedding engine, background thread or automatic recall setting was added.
- Recently saved orders committed revisions newest first, including edits, without
  relying on the wall clock. Filters and all-word matching remain available. It
  returns one bounded page with truncation indicated; ID order still pages all
  records. This adapts donor recent listing and clearly labels AR's edit ordering.

Compatibility is explicit: new typed episodes use document format5. Current code
reads formats1â€“5 without rewriting old revision hashes. Actual336 still reads old
records but rejects format5 without modifying it. **A337-01 remains open** under
the installed build/rollback gate: qualify retained-data formats before automatic
rollback or retain a compatible recovery bundle. No downgrade compatibility claim.

Validation: **69 backend/14 UI checks** pass; **60 historical discovery1â€“20 catalog
comparisons** match336, and current capability catalogs compile. Coverage includes
permissions, locks, invalid/nonfinite/oversized fields, prior revision/retry identity,
archival/restore, limited recall and search, recent filtering and explicit paging.
Existing Team navigation, maintenance clock and mixed-provider trials are reused.

Native337 controls passed in40.534s using an existing archived QA
worker. One episode was saved then archived; its original revision is unchanged,
recall stays off and the temporary write grant was revoked. No new agent or model
call. **A337-02 closed:** screenshot review found undefined creator-grid;338 uses
the established creator-form-grid. Its14 UI checks and read-only native layout
check (5.14s) pass at1600/1000px without overflow. Screenshots inspected;
draft discarded and app returned to Ready Chat, empty draft, zero resource counts.

Installation verified1,177 source/35 native
files in29.566s. Startup acceptance took62.17s;
Ready was63.931s from launch (operational timing,
not controlled cold evidence). Main was rebound once on337;338 adds no rebind.

Evidence in `artifacts/qa/harness-readiness-20260907/`: `linux-preflight337.json`,
`linux-preflight338.json`, `discovery-delta337.json`, `compatibility-memory337.json`,
`install-preflight338.json`, `native338-acceptance.json`, `native337-memory.json`,
`native338-layout.json`, and `native338-episode-wide.png` / `native338-episode-narrow.png`.

The earlier source336 donor table below is historical. Its episode/listing gaps
are superseded here; semantic/embedding ranking and reference-safe reclamation
remain open. Block-specific description/limit shapes, verified automatic origin
capture and other donor response differences remain part of the behavioral review.

Broader review also confirmed **A337-03**: `workspace_experiment_application_services.py`
already exposes promotion_prepare, promotion_compare and independent exact-hash
promotion_review, while `ui/workspace-checkpoints.js` exposes capture/list/checkpoint
comparison only. Candidate rows have no corresponding operator actions. Connect
those existing authorities before adding general project roots and preview lifecycle;
workspace review must not imply installation or remove independent-review checks.


## Team memory controls accepted in source336

Installed **source336 / native197 / guardian171 / routing2.28.0 / discovery20**.
Codex directly authored the harness. **A333-01 closed:** Chat â†’ Team now exposes
Memory on each direct report, including workers and reviewers. It opens the
existing notes, usage, archival and policy controls for that exact child, while
the selected main/sub-orchestrator and its conversation stay unchanged.

- Search direct reports by name or ID and page12 cards at a time. The former
  truncated ownership list could hide later children; navigation now covers the
  retained, permission-filtered child list without rendering every card at once.
- One child-memory panel is created lazily. Opening it grants no permission and
  performs no memory request; Search notes/Load policy are explicit reads. Every
  read/write retains the existing target-agent authority checks.
- Unfinished note edits, policy edits, active requests and uncertain writes block
  switching the panel to another child. Inline feedback tells the operator to
  finish or discard the current change. Same-child selection preserves its state.
  Suspension/disposal cancels owned reads; resume preserves the selected child
  without automatically searching its memory. No timer or background model added.
- **A335-01 closed:** screenshots caught an unstyled narrow search input.336 uses
  the established creator-input class, shortens the heading to Direct reports and
  removes a redundant nested border. No new CSS framework or layout workaround.

Validation: **28 distinct UI checks** pass.335 covers paging/search, unrelated
agents excluded, exact worker/reviewer scopes, permission denial without writes,
draft protection, uncertain policy changes and mount lifecycle.336 reruns the15
workspace checks for the presentation change and reuses the13 memory-panel checks.
334's expanded test graph initially omitted the required child mailboxes; that
fixture was corrected without weakening graph validation. Its failed receipt stays.
Source333's38 backend checks,57 historical catalogs, rollback-reader compatibility
and live automatic-archival pass are reused: frozen manifests verify every backend,
routing and public-contract file unchanged. No repeated provider or archival trial.

Native335 behavioral acceptance took11.488s using two existing
archived QA handles. No new agent, grant or record was created. Both policies
remain byte-for-byte equivalent as decoded objects; typed drafts were discarded.
Native336 presentation took7.056s, with styled, readable search input
and no horizontal overflow at1600px/1000px. Screenshots were inspected. Main routing
already matched and was not rebound. Ready Chat, empty draft, no page errors and
four resource/cleanup counts zero; no model calls.

Installation verified1,177 source and35
native files in27.213s. Startup/self-model acceptance took
70.79s; Ready was59.233s from launch.
These are operational timings, not controlled cold-start benchmarks.

Evidence: `artifacts/qa/harness-readiness-20260907/linux-preflight335.json`,
`linux-preflight336.json`, `install-preflight335.json`, `install-preflight336.json`,
`native335-team-memory.json`, `native336-acceptance.json`, `native336-team-layout.json`,
`native336-team-layout-final.json`
and the `native336-team-search-*` / `native336-team-memory-*` screenshots.

The first336 presentation observer incorrectly imposed a40px minimum on the
existing creator-input style. Its failed receipt remains; the corrected read-only
observer validates the established font/padding/border height and retained width.
No app edit, installation or behavioral mutation was repeated for that QA correction.

This closes child-memory UI access, not the full harness. Semantic ranking,
reference-safe reclamation, donor episode metadata/knowledge ordering, remaining
specialist/workspace/browser/tool coverage, installed build/resume and the broader
donor reconciliation remain open. Ratings remain8/10 capability,7/10 unattended.

## Automatic memory archival accepted in source333

Installed **source333 / native197 / guardian171 / routing2.28.0 / discovery20**.
Codex directly authored the harness. This advances A250-01: users or authorized
agents can enable a scoped policy, and the existing app clock runs it without
a model call. The adaptation preserves immutable history instead of deleting
TQ-style expired/low-confidence records or silently decaying their confidence.

- Policies default **Off**. Native **Context â†’ Saved memory â†’ Automatic archival**
  exposes enabled state, expired/invalidated/low-confidence criteria, optional
  confidence ceiling, interval60â€“86,400 seconds and batch1â€“8 notes. The first pass
  waits one interval. The app must be running and the owner active or waiting.
- One due policy runs per existing clock tick. There is no new thread, provider,
  catch-up burst or in-memory queue. Indexed due selection avoids taking a writer
  lock when no policy is due. Eligible notes are scoped and locked notes skipped.
  Recheck read/write authority before mutation and commit; revoked grants, owner
  state changes, conflicts and capacity exhaustion stop changes and back off visibly.
- Policy state, note revisions, quota accounting and changed-pass evidence commit
  in one SQLite transaction. Concurrent ticks cannot repeat a pass. Exact command
  retries preserve their original receipt and cannot re-enable a later-disabled
  policy. No physical deletion, confidence decay or semantic-search claim.
- **A330-01 closed:** additive private tables preserve base memory schema2. An
  actual source329 reader loaded both original and archived revisions and the
  same capacity counters from a new database. This checks memory-reader rollback
  compatibility; it is not a whole-runtime downgrade or restore rehearsal.
- **A331-01 closed:** each pass that changes notes retains immutable policy-bound
  evidence, paged8 passes at a time. Idle checks overwrite only the bounded latest
  status. UI shows next due time, last result, blocked reason and archived passes.
- **A332-01 closed:** reserve one2,048-byte revision for every enabled policy's
  disable action. All note, policy and receipt writes respect the reserve inside
  existing16MiB/32,768-revision limits. Two-policy byte/revision exhaustion checks
  prove both policies can be turned off. Capacity UI explains reserved space.
  At most128 policy owners are retained; reclamation remains separate work.

Validation: **38 backend checks,13 UI checks,57 unchanged historical catalogs**
(discovery1â€“19) and all current tool schemas compiled. Checks include concurrent
clocks, restart, exact retry, stale policy revisions, corruption, revoked authority,
atomic capacity rollback, scoped/locked notes, stop reserves and the composed
fabric/service clock route. Final focused qualification took5.891s. Earlier330â€“332
candidate receipts are retained; none of those candidates was installed. Existing
provider, recall and inbox evidence was reused without another model trial.

One installation verified1,177 source files
and35 native files in29.312s. Native startup/self-model accepted in
72.762s; Ready was65.01s from launch.
These are operational timings, not controlled cold-start evidence. Native controls
took75.16s including the required60-second interval. Wide/1000px
screenshots show no horizontal overflow and preserve entered controls. The existing
clock archived only one note on a fresh QA agent; revision1 and the pass receipt
remain readable. Policy was disabled and both QA handles archived. The first
observer selected a worker, which is intentionally absent from the orchestrator
selector; it failed before note/policy creation. Its receipt is retained. The
corrected observer used a sub-orchestrator without another install or rebind.
Its first save correctly lacked publish authority and was rejected before writing;
the preserved request succeeded after an explicit QA-only publish grant. That
grant was revoked after disabling the policy. Both failed observer receipts remain.
Main was explicitly
rebound once; other retained bindings were preserved. App ends Ready on Chat,
empty draft, no page errors and four resource/cleanup counts zero. No model calls.

Evidence: `artifacts/qa/harness-readiness-20260907/linux-preflight333.json`,
`linux-preflight333.xml`, `discovery-delta333.json`, `rollback-memory333.json`,
`install-preflight333.json`, `native333-acceptance.json`, `native333-memory.json`,
`native333-memory-recovery.json`, `native333-memory-final.json`
and `native333-memory-wide.png`, `native333-memory-narrow.png`,
`native333-memory-completed.png`. Failed intermediate candidate findings remain
documented above and in their frozen receipts; no failed installation was hidden.

**Still open:** semantic/embedding ranking, reference-safe physical reclamation,
retained capsule/stream lifecycle, remaining specialist/project/browser/tool
coverage, installed build/health/rollback/original-task resume and349-record donor
reconciliation. Legacy reminders need an authorized workflow to execute. Runtime
backup remains separately blocked. Ratings stay8/10 capability,7/10 unattended;
this milestone does not certify the full harness or the other three donor ports.

## Bounded inbox workflows accepted in source329

Installed **source329 / native197 / guardian171 / routing2.27.0 / discovery19**.
Codex authored the harness directly. This advances A261-02 from one named signal
to consuming successive queued inputs from an explicitly selected sender. It uses
the existing finite workflow series, independent review and original task budget.

- `repeat.inbox` exposes `sender_capsule_id`, distinct `message_types` and
  `after_sequence`. Count is1â€“8 inputs; interval remains1â€“21,600 seconds and must
  fit the original time limit. Sequence0 includes eligible queued backlog. Control
  messages, expired inputs, other senders and already consumed inputs do not run.
- Existing sender `send_messages` and owner `read_content` permissions are
  required. Save and Run remain separate. Message content supplies input within
  the immutable assignment; it grants no tool permissions or new task authority.
- Selection is captured in verified immutable workflow evidence before graph
  delivery/acknowledgement. One mailbox execution lease serializes consumers;
  deterministic graph command receipts recover interruption after capture,
  delivery or acknowledgement. Acknowledgement means accepted input, not success.
- Each occurrence carries its exact captured input through worker/reviewer
  context, review and repair reconstruction. Deterministic child IDs and the
  original continuation root retain shared limits. A failed occurrence stops
  further dispatch. Context admission still rejects impossible requests before
  a provider call; captured input remains inspectable if that happens.
- Waiting holds no model/worker lease. The existing bounded dispatcher handles
  arrival, restart, pause and cancellation; no new scheduler or polling thread.
  A paused/passivated owner is not automatically woken. Concurrent graph changes
  retry through existing CAS; changed/consumed input or lost authority blocks
  visibly rather than silently substituting another message.
- Native **Process â†’ New workflow â†’ Repeat â†’ Process inbox messages** exposes
  sender, all8 supported types, sequence, count and interval. Status distinguishes
  waiting, received inputs and reviewed runs, with links to individual results.
  Wide/1000px controls retain selections without horizontal overflow. No toast.

Closed **A324-01**: the operation builder initially omitted inbox context when
reconstructing the canonical plan; it blocked before provider dispatch. The
corrected builder preserves schema3 input through the same integrity checks.
Closed **A328-01**: native screenshots exposed tall stacked checkbox labels and
an unstyled nested fieldset.329 aligns checkbox labels beside their controls,
groups repeat limits into responsive columns and styles/names the inbox group.
Closed **A326-01**: the new catalog initially used unsupported `uniqueItems`.
Supported bounds/descriptions now compile while the strict runtime validator
still rejects duplicates. Two QA-only errors were corrected: worker prompts
intentionally omit the reviewer-only whole-plan field, and an older UI test
assumed exactly one fieldset. Neither required loosening product validation.

Qualification: **51 distinct backend checks,45 UI/client checks,54 unchanged
historical catalogs (discovery1â€“18)** and compilation of every current capability.
The real H1/H2 worker/reviewer pipeline processed two distinct inputs, preserved
assignments and one shared root, and returned zero residual resources. Checks
cover each capture/ack interruption, competing consumers, pause/restart/cancel,
revoked grants, context rejection, strict API filters and legacy recurrence.
326's42 passing checks were reused;327 ran the remaining9.328 corrected a UI
test locator.329 changes presentation only and reruns45 UI checks. No unrelated provider/cold-start trial repeated.

Installation verified1,176 source and35 native files in30.037s.
Startup/self-model accepted in76.81s; these operational timings are
not a controlled cold-start comparison.328 native control acceptance took
47.345s;329's read-only layout follow-up took13.258s. Main was explicitly rebound once to the installed policy.
One unused QA series was saved and cancelled without dispatch, its sole sender
grant revoked, and two QA handles archived. Other retained bindings/history were
preserved.329 performed no rebind or record mutation; the saved unused328 workflow
was verified unchanged. Checkbox rows are aligned and at most40px at both widths. App ends Ready on Chat, empty draft, no page errors and four resource/
cleanup counts zero. Screenshots were inspected and viewport restored.
The first329 observer compared the complete response, including its intentionally
changing read-time timestamp. Its failed receipt is preserved; the final observer
verified unchanged durable workflow/completion/delivery records and reused the
passed layout proof. This QA correction required no app change or restart.

Evidence: `artifacts/qa/harness-readiness-20260907/checks329-summary.json`,
`linux-preflight324/325/326/327/328/329`, `discovery-delta327.json`,
`install-preflight329.json`, `native329-acceptance.json`, `native328-series.json`, `native329-layout.json`, `native329-final.json`,
`native329-inbox-wide.png` and `native329-inbox-narrow.png`.

**Limits and open work:** this is a finite authorized consumer, not a perpetual
inbox daemon or automatic wake of paused agents. Legacy goal schedules remain
assignment notifications unless an explicitly run inbox workflow consumes them.
Automatic background memory cleanup, semantic ranking, reference-safe reclamation,
retained capsule/stream lifecycle, remaining specialist/project/browser/tool
breadth, current installed build/health/rollback/original-task resume and349-record
behavioral reconciliation remain open. Runtime backup remains separately blocked.
Ratings remain8/10 capability and7/10 unattended; no full-port or10/10 claim.

## Memory usage and policy cleanup accepted in source323

Installed **source323 / native197 / guardian171 / routing2.26.0 / discovery18**.
Codex authored the harness directly. This advances A250-01; semantic ranking,
automatic background policy execution and reference-safe physical reclamation
remain open. No provider call, model load, AR self-authoring, new scheduler,
counter database or database schema migration was added.

- **Accepted-input usage:** `memory_usage` derives exact captures from verified H1
  `chat.user.message` and `recursive.model.accepted` records for one readable
  agent. It counts all captured revisions of one local note, once per accepted
  chat turn or worker/reviewer attempt. Tentative recall, searches and replaying
  the same acceptance do not increment counters. Capture is not proof of
  inference success, model attention or usefulness. Inherited source details
  are not disclosed through this report after source permissions change.
- **Bounded reads:** each explicit page visits at most8 scoped streams containing accepted inputs and64
  accepted inputs. Continue `next_cursor` for retained-history coverage; refresh
  from the beginning to include new inputs in earlier streams. Reports are
  read-only and add no work to inference. Concurrent appends cannot make a
  continuation recount events already returned. A matching session/stream index
  removes the measured full-directory temporary sort; sparse events retain
  existing hash/predecessor checks. This does not solve all shared-stream limits.
- **Policy cleanup:** `memory_cleanup_preview` reviews up to32 notes per page
  under exact expiry, invalidation or confidence criteria. It excludes locked
  notes and returns exact IDs/revisions/hashes. `memory_cleanup` archives the
  inspected selection atomically under existing effect approval and read/publish
  permissions. Stale, locked, ineligible, over-quota or late-revoked batches roll
  back revisions, search index, capacity and receipts. An exact completed retry
  returns its original result even after later restoration. Receipt identity
  uses existing immutable revision rows; no separate persistence authority.
- **Native UI:** Context â†’ Saved memory exposes Check usage, explicit continuation,
  capture evidence, shared app capacity and policy preview/archival. Drafts survive
  usage reads; cleanup is disabled while a note is being edited. Search text/type/
  category do not restrict policy cleanup, and the UI states that scope explicitly.
  Preview lists exact notes before applying. Feedback is inline; no toasts.

New findings resolved before installation: **A321-01**, the new cleanup schema
used `pattern`, which the bounded mediated-tool dialect does not admit. It now
uses supported string bounds while the service retains strict digest validation;
the actual current write catalog compiles. **A321-02**, EXPLAIN showed a temporary
sort despite a bounded page size; the session/stream index now supports keyset
reads without sorting the full scoped directory. **A322-01**, native usage could
show empty pages through old operation streams. Source323 filters on indexed
accepted event types before paging, preserves cursor bounds and uses compact
button rows and corrected singular labels. The failed catalog probe and
earlier test-helper kwargs error are retained as superseded QA evidence.

Qualification: **48 distinct backend checks**,12 affected UI checks,
and **51 unchanged historical catalogs** across discovery1â€“17. Source322's
final12 backend checks cover current read/write catalog compilation, service
permissions, paging/restart/concurrent append, corruption and atomic cleanup.
Prior recall, inherited-block, revision and native/provider evidence is reused.
No unrelated model or broad startup benchmark was repeated.

Normal shutdown/install/startup verified1,175 source and35 native files.
Final323 install took28.419s; final startup accepted in71.274s.
These are operational timings, not a controlled cold-start comparison. The first
322 observation reached Ready, then encountered a UTF-16 QA launch receipt;
converting that receipt and re-observing required no application restart. Its
later ready-from-launch value includes the observer repair and is not latency
evidence. The unsuccessful observer receipt is retained.

Native322 took36.106s and archived only `qa-memory-322` after
verifying it was the sole candidate. Original revision1 remains byte-for-byte
readable. Main was explicitly rebound once; other retained agents keep their
exact bindings. Native323's read-only follow-up took16.349s,
confirmed useful accepted-input pages, continuation and draft preservation,
checked compact controls at wide/1000px widths, and verified the archived note
was unchanged. No rebind, memory mutation or model call was repeated.
The app ends Ready on Chat, with an empty draft, no page errors and four zero
resource/cleanup counts. Screenshots were inspected and viewport restored.

Evidence: `artifacts/qa/harness-readiness-20260907/` â€” `checks323-summary.json`,
`linux-preflight320/321/322/323`, `discovery-delta322.json`,
`usage-query-plan321.json`, `install-preflight323.json`,
`native323-acceptance.json`, `native322-memory.json` and
`native322-memory-*.png`, `native323-layout.json` and `native323-memory-*.png`.

**Limits:** policy archival retains every revision and consumes storage; it is
not physical pruning or automatic confidence decay. Background policy scheduling
and semantic/embedding ranking are not implemented by this change. Usage covers
retained accepted inputs of the selected agent, not global cross-agent success
or a guarantee that an earlier prompt remained in every later model context.
Generic inbox consumption, remaining profile/tool/project/browser breadth,
installed build/health/rollback/original-task resume, retained-state lifecycle,
the349-record behavioral reconciliation and runtime backup remain open.
Ratings remain8/10 capability and7/10 unattended; no full-port or10/10 claim.

## Finite recurring workflows accepted in source319

Installed source319 / native197 / guardian171 / routing2.25.0 / discovery17.
A261-02 now includes finite recurring execution; generic inbox consumption remains
open. Codex wrote these harness changes directly. No AR harness self-authoring,
hosted model spending or local model load was used for this slice.

`create_workflow` accepts optional `repeat` with `count` (2â€“8) and
`interval_seconds` (1â€“21,600). The native Process editor exposes these under
**New workflow â†’ Repeat**;1 run retains the original single-run request.
The series creates fresh occurrence workflows sequentially, waits for independent
review and verified ownership release, and shares the original task root, budgets
and deadline. The series itself also consumes one workflow reservation. It holds
no model/coordinator resource lease between occurrences and adds no timer thread
or scheduling database. Existing durable dispatch handles restart and capacity.

The delay starts at the previous saved completion. It is an earliest start,
observed through the existing bounded scan (normally five seconds), not a precise
real-time timer or catch-up burst. The total series deadline starts at creation;
delays alone must fit within it. Capacity, work duration, remaining root budget
and the original ancestor deadline can still block completion. There is no fresh
budget per occurrence. Individual results are linked from the series; nested
returns preserve every occurrence's evidence and return to the parent once.

Pause/resume is controlled through the series. Cancellation during work waits for
cleanup; a failed/cancelled occurrence blocks subsequent work. Uncertain dispatch
reuses the same deterministic child and reservation. Existing start-time/inbox
signals can gate the first run without becoming new instructions or permissions.

Closed integration findings: **A314-01** immutable service input normalization;
**A315-01** parent wake after child job retirement/ownership release;
**A317-01** strict UI request contract and bounded response identities/counts;
**A318-01** series-owned pause/resume and terminal task-list summaries.
The initial UI diagnosis as an incomplete fixture was insufficient: the recorded
failure identified the real governance-client contract gap, which318 repaired.

Qualification: **38 distinct backend checks**,116 UI/client
checks and48 unchanged legacy catalog identities across discovery1â€“16. Checks use
the real H1/H2/workflow/independent-review authorities with deterministic provider
fixtures, including nested return, restart, interruption, active cancellation,
budget exhaustion and original deadline. The retained failing314â€“317 campaign
receipts are superseded only by the corresponding passing paths, not deleted.
No unrelated provider/coding trial was repeated.319's final two backend and27
panel checks passed;318's remaining89 client checks are unchanged.

Native319 checked the actual app's wide and1000px layouts, saved the exact
two-run/30-second series with two fresh bounded QA handles, and cancelled that
unused plan. No run or owner model turn was dispatched; the saved terminal receipt
says `unused_manual_workflow`. Both QA handles were then cancelled and archived.
The first native attempt correctly rejected older retained routing bindings before
saving a workflow; the retry left those agents unchanged. Main was explicitly rebound to the current routing
with conversation history preserved. Native control acceptance took
26.677s; screenshots were inspected and the viewport restored.
AR is Ready on Chat, empty draft, no page errors, four resource/cleanup counts zero.

Installation verified1,173 source and35 native files in28.721s.
Startup accepted in69.32s, Ready at57.446s.
These are operational observations, not controlled cold benchmarks.318 had already
passed install/startup before the final control review found A318-01;319 applied
that correction with one further normal shutdown/install/start. Automatic CLI
startup updates and portable paths remain intact.

Evidence lives in `artifacts/qa/harness-readiness-20260907`: `checks319-summary.json`,
`linux-preflight313` through319, `discovery-delta318.json`, `install-preflight319.json`,
`native319-acceptance.json`, `native319b-series.json` and `native319*-repeat-*.png`.

This closes finite recurrence, not general mailbox consumption, perpetual/cron
automation or the complete donor programme. Semantic memory ranking/usage/pruning,
remaining profiles, general project/preview/browser/tool breadth, the current
installed build/health/rollback/original-task-resume chain, reference-safe retained
storage and349-record behavioral reconciliation remain open. Ratings stay8/10
capability and7/10 unattended; no full-port or10/10 claim.

## Workspace bounds and native controls accepted in source312

Baseline at this earlier milestone: **source312 / native197 / guardian171 /
routing2.24.0 / discovery16**. A310-01, A310-02 and A311-01 are closed.

Workspace checkpoint/compare discovery now streams at most1,024 directories and
8,192 entries, observes cancellation before file hashing, deduplicates overlapping
selections and enforces the512-file bound across directory and explicit selections.
Reads verify opened file identity and stop at the inspected size plus one growth
probe. Existing snapshot identities, immutable history, review authority and
artifact verification remain intact; there is no new thread, scheduler or process.

The first-party session now has the explicit workspace read/manage scopes for a
collapsed **Operations â†’ Govern â†’ AR source checkpoints** panel. It loads on demand,
saves selected installed-source paths, pages20 records and compares an exact saved
checkpoint. Duplicate clicks admit one request; interrupted/uncertain saves keep
the draft and direct the user to browse saved state before retry. Navigation aborts
observation and ignores late results.312 replaces raw comparison JSON with named
changed-path groups, hides empty comparisons and fixes singular labels.

310's11 backend checks passed in0.84s;311's4 affected session/asset checks and11 UI
checks passed;312's6 focused UI checks passed. Native311 controls passed in14.316s:
one39,206-byte checkpoint of workspace_experiments.py, no source changes, exact
installed-file hash. Native312 read-only display checks passed in12.622s,
reusing that checkpoint; wide/narrow screenshots inspected and viewport restored.
No model calls, candidate edits, paid spend or AR harness self-authoring.

Installation312 verified1,172 source and35 native files in29.406s.
Native startup/self-model accepted in72.615s, Ready at61.501s.
These are operational timings, not controlled cold comparisons. AR is Ready on
Chat, empty draft, no page errors and four zero resource/cleanup counts. Routing
is unchanged; no rebind or repeated provider/coding trial was needed.

The failed native310 checkpoint request is retained: its missing-scope rejection
preceded effects and led to311. An initial310 installer command used Windows
Python and was rejected by the Linux/isolated platform guard before any mutation;
the actual install ran once with AR-owned WSL Python. All qualified source bundles
and the successful install/startup/control receipts remain in the existing QA folder.

[All349 donor record links](appendices/TQ-HARNESS-RECORD-COVERAGE.md) now preserve
historical gaps while adding current evidence/scope pointers.18 records have
partial recent capability evidence,6 selected procedure adaptations,70 lack a
corresponding public connector surface, and255 retain historical dispositions
without new record-level equivalence acceptance. These are review buckets, not
completion percentages. The runtime disposition ledger remains historical;
the documentation overlay does not update runtime self-awareness automatically.
A258-01 therefore remains partial.

The broader gaps still include generic inbox consumption (finite recurrence is now accepted in319);
semantic memory ranking, usage/pruning; remaining profiles/procedures; general
project roots/indexing and preview lifecycle; browser/search/connectors/extensions;
the current installed build/health/rollback/original-task-resume chain; reference-
safe storage lifetime; A223 startup variability and the separate runtime backup.
Checkpoint controls cover ARâ€™s installed source, not arbitrary projects or source
restoration/promotion. Ratings remain8/10 capability and7/10 unattended. No full
TQ/four-distro/10-of-10 claim is made.

## Memory controls layout accepted in source309

Source309 accepts the native-observed A308-01 layout repair. Search options now
span the available width with a responsive grid, retain open/closed disclosure
state across requests and show Maximum confidence only when applicable. The date
field is read only while a review filter replaces it. Ten affected UI checks pass.
Native wide and 1000px viewport checks passed in13.219s: no option-field
overlap or horizontal overflow, disclosure state retained, archived QA note still
searchable and no record/model mutations. Screenshots inspected; native viewport
restored. Installation verified1,171 source/35 native files in69.900s; startup/self-
model accepted in134.046s, Ready at121.132s (operational,
not controlled cold). Routing2.24/discovery16 remains exact without another rebind.
Reuse308 backend, catalog, CRUD and archival evidence; remaining broader gaps and
ratings are unchanged. AR is Ready on Chat with empty draft and four zero resource
counts. Evidence: linux-preflight309, install-preflight309, native309-acceptance,
native309-layout and native309-memory-wide/narrow.png in the existing QA directory.

## Memory review and archival accepted in source308

Baseline at this earlier milestone: **source308 / native197 / guardian171 /
routing2.24.0 / discovery16**. Memory review can find expired, invalidated or
low-confidence records through the same scoped manual and model-facing API.
An explicit archive action names one inspected revision. The existing save
transaction keeps locks, permission rechecks, quota admission and exact retry
identity; retrying after a later restore returns the original receipt and cannot
re-archive the restored note. History, content and old revisions remain searchable.

61 distinct affected backend checks and 10 UI checks pass. All 45 discovery1â€“15
catalog comparisons match305. Native expiry/confidence/archive controls passed in
54.269s with screenshots inspected; original revision and archived search
verified. One QA note remains archived. Main was explicitly rebound once; other
agents retain their bindings. No model calls or AR harness self-authoring.

Installation verified 1,171 source and 35 native files in63.742s. Native startup/
self-model accepted in129.297s, Ready at113.153s from its
observer. These are operational timings, not a controlled cold comparison. AR is
Ready on Chat, empty draft, no page errors and four zero resource/cleanup counts.

This completes explicit review-and-archive controls, not automatic confidence
decay, usage accounting, semantic ranking or physical reclamation. Those remain
open. Finite recurrence is now accepted in319; remaining donor/profile/workspace/browser/tool
coverage, current installed self-build/resume acceptance and retained-storage
lifetime also remain open. Ratings remain8/10 capability,7/10 unattended.

Qualification failures were caught before installation:306's API test expected
KeyError instead of the existing MediatedToolError for an absent legacy tool;
307's QA generator used an empty output directory and omitted unrelated schemas
from the manifest.308 regenerates against the complete schema set. Earlier passing
checks are reused. Neither failure required a product timeout/authority change.

A223 follow-up reads saved305 diagnostics only: slow duplicate lookup reaches
1.095s and durable commit1.794s; concurrent appends also wait on the authority lock.
Read-only EXPLAIN of the installed main store confirms MULTI-INDEX OR with the two
expected unique indexes, not a table scan. Connections themselves are generally
under2ms. No speculative rewrite, weakened durability, extra restart, provider
trial or OS change was made. Full startup latency remains unresolved.
Evidence: startup305-append-stages.json and telemetry308-query-plans.json.

## Selected procedures accepted in source305

Startup follow-up under A223: reading the saved log, without another launch,
locates the start of measured service construction about 113.56 seconds after
the launcher timestamp. Construction then takes 61.58 seconds through listener
readiness; its model-harness stage takes 9.35 seconds and orchestrator-fabric stage
34.35 seconds. Later audit events spend up to 3.91 seconds in observability while
the operation-log append takes less than 1 ms. These observations narrow where to
investigate; they do not identify the cause of the pre-service delay or establish
a controlled regression. Preserve automatic CLI updates and integrity checks.
Evidence: artifacts/qa/harness-readiness-20260907/startup305-saved-trace.json.

Current accepted follow-up: **source305 / native197 / guardian171 / routing2.23.0**.
Three explicit procedures now use existing roles: Find code, State and recovery
review, and UI and accessibility review. Instructions load only for the selected
phase. The locator retains the same read catalog; reviewer authority, candidate
author/validation boundaries and verdict contracts are unchanged. These are
procedure adaptations; full donor-profile behavior still needs separate acceptance.

Both new review specialties pass real controller rejection/repair/approval checks.
The remaining31 backend and45 UI checks pass;42 discovery1â€“14 catalog identities
match303. A304-01 is closed: one immutable compatibility table now owns discovery
admission and schema-tool versions across both composition layers. No new model,
provider call, scheduler, timeout/permission increase or AR harness self-authoring.

Native305 startup/self-model passed in206.99s, Ready at185.651s
from the acceptance observer (operational, not controlled cold). Native choices and
one explicit idle Rocko rebind passed in49.739s. Screenshots inspected; no
workflow/new agent created, no page errors, empty Chat draft and four resource/
cleanup counts zero. Source303 inbox starts,295 memory and earlier provider/coding
evidence remain valid. Finite recurrence is now accepted in319. Memory ranking/usage/pruning,
remaining profiles, workspace/browser/tools, installed build/resume, retained
storage and349-ledger reconciliation gaps remain open. Ratings are unchanged.

## Inbox starts and integration checks accepted in source303

Baseline at this earlier milestone: **source303 / native197 / guardian171 / routing2.22.0**.
Prepared workflows may now wait for one exact sender/message in their owner's inbox.
This explicit start condition holds no model/worker while waiting, keeps saved tasks
and limits unchanged, records the signal once, survives restart and preserves
pause/resume/cancel. Message bodies confer no new instruction or authority.
Wrong-sender, inactive and expired signals block visibly. Time and inbox conditions
can be combined through the API; the UI offers Now, Later or On inbox message.
Generic inbox consumption remains open. Finite recurring execution was subsequently accepted in319.

Native303 startup/self-model passed in71.167s, Ready at58.98s
from the acceptance observer (operational, not controlled cold). Native controls
passed in25.307s: exact condition, pause/resume/cancel, no rounds/model calls,
two reused QA handles archived, empty Chat draft and four resource/cleanup counts
zero. Screenshots inspected. Main was explicitly rebound on300;303 retains the
same exact2.22/discovery14 routing. No further rebind or provider trial was needed.

- **A297-01 closed:** accept immutable Mapping requests with exact field/ID checks.
- **A299-01 closed:** remove unsupported tool-schema `pattern`; compile every declared
  capability using current discovery, plus the actual management tool/arguments.
- **A300-01 closed:** GovernanceClient now carries the exact trigger. All workflow-panel
  tests use the real request client, preventing the earlier stub from hiding drift.
- **A303-01 closed:** one small validator aligns form/request/response message IDs,
  including `/`, and rejects trailing controls, malformed or oversized values.

Source298 passed56 affected backend checks;297's first3 lifecycle/retry/sender checks
and299's receipt/restart check remain valid.300 passed6 schema checks including
all current capability projections.303 passed124 UI/client checks. Counts overlap;
they are not a unique coverage total.39 discovery1â€“13 catalog identities match295.
Failures296/297/298/299/300/301 are retained with reasons in the retained-work report.
No live provider spend, local model load or AR harness self-authoring occurred.
The broader harness rows above remain open; ratings are unchanged.

## Worker/reviewer memory accepted in source295

- **A250-01 composition milestone:** eligible new worker/reviewer attempts capture
  their own enabled notes and explicit permitted block sources. Exact accepted
  retries never refresh memory. New plans reserve bounded input overhead; old
  plans retain their original behavior. No new scheduler, model or memory store.
- **A293-01 closed:** nested request verification initially included memory but
  the resumed message omitted it. The existing continuation now carries the
  immutable snapshot. A real nested workflow proves one parent start and one
  continuation with identical memory despite a note edit. Legacy hashes stay exact.
- **Qualification:** four earlier new dispatch/replay/failure/scope checks pass;
  295 passes18 outstanding backend checks and8 UI checks in14.279s including freeze.
  One294 fixture hit its20s wait while its child made progress and delivered22.754s
  after the first event, without a product error. One focused retry passed with
  the same bound. Failed receipts remain; no timeout or quota was increased.

Installation verified1,171 source/35 native files in35.134s, manifest
a4fa73956704f96a22dbf12522f7288ea1060fc47a3266e3892199fd3a89d97f.
Native startup/self-model passed66.185s, Ready55.700s (operational, not controlled
cold). Changed controls passed17.303s; screenshot inspected, no model calls or
mutations. AR is Ready on Chat, empty draft, no page errors and four resource/
cleanup counts zero. Routing2.21/discovery13 remains current without another
rebind. Reuse290 native model and existing provider/coding evidence. The
[memory report](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md#workerreviewer-composition-source295)
records compatibility and remaining scope. This does not close all memory or
harness outcomes, or prove a full installed promotion/resume chain.

## Block inheritance accepted in source292

- **A288-01 closed:** the real mediated registry rejected the new descriptor's
  minLength=0. Omitting that unsupported lower bound permits inherited blank local
  text while preserving the server's ordinary-note validation. Discovery13 passes;
  36 older v1?12 catalog identities remain unchanged. Routing2.21 is explicit.
- **A290-01 closed:** the native override editor now uses three rows; linked blocks
  have accurate concise recall help and closed disclosures show unavailable counts.
  Eight focused UI checks pass. Native292b confirms the80.14px field and help.
- **Inheritance acceptance:** one native main-model request answered HARBOR-29
  from source revision2 without tools. Local overrides, both source-permission
  boundaries, revocation, integrity and exact restart/replay have deterministic
  evidence. Both QA blocks are archived. This is main/sub-chat composition;
  automatic recursive-worker memory and the full profile catalogue remain open.

Source292 installed1,171 source/35 native files in34.326s; manifest
5e5454b443ebdad552ca2c10e01c06e5778764350ca5bfcce17f7cc26ece380b.
Native startup/self-model passed73.915s, Ready62.147s (operational, not controlled
cold). Native290 inheritance passed72.274s with30.110s model observation; its
unchanged backend/model evidence is reused. The first292 layout observer expected
one matching-word search hit instead of two; exact-heading selection on the same
open app passed7.702s. The failed receipt is preserved. No new model or mutation.
Screenshot inspected; Ready on Chat, empty draft, no page errors and four active/
cleanup counts zero. Evidence and format/rollback boundaries are in the
[memory report](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md#explicit-block-inheritance-source290-ui-follow-up292).

## Automatic recall accepted in source286

- **AUTO-RECALL-ACCEPTANCE:** native controls default to Off and save explicit
  opt-in as schema3. One native main-chat submission answered JUNIPER-84 from the
  saved QA note, with no tools, delegation or harness self-authoring. Chat exposes
  the exact recalled revision and excerpt. The QA note is archived as revision2.
- **A282-01:** corrected the master's inherited catalog check, which initially
  excluded automatic recall. The actual fabric regression passed283.
- **A284-01:** corrected the packaged orchestration test's stale approval-required
  tool count (three instead of four including memory_save), and asserted the new
  write tool's approval boundary explicitly. The repaired packaged check passed285.
  The earlier staged candidate remains rejected; this is not a new full promotion,
  health/rollback and original-task-resume acceptance.
- **Tester interruptions:**286's first observer stopped during Manage loading;
  286b assumed the Chat composer was mounted while Manage was open. Both stopped
  before mutation/model submission.286c used the actual current tab and waited for
  the routing projection; it completed one submission without replay. Failed
  receipts remain. No product timeout or routing bypass was added.

Installation verified1,171 source and35 native files in85.019s. Manifest:
4c7182187890ea4786177b82d5a50b6d3e1b3f0e023bb2fd1fd14690f5ca12a0.
Native acceptance passed198.667s; Ready177.740s is an operational launch observation,
not a controlled cold benchmark. Startup variability remains open. Main was
explicitly rebound to routing2.20/discovery12 with history preserved. Native recall
acceptance passed104.004s, including60.195s model observation; no page errors,
empty Chat draft and all four active/cleanup counts zero. Screenshots inspected.
Evidence: native286-acceptance.json and native286c-recall.json under
artifacts/qa/harness-readiness-20260907. The memory report records cumulative
qualification and compatibility limits. Other retained sessions were not migrated.
The separate deterministic sub-chat check passed46.124s against unchanged286:
own-note delivery, exclusion of the parent's private note, selected-route use,
exact replay after note edits without another adapter call, and zero broker counts.
Its fixture initially reused a save command ID across two different notes; the
store correctly rejected it. The repaired fixture passed without product changes
or provider spend. See recall-subchat286b.json and the retained failed receipt.

## Memory follow-up accepted through source280

- **A279-01:** spaced the Invalidated/Locked controls using the existing action
  row and corrected confidence copy. Six UI checks passed; source280 installed
  and native startup/self-model passed74.205s. Native visual check confirms the
  gap/text, no page errors, no mutations/model calls and four zero resource counts.
  The first geometry assertion rejected7.999985px against an exact8px threshold;
  the same open editor passed with0.01px numeric tolerance. No product change or
  repeated CRUD/model trial was needed. Screenshot inspected; returned to Chat.

- **A277-01:** repaired nullable model-tool types and missing nested required fields.
  Public JSON Schema retains nullability; mediated descriptors use optional scalar
  fields. Actual strict registry construction and API contracts pass14 focused
  checks on279. Native self-model and model save/read succeeded after installation.
- **A276-01:** corrected the QA contract-generator output directory; the actual
  contract package passes277/279. Six accidentally generated root files were
  preserved with hashes under misdirected-contracts274, not deleted or installed.
- **A269-01:** Reminders now says "Inbox reminders only". Native279 verified it
  fits; legacy mailbox reminders remain distinct from delayed workflow execution.
- **QA acceptance correction:**278 listed a nonexistent test file and collected
  no tests.279 ran the same frozen repair against the actual tests. The first live
  model-write observer also expected a pending-approval event not exposed by the
  saved-activity projection. It stopped without changing the pending turn. The
  exact native dialog was inspected/approved, and that same turn completed. No
  second prompt was issued. These are retained tester failures, not hidden passes.

See [the memory report](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md) for all evidence and limits.
Source280 manifest805ec67a0f3a34e0f1cfd9468e9efd8b454915a33e9f3b6d334f23c1fc4be120;
installation35.836s verified1171 source and35 native files. The launch's
ready_seconds60.415s is operational evidence, not a controlled cold comparison.

## Completed through source273

[Retained work, shared handles and native UI acceptance](docs/reports/harness/2026-09-13-RETAINED-WORK-SCHEDULING.md)
records the code, qualifications, limitations and retained failures. Closed:

- **A261-01:** concise routing state; exact JSON retained under collapsed details,
  with actual native current/update/expanded-hash checks.
- **A265-01:** explicitly shared creation commits the capsule and initial grants
  atomically. Caller/parent/operator scope, private creation, exact retries,
  changed-request rejection and preserved revocation are checked. Native new
  handles were readable, selectable and usable in saved workflows.
- **A265-02:** actual GovernanceClient accepts and validates optional start times;
  native scheduling persisted exact milliseconds and pause/resume/cancel passed.
- **A267-01:** confirmed creation collapses the large editor while preserving its
  draft;18px checkboxes and explicit field labels passed native inspection.
- **A270-01:** lifecycle retries reuse the saved host timestamp/revisions and exact
  H1 command. Retrying an old pause after wake preserves the newer active state;
  changed command input is rejected. Exact passivation replay after restart leaves
  newer active work alone; new passivation retains resource/checkpoint guards.
- **A272-01:** the workflow editor includes waiting descendants accepted by the
  backend, preserving role/ancestry restrictions and excluding paused/terminal work.
  Native selection of the retained waiting sub-orchestrator passed.

Source272:5 backend/15 UI checks passed in15.024s including preparation. Source273:
32 UI checks passed with unchanged backend evidence reused. Native273 control
acceptance passed in22.562s; pause/wake, exact retry, changed-command rejection,
reminder heading and waiting-agent selection verified. Its QA child was archived;
all seven handles from this slice are archived. No new workflow was saved or run
in the273 native check. AR is Ready on Rocko Chat, empty draft, no page errors,
four resource/cleanup counts zero. The installed273 bundle verifies1,171 source
files and35 native files. Startup reached Ready60.216s after launch; this is an
operational observation, not a controlled cold benchmark. No model/provider calls.

Earlier269 evidence below is retained for unchanged scope:

Source267:35 backend/16 UI checks passed. Source269:32 affected UI checks passed;
no unchanged backend rerun. Earlier scheduling and immediate repair/restart checks
are retained. These counts overlap; they are not additive feature coverage.
Native267 scheduling controls passed in21.087s;269 save/sharing controls passed
in23.389s. All six owned QA handles are archived, no model/provider calls were
made, and the final app is Ready on Chat with an empty draft and four zero
resource/cleanup counts. Source269 verified1,171 source files and35 native files.
Routing2.18 selects discovery10; main policy SHA256
72c15558d7dde1a25a348c5d34846f8b9b12517480719f81a336f0511aac6717 matches its
persisted binding. Discovery1 through9 catalogs retain their old hashes. No blanket
session migration, new scheduler or hidden model owner was introduced.

A261-02 and the broader TQ port remain partial. Full recurring execution, retained
follow-up, memory/profile/workspace/browser/tool breadth, current installed
coding/promotion/resume and retained-storage lifetime remain in the open index.

## Completed in source261

[Specialist review, discovery repair and outcome reconciliation](docs/reports/harness/2026-09-13-HARNESS-REVIEW-SPECIALISTS.md)
records this direct harness slice. **A258-02 closed for the new installed routing:**
policy2.15 silently selected discovery1. Policy2.16 explicitly selects8, restoring
current discovery/history/staged-build guidance and advertising review specialties.
Earlier1â€“7 orchestration fixture catalogs retain identical hashes. Saved2.15 bindings
retain their original identity; native Manage rebound idle Rocko once. New policy
SHA25624f25abd1659fe4fc50fd46fa033c3c590d06cca3eb582cdaed81587e7da5e60 is both
installed and persisted. Other historical sessions were not silently migrated.

39 backend checks and7 UI checks passed in28.941s including preparation. Two new
specialty workflows retained their instructions through rejection, selective repair
and approval using deterministic adapters. Real-model trials64/65 were reused.
No new model calls or spend. Measured chat/reasoning/author system sizes are unchanged;
specialty instructions are selected only for their review. Catalog remains within64KiB.

One installation31.566s verified1,171 source and35 native files. Native acceptance
passed in59.174s; Ready59.327s from launch (ordinary launch, not a cold comparison).
The actual routing-update/review-choice UI check passed in28.343s, with empty Chat,
no page errors and four zero resource/cleanup counts. Its first helper stopped
before mutation on a hidden-heading locator; corrected lookup passed. Failed
pre-install258â€“260 receipts remain; no failed bundle was installed. A261-01/02
preserve newly clarified UI/composition work. All15 outcomes now have a targeted
code/evidence disposition in the report; the full349-entry semantic audit remains
partial, not silently closed. Ratings remain8/10 and7/10.

## Research reconciliation after source257

The user requested recovery of the broad harness plan before further fragmented
implementation. [HARNESS-MASTER-OVERVIEW.md](HARNESS-MASTER-OVERVIEW.md) is the single
program map; this scorecard remains the issue authority. The corpus index covers
296 AR and56 TQ donor documents/catalogues. Core source sections were read and
reconciled;352 files were not newly audited against runtime behavior. Caches and
copied test fixtures are excluded. No app code, runtime or model state changed.

The principal outside research targets remain Hermes Agent, pi and Prime Agent.
Other projects are feature donors/framework references; TQ is the baseline donor.
The later `eleurent/rl-agents` provenance-restoration note is found, but its missing
original mentor-phase attribution is not recovered. Old progress percentages and
benchmark intentions are not evidence that AR currently beats competitors.
Historical entry points now direct readers to the program map/current scorecard.
The source257 baseline and ratings are unchanged.

## Completed in source257

[Memory adaptation and evidence](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md) records donor outcomes
and the remaining differences. Source252 passed206 service/tool/workflow checks;
source253 rechecked13 memory cases including explicit sharing and revocation;
source256 passed19 API/discovery and19 UI checks. Native257 exercised all new manual
controls, verified five durable revisions and left its QA note archived. No page
errors; all four active/cleanup resource counts zero. A separate main-agent recall
request passed using three real typed reads; complete saved activity confirms no
tool failures, delegation or writes. Observation57.490s; native turn display44.5s.
The receipt labels its model configured-default, so no named-model qualification
is claimed. AR is Ready on Chat with an empty draft. Existing ratings remain8/10
capability and7/10 unattended dependability; this feature does not close all TQ
memory semantics or the remaining harness port.

**A256-01 closed:** native256 caught the missing served-asset registration for the
new module. Source257 adds the exact route and an actual HTTP importer/module test;
native257 confirms Context loads and its controls work. The failed screenshot is
retained. Pre-install250â€“255 failures caught new-write URL/example serialization,
generated API coherence and outdated test expectations; all were corrected.
No policy, scheduler or model execution budgets were enlarged for this feature.

Installed257 verifies1,171 source files plus35 native files. Installation31.159s;
native acceptance66.696s, Ready55.298s after launch, no page errors and four zero
resource counts. These are ordinary launches, not controlled cold comparisons.

## Completed in source249

The user clarified the completion gate: complete adapted TQ harness first, then AR
builds the remaining app. TQ-HARNESS-PORT restores breadth that the concise open
index had omitted. Ratings remain8/10 capability and7/10 dependable unattended;
no complete-port claim. See [the gate and repair report](docs/reports/harness/2026-09-13-TQ-HARNESS-COMPLETION-GATE.md).

Codex adapted code-boundary/completion review, bounded repository reconnaissance
and exact-verification guidance into existing roles/skills. No scheduler, effect
authority or verdict format changed. Source248 passed33 routing/context checks
plus3 workflow integration checks; source249 passed21 UI checks. Installed source
and native identities verified. Native249 passed in85.190s, Ready75.069s after
launch, no page errors and four resource counts zero. Launch248 was47.905s; these
are operational observations, not controlled cold comparisons or a latency fix.

Rocko's idle session was explicitly rebound through the native existing control
and verified to use routing2.15.0; no historical sessions were mass-migrated.
**A249-01 closed:** the update control now states whether instructions are current
and keeps the unchanged proof fields under Technical details. Native clicks checked
collapsed/expanded fields and their values; screenshots inspected; Chat restored
with an empty draft. Existing coding64/65 were reused; no new model calls or spend.

**A246-03 closed before installation:** duplicate guidance exceeded the nearly-full
static catalogue bound; guidance now appears once in the reviewer role and the
expanded catalogue is explicitly bounded at64KiB. Model/execution budgets did not
change. The stale phase-ledger version and old test expectation were reconciled.
Failed246/247 receipts remain intact. One diagnostic ripgrep command accidentally
expanded outside its intended files due to Windows quoting; its owned tool session
was interrupted and its output is not used as evidence. Avoid that command form.

## Completed in source245

**A242-01 is closed for the verified startup path.** Local Settings/supplemental
reads use the established rotating observation-log policy; failure, action,
remote and operation-owned evidence still reaches both durable sinks. Initial
timeouts receive at most three paced, read-only recovery attempts, preserving
cancellation and revision fences. The real native launch required no intervention.

**A243-01/02/03 and A245-02 are closed:** initial-write temporary-file cleanup,
PowerShell default-path resolution, capacity-client error typing/lifecycle fixture,
monotonic retry timing, archive-search byte bounds and prefix-link rejection were
corrected before installation. Their failed and successful qualification receipts
remain intact. No published blob reclamation or successful full backup is claimed.

Source245 is installed: 1,168 source files and 35 native files verified. Final
affected checks passed (32 Python / 50 UI), with earlier unaffected checks reused;
five Windows backup validation/staging fixtures passed. Installed native acceptance
passed in 72.917s, reaching Ready 60.975s after launch. Settings/System and Chat
screenshots were inspected: storage shows 258 capsules, 2,022 stream events and
4,704 blobs reserving 25,987,546 bytes. Both CLIs are current, Chat is empty, page
errors are absent and all four resource/cleanup counts are zero. No model calls.

[Repair report](docs/reports/runtime/2026-09-13-STARTUP-AND-RETAINED-STATE-REPAIRS.md) records evidence,
backup failure, supported limits and the remaining boundaries. Ratings are retained;
this is not a full unattended-disaster-recovery or four-distro-completion claim.

## Completed in source242

**A237-06 automatic CLI updates and network ownership are implemented.** Every
startup resolves official current stable releases in bounded owned subprocesses;
newer portable runtimes are verified and activated atomically. Unchanged releases
skip downloading. Dispatch selects the active release while protecting concurrent
calls, and Settings shows live update state. No fixed catalog version controls the
automatic target. Explicit executable overrides remain explicit.

**A241-01/02 are closed:** missing managed CLIs no longer fall through to unrelated
PATH executables; isolated probe directories exist; failed-attempt downloads are
reused only after verification, and failure detail is preserved. Base-package UI
labels distinguish the catalog fallback from the updated runtime.

The live app now has Codex CLI 0.154.0 and Grok CLI 1.0.30. Source241 passed 118 Python
and 24 UI checks; source242 passed 33 affected checks. All 1,166 installed source files
and 35 native files were verified. **Unattended startup acceptance failed; native
recovery acceptance passed after one Retry Settings click.** The final app is Ready,
with empty Chat, no page errors and all resource/cleanup counts zero. Both original
failed acceptance reports remain intact. A242-01 was open at that checkpoint and
is addressed by source245 above; the old recovery remains a recovery-only result. [Update report](docs/reports/runtime/2026-09-13-AUTOMATIC-CLI-UPDATES.md)
records the implementation, evidence, limits and recovery.

## Completed in source240

**A237-02 is closed for the bounded retention envelope.** Original telemetry rows
remain intact; new records roll into searchable segments with continuous generation,
sequence and duplicate detection. Atomic event/index/collector recovery was qualified
with forced-write process exits. The aggregate database budget remains 2 GiB, with
at most eight files; capacity warnings are visible in Settings and history is never
automatically deleted. At the total bound, collection fails explicitly while history
remains queryable. This does not promise unlimited retention or full runtime backup.

101 Python and 14 UI checks passed. Native acceptance confirmed a query spanning
old/new sequences 518640â€“518642, unchanged generation and original boundary hashes,
normal capacity, no page errors and clean resource counts. See the
[rollover report](docs/reports/runtime/2026-09-13-TELEMETRY-ROLLOVER.md) for evidence and timing limits.

**Compatibility:** the active telemetry store is now format2. Back up/move the
complete closed telemetry directory. Older source237 cannot read the segmented
store and intentionally refuses it; code rollback needs a format2-compatible reader.

## Previously completed in source237

- **A237-01:** coherent installed native source, receipt and binary identity;
  all 35 native source files and 1,162 installed source files verified. Qualification
  now detects added, removed and stale native files. Generated package metadata is
  validated semantically rather than compared with stale source copies.
- **A237-03:** successful routine local status/directory reads use the rotating
  debug log. Action, remote, operation-owned, rejection and failure records retain
  both independent sinks. A failed poll-log write falls back to permanent telemetry.
  One actual native poll: four debug records, zero permanent rows, 0.337s status read.
- **A237-07:** Python metadata corrected to >=3.11 and installed metadata verified;
  the deployed qualified interpreter remains 3.14.7.
- **A237-08/09:** one qualified bundle and one install; generic helpers include
  preparation timing and verification-only recovery. Concise current references
  replace repeated current-state blocks; full previous contents remain in history.
  UTF-8 is explicit. Cold report encoding repaired. One generated-metadata verifier
  mistake was fixed without repeating installation; its evidence is preserved.

## Retained source237 acceptance

61 focused Python checks passed with no leftover test threads. Native acceptance
passed: Ready, empty Chat draft, no page errors, four resource/cleanup counts zero.
The installed Settings UI displays CLI check age and its 12-hour/30-minute policy.
Cached release discovery took 0.126s. Native launch took 51.869s after installation;
this is not a cache-controlled cold comparison or a new latency guarantee.

[Repair report and evidence](docs/reports/harness/2026-09-13-SOURCE-AND-AUDIT-PRESSURE-REPAIRS.md)
contains the detailed scope, verifier recovery and timing limits.
[Codebase audit](docs/reports/audits/2026-09-13-CODEBASE-AND-COMPLETION-AUDIT.md) preserves the findings
and original closure criteria.
[Cold-start repair](docs/reports/runtime/2026-09-13-COLD-START-LATENCY.md) preserves the measured236 baseline.
[Earlier remaining-gap checkpoints](docs/reports/history/2026-09-13-HARNESS-GAPS-HISTORY.md) retain prior
issue history and acceptance evidence. Future work must update this current index
and link the supporting report; do not append another competing CURRENT block.
**PORT19-05/15 image500 qualification, 2026-09-23.** The reviewed full immutable image500 build passed in 3,187.636 seconds, and all 2,188 shipped source files matched its frozen source manifest. The first Fresh call stopped in 1.124 seconds at the free-port preflight while image498 was still running; it imported nothing and wrote no qualification evidence. After a normal native shutdown with zero owned resources, the one recovery sequence passed Fresh, Relocated, and Mixed in 366.801, 363.975, and 549.632 seconds. Relocated evidence proves the retained runtime `gcc` and `libc6-dev` packages and actual Triton C module and CUDA driver compilation after build-only removal. The failed preflight remains recorded separately. Normal retained-state image500 activation and native Install/Chatterbox acceptance are next; do not claim weighted output yet. Evidence: `artifacts/maintenance/port19-image500/{build-result.json,candidate-source-check.json,qualification-progress.json,qualification-recovery-progress.json,native-shutdown.json}` and `docs/qualification/final500-{fresh,relocated,mixed}-20260923.json`.
**PORT19-15 Speech status control, workspace-only pending delivery, 2026-09-23.** `creative-workspaces.js` now keeps the submitted operation ID and last observed status visible in Synthesize, offers an exact read-only Check status action and an Open operation action, and sends a current-page feedback-strip message for observed completed/failed/cancelled terminal results. It does not poll, retry inference, or claim a terminal result before the status read. The focused Speech UI suite passes 14/14; two existing idle-state assertions were narrowed to distinguish the actual prompt from harmless help text. This source differs from frozen image500 only in `creative-workspaces.js`, is not installed, and still needs guarded source delivery and native acceptance after image500/Chatterbox. The broader automatic cross-tab terminal-watch expectation remains open. Evidence: `tests/ui/speech-lazy-runtime.test.mjs` and the workspace source diff against `artifacts/maintenance/port19-image500/source`.

**PORT19-05/15 image500 native acceptance, 2026-09-23.** Normal image500 activation completed once against the retained runtime, preserving 48,583,168,000 bytes of data. Native Install screenshots at 2200 and 1441 px show full-catalog and single-result layouts with no horizontal overflow or page errors; a single filtered result now uses the available detail width. Chatterbox Review found 10,380 MiB free on cuda:0 against 5,632 MiB required. One actual UI load took 179.068 s, one submitted job produced a hash-verified 3.72 s mono 24 kHz WAV with nonzero RMS, and exact UI unload reclaimed its worker and left zero owned activities, leases, and processes. This closes the missing-C-compiler failure for this representative Chatterbox request, not perceptual quality or other model variants. Evidence: `artifacts/maintenance/port19-image500/{normal500-start.json,native-install-layout.json,native-install-all-wide.png,native-install-one-wide.png,native-install-one-narrow.png,native-chatterbox-load-review.json,native-chatterbox-load.json,native-chatterbox-generate.json,native-chatterbox-wait-output.json,native-chatterbox-output.wav,native-chatterbox-unload.json}`.

**PORT19-05/15 idle Speech follow-up, 2026-09-23.** The installed first Speech feedback asset was hash-verified after a source-only update, but native acceptance exposed a real idle-state gap: after unload/restart, the Operations tab showed only the idle gateway prompt, and an exact read-only completed-job status request returned `The private TTS runtime is not ready`. A staged native receipt from the prior image initially failed the final source-coherence check; the exact image500 receipt was substituted and all 2,194 installed source files, package versions, component state, and runtime identity passed without reissuing setup. Preserve the first failed verification and first native acceptance report. Workspace source now renders the known operation and Operations controls while idle, explains the connection requirement, and disables requests that the stopped gateway cannot serve; focused UI checks pass 15/15. This second UI revision still requires installed delivery and native acceptance. Separately, durable exact TTS status while the private gateway remains stopped is an open capability gap; the UI correction does not close it. Evidence: `artifacts/maintenance/port19-source501/{installation-first-verification.json,receipt-recovery.json,native-start.json}`, `artifacts/maintenance/port19-source501/inspect-idle-status.py`, and `tests/ui/speech-lazy-runtime.test.mjs`.

**PORT19-15 source502 native follow-up, 2026-09-23.** The revised Speech UI is now installed over qualified image500 with its exact served-file hash. A direct static-asset copy was rejected by the installed package file-size verifier and rolled back; the normal offline source-refresh installer then passed for all 2,194 source files with unchanged 474-package identity, component state, native source coherence, and build ID. One native restart reached Ready in 137.929 s. Its initial 5 s UI assertion raced lazy Speech catalog loading; a read-only continuation on that same instance accepted the idle Operations and Synthesize controls without a second launch. The exact retained Chatterbox operation ID remains visible; status and other private actions are disabled with an explicit runtime-connection explanation, and Open operation works. Wide and 1441 px screenshots have no page errors or horizontal overflow. At 1441 px the idle Operations view is still vertically dense and shows many disabled editing/transcription controls; keep this as a PORT19-15 progressive-disclosure improvement, not a blocker for the narrower feedback fix. The stopped-gateway lookup gap remains PORT19-35 Open. Evidence: `artifacts/maintenance/port19-source502/{installation-direct-copy-rejected.json,setup-recovery.json,installation.json,native-start.json,native-acceptance.json,native-narrow.json,native-idle-operations-narrow.png,native-idle-synthesize-narrow.png}`.

**PORT19-04/05/36 Parler native checkpoint, 2026-09-23.** The native Models Install page reviewed the 3.51 GiB, 15-file Parler pack with its declared licenses, then downloaded, installed and independently verified it; the catalog moved from 17 to 18 installed optional packs. Speech Runtime GPU Review found 10,182 MiB free against 3,584 MiB required, and one Parler load completed in 82.69 s. A short style-prompted synthesis then failed after the TTS gateway's three bounded retries with `expected mat1 and mat2 to have the same dtype, but got: c10::Half != float`; the worker traceback places this at decoder cross-attention `k_proj`. No output WAV is claimed. Native unload left zero broker activities, leases and processes. Source-only correction is in progress; preserve the failed operation and do not replay its ID. Evidence: `artifacts/maintenance/port19-image500/native-parler-*.json` and the exact worker log cited in PORT19-36.

**PORT19-36 package-boundary follow-up, 2026-09-23.** A guarded source refresh preflight rejected the Parler worker correction because `tts.core` is an approved bundled-source dependency identity; no live source or package was changed. The corrected loader now applies the selected dtype to the whole Parler module during device placement. A copied-state review against frozen source503 changed only `tts.core` among dependency identities, left live state unchanged, and produced a new exact build request. The qualified-base dependency update path can reuse the proven Python image while rebuilding the bound engine identity; native weighted output and unload still need acceptance. Evidence: `artifacts/maintenance/port19-source503/{prepare-update.py,source-manifest.json,source-qualification.json,dependency-review.json,rootfs-build-request.json,preparation.json}`.

**PORT19-36 candidate checkpoint, 2026-09-23.** The qualified-base dependency-update build passed once in 1,641.953 s; normal runtime/state remained unchanged during the build. The candidate shipped source comparison accepted all 2,188 checked files with no differences. Native shutdown then confirmed zero owned activities/processes and freed the port. Fresh/Relocated/Mixed candidate qualification is in progress; no installed Parler repair or WAV is yet claimed. Evidence: `artifacts/maintenance/port19-source503/{build-result.json,build.log,candidate-source-check.json,native-shutdown.json,qualification-progress.json}`.

**PORT19-36 image503 qualification, 2026-09-23.** Fresh, Relocated and Mixed passed once in 403.518, 333.359 and 532.967 s. Mixed verifies the new immutable request/graph, direct Python environment, pip graph, fresh and relocated boundaries, and owned cleanup. Candidate build ID is `build-74b57a3066...` (full exact ID in evidence). It is not active yet; the native Parler output claim remains open. Evidence: `artifacts/maintenance/port19-source503/qualification-progress.json` and `docs/qualification/final503-{fresh,relocated,mixed}-20260923.json`.

**PORT19-35 idle-status root cause, 2026-09-23.** Read-only source inspection confirms the AR TTS operation document durably records submission identity/result and imported artifact links, but `status` and `verification` always call the private gateway and do not persist their terminal observations. Once `runtime.status().ready` is false, the client rejects the read before any stored terminal evidence is considered. A guarded, owner-checked terminal snapshot/fallback is the direct repair candidate; pending or unobserved work must not be presented as newly completed, and a status read must not launch weights. No code change or idle-native acceptance is claimed yet. Source: `src/agent_rocko/tts_application_services.py` (`TtsApplicationOperationAuthority`, `synthesis` status/verification branches, `client`).

**PORT19-35 source-only reconnect candidate, 2026-09-23.** After the root-cause note, a smaller explicit repair was prepared: the idle Operations view offers **Connect for status**. This calls a durable, exact-replay `tts.manage` effect that starts only the owned gateway, confirms readiness, and does not request any model weights. The existing owner-checked `status` and `verification` routes then read the exact private job. One focused backend reconnect/ownership/replay test and the Speech UI/client suites pass. This code is not in qualified image503 and has no native acceptance; keep PORT19-35 Open until installed status, verification and cleanup pass. A terminal-snapshot design is not claimed. Source: `src/agent_rocko/tts_application_services.py`, `ui/{tts-client.js,creative-workspaces.js}`.

**PORT19-15 idle Operations layout, source-only, 2026-09-23.** The source502 narrow screenshot showed a duplicate idle notice above the operation form and a long column of disabled edit/transcription controls. The pending workspace change shows one concise saved-work panel with the operation ID and explicit gateway connection while idle; controls appear after connection. The focused Speech UI suite passes 16/16. Native narrow/wide screenshots remain required after guarded delivery; no installed UI improvement is claimed yet.

**PORT19-28 elapsed-time audit, 2026-09-23.** Exact receipts account for 11,535.321 seconds (3 h 12 m 15 s) in the image500 full build, its three qualification modes and retained-state activation, plus the image503 dependency update build and its three modes. The current image503 replacement additionally archived 59,899,904,000 bytes before image import and data restore; it is still running at this checkpoint. Native UI/model checks and installation add time outside that sum. Two packaging mistakes (stale source receipt and rejected direct copy) and a lazy-loading UI assertion caused avoidable rework; fragmented checks and frequent polling added overhead. This is a partial measured accounting of the reported roughly 16-hour elapsed operation, not a claim that every minute is attributed. Batch source changes before immutable builds, keep one qualification pass per changed boundary, and let the current owned restore finish rather than restarting it.

**PORT19-36 native completion, 2026-09-23.** Image503 normal activation reached Ready on exact build `build-74b57a30668b0fa5b46da821697cc33fc7e63f1af4a02639051cfa35a4617f22` after 4,719.359 seconds, including the 59,899,904,000-byte retained-state handoff. One native Parler load took 160.191 seconds. One short style-prompted request reached `completed` under operation `tts-ui-operation-37b3d5c2-ff13-473b-8dc5-c3f244ca0d78`; its imported WAV hash matched CAS, with 192,580 mono frames at 44.1 kHz, 4.367 seconds, peak 20,873 and RMS 2,231.6. Native unload left zero active broker activities, processes, or cleanup-required records; no page errors were observed. Screenshots were inspected. PORT19-36 is Done for this representative workflow; the broader PORT19-05 engine matrix remains Verify. Evidence: `artifacts/maintenance/port19-source503/{native-start.json,native-parler-acceptance.json,native-parler-output.wav,native-parler-output.png,native-parler-unloaded.png}`.

**PORT19-35/15 native source504 completion, 2026-09-23.** Three changed application/UI files passed a 2,871-file staged source manifest and immutable dependency preflight. A normal shutdown found zero owned resources; offline guarded source refresh took 74.969 seconds without changing the external package graph or component state, and normal startup reached the same qualified build in 133.215 seconds. At a 1441 px viewport the idle Operations panel now shows only saved-work identity and a visible **Connect for status** action, with no duplicate idle banner or unusable editing controls. One explicit connect returned `loads_weights=false`; the exact retained Parler operation returned `completed` for both status and verification. The private worker registry remained empty and broker activity/process/cleanup counts remained zero. Wide/narrow screenshots have no horizontal overflow or page errors. A subsequent normal shutdown cleaned the connected gateway with zero resources, and final relaunch reached Ready in 133.189 seconds. PORT19-35 is Done; broader PORT19-15 remains Verify for other UI surfaces. Evidence: `artifacts/maintenance/port19-source504/{overlay.json,source504-manifest.json,preflight.json,installation.json,native-start.json,native-acceptance.json,native-idle-operations-narrow.png,native-connected-operations-narrow.png,native-cleanup.json,native-final-start.json}`.

**PORT19-11/12/15 video output control gap, source505 delivery underway, 2026-09-23.** A settled native source504 Video Editor screenshot and inspector inventory found the Render panel showed only output filename, dimensions and FPS; users had to discover Command > Set Output. That guided command omitted scale quality and frame interpolation and misleadingly offered free-text acceleration and editable GPU index although the current qualified renderer is CPU-only. Source505 adds a direct **Edit output** path from Render, qualified guided scale/interpolation/acceleration choices, preserves unsupported saved values visibly in Advanced output, and states the CPU-only preflight boundary. The donor's GPU/AI upscale/RIFE output modes are not qualified; this UI repair does not claim them as ported. Source syntax and the focused Video Editor suite passed 56/56. A one-file guarded preflight passed with unchanged dependency identity; native installed acceptance is still required. Evidence: `artifacts/maintenance/port19-video-recon504/{native-editor-observation.json,native-inspectors.json,native-editor-settled-narrow.png}`; `artifacts/maintenance/port19-source505/{overlay.json,preflight.json}`.

**PORT19-11/12/15 source505 native output acceptance, 2026-09-23.** Normal source refresh installed the one UI file in 71.582 s with the same qualified build, package graph and component state; normal startup reached Ready in 131.949 s. Native served-file SHA matched the frozen overlay. At 1441 px, Render now offers **Edit output**, which opens the guided command with width/height/FPS/filename/fit, scale quality, interpolation, acceleration and threads. Choosing fast/off/CPU updated the exact command; one effect-free timeline preview returned HTTP 200, `dry_run=true`, affected only `output`, and the UI displayed **Command Preview**. No render was submitted, no page error or horizontal overflow occurred, and the scrolled screenshot was inspected. Two Playwright text-locator assertions in the QA runner failed despite those observed results; the retained raw receipt and a separate evidence evaluator make that distinction explicit. PORT19-11/12/15 remain Verify for their broader donor/UI outcomes. Evidence: `artifacts/maintenance/port19-source505/{installation.json,native-start.json,native-acceptance.json,native-acceptance-evidence.json,native-visual.json,native-output-controls-scrolled.png}`.

**PORT19-15 Install layout finding, source506 delivery pending, 2026-09-23.** Native source505 screenshots show the selected package detail beginning at document y1,451.991 on a 1441 px window because the layout stacks below the 720 px catalog; at 1920 px the catalog/detail widths are481.107/1,122.607 px. No horizontal overflow or page error occurred, but the detail is out of view at the ordinary width and the wide split is unbalanced. Source506 changes only Install's desktop CSS grid to a 42/58 split from 1301 px upward, retaining one column at 1280 px and below. A temporary inline visual preflight was blocked by the app's `style-src 'self'` CSP without changing the UI; guarded installed acceptance is required. Evidence: `artifacts/maintenance/port19-source505/{native-install-observation.json,native-install-1441.png,native-install-1920.png}`; `artifacts/maintenance/port19-source506/{overlay.json,preflight.json}`.

**PORT19-15 source506 Install layout accepted, 2026-09-23.** One-file guarded source refresh took 71.712 s with unchanged package/component state, and the normal relaunch reached Ready in 139.149 s. Native served CSS hash matched the frozen overlay. At 1441 px, catalog and selected detail now begin together at y713.571 with widths472.438/652.420 px; at 1920 px they begin together with widths673.554/930.152 px. The 1280 px fallback stays one column. All three widths had no horizontal overflow or page errors, and both desktop screenshots were inspected. The first post-restart check timed out waiting for the catalog at 30 s; a read-only diagnosis then found a settled 47-package catalog and successful first-run/capability reads, and the single warmed acceptance passed. No cause for that initial delay is inferred. PORT19-15 remains Verify for other UI surfaces. The catalog currently reports 18 installed and zero absent packs ready to review; qualifying the remaining optional packs remains PORT19-04/06. Evidence: `artifacts/maintenance/port19-source506/{installation.json,native-start.json,native-acceptance-first-read-timeout.json,native-install-diagnosis.json,native-acceptance.json,native-install-1441.png,native-install-1920.png}`.

**PORT19-04/06 present install blockers, 2026-09-23.** One read-only typed native catalog call returned 47 offers: 18 installed, 29 absent, zero absent ready. Every absent offer lacks an exact qualified component lock; 28 also lack a qualified target. The three unqualified shared groups are browser-control and two unrequested llama forks; vLLM alone reports a missing whole-product replacement driver in addition to its lock. These are distinct blockers per package, not evidence that the already installed shared Python library graph failed. Do not create generic install buttons or bypass qualification to make the count look better. Work from exact retained candidate manifests/locks and model acquisition boundaries, with manual and orchestrator routes using the same review. Evidence: `artifacts/maintenance/port19-source506/native-install-blockers.json`.

**PORT19-11/12 Video Editor output-fit mismatch, repaired in source507, 2026-09-23.** The prior guided Set Output offered `stretch`, but the compiler mapped every output-level mode except `fill`/`cover` to contain; choosing Stretch therefore silently rendered as Contain. Saved donor `letterbox`/`fill` aliases were absent from the select and could appear blank, and its Threads input allowed 1024 even though render compilation caps explicit threads at 32. Source507 maps donor aliases and Stretch to their actual filters, rejects unknown output fit modes before render, shows saved aliases without expanding the ordinary choice list, and bounds Threads to 32. The targeted semantics checks passed 4/4; the affected compiler suite passed 269/269, Video Editor UI suite 56/56, Ruff and JS syntax passed. Two initial assertions used production clips with explicit `cover` instead of `fit: output`; that test-fixture mistake was corrected before the full pass. Native acceptance is recorded below.

**PORT19-11/12 source507 native acceptance, 2026-09-23.** The two-file staged source preflight accepted 2,871 manifest rows with unchanged dependency identity. A normal idle shutdown, 73.241-second guarded refresh, and 132.178-second relaunch retained the exact qualified build, package graph, and component state. The native Video Editor served the frozen JS hash, exposed Auto/Contain/Cover/Stretch and a maximum of 32 threads, retained a selected Stretch value in the exact command, and returned HTTP 200 with `dry_run=true` for an output-only preview. The 1441 px screenshot was inspected; no horizontal overflow or page errors occurred. The first native runner looked for `dry_run` at the response envelope root instead of `result`; the same-instance corrected pass accepted without rebuilding or repeating startup. No render was submitted. PORT19-11/12 remain Verify for their broader donor outcomes. Evidence: `artifacts/maintenance/port19-source507/{overlay.json,preflight.json,installation.json,native-start.json,native-acceptance.json,native-acceptance-final.json,native-fit-controls-final-1441.png}`.

**PORT19-28 startup phase observation, 2026-09-23.** Source507's normal launch-to-Ready receipt was 132.178 seconds. Its launcher process started at 17:14:50 UTC; two persistent `wsl.exe -d linbox-Agent_Rocko -- /bin/bash --norc --noprofile` processes were created at 17:15:59 UTC. The current instance's durable `distro.startup.milestone` sequence begins around 17:16:42 UTC and reaches the listener in 12.447 seconds; the last milestone reports 17:16:54.868 UTC. Thus the long interval is mostly before server composition, approximately 69 seconds before those WSL processes appeared and 43 seconds from their creation to composition, plus listener/Ready observation. This does **not** prove whether the pre-composition cost was Windows backend discovery, WSL startup, virtual-disk I/O, or host-to-guest commands. Automatic CLI updates start in a separate thread and are not a demonstrated cause of this particular 112-second pre-composition interval. No launcher change or extra restart is justified from this one trace; keep batching source changes and instrument the host phases only when the next necessary launch offers evidence. Evidence: `artifacts/maintenance/port19-source507/native-start.json`, `/var/log/agent-rocko/operations.jsonl` current-instance milestone records, Windows process creation timestamps observed while source507 remained running.

**PORT19-11 native real-video ingress, 2026-09-23.** An eight-second 640×360 H.264/AAC MP4 of 38,345,753 bytes entered the named QA Video Editor project through the native file-import control and bounded upload path. The registered item had the exact SHA, size and `video/mp4` type; its media identity was new, and the project reached revision46. An exact `remove_media` inverse restored the original media bin, timeline and output; the unreferenced QA CAS artifact and generated input were then removed. The inspected native screenshot had no white region, horizontal overflow or page error. The first Playwright `set_input_files` call timed out after the app redrew its input, but a read-only diagnosis showed the file was selected; the same selected state completed the one import without reselecting or re-uploading. This accepts a representative real multi-chunk video, not the 8 GiB ceiling or every codec/container. Evidence: `artifacts/maintenance/port19-source507/{native-real-video-import.json,native-real-video-selection-diagnosis.json,native-real-video-finish.json,qa-real-video-cleanup.json,native-real-video-complete.png}`.

**PORT19-11/15 source508 import usability accepted, 2026-09-23.** Native real-video QA exposed a file-input redraw that detached the chosen picker and lost focus, even though the file remained selected. Source508 updates the selected filename and Import enabled state in place; it also collapses the shared SRT/transcription Subtitle placement controls until needed, retaining their disclosure state across normal redraws. Focused Video Editor UI checks passed 56/56. A one-file guarded source refresh took 72.414 s and a normal relaunch 139.040 s with the same qualified build, package graph and component state. Native acceptance verified the exact served UI hash, opened Subtitle placement, selected and cleared an existing small file without replacing the input node, and confirmed Import enabled/disabled accordingly; it did not submit another import. The inspected 1441 px screenshot has no white region or horizontal overflow, and the page reported no errors. PORT19-11/15 remain Verify for their broader scope. Evidence: `artifacts/maintenance/port19-source508/{preflight.json,installation.json,native-start.json,native-acceptance.json,native-import-compact-1441.png}`.

**PORT19-28 flash audit of the 16-hour donor-port stretch, 2026-09-23.** The directly timed image500 and image503 builds/qualifications/first retained-state activation consumed 11,535.321 s; image503's separate 59,899,904,000-byte state handoff consumed another 4,719.359 s. Together these receipts account for 4 h 30 m 55 s. Four later source-only deliveries (505-508) each required a guarded refresh plus normal relaunch, approximately 3.4-3.5 minutes apiece; they add about 14 minutes, not another full day. Representative native model loading/synthesis, project ingress, UI acceptance, code review and user-directed checkpoints also took time, but the retained receipts do not support an exact allocation of the remaining wall time. Avoidable rework included a stale source receipt, a rejected direct-copy install, and several QA assertions that raced lazy UI loading or read the wrong response shape; their failures were kept distinct from product defects. The high fixed cost is immutable qualification and large retained-state I/O, while repeated narrow source deliveries add smaller but avoidable restart overhead. Continue batching coherent source edits, one qualification per changed dependency boundary, and one meaningful native check per delivered behavior; do not infer that shortening tests would make an unqualified runtime safe.

**PORT19-11/15 source509 direct Import limit accepted, 2026-09-23.** Source508 native inspection exposed an Import-tab path that displayed "checking larger-file limit" indefinitely because only the separate project-media Import button fetched upload capabilities. Source509 uses one entry function for both controls; it changes only `project-workspaces.js`. Syntax and the focused Video Editor UI suite passed 59/59, and the 2,871-file staged preflight kept dependency identity unchanged. Idle native shutdown, a guarded 84.964 s source refresh and 139.047 s normal relaunch retained the qualified build, package graph and component state. Native direct-tab acceptance verified the exact served UI hash and settled help text `Audio, image, or video · up to 8,192 MiB`, with no page errors or horizontal overflow in the inspected 1441 px screenshot. No file was imported in this delta check. The previously accepted 38 MB real-video import and exact cleanup remain the representative ingress proof; the advertised 8 GiB ceiling is still untested. Evidence: `artifacts/maintenance/port19-source509/{overlay.json,preflight.json,installation.json,native-start.json,native-acceptance.json,native-import-limit-1441.png}`.

**PORT19-10 sidecar scope reconciliation, 2026-09-23.** The Linux donor normalizes only `audio`, `srt` and `timing` clip-sidecar strings; its TTS workflow copies those files, associates the three paths with a generated audio clip, and optionally turns SRT cues into text clips. A search of the donor Python source found no renderer use of `clip.sidecars`; AR already accepts SRT/cues as typed text clips and renders them through its owned compiler. Thus an arbitrary path-sidecar render feature is not a donor parity requirement. The remaining specific question is whether AR should preserve a CAS-native association between TTS audio and its SRT/timing artifacts on the video project, beyond its accepted Media-to-Whisper-to-subtitle workflow. No AR code or new qualified claim is made in this reconciliation. Evidence: `E:/video-maker-editor/bridge_project.py` (`_normalize_clip_sidecars`), `bridge_tts_workflow.py` (audio clip sidecars and optional SRT text clips), and `src/agent_rocko/vme_ffmpeg_compiler.py` (`_validate_features`).

**PORT19-10 exact beat-target inventory, 2026-09-23.** A direct set comparison of the retained Linux donor `bridge_anim.BEAT_EFFECT_RENDER_TARGETS` and AR's `MANUAL_BEAT_EFFECT_TARGETS` found 26 donor effect/clip targets and 14 AR effect targets. AR also supports the donor's `opacity` through its general manual target set, leaving 11 effect-scoped donor names unbound: `camera_push_in.amount`, `camera_push_in.strength`, `camera_push_out.strength`, `camera_shake.amount`, `camera_shake.strength`, `chromatic_aberration.offset`, `chromatic_aberration.strength`, `echo_trails.strength`, `glitch.strength`, `vhs_damage.strength`, and `zoom_blur.strength`. The donor maps these to synthetic render effects, while AR's current 41 static effect types do not by themselves make these dynamic targets work. This is a bounded implementation batch, not 11 missing base effects or a reason to rerun the accepted static effect render. Evidence: `config/product/donor-source/vme-backend/{bridge_anim.py,bridge_beats.py}` (`BEAT_EFFECT_RENDER_TARGETS`, `_target_effect`); `src/vme_core/manual_beat_reactors.py` (`MANUAL_BEAT_EFFECT_TARGETS`).

**PORT19-04/06 library-versus-pack check, 2026-09-23.** In the installed qualified Python 3.14.7, an isolated no-model process successfully imported `acestep`, `stable_audio_tools`, `diffusers` and `transformers`; the single probe exited cleanly. This establishes those shared library entry points are present and importable, not that ACE-Step or Audio Lab models can load or synthesize. The two optional creator packs still appear absent/blocked because their exact managed content and component locks are unqualified, not because these four Python modules are missing. Avoid rebuilding the shared library graph to address a model-content/lock gap. Evidence: `artifacts/maintenance/port19-source509/omni-library-import.json`, `config/product/optional-components.json` ACE-Step/Audio Lab entries, and `artifacts/maintenance/port19-source506/native-install-blockers.json`.

**PORT19-28 second normal-start phase sample, 2026-09-23.** Source509's launcher started at 18:01:42.771 UTC and reached Ready in 139.047 s. The two persistent AR `wsl.exe` processes were created at 18:02:53.639/18:02:53.671 UTC, about 70.9 s after launcher start. This independently repeats source507's roughly 69 s launcher-to-WSL interval. It narrows the performance investigation to host work before shell creation plus the subsequent WSL-to-server interval; it still does not isolate a specific host call, disk subsystem, or WSL service delay. No speculative startup change or extra restart was made. Evidence: `artifacts/maintenance/port19-source509/{native-start.json,wsl-process-times.json}` and the source507 milestone note above.

**PORT19-15/27 newly observed Govern route failure, 2026-09-23.** Installed source510 serves both updated governance JS files, but the native Operations > Govern workspace cannot load its capability directory. The settled UI reports `source file exceeds its limit: config/product/native-artifacts/fluidsynth-2.3.4-ar-offline1-linux-x86_64.tar.gz`; the self-build proposal form is therefore not mounted, and the first patch-form locator failure is a real product loading defect rather than proof the patch client failed. No proposal or candidate was submitted; no page error was observed. Trace the source-index limit boundary and repair it without broadly admitting oversized payloads. Native patch-form acceptance remains pending. Evidence: `artifacts/maintenance/port19-source510/{native-acceptance.json,native-govern-diagnosis.json,native-govern-diagnosis.png}`.

**PORT19-15/27 source511 Govern recovery and manual patch acceptance, 2026-09-23.** The installed self-build inventory treated five exact binary-asset subtrees as editable source: component-pack assets, bundled native artifacts, Python wheels, and two Comfy tokenizer directories. Ten files in those trees exceed the 4 MiB source-file limit. Source511 excludes only those paths from both inventory and change-path admission; ordinary source retains the 4 MiB fail-closed limit. The production-policy scan of the current tree accepted 2,062 files/48,709,324 bytes; the focused workspace suite passed 9/9 and Ruff passed. A 2,871-row guarded source preflight, 90.001-second refresh, and 139.102-second normal native relaunch preserved the qualified build, packages and component state. The settled Govern route now shows the full capability directory and six-step self-build workbench. Native patch-form QA preserved an exact patch change through Hash content, showed the patch help, reported no page errors or horizontal overflow at 1441 px, and submitted no proposal. The inspected screenshot is `artifacts/maintenance/port19-source511/native-manual-patch-warm-1441.png`. The first cold QA timed out after 60 seconds while waiting for the form; a same-instance settled diagnosis showed a healthy page, and the subsequent form was visible in 1.937 seconds. This repeated cold-versus-warm Govern delay remains an unallocated PORT19-28 performance/feedback gap; do not attribute it to inventory hashing without a timing trace. Evidence: `artifacts/maintenance/port19-source511/{overlay.json,preflight.json,installation.json,native-start.json,native-acceptance.json,native-govern-diagnosis.json,native-acceptance-warm.json,native-manual-patch-warm-1441.png}`.

**PORT19-28 Govern latency narrowing, 2026-09-23.** One isolated inventory of the installed source finished in 0.470 s for 2,062 files/48,723,825 bytes. On the settled native page, the four parallel Govern reads returned in 0.724-1.305 s each. These warm measurements rule out a consistently minute-long source hash or ordinary API response, but do not explain the two post-launch cold UI waits. Retain the first timeout receipts; only instrument the cold route during another necessary launch.

**PORT19-15 Speech terminal feedback, source512 accepted; source513 polish pending, 2026-09-23.** The Speech workspace now watches only its current submitted operation while active, shows progress and terminal failure across its tabs, stops polling on terminal/error/suspend, and records terminal truth in persistent App notices without a toast or a second inference. Forty-three related UI checks passed. Guarded source512 refresh took 87.843 s and normal launch 140.581 s with unchanged qualified build, packages and component state. Native status-only inspection of the retained failed Chatterbox operation showed `Failed` and `Chunk 0 failed after 3 retries` on Runtime and in App notices; no model load or synthesis was issued. The inspected 1441 px screenshot had no white area, overflow or page error. The connected gateway had zero workers and zero resource/activity/process/cleanup counts, then normal shutdown passed. The screenshot also showed the same failure reason once as progress text and once as an error, plus an older generic Runtime action message; source513 removes the duplicate and names the worker action. Its focused 17/17 checks and 2,871-row source preflight passed; native delivery remains pending at this note. Evidence: `artifacts/maintenance/port19-source512/{preflight.json,installation.json,native-start.json,native-acceptance.json,native-resource-check.json,native-speech-failure-runtime-1441.png,native-cleanup.json}`; `artifacts/maintenance/port19-source513/{overlay.json,preflight.json,native-shutdown.json}`.

**PORT19-15 source513 copy polish installed, 2026-09-23.** The already accepted source512 shutdown was adopted for a second guarded source refresh, saving an extra restart. Source513 installed in 75.768 s with the same qualified build, packages and component state; its one normal launch reached Ready in 139.011 s. The served Speech JS matched the frozen hash. An initial screenshot caught only the asynchronous Connecting placeholder and is not counted as settled UI acceptance. The same-instance follow-up waited for that placeholder to clear, then inspected the idle Runtime at 1441 px: no white region, horizontal overflow or page error. The duplicate failed-progress line is covered by the exact focused UI check; no second gateway connection, synthesis or model load was made for this copy-only delta. Evidence: `artifacts/maintenance/port19-source513/{installation.json,native-start.json,native-acceptance.json,native-acceptance-settled.json,native-speech-runtime-settled-1441.png}`.

**PORT19-28 rootfs startup cost, workspace-only repair, 2026-09-23.** The source513 launch spent 68.278 s from launcher start to `guardian.runtime.started`; the active guardian manifest includes a 14,389,739,520-byte rootfs archive. Source inspection shows every normal launch calls `verify_active`, which hashes that archive even when the registered WSL generation's exact build marker already matches active. This strongly explains the repeated roughly 69-71 s pre-WSL interval, though no isolated archive-hash timing was taken. `native/windows_guardian/src/main.rs` now verifies every runtime envelope file and checks archive containment/type/length on normal launch, deferring only the archive's full SHA-256 when that exact WSL generation is installed. Candidate activation and every WSL import/replacement/recovery continue full archive verification. A focused tampered-archive/short-archive/tampered-runtime test and Clippy passed. This source is not in the installed qualified image and no latency improvement is yet claimed; batch its next image qualification with another necessary native/dependency change, then measure one normal launch. The 16-hour time audit above remains a partial measured allocation, not an exact breakdown of all work.

**PORT19-10 two stateless beat effects, workspace-only, 2026-09-23.** The donor's `glitch.strength` and `vhs_damage.strength` use their configured maximum as a fixed effect peak, with the beat envelope gating each independently. AR now exposes both manual controls and compiles the corresponding glitch/VHS filters with the per-reactor gate; zero response intensity still permits the timing-only pulse, as the UI explains. A real FFmpeg 20-frame patterned-image render for each effect found visible changes on the beat and stable pixels between beats; 9 focused Python integration/pixel checks, 56 Video Editor UI checks and Ruff passed. This is source-only: no installed UI/render claim or qualified image is made yet. Nine donor effect-scoped target names remain unbound. In particular, `echo_trails.strength` needs matching temporal-frame memory reservation before admission; adding only its filter would understate runtime memory. Batch the source with the pending native guardian change for one necessary candidate qualification. Evidence: `src/vme_core/manual_beat_reactors.py`, `src/agent_rocko/vme_ffmpeg_compiler.py`, `src/agent_rocko/ui/project-workspaces.js`, `tests/foundation/test_vme_beat_effect_pixels.py`.

**PORT19-10 all donor beat effect names bound in source, 2026-09-23.** The subsequent coherent source batch implements the other nine donor effect-scoped names: five camera push/shake controls, two chromatic offset/strength controls, zoom blur, and echo trails. A direct donor-to-AR target-set comparison now has no missing donor names (26 donor effect/clip names; 25 AR effect names plus the general `opacity` binding). Camera/chromatic/zoom use bounded per-frame sample expressions; the two glitch/VHS effects remain independently beat-gated. Echo uses the five-frame default mix and adds seven retained frames per actual projected instance to the render process's RAM request before admission. Ten patterned-image target renders and one moving-video echo-versus-plain comparison passed, including 20-frame duration and an inactive interval; the focused Python/video/resource suites passed 64/64, the Video Editor UI suite passed 56/56, and Ruff/JS syntax passed. This remains **workspace source only**: the installed source513 UI and binary do not contain it. Do not mark PORT19-10 Done until qualified candidate delivery, native manual control/render/reopen acceptance, and the separately scoped generated/mix, TTS association, key-color/composition work are reconciled. The earlier nine-open-target note is superseded by this source result. Evidence: `src/vme_core/manual_beat_reactors.py`, `src/agent_rocko/{vme_ffmpeg_compiler.py,vme_render_runtime.py,ui/project-workspaces.js}`, `tests/foundation/test_vme_beat_effect_pixels.py`.

**PORT19-10 TTS sidecar disposition narrowed, 2026-09-23.** The donor timeline TTS action copies audio, SRT and timing files, writes their paths into the generated audio clip's `sidecars`, and optionally creates subtitle text clips; its renderer does not use those sidecar paths. AR already imports the three TTS outputs as CAS artifacts (SRT/timing parent-linked to audio), can register the audio artifact and insert an audio clip, and can import SRT as typed text clips. The remaining parity gap is **project-bound provenance and one manual/composed placement flow**: `_artifact_ids` retains only the media/beat bindings, while `_validate_features` rejects every nonempty clip `sidecars` map. TTS operation retention is not the same as a video-project reference to its caption/timing artifacts. A bounded typed CAS sidecar association with project references, or an explicit project-level provenance record, is needed; arbitrary donor filesystem paths are not. No code change or installed claim in this finding.

**PORT19-10 key-color scope narrowed, 2026-09-23.** The donor's `bridge_tools._video_effect_chain` emits static color keying, spill adjustment and four mask modes; its animation target registry does not include a `key_color` parameter. AR already implements those static controls and supports keyed clips with opacity, position and grade curves in normal multi-track cut composition. The remaining difference is specifically AR's preflight rejection of non-normal blend, non-cut endpoints, transitions and beat expressions on a keyed clip; the donor's positioned renderer accepts at least some of those combinations but code acceptance alone does not prove pixel correctness. Do not label missing dynamic key-color parameters as donor parity. Reconcile the actual keyed composition cases with one bounded render before widening the safe compiler contract. Evidence: donor `bridge_tools.py` key-color/positioned renderer, `bridge_anim.py` target registry, AR `vme_ffmpeg_compiler.py` validation and key filter.

**PORT19-15/28 concurrent-build Install timeout, 2026-09-23.** The installed source513 native Install page at 1441×901 reached its error state twice while the separate image514 full build ran; one explicit Refresh took 5.453 s before reporting a timeout. A third instrumented read confirmed both `/api/ui/v1/components?action=first_run` and `action=capabilities` were issued together and aborted by the five-second browser deadline, with no response. The native shell stayed Ready and its screenshot had no horizontal overflow. Runtime audit records show `components.read` invocation start/completion or rejection spent 3.5–13.9 s in synchronous audit delivery (mostly `observability_ms`, with some `operation_log_ms` >8 s), enough to exceed the browser deadline before the inexpensive read body could complete. `components.read` first-run/capabilities are absent from the existing routine-read classification; a narrow source fix should preserve rejection/failure evidence while avoiding synchronous audit work on successful local routine catalog reads. Recheck once under build-like contention after delivery; do not increase the timeout alone and call it a speed fix. Evidence: `artifacts/maintenance/port19-image514/native-source513-install-{settled,retry}.png`, native Playwright request timings, `/var/log/agent-rocko/operations.jsonl` at 20:32–20:37 UTC, `src/agent_rocko/{application_services.py,cli.py}`.

**PORT19-10 donor keyframe inventory, 2026-09-23.** The retained donor animation registry declares 50 keyframe targets. The AR compiler lists 20 general/effect/text targets and supports the two background opacity curves through its separate background compiler; 28 registry names remain outside those accepted sets: 21 effect parameters, transform anchor X/Y plus four crop edges, and text rotation. This is an inventory, **not** 28 confirmed renderable donor gaps: the donor's crop geometry reads static crop values even when crop keyframes are declared, while its anchor overlay and text rotation paths do consume dynamic expressions, and its effect compiler synthesizes generic strength expressions whose individual filters need checking. Prioritize actual donor-rendered behavior, then expose only qualified controls. Do not conflate the newly bound 26 beat targets with keyframe parity. Evidence: `config/product/donor-source/vme-backend/{bridge_anim.py,bridge_tools.py}`, `src/agent_rocko/vme_ffmpeg_compiler.py` supported sets.

**PORT19-15 native source513 Video Editor baseline, 2026-09-23.** The installed 1441×901 native WebView opened Projects → Video Editor, settled its current empty project and Import inspector under concurrent image514 build, and showed no horizontal overflow or white content area. The media/preview split and timeline remained readable; import controls reported the qualified 8 GiB ceiling after their lazy capability read settled. This observation does not accept the new source514 beat controls or a render. Screenshots: `artifacts/maintenance/port19-image514/native-source513-video-{settled,import-settled}.png`.

**PORT19-10/11 existing-media inverse defect, 2026-09-23.** Focused review for TTS-to-Video placement found `insert_artifact_clip` always returns an inverse that removes its media registration, even when `register_artifact` reused a preexisting media-bin row and returned a no-op inverse. Applying that inverse can delete the user's previously registered media (or fail if other clips still use it). The command must include the registration inverse only when it actually created the row, with a regression check for preexisting media and exact inverse/replay. No source change or installed claim yet; batch this with typed TTS sidecar placement after image514 qualification.

**PORT19-28 post-guardian startup phase split, 2026-09-23.** The source513 guardian logged `runtime.started` at 19:15:28.370 UTC and `runtime.ready` at 19:16:30.563 UTC. The two persistent WSL shell processes were created in the same 19:15:28 second. The first application operation log was at 19:16:17.871 and `distro.runtime.composed` at 19:16:18.066, about 49.7 s after the runtime spawn; application composition-to-ready then took about 12.5 s. Existing startup milestones after composition are mostly subsecond, with orchestration reconciliation about 5.4 s. Thus the guardian archive-hash change can address the pre-runtime roughly 68 s only; it cannot by itself remove this separate roughly 50 s WSL/shell/Python initialization interval. Instrument that interval on a necessary qualified restart before attributing it to a module or adding another optimization. No extra restart or code change was made for this phase observation.

**PORT19-28 retained-cache size, read-only, 2026-09-23.** The live `/var/cache/agent-rocko` currently occupies about 27 GiB: roughly 17 GiB in the vLLM/Hugging Face inference cache, 8.9 GiB in component-pack CAS, and 1.3 GiB in artifact CAS. These are model/content stores with possible references and high reacquisition cost, not a proven disposable build cache. The 59.9 GB state handoff cannot safely be shortened by excluding these paths on size alone. No file was deleted or omitted; PORT19-29's reference-safe reclamation remains the prerequisite for a smaller portable handoff.

**PORT19-05/10/28 image514 qualification, 2026-09-23.** The frozen image514 full build passed in 3,400.764 seconds, its 2,188 shipped source files matched the frozen source manifest, and Fresh/Relocated/Mixed candidate profiles each passed once in 348.189/368.264/548.933 seconds. The active source513 app was quiesced normally before qualification. Guarded replacement is prepared; registration, arming, retained-state handoff and native beat/UI acceptance are still required. This qualifies the image514 bytes, including the Windows guardian archive-hash change and 11 additional beat effect targets, but is not an installed or rendered claim. Evidence: `artifacts/maintenance/port19-image514/{build-result.json,candidate-source-check.json,qualification-progress.json,image514-prepare.json}` and `docs/qualification/image514-{fresh,relocated,mixed}-20260923.json`.

**PORT19-10/11/15/28 source-only follow-up, 2026-09-23.** The observed Install timeout now has a narrow source fix: host-classified local `components.read` first-run/capability success skips both synchronous audit sinks, while remote/operation-owned reads and failures/rejections retain them. The `insert_artifact_clip` inverse now removes a media row only if this command created it. The Video Editor now accepts an exact saved SRT CAS artifact as a third subtitle source, validates its type/size/UTF-8, and exposes a manual saved-SRT import field. Audio clips may carry only typed SRT/timing CAS sidecars; the project creates and releases exact references, checks TTS producer/type/audio-parent lineage, and renders them as dependencies rather than FFmpeg positional inputs. Focused Python, JavaScript and Ruff checks passed; none of these workspace changes are in frozen image514 yet. Native acceptance remains open; the guided placement form is recorded in the next entry. Evidence: `tests/foundation/{test_application_audit_collection_policy.py,test_vme_application_services.py,test_vme_subtitles.py,test_vme_ffmpeg_compiler.py}`, `tests/ui/vme-client.test.mjs` and source diffs after image514 freeze.

**PORT19-10 guided Speech placement and anchor motion, source-only, 2026-09-23.** The Video Editor Import inspector now has a collapsed, state-preserving Speech form for audio, optional captions/timing CAS IDs, audio track, start and duration. It prepares an exact `insert_artifact_clip` command for the existing preview/apply gate; backend provenance checks remain authoritative. The donor's `transform.anchor_x` and `transform.anchor_y` keyframes now feed AR's frame-evaluated overlay position, retaining the old static grammar when no curve exists. A real four-frame FFmpeg render verified horizontal anchor motion and unchanged red pixels. The general transform-animation UI remains JSON Studio rather than a dedicated curve editor; donor text rotation and effect keyframe inventory still need bounded parity work. These changes are not installed. The focused Video Editor UI suite passed 56/56 before the final disclosure-persistence adjustment, which passed JavaScript syntax; the compiler anchor pixel check and Ruff passed. The larger targeted Python pass had 407 passes and two stale beat-target assertions; those two now pass focused reruns. Do not count this as installed acceptance. Evidence: `src/agent_rocko/{vme_ffmpeg_compiler.py,ui/project-workspaces.js}`, `tests/foundation/test_vme_ffmpeg_compiler.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-10/28 image514 native acceptance, 2026-09-23.** Guarded replacement completed with the exact qualified `build-d16fadc3fc0be18aedaf16483d3146c9f51ec0ea0f47423c27a5a3a121ec7190` image after preserving 59,902,576,640 bytes of retained state; the native service reached Ready. In the saved `QA Image514 Beat` project, one real 320×180, 8 fps, 2-second FFmpeg render completed with one manual `zoom_blur.strength` beat reactor applied, an FFprobe-valid H.264/AAC MP4 and CAS artifact `sha256:1ba51dd7e290d68ba547c8240f88b0b04821b6ef69d7781a5e74a71168ba1f5f`. Reopening retained revision 5 and the target binding. This accepts one installed beat-render workflow, not every effect, waveform mode or source515 follow-up. Evidence: `artifacts/maintenance/port19-image514/{native-ready.json,native-beat-render.json}`.

**PORT19-10/11/15/28 source515 installed checkpoint, 2026-09-23.** The first source refresh staged image514's frozen source with stale pre-build envelope metadata and correctly failed the installed build-identity check after setup; its failed receipt is retained. An exact candidate-envelope recovery restaged and verified 2,872 source rows, 36 native-source files and unchanged dependency identities, then the guarded source-only refresh passed in 62.521 s with 473 external packages and component state unchanged. The original native relaunch receipt timed out during two guardian health failures; after a detached old `AgentRockoRuntime.exe` and its WebView cache owner were identified and stopped, the same guardian's third runtime reached Ready on the expected build without another launch request. The final native 1441/2200 px Video Editor and Install screenshots were inspected: no white content region, horizontal overflow or page error; Install's catalog/detail remain side by side. The saved QA project visibly exposes the new Speech-audio/SRT controls. One installed existing-media `insert_artifact_clip` apply/inverse roundtrip preserved the registered media row and restored the QA timeline after cleanup. The typed sidecar and anchor-motion paths have focused source tests but no separate installed sidecar or anchor render acceptance yet; PORT19-10/11/15/28 remain open/Verify at their broader boundaries. Evidence: `artifacts/maintenance/port19-source515/{installation.json,recovery-preflight.json,recovery-installation.json,native-start.json,native-start-recovered.json,native-layout.json,native-qa-ui.json,native-inverse-acceptance.json,native-*.png}`.

**PORT19-28 shutdown procedure finding, 2026-09-23.** The earlier maintenance shutdown invoked `/system/shutdown` directly, which cleanly stopped the Linux service but bypassed the UI's subsequent native `closeApp()` call. Stopping only the guardian launcher left its separate runtime child alive with the exclusive WebView cache, so the next two guardian starts timed out. This is a maintenance close-path error; the normal UI shutdown path itself has not been shown defective. The source515 delivery helper now requests the clean service shutdown, closes the exact owned runtime window, and accepts cleanup only after the port, WSL distro, guardian and runtime have all exited. Its read-only process inventory and syntax checks pass; the corrected close sequence awaits one normal shutdown acceptance. The stale source-envelope staging error is separately preserved for packaging preflight repair before the next source refresh. Evidence: `artifacts/maintenance/port19-source515/{native-shutdown.json,native-shutdown-reconciled.json,deliver.py}` and `guardian-state/operations.jsonl`.

**PORT19-10/28 source516 installed completion, 2026-09-23.** The two-file source batch closes the source-refresh staging preflight gap and the donor's `text.rotation` keyframe render path. The refresh verifier now checks the staged release envelope against `/etc/agent-rocko-build-id` and the accepted native receipt/source before any setup mutation; stale-build and stale-receipt fixtures reject, eight focused packaging checks and Ruff pass, and the exact existing 2,872-row stage passed the new read-only preflight. A four-frame FFmpeg text render showed visible 0-to-90-degree motion, and non-text rotation is rejected. The corrected maintenance shutdown then cleanly stopped the service, closed runtime PID 3692, and verified the port, Rocko WSL distro, guardian and runtime all exited in 7.7 s. Guarded source refresh passed in 82.93 s with the same qualified build, 473 unchanged external packages, unchanged component state and native-source coherence; the one normal relaunch reached Ready in 132.138 s. One installed QA-project rotation render completed in 18.386 s with an FFprobe-valid MP4 (`sha256:1d4334462516229fa71352ba3fc42ace7e930aec791ad3e11440db0d9a552474`), exactly one text layer and exact inverse restoring the prior media, clips and output; broker resources were idle. The native 1441 px Video Editor screenshot was inspected with no blank white area, horizontal overflow or page error. This accepts the specific text-rotation path and corrected shutdown procedure, while the remaining donor effect-keyframe, generated/mixed audio, key-color composition and optional-pack matrix stay separately open. Evidence: `artifacts/maintenance/port19-source515/native-cleanup.json`; `artifacts/maintenance/port19-source516/{overlay.json,preflight.json,installation.json,native-start.json,native-rotation-render.json,native-video-ui.json,native-video-1441.png}`.

**PORT19-10 keyed fade, workspace source only, 2026-09-23.** The donor applies clip fades after `key_color`, while AR rejected every non-cut keyed endpoint. A narrow compiler change accepts ordinary fade endpoints and fades the keyed layer's alpha, so the lower track is revealed instead of fading its foreground RGB to black. It continues to reject keyed fade-to-color endpoints, non-normal blends, between-clip transitions, beat expressions and effects after the key. One actual two-layer eight-frame FFmpeg render showed the blue lower layer at the start, the red keyed foreground at full opacity, and the lower layer returning during fade-out. The focused key-color suite passed 14/14 and Ruff passed. This is not installed/native accepted; do not count broader keyed composition parity as complete. Evidence: `src/agent_rocko/vme_ffmpeg_compiler.py`, `tests/foundation/test_vme_ffmpeg_compiler.py`.

**PORT19-28 latest native startup split, 2026-09-23.** The source516 normal launch took 132.138 s from the test harness. Its guardian journal records runtime spawn at 23:58:20.697 UTC, 71.728 s after launcher creation at 23:57:08.969, and Ready at 23:59:14.134, another 53.437 s. The application log's first composition milestone is 23:59:02.303, with listener ready 12.338 s after its internal startup timer began; orchestrator fabric accounts for 5.253 s of that measured application phase. The remaining pre-runtime and pre-application intervals have not been assigned to a specific hash, WSL command, shell or Python import. `verify_runtime_envelope` now uses metadata rather than rehashing the installed rootfs archive, but no controlled before/after time claim is made. Instrument the existing guardian/WSL phase on the next necessary qualified build; do not add a speculative timeout or repeat a native restart solely for diagnosis. Evidence: `artifacts/maintenance/port19-source516/native-start.json`, `guardian-state/operations.jsonl`, installed `/var/log/agent-rocko/operations.jsonl` for instance `distro-1790207939249075504-104`.

**PORT19-10 keyed-fade native follow-up, 2026-09-23.** Source517 installed through the guarded refresh in 74.215 s and reached Ready in one 138.988 s launch with unchanged qualified build, 473 external packages and component state. The first disposable QA render used the wrong green key (`#00ff00` instead of the retained image's exact `#20e040`); the render completed, but visual inspection caught visible green. Its corrected pixel check records the miss, not acceptance. A second operation with the exact color rendered and FFprobe-validated 16 frames: at frame 8, 15,436 red foreground and 10,205 blue keyed-hole pixels; start/end were all blue, and the QA project was deleted with no broker resources active. Inspection of that exact frame found black opaque letterbox bars outside the keyed image. The cause is `colorkey` replacing the previously transparent pad's alpha. Source-only correction now applies the keyed effect before transparent letterboxing on contain-fit clips. A focused two-layer pixel case checks the letterbox edge as blue; 14 key-color tests and Ruff pass. The correction requires a guarded source refresh and installed native rerender before PORT19-10 keyed composition can be accepted. Evidence: `artifacts/maintenance/port19-source517/{preflight.json,installation.json,native-start.json,native-keyed-fade.json,native-pixels.json,native-keyed-fade-exact.json,native-pixels-exact.json,native-middle-exact.png}` and current compiler/test sources.

**PORT19-10 keyed fade/contain-fit source518 accepted, 2026-09-23.** The one-file guarded refresh installed the corrected compiler in 69.844 s with unchanged qualified build, 473 external packages and component state; one normal relaunch reached Ready in 132.216 s. A disposable named project reused the retained checker image, applied exact `#20e040` transparent keying plus one-second in/out opacity fades over a blue background, and rendered a technically valid 16-frame MP4 (`sha256:0ea3f454f75ea810f2ba93fb6b5d9b6c5d556b2e9737fe5a68cb8aa4678e0ccd`). Linux FFmpeg readback at the midpoint found 15,437 red foreground pixels, 35,469 blue background pixels, and **all 18,000** measured left/right letterbox pixels blue; start/end frames were all blue. The midpoint image was visually inspected. The QA project was deleted, and the broker had zero active/cleanup resources. This accepts ordinary keyed fade and contain-fit padding, not keyed non-normal blend, fade-to-color, between-clip transitions, arbitrary later effects, or beat expressions. Evidence: `artifacts/maintenance/port19-source518/{overlay.json,preflight.json,installation.json,native-start.json,native-keyed-fade.json,native-pixels.json,native-middle.png}`.

**PORT19-15 clip fade controls, workspace source only, 2026-09-23.** The Video Editor clip inspector had no ordinary manual endpoint form even though the compiler supports clip in/out fades. A collapsed **Clip fades** inspector now prepares revision-checked `update_clip` edits for in/out type and bounded duration. It preserves drafts across redraw, blocks stale drafts, keeps existing fade-to-color modes on ordinary clips, and limits active keyed clips to Cut/Fade. Two focused UI tests passed. The controls still require guarded source delivery and a settled native screenshot/review action; no installed UI claim is made yet. Evidence: `src/agent_rocko/ui/project-workspaces.js`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-15 clip fades installed/native accepted, 2026-09-23.** Source519's one-file guarded UI refresh took 81.54 s; its one normal launch reached Ready in 133.089 s with the same qualified build, unchanged external packages/component state and served-source verification. At 1441×900 the saved `QA Image514 Beat` clip displayed a readable collapsed/open **Clip fades** form with in/out mode and duration beside the existing clip controls. A manual In=Fade/0.5 s action prepared the exact revision-checked `update_clip` command with Out=Cut, while project revision stayed 11; no edit was applied. The inspected screenshot has no white content region, horizontal overflow or page error. The right project rail leaves unused space beneath its compact project card while the left inspector scrolls; this remains a PORT19-15 layout opportunity, not a blocker for this specific control. An initial UI probe selected an ambiguous advanced textarea and failed before recording acceptance; a corrected exact textarea locator passed on the same native instance without changing project state. Evidence: `artifacts/maintenance/port19-source519/{overlay.json,preflight.json,installation.json,native-start.json,native-fade-ui.json,native-fades-1441.png}`.

**PORT19-10/15 glow intensity keyframes installed/native accepted, 2026-09-23.** Source520 adds the donor's bounded `glow.glow_intensity` curve to the compiler and the manual effect-animation inspector. Static glow retains its existing filter grammar; an animated curve evaluates brightness/contrast/saturation per frame, and transition preroll freezes its local-zero value. The focused effect-keyframe suite passed 28/28, the Video Editor UI suite 58/58, Ruff and JS syntax passed. A two-file guarded source refresh took 74.413 s and one normal relaunch reached Ready in 132.997 s with the same qualified build, 473 unchanged external packages and unchanged component state. Native UI at 1441 px prepared the exact new-glow curve without changing saved project revision 11; the inspected screenshot has no white content area, page error or horizontal overflow. One disposable installed 320×180, 16-frame glow-keyframe render completed with a valid MP4 (`sha256:ba5b9b6c1da6645654042a90a86dffbaad76218aa3e163f74e151f2a44f4f8c6`); decoded mean channel brightness in the measured image region rose from 103.979 to 156.380 across the keyframe. The QA project was deleted and broker resources were idle. This qualifies this glow curve, not all remaining effect-keyframe combinations. Evidence: `artifacts/maintenance/port19-source520/{overlay.json,preflight.json,installation.json,native-start.json,native-glow-ui.json,native-glow-1441.png,native-glow-render.json,native-glow-pixels.json}`.

**PORT19-10 remaining chromatic-angle curve gap, 2026-09-23.** Donor `bridge_tools.py` animates `chromatic_aberration.angle` through a frame-evaluated per-pixel `geq` path. That path bypasses the static branch's `edge_wrap` and `jitter` settings. AR currently retains static chromatic controls and rejects the unqualified angle curve. Do not advertise the donor's dynamic branch as full parameter parity or copy its silent control loss; qualify exact behavior and render cost before adding manual angle animation. The right Video Editor project rail's unused vertical space while the clip inspector scrolls remains the separate PORT19-15 layout follow-up. Evidence: `config/product/donor-source/vme-backend/bridge_tools.py` (`_chromatic_geq_filter`, chromatic branch); `src/agent_rocko/vme_ffmpeg_compiler.py` and `artifacts/maintenance/port19-source520/native-glow-1441.png`.

**PORT19-10 Speech-sidecar execution blocker found and repaired in workspace source, 2026-09-23.** A native Video Editor form prepared an exact audio/SRT/timing `insert_artifact_clip` from three synthetic, correctly parent-linked CAS artifacts. The project retained one reference to each; analysis said execution-ready and reserved all four project dependencies, but the render operation failed before FFprobe/FFmpeg. The execution worker recomputed dependencies from media inputs plus beat attachments and omitted the two Speech sidecars, then rejected its own reservation. The failed operation's exact inverse restored the QA project (revision 13, no Speech clip); all three fixture artifacts have zero project references and broker resources are idle. Workspace source now verifies both sidecar manifests and their audio-parent provenance again at execution, then includes them in the same ordered dependency comparison used at analysis. A focused runtime regression passed and the affected runtime suite passed 24/24 with Ruff clean. A guarded source refresh and one installed rerender are required before this path is accepted; the failed native trial is not a successful sidecar render. Evidence: `artifacts/maintenance/port19-source520/{speech-fixture.json,native-speech-placement.json,native-speech-placement-1441.png,speech-reference-counts.py}`; `src/agent_rocko/vme_render_runtime.py`, `tests/foundation/test_vme_render_runtime.py`.

**PORT19-10/11 Speech sidecars source521 installed/native accepted, 2026-09-23.** The one-file guarded refresh took 82.152 s with the same qualified build, 473 unchanged external packages and unchanged component state; one native relaunch reached Ready in 139.033 s. The exact saved synthetic Speech fixture (2 s valid WAV with TTS-typed captions/timing CAS children) entered through the native Video Editor's manual **Place Speech audio** form. The form prepared the expected `insert_artifact_clip` and did not mutate project revision 13 until apply. The installed execution worker verified the two sidecars, rendered a technically valid 71,753-byte MP4 with one video and one audio stream (`sha256:607631b796f999d4fa93b4bfc56af63cc07c9ea4aedb5698a81c7f7b4860ecc5`), then the exact inverse restored the timeline, media bin and output at revision 15. Audio, SRT and timing project reference counts were each one during placement and zero after inverse; broker resources were idle. The inspected 1441 px Import screenshot has no horizontal overflow, page error or blank white content. Long artifact IDs are cramped but remain readable/editable within their fields; the right project rail still leaves vertical space unused. This qualifies typed placement, provenance, render dependency and cleanup with a synthetic fixture; it does not claim a fresh live TTS model operation or perceptual speech quality. Evidence: `artifacts/maintenance/port19-source521/{overlay.json,preflight.json,installation.json,native-start.json,speech-fixture.json,native-speech-placement.json,native-speech-placement-1441.png}`.

**PORT19-15 render-failure feedback finding, historical 2026-09-23 observation.** The failed source520 Speech-sidecar render exposed only `vme.render.execution_failed` as the saved failure code; the ordered operation events and content-free operation log recorded the terminal failure but not its stage or a safe actionable reason. Source523 later installed bounded, content-safe preparation/encoding failure codes and readable Render UI explanations, with focused persisted-operation and UI regressions. A newly induced native render failure remains untested; do not implement this classification again from the old finding. Evidence: `artifacts/maintenance/port19-source520/native-speech-placement.json`, `/var/log/agent-rocko/operations.jsonl` for `vme-render-operation-qa-source520-speech`, `src/agent_rocko/vme_render_runtime.py` (`_execute` terminal catch), `src/agent_rocko/ui/project-workspaces.js` (Render status), and `artifacts/maintenance/port19-source523/installation.json`.

**PORT19-15 source522 Chat/Render feedback installed/native accepted, 2026-09-23.** Chat now explains a saved `provider_failed` turn as **Model run failed** with a next step, without placing `NativeCliTerminalFailure` on the visible turn card. Video Editor Render distinguishes a saved pre-plan failure from later execution/FFmpeg failures in plain language and keeps the exact failure code under a collapsed **Failure code** disclosure. Focused UI suites passed 13/13 and 59/59 plus JS syntax. A two-file guarded source refresh passed in 92.962 s with 2,872 coherent source rows, the same qualified build, 473 unchanged external packages and unchanged component state; one native relaunch reached Ready in 139.083 s. The maintenance shutdown closed the exact native runtime PID 20816 and verified zero owned resources, the port and WSL stopped; this repeats the correction to the prior unclean maintenance close path. At 1441 px, the installed saved Chat turn and failed source520 Render operation displayed the expected copy and collapsed/open diagnostic code with no page error, horizontal overflow or white content area. The first UI script used an ambiguous locator and then `innerText` on hidden disclosure content; both probe errors were corrected on the same native instance. The first accepted screenshots caught an in-flight status read; the settled screenshots and final receipt are the visual evidence. This improves presentation, but the backend still records only generic `vme.render.execution_failed` for caught pre-FFmpeg exceptions, so safe failure classification remains open. Evidence: `artifacts/maintenance/port19-source522/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-feedback-ui-settled.json,native-chat-failure-settled-1441.png,native-render-failure-settled-1441.png,native-render-failure-details-settled-1441.png}`.

**PORT19-15 additional Chat failure-copy gap, 2026-09-23.** The same native conversation also contains older failed-turn cards that still read `Turn failed` followed by raw types such as `ModelProviderError` and `ModelHarnessRuntimeError`. The provider-specific fix above affects only `provider_failed`; the remaining fallback in `ui/app.js` formats saved `errorType` directly. Keep technical codes in the saved detail view, but make the visible card explain the failure and next step without exposing an internal class name. This is a source-only next-batch UI fix, not an installed claim. Evidence: `artifacts/maintenance/port19-source522/native-chat-failure-settled-1441.png`, `src/agent_rocko/ui/app.js` (`renderConversationTurn`).

**PORT19-15 safe failure classification, workspace source pending delivery, 2026-09-23.** The Chat turn card now gives plain titles for retained `task_timeout` and `runtime_error` outcomes and a generic review/retry instruction for other unmapped codes; saved detail remains available, while the visible card no longer formats a private exception class. The VME render catch now persists distinct content-free `vme.render.preparation_failed` and `vme.render.encoding_failed` codes at its existing bounded stage boundary, retaining `persistence_indeterminate` after output commit and all explicit FFmpeg statuses. The Render UI explains these codes and still explains older generic saved failures. Focused Video Editor 59/59, saved Chat 13/13, runtime 24/24 and targeted Ruff/JS syntax pass. This is source-only; native acceptance and screenshot of the older Chat failures remain pending in the next batch. Evidence: `src/agent_rocko/{vme_render_runtime.py,ui/app.js,ui/project-workspaces.js,ui/saved-chat-activity.js}` and their focused tests.

**PORT19-15 source523 installed/native Chat feedback, 2026-09-23.** Four changed source files passed the 2,872-row staged envelope/dependency preflight. A normal shutdown with zero owned resources closed native runtime PID 8480 and freed the port/WSL distro. Guarded source refresh took 79.135 s, preserved the same qualified build, 473 external packages and component state, and one normal relaunch reached Ready in 138.990 s. The native 1441 px Chat view checked all nine loaded failed-turn cards: three **Agent run failed**, five **Task timed out**, one **Model run failed**. None of those cards exposed `ModelProviderError`, `ModelHarnessRuntimeError` or `NativeCliTerminalFailure`; the inspected screenshot has no horizontal overflow, white content area or page error. The new render failure codes have a focused persisted-operation regression and UI copy tests, but no newly induced native render failure; do not claim a weighted/native failure-classification exercise. Evidence: `artifacts/maintenance/port19-source523/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-chat-failure-ui.json,native-chat-older-failures-1441.png}`.

**PORT19-10/12/15 clip transform source gap and repair, pending delivery, 2026-09-23.** The ordinary Video Editor had no guided static clip transform form, leaving fit/position/scale/rotation/opacity/anchor/crop to JSON Studio. Its compiler also normalized donor `original` and `manual` fit values but fell through to Contain, silently enlarging and padding source media. The narrow compiler correction retains even source-space dimensions for those two modes before the existing bounded transform/crop chain. A collapsed **Clip transform** editor exposes the five common fields and an advanced size/anchor/crop disclosure, validates every donor numeric range and the opposing-crop sum, retains unknown saved metadata and aliases, guards dirty drafts against stale clip edits, and prepares a revision-checked `update_clip` through the existing preview/apply gate. The existing Clip fades disclosure is now captured during redraw. Focused fit checks passed 5/5, Video Editor UI 60/60, Ruff and JS syntax passed. This is workspace-only; guarded delivery, settled native screenshot, actual preview and source-space pixel/render qualification remain pending. Evidence: `src/agent_rocko/{vme_ffmpeg_compiler.py,ui/project-workspaces.js}` and focused tests.

**PORT19-10/12/15 clip transform installed and rendered, 2026-09-23.** The preceding source-only qualification is superseded. Guarded source524 refresh passed in 89.136 s; normal shutdown closed the exact native process, and one relaunch reached Ready in 139.182 s on the same qualified build with 473 unchanged external packages and unchanged component state. At 1441 px, the native Video Editor opened the guided form, accepted Original fit and advanced position/scale/crop inputs, prepared and previewed the exact revision-checked edit, and left the saved project at revision 15 without applying it. Inspected collapsed/open screenshots showed readable controls, no white area, horizontal overflow or page error. An independent disposable installed render of the retained 64×64 checker in a 320×180, 8-frame MP4 completed with technical validation, unchanged project revision and idle broker resources; decoded red/green pixels occupied precisely x=128..191, y=58..121, proving source-size rather than Contain behavior. The QA project was deleted. This accepts static Original fit and the native form, not every dynamic transform or donor combination. Evidence: `artifacts/maintenance/port19-source524/{installation.json,native-shutdown.json,native-start.json,native-transform-ui.json,native-transform-1441.png,native-transform-advanced-1441.png,native-original-fit-render.json,native-original-fit-pixels.json}`.

**PORT19-15 compact Video Editor layout installed/native accepted, 2026-09-23.** The source524 screenshot showed the clip inspector constrained to the left while the right project card left most of its column empty. Source525 places the project identity, revision, render hint and collapsed technical details in a short full-width row above the inspector; reading and keyboard order now match the visual order. The focused Video Editor UI suite passed 60/60 with JS syntax and diff checks. The two-file guarded refresh passed in 105.063 s with unchanged qualified build, 473 external packages and component state; exact native shutdown closed PID 14436, and one relaunch reached Ready in 133.996 s. Inspected native screenshots at 1441 and 900 px show the status row and inspector share full width without a blank right rail, white region or horizontal overflow; there were no page errors. The first QA script tried to click a desktop navigation button after resizing to 900 px, where that button is deliberately offscreen; it made no product change. The corrected same-instance probe passed both widths. Evidence: `artifacts/maintenance/port19-source525/{installation.json,native-shutdown.json,native-start.json,native-layout-final.json,native-video-layout-1441.png,native-video-layout-900.png}`.

**PORT19-04/15 reviewed-pack progress remains open, 2026-09-23.** The acquisition authority durably logs per-blob start/completion/failure, size and index, but the native Install busy panel currently shows only action, elapsed time and cancellation. The UI's permitted observability log projection strips those per-file details, while direct `OperationDebugLog.tail` scans the bounded log file from the beginning under its lock; polling that route every second would degrade acquisition and UI responsiveness. A bounded, cheap active-acquisition progress read with exact review/operation identity should expose completed files and current byte progress if this is implemented. Do not present elapsed time as a percent or repeatedly scan the durable log to simulate progress. Evidence: `src/agent_rocko/{component_pack_acquisition.py,component_application_services.py,operation_debug_log.py,observability.py,ui/app.js}`.

**PORT19-04/15 reviewed-pack progress source526 installed, 2026-09-23.** The preceding progress finding is superseded in code. The acquisition worker now keeps only its active, exact review/operation-scoped counters in a separate short-held lock: missing unique blobs and bytes, completed verified blobs/bytes, and current file bytes. The counters clear on success, cancellation or failure; no URI, path, content or guessed percentage enters the read. The Install panel polls that inexpensive read every two seconds while an approved download is active, explains cache checking, network wait, current file and verified totals, and leaves the durable operation log untouched. Routine successful local progress polls avoid synchronous audit sinks; failures still retain their evidence. A paused-mid-file concurrent acquisition test verified exact active counters, wrong-identity denial, service read, cleanup and idle H2; affected foundation checks passed 54/54, Components client 18/18, Ruff/JS syntax passed. Guarded six-file source refresh passed in 76.043 s with the same qualified build, 473 unchanged external packages and unchanged component state; normal shutdown closed the exact native process and one relaunch reached Ready in 138.922 s. The installed progress route advertises the action and returns inactive for an unrelated operation; inspected 1441 px Install screenshot has no white region, overflow or page error. A new weighted native download has **not** been run, so active UI progress is validated by the concurrent service/client tests, not claimed as a native download observation. Evidence: `artifacts/maintenance/port19-source526/{preflight.json,installation.json,native-shutdown.json,native-start.json,native-progress-read.json,native-install-progress-1441.png}`, `tests/foundation/test_component_pack_acquisition.py`, `tests/ui/components-client.test.mjs`.

**PORT19-07 AnyGPT visible-scope follow-up, 2026-09-23.** The transferred worker explicitly accepts only AnyGPT text chat and lists audio, image and video input fields as unsupported. The source492 native Image & Video selector displayed MiniCPM-O but did not show AnyGPT, because that family filters engines by advertised output modality; the existing source492 receipt establishes visible Moshi and MiniCPM-O limits, not an AnyGPT limitation in that user flow. Keep PORT19-07 open until AnyGPT's text-only scope is shown in an appropriate manual catalog/workflow or multimodal behavior is qualified. Do not infer that omission from the visual selector is a sufficient explanation to the user. Evidence: `src/agent_rocko/omni_private_worker.py`, `src/agent_rocko/ui/creative-workspaces.js`, `artifacts/maintenance/port19-source492/native-omni-limit-check.json`.

**PORT19-07/12 AnyGPT manual text path, source528 installed/native accepted, 2026-09-23.** The source526 catalog inspection confirmed AnyGPT was visible in Models > Engines but its text-only limitation was not explained there, and both Create modality selectors excluded its exact `text`-only Chat contract. Source527 added a Specialist Text route reusing the existing Omni schema, worker load, preflight, operation and cancellation controls; the optional-component description edits were withdrawn because that catalog is image-bound and a source refresh correctly forbids changing it. The first native source527 probe exposed an omitted `text` entry in the lazy renderer method list and showed a reserved fallback, with screenshot retained. Source528 corrected that one-line registration. Its one-file guarded refresh passed in 78.363 s with 2,872 coherent source rows, unchanged qualified build, 473 unchanged external packages and unchanged component state; exact native shutdown closed PID 16640 and one relaunch reached Ready in 139.964 s. The native Create > Specialist Text form now displays AnyGPT, its Chat operation, no-worker/setup-needed state, the explicit text-only/audio-image-video limit, schema controls and Check request/Run text actions. Inspected 1441 and 900 px screenshots show no white region, horizontal overflow or page error; the form and result panels stack at 900 px. No AnyGPT model pack was installed or inference run, so weighted usability and PORT19-06/07 stay open. Focused creative UI checks passed 14/14, optional-component catalog checks 12/12, JS syntax and catalog identity passed. New minor PORT19-15 copy debt from the screenshot: the shared count chip says `1 ENGINES`, and the Create overview sentence omits text; correct these in the next material UI batch. Evidence: `artifacts/maintenance/port19-source526/native-anygpt-visibility-filtered.json`, `artifacts/maintenance/port19-source527/native-text-diagnostic.{json,png}`, `artifacts/maintenance/port19-source528/{preflight.json,installation.json,native-shutdown.json,native-start.json,native-text-workspace.json,native-specialist-text-1441.png,native-specialist-text-900.png}`.

**PORT19-28 source527/528 startup timing without another restart, 2026-09-23.** Reusing the two required delivery launches and the guardian's existing operation log, source527 spent 68.911 s from launcher request to `guardian.runtime.started`, then 62.236 s until `guardian.runtime.ready`; source528 spent 72.462 s and 61.746 s respectively. Total reported Ready times were 138.986 s and 139.964 s. Thus the cost is divided almost evenly before and after native runtime spawn; UI probes and the one-file source fix did not create an abnormal slower start. The pre-spawn segment includes installed WSL-generation checks and runtime-envelope verification, but those calls lack step timestamps, so this evidence does **not** identify which call dominates. Do not bypass those integrity checks on inference. Next material startup instrumentation should time the existing boundaries in one normal launch, then optimize only a measured bottleneck. Evidence: `artifacts/maintenance/port19-source527/native-start.json`, `artifacts/maintenance/port19-source528/native-start.json`, `guardian-state/operations.jsonl` (last two start/ready pairs), `native/windows_guardian/src/main.rs` (`ensure_wsl_generation`, `verify_runtime_envelope`).

**PORT19-15 Speech terminal feedback source529 installed/native accepted, 2026-09-23.** The previously observed failed Chatterbox job left the browser's older submit/model-action notices prominent after navigating away from Speech. Source529 retains only the last submitted Speech operation ID and terminal state as a bounded browser pointer; the backend operation/job record remains authoritative. The ID is saved before the effect for lost-response recovery, terminal state is updated by the existing status watcher or an explicit status read, and a restored terminal state causes no background gateway polling or model load. The linked **Latest speech operation** banner now appears above every Speech local tab, including Runtime while the gateway is idle, with a visibly failed state and **Open operation** action. If no speech model is available, Synthesize also preserves that saved result instead of hiding it. It does not claim the previous submission succeeded when a saved request has no checked status. The source batch also corrects the observed `1 ENGINES` count and adds text to Create's overview. The two-file guarded refresh passed in 75.395 s with 2,872 coherent source rows, unchanged qualified build, 473 unchanged external packages/component state, clean exact native shutdown of PID 17668 and a 139.512 s Ready relaunch. Focused creative UI checks passed 27/27 and JS syntax passed. The native acceptance temporarily injected the already documented failed Chatterbox operation ID/status into browser storage, visited Speech > Runtime at 1441/900 px, then restored the prior storage and route. Inspected screenshots show the linked failure banner, no white area, overflow or page error; `/health` reported the TTS gateway stopped before and after. This verifies presentation/recovery, **not** a new live synthesis failure or a fresh backend status query. The old global notice may still describe an earlier action outside Speech; broader cross-workspace incident presentation remains PORT19-15 Verify. Evidence: `artifacts/maintenance/port19-source529/{preflight.json,installation.json,native-shutdown.json,native-start.json,native-speech-feedback.json,native-speech-failure-1441.png,native-speech-failure-900.png}`, `tests/ui/creative-operation-feedback.test.mjs`, earlier `artifacts/maintenance/port19-image498/native-chatterbox-generate.json`.

**PORT19-18 native Load default accepted in source530, 2026-09-23.** The settled source529 Models > Load screen offered qualified installed Buun, stock llama.cpp and stock CUDA, but first selected partial vLLM. Source530 starts on the qualified installed stock preset and falls back to the first qualified installed choice only when a saved preset disappears; it preserves an explicit vLLM selection through a placement refresh. The focused model UI suite passed 41/41. A one-file guarded source refresh passed in 81.888 s with 2,872 coherent source rows, the same qualified build, 473 unchanged external packages and unchanged component state; exact native shutdown closed PID 15844 and one relaunch reached Ready in 139.112 s. A settled native 1441 px Models > Load read verified the served UI hash and selected `local.llama-cpp-stock`, with no Catalog Changed warning, page error, horizontal overflow or unused white region in the inspected screenshot. The first source529 loading-skeleton capture is excluded from catalog conclusions. No model was loaded. Broader Buun/LM Studio controls and weighted placement remain PORT19-18 Verify. Evidence: `artifacts/maintenance/port19-source529/native-load-settled.json`, `artifacts/maintenance/port19-source530/{preflight.json,installation.json,native-shutdown.json,native-start.json,native-load-final.json,native-model-load-final-1441.png}`, `tests/ui/model-workspaces.test.mjs`.

**PORT19-10/11 animated chromatic donor path accepted in source531, 2026-09-23.** The donor renders `chromatic_aberration.strength`, `.offset` and `.angle` keyframes, while AR previously rejected all three despite supporting the static effect and a beat color-split target. Source531 adds bounded, exact-effect-ID curves to the existing Video Editor animation form; its compiler uses frame-sampled channel shifts only for an animated effect, preserving the faster static `rgbashift` path. Unlike the donor's dynamic filter, the AR animation retains the user's wrap and jitter controls. Incoming transition pre-roll freezes these added curves at local time zero. One four-frame FFmpeg test visibly separated shifted and jitter-gated frames with all three curves, wrap and jitter; the complete compiler suite passed 276/276, Video Editor UI 61/61, Ruff and JS syntax passed. The two-file staged source and dependency preflight accepted 2,872 coherent rows. A clean normal shutdown closed exact PID 7224 with zero owned resources; guarded refresh took 86.787 s and left the qualified build, 473 external packages and component state unchanged. One native relaunch reached Ready in 146.042 s. At 1441 px, the installed Video Editor served the frozen JS hash, exposed Split pixels/Strength/Angle choices, prepared a 90-degree curve without changing saved project revision 15, and produced an inspected screenshot with no page error, horizontal overflow or white content area. No installed weighted render of this particular curve was submitted; the real FFmpeg pixel test ran against source. Remaining effect curves and broader Video Editor parity remain PORT19-10/11 open or Verify. Evidence: `artifacts/maintenance/port19-source531/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-chromatic-ui.json,native-chromatic-controls-1441.png}`, `tests/foundation/test_vme_ffmpeg_compiler.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-28 30-hour time-use flash audit, 2026-09-23.** The prior measured image500/503 build, qualification and retained-state activation receipts account for 4 h 30 m 55 s; they do not explain the full wall-clock stretch. In source509-531, 21 accepted guarded source refreshes total 1,719.864 s, and their 21 required normal Ready launches total 2,898.931 s: 76 m 58.795 s combined, approximately 3 m 40 s per narrow delivery. This confirms that many small installed batches materially add delay. QA rework included loading-skeleton captures, locator/response-shape mistakes and the source531 test fixture's jitter/draft assumptions; those are test errors, not newly discovered product failures. The operating adjustment is to batch related source edits before one guarded delivery, wait for settled UI once, use a real behavior test plus focused affected suites, and avoid extra builds or repeated native launches without a changed boundary. Keep integrity, retained-state and dependency guards. These receipts cannot apportion every remaining hour to model reasoning, manual review or external waits, so no exact total-work efficiency percentage is claimed.

**PORT19-10/11 strobe and zoom strength source532 installed/native accepted, 2026-09-23.** Source532 adds the donor's exact `strobe.strength` and `zoom_blur.strength` curves to the bounded effect editor and compiler. Strobe's default flash peak now follows its validated curve at frame time, while an explicitly saved peak stays fixed; zoom strength changes frame-sampled zoom and gates its blur. Existing static effect paths remain unchanged. Four-frame FFmpeg tests showed a real change for each and an idle first half; the full compiler suite passed 278/278, Video Editor UI 62/62, Ruff and JS syntax passed. Two changed files passed the 2,872-row staged dependency preflight; a clean shutdown closed exact PID 8880 with zero owned resources, guarded refresh took 84.116 s with 473 external packages and component state unchanged, and the one normal relaunch reached Ready in 138.919 s. Installed native UI inspection saw both Strength selectors, prepared an exact `zoom_blur.strength` command without changing the named QA project's revision 15, and inspected the 1441 px screenshot with no white content area, page error or horizontal overflow. The first two native probe attempts timed out because the probe tried to select a second effect after preparing the first had switched to Command; the corrected same-instance probe inspected both before one preparation and passed. Neither failed probe changed project data. No separate installed weighted render was submitted; source FFmpeg pixel tests establish the effect. Broader effect animation and Video Editor parity remain open. Evidence: `artifacts/maintenance/port19-source532/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-strength-ui-accepted.json,native-strength-controls-1441.png}`, `tests/foundation/test_vme_ffmpeg_compiler.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-10 keyframe registry/runtime distinction, 2026-09-23.** The donor registry declares 50 keyframe names, but its renderer explicitly reads only strobe rate, chromatic offset/angle, zoom-blur zoom and glow intensity as effect-parameter curves, plus type-specific generic strength expressions. The registry's `vignette.radius`, four transform crop edges and several other effect strength names are not evidence of animated pixels merely because they normalize. Current source532 AR supports 31 registry names including its separate two background curves, leaving 19 raw names; that number is an investigation inventory, not 19 confirmed donor-rendering gaps. Source inspection narrows the material generic-strength candidates to camera push/shake and glow; AR already handles strobe, chromatic, vignette, grade, zoom blur and light flash. Keep static parameter control and beat-pulse parity separate from keyframe claims. Evidence: `config/product/donor-source/vme-backend/{bridge_anim.py,bridge_tools.py}`, `src/agent_rocko/vme_ffmpeg_compiler.py`.

**PORT19-10/11 camera and glow strength source533 installed/native accepted, 2026-09-23.** The donor renderer consumes `camera_push_in.strength`, `camera_push_out.strength`, `camera_shake.strength` and `glow.strength` as per-frame values. Source533 adds those four bounded, exact-effect-ID curves to the Video Editor animation form and compiler. Animated camera shake returns to an uncropped identity frame at zero; push in/out follow the donor's strength-driven zoom direction; glow animates its brightness/contrast and gates saved blur/tint, while static branches stay unchanged. Six real four-frame FFmpeg cases (including prior strobe/zoom) passed after using a camera-specific pixel threshold appropriate to the 32x32 fixture; the complete compiler suite passed 282/282, Video Editor UI 62/62, Ruff and JS syntax passed. The guarded source-only refresh accepted 2,872 coherent rows, cleanly shut down exact native PID 3844 with no owned resources, installed in 80.588 s with unchanged 473 external packages/component state, and reached Ready after one normal launch in 138.956 s. Installed native UI at 1441 px served the frozen JS hash, exposed all four Strength controls and prepared an exact `camera_shake.strength` command without changing saved QA project revision 15. The inspected screenshot showed no white content area, page error or horizontal overflow. No separate installed weighted render was submitted; source FFmpeg pixel tests establish the effect. This closes these four rendered donor generic-strength curves, not broader Video Editor parity. Evidence: `artifacts/maintenance/port19-source533/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-strength-ui.json,native-camera-strength-1441.png}`, `tests/foundation/test_vme_ffmpeg_compiler.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-10 source533 installed camera render, 2026-09-23.** One disposable native render exercised `camera_shake.strength` through the installed project, render analysis, resource reservation, FFmpeg execution and artifact path. The 320x180, 8 fps, 16-frame MP4 passed technical validation with one video stream and returned `sha256:3dc69424df3640a0901a03dab33d0f0d51f0fdcb9f2cd422a65ea7608dc683d6`. Decoded pixel difference between two held-zero frames was 1,852 channel units versus 2,858,513 between two active-shake frames. The disposable project was deleted, its render did not advance another project's revision, and broker resources were idle. This is one representative installed dynamic-camera path, not every camera/glow variant. Evidence: `artifacts/maintenance/port19-source533/{native-camera-render.json,native-camera-pixels.json}`.

**PORT19-10 donor keyframe inventory correction, 2026-09-23.** The earlier source532 registry note correctly warned that declaration alone is not rendered behavior, but narrowed the actual generic-strength consumers too far. Donor `_effect_with_keyframes` injects a strength expression for every matching effect; `blur`, `grain`, `pixelate`, `glitch`, `vhs_damage`, `rgb_jitter` and `echo_trails` then consume it as a per-frame enable gate while retaining peak severity. Source533 AR still rejects those seven exact Strength keyframe names, even though its separate manual beat paths cover their pulses. `scanlines.line_opacity`, `vignette.radius`, camera amount and transform crop entries remain declarations or beat-specific paths, not proven donor keyframe pixels. Port and pixel-check the six stateless/filter-gated effects as one bounded batch; treat temporal `echo_trails` separately because its frame memory and ghost mode affect timing. Do not mark all donor animation complete from the 31/50 registry count. Evidence: `config/product/donor-source/vme-backend/{bridge_anim.py,bridge_tools.py}` (`_effect_with_keyframes`, `_video_effect_chain`), `src/agent_rocko/vme_ffmpeg_compiler.py`.

**PORT19-10/11 gate-only donor Strength curves source534 installed/native accepted, 2026-09-23.** Donor source inspection confirmed seven formerly rejected keyframe names do affect pixels by gating peak-severity filters: `blur`, `grain`, `pixelate`, `glitch`, `vhs_damage`, `rgb_jitter` and `echo_trails`. Source534 adds bounded exact-effect-ID Strength controls and per-frame gates while leaving the existing static filter paths unchanged. Echo Trails uses the keyframe peak for both its filter and retained-frame RAM reservation, including a saved base Strength of zero. Six four-frame FFmpeg checks showed idle then changed pixels; a moving-video test for Echo Trails mix, ghost and darken modes kept 20 frames, reserved seven/nine/eight frames respectively, stayed close to plain footage before the curve and changed it afterward. Affected compiler, beat and UI suites passed 288/288, 16/16 and 62/62, with Ruff and JS syntax clean. Guarded source-only delivery accepted 2,872 coherent rows, cleanly shut down exact native PID 4792 with zero owned resources, installed in 88.601 s with the same qualified build, 473 unchanged external packages/component state, and reached Ready after one normal relaunch in 139.021 s. One settled 1441 px native Video Editor pass inspected all seven selectors, prepared an exact `echo_trails.strength` edit without applying it or changing saved revision 15, and inspected a screenshot with no page error, horizontal overflow or white content area. One disposable installed Grain Strength render produced a technically valid 16-frame MP4 (`sha256:532782bdedf57b1fb42b22146943040c368c1770697d0e018a4249c51468ffcd`); decoded idle-frame change was 3,828 channel units versus 253,754 in the active portion. Its QA project was deleted and broker resources were idle. This checks one representative installed gated effect; source FFmpeg checks cover the other six. Eight declared donor keyframe names remain unbound (`vignette.radius`, `scanlines.line_opacity`, two camera amount targets and four transform crop edges); source inspection shows those names are beat/static paths rather than actual donor keyframe consumers. Broader Video Editor parity remains open. Evidence: `artifacts/maintenance/port19-source534/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-gated-strength-ui.json,native-gated-strength-1441.png,native-grain-render.json,native-grain-pixels.json}`, `tests/foundation/{test_vme_ffmpeg_compiler.py,test_vme_beat_effect_pixels.py}`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-10 keyed beat composition, source-only, 2026-09-23.** The installed source534 rejects every beat expression on a keyed clip even though its qualified compositor already applies dynamic opacity and position after the key mask. A bounded source change admits only `opacity`, `transform.opacity`, `transform.x` and `transform.y` beat targets; geometry, effect, blend and transition gates stay in force. A four-frame real FFmpeg render of a keyed red subject over blue with beat-driven opacity and horizontal movement showed the subject appear in its shifted position while the keyed background stayed blue. The same test rejects beat-driven scale, and the affected key-color/compile cases passed 23/23 with Ruff clean. A separate candidate attempt to admit keyed fade-to-black exposed incorrect pixels: the first frame became transparent and revealed the blue lower layer. That candidate was withdrawn and the fade-to-color gate remains; an alpha-safe implementation needs its own qualified compositor path. This change has **not** yet been installed or native UI accepted. Evidence: `src/agent_rocko/vme_ffmpeg_compiler.py`, `tests/foundation/test_vme_key_color_modes.py`.

**PORT19-10/15 keyed beat controls source535 installed/native accepted, 2026-09-23.** The preceding source-only keyed-beat finding is superseded for the admitted four targets. Source535 limits a keyed clip's beat expressions and manual UI to `opacity`, `transform.opacity`, `transform.x` and `transform.y`; keyed presets and unsafe effect/geometry targets remain unavailable, while previously saved unsupported bindings are preserved. A real four-frame FFmpeg pixel test showed beat-driven opacity and horizontal movement of a keyed subject over a stable lower layer, and rejected beat-driven scale. The affected key-color/compiler cases passed 23/23, Video Editor UI 63/63, Ruff and JS syntax passed. The two-file guarded preflight accepted 2,872 rows; clean native shutdown closed PID 7564 with idle owned resources, source refresh took 78.640 s with the same qualified build, 473 unchanged external packages/component state, and one normal relaunch reached Ready in 145.981 s. The installed native WebView served the frozen JS hash, offered exactly four keyed beat targets and no unsafe presets, prepared `transform.x` without changing project revision 3, and deleted its disposable QA project; broker resources were idle. The inspected 1441 px screenshot shows a full-width dark Video Editor with the keyed guidance in view, no white content region, overflow or page error. The first QA probe used an ambiguous locator matching both background and clip beat panels; it changed no project content, and a corrected same-instance probe passed. Keyed fade-to-color, non-normal blend and transitions remain gated; the failed source-only fade-to-black pixel attempt documented above explains why the fade gate stays. Evidence: `artifacts/maintenance/port19-source535/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-keyed-beat-ui.json,native-keyed-beat-1441.png}`, `tests/foundation/test_vme_key_color_modes.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-15 Chat/Canvas native layout accepted, 2026-09-23.** With installed source535 still Ready, a native WebView pass opened the optional Canvas beside Rocko chat at 1441 px: the conversation measured 703 px, Canvas 440 px, and document width exactly matched the 1441 px viewport. The separator's keyboard ArrowLeft increased Canvas to 460 px. At a 900 px viewport the Canvas switched to a focused 844 px panel with the conversation inert, document width exactly 900 px, and no page errors. Inspected screenshots show full-width dark content without an unused white area; the split leaves chat and its composer readable. The prior route, viewport and stored pane width were restored. The chosen saved audio artifact's inline preview transitioned from loading to a media control during this layout pass, but playback/metadata and Canvas browser automation were not exercised and remain outside this receipt. Evidence: `artifacts/maintenance/port19-source535/{native-chat-canvas-layout.py,native-chat-canvas-layout.json,native-chat-canvas-wide-1441.png,native-chat-canvas-focused-900.png}`.

**PORT19-10/15 keyed detection case alignment, pending source, 2026-09-23.** After source535 delivery, a targeted comparison found the new beat editor tested `effect.type` case-sensitively while the compiler and existing color-key inspector accept case-insensitive saved types. Workspace source now recognizes an inherited `KEY_COLOR` effect and keeps the same four-target UI gate; a focused UI regression case uses that exact inherited spelling. This correction is not in installed source535 and needs the next coherent source delivery; do not infer native acceptance from the source535 lowercase fixture. Evidence: `src/agent_rocko/ui/project-workspaces.js`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-15 wide Chat expansion accepted, 2026-09-23.** An additional native 2200 px whole-window capture addresses the user's original centered/narrow-chat screenshot directly: the Chat conversation panel and Canvas stage both measured 1,912 px inside the available content area; document and viewport widths were both 2,200 px. The inspected image shows chat, transcript and composer using the full column rather than a narrow centered card, with no horizontal overflow or white unused region. This was a layout read only; the screenshot's existing failed-turn `Checking result` state was asynchronous and is not claimed as terminal-feedback acceptance. The prior route and viewport were restored. Evidence: `artifacts/maintenance/port19-source535/{native-chat-wide-2200.json,native-chat-wide-2200.png}`.

**PORT19-15 transient Chat status clarified, 2026-09-23.** The wide Chat layout screenshot's `Checking result`/`Team status unconfirmed` state settled in the same native instance without an action or retry. A single 12-second follow-up read showed `Rocko / READY / Refresh / Canvas` and no unconfirmed banner. No product defect or new implementation task is inferred from that transient capture. Evidence: `artifacts/maintenance/port19-source535/native-chat-settled-status.json`.

**PORT19-18 loader-control boundary, 2026-09-23.** A targeted comparison of the retained TQ llama.cpp form (`lc-*` controls) with AR Models > Load found the core typed CPU/all/custom GPU offload, GPU placement/split, context/slots, K/V cache, flash attention, threads/batch, template/reasoning and private port controls already present. TQ also exposes an MMProj path, server-level temperature/top-p/top-k/min-p defaults and raw Extra Flags; AR's closed launch contract intentionally excludes arbitrary paths/flags and sampling defaults, while its Playground request currently exposes only temperature. This is a real user-control disposition to resolve under PORT19-18, not evidence that the qualified Buun/stock load baseline is broken. Do not copy TQ's raw flag/path fields into AR without typed artifact identity, route support and request semantics. Evidence: `E:/linux/template/app/apps/TQ_Server/ui.html` llama.cpp form, `src/agent_rocko/ui/model-workspaces.js` Load and Playground forms, `src/agent_rocko/model_provider.py`.

**PORT19-15/26 Canvas browser observation, 2026-09-23.** The current Rocko side Canvas has one saved node, `Qualified VME audio`, and no browser node. A read-only native selector inventory therefore cannot prove the browser panel or web automation side by side, despite the implemented browser-panel UI code. No user Canvas node was created or changed for this check; live browser-node acceptance remains open. Evidence: `artifacts/maintenance/port19-source535/native-canvas-browser-inventory.json`, `src/agent_rocko/ui/canvas-workspace.js`.

**PORT19-10/15 inherited key spelling source536 installed/native accepted, 2026-09-24.** The pending source-only UI case alignment is superseded. The Video Editor now recognizes active inherited `KEY_COLOR` with the same case-insensitive rule as its compiler and existing Color key inspector. The focused Video Editor suite passed 63/63 with JS syntax clean; the one-file guarded source preflight accepted 2,872 rows. Clean native shutdown closed PID 8088 with idle resources, refresh took 81.100 s with 473 unchanged external packages/component state, and one normal relaunch reached Ready in 138.889 s on the same qualified build. A disposable native project with an inherited uppercase key exposed exactly the four admitted beat targets and no presets, prepared `transform.x` without changing revision 3, then was deleted; broker resources were idle. The inspected 1441 px screenshot has no white region, horizontal overflow or page error. This corrects UI/compiler alignment; it does not broaden keyed fades, blend modes or transitions. Evidence: `artifacts/maintenance/port19-source536/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-keyed-beat-ui.json,native-keyed-beat-1441.png}`.

**PORT19-04/15/26 native Canvas browser blocker, 2026-09-24.** A read-only first-party `/browser/actions` status call on installed source536 returned 503 `capability.unavailable`: optional Playwright/Camoufox execution or global H2 browser governance is unavailable. The Linux runtime has no `playwright`, `camoufox` or `browserforge` Python module, and the product marks `tools.browser-control` default-uninstalled with pending AR qualification and no bundled browser executable. Thus the Chat-side Canvas layout works, but its URL-node Browser controls cannot yet provide live automation in this installed image. This is a concrete optional-component activation/qualification gap, not evidence of a broken Canvas layout or permission to fetch unreviewed raw flags. No browser session or user Canvas node was created. Evidence: installed first-party status response, `config/product/optional-components.json` (`tools.browser-control`, `python.browser-control`), `src/agent_rocko/browser_control.py` and current Linux package probe.

**PORT19-23 native saved-history recall, 2026-09-24.** Installed source536 Chat > Context searched the retained archive for `BUUN`, showed 12 hits on the first page, and opened an exact saved message of 531 characters. The inspected 1441 px native screenshot shows the archived message in a readable full-width panel with no white content region, horizontal overflow, or page error. The route and viewport were restored. This accepts UI search and reopening of retained history; it does not prove automatic semantic ranking, parent/federated recall, or that opening a hit adds it to a model's bounded working context (the UI explicitly says it does not). Evidence: `artifacts/maintenance/port19-source536/{native-history-recall.json,native-history-recall-1441.png}` and `src/agent_rocko/ui/orchestrator-workspaces.js`.

**PORT19-10/15 keyed color-fade source candidate, 2026-09-24.** The installed source536 still rejects keyed Fade black/white endpoints. A candidate now changes only RGB through a bounded FFmpeg filter while retaining the existing key alpha, and exposes those two choices in the clip Fade inspector. Four real FFmpeg cases (black/white at both endpoints) keep the lower blue layer visible and show the intended keyed-subject colors; the key-color suite passed 25/25, affected compiler suite 288/288, Video Editor UI 63/63, Ruff and JS syntax. An initial use of FFmpeg's ordinary black fade failed the pixel check by revealing the blue lower layer through the subject; it was replaced before delivery. This is source-only until guarded install and native UI acceptance. Non-normal blend and paired transitions remain gated. Evidence: `src/agent_rocko/vme_ffmpeg_compiler.py`, `src/agent_rocko/ui/project-workspaces.js`, `tests/foundation/test_vme_key_color_modes.py`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-10/15 keyed color-fade source537 installed/native accepted, 2026-09-24.** The preceding source candidate is superseded. The two-file staged preflight accepted 2,872 source rows without a dependency change. Clean shutdown closed exact native PID 26116 with zero owned resources; guarded refresh took 78.521 s with 473 external packages and component state unchanged, and one normal launch reached Ready in 140.276 s on the same qualified build. In a disposable native project with inherited uppercase `KEY_COLOR`, the installed WebView served the frozen JS hash, exposed Cut/Fade/Fade black/Fade white, and prepared exact black-in/white-out endpoints without changing revision 3. The screenshot was inspected at 1441 px: readable dark UI, no white region or horizontal overflow, and no page error. The QA runner's instantaneous post-delete resource-idle assertion raced a short-lived owned activity, so its raw receipt remains `accepted=false`; a settled read-only reconciliation found the project absent (404) and all broker activity/process/cleanup counts zero, and accepts the UI behavior without repeating the native run. Source FFmpeg pixel tests establish the rendered keyed color and preserved lower layer. Paired transitions and non-normal blend remain gated. Evidence: `artifacts/maintenance/port19-source537/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-keyed-fade-ui.json,native-keyed-fade-acceptance.json,native-keyed-fades-1441.png}`.

**PORT19-28 startup and CLI update observation, 2026-09-24.** Source537's one necessary launch took 140.276 s from launcher start to Ready. The guardian started the native runtime about 70.9 s after launcher creation; WSL shells appeared with that runtime, and the current distro's measured composition reached its listener in about 13.0 s after beginning around 07:30:51 UTC. Roughly 50.8 s between runtime/WSL creation and composition remains unattributed; no extra restart or cold-start code change is justified by this observation. The separately owned automatic Grok CLI update completed, while Codex CLI update failed during verified package extraction with `ValueError: unsafe or duplicate CLI package member`; the working Codex version remained available. This is a concrete dynamic-update bug to diagnose from the retained exact archive, not evidence that startup waited on the updater (both ran after listener startup). Evidence: `artifacts/maintenance/port19-source537/native-start.json`, `guardian-state/operations.jsonl`, current-instance `/var/log/agent-rocko/operations.jsonl`, and the retained Codex updater log under `/var/log/agent-rocko/components/automatic-cli/cli.codex/`.

**PORT19-28 automatic Codex CLI package bound closed in source538, 2026-09-24.** The source537 automatic update downloaded an official Codex `rust-v0.156.1` package with a verified 145,976,992-byte SHA-256 receipt, then failed at `unsafe or duplicate CLI package member`. Read-only archive inspection showed 54 canonical, unique supported tar members: 44 regular files and 10 directories, totaling 386,907,365 extracted bytes. The actual failure was the updater/component lock's 32-payload bound, not traversal, duplicate names, or a bad download. Source538 raises the shared bounded payload maximum and matching schema to 64, updates the API manifest and dependent evidence digest, and keeps all per-member path/type/mode/byte checks and the 64-tar-member ceiling. Linux updater/component tests passed 37/37, contract/packaging checks 29/29, Ruff passed; the exact retained package extracted and passed a `codex-cli 0.156.1` version probe from a disposable non-`/tmp` home. A `/tmp` probe attempt had emitted Codex's temporary-home PATH-alias warning on stderr; that test-path artifact did not represent the installed updater's state path. Six-file source preflight accepted 2,872 rows without a dependency change; clean native shutdown found zero owned work, offline refresh took 80.347 s with 473 external packages and component state unchanged, and one normal relaunch reached Ready in 138.893 s on the same qualified build. Its automatic Codex update is `updated` with active version 0.156.1 and 44 payloads; Grok is `current` at 1.0.41. The previous Codex release was retained. This closes the observed package-bound failure, not a claim that every future release under arbitrary layout remains supported. Evidence: `artifacts/maintenance/port19-cli-update/{archive-members.json,verify-source-extraction.py}`, `artifacts/maintenance/port19-source538/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,inspect-cli-updates.py}`, `tests/foundation/test_native_cli_automatic_updates.py`.

**PORT19-07/10/12/15 native UI correction source539, 2026-09-24.** The guided Video Editor's Add Transition template previously drafted `crossfade`, which is absent from the installed 22-type render contract, so its default could not be applied. Source539 uses the qualified `fade` type, offers the exact 22 named choices instead of free text for add/update, and preserves an unsupported saved type visibly until the user changes it. The Create > Image & Video form now explains MiniCPM-o's current video-input limit; AnyGPT's text-only notice and Moshi's unsupported operation were already native-observed. Focused UI tests passed 78/78, including equality of transition choices with the canonical render contract, and both JS syntax checks passed. The two-file guarded preflight accepted 2,872 rows; clean native shutdown found zero owned work, source refresh took 91.993 s with 473 external packages and component state unchanged, and the normal relaunch reached Ready in 138.938 s on the same qualified build. Native WebView readback verified both served JS hashes, MiniCPM-o's visible notice at 1441 and 900 px, all 22 transition choices and a `fade` draft, no page errors or horizontal overflow, and zero broker resources after the disposable project was deleted. Inspected screenshots show readable full-width dark controls at both widths. The first QA run used a missing accessible label locator; two runs then read a stale externally-created project directory, so the final check created the disposable project through the native form and passed in one 9-second run; these were QA-script issues, not a product defect or additional build. This accepts control/default coherence, not a rendered paired transition or weighted MiniCPM-o/Moshi inference. Evidence: `artifacts/maintenance/port19-source539/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-ui-check.json,native-minicpm-limit-1441.png,native-minicpm-limit-900.png,native-transition-controls-1441.png,native-transition-controls-900.png}`, `tests/ui/project-workspaces.test.mjs`.

**PORT19-15 Omni check/load feedback source540 installed, 2026-09-24.** The visual Omni form previously enabled Create media after any successful dry run, even when the exact plan reported `worker_loaded=false` or `runtime_ready=false`; a subsequent Generate would predictably fail. The installed form now requires an exact planned result with a loaded worker/runtime, blocks stale programmatic activation, and tells the user to load the engine and check again. Chat and Speech operations use matching action labels, the visual heading no longer promises every selected engine can generate both images and video, and Moshi's unsupported live-audio reason is in plain language. One focused regression checks the unloaded-worker case; the creative UI suite passed 14/14, JS syntax and Python compilation passed. Guarded source-only preflight accepted 2,872 rows; clean native shutdown had zero owned work, offline refresh took 97.218 s with the same qualified build, 473 unchanged external packages and unchanged component state, and one normal launch reached Ready in 140.613 s. Native WebView served the frozen JS hash; MiniCPM-o Chat remained disabled with no installed worker at 1441 and 900 px, its video-input limit was visible, and settled screenshots show no white area, horizontal overflow or page error. No model was loaded or generation attempted. A first screenshot caught the normal schema-loading state; the same instance was re-read after schema settlement without another install or launch. The 900 px form still exposes a raw `Model Params` JSON field and technical RESULT copy; retain this as a PORT19-15 progressive-disclosure/copy finding, not a claim that a model-specific schema exists. Evidence: `artifacts/maintenance/port19-source540/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-omni-ui.json,native-omni-chat-900.png,native-omni-chat-control-900.png,native-omni-chat-1441.png,native-omni-chat-control-1441.png}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-28 installed automatic-CLI UI readback, 2026-09-24.** On source539, Settings > System displayed Codex CLI 0.156.1 and Grok CLI 1.0.41 as current with last-confirmed times and background-update explanation. The inspected 1441 px native screenshot had no white area, overflow or page errors. This closes the observed source537 Codex update failure together with source538's archive-bound repair, without claiming a controlled cold-start latency fix. Evidence: `artifacts/maintenance/port19-source539/{native-cli-status-ui.json,native-cli-updates-1441.png}`.

**PORT19-18 local sampling source541 installed, 2026-09-24.** The TQ donor exposes temperature/top-p/top-k/min-p at llama launch while AR's direct Playground had only temperature. Source541 adds optional per-request Top-P, Top-K and Min-P for Rocko-owned local fleet routes; blank fields preserve engine defaults, exact request identity and preview include specified values, and the server rejects the controls on non-fleet routes before inference. The fields are behind a collapsed Local sampling section and are absent for the current CLI/OpenRouter/LM Studio routes. This is per-request control, **not** TQ-equivalent server launch defaults, MMProj artifact binding, or proof of a weighted local model call. The controls follow the pinned [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/b10621/tools/server/README.md?plain=1) and [vLLM sampling](https://docs.vllm.ai/en/v0.28.0/api/vllm/sampling_params/) contracts. Focused UI passed 42/42; backend request/context/fleet tests passed 67/67, with the affected service test rerun 7/7 after the final route-ownership guard. Guarded preflight accepted 2,872 source rows; clean native shutdown found zero owned resources, offline source refresh took 93.601 s with the same qualified build, 473 unchanged external packages and unchanged component state, and one normal relaunch reached Ready in 140.947 s. The native Playground served the frozen JS hash at 1441 and 900 px, retained direct-request review with no page errors, horizontal overflow or unused white area in inspected screenshots. Its catalog currently has no local fleet route, so the installed UI check proves correct absence on nonlocal routes; the conditional local form and exact payload are covered by the focused UI test. Broader PORT19-18 remains Verify. Evidence: `artifacts/maintenance/port19-source541/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-playground.json,native-playground-1441.png,native-playground-900.png}`, `tests/foundation/test_model_request_context.py`, `tests/foundation/test_harness_application_services.py`, `tests/ui/model-workspaces.test.mjs`.

**PORT19-15 Omni request readability source542 installed, 2026-09-24.** The source540 narrow screenshot exposed MiniCPM-o's raw optional `Model Params` JSON before its text input, with an idle sidebar headed only `RESULT`. Source542 places the primary text/prompt before optional fields, keeps optional `model_params` editable under **Advanced model settings** with a default explanation, and labels the sidebar **Request & status**. A completed dry run now shows plain readiness/load feedback while retaining its exact response behind **Check details**; other action responses remain visible. The focused creative UI suite passed 15/15, including a changed JSON value reaching the exact dry-run request and disclosure state surviving redraw. A one-file staged preflight accepted 2,872 rows; exact idle shutdown, 97.231 s source refresh and 145.981 s Ready relaunch kept the qualified build, 473 external packages and component state unchanged. Native 1441/900 px screenshots and a scrolled 900 px disclosure screenshot show the text field first, collapsed-by-default JSON, the opened editable field, no page errors, horizontal overflow or white region. No Omni worker was loaded or inference invoked. Broader PORT19-15/06 remains Verify/Open. Evidence: `artifacts/maintenance/port19-source542/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-omni-form.json,native-omni-form-1441.png,native-omni-form-900.png,native-omni-advanced-field-900.png}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-01 historical-gap grouping, 2026-09-24.** The 2026-09-19 412-item donor snapshot is still a historical semantic inventory, not a current executable completion percentage. Of its 160 TQ tool records marked missing or partial, 70 repeat the absent account/vault and typed GitHub/mail/Discord/Telegram/X connector boundary, 12 name advanced browser operations absent from the current six-action driver, and 11 name richer browser extraction/plan/snapshot/tab behavior. These recurring groups explain much of the old count; they do not justify blindly porting donor aliases. AR does have separately named searchable conversation/execution and capsule-memory authorities, so the nine donor knowledge/block/episode namespace gaps need semantic readback against those current authorities before any count changes. Installed browser control remains unavailable as recorded under PORT19-04/15/26. PORT19-01 stays Open; no new current total or successful browser execution is claimed. Evidence: `config/product/harness-library/full-behavior-semantic-dispositions.json`, `artifacts/maintenance/todo-reconciliation-20260919-donor-items.json`, `src/agent_rocko/{mediated_application_services.py,mediated_orchestrator_tools.py,orchestrator_application_services.py}`.

**PORT19-01 memory-tool reconciliation, 2026-09-24.** The preserved TQ `memory_tools.py` defines 14 tools. Its historical ledger marks all 14 partial, but the five write explanations saying that no model-callable memory mutation exists are obsolete: current `application.orchestrators.memory_save` is a typed model tool with exact effect approval, scoped read/publish permissions, revisions and idempotent commands. The nine read/list/search operations map to `application.history.memory_search` and `memory_get`, with kind filters for knowledge, shared facts, episodes and named blocks; existing source338 evidence covers typed episode score/learnings/session reference and recent ordering. The current adaptation also has block locks/inheritance and explicit cross-agent grants. Partial remains honest for material differences: no embedding-based semantic search, no globally readable shared-memory dump, no unrestricted cross-profile UUID read, and no donor alias/response format; block-specific description/limit and reference-safe reclamation remain unresolved. The old 412 counts remain frozen until all missing/partial/conditional records are reassessed, so this evidence changes no published count or installed behavior. Evidence: `config/product/harness-library/tq-tool-source/tools/memory_tools.py`, `src/agent_rocko/{mediated_orchestrator_tools.py,orchestrator_application_services.py,capsule_memory.py}`, `tests/foundation/{test_capsule_memory.py,test_memory_episodes.py,test_memory_inheritance.py}`, [TQ memory port](docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md).

**PORT19-24 profile triage, 2026-09-24.** The frozen TQ ledger's 59 profiles split 53 partial, three missing and three intentionally retired. The three missing profiles are communications, GitHub and mail specialists; they depend on the same absent account-scoped connector authority as the large tool cluster, rather than 59 separate role implementations. The default and orchestrator profiles also assume web search/fetch and other broad tool floors that AR does not currently provide; the lead-teammate-lead's strict-JSON roster dispatcher is not an AR production role, while AR has its own bounded workflow planner/reviewer path. Browser/vision profiles remain conditional on the unqualified browser pack. Preserve the useful specialist procedures and inspect actual role/skill/tool behavior before promoting any profile from partial; the historical profile and 412-item totals do not change here. Evidence: `config/product/harness-library/{full-behavior-semantic-dispositions.json,tq-source/profiles/{default,orchestrator,lead-teammate-lead}.md}`, `src/agent_rocko/harness_routing.py`, PORT19-04/24/26.

**PORT19-04/26 browser-pack candidate, 2026-09-24.** A bounded isolated candidate confirmed the pinned `playwright==1.60.0` and `pyee==13.0.1` wheels are available for Linux/Python 3.14; installed `greenlet==3.5.5` and `typing_extensions==4.16.0` satisfy their other requirements. The Playwright 1.60.0 CLI fetched Chrome Headless Shell 148.0.7778.96 (revision1223) and FFmpeg revision1011 into `artifacts/maintenance/port19-browser-candidate/`, without installing either in the live runtime. An isolated `data:`-page smoke failed before opening a page because the lean Ubuntu 24.04 image lacks eight directly linked shared libraries: `libnspr4.so`, `libnss3.so`, `libnssutil3.so`, `libatk-1.0.so.0`, `libatk-bridge-2.0.so.0`, `libXcomposite.so.1`, `libXdamage.so.1`, and `libatspi.so.0`. The candidate executable SHA-256 is `7b8e92dca0acf9c24b5974507b3031d6bd18cc009cd431c2595e521430ea747a`. This establishes a specific portable OS-dependency and browser-payload qualification requirement; it does not qualify or install browser automation. The current optional component still has no exact lock or target, and Canvas correctly reports it unavailable with a Browser setup link. Add the needed libraries conditionally in a disposable image rather than to every lean base, then verify a contained browser smoke, full file identities, cleanup and manual/orchestrator routes before enabling the offer. No live package, rootfs or component state changed. Evidence: `artifacts/maintenance/port19-browser-candidate/{qualification.json,probe.py,wheels/,browsers/}`, `packaging/linux/setup.sh`, `config/product/optional-components.json`, `src/agent_rocko/browser_control.py`.

**PORT19-15 Omni media-input guidance source543 installed, 2026-09-24.** MiniCPM-o's chat schema exposed raw `Audio Artifact Id` and `Image Artifact Id` fields with no hint for obtaining the IDs. The UI now labels them **Audio from Media** and **Image from Media**, points to Media's existing **Copy ID** action, and shows a paste placeholder; `Max New Tokens` is shortened to **Max tokens**. Request keys and validation remain unchanged. The focused creative UI suite passed 15/15, including exact artifact-ID dry-run submission. One-file preflight accepted 2,872 rows; clean idle shutdown, 91.591 s source refresh and 145.85 s Ready relaunch retained the qualified build, 473 external packages and component state unchanged. Native WebView served the frozen JS hash and showed both labels/help/placeholder at 1441 and 900 px with no page errors or horizontal overflow; inspected screenshots show no white content region. No Omni worker or model was loaded. Broader PORT19-15/06 remains open. Evidence: `artifacts/maintenance/port19-source543/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-omni-form.json,native-omni-form-1441.png,native-omni-form-900.png}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-04/26 browser-pack isolated runtime closure, 2026-09-24.** Follow-up to the blocked browser candidate above: Ubuntu's ordinary seven-package install simulation would bring 52 additional packages and upgrade two, including system services, so it is unsuitable as a lean-base change. Seven exact `.deb` library packages were downloaded and extracted only into a candidate sysroot; with that sysroot on the library path, `ldd` reports no missing direct dependencies and Playwright 1.60.0 launched its retained Chromium Headless Shell, opened a `data:` page, and read the expected text in 8.27 s. No package or browser was installed into Rocko's live rootfs. This qualifies a minimal isolated execution candidate, not portable component activation: exact package/binary file identities, license/SBOM tracking, immutable rootfs assembly, cleanup and user/orchestrator install routes still need completion before `tools.browser-control` is offered. Evidence: `artifacts/maintenance/port19-browser-candidate/{os-deps-candidate.json,qualify_os_deps.py,probe.py,debs/,sysroot/,qualification.json}`.

**PORT19-04/26 existing AR browser driver isolated smoke, 2026-09-24.** The repository's existing `tests/browser/qualify_browser_control.py` ran against the isolated Playwright/browser/library candidate. It opened an owned session, took a bounded semantic snapshot and artifact-backed screenshot, then closed cleanly with `downloads_performed=false` and `network_navigation_performed=false` in 8.56 s. This is an actual AR driver and H2 resource-lifecycle check, stronger than the earlier raw Playwright page probe; it still is not a live optional-component installation or web navigation qualification. The current exact native-archive path caps a component at 64 payload files while the full headless browser candidate has 289 files, so do not mislabel a partial executable-only bundle as full portable packaging. Evidence: `tests/browser/qualify_browser_control.py`, `src/agent_rocko/qualified_native_component.py`, `artifacts/maintenance/port19-browser-candidate/`.

**A355-06/PORT19-28 sealed search and index-pressure source candidate, 2026-09-24.** A bounded literal `application.self_build.review_search` now searches one hash-verified file in the sealed candidate, including unchanged supporting context on side=after, returning at most 20 short excerpts with character offsets and continuation. It preserves the existing independent-review and exact approval boundaries; routing policy 2.36.0 maps to discovery26 while older policy versions keep their prior tool catalog. The public self-build request schema and API manifest were regenerated. Direct candidate behavior and typed tool tests passed 66/67 initially; the one failure was the recursive-phase ledger's old policy version and is corrected. Follow-up schema/discovery/service checks passed, as did three cross-surface long-path checks. A full-workspace reviewer fixture timed out in setup at 125.56 s because the implementation graph descended into generated `artifacts/maintenance`. The index now prunes that exact tree beside its existing `artifacts/qa` exclusion; three focused index tests passed and the same reviewer fixture then passed in 66.59 s. This is a concrete observed improvement, not a controlled startup benchmark; broader index cost remains. Ruff passes for changed code with the pre-existing unrelated E731 at `orchestrator_application_services.py:1949` excluded. **Source-only until guarded delivery and installed readback.** Evidence: `src/agent_rocko/{production_self_build.py,implementation_graph.py,self_build_task_tools.py}`, `tests/foundation/{test_candidate_review_files.py,test_candidate_review_contract_bounds.py,test_task_build_tool_boundaries.py,test_implementation_graph_qa_boundary.py,test_task_build_routing.py}`.

**A355-06 source544 installed and native readback accepted, 2026-09-24.** The preceding candidate is superseded. Its 21-path frozen overlay included 13 installed production/config/contract paths and eight stage-only regression files. Preflight accepted 2,872 source rows; idle shutdown closed exact native PID 16748, guarded refresh took 94.221 s with the qualified build, 473 external packages and component state unchanged, and the single normal relaunch reached Ready in 145.948 s. Installed direct Python readback confirms routing 2.36.0/discovery26, the typed `candidate_search` request and generated-artifact prune. The first-party native UI session returned self-build capabilities over HTTP 200 with `candidate_search` among 18 actions; no candidate/review/effect was performed. Focused candidate behavior, cross-surface service/contract bounds, current role visibility, generated-tree exclusion and the production reviewer fixture passed as recorded above. This closes the missing bounded candidate-scoped search, while PORT19-28 broader indexing/startup cost and other scorecard rows stay open. Evidence: `artifacts/maintenance/port19-source544/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,installed-search-check.json,native-search-readback.json}`, `src/agent_rocko/production_self_build.py`.

**PORT19-04/26 browser activation dependency, 2026-09-24.** The isolated Chromium candidate has 289 browser files and seven extracted Ubuntu library packages, whereas the native archive lock currently accepts at most 64 payload files. More importantly, `tools.browser-control` depends on `python.browser-control`, whose catalog target remains pending and has no entry in `shared-python-graph.json`; the component installer cannot honestly present an installable plan until the exact Python dependency state is reconciled. The qualified foundation lock does include Playwright 1.60.0, but that alone does not mark the optional group installed or provide a browser executable. Keep the catalog offer blocked until the portable payload, shared dependency projection, runtime path/library resolution, and clean release are qualified together. No live component was changed. Evidence: `config/product/{optional-components.json,shared-python-graph.json}`, `packaging/linux/requirements/qualified-foundation-cp314.lock`, `src/agent_rocko/{qualified_native_component.py,native_component_installation.py,browser_control.py}`.

**PORT19-28 startup phase timing source-only, 2026-09-24.** The guardian now records one bounded timing event on a successful Ready transition: initial recovery/configuration, preflight, WSL-generation check, runtime-envelope verification, process spawn, readiness wait and total loop time. The measurements use monotonic `Instant` durations and do not skip any existing integrity check. The compiled Windows guardian qualification passed in 21.923 s, including 21/21 unit tests, Clippy, release build, real fixture startup/replacement/rollback/safe-mode checks, and exact timing fields in the durable event log; Rust formatting passed. The disposable fixture's two last successful starts measured envelope verification 4/3 ms, process spawn 100/6 ms and readiness 1,098/1,033 ms. These tiny fixture numbers are **not** measurements of Rocko's normal 140-second startup. This change is **not installed yet**; use one normal launch after the next qualified native build, then optimize only the measured phase. Evidence: `native/windows_guardian/src/main.rs`, `packaging/windows/qualify_guardian.py`, `artifacts/maintenance/port19-startup-timing-qa/{qualification.json,state/installed/guardian-state/operations.jsonl}`.

**PORT19-15 Omni setup navigation source545 installed/native accepted, 2026-09-24.** Image & Video Studio now puts **Set up in Models** beside the selected engine's **Setup needed** state; the Engine help points to Models. This uses the existing `#/models/install` route and leaves request and worker behavior unchanged. The focused creative UI suite passed 16/16. A two-path guarded overlay accepted 2,872 source rows; idle shutdown, 79.788 s source refresh and 145.977 s normal Ready relaunch retained the qualified build, 473 external packages and component state unchanged. Native WebView served the frozen JS hash, followed the link, and displayed the settled MiniCPM-o form at 1441 and 900 px without page errors, horizontal overflow or a blank content region. No model was loaded or run. Broader PORT19-15/06 remains open. Evidence: `artifacts/maintenance/port19-source545/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-omni-setup.json,native-omni-setup-1441.png,native-omni-setup-900.png}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-15 Music & Audio operation defaults source547 installed/native accepted, 2026-09-24.** ACE-Step and Stable Audio Lab now open on **Generate** instead of alphabetically first input-dependent operations; engines without Generate keep their own first supported operation. The help reads **Choose what this engine will do**, and a chosen operation survives workspace resume. Source546's first native check caught a second catalog-load assignment that still forced `analyze_audio`; source547 corrected that path and added a focused regression check before reinstall. The creative UI suite passed 17/17. Guarded source547 preflight accepted 2,872 rows; clean idle shutdown, 79.401 s source refresh and 139.913 s Ready relaunch preserved the qualified build, 473 external packages and component state. Installed WebView served the frozen JS hash and showed ACE-Step and Audio Lab at `generate`, MOSS SoundEffect at `sound_effect`, no page errors or horizontal overflow. Settled 1441/900 px screenshots show the Generate prompt visible without a blank content region. No model was loaded or run. Broader PORT19-15/06 remains open. Evidence: `artifacts/maintenance/port19-source546/native-start.json` and the failed `native-audio-defaults.py` assertion; `artifacts/maintenance/port19-source547/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-audio-defaults.json,native-ace-default-1441.png,native-ace-default-900.png}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-06 Music & Audio activation boundary, 2026-09-24.** Native installed source547 lists nine Music & Audio Omni engines and correctly shows every one as **Not installed**; the shared `acestep`, `stable_audio_tools`, `diffusers` and `transformers` imports had already passed in source509. ACE-Step and Audio Lab remain blocked by missing exact managed model/component locks, rather than missing shared libraries. The ACE donor registry names a 19 GB default XL Turbo and a 2B/core-bundle variant; its present loader reads `MODELS_DIR/ace_step`, while the generic managed pack installer publishes under `component-pack-views/components/<id>`. A model pack therefore needs exact file/revision/license/SBOM identity **and** a deliberate read-only loader binding to its managed view before marking either engine installed. No model download, load or inference was performed in this check. Evidence: `artifacts/maintenance/port19-source545/native-audio-status.json`, `artifacts/maintenance/port19-source547/native-audio-defaults.json`, `artifacts/maintenance/port19-source509/omni-library-import.json`, `config/product/{optional-components.json,omni-comfy-lock-inventory.json}`, `engines/omni/server/config.py`, `src/agent_rocko/component_packs.py`.

**PORT19-06 ACE-Step 1.5 core content candidate, 2026-09-24.** The official `ACE-Step/Ace-Step1.5` revision `19671f406d603126926c1b7e2adc169acbcade22` and MIT model card yielded 28 exact files totaling 10,092,102,593 bytes. An isolated download was hashed; every large file SHA-256 matches its pinned LFS identity, and every non-LFS file matches its Git blob identity. The candidate lock, SBOM, qualification record and catalog now cover only the v1.5 Turbo core, Qwen embedding, bundled 1.7B LM and VAE. The loader resolves an atomically published managed view without treating a partial stage as installed. Focused loader/inventory/source-transfer tests passed 12/12 after correcting one stale Comfy bridge assertion; Ruff and JSON syntax pass. **Source-only:** the qualified native image, normal user review/download/install, generation, GPU placement, unload and other ACE variants remain pending. The existing UI caps a single acquisition at 895 seconds, which must be checked against the 10.09 GB native transfer rather than assumed sufficient. Evidence: `artifacts/maintenance/port19-ace-pack-candidate/{acquisition.json,metadata.json,prepare-pack.py}`, `config/product/component-packs/omni.ace-step.json`, `config/product/component-pack-assets/omni.ace-step.cdx.json`, `docs/qualification/2026-09-24-ace-step-v15-content.json`, `tests/foundation/{test_ace_managed_pack_binding.py,test_omni_comfy_lock_inventory.py}`.

**PORT19-06 retained Comfy bridge status drift, 2026-09-24.** A focused inventory test still expected the preserved bridge payload to be `preserved-unbound`, but the current payload records qualified node registration with weighted execution explicitly false. The test now checks that actual boundary. The older Omni/Comfy lock inventory still presents a separate custom-node pack candidate as pending for licensing/SBOM/runtime reasons; do not infer from registration that weighted Comfy inference or an independent optional pack has been qualified. Reconcile the two records when the bridge's remaining activation boundary is tested, without reverting the proven registration state.

**PORT19-06/17 gated component-pack token path, 2026-09-24.** The saved Hugging Face credential previously served Model Hub only; managed component-pack acquisition issued anonymous requests, so official gated creative packs could not use the saved token. The source candidate now supplies the existing saved token to the pack downloader at acquisition time and sends it only to exact `https://huggingface.co` requests. Redirects to the qualified CDN do not receive the credential. Fourteen focused redirect/auth cases and five pack-composition checks passed; Ruff passed. This remains **source-only**, outside the running frozen ACE image build. A legitimate gated-model download and native installed readback are still required for acceptance. Evidence: `src/agent_rocko/{component_pack_acquisition.py,cli.py,hugging_face_access.py}`, `tests/foundation/{test_component_pack_acquisition.py,test_component_pack_cli_composition.py}`.

**PORT19-06 ACE image qualification boundary, 2026-09-24.** One qualified-base dependency update built the ACE candidate in 1,851.779 s without live-state mutation. Clean native shutdown accepted idle resources and no survivors. The first source check detected `native/windows_guardian/src/main.rs` differing from the frozen installed-source manifest: the dependency update intentionally retained the base image's guardian source and exact native build receipt, while a newer guardian timing edit remains source-only. The qualifier now requires byte equality to that pinned base guardian source and exact native receipt SHA before excluding this one path from the frozen source comparison. No guardian timing behavior is claimed for the candidate. Fresh/relocated/mixed qualification was then started once; results remain pending. Evidence: `artifacts/maintenance/port19-ace-pack-candidate/{build-result.json,native-shutdown.json,candidate-source-check.json,qualify.py}`.

**PORT19-06 ACE qualification and catalog transition, 2026-09-24.** The same candidate passed Fresh, Relocated and Mixed qualification in 777.558/322.825/548.615 s; the normal installation was still on its prior build during those checks. The previously verified 10.09 GB isolated download was atomically reused as 25 exact cache blobs plus three pre-existing identical blobs, with zero new network bytes and no component activation. The one issued reviewed catalog transition committed target fingerprint `10f3efd8…` at revision34. Its one-off script falsely rejected byte equality because the copied preview and Linux authority serialized *semantically identical* JSON differently. Read-only reconciliation verified exact parsed state, original review/approval journal, qualified candidate binding, prior active build, and actual live-state SHA; the script was corrected to compare parsed state. No transition effect was replayed. Prepare/register/arm then passed for candidate `build-e49b5859…`; one normal launch is pending Ready. ACE pack UI install, native generation, and this pack's HTTPS transfer remain untested. Evidence: `artifacts/maintenance/port19-ace-pack-candidate/{qualification-progress.json,cache-seed.json,inspect-live-transition.py,live-catalog-transition.json,ace548-prepare.json,ace548-register.json,ace548-arm.json,native-start.json}`.

**PORT19-28/06 replacement latency sequencing, 2026-09-24.** The guardian's WSL replacement preserves `var/lib/agent-rocko`, `var/cache/agent-rocko` and `var/log/agent-rocko` in its state handoff. This ACE run seeded 10.09 GB into the live cache *before* replacement, causing those recoverable blobs to be exported and restored as part of the image switch. That was an avoidable sequencing cost; future large pack cache seeding should occur **after** qualified image promotion. Do not alter the current cache during the in-flight guardian export. Whether cache preservation itself can be changed without weakening recovery is a separate, evidence-led design question, not a reason to interrupt this transaction. Evidence: `guardian-state/operations.jsonl` and the one live `wsl.exe ... tar --numeric-owner ... var/cache/agent-rocko` process observed during ACE replacement.

**PORT19-06 Audio Lab model-pack boundary, 2026-09-24.** The official [Stable Audio Open Small](https://huggingface.co/stabilityai/stable-audio-open-small/tree/main) repository lists safetensors/config content and a Stability AI Community License, but file access is gated behind the user's Hugging Face account acceptance and contact sharing. The official [Stable Audio Open 1.0](https://huggingface.co/stabilityai/stable-audio-open-1.0/tree/main) is also gated. The saved-token path is therefore necessary but cannot itself establish that this user has accepted the repository conditions; do not label Audio Lab weights qualified or installed until exact revision/files/license and a legitimate gated fetch are verified. The public Foundation-1 Diffusers candidate still has conflicting license metadata and an empty LICENSE file in the pinned inspection, so it is not a safe shortcut. Evidence: `artifacts/maintenance/port19-audio-lab-candidate/metadata-summary.json`; source-only HF component-pack token change above.

**PORT19-28 37-hour time-use flash audit, 2026-09-24.** The earlier 30-hour audit above measured 76 m 58.795 s from 21 small source refresh/Ready cycles and already set a batching rule. In the current ACE slice, one frozen image build took 1,851.779 s and its three required Fresh/Relocated/Mixed qualifications took 1,648.998 s: 58 m 20.777 s before normal activation. The single guardian replacement is still restoring a 69,861,734,400-byte preserved-state archive, so its final duration and native outcome are not yet claimed. Seeding 10.09 GB of recoverable model blobs before this replacement unnecessarily enlarged the handoff; future large model caches go in only after image promotion. The candidate-source exception and catalog JSON byte-equality assertion were one-off tester errors resolved without replaying build, qualification or catalog transition. Continue with one activation, one settled native UI/install acceptance for this changed boundary, focused affected checks, and one later batched guarded refresh for the held source-only changes. Preserve release and recovery guards; do not repeat unchanged tests or launches merely to gain confidence.

**PORT19-06 ACE native activation and first weighted result, 2026-09-24.** The one normal qualified candidate launch reached Ready on `build-e49b5859…` after 5,465.688 s; the preserved-state handoff was the main elapsed-time cost. The native Models UI reviewed the MIT ACE-Step 1.5 core offer, acquired all 28 files from 25 exact cached blobs with zero network bytes, and installed its 10.09 GB logical view as shared hardlinks with zero isolated-copy bytes. Native Music & Audio selected `ace-1.5` on RTX 3090, started/loaded the worker, and a five-second FP32/8-step request completed in 6.032 s. Its 983,084-byte WAV has a matching saved SHA-256, 48 kHz stereo PCM and 5.12 s duration; the exact operation reports Completed. The worker then unloaded and stopped with zero surviving PIDs and its GPU lease released. This establishes one genuine weighted ACE core path, not all ACE variants or Audio Lab. Evidence: `artifacts/maintenance/port19-ace-pack-candidate/{native-start.json,native-ace-review.json,native-ace-acquisition-receipt.json,native-ace-install-observation-after-deadline.json,native-ace-generate-fp32.json,native-ace-completion-status.json,native-ace-cleanup.json}` and their native 1441/900 px screenshots.

**PORT19-06/15 ACE precision and feedback gaps, 2026-09-24.** The UI's default BF16 load succeeded, but its first weighted generation failed at upstream `ResidualFSQ.project_out` because float32 activations met BF16 projection weights; the saved operation was indeterminate and recovery confirmed no output. The direct FP32 rerun above proved the model/assets/worker path. The installed ACE pack still opened on an uninstalled XL Turbo variant and displayed **Setup needed / Set up in Models** when the needed step was to start a worker. At 900 px, four Install summary cards cramped their copy; successful generation filled Request & Status with raw JSON and failed generation left **Status not yet checked** until manual refresh. A source-only correction now uses standard BF16 autocast for the native ACE invocation, selects the installed `ace-1.5` core on first open, points an installed engine to worker controls, reads exact saved operation status after generation success or failure, summarizes the audio artifact behind a details disclosure, and uses two Install summary columns at medium width. Focused creative UI checks pass 19/19, ACE precision/offload 10/10, JS syntax, Python compilation and targeted Ruff pass. **Pending:** one guarded source refresh, one native BF16 weighted retry and settled 1441/900 px feedback screenshots. If BF16 remains incompatible, make FP32 the safe default rather than repeating weighted attempts. Evidence: `artifacts/maintenance/port19-ace-pack-candidate/{native-ace-failure-status.json,native-ace-recover.json,native-ace-generate-fp32.json,native-ace-studio.py}`, `engines/omni/server/ace_step_loaders.py`, `src/agent_rocko/ui/{creative-workspaces.js,app.css}`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-06/15 ACE source refresh and release guard, 2026-09-24.** The qualified ACE image's immutable request includes the byte identity of `engines/omni/server`. Staging the BF16 autocast adapter there correctly failed dependency preflight before any live mutation. That adapter remains workspace source only and needs the next qualified image build and one weighted BF16 check. The current installed UI instead defaults the ACE worker to the already-proven FP32 load and describes BF16 as experimental; users can still choose it explicitly. The same staging preflight also caught three normal image-build replacements absent from the pre-build frozen source snapshot: the new artifact envelope, native-host receipt and pinned guardian source. Staging now takes these exact bytes from the qualified candidate, retaining the native binary/recovery proof. A 2,876-row preflight then accepted seven changed paths (four production, three focused tests) with approved dependency identities unchanged. One idle shutdown had zero resources/survivors, one offline source install took 75.502 s without dependency rebuild, and one normal relaunch reached Ready in 223.372 s on the same `build-e49b5859…`. The installed HF token path is now available for exact `huggingface.co` pack requests; no gated repository fetch is claimed. Native WebView accepted installed ACE selecting `ace-1.5`, **No worker running** with worker controls, BF16 off, and the Install summary at four columns/1441 px and two columns/900 px; five screenshots show no white content area, overflow or page error. The compact post-generation result is covered by source logic and focused tests, not a second weighted native run. Evidence: `artifacts/maintenance/port19-ace-source-refresh/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-ui.json,native-audio-1441.png,native-audio-900.png,native-worker-controls-900.png,native-models-1441.png,native-models-900.png}`. The remaining BF16 adapter is `engines/omni/server/ace_step_loaders.py` and must not be source-refreshed over this image.

**PORT19-06 ACE request-control truth follow-up, 2026-09-24.** The native Music & Audio generation form still exposes a separate `BF16` request checkbox. `omni_worker._AceStepGenerationRequest` accepts that field, but the ACE inference adapter never reads it; precision is selected at worker load. Checking the request control therefore cannot change precision. Remove that ineffective request control from the next batched UI delivery and retire or reject the unused request field at the next qualified ACE engine build; retain the real worker-load precision control. The existing `omni-comfy-lock-inventory.json` still names the old ACE loader hash and says native weighted generation is unverified, even though the FP32 core path above is now accepted. Reconcile those qualified-source/variant-specific records with the BF16 image build without implying that all ACE variants are verified. Evidence: `engines/omni/server/{omni_worker.py,ace_step_loaders.py}`, `src/agent_rocko/ui/creative-workspaces.js`, `config/product/omni-comfy-lock-inventory.json`, and `native-ace-generate-fp32.json` above.

**PORT19-15/28 next batched source and startup timing, 2026-09-24.** Workspace source now hides the ineffective ACE generation-time BF16 field, retains the real worker-load precision choice, and gives a completed Omni audio result a direct **Open audio** action to its exact Media artifact. One focused UI case proves the unused field is absent from the request and another proves the collapsed result details plus exact Media navigation; creative UI checks pass 20/20 and JS syntax passes. These two follow-ups are **not installed** and should share the next material source delivery. The accepted source refresh above took 223.372 s to Ready: the launcher began 16:15:27 UTC, guardian recorded `runtime.started` around 16:18:00, the service logged composition at 16:18:49 and startup milestones through 16:19:00, then guardian Ready around 16:19:01. Two automatic CLI-update completions followed at 16:19:03/06, so they did not explain the pre-spawn delay. The current guardian binary lacks the already qualified source-only phase timer; do not attribute the extra pre-spawn time to a specific operation without that next native build's measurement. Evidence: `tests/ui/creative-operation-feedback.test.mjs`, `src/agent_rocko/ui/creative-workspaces.js`, `artifacts/maintenance/port19-ace-source-refresh/native-start.json`, `guardian-state/operations.jsonl`, `/var/log/agent-rocko/operations.jsonl`.

**PORT19-15 settled native Chat/Canvas check, 2026-09-24.** The first read-only screenshot sampled Canvas while its workspace was still resolving; that did not establish final usability. A single follow-up in the same Ready native app waited for activation, then inspected the saved `Qualified VME audio` node and its inline media control. At 1441 px, chat and Canvas are both legible in a split panel; at 900 px, Canvas occupies the focused content width and Close returns to chat. Both settled screenshots have no document overflow, white content region or page error. The selected audio was not played and the browser-node automation remains blocked by the optional browser component; no new model task or user Canvas mutation occurred. Evidence: `artifacts/maintenance/port19-ace-source-refresh/{native-chat-canvas.json,native-chat-canvas-settled.json,native-chat-canvas-settled-1441.png,native-chat-canvas-settled-900.png}`.

**PORT19-18 Playground sampling reconciliation, 2026-09-24.** The older donor comparison note above said AR's direct Playground exposed only temperature. Current source already offers Top-P, Top-K and Min-P under **Local sampling**, validates and sends those values for `agent-rocko-local` routes, and leaves blank values to the engine default. The provider request accepts those typed bounds. This closes that narrow manual-control concern without adding duplicate fields; it does not claim weighted LM Studio/Buun inference or full loader parity. Evidence: `src/agent_rocko/ui/model-workspaces.js` (`buildPlaygroundRequest`, `renderModelsPlayground`) and `src/agent_rocko/model_provider.py` (`ModelRequest`).

**PORT19-06 ACE precision request contract, 2026-09-24.** The worker-generation schema no longer advertises its ineffective `bf16` field and explicitly rejects legacy requests that send it, directing precision choice to worker Load. This applies to inherited ACE audio-to-audio/edit/extend routes as well as Generate; it leaves the real load-time control intact. The source-only BF16 autocast adapter remains image-bound, while FP32 is still the installed safe default. The inventory's exact ACE loader size/hash now matches workspace source and distinguishes the accepted short FP32 core result from unverified BF16/other variants without changing the family-wide `source_transferred` gate. Focused precision/offload checks passed 11/11, inventory/lock checks 7/7, Ruff and Python compilation passed. These source and inventory changes are **not installed**; include them with the next qualified ACE image. Evidence: `engines/omni/server/{ace_step_loaders.py,omni_worker.py}`, `config/product/omni-comfy-lock-inventory.json`, `tests/foundation/{test_ace_precision_and_offload.py,test_omni_comfy_lock_inventory.py}`.

**PORT19-15/18 native Buun load-control observation, 2026-09-24.** The first no-effect Load page probe expected GPU controls before selecting a preset; it instead observed the deliberately selected stock CPU runtime, whose GPU layers are fixed at zero. Selecting the installed qualified Buun preset exposed GPU offload, GPU split mode, concurrent capacity, shared context, key/value cache choices and Flash Attention. Inspected native screenshots at 1441 and 900 px show readable control/help text, no white content region, horizontal overflow or page error. The selected form remained CPU-only by default; no model was reviewed or loaded. The page's technical introductory and unsupported-flag copy was excessive, so workspace source now explains the review/load sequence in plain language and shortens the note; this copy is **not installed** and should share the next batched delivery. Evidence: `artifacts/maintenance/port19-ace-source-refresh/{native-model-load-controls.json,native-model-load-observe.json,native-buun-load-controls.json,native-buun-load-controls-1441.png,native-buun-load-controls-900.png}`, `src/agent_rocko/ui/model-workspaces.js`.

**PORT19-15/18 UI batch installed/native accepted, 2026-09-24.** The pending ACE generation-form BF16 removal, completed-audio Open action, and plain Models Load introduction are now installed. A three-file guarded source preflight accepted 2,876 rows and unchanged dependency identities. Clean native shutdown had zero owned resources; offline source refresh took 82.304 s with package/component state unchanged; one normal relaunch reached Ready in 133.048 s on the same qualified build. Native WebView confirmed no ACE generation-time `bf16` input, one actual worker-load BF16 control, the shortened Load introduction and no page error or horizontal overflow at 900 px. The first Load screenshot caught normal catalog loading; a read-only settled follow-up shows the complete form without a blank/white area. This does not claim a new weighted generation or BF16 repair. Evidence: `artifacts/maintenance/port19-ui-batch/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json,native-ui.json,native-ace-controls-900.png,native-load-intro-900.png,native-load-settled.json,native-load-settled-900.png}`.

**PORT19-15 ACE no-worker disclosure follow-up, 2026-09-24.** A native 900 px worker-controls screenshot exposed a usability gap after the successful UI batch: with no worker record, the panel showed disabled confirmation, load options, lifecycle buttons, abort and LoRA controls before the available Start worker path. A settled read confirmed Start worker exists below; this was confusing presentation, not a missing runtime action. Workspace source now tells the user to check start settings, start the worker, then load the model, and hides worker-specific controls until a worker record exists. One new no-worker regression case and the focused creative UI suite pass 21/21; JS syntax passes. This small correction is **source-only** and should share the next material delivery. Evidence: `artifacts/maintenance/port19-ui-batch/{native-ace-controls-900.png,native-ace-start-read.json}`, `src/agent_rocko/ui/creative-workspaces.js`, `tests/ui/creative-operation-feedback.test.mjs`.

**PORT19-06 ACE precision candidate prepared, 2026-09-24.** A frozen 2,876-row candidate copied the exact installed UI-batch source, then overlaid only the ACE BF16 adapter, no-op request rejection, exact inventory evidence and the held no-worker UI follow-up with focused tests. The copied-state component review left the live app Ready and found exactly one changed dependency identity, `omni.core`; the ACE weight pack, all TTS/native locks and the ten shared Python groups are unchanged. The qualified-base dependency-update image build has been issued once. This is **candidate work only**: BF16 weighted generation, qualification, promotion and normal recovery remain open. Evidence: `artifacts/maintenance/port19-ace-precision-candidate/{source-manifest.json,source-qualification.json,dependency-review.json,component-request.json,rootfs-build-request.json,build-inputs.json,build-result.json}`.

**PORT19-01 donor-index identity drift, 2026-09-24.** The present workspace four-donor index failed closed because five recorded production/source identities lagged already-current sources: the creative feature-disposition manifest, application-service catalog, routing-policy version/hash, and specialist read-projection hash. The exact current identities were recomputed from their authorities and updated together; all seven focused index checks now pass. This repairs source-level index validation without changing any of the historical 412 semantic item states or claiming that 114 missing/137 partial entries are presently accurate. The fix is **workspace source only** and can share a later guarded source delivery after the ACE candidate. Evidence: `config/product/four-donor-behavior-dispositions.json`, `src/agent_rocko/four_donor_behavior_index.py`, `tests/foundation/test_four_donor_behavior_index.py`.

**PORT19-06/15 ACE precision image checkpoint, 2026-09-24.** The one qualified-base dependency-update build finished successfully in 1,646.042 s, changing only the `omni.core` dependency identity; the qualified ACE pack and shared Python locks remain unchanged. The resulting candidate's 2,190 shipped source files match its frozen source manifest with zero differences. The existing installed UI-batch app then shut down cleanly in 7.573 s, with zero broker resources and no native/WSL survivors. Fresh/Relocated/Mixed qualification has started once; no profile, promotion, BF16 weighted result or new-image UI acceptance is claimed yet. One explicit BF16 worker-load/generation, saved-WAV readback, and no-worker narrow/wide native checks are prepared for after normal activation. Evidence: `artifacts/maintenance/port19-ace-precision-candidate/{build-result.json,candidate-source-check.json,qualification-progress.json,bf16-*.py,native-no-worker.py}` and `artifacts/maintenance/port19-ui-batch/native-cleanup.json`.

**PORT19-10 donor keyed non-normal blend disposition, 2026-09-24.** The donor's positioned compositor sends a key-colored upper layer to FFmpeg `blend` for non-normal clip modes, without using its alpha as a mask. A tiny two-layer FFmpeg reproduction of that filter order, with a full-green keyed background, left the lower blue pixel intact under normal `overlay` (`[0,0,255]`) but changed it under Screen (`[173,123,255]`) and Multiply (`[0,131,0]`). Thus simply removing AR's keyed/non-normal blend gate would reproduce incorrect background pixels, not complete a working donor feature. Keep the gate until an explicitly alpha-aware blend can be rendered and checked; no product code or installed behavior changed. The first synthetic fixture accidentally used FFmpeg's half-intensity named `green` and was discarded before this conclusion. Evidence: `artifacts/maintenance/port19-keyed-blend/{inspect.py,inspection-corrected.json,keyed-*-corrected.png}`, donor `bridge_tools.py` positioned blend path and AR `vme_ffmpeg_compiler.py` gate.

**PORT19-06 ACE precision qualification and guarded activation checkpoint, 2026-09-24.** The one built candidate passed Fresh, Relocated and Mixed qualification in 397.388, 338.566 and 581.777 s respectively, with the installed app unchanged during qualification. Guarded replacement preparation, qualified record registration and arming each passed once; no promotion was claimed at those stages. One normal launch was then issued at 18:09 UTC. The guardian journal has reached `guardian.wsl-replacement.started`; retained-state replacement and new-image readiness are still pending. Do not relaunch or repeat the qualification while that transaction runs. The next acceptance is one native no-worker layout check and one exact BF16 worker load, generation, WAV readback and cleanup; the held donor-index source correction should be delivered in a later single guarded refresh. Evidence: `artifacts/maintenance/port19-ace-precision-candidate/{qualification-progress.json,ace-precision-prepare.json,ace-precision-register.json,ace-precision-arm.json,native-start.json}` and `guardian-state/operations.jsonl`.

**PORT19-10 keyed clip blend source correction, pending delivery, 2026-09-24.** The isolated donor reproduction above established that FFmpeg `blend` ignores a keyed foreground's transparency. Workspace source now blends in RGB, restores the original keyed/opacity alpha as the blend mask, and overlays that result only within the clip's time range. The Color Key UI allows the existing six clip blend choices and explains the supported combinations; the transition/effect-order safeguards remain. Four real compiled/rendered screen/multiply cases preserved the blue keyed background and subject blend at full and half opacity, and one later-start render preserved the prior frame. Focused key-color compiler/render checks passed 42/42, Video Editor UI checks 64/64, and Ruff passed. This is **source only** and must join a later dependency-guarded delivery and native editor acceptance; the running ACE image is unchanged. Evidence: `src/agent_rocko/{vme_ffmpeg_compiler.py,ui/project-workspaces.js}`, `tests/foundation/{test_vme_key_color_modes.py,test_vme_ffmpeg_compiler.py}`, `tests/ui/project-workspaces.test.mjs`, and `artifacts/maintenance/port19-keyed-blend/alpha-candidate.json`.

**PORT19-06/28 ACE precision native handoff and lifecycle collision, 2026-09-24.** The one normal ACE image launch reached Ready with exact build `build-8a2c7348…` in 7,036.553 s after a preserved 83.8 GiB state archive, verified recovery image, import and restore. Native 1441/900 px no-worker checks passed without page errors or horizontal overflow; settled worker-control screenshots show Start worker and hide the disabled post-start controls. One reviewed ACE core worker started on `cuda:1`. Its submitted BF16 Load request correctly contained `bf16: true` but returned 503 `omni.observation_failed` / `command_id was reused with different input` before model load. Read-only status showed the exact worker ready and unloaded; one exact Stop released its resource lease cleanly. The generic Omni lifecycle transition ID lacked worker identity while retained command history survived a new distro instance whose capability generation restarted at one. Workspace source now includes a bounded SHA-256 worker-ID suffix; a two-instance retained-history regression and all 13 focused Omni worker tests pass. The failed Load was **not replayed**, and BF16 weighted generation remains open. One status-inspection script initially marked a valid direct client result unaccepted because it expected an API envelope; the saved response itself established the ready/unloaded state and was used for cleanup. Evidence: `artifacts/maintenance/port19-ace-precision-candidate/{native-start.json,native-no-worker.json,native-no-worker-settled.json,bf16-worker-plan.json,bf16-worker-start.json,bf16-worker-load.json,bf16-failure-status.json,bf16-stop-after-failed-load.json}`; `src/agent_rocko/omni_private_worker.py`, `tests/foundation/test_omni_private_worker.py`.

**PORT19-01/06/10 guarded follow-up source batch, 2026-09-24.** Four exact overlays—the donor-index identity correction, keyed-blend compiler/UI correction, and generic Omni transition-ID fix—passed a 2,876-row source preflight with unchanged dependency identities. The first preflight command exposed a script-only Windows candidate path used in Linux and was corrected before staging; the prior attempt made no live change. Clean native shutdown found zero broker resources, and one offline source refresh installed the four paths in 73.477 s with package/component identities unchanged. A single normal relaunch is pending Ready; none of these changes is yet claimed as native accepted. Evidence: `artifacts/maintenance/port19-post-ace-source/{overlay.json,preflight.json,native-shutdown.json,installation.json,native-start.json}`.

**PORT19-06/15 BF16 weighted retry and thread-local cause, 2026-09-24.** The four-file guarded source refresh reached native Ready in 139.192 s. A **new** ACE core worker on `cuda:1` started and loaded with `bf16: true` in 122.773 s, proving the installed lifecycle-ID fix; the original failed Load was not replayed. Its one checked five-second music request returned 503 `omni.runtime_failed`, and the exact private log again showed `ResidualFSQ.project_out` receiving Float activations and BFloat16 weights. Upstream ACE executes `service_generate` in a separate thread (`acestep/core/generation/handler/generate_music_execute.py`), so the earlier autocast around `generate_music` did not reach it: PyTorch autocast is thread-local. The worker became degraded with no active invocation; one exact Stop cleaned it and released its lease. Workspace loader source now uses a small `AceStepHandler` subclass that enters BF16 autocast **inside** `service_generate` on that thread; the ineffective outer context is removed. A focused thread-context regression, the full ACE precision/offload file (12/12), inventory (7/7), donor index (7/7), and creative UI suite (22/22) pass. The same native failure screenshot exposed a green stale “Ready to run” chip beside the red error plus raw “Bpm/Cfg Scale/Duration S” labels; workspace UI now clears the stale plan on failure and uses plain field labels. These changes are **source only**. The source-only dependency guard rejects the engine loader byte change, so an immutable dependency update is required; no BF16 weighted output is claimed. The first isolated guard probe passed the installed source directory instead of its parent and failed before its corrected probe returned the expected dependency-identity rejection. Evidence: `artifacts/maintenance/port19-ace-precision-retry/{bf16-worker-plan.json,bf16-worker-start.json,bf16-worker-load.json,bf16-generation-plan.json,bf16-generate.json,bf16-generate-response.png,bf16-generation-failure-status.json,bf16-stop-after-failed-generation.json}`, `artifacts/maintenance/port19-ace-thread-fix/{source-only-check.json,source-only-check2.json}`, `engines/omni/server/ace_step_loaders.py`, `src/agent_rocko/ui/creative-workspaces.js`.

**PORT19-06 ACE thread candidate and blend selector checkpoint, 2026-09-24.** The BF16 generation-thread correction, loader inventory, and plain Audio Studio failure/field feedback were frozen into one dependency update that changed only omni.core identity. The single portable build passed in 1,635.372 s; 2,190 shipped source files matched its manifest, and Fresh, Relocated, and Mixed qualification passed in 399.219, 349.056, and 572.480 s. Clean shutdown found zero owned resources. Guarded replacement prepare/register/arm passed for build-416ac3868b95f49212dc63db9f2df0fe7c292130f69104ec3009cc3e6ac0327e, and one normal launch was issued. Guardian retained-state handoff and native Ready remain pending; do not relaunch or claim weighted BF16 output yet. Evidence: artifacts/maintenance/port19-ace-thread-fix/{preparation.json,build-result.json,candidate-source-check.json,qualification-progress.json,ace-thread-fix-prepare.json,ace-thread-fix-register.json,ace-thread-fix-arm.json,native-start.json} and docs/qualification/ace-thread-fix-{fresh,relocated,mixed}-20260924.json.

**PORT19-10 clip blend control gap, source only, 2026-09-24.** The compiler supports normal, multiply, screen, overlay, darken, and lighten on image/video clips, including the corrected keyed-alpha composition, but the selected-clip form exposed no blend-mode selector. Workspace UI now presents those six choices beside the clip controls, preserves a visibly unsupported saved value until the user chooses a supported mode, and includes the chosen mode in the existing reviewed update command. The Video Editor UI suite passed 64/64 and JS syntax passed. A three-file guarded source overlay (UI, donor transfer ledger, and its one focused assertion) is frozen at artifacts/maintenance/port19-blend-selector; it is not installed. Native selected-clip control, keyed blend render, and exact project restore remain pending after the ACE image reaches Ready.

**PORT19-06/28 ACE BF16 native result and route correction, 2026-09-24.** The ACE generation-thread image passed its single build, 2,190-file source comparison, Fresh/Relocated/Mixed qualification, and one guarded activation. Preserving and restoring 90,005,319,680 bytes made the normal Ready launch take 6,644.209 s; no second launch or replay occurred. One reviewed `cuda:1` core worker started and loaded with `bf16: true`; its one checked five-second generation returned immediate 503 `omni.runtime_failed`. The private log gave the exact cause: the new `_BF16AceStepHandler` subclass was not recognized by three literal `__class__.__name__ == "AceStepHandler"` checks, so generation incorrectly entered a callable-pipeline path. Read-only status showed the worker degraded with no active invocation; one exact Stop cleaned its process and resource lease. Workspace source now uses an optional-package-safe `isinstance(AceStepHandler)` check for native generation, LM and LoRA routing; the focused precision/offload suite passes 13/13 and Python compilation passes. The tested selected-clip blend UI and donor ledger are grouped with this correction in a new five-path copied-state candidate. Its review finds only `omni.core` dependency identity changed; the new image is **not yet built or accepted**, and BF16 weighted output remains open. Evidence: `artifacts/maintenance/port19-ace-thread-fix/{native-start.json,bf16-worker-plan.json,bf16-worker-start.json,bf16-worker-load.json,bf16-generation-plan.json,bf16-generate.json,bf16-generation-failure-status.json,bf16-stop-after-failed-generation.json}` and `artifacts/maintenance/port19-ace-route-blend/{source-manifest.json,source-qualification.json,dependency-review.json,preparation.json}`.

**PORT19-15 Audio Studio failure diagnostics, 2026-09-25.** A settled native 1441 px screenshot after the ACE 503 showed no page error, horizontal overflow, or stale green success chip, and it conservatively displayed “Result not confirmed. Recover before retrying.” The visible error remained “Generic Omni private invocation failed,” with no direct route from that panel to the exact worker traceback that identified the subclass-routing bug. Keep the conservative retry guard, but make the existing request ID/error code and worker failure details easier to inspect in a bounded, user-facing disclosure. This is a **new observed UI gap**, not part of the current frozen build. Evidence: `artifacts/maintenance/port19-ace-route-blend/{native-failure-read.json,native-failure-settled.png}` and the exact worker log retained in the installed distro.

**PORT19-15 narrow Audio Studio status placement, 2026-09-25.** The same failed request at a 900 px native viewport has no horizontal overflow or page error, but the full request form remains tall and the Request & Status panel falls below the visible form; a failure can be missed without scrolling. Keep advanced engine parameters available, but surface the active failure/status near the request action at narrow widths. This is a usability finding for a later UI batch, not a reason to alter the in-progress immutable candidate. Evidence: `artifacts/maintenance/port19-ace-route-blend/{native-failure-narrow.json,native-failure-900.png}`.

**PORT19-06/10 combined route-and-blend image checkpoint, 2026-09-25.** The five-path candidate covering ACE native-handler subclass routing, selected-clip blend UI, donor ledger and focused regression checks built once in 1,652.199 s. All 2,190 shipped source files matched the frozen manifest; one clean shutdown found zero owned resources. Fresh, Relocated, and Mixed qualification passed in 391.608, 386.438, and 544.153 s. The guarded prepare/register/arm phases accepted build `build-c81d24ff320ce439a5096ff4d72c09009d72d1edbdb67755dc3f8c28bcf0b933` without premature promotion, and one normal launch was issued. State handoff and native Ready are pending; do not relaunch or claim weighted BF16 output or blend-control acceptance yet. Evidence: `artifacts/maintenance/port19-ace-route-blend/{build-result.json,candidate-source-check.json,native-shutdown.json,qualification-progress.json,ace-route-blend-prepare.json,ace-route-blend-register.json,ace-route-blend-arm.json,native-start.json}` and `docs/qualification/ace-route-blend-{fresh,relocated,mixed}-20260924.json`.

**PORT19-15 Audio Studio feedback source follow-up, pending delivery, 2026-09-25.** The 900 px failure screenshot also shows many optional ACE request fields expanded, making the form tall before its status panel. Workspace source now keeps prompt, lyrics, duration and every required input visible while placing secondary ACE controls in a “More sound controls” disclosure; no request parameter is removed. Active errors/uncertain outcomes appear beside the request buttons when the layout stacks. The inspector keeps error code, request ID, operation ID and outcome code in a collapsed technical-details section without exposing a private traceback. The focused creative-operation feedback suite passes 22/22 and JS syntax passes. A three-file source-only overlay (JS, CSS, focused regression) is frozen at `artifacts/maintenance/port19-audio-feedback` but **not installed**; it should be delivered only after the guarded image is Ready and native ACE/blend checks are resolved.

**PORT19-10 blend ledger consistency, pending native acceptance, 2026-09-25.** The keyed-color bound record in `config/product/creative-donor-transfer.json` recognizes source-level keyed screen/multiply and six clip blend modes, but the broader preserved-unbound VME note still lists “keyed non-normal blend” as unavailable. Reconcile that umbrella note only after the selected-clip native control and render evidence establish the exact supported boundary; retain generated/mix waveform and paired-transition limits.

**PORT19-04/05/15 remaining TTS access and search-label checkpoint, 2026-09-24.** Native Rocko reports 21 installed and nine absent optional components, including seven retained TTS engines. Its exact Hub card for `sesame/csm-1b` at `c92a71e1c419772e25be7dc14d952c2521a740ab` reports `gated=true`; the native HF credential status is unconfigured. Installed Python 3.14.7 imports `CsmForConditionalGeneration` and `AutoProcessor` under Transformers 5.15.1/Torch 2.13.0, but no gated weight download, install, or synthesis is claimed. Read-only Hub info shows VoxCPM2, Voxtral, Qwen Omni, XTTS and Bark ungated; VoxCPM2's current head `32279eff...` differs from the donor-pinned `bffb3df5...`, so preserve the exact donor ref until its files are qualified. The CSM search card misleadingly said `PUBLIC` despite the exact repository reporting gated access: source UI now says `CHECK ACCESS` when the search listing does not mark a model gated, reserving the definitive Yes/No for exact repository info. The focused model-workspace suite passed 42/42. This UI correction is source-only until guarded refresh and native readback. Evidence: `artifacts/maintenance/port19-csm-hub-info.{json,png}`, `artifacts/maintenance/port19-tts-hub-inventory.json`, `src/agent_rocko/ui/model-workspaces.js`, `tests/ui/model-workspaces.test.mjs`.

**PORT19-04/05 VoxCPM2 exact content candidate and PORT19-10 ledger correction, 2026-09-24.** The donor-pinned `openbmb/VoxCPM2` revision `bffb3df5a29440629464e5e839f4d214c8714c3d` resolves despite its newer head. Its seven selected assets plus Apache-2.0 README total 4,960,730,184 bytes; two LFS weight SHA-256 values and six bounded downloaded metadata hashes are locked, with a content-only CycloneDX SBOM. The installed `voxcpm==2.0.3+agentrocko.1` import and local-only eager worker path are verified; no weighted load or audio output is claimed. `tts.voxcpm2` catalog/status now point to the staged managed pack, and focused component/TTS checks pass 41/41. The donor video ledger no longer calls keyed non-normal blends unbound after source pixel evidence and native selected-clip Screen preview acceptance; its focused ledger check passes 1/1. A frozen 2,878-file source candidate matches its manifest exactly; Rocko's source-only guard correctly refused the catalog identity change, so a single qualified immutable image build was started with a copied-state catalog transition plan. The running app and installed state remain unchanged until qualification and guarded activation. Evidence: `artifacts/maintenance/port19-voxcpm2-{pinned-info.json,pinned-small-files.json}`, `artifacts/maintenance/port19-voxcpm2-candidate/{qualification.json,tts.voxcpm2.json,tts.voxcpm2.cdx.json}`, `artifacts/maintenance/port19-voxcpm2-lock/{source-qualification.json,source-manifest.json,preparation.json,build-inputs.json,build.log}`, `config/product/component-packs/tts.voxcpm2.json`.

**PORT19-04/28 qualified builder stderr boundary, 2026-09-24.** The first VoxCPM2 qualified-base image attempt stopped after 569.449 s before producing a candidate because Linux pip printed its standard root-user warning on stderr and Windows PowerShell 5.1 treated that native stderr as terminating under `ErrorActionPreference=Stop`. The live component-state SHA-256 remained `714be740d8347271aed6b21fd737e2227ec6ceb3a29ae996b259ab65d5dff075`. The builder now scopes `ErrorActionPreference=Continue` only around the Linux setup subprocess, restores it in `finally`, and treats the captured native exit code as authoritative; actual nonzero setup still throws. PowerShell syntax passed, 48 other builder/dependency checks passed, and the one stale test that assumed the first `finally` was cleanup was corrected and passed separately. The failed attempt logs/receipts are retained with `.attempt1` names; the same reviewed component request and copied-state catalog plan are bound to a newly hash-verified 2,878-file source candidate for one retry. No app launch, install, or weighted VoxCPM2 output is claimed. Evidence: `artifacts/maintenance/port19-voxcpm2-lock/{build-result-attempt1.json,build-attempt1.log,source-manifest.json,source-qualification.json,preparation.json}`, `packaging/build-portable.ps1`, `tests/packaging/test_portable_contract.py`.

**PORT19-04/05 VoxCPM2 qualified-image handoff, 2026-09-25.** The exact copied-state image build passed in 1,751.981 s after the scoped native-stderr correction. The installed app shut down cleanly with zero owned resources; the immutable candidate passed Fresh, Relocated, and Mixed qualification in 404.970, 367.383, and 597.290 s. The reviewed catalog transition committed once at revision 36, and replacement prepare/register/arm accepted exact build `build-737afe44ca34c02f901697467a33b6d01558d8f18bc65e2b1f2b7691d2b61927`. One normal native launch is now in progress under the guardian. Do not relaunch, claim the image Ready, or claim weighted VoxCPM2 output until the guarded state handoff and native checks finish. Evidence: `artifacts/maintenance/port19-voxcpm2-lock/{build-result.json,native-shutdown.json,qualification-progress.json,catalog-adoption.json,voxcpm2-prepare.json,voxcpm2-register.json,voxcpm2-arm.json,native-start.json}` and `docs/qualification/voxcpm2-lock-{fresh,relocated,mixed}-20260924.json`.

**PORT19-04/10 targeted status reconciliation, 2026-09-25.** The historical F5 datasets/PyArrow/fsspec concern is not a present graph blocker: `tts.f5` is a qualified managed pack, and its lock records exact F5/Vocos/Torch/Transformers pins with `unresolved_dependency_specs=[]`, `installable=true`, and no blockers. VME paired transitions already pass through the AR project schema, manual command UI, `plan_transitions`, and FFmpeg compiler; the broad donor ledger's “paired transitions” unbound wording is therefore too coarse. A real native two-visual-clip fade pair render and project inverse later passed; the ledger now distinguishes that accepted case from unverified keyed/animated pairs. Donor `generated` and `mix` beat-source modes remain only declarations/fallbacks; AR's owned beat-analysis runtime intentionally accepts concrete audio artifacts and manual BPM, so true generated/mixed-waveform support requires a bounded artifact path rather than enabling those labels. Evidence: `config/product/{optional-components.json,tts-engine-lock-status.json,creative-donor-transfer.json}`, `src/agent_rocko/{vme_project_store.py,vme_ffmpeg_compiler.py,vme_beat_analysis.py,ui/project-workspaces.js}`, `src/vme_core/bridge_render_contract.py`.

**PORT19-01/23 historical memory snapshot reconciliation, 2026-09-25.** Eleven Sep 19 donor knowledge/block/archival/episode tool records were marked partial because their exact donor namespaces and generic mutation shapes were absent. Current AR source now exposes typed, permission-scoped `memory_search`/`memory_get` and approved, revision-bound `memory_save`/`memory_archive` covering note, knowledge, shared and episode kinds; canonical conversation/execution search remains separate. The focused capsule-memory and recall suites pass 19/19. This establishes present source semantics, not all eleven exact donor aliases or a native installed search/readback; retain PORT19-01/23 Verify/Open until that readback and the rest of the historical snapshot are reconciled. Evidence: `src/agent_rocko/{mediated_orchestrator_tools.py,orchestrator_application_services.py}`, `tests/foundation/{test_capsule_memory.py,test_memory_recall.py}`, `artifacts/maintenance/todo-reconciliation-20260919-donor-items.json`.

**PORT19-26 browser activation boundary, 2026-09-25.** AR's `browser_control.py` has bounded owned sessions, navigation policy, semantic snapshots/actions and artifact screenshots, but `tools.browser-control` and `python.browser-control` remain `pending_ar_qualification`. The current qualified shared-Python graph has ten groups and no browser group; the locked wheelhouse has no Playwright/Camoufox/BrowserForge wheels, and no separately verified browser executable is bundled. This is a concrete installed capability gap behind browser automation and the chat-side browser/canvas goal. [Playwright's official browser documentation](https://playwright.dev/docs/browsers) confirms that each package version needs its matching browser binaries and Linux dependencies. Qualify the selected Python/browser payload through the normal reviewed immutable-component path and test one real owned native session before claiming it available; do not route a Windows browser executable into Linux as an undocumented shortcut. Evidence: `config/product/{optional-components.json,shared-python-graph.json}`, `pyproject.toml`, `src/agent_rocko/browser_control.py`, `config/product/python-wheels/`.

**PORT19-04/17 large-pack transfer boundary, 2026-09-25.** The reviewed component-pack acquisition path uses its own bounded TLS HTTPS stream for Hugging Face `/resolve` assets; it does not call the separate Hub/Xet downloader. Its backend accepts up to 1800 seconds, but the current UI caps one foreground acquisition request at 895 seconds, and an interrupted in-progress blob is discarded while verified completed blobs are reused. VoxCPM2's locked `model.safetensors` is 4,580,080,592 bytes, so native transfer speed may expose a real timeout/resume gap. The approved native VoxCPM2 acquisition later completed all 4.96 GB in about 154 seconds with visible progress and verified reuse; this observed path needs no transport rewrite. Interruption of a partially transferred blob remains unqualified, while completed CAS blobs are retained. Evidence: `src/agent_rocko/component_pack_acquisition.py`, `src/agent_rocko/ui/{app.js,components-client.js}`, `config/product/component-packs/tts.voxcpm2.json`.

**PORT19-26 pinned browser wheel feasibility, 2026-09-25.** The declared Playwright 1.60.0 Linux wheel exists for Python 3.14 and its 47,467,220-byte SHA-256 `1c2bfae7884fb3fb05b853290eab8f343d524e5016f2f1def702acbbdf14c93e` matches [the publisher's PyPI release](https://pypi.org/project/playwright/1.60.0/). Its embedded browser registry calls for Chromium/headless-shell revision 1223; the existing foundation constraints pin Playwright 1.60.0, Pyee 13.0.1, Greenlet 3.5.5 and typing-extensions 4.16.0. Exact target wheels were downloaded into `artifacts/maintenance/port19-browser-candidate/wheels` for a later qualification candidate; an unconstrained Greenlet 3.5.6 wheel was discarded after noticing the pinned 3.5.5 constraint. This is **wheel feasibility only**: no browser group, Linux executable, browser session or native UI behavior is qualified or installed, and the in-progress VoxCPM2 image remains unchanged. Evidence: `artifacts/maintenance/port19-browser-candidate/inspect-wheel.py`, `packaging/linux/requirements/qualified-foundation-cp314.lock`, `config/product/shared-python-graph.json`.

**PORT19-28 qualified VoxCPM2 native launch timing, 2026-09-25.** The single armed replacement reached native Ready on the exact build in 7,512.143 s (125 m 12 s) with no replay. Guardian recorded a 90,044,487,680-byte retained-state archive, about 62 m 29 s from replacement start to data-preserved, 6 m 57 s from image import to restore, and 40 m 10 s from restore start to staged completion. These measured phases, rather than CLI startup or model inference, dominate this launch. Preserve the recovery guarantees while reducing retained-state copy volume/cost in a later bounded storage-lifetime change; do not use repeated full image builds for ordinary UI source changes. Native Ready identity is `build-737afe44ca34c02f901697467a33b6d01558d8f18bc65e2b1f2b7691d2b61927`. Evidence: `artifacts/maintenance/port19-voxcpm2-lock/native-start.json`, `guardian-state/operations.jsonl`.

**PORT19-04/05/15 VoxCPM2 installed and native weighted acceptance, 2026-09-25.** The exact donor-pinned 4,960,730,184-byte VoxCPM2 offer passed a native review with eight HTTPS assets, one Apache-2.0 acceptance and no blockers. One approved acquisition downloaded all eight blobs in about 154 seconds, one Install completed, and the native Verify files action hash-checked all nine pack files with `shared-hardlink` projection and zero isolated-copy bytes. The installed Speech UI loaded `voxcpm2` on RTX 3090 (`cuda:1`), accepted one voice-design request, completed and imported a SHA-256-matched 3.24-second, 48 kHz mono PCM WAV with nonzero signal, then unloaded with zero broker resources, activities, processes or cleanup required. This proves one real weighted voice-design route, not perceptual quality or every voice/reference mode. Native 1441/900 px Install screenshots and Speech screenshots have no page errors or horizontal overflow; the first read-only review probe expected the internal id as a display label and was corrected before any effect. The Install effect succeeded, while its immediate screenshot probe hit a detached rerendered element; a read-only settled observation and independent native Verify action established the actual installed state without replay. Evidence: `artifacts/maintenance/port19-voxcpm2-lock/{native-hub-access.json,native-voxcpm2-review.json,native-voxcpm2-acquisition-receipt.json,native-voxcpm2-install.json,native-voxcpm2-install-observation.json,native-voxcpm2-verify.json,native-voxcpm2-acceptance.json}` and their screenshots/output WAV.

**PORT19-10/11 native plain transition pair, 2026-09-25.** One native compound command added a second visual clip and fade transition pair, rendered a saved MP4, reopened its preview and verified exact bytes/SHA-256 before applying the generated inverse. The named project's media, timeline and output returned to baseline at revision 51; no page errors were seen. This qualifies one plain fade pair, not keyed or animated pair combinations. The first probe's exact-label selector failed after the reversible apply; its finally block restored the original state, and the corrected single native trial passed without replaying that effect. Evidence: artifacts/maintenance/port19-voxcpm2-lock/native-transition-pair-final.json and native-transition-preview-900.png.

**PORT19-15 saved-history and transition-control UI corrections, installed source548, 2026-09-25.** Native saved-history search returned 20 results and opened a 3,881-character archived message, but the message appeared below the result list. Workspace source now scrolls the opened message into view. Native Add Transition controls were visible at 900 px, but the draft paired a text clip with a video clip; workspace source now defaults to adjacent visual clips on the same track and offers visual clips in the From/To selectors while preserving an existing unsupported value visibly for review. Focused JS checks pass 81/81 and the creative ledger test passes 1/1. A five-file guarded source refresh installed without dependency or component-state changes; one normal relaunch reached Ready in 174.537 seconds. Native history search/open shows the full message at viewport top 163.5 px, and the 900 px transition draft selects qa-video/None with only visual options. Both 900 px views have no horizontal overflow or page errors; no project edit or render was repeated. Evidence: artifacts/maintenance/port19-voxcpm2-lock/native-history-readback-final.json, native-transition-controls-select.png; artifacts/maintenance/port19-source548/{preflight.json,installation.json,native-start.json,native-ui-accept.json,native-history-reveal-900.png,native-transition-draft-900.png}.

**PORT19-11/15 saved render export readback and filename defect, 2026-09-25.** Native source548 reopened completed render vme-render-operation-656c4183-5691-4bd3-b169-00843db0a8af after restart, showed Completed, and followed Open video to the exact SHA-256 Media artifact. The 900 px Player screenshot has a visible Download artifact link, no horizontal overflow or page errors. No second render or physical file download occurred. The HTML download name was artifact-49ad70bc784da615 without .mp4, which is unfriendly for an exported video. Workspace app.js now gives recognized media types a safe hash-based filename with the correct extension and a concise Download video/audio/image/file label; JS syntax passes. The empty Render status now points to finished videos in Media. Source549 installed the name/label and Render hint; native 900 px readback confirmed the exact .mp4 download attribute and suggested filename. The actual browser download was canceled because the content route returned 403 for an anchor navigation, while media-element GETs were admitted. A read-only same-page fetch reproduced 403; no second render occurred. Source backend now admits only cookie-authorized same-origin navigation to the existing exact artifact route, retaining loopback, host and capability checks. One focused server test passes for document/empty navigation and cross-site rejection; Ruff passes. Source550 installed the narrow backend correction and passed one native byte/hash download; this specific export path is accepted. Evidence: artifacts/maintenance/port19-source548/{native-video-render-read.json,native-render-reopen-export-read.json,native-render-reopen-export-900.png}; src/agent_rocko/ui/app.js.

**PORT19-11/15 native export diagnosis, 2026-09-25.** Source549 relaunch reached Ready in 167.618 seconds with package/component identities unchanged. Native Video Editor reopened the saved completed render, the Player showed Download video, and the browser suggested artifact-49ad70bc784da615.mp4; 900 px layout had no overflow or page error. Download.save_as was canceled. The exact UI content URL returned 403 on a read-only page fetch, isolating the route mismatch; an additional diagnostic click was also canceled without a physical file. The backend correction was subsequently installed in source550 and the exact native export passed; see the accepted checkpoint below. Evidence: artifacts/maintenance/port19-source549/{preflight.json,installation.json,native-start.json,native-export-download.json,native-export-route-read.json,native-export-headers.json,native-export-download-900.png}; src/agent_rocko/{served_ui.py,first_party_ui.py}; tests/foundation/test_served_ui.py.

**PORT19-11/15 physical video export accepted in source550, 2026-09-25.** The three-file guarded source refresh installed the corrected native content route with the same build, package graph and component state; one clean shutdown and one normal 154.595-second relaunch reached Ready. The focused served-UI route check passed 1/1 and Ruff passed. Native Video Editor reopened the earlier completed render after restart; its empty status points to Media. The Player offered Download video with a safe .mp4 name. One browser download saved 15,311 bytes as artifact-49ad70bc784da615.mp4, matching the immutable artifact SHA-256 49ad70bc784da6154a07b18c22f12bf8f2f85570b814c8e111f1a6326a813bb6. The inspected 900 px screenshot has no horizontal overflow or page error. No render/model work was repeated. This accepts one video export; it does not prove every media type or the 8 GiB import ceiling. Evidence: artifacts/maintenance/port19-source550/{preflight.json,installation.json,native-start.json,native-export-download.json,native-export-download-900.png,native-export-video.mp4}.

**PORT19-28/29 retained-state composition and safe speed boundary, 2026-09-25.** The guardian archives /var/lib/agent-rocko, /var/cache/agent-rocko and /var/log/agent-rocko as one uncompressed persistent-state tar before replacing the WSL image, then restores it into the new generation; the previous image export remains a separate recovery fence. A read-only live du inspection found about 24.60 GB in component-pack views, 24.62 GB in product artifact blobs, 24.57 GB in component-pack cache, 17.77 GB in the vLLM Hugging Face cache (Qwen GGUF/VAE), and 5.15 GB in installed component runtime views. Directory figures may overlap through hardlinks and must not be summed as unique data. These are retained packs/models/artifacts, so deleting or silently excluding them would weaken the user's library and recovery guarantees. The 90.04 GB archive and measured 125-minute guarded replacement remain a real performance gap. Use guarded source refresh for code-only changes and batch unavoidable dependency/catalog image replacements; storage architecture or reference-safe reclamation needs a separate proved preservation plan, not a blind tar exclusion. Evidence: native/windows_guardian/src/main.rs archive_wsl_persistent_state/restore_wsl_persistent_state, guardian-state/operations.jsonl data-preserved phase, artifacts/maintenance/port19-voxcpm2-lock/native-start.json, and the live read-only du command on 2026-09-25.

**PORT19-26 browser image candidate, 2026-09-25.** The isolated Linux CPython3.14 Playwright 1.60.0 candidate now opens and closes a real Chromium 148.0.7778.96 headless-shell page after the seven missing Ubuntu runtime libraries are supplied from isolated exact .deb files; the live app remains unchanged. Workspace source pins the two new Python wheels, the Chromium revision-1223 107,297,912-byte payload archive and binary hash, adds a qualified browser graph/catalog candidate and an image-only installer with bounded archive extraction and Linux-library verification. Automatic executable discovery now selects only the revision declared by the installed Playwright package, avoiding a newer incompatible cache entry. Browser-control, graph and optional-component suites pass 41/41; Ruff, Bash syntax and exact wheel verification pass. This is a **prepared source candidate**, not an installed native browser session: an immutable dependency-changing image, catalog adoption, guarded activation and native owner/session/navigation/screenshot acceptance remain PORT19-26 Verify. Evidence: `artifacts/maintenance/port19-browser-candidate/{qualification.json,os-deps-candidate.json,probe.py}`, `config/product/browser-runtime/chromium-headless-shell-1223.{json,tar.gz}`, `packaging/linux/install_browser_runtime.py`, `src/agent_rocko/browser_control.py`.

**PORT19-10 keyed transition-pair boundary, 2026-09-25.** The earlier ledger called keyed pairs unverified; targeted source review shows a stronger fact: `vme_ffmpeg_compiler._validate_key_color_cut_composition` explicitly rejects every paired transition containing a keyed clip. The compositor's pair path uses xfade followed by layer overlay and does not carry a proved keyed alpha mask through the crossfade. Preserve the rejection until a bounded alpha-aware composition and real rendered-pixel acceptance exist; the passing plain fade pair and separate keyed endpoint/color/blend tests do not establish paired-key parity. This remains an in-scope open gap, not a failed native trial. Evidence: `src/agent_rocko/vme_ffmpeg_compiler.py`, `tests/foundation/test_vme_ffmpeg_compiler.py`, `tests/foundation/test_vme_key_color_modes.py`, `artifacts/maintenance/port19-voxcpm2-lock/native-transition-pair-final.json`.

**PORT19-15 settled native Chat/Canvas layout, 2026-09-25.** Source550's running WebView was captured at 1441 and 900 CSS pixels without changing the saved Canvas or chat draft. A first timed snapshot caught the normal “Resolving the selected workspace” state and is retained only as loading-state evidence; the corrected read-only probe waited for Primary workspace and Canvas details before capture. Both settled Canvas screenshots show its saved artifact card and inspector, no page error or horizontal overflow. The 900 px workspace keeps two usable columns with vertical scrolling; broader browser-preview and interaction usability awaits browser activation. The earlier apparent `Â·` in a PowerShell-decoded source view was a console rendering artifact: UTF-8 inspection confirmed the correct U+00B7 middle dot, so no code change or issue remains for that label. Evidence: `artifacts/maintenance/port19-browser-image/{native-canvas-baseline.json,native-canvas-settled.json,native-canvas-settled-1441.png,native-canvas-settled-900.png}`.

**PORT19-26 isolated AR-driver acceptance, 2026-09-25.** Beyond the raw Playwright page smoke, the exact candidate Python/browser payload now passes AR's own `DefaultBrowserDriverFactory` availability and owned-session driver against a temporary loopback HTTP page under an exact private-origin policy. It navigated with HTTP200, returned a one-node semantic snapshot, captured a 5,084-byte PNG, and closed cleanly. The first probe had a test-only attribute typo before driver launch; the corrected single real trial passed. This remains isolated candidate proof, not native installed Canvas acceptance. Evidence: `artifacts/maintenance/port19-browser-candidate/{probe-ar-driver.py,ar-driver-smoke.json}`.

**PORT19-15/26 private browser origin control, 2026-09-25.** Canvas offers “Configured private origin” and says the site must be allowed in browser settings, but current browser policy reads only the startup `AR_BROWSER_PRIVATE_ORIGINS` environment variable and no user-facing setting appears in the product UI source. Public browsing remains available; private/loopback automation has a manual-control and copy gap. After native browser activation, expose or accurately explain the supported exact-origin configuration and test one owner-approved private navigation. Do not silently weaken the public-address rejection. Evidence: `src/agent_rocko/{browser_control.py,ui/canvas-workspace.js}`, targeted source search on 2026-09-25.

**PORT19-15/26 private-origin copy correction, source-only, 2026-09-25.** Canvas now disables the private-origin policy when zero origins are configured and names the actual `AR_BROWSER_PRIVATE_ORIGINS` startup setting instead of implying a browser settings page exists. The policy and public-address rejection are unchanged. JS syntax and the focused Canvas workspace suite pass 4/4. This edit is not in the frozen browser image candidate currently building; native visual acceptance and a true user-facing origin editor remain open.

**PORT19-26/28 browser image Fresh qualification interruption, 2026-09-25.** The 15.012 GB disposable browser image built once in 3,261.127 s with 185/185 locked Python packages matched and 2,199 shipped source files hash-matched; normal state was untouched. Clean native shutdown found zero owned resources. The first Fresh profile imported and started the candidate, then failed its sixteen health calls because the remote credential's eight-request limit was exercised by exactly eight worker threads and one request received `ingress.concurrent_limit`. Four earlier Fresh profiles with the same exact qualifier SHA passed that check, so this is a brittle at-limit qualification race, not evidence of a browser-driver failure. The source-only qualifier now issues a 16-concurrent test credential while still exercising eight simultaneous calls; syntax passes. The failed evidence is retained, and one separately named Fresh reattempt on the unchanged candidate is the next diagnostic. Do not call the image qualified or installed yet. Evidence: `artifacts/maintenance/port19-browser-image/{build-result.json,candidate-source-check.json,qualification-progress.json,fresh-qualification.log}`, `docs/qualification/browser-image-fresh-20260925.json`, `packaging/linux/qualify_fresh_portable.py`.

**PORT19-26 browser image qualified and armed, 2026-09-25.** The same immutable candidate passed one preserved-evidence Fresh reattempt (360.719 s, including 16/16 concurrent health calls), then Relocated (338.907 s) and Mixed (547.359 s). The initial failed Fresh receipt remains; the test-credential headroom correction is source-only and not represented as installed. The reviewed catalog transition committed once at revision 38 with no replay, and the exact build `build-5ba51166…` passed prepare/register/arm with its qualification and Linux record hashes matched. One normal launch was issued at 10:38:47 UTC; the guardian's retained-state handoff and native Ready are pending. Do not claim a native browser session, UI acceptance, or changed startup timing until this launch finishes. Evidence: `artifacts/maintenance/port19-browser-image/{qualification-progress.json,qualification-progress-first-failure.json,catalog-adoption.json,browser-prepare.json,browser-register.json,browser-arm.json,native-start.json}`, `docs/qualification/browser-image-{fresh-attempt2,relocated,mixed}-20260925.json`.

**PORT19-15/26 Canvas browser label correction, source-only, 2026-09-25.** A source review found that **Refresh page** only refreshes the semantic snapshot and screenshot; it does not reload the website. URL nodes also said **Public URL** even though the controlled browser supports an explicitly configured private-origin policy. Workspace source now uses **Update view**, **Web address**, and **Open externally**, with short navigation-policy help. These copy changes are not in the frozen browser image being activated; batch them into the next guarded source refresh and verify the native panel once it is Ready. The browser policy and supported actions are unchanged.

**PORT19-15 Canvas Add-panel handoff, source-only, 2026-09-25.** Native browser QA exposed that a newly added URL node remains behind the Add inspector, so the user must reselect its card before the Browser controls appear. Workspace source now selects the new node's inspector after saving. The frozen browser image still has the old behavior; the native QA uses an explicit card selection, and the pending UI fix must be included in the next source refresh. The first two native browser QA receipts stopped before opening a session because of test selectors/flow assumptions; the temporary node from the second attempt was removed and the broker was idle. Evidence: `artifacts/maintenance/port19-browser-image/native-browser-acceptance{,-attempt2}.json`.

**PORT19-15/26 native browser acceptance and page-size gap, 2026-09-25.** The native Install page identifies `tools.browser-control` as `INSTALLED`; the first read-only checker expected mixed-case `Installed` and returned false solely for capitalization. Its 900 px screenshot has no overflow or page errors. The corrected Canvas trial opened `https://example.com/` in AR's owned Playwright/Chromium backend, displayed a loaded screenshot at 1441 and 900 px, then closed the session and removed its temporary URL node. The resource broker returned to zero active resources, activities, processes and cleanup needs; no page errors or horizontal overflow occurred. The screenshots show a real usability gap: the fixed 1280 px browser viewport shrinks page text heavily in the narrow inspector. Pending workspace source adds collapsed, bounded width/height controls (320–1920 by 240–1080 px) while retaining the 1280×800 default; the backend already supports that range. JS syntax and four focused Canvas checks pass. These UI changes are not in the current frozen image and need one guarded source refresh/native check. Evidence: `artifacts/maintenance/port19-browser-image/{native-browser-catalog-read.json,native-browser-install-900.png,native-browser-acceptance-attempt3.json,native-browser-panel-attempt3-1441.png,native-browser-panel-attempt3-900.png}`.

**PORT19-15/26 browser source refresh and native controls, 2026-09-25.** One three-file guarded source refresh installed the private-origin copy/disabled option, Add-to-Selection handoff, Web address/Update view labels and bounded page-size controls on the exact qualified browser image. The refresh took 91.245 s, retained 475 external packages and component state, and its single normal relaunch reached Ready in 86.340 s. Native Canvas added one temporary public URL node and showed its Browser controls without a second card selection; the unconfigured private-origin option was disabled and its startup-setting help was visible. A 390×844 owned Playwright page loaded Example Domain with a 390 px screenshot; 1441/900 px screenshots had no horizontal overflow or page errors. The session closed, the QA node was removed, and the broker returned to zero active resources, activities, processes and cleanup. Two earlier QA attempts failed on the test's asynchronous helper-text assertion before opening a browser and cleaned up their nodes; they do not indicate product failures. Evidence: `artifacts/maintenance/port19-browser-source-refresh/{preflight.json,installation.json,native-start.json,native-browser-ui-attempt3.json,native-browser-ui-attempt3-1441.png,native-browser-ui-attempt3-900.png}`.

**PORT19-28 measured normal startup after browser activation, 2026-09-25.** The qualified stopped guardian update retained the prior executable and changed only the Windows guardian binary, not the Linux runtime envelope. Its first normal launch timing event measured 72,690 ms inside the guardian: 511 ms initial setup, 0 ms preflight, 5,634 ms WSL-generation check, 7 ms envelope verification, 6 ms process spawn and 67,038 ms waiting for runtime Ready. The external launch-to-Ready receipt was 86.340 s. This sample narrows ordinary startup cost to the runtime-readiness interval; it does not explain that interval or justify removing integrity checks. The 145-minute prior browser-image activation was a separate 104.95 GB retained-state replacement, not ordinary startup. Evidence: `guardian-state/operations.jsonl` event `guardian.runtime.startup-timing` for `build-5ba51166…`; `artifacts/maintenance/port19-browser-source-refresh/native-start.json`; `guardian-state/guardian-updates/b22dae0563c8449df86e63e5d9737ae5cbea5ae232c30652f80fb40898bfb9a5/update.json`.

**PORT19-15 browser preview legibility, pending source delivery, 2026-09-25.** The accepted 390×844 native screenshot exposed a separate CSS problem: the full tall page is fit inside a 320 px-high image, so text remains tiny despite the narrower page width. Workspace source now places the image in a 420 px scrollable viewport at fitted width, with Save to Canvas outside the scroll area. JS syntax and four focused Canvas checks pass. This is source-only after the accepted refresh and needs a later batched guarded delivery plus one visual readback; the installed app still has the squeezed preview. Evidence: `artifacts/maintenance/port19-browser-source-refresh/native-browser-ui-attempt3-{1441,900}.png`, `src/agent_rocko/ui/{canvas-workspace.js,app.css}`.

**PORT19-26 model-tool and PORT19-28 timing reconciliation at pause, 2026-09-25.** Current source already exposes approval-required `application.browser.control.effects` to the master mediated catalog, while the browser specialist intentionally receives only `application.browser.control.observe` for status and owner-scoped session lists. The installed native browser session proves manual Canvas operation; a real main-orchestrator browser-effect call has not been accepted. On the last normal start, two AR `wsl.exe` processes were created around 13:29:31 UTC; the current distro first milestone appeared at 13:30:26 UTC and reached listener at 13:30:37.832 UTC after 12.288 seconds of Python startup. Thus most of the guardian's 67.038-second runtime-ready wait preceded Python composition, consistent with the persistent-shell/WSL cold-start interval; a low-level WSL cause is not proven. No extra restart or startup code change was made. The user then requested a stop, and the exact clean shutdown completed with zero AR-owned processes and stopped distro. Evidence: `src/agent_rocko/{mediated_application_services.py,harness_routing.py}`, `tests/foundation/test_mediated_application_services.py`, `guardian-state/operations.jsonl`, `artifacts/maintenance/port19-browser-source-refresh/native-start.json`, `artifacts/maintenance/port19-takeover-20260925/clean-shutdown.json`.
