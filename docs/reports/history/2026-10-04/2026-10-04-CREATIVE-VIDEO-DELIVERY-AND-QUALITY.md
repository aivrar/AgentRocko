# C458-C459: model-driven video delivery and quality limits

The saved observatory story now has a playable Media artifact and an editable project. These two requests ran on C457 source in the visible browser, with Grok 4.6 and bounded Full auto. There was no build, activation, download, Astra use or approval click.

- C458: one natural continuation, no job IDs or tool names. Eight model calls and 25 tools (24 successes, one rejected lookup), two automatic effects. Rocko found the actual narration overlap and shifted the scenes, narration and subtitles to 0 / 5.883 / 11.082 seconds. It reused every saved media asset. Its response honestly stopped before rendering, pending a fresh producer checkpoint.
- C459: a second natural continuation, six model calls, 16 successful tools, one automatic effect. Rocko approved the current revision-3 producer checkpoint and the durable production rendered successfully. This is not independent perceptual approval.
- Counting C455/C456 as well, this video required four messages: the original request and three follow-ups. No technical IDs or tool instructions were given in those three continuations. Its picture came from the earlier operator-assisted C454 exercise, so this is not proof of an unassisted whole pipeline.

Output: `sha256:489655ecbdd36e571259d2adee3e1bacf793a98f60e4a01db52a3ffa03c105e5`, 2,139,268 bytes, 16.082 seconds. Project: `Observatory Story`, revision 3. Production: `observatory-story-20261004-1`.

Measured checks:

- MP4, H.264 yuv420p at 30 fps, AAC stereo at 48 kHz; full decode passes and artifact bytes match the ID.
- Integrated loudness -15.92 LUFS and true peak -1.5 dBTP meet the plan. No black interval of at least half a second, and both narration overlaps are gone.
- Actual playback in AR's Media Player is confirmed by the visible native clock advancing from 0:00 to 0:06 and the picture changing. This does not claim a programmatic readyState or listening test.
- Eleven speech subtitle clips exist, but the maximum 24.24 characters/second exceeds the plan's 20 target. No separate ASR word-error/alignment check was done.
- The 512-square output is below the plan's HD target. Extracted frames show a clipped title and scene labels overlapping spoken subtitles. These are product-default layout defects, not quality acceptance.
- Music audibility was not measured separately from the final mix. The illustration remains a draft pavilion-like image rather than a clearly stylized observatory postcard.

The new C457 UI help loaded visibly and the composer reset to Guided after Send. Full auto authorization remained attached to the submitted request. The CLI still declares a 65,536-token window; a saved provider prompt count exceeds it, which is recorded as an observation, not proof of the actual supported window.

Cleanup: source shutdown reports clean, with no owned workers, leases or productions left active. The governed browser closed cleanly with zero remaining workers/resources. No global WSL shutdown or unrelated Omni control.

Next: fix new-production small-frame typography and the decorative-label lane, then ask Rocko to repair this existing project without regenerating media. Existing saved projects and this artifact remain history. Independent review, subtitle readability, HD framing, one-prompt completion, weighted Omni modes, multi-GPU, crash/restart and learned-skill reuse are still open in the work plan.

References:

- `artifacts/maintenance/creative-video-review-render-20261004/manifest.json`: exact sealed evidence; one-time helper scripts are records, not replay instructions.
- `run-summary.json`, `finalresult-operation.json`, `completedvideo-operation.json`, both request results and prompt files: actual model/tool calls and assistance.
- `operator-ui-reconnect/final-project.json`, `product-checks.json`, `ffprobe.json`, `decode-loudness-black.txt`, `products/`: final project, measured media and three extracted frames.
- `operator-ui-reconnect/native-playback-advanced.png`: advancing native playback and visible label overlap; `full-auto-one-message-help.png` / `mode-reset-during-work.png`: loaded UI behavior.
- `ui-commands/owned-source-shutdown.result.json`, `owned-browser-close.result.json`: owned cleanup receipts.
- `2026-10-04-CREATIVE-FULL-AUTO-SAFETY-AND-RECIPES.md`: C457 source used in this run.
- `2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md`, `2026-10-03-CREATIVE-NARRATION-PROGRESS.md`: remaining operation and status.
