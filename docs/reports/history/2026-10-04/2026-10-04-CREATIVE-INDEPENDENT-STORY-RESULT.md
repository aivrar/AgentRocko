# Creative independence test: lighthouse story (C441)

Rocko made a real **18.5-second narrated video** and an editable project from a plain-language request. It chose the story, installed Kokoro voice, existing background and music, captions, timings and render parameters. It submitted the Speech job, imported its audio, created the project and submitted the successful render itself. The operator supplied no artifact IDs, operation IDs, project JSON or editing steps.

**This is a product-completion pass with assistance, not a one-prompt autonomy pass.** Four continuation messages and exact UI approvals were needed. Four of five chat requests timed out; the second completed with an honest unfinished response. The fourth request's render finished before that request timed out. The fifth request did not rediscover the completed render. The operator subsequently verified and opened it without starting another render.

## Product and evidence

- Video: [the-lighthouse-and-the-little-boat.mp4](artifacts/maintenance/creative-independent-story-20261004/the-lighthouse-and-the-little-boat.mp4), 1,190,599 bytes, H.264/AAC, 1280 x 720, 24 fps, 18.5 seconds.
- Library identity: `sha256:fb2e07a1d8d5a367d370f58fa2000b739d5a21f9a161f4977ad7c5a1964bdc66`.
- Project: **The Lighthouse and the Little Boat**, revision 1, three media assets, ten editable clips, three shots and captions. Its exact revision and media dependencies are recorded in `product-verification.json` and `completed-render.json` in the packet.
- Render: `lighthouse-render-20261004-revision-1`, one attempt, completed. The native FFmpeg process took about 36.5 seconds. No operator render was used.
- The Media Library showed the video, native Edge playback advanced to 0:01, and the saved project opened in the editor. Four extracted frames cover the title and each caption. This is a simple text-and-background story, not generated scene artwork or continuous verbatim subtitles.
- Narration is 18.025 seconds; music gain is 0.06 with fades. No independent listening, speech-accuracy transcription, full sync/loudness qualification or model creative review was performed. Those remain part of CR08 acceptance.
- Packet: [manifest.json](artifacts/maintenance/creative-independent-story-20261004/manifest.json). It includes final source copies/originals, the full five-turn transcript, tool receipts, approval records, selected screenshots, tests and verified output. Earlier sealed packets are unchanged.

## Request and declared assistance

Original prompt: “Make a short, cozy narrated video story about a lighthouse helping a lost boat, with three scenes, readable captions and quiet background music. Use only installed local creative tools and media already in my library; simple backgrounds and text are fine. Save the finished video in my library and keep its project editable. Do not download anything.”

Operator setup created a fresh creative capsule on the configured portable Codex/Astra route and granted the user permission to message it. Its creative capabilities were explicit; it had no children or reviewer. Each effect went through the normal exact approval UI. A bounded attendance helper clicked approvals for known read-only requests; unknown requests and effects stopped for inspection. It did not bypass the product's approval checks. Operator attendance delays contributed, especially to the first timeout.

Continuation messages, in order:

1. “Please continue from the progress you saved and finish the video. Reuse completed work.”
2. “Please finish the story video from your saved progress, reusing the narration you already generated.”
3. “Please finish rendering the saved story and put the completed video in my library. Keep the existing project and narration.”
4. “Is the saved story video finished now? Check the existing render and give me the completed result. Do not start a second render.”

There was one source restart after the related fixes below. Rocko recovered and imported its own completed narration afterward, using the operation ID saved in its previous reply. It did not synthesize again. That qualifies this particular CN02 recovery case; it does not prove recovery of every failed creative stage.

## Source fixes and verification

The existing durable narrated-production recipe lacked focused examples. Four now document preview, start, status and exact-review approval, including reuse of already generated narration and the distinction between queued, awaiting-review and completed. They describe existing services; they introduce no permission, runtime limit or tool-catalog change. The published API package was regenerated.

An integration test through the real frozen service registry exposed a related serialization bug: recipe preview returned an immutable nested `speech_options` mapping which the JSON result boundary could not serialize. A one-line use of the existing `thaw_json_value` fixes that boundary without changing validation or authority. The before/fix reproduction logs are retained.

**23 distinct targeted tests pass** on the final source: recipe examples/registry integration, existing production tests and API tests. The integration case checks preview without effects, three narration stages, refusal of a guessed review token, exact-token rendering once, replay without regeneration and another owner's refusal. Ruff found no issues in the changed Python source/test. No full suite was run.

The live model read the new recipe examples but used direct Speech/project/render controls. Therefore the asynchronous recipe is source-tested here, not live-qualified. Do not describe this video as a successful recipe-runtime run.

## Self-audit and next work

The largest remaining usability problem is finishing and reporting a long creative request across approval waits and failed chat turns. The five-minute chat budget includes approval/discovery time. Merely retrying the same prompt wastes time; do not repeat this story or raise model/context limits to hide that.

My test setup also omitted `orchestrators.read`, `history.read` and `operations.read`. The render service exposes exact-ID operation lookup but no owner-scoped history action. After a failed request with no saved assistant reply, this restricted capsule had no obvious way to rediscover its render ID. This is a confirmed setup limitation and a plausible cause of the last failure, not a proven defect in the normal master agent. First check the existing master's saved-receipt access; reuse it before adding another product service.

Next sensible slice:

1. Use the normal master with its existing read-only history access and test recovery/reporting of this saved output without regenerating anything. Fix a missing discovery path only if that check proves one.
2. Make the existing durable production path the usable route for longer requests. Check approval waiting versus active execution deadlines; preserve exact effect approvals and cancellation. Any bounded whole-production grant still requires an explicit design/authority decision.
3. Verify narration accuracy, mix/sync and creative review on this existing product, then qualify a small fresh request once. Add independent review and tasklist looping when the task needs them; none were tested by this no-child capsule.
4. Continue the ten-block creative plan: weighted Omni/Comfy, placement, cancellation/recovery, music-video integration and useful skill reuse remain open. No skill was captured or published in this test.

Source and Speech gateway were shut down through the visible UI; the owned browser closed with zero workers, resources or pending cleanup. Recorded process identities exited and all three test listeners closed. No installed/native shutdown pass is claimed. No application build, installation, activation, model download or paid media generation occurred. Unrelated Omni and other WSL installations were not terminated.
