> **Current donor-port progress authority — 2026-09-26:** [Four-donor source-of-truth scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md). It reconciles current donor source, remaining gaps, approved exclusions, and source-versus-installed evidence. Older completion/pending statements below are historical when superseded there. User requirements remain binding. [Reference index](docs/reports/audits/2026-09-26-four-donor/REFERENCE-INDEX.md).

# Installed PORT19 follow-up for Claude ? 2026-09-26

The combined image is now active. Build, activation and the installed checks documented below are finished. Do not rebuild/restart it merely to address this handoff. Read `2026-09-26-PORT19-FINAL-DELIVERY.md` for exact build, qualification, activation and state-retention evidence. This file adds observed runtime evidence to the external audit; it does not assert that an unverified hypothesis is a confirmed cause.

## Latest: Codex independently reviewed Claude's audit fixes

Read [2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md](2026-09-26-PORT19-GROK-AUDIT-CODEX-REVIEW.md) alongside your `2026-09-26-PORT19-GROK-AUDIT-CLAUDE-HANDOFF.md`. Codex reviewed all 31 changed production files against your saved originals and independently ran 14 focused Python and 45 focused UI tests; all passed. Three additional isolated probes exposed missed cases:

- **CR1:** reverb keys round parameters but IR generation does not; eviction can change audio for the same request.
- **CR2:** disconnect a pending sign-in, then expire it: the new connection update raises `Connection not found`.
- **CR3:** thread-start resource failure escapes the new best-effort log monitor and leaves shutdown trying to join an unstarted thread.

Two static findings remain in the inactive QEMU fallback: **CR4**, blocking pipe reads precede the timeout check; **CR5**, untrimmed trailing newlines cause the setup-log sentinel to count as a real line. These are not claims of active-WSL failure. Original bug F2 is not fully closed; the log-parser fix works under WSL's convention but is not backend-independent. The review gives exact locations, bounded correction directions and evidence. It also corrects the log-retention wording: the newest bounded tail is archived to `.1`, and the live file is truncated.

**No production source changes were made during this independent review.** Your fixes remain intact and source-only. Do not revert the eight native files to recover the fast build path. Link/test the native host when the corrections are ready; no long build was needed or run for this review. The active build still lacks your audit changes. The measured Media/audit latency and placement-layout findings below remain open and must accompany these new review items.

Evidence: `artifacts/maintenance/port19-grok-audit-codex-review/` (`probe-results.json`, `review_probes.py`, `targeted-tests.xml`, `targeted-ui-tests.log`, normalized diffs and source hashes). No new model work or broad-suite repetition. Continue with focused source corrections; defer one coherent runtime update until ready.

## Confirmed observations to investigate

1. The first Media Library request after startup timed out. A later request succeeded with HTTP 200 in 4.988 seconds. The selected-item details panel also displayed a timeout, including in the wide panel-acceptance screenshot.
2. Runtime `application.audit.slow` events show observability work taking up to 7,554.8 ms and 5,518.0 ms for artifact calls; operation-log writes in the sampled events are much smaller. This is a measured place to investigate, not evidence that artifact indexing itself is the cause. Preserve observability guarantees; do not simply raise timeouts or bypass auditing to make a test pass.

Evidence under `artifacts/maintenance/port19-final-readiness/`:
- `native-ui-smoke-initial.json`, `native-ui-diagnostic.png`: initial failure, exact served UI hashes, no JavaScript page errors.
- `media-recheck.json`: successful subsequent real-library request and timing.
- `media-runtime-events.json`: bounded, relevant runtime events for the new process.
- `native-ui-smoke.json`, `native-media-1441.png`, `native-media-900.png`: Export options and Storage cleanup panel checks passed. Preview returned 74 media items, 63 referenced/pinned and 3 lineage parents protected. No deletion/project edits; no horizontal overflow. Selected-item timeout remains a separate issue.
- `native-start.json`, `restored-state.json`: exact build health and installed state restored without component-row loss.

## Test-helper issue, not a product bug

An old CLI installation helper used `.models-component-row`. The new Models Install layout does not contain that row. Filtering by `omni.audio-lab` correctly auto-selected its package details. Continued using the actual visible controls; do not alter the product to satisfy that stale selector.

## Coordination

Installed acceptance and the representative Audio Lab install/load are finished. Codex has now completed the independent source review above; there are no concurrent Codex production edits. Claude's source fixes are not included in the active frozen image. Report exact files, tests, remaining gaps and runtime-update requirements separately. Preserve the user's efficiency rules: smallest complete fixes, no speculative redesign, focused meaningful regressions, no repeated passing suites or per-fix image builds.

## Additional installed UI observation

`artifacts/maintenance/port19-final-readiness/audio-lab-generation.png` shows overlapping CPU placement/offload and CPU budget labels; placement inputs collapse to narrow columns despite a wide native window. This is a confirmed visual issue in the expanded Music & Audio worker-placement controls. Relevant frozen source: `src/agent_rocko/ui/creative-workspaces.js` worker-start placement rendering (~2890?2980) and its `.creator-form-grid`/`.creator-inline-editor` CSS. Verify the current working source before fixing, since your audit may already touch it. The successful audio output panel is visible in that same screenshot.

## Audio Lab installed smoke outcome

The representative install/load/generate/stop path passed once. See the final delivery checkpoint and `audio-lab-generation.json`, `audio-lab-audio-validation.json`, `audio-lab-worker-stopped.json`. All are under the final-readiness evidence directory. The output is retained as `audio-lab-smoke.wav` plus the AR artifact. The 3-second, 10-step sample has 590/264,600 samples at PCM limits (~0.223%); functional acceptance is not blanket audio quality qualification. Review output scaling only if supported by the donor/current implementation or a relevant quality check. No claim that all variants/modes are qualified; catalog confidence was not promoted automatically.

Build/activation are finished. No AR model worker remains from this smoke. New source fixes still require a later reviewed runtime update; Codex has not installed Claude's changes.
