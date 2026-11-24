# C538: normal Rocko finishes a narrated draft from one prompt

Normal Rocko completed **Calming Narrated Postcard** from one visible UI prompt, without an operator continuation, approval click, asset ID or tool name. Its durable background stages repaired subtitle timing, refreshed the project review, rendered revision 3 and reported the saved video. This is a functional autonomy pass with a separate audio-finishing gap.

## Result

- Production: `calming-narrated-postcard-1`, document revision 21, completed.
- Video: `sha256:6ecd420169d6cd91783e3ba7669302e4fa4fd128303c59396dbdbbcaca0fe67c`, about 2.84 MiB.
- H.264/yuv420p, 1280 x 720, 30 fps, 300 frames, 10.000 seconds; AAC stereo audio.
- Exact artifact verified, full FFmpeg decode passed, three frames inspected and native Edge playback reached 0:10/0:10. No black interval met the 0.5-second threshold.
- Two narration clips last 3.462 and 3.399 seconds, starting at 0 and 5 seconds. They do not overlap; their SRT/timing sidecars are verified.
- Current review and rendered project are revision 3; the refreshed review reports no warnings. Three producer stages were delivered with zero deferrals under the original request root.

The saved mix measures **-14.59 LUFS and -0.83 dBTP**, missing the plan's -16 +/-1 LUFS and at-most -1 dBTP targets. These are measured input values, not the hypothetical normalized output printed by FFmpeg. LRA is 12.1. No independent listening or final-mix ASR pass is claimed. AR's existing finished-media service can address the mix without regenerating the narration, image or music; that is the next qualification.

## What was autonomous

Frozen prompt: “Make a ten-second calming narrated postcard. Choose any saved image and gentle music, add readable subtitles, and put a playable draft in my library. Keep a short task list. No downloads or new images.”

The initial eight model calls started the existing durable production. Subsequent stage notices caused Rocko to repair captions, inspect the saved project, refresh its review, approve the draft render and report completion. Totals: **26 model calls, 24 successful tools, one corrected malformed JSON argument and four host-approved effects**. There was one user input and no operator follow-up or manual approval. The producer's own structural review is not an independent review.

Normal master Rocko used existing permissions and current routing, with cheap Codex `gpt-6-sol`. Full auto was selected through the UI for this message. Earlier retained chat, C537's asset metadata and an unexecuted preview were available; this is not sterile context, first-machine onboarding or held-out skill reuse. The new prompt explicitly allowed any saved backdrop, resolving the previous uncertain seaside-picture requirement. No limit was raised.

The isolated source app remained on C536 while the C539 snapshot fix was edited/tested separately. No app build, install, activation, download, paid service or local LLM load occurred; unrelated Omni was preserved.

## Evidence and efficiency

[Sealed packet](artifacts/maintenance/creative-normal-saved-backdrop-live-20261006/manifest.json) includes frozen criteria, the prior-head baseline, the exact new request and three stage operations, verified success-result bodies, final project and sidecars, media measurements, frames and UI captures. The bounded read-only observer waited locally and made no effects or model status polls. Export includes only new correlated events, not full prior histories.

Operator verification mistakes are retained: the initial Media button match was ambiguous among three identical artifact links and was refused before clicking; an exact occurrence was then selected. A local narration verifier initially used `start` instead of the actual `timeline_start` field and was corrected. The misnamed first `c538-video-loaded` UI capture was still Chat after the rejected selector and is not playback evidence. Successful playback uses `c538-native-player-ready` and `c538-native-player-ended`.

The ten creative blocks remain in progress. This closes one representative normal-Rocko functional scenario, not every creative engine, perceptual review, crash case or skill-reuse gate.
