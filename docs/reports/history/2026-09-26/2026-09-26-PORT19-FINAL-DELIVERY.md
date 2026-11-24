> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

# PORT19 combined delivery — 2026-09-26

> Current checkpoint: the combined image is built, qualified and activated. Native Media Export/Storage cleanup panel checks passed. Stable Audio Lab installed, loaded on RTX 3090 and generated one verified 3-second WAV; its test worker stopped cleanly. Follow-up source work is assigned to Claude: observed Media request/audit latency and overlapping worker-placement labels. Older "running/pending" paragraphs below record the progression, not the current state. No subsequent rebuild or activation was performed.

Continuation of the post-Claude review, preserving the four approved scope decisions.
The remaining source backlog described in Claude report section 5.4 is closed;
installed acceptance and representative Omni activation are still open.

## Packaging repair and source preparation

- Fixed the qualified-base builder's obsolete 512 MiB source ceiling. The current
  source bundle is 662,263,426 bytes, including previously qualified wheels and
  the offline browser. It now permits at most 1 GiB and checks each file's size
  before hashing it. Hash, immutable-lock, native identity and qualification guards
  remain intact. No payloads were excluded to evade a guard.
- Updated the existing Windows size-boundary regression. The initial grouped run
  passed 46 cases and 54 subtests; its two failures were duplicate collection of
  the old 512 MiB assertion. The revised boundary test passes separately. Successful
  tests were not repeated. One redundant newly drafted boundary test was removed.
- Frozen 2,994 files, manifest SHA-256
  `bf9f69df938923e72f3287c631295d05963b09892ed12b13b08ad9e58058ef3a`.
  This uses the existing feature tests and browser evidence, not a new full-suite run.
- Read-only inventory found 49 catalog components and 22 changed, uninstalled
  component definitions. A real copied-state catalog transition and immutable
  builder-request preparation passed. Live state remains revision 39 at this stage.
- Python lock files and native sources are unchanged from the qualified base.
  Shared-Python graph differences are owner declarations only. The existing
  DependencyUpdate builder is therefore used to reuse the qualified runtime.

## Delivery status

The single combined qualified-base build passed in **1,865.067 seconds** (31.1 min,
versus 54.4 min for the preceding full build). Candidate:
`build/portable/AgentRocko-0.1.0-20260926-082339`, build ID
`build-c2963d5c4ece320e954ce726a59b88f450e315c276f4cebdda2d2e8758ea9a6f`.
Rootfs size: 15,018,301,440 bytes. Native host and Python locks are unchanged.
Consult
`artifacts/maintenance/port19-final-readiness/build-result.json` and `build.log`
for the outcome; do not replay the one-time launch script.

Fresh/Relocated/Mixed qualification all passed (397.400 / 368.249 / 545.275 seconds). The first launcher attempt stopped
in 7.296 seconds because this assistant placed evidence outside the qualifier's
required `docs/qualification` directory. No profile or import ran. Corrected that
operation helper only, preserved the failure in `qualification-preflight-failure.json`
and `fresh-preflight-failure.log`, and started qualification against the same image.
Expected evidence: `docs/qualification/port19-final-{fresh,relocated,mixed}-20260926.json`.
Catalog adoption passed once: installed-state revision 39 -> 40; only approved catalog metadata changed. The native app remains stopped. Replacement prepare, Linux registration and arming all passed. Rocko was launched ONCE at 2026-09-26 16:20:14 UTC (guardian PID 27056) to perform the retained-state replacement. The readiness observer is running; native-start.json is pending, not a completed failure. No model download has occurred. Do not relaunch or replay activation: inspect the existing transaction first. Candidate qualification and installed/native acceptance remain
separate from source-test success.

## Exact references

- Changed production file: `packaging/windows/portable_source_refresh.ps1`.
- Regression: `tests/foundation/test_portable_source_refresh.py`.
- Previous detailed source review: `2026-09-26-PORT19-POST-CLAUDE-REVIEW.md`.
- Full donor reference index: `2026-09-25-PORT19-CLAUDE-REPORT-FOR-CODEX.md`, section 6.
- This operation's evidence: `artifacts/maintenance/port19-final-readiness/`:
  `installed-inventory.json`, `source-delta.json`, `source-manifest.json`,
  `source-qualification.json`, `catalog-transition-review.json`,
  `catalog-transition-copied-state.json`, `dependency-review.json`,
  `component-request.json`, `rootfs-build-request.json`, `builder-handoff.json`,
  `shared-python-plan.json`, `preparation.json`, `build-inputs.json`, `build-result.json`.
- `read_installed.py`, `freeze_source.py`, `seal_source.py`, `prepare_review.py`,
  `run_build.py` and `build.ps1` are operation records, not scripts to replay.
- `qualify_candidate.py`, `adopt_catalog.py` and all three `activate_image.py` phases passed. `launch_native.py` is running. `native_ui_smoke.py` remains unexecuted. The catalog/activation/launch helpers adapt the preceding
  accepted image-delivery scripts; they retain their exact state/identity guards.

Preserve all installed content and recovery data. Prior retained-state activation
was costly (about 105 GB and 145 minutes); no recovery exclusions are authorized
or implemented. Do not repeat accepted feature/GPU trials or download every model.

Current transaction: `rootfs-replace-102e536e6028bf8f83d298be72e75a3d`. The armed plan is `guardian-state/pending.guard`; exact phase receipts are `final-prepare.json`, `final-register.json` and `final-arm.json` in this operation evidence directory. Normal startup/readiness is observed at port 10190 and native WebView debugging at 9229.

Activation milestone: retained-state backup completed at 104,944,568,320 bytes in `guardian-state/wsl-replacement/state-1790440138909145200.tar`. The guardian has activated the Windows envelope and completed import into `guardian-state/wsl-generations/generation-1790440138909145200`. It is now restoring retained state (`tar --numeric-owner -C / -xf - && sync`). Runtime readiness is still pending; do not relaunch or interrupt the existing transaction.

The launch helper observes readiness for up to three hours. If that observation window expires while the guardian/restore is still progressing, treat it as an observation timeout, not proof of a failed replacement. Continue read-only observation of the existing transaction; do not relaunch or replay activation.

## Installed activation completed

The one retained-state activation completed successfully in 10,301.556 seconds (171.7 minutes). Guardian transaction phase is `completed`; exact new build and health readiness passed. `native-start.json` contains the launch and identity evidence. Restored installed state remains revision 40 with SHA-256 `1cd0a801102b27c80f74236602a779b547ea364cb8ce843025a6184723b0dfa9`, exactly matching the adopted state before replacement (`restored-state.json`). No component rows were lost.

The first native Media Library request timed out immediately after startup; its UI source hashes matched and no page JavaScript error occurred. A single follow-up loaded the real retained library successfully (HTTP 200 in 4.988 seconds). Evidence: `native-ui-smoke-initial.json`, `native-ui-diagnostic.png`, `media-recheck.json`. This initial-load latency is recorded, not silently classified as a pass. Panel acceptance continues separately.

User has assigned an external audit to Claude. Codex is performing installed/runtime acceptance only and will avoid concurrent production-source edits. Claude was instructed not to rebuild, reactivate, restart, mutate the frozen candidate, guardian state or this operation evidence. Its fixes will require a separate review/update; they are not part of this installed build.

## Native panels and new observed latency

Native Media Library panel check passed after the initial load recovered: Export name/size controls visible, Storage cleanup preview returned `ok: true`, 74 media items, 63 referenced/pinned and 3 lineage parents protected, no candidates at the default 30-day limit. No deletion or project edits. Screenshots inspected at 1441 and 900 pixels; no horizontal overflow or JavaScript page errors. Evidence: `native-ui-smoke.json`, `native-media-1441.png`, `native-media-900.png`. The helper's `accepted: true` concerns those panels; it does not erase the selected-item details timeout visible in the wide screenshot.

**Open observed issue for Claude audit:** initial Media Library load and selected-item details timed out. `media-runtime-events.json` records slow `application.audit.slow` events: observability handling itself takes seconds for artifacts.read invocations, while operation-log writes are much smaller. Inspect this measured path before assuming the media index needs rebuilding or merely increasing UI timeouts. No production change has been made by Codex during Claude's audit.

Stable Audio Lab native review passed (29 files, about 5.71 GiB content, 11.4?17.1 GiB additional disk requirement; no blockers). The native UI verified acquisition is running; install result will be recorded in `native-audio-lab-install.json`. No weighted execution is claimed yet. An initial automation attempt used the obsolete `.models-component-row` selector from an old CLI-install test; current Install UI auto-selected the filtered package correctly. This was a test selector mistake, not an app defect. Continued from the actual selected package without rerunning setup.

## Representative Audio Lab installed acceptance completed

- `omni.audio-lab` acquisition passed: 29 files, 27 downloads, 2 cache hits, 6,127,900,332 unique bytes; runtime acquisition duration 271.039 seconds. Installation passed at state revision 41, transaction `tx-2dbe757dd26c4c68a3cb62e89f8d4508`, 30 projected files, 6,127,919,919 logical bytes. Shared hardlinks; zero isolated-copy bytes; no live Python mutation.
- Private worker `omni.audio_lab.omni-audio-worker-7473946a-9840-47c2-a26c-bebadaf3e1f6` started for `sao-open-1.0`, FP16, physical cuda:1 (RTX 3090) mapped to worker cuda:0. Remote code disabled; no optional VAE/CLAP load requested. Model load passed in 111.882 seconds.
- One native-UI generation passed in 11.951 seconds: 3 seconds, 10 steps, seed 42, 180-second execution limit. Artifact `sha256:4c350a5efef52c95c18f6d8e5a93706f18ef01d4cbbe905b69ed89f5f49c78e3`, 529,244 bytes, stereo 44.1 kHz PCM16, 132,300 frames, nonzero RMS 0.11318. Full returned content matches the artifact hash.
- Technical success does not qualify sound quality: 590 of 264,600 samples reach a PCM limit (~0.223%). This low-step smoke was not a listening/quality comparison; record for appropriate output-level review, not as proof of a model defect. The catalog's broad `weighted_runtime_qualified` flag remains false; no blanket qualification was fabricated from one variant/mode.
- Stop receipt confirms clean process/lifecycle shutdown, released resources, no surviving PIDs. RTX 3090 returned to 6 MiB used. Other GPU work was not interrupted. Downloaded model content and generated output are retained.

Evidence in `artifacts/maintenance/port19-final-readiness/`: `native-audio-lab-install.json` (verified acquisition + expired short observer), `native-audio-lab-install-completed.json` (authoritative installed receipt), `native-audio-lab-installed.png`, `audio-lab-start-review.txt`, `audio-lab-worker-start.json`, `audio-lab-worker-load.json`, `audio-lab-generation-review.json`, `audio-lab-generation.json`, `audio-lab-generation.png`, `audio-lab-audio-validation.json`, `audio-lab-smoke.wav`, `audio-lab-worker-stopped.json`.

Helper corrections: the first acquisition observer matched the old `/components` URL instead of `/components/actions`; the actual download completed and was not repeated. The initial installation observer was shorter than AR's 15-minute contract; subsequent observation watched the same transaction. Some auxiliary UI selectors/response predicates were stale. Content verification helpers initially omitted required first-party headers and treated the content JSON envelope as raw audio; corrected to the actual session/marker/request identity/CSRF and bounded base64-content contract. No product auth guard was changed; no install, load or generation was replayed because of these helper errors.

## Remaining handoff boundary

The accepted source backlog/dispositions and the combined delivery are complete for this batch. This does not close the entire historical scorecard or every Omni model/operation. Claude is handling the outside source audit. Installed follow-up evidence and exact open observations are consolidated in `2026-09-26-PORT19-INSTALLED-FOLLOWUP-FOR-CLAUDE.md`. Do not rebuild solely to repeat successful checks. Review Claude's actual fixes together before deciding the smallest subsequent update.
