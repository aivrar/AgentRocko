# C498: Audio Lab PCM peak preservation and self-audit

The live C497 sound revealed hard-clipped peaks. Audio Lab's shared WAV writer
now attenuates over-range waveforms together before PCM conversion, preserving
their shape and stereo balance. Safe input retains its gain. Empty or nonfinite
waveforms fail explicitly rather than producing invalid audio. This is sample-
peak protection, not a true-peak limiter or loudness normalization. Existing
saved audio is unchanged; no successful generation was repeated.

Six real WAV round-trip cases pass on the installed Linux audio dependencies,
without models/GPU or test-runner downloads. Five failure/subtest outcomes were
reproduced on the old writer. Eleven distinct source-transfer/inventory cases
also pass: ten passed in the first run, and the one stale-inventory failure
passed after its evidence correction. Seventeen distinct final cases total;
Ruff passes. Everything outside this one writer has an identical AST, unchanged
line endings are preserved, and all transfer/inventory digests are verified.

The new loader and transfer-record digests were updated intentionally. The
inventory also still pointed at the pre-C486 Comfy payload hash. Its only
pre-existing mismatch was verified against C486's exact before/after receipt
before correction; that Comfy source was not edited or retested here.

C497 reporting correction: FIVE model calls, not zero. Its 40 saved events show
five model_prepared events; the checkpoint helper counted an absent event name.
The sealed report/receipt are retained. The generation, nine tools, 96.385 seconds,
one automatic effect, zero approval clicks and zero follow-ups remain correct.
All 64 sealed C496-C497 evidence files still match their fingerprints.

The next live check reuses that exact sound in a VAE reconstruction. A new source
worker was started/loaded through the visible Music & Audio controls; this is
operator preparation, not autonomous runtime setup. An initial Load attempt was
refused by the UI because the exact confirmation token was missing; nothing
loaded until the token was supplied. A chat selection attempt closed an already-
open ID panel and timed out before Send. It was recovered using separate visible
actions; exactly one VAE request was sent. Neither mistake widened permissions
or duplicated a creative job. Results and cleanup will be recorded separately.

No app build, packaging, activation, dependency installation or installed-source
change. The source app remains running for the creative operation. Weighted
video, native-template execution, further feasible audio modes, durable review/
campaign delivery and useful learned-skill reuse remain open.

Evidence: artifacts/maintenance/creative-audio-lab-pcm-20261005/source-manifest.json.
Read self-audit.json, PCM before/final logs, evidence-test logs, exact originals
and diffs. This manifest seals the source slice only, not the live queue.
