# ACE ranking and mode prerequisites: C767

The visible source UI created one two-candidate ACE ranked operation using core ACE 1.5 FP32 on physical GPU 3090 and the already loaded AudioLab CLAP scorer on physical GPU 3060. Both candidates are ten-second 48 kHz stereo PCM16 files with no hard clipping. The operation took 13.49 seconds after loading. Candidate 2 scored 0.35845 and ranked first; candidate 1 scored 0.29312. The selected file played to completion in the visible Media player without an error. This is a sequential cross-engine ranking transaction, not simultaneous generation throughput or autonomous musical review.

Operation: `omni-audio-operation-43be803b-f496-470b-b392-3fda249e5561`.

- First-ranked audio: `sha256:3b1627e388af98f96795087ed9e793bc81cec0f9935181638bde362c243abea9`.
- Other candidate: `sha256:54a1aaeab51198a3993cabc0c1975a151b8deb5088186fe18997792e450b3285`.
- Seed sequence: 76701, 76702. Eight diffusion steps, explicit instrumental lyrics, no language-model planning. Neither model was downloaded again.

## Source fixes

ACE mode checks now consult the exact worker's loaded state before inference effects. Extract, Lego, Complete and Vocal-to-BGM require a native checkpoint advertising their upstream task; planning/understanding modes require an initialized 5Hz language model; the two adapter modes require their available installed or attached adapter. No global claim is made about upstream releases. The native state reports these readiness facts; it never loads components to answer the check.

The UI dry run uses the same prerequisite check as actual invocation. The invocation rechecks under its existing operation lock before cancellation-clear, publication of an active invocation or inference. Rejected known prerequisites leave a healthy worker loaded. State reads and lock acquisition share a bounded deadline. Ordinary generation does not incur an additional state request. Saved completed-operation replay does not acquire this new prerequisite dependency. No public tool catalog, permission, routing or API schema changed.

The ranked UI previously displayed only raw JSON. It now lists each saved candidate with its exact playback button, duration and similarity score. Unscored or cancelled output remains explicitly labelled; a similarity score is not presented as a quality review. Existing single-output and latent output behavior is preserved.

The live ranked operation used the source version already running before these C767 edits. The new prerequisite checks and candidate cards have targeted source verification; their live qualification awaits the next normal source restart. The earlier C766 latent labels also await that restart. No application build, installation, activation, dependency update or model download occurred.

## Verification and limits

65 distinct final Python cases pass: the 31-case worker/composition/ranking selection plus 34 application-service cases. One new test initially omitted the required Lyric2Vocal prompt and was corrected; all three new tests then passed on their final bytes. The other 28 tests and production code were unchanged. Three pre-fix tests demonstrate missing denial, optimistic preview and missing native readiness. They are isolated worker/application fixtures, not additional weighted runs.

55 UI tests pass, including two cases that failed before the candidate cards were added. Lint passes. Six changed source/test files preserve unchanged line bytes and have before/final identities. The first patch attempt stopped before any write because its anchor was ambiguous; the corrected script used a unique anchor. A UI patch assertion likewise stopped before writing when the surrounding block proved CRLF; the final patch preserves it. No successful model generation or passing unchanged suite was repeated.

The owned ACE and AudioLab workers were stopped through their exact visible controls. Cleanup and the browser journal are retained. The source app is shut down normally before its next restart; this is source qualification, not installed/native acceptance. R06/R07 gain this specific ranked path and prerequisite fix. Other engine packs, controlled placement comparison, FluidSynth, orchestration and final products remain in the full checklist.

Evidence: `artifacts/maintenance/creative-ace-rank-preflight-20261008/manifest.json`.

