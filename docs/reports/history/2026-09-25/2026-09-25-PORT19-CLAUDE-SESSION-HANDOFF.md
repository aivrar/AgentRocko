> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

**Resume checkpoint, 2026-09-26 (latest):** Read [2026-09-26-PORT19-POST-CLAUDE-REVIEW.md](2026-09-26-PORT19-POST-CLAUDE-REVIEW.md), then Claude report sections 5.4 and 6 and the scorecard. Claude lifecycle/archive work is reviewed and repaired; Media Export/Storage cleanup now has full source-app browser evidence. Four scope decisions remain approved. Combined delivery and installed/Omni qualification remain pending; preserve retained state and current source changes. No new build/activation/download.

**Resume checkpoint, 2026-09-26:** Continue from [2026-09-26-PORT19-COMFY-QUEUE.md](2026-09-26-PORT19-COMFY-QUEUE.md). Owned queue controls and two related cancellation/parser defects are complete in source; tests and source UI screenshots pass. Next reconcile Comfy upstream history cleanup and independent model unloading, then the recorded broader source gaps. No build, activation or model work; installed acceptance remains pending. Preserve existing source work and follow the efficiency/testing rules.

**Latest checkpoint, 2026-09-26:** Comfy bounded waiting and its manual controls are now source-implemented and verified. Explicit upstream failures take precedence over contradictory completion flags. See [2026-09-26-PORT19-COMFY-WAIT.md](2026-09-26-PORT19-COMFY-WAIT.md) for evidence and next queue/lifecycle gaps. The editor continuation below remains complete in source. No image build or activation.

**Latest continuation, 2026-09-26:** Analyzed beat editing is now implemented and verified in source, following group dragging and CPU minterpolate. See [the current review and evidence](2026-09-26-PORT19-VME-REVIEW.md). Earlier analyzed-editing-open notes below are historical; RIFE/AI upscale and the wider source backlog remain open. No build or activation.

**Additional completed donor item, 2026-09-26:** Explicit CPU minterpolate is now source-implemented, resource-budgeted, real-FFmpeg tested and exposed in the output UI. RIFE/AI upscaling remain open. The latest complete review/resume record is [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md); all changes remain unbuilt/unactivated.

**Latest continuation, 2026-09-26:** Claude's editor additions have been reviewed and repaired; selection group dragging is now source-verified. Read [2026-09-26-PORT19-VME-REVIEW.md](2026-09-26-PORT19-VME-REVIEW.md) first, then the scorecard. Analyzed beat editing and interpolation/upscaling remain open. No build/activation/download; the app remains stopped. Earlier notes below are historical where this checkpoint supersedes them.

**Continuation boundary, 2026-09-25.** Current changes are source-only. Canvas dispatch/approval preservation, Comfy selected-run cancellation, image validation and generated API contracts have passed their focused checks; Comfy source UI screenshots cover 1441/900/480 px. The pytest lastfailed cache still lists two obsolete VME test IDs that no longer exist (echo budget and keyed fadeblack); current tests are named test_echo_transition_preroll_is_rejected_before_unbudgeted_filters and test_keyed_color_fades_change_subject_without_covering_lower_track. Do not treat stale cache entries as new failures or rerun unchanged renders for them. The old LM Studio rejection entry is separate. Next substantive donor gap inspected: workspace_preview_start/status/stop in retained tools/browser_tools.py:2604 onward starts an existing package.json script, caps initial/status waits to 25 seconds, binds the exact ready loopback URL, and stops the preview on turn close. AR still needs that ownership/lifecycle/browser-navigation composition; resource_governed_native_process.py provides the existing broker/containment execution base, but no preview authority was added in this batch. Do not substitute an unmanaged HTTP process. Also retain Comfy wait/queue-selection/lifecycle reconciliation and Omni archive-export/retention gaps. No final packaging, activation, installed UI verification, GPU load or download has occurred.

**Claude, 2026-09-26 (read first):** everything Claude did after reviewing Codex's batches is in [2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md](2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md) — review findings and fixes (browser specialist projection, stale discovery/Omni pins, live-preview redraw), full-suite triage, and the VME editor parity work (text style/animation, motion presets, media multi-select → timeline, beat tools, layer effects, effect copy/paste, Clear, Overwrite/Insert/Free edit modes) with tests, edit scripts and the reusable source-browser harness. Its §3 lists what is left.

**PORT19-12/24/26 image metadata validation, 2026-09-25 (source-only).** Added artifacts.read image_validate over the existing exact artifact GET route. It verifies CAS integrity, the donor 20 MiB bound, and PNG/JPEG/GIF/WebP/BMP signatures; it returns only identity/type/size, never base64 or host paths. Exact donor review corrects the old ledger claim that this utility decoded images/reported dimensions; the deprecated read_image_as_base64 is the same metadata-only behavior. Media Library Check image uses this service for supported bounded images; other files retain Verify integrity. Starting a new verification clears the old success badge. Focused spoofed PNG/WebP, oversized-before-I/O, corruption and client-contract checks passed. The initial guessed client route was rejected by generated-API validation and corrected to the existing identity route; an authenticated HTTP regression now exercises that exact path. API contracts and ledger pins regenerated. Current TQ source totals: 31 composed +148 conditional =179 equivalents, 121 partial, five deferred/out-of-scope missing. This is source transfer, not installed acceptance or a completion percentage. Evidence: tests/foundation/test_image_artifact_validation.py, tests/ui/artifact-client.test.mjs; artifacts/maintenance/port19-image-check/ledger-update.json. Media UI/native screenshot acceptance remains for final coherent delivery; no image build, activation or model load occurred.

**PORT19-08/12/15/26 Comfy batch cancellation, 2026-09-25 (source-only).** Added cancel_batch for 1-25 explicit distinct AR operation IDs, validating every identity before effects and retaining exact prompt/process-generation fencing. Each selected run returns its operation or error; a failed cancellation does not hide successful siblings. Saved runs now has selection checkboxes, terminal-state disabling and inline per-run outcomes. Foreign/missing/duplicate/excessive identities, refusal to interrupt sibling work, successful queued cancellation, unselected preservation and terminal replay are covered by three focused runtime/API checks; 14 Comfy client checks pass. Source Chromium screenshots at 1441/900/480 verify two selected IDs, partial-failure feedback, terminal disabling, unselected preservation, paging and no overflow/page errors. A grid keeps long run names aligned with their checkbox. Effect remains approval-required; API examples expose the new action. Evidence: tests/foundation/test_comfy_batch_cancel.py; artifacts/maintenance/port19-comfy-batch/{source-comfy-batch-check.json,source-comfy-batch-*.png,ledger-update.json}. Ruff found only the already-known E731 at comfy_application_services.py:187. No native start, model work, build or activation. The Comfy execution ledger stays partial for the explicitly listed remaining semantics.

**PORT19-24/26 Canvas integration finalized, 2026-09-25 (source-only).** Supersedes the experimental split-tool note below: the existing application.canvases.manage tool identity and effect approval remain unchanged. Draft compilation/preview now uses canvases.read through POST /api/v1/canvases/preview (UI) or the model read tool; mutation actions are rejected there. Real service dispatch exposed immutable nested mappings/tuples that direct handler fixtures missed; the bounded shared compiler now normalizes those forms after size/depth checks. Ten compiler/Canvas checks and one authenticated HTTP/read-scope regression passed. API contracts and donor-index catalog hashes are regenerated. No deployment or native acceptance is claimed.

**PORT19-24/26 registration integration correction, 2026-09-25 (source-only).** The new Canvas read/write tool split initially retained mutation action apply as its default. A real mediated-registry test rejected that policy before deployment; default now points to read-only manifest.compile. The regression test proves the read tool cannot dispatch create/apply/transition. Constructed the entire current mediated catalog successfully (126 tools across 60 capabilities) without invoking any handler, process or model. Browser action dispatch also now rejects non-text actions explicitly before set membership, returning a bounded request error rather than a Python type failure. Existing images remain untouched.

**PORT19-01/23/24 memory ledger reconciliation, 2026-09-25 (existing implementation/evidence; no new memory code).** Exact donor memory_tools review and current capsule_memory/orchestrator services confirm eight formerly partial records already have typed AR equivalents: knowledge save/list, archival note save, episode save/search, and block read/get/list. Existing source333?338 permission, revision, quota, episode, model-tool and native UI evidence is retained rather than rerun. Replaced the stale claim that no model-callable memory mutation exists. Kept real remaining differences explicit: embedding/meaning-based ranking, block-specific description/size/keeper semantics, and shared global namespace/all-agent summary versus AR's explicit capsule grants. The four-donor endpoint directory's sole stated gap was out-of-scope Media Buddy; that record now reflects actual in-scope coverage. Nine partial records -> conditional; current TQ source totals: 31 composed, 146 conditional (177 equivalents), 123 partial, five deferred/out-of-scope missing, 43 intentional retirements/rejections, one implementation-only. This is semantic reconciliation, not nine newly built features or a completion percentage. Evidence: docs/reports/harness/2026-09-13-TQ-MEMORY-PORT.md; tests/foundation/test_{capsule_memory,memory_metadata,memory_episodes}.py; artifacts/maintenance/port19-memory-reconciliation/ledger-update.json. Older report A337-03 claiming missing checkpoint prepare/compare/review UI is also stale: current ui/workspace-checkpoints.js exposes all three; do not implement them again. General project preview-server authority remains a separate partial gap.

**PORT19-08/12/15/26 Comfy saved-run history, 2026-09-25 (source-only).** Added comfy.workflows history through the existing durable operation store, bounded to 10 rows by default/25 maximum with keyset paging. It returns normalized observations without contacting, starting or replaying the private Comfy runtime. Restarted unconfirmed work stays indeterminate until explicitly refreshed. Workflows > Saved runs can reopen a prior run, open saved Media output, read events, refresh or use the existing exact cancel control. Terminal runs disable Cancel. A persisted-run test with the private server closed passes; 27 related UI checks pass. Real source screenshots at 1441/900/480 px exposed long-ID overflow in the new run button; wrapping was fixed and the same bounded UI check passed with no overflow/page errors, correct paging and output handoff. Evidence: tests/foundation/test_comfy_history.py; artifacts/maintenance/port19-ace-ranked/{source-comfy-history-check.json,source-comfy-history-*.png,comfy-history-ledger.json}. Ruff reports only the pre-existing unrelated E731 at comfy_application_services.py:187; no speculative cleanup performed. No native/image/inference work. Comfy batch cancellation and upstream cleanup/model-lifecycle equivalence remain explicitly partial.

**PORT19-01/12/24/26 typed browser and Canvas draft validation, 2026-09-25 (source-only).** Four retained donor compile/preview utilities now use one small shared module backed by the existing JSON Schema library. browser.control plan.compile/plan.preview and canvases.manage manifest.compile/manifest.preview validate closed typed drafts, insert valid declared optional defaults, and return canonical input/schema/payload digests with an optional bounded diff. They neither execute nor publish; schema validity is not authority. Finite fractional/negative controls are admitted for AR geometry; external schema references, regex patterns, unknown keywords, excessive depth/count/bytes and nonfinite values are refused. Post-default validation catches enum conflicts. Manual controls are in collapsed Canvas Browser tools > Plan validation, with Browser/Canvas selection and stale-result clearing. Canvas create/apply/transition remain effect-gated. Nine focused compiler/Canvas checks, three permission-projection checks, five Canvas UI checks, source controls in real isolated Chromium and Ruff pass. No image build, model work or installed/native claim. Evidence: src/agent_rocko/typed_artifact_plans.py; tests/foundation/test_browser_plan_compile.py; artifacts/maintenance/port19-browser-extras/{plan-ledger-update.json,canvas-plan-ledger-update.json,observation-check.json,source-plan-480.png}. TQ source disposition: 31 composed + 137 conditional = 168 composed equivalents, 132 partial, five deferred/out-of-scope missing, 43 intentionally retired/rejected, one implementation-only. Counts measure uneven semantic records, not app completion percentages. Next: continue genuine remaining partial equivalents (Comfy management/execution and ordinary project preview/creative flows need exact reconciliation); generated/true-mixed beat waveforms remain an explicit AR enhancement beyond the donor first-clip fallback. Keep final build/qualification/activation deferred until the source scope is complete; no repeated successful weighted trials.

**PORT19-01/12/26 historical browser observations and layout inspection, 2026-09-25 (source-only).** Added snapshot.save/load/list through the existing browser service and artifact store, plus bounded layout.inspect adapted from TQ. Saved observations are owner-scoped, persist across session/store restart, and omit input values, URL queries and reusable click refs; loading never changes the live page. Layout inspection exposes geometry/fixed computed styles for at most 12 selectors and four matches each, with no arbitrary script input. Collapsed Canvas controls expose both features. Three new service/persistence/bounds checks, ten existing browser extras checks, five Canvas checks and real isolated Chromium geometry/selector/error cases pass. Inspected source screenshots at 900/480 px, no overflow or page errors. TQ partial 139 -> 136; composed/conditional equivalents 161 -> 164, with the same five explicitly deferred/out-of-scope missing records. Evidence: artifacts/maintenance/port19-browser-extras/{observation-check.json,source-observations-*.png,observation-ledger-update.json}. No installed/native qualification, image build or model work. ACE ranked UI integration also corrected the strict client response contract and verifies exact scorer identity; eight Omni client checks pass, and real source workspace screenshots at 1441/900/480 px show visible candidate/scorer controls and disable generation for an unloaded scorer. Evidence: artifacts/maintenance/port19-ace-ranked/{source-ui-check.json,source-ranked-*.png}. Remaining work continues against genuine partial equivalents; unchanged successful tests/builds are not being repeated.

**PORT19-06/12 ACE-Step ranked generation, 2026-09-25 (source-only).** Reconciliation of the partial Omni audio record found one concrete missing donor path: ACE candidate generation followed by CLAP ranking on a separate Audio Lab worker. AR now composes this through its existing ranked-operation persistence, candidate artifacts, progress, recovery and cancellation, with an explicit loaded-scorer dropdown. Both workers are locked in deterministic order under one deadline; partial acquisition releases all locks, and cancellation reaches either active worker. Candidate generation remains sequential to bound VRAM. Seven focused ACE/worker-session checks, 21 related UI checks, eight engine-catalog checks and the additional ambiguous-score recovery case passed; nine existing ranked/schema checks passed before the final schema-label-only change. The recovery fixture initially supplied an unsupported engine_id to the existing operation-only recover contract; corrected the fixture, not the API. No weights downloaded, GPU inference, image rebuild or native acceptance is claimed. New source: tests/foundation/test_omni_ace_ranked.py; adapted omni_application_services.py, omni_generic_generation.py, omni_private_worker.py, ui/creative-workspaces.js and config/product/omni-engines.json. Older ledger wording that all ranking/scoring/inpainting/cover/sampler functions are absent is stale; the remaining exact action matrix is being reconciled before changing that partial disposition.

**Browser port continuation, 2026-09-25 (source verified; not installed).** Added bounded explicit downloads, redacted HAR and Playwright trace exports, immutable owner-scoped HAR recipes (derive/list/get/preview), and collapsed manual Canvas controls for these plus existing upload/device/journal/route/codegen features. Real isolated Chromium verified capture redaction, exact downloaded bytes, oversize rejection, restored download prohibition and temporary-file cleanup. Source screenshots at 1441/900/480 px show no overflow or page errors; recipe edits remove stale URL previews. Meaningful service regressions cover ownership, stale references, exact parameters and persistence. Fixed failed-upload reference invalidation and portable default upload filenames. Ledger missing count 13 -> 5 (8 conditionally composed source equivalents); installed acceptance remains pending final coherent delivery, not complete production qualification. Evidence: artifacts/maintenance/port19-browser-extras/{capture-check.json,source-tools-check.json,source-tools-*.png,ledger-update.json}; tests/foundation/test_browser_{capture,recipes,control_extras}.py. VME live-preview integration remains source verified in artifacts/maintenance/port19-vme-live-preview/. No image rebuild, activation, model download or native app start was performed. Continue remaining VME/scorecard gaps, then one final build/qualification/activation. Saved recipes do not auto-execute; login/signup and Media Buddy remain deferred/out of this four-donor scope.

# Agent Rocko donor port — Claude session handoff (live, 2026-09-25)

This file is the **current** resume point for the donor-port work done in the Claude Code
session of 2026-09-25. It supersedes the "pause" instruction in
[2026-09-25-PORT19-DONOR-PORT-TAKEOVER.md](2026-09-25-PORT19-DONOR-PORT-TAKEOVER.md), which is
the earlier (Codex) stop checkpoint: the user has since asked for the port to continue.
Read that older file for background on the installed image, guardian timing and QA cautions.
The top notes of [2026-09-06-OVERALL-READINESS-SCORECARD.md](2026-09-06-OVERALL-READINESS-SCORECARD.md)
record each delivered batch.

## User direction (binding)

- Complete the port of the four donors into AR, fitted to AR's architecture, improved where justified:
  TQ Server (`E:/linux/template/app/apps/TQ_Server`), full TTS Server (`E:/tts_server`),
  Omni Studio (`E:/linux/template/app/apps/Omni_Studio`), Linux VME (`E:/video-maker-editor`).
  Windows VME is out of scope.
- Shared dependencies: one shared Python graph, no duplicate dependency stacks.
- **"Don't go super overboard"**: port the code; no big model downloads, per-engine GPU trials,
  or long image activations. **One final image build + qualification + activation at the end.**
- The user supplied two donor audit reports to mine for AR-relevant fixes (see "Current step").
- Constraints: no cleanup / broad `git clean`; don't delete retained packs/artifacts/caches;
  don't replay single-use scripts; preserve saved drafts/projects; keep tokens out of logs;
  **no git commits unless asked**; preserve each file's line endings (Windows Python
  `write_text` converts to CRLF — use `write_bytes`).
- Rocko is **stopped**. Nothing is running in the background.

## Latest user direction (2026-09-25, after the audit reviews)

- **Do not rebuild until the full port is finished.** Testing in the running app may use the quick
  source refresh (`packaging/refresh-portable-source.ps1`), but that guard refuses changes to
  `config/product/optional-components.json` and `shared-python-graph.json` — both differ from the
  installed image (22 new engine packs). A refresh would have to keep the installed copies of those
  two files; verify coherence first.
- **Keep porting.** The user says AR's Video Editor "doesn't look as complete as the donor" — e.g.
  **layers seem limited**. Bring AR's VME editor to donor parity (compare `E:/video-maker-editor`
  UI/timeline with `src/agent_rocko/ui/project-workspaces.js` + `vme_*` services).
- Other agreed port items: browser trace/HAR export (redacted), browser downloads into artifacts
  (bounded), saved web recipes, remaining VME gaps. Leave web login/signup (needs a credential vault)
  and Media Buddy. Big model downloads: user not yet asked/answered — ask before downloading.

### VME layers — done (source only, not yet in a running app)

- Server: `src/agent_rocko/vme_track_mix.py` (layer-setting validation with donor bounds; render-time
  folding of effective volume/mute/solo/opacity/blend/effects/normalize/quality into clips, called
  from `compile_vme_ffmpeg_plan`; `remap_track_references` for beat-source `audio_track` refs).
  `vme_application_services.py`: new commands `renumber_tracks` (exact permutation + inverse) and
  `duplicate_track` (copy settings + clips with UI-supplied ids; drops analyzed beat attachments);
  compound commands flatten one nesting level (inverses flattened; limit 20,000) so undo/redo of
  cascaded deletes works; `update_track` patch `null` now unsets a field. Store validates layer fields.
- UI: new `src/agent_rocko/ui/vme-layers.js` (pure builders, allowlisted in `served_ui.py`), header
  controls in `timelineView` (collapse, lock, mute, solo, settings, up/down, duplicate, delete),
  inline layer settings panel, "+ Video/Audio/Text layer" toolbar buttons, locked layers refuse
  drag/trim/drop/split/delete, visible clip cap 300 -> 2000. `vme-client.js` command list gained the
  two commands (the client requires an exact match with the server list); Command tab has guided
  forms for them. Tests: `tests/foundation/test_vme_layers.py` (13), `tests/ui/vme-layers.test.mjs` (6).
- Not yet visually checked in the native app (do it with the next quick source refresh).

## How work is done here (conventions)

- Each source change is a small reviewed script under `artifacts/maintenance/port19-*/`
  that does exact `old -> new` replacements with a count==1 assertion and preserves CRLF/LF.
  These scripts are **single-use**: they already ran; do not rerun them.
- TQ behaviour ledger updates go through `artifacts/maintenance/port19-connectors/ledger_tools.py`
  (`apply({record_id: fields})` validates with AR's own loaders and re-derives the four-donor
  index, including the production basis: policy version/SHA/counts, specialist projections).
  After ledger changes run `python artifacts/maintenance/port19-connectors/pin_counts.py` to set
  the ledger/index test pins, and update `tests/foundation/test_orchestrator_fabric.py`'s
  `production_composed_equivalent_count` pin.
- Useful checks: `node --test tests/ui/*.test.mjs` (796/796), focused pytest modules.
  Known pre-existing Windows/baseline failures (verified against the pre-takeover snapshot
  `E:/AgentRocko-source-snapshots/ar-source-20260925-pre-takeover.tar.gz`, extracted copy in the
  session scratchpad): git publication (workspace race), native CLI (Linux-only), reasoning
  workflow / recursive coordination / specialist-review / keyword-discovery stale pins, and
  orchestrator-fabric policy 2.14 / mailbox / cancellation / self-build tests. Do not "fix" these
  by weakening assertions without understanding them.

## Delivered in this session (all source-only, not yet in an image)

1. Content packs for 22 TTS/Omni engines (earlier), VME timeline editing, TQ connectors
   (GitHub/Gmail/Outlook/Discord/Telegram/X with encrypted vault + OAuth via the single ingress),
   web search (DuckDuckGo, donor parser, approval-gated), browser extras.
2. Browser (`src/agent_rocko/browser_control.py`, `src/agent_rocko/browser_codegen.py`):
   `extract_html`, diagnostics journal + **donor action journal** (redacted password/OTP fills,
   role/name/nth descriptors), `journal.clear` (approval-gated), `route.set` host blocking,
   six device presets, **`codegen.export`** (Playwright Python/JS/Gherkin -> artifact),
   **`upload`** (1–4 artifacts, 32 MiB, confirm=true, real file-input check). Verified with a real
   Chromium session on example.com (scratchpad `browser_e2e.py`).
3. `web.search` freshness (day/week/month/year) via reviewed fixed-query targets
   (`ReviewedWebTarget.fixed_query`); live DuckDuckGo check returned results.
4. **Routing policy 2.37.0**: `worker.connector-observer` role, `connectors.observe` +
   `connector.github-operations` skills, phases `operation.connector-observation.worker` and
   `operation.connector.github.worker`, read-only projection `application.connectors.invoke.observe`
   (35 projections). `tool_discovery_version_for_binding` maps 2.37.0 -> 26; turn-limit set includes
   2.37.0. Policy canonical size 63.9 KB of the 64 KB bound — **no room for large additions**
   without raising `MAX_ROUTING_POLICY_BYTES`.
5. Ledger now: missing 13, partial 139, conditionally composed 122, composed 31
   (production-composed equivalents 153).

## Remaining TQ gaps (13 missing)

- Browser trace/HAR export (raw traces contain cookies/auth headers — needs a storage decision;
  donor redacts headers in `tq-tool-source/tools/browser_har.py`), browser downloads (AR disables
  downloads by design; left as is).
- Web adapters (derive/get/list/preview), web login/register (need a credential/recipe authority).
- Media Buddy items (not one of the four donors).

## Current step

Reviewing the user's donor audit reports for fixes that apply to AR's adapted copies:
- `E:/tts_server/CODE_AUDIT_FINDINGS.md` -> AR copy under `engines/tts_server/`
- `E:/linux/template/app/apps/Omni_Studio/reports/2026-09-25-full-read-only-code-audit.md`
  -> AR copy under `engines/omni/`
Progress on that review is recorded in the section below as it happens.

## Audit-report review log

### TTS (`E:/tts_server/CODE_AUDIT_FINDINGS.md`, F001–F141, all repaired in the donor)

- AR runs the donor gateway `engines/tts_server/server/tts_api_server.py` + `tts_worker.py` as a
  private engine (see `src/agent_rocko/runtime_supervisor.py`); AR adapters call most job, voice,
  model, worker, project and transcribe endpoints. So gateway/worker findings apply to AR.
  Not applicable: `bridge.py`, `tts.py` CLI, `install_model.sh`/`setup.sh`, donor static UI
  (AR has its own UI), portable-runtime binding (`config.py` donor diff is only that — keep AR's).
- Three-way inputs: base = `config/product/donor-source/tts-backend/` (donor at transfer),
  AR = `engines/tts_server/server/`, repaired donor = `E:/tts_server/server/`.
  Work area (session scratchpad) `.../scratchpad/ttsmerge/` holds `*.ar.py`, `*.base.py`,
  `*.donor.py`, `*.merged.py` (git merge-file output) — scratchpad is session-local; recreate
  with `git merge-file -L AR -L BASE -L DONOR merged base donor` if lost.
- `git merge-file` conflicts: audio_* 0, worker_registry 0, worker_manager 1, job_manager 2,
  config 4 (skip file), tts_worker 21, tts_api_server 21. The donor restructured
  `_handle_pipeline_request`/`_run_pipeline` (split `_prepare_pipeline_request`, atomic worker
  reservation, `_persist_references`); AR extended the same functions (runtime-content gating,
  VibeVoice reference artifacts, project assignment) — resolve semantically, keep AR features.
- Verification harness: donor `server/test_audit_regressions.py` (56 cases) run **inside the AR
  distro** isolated under `/tmp/ar-audit` via scratchpad `ttsmerge/run_donor_tests.sh <engine_dir>
  <test_file>` (redirects AR_* roots; pytest in a private `--target`), then
  `wsl --terminate linbox-Agent_Rocko`. Baseline against AR's current engine: **2 passed,
  16 failed, 38 errors** (AR lacks nearly all repairs). Bridge/CLI cases (≈10) do not apply.
- Leave `linbox-Omni_Studio` alone (the user runs it).

**TTS merge status (in progress, 2026-09-25):**
- Resolutions done and reviewed: worker_registry (clean), job_manager (AR delete kept; GC skips
  running jobs; donor `_read_job` relocation dropped), worker_manager (AR blocked-dict kept +
  Whisper base estimate), tts_worker (21: AR owned-content loaders/Kokoro/VibeVoice/reference prep
  kept; donor None-only params, Whisper `_get_whisper_model` + load/unload endpoints, XTTS
  speakers file), tts_api_server (21 + hand-written pipeline block combining donor
  prepare/reserve/snapshot with AR runtime-content gating, VibeVoice artifacts, project
  assignment; `_ensure_pipeline_worker_ready_sync` never installs — it calls
  `require_observed_runtime_content`), audio_* + new `audio_io.py` taken from the donor.
- Evidence and single-use scripts: `artifacts/maintenance/port19-tts-audit/` (`merged/` = reviewed
  merged modules; `install_merged_engine.py` already ran and wrote `install-manifest.json` with
  base/donor/before/after hashes, preserving per-line CRLF/LF; `test_tts_donor_audit_regressions.py`
  = AR-adapted donor suite, run with `run_donor_tests.sh` in the AR distro: **47 passed, 9 skipped**).
- **Installed into `engines/tts_server/server/`** (hashes in the manifest). The exact pre-merge
  originals are in the pre-takeover snapshot tarball (`engines/tts_server/server/*`, hashes equal
  `ar_before_sha256`) — restore from there if the merge must be backed out.
- AR's own TTS suites: originals 588/588; merged **588/588** after: worker None-only defaults
  written inline (AR tests exec single worker functions, so no `_param` helper), Whisper timestamp
  reset guarded by model, and test updates that follow the donor structure
  (`test_tts_runtime_content.py` Whisper split + `_reserve_worker`, `test_tts_static_planning.py`
  checks `_prepare_pipeline_request`, `test_tts_vibevoice_artifact_references.py` fails the job
  before GC and asserts running jobs survive). Donor-adapted suite in distro: 47 passed, 9 skipped.
- `artifacts/maintenance/port19-tts-audit/originals/` holds the exact pre-merge engine files;
  `install_merged_engine.py` is idempotent (originals + merged → engine, per-line endings).
- **Shared audio core** `src/tts_audio_core/audio_editor.py` (powers `media.audio`, VME waveforms)
  also merged with the donor editor repairs (F094 full-cut rejection, F095/F113 streaming peaks incl.
  tail, F117 stereo preserved, F118 unique temp files, M4A via new `src/tts_audio_core/audio_io.py`),
  keeping AR strict mode/`AudioEditError`. New test `tests/foundation/test_tts_audio_core_repairs.py`
  (skips without soundfile on Windows; **passes in distro** via
  `artifacts/maintenance/port19-tts-audit/run_ar_tests_in_distro.sh <tests>`).

### Omni (`.../Omni_Studio/reports/2026-09-25-full-read-only-code-audit.md`)

- AR carries only the Omni worker/loaders/config (`engines/omni/server/`); AR replaced the donor
  gateway, Comfy orchestration, jobs, bridge and UI. Donor git history was re-initialised, so the
  base is `config/product/donor-source/omni-backend/`.
- Five files merged with **0 conflicts** and installed by
  `artifacts/maintenance/port19-omni-audit/install_omni_repairs.py` (originals/ + merged/ saved;
  `omni-source-transfer.json` ar_sha256 and `omni-comfy-lock-inventory.json` evidence size/hash
  updated). Omni + four-donor suites: 136 passed.
- Next: scan the report's gateway/Comfy/audio findings (H1–H7, M1–M19 and later passes) for the
  same failure patterns in AR's own services (`src/agent_rocko/omni_*`, `comfy_*`, `media_*`).

## Status at last update

- Audit reviews are **done**: TTS repairs merged + verified (AR 588/588, donor-adapted 47/9 N/A),
  shared audio core repaired (new core tests pass in distro), Omni worker/loaders merged
  (Omni + four-donor suites 136 passed on Windows; Omni/audio suites pass in distro). Omni
  gateway/Comfy/UI/CLI findings were checked against AR's own services and do not apply
  (exact-identity cancel, live Comfy validation before submit, Comfy catalog-based model checks,
  containment-verified process signals, lifecycle state machine forbids busy->loading).
- One AR adaptation on top of the Omni merge: ACE-Step returns the `audios` list only for more than
  one output (AR's generic importer would otherwise import the first audio twice).
- Scorecard note added at the top of `2026-09-06-OVERALL-READINESS-SCORECARD.md`.

## Still to do

1. **Final image** (the user asked for exactly one at the end): freeze source -> copied-state
   catalog review -> `build-portable.ps1` -> Fresh/Relocated/Mixed qualification -> catalog adoption
   -> prepare/register/arm -> guardian launch. The guardian archives retained state (~105 GB,
   ~145 min); the user has not yet decided whether model content should be excluded from that
   archive — ask before starting. The pending Codex UI edit (420 px scrollable browser preview) is
   already in source and rides along.
2. Optional remaining TQ items (13 missing): browser trace/HAR (needs a storage/redaction decision),
   downloads (disabled by AR design), web adapters, web login/register, Media Buddy (not a donor).
3. Downloads-dependent packs (VITS archive member, Omni non-default variants) were deliberately
   skipped per the user's "no long-running items" direction.
