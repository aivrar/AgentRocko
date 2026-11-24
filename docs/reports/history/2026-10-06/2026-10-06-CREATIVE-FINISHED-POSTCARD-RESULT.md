# C542: Rocko finishes and measures its existing postcard

The existing Calming Narrated Postcard now has a saved finished version meeting the audio targets. Normal Rocko performed this declared quality-repair continuation through the visible UI, using six model calls, five successful tools and two automatic effects. It analyzed/submitted audio finishing, then analyzed/submitted loudness measurement and reported the exact output. No additional operator prompt, tool name, artifact ID or approval click was supplied during this continuation.

## Saved result and preservation

- Finished video: `sha256:caac3fee0d8e3848371b750d424d34063151165a0d833f9ccbcd2cdab4da7125`, about 2.77 MiB.
- Original remains `sha256:6ecd420169d6cd91783e3ba7669302e4fa4fd128303c59396dbdbbcaca0fe67c`; the finished artifact retains it as its parent.
- AR's actual saved EBU R128 measurement reports **-15.7 LUFS / -1.4 dBTP**. Independent operator FFmpeg loudnorm input measurement reports **-16.05 LUFS / -1.37 dBTP**. Both meet -16 +/-1 LUFS and at-most -1 dBTP. Different analysis filters are reported separately rather than pretending their figures are identical.
- Demuxed compressed video SHA-256 and every video packet timestamp, duration, size and flags match the original exactly. Video stays H.264/720p/30fps/300 frames/10.000 seconds, preserving picture and burned subtitles. Named project revision 3, change token and content remain exact.
- Re-encoded audio/container reports 10.100 seconds, a **0.100-second tail extension** from the original 10.000-second container. Both start at zero. Video timing is exact; byte-identical audio or an identical container duration is not claimed. Existing technical sync validation passes.
- Exact artifact verification, full decode and native Edge playback pass. Controls move from 0:00/0:10 to 0:10/0:10. No independent listening, final-mix ASR or perceptual quality claim.

The finish operation is `calming-narrated-postcard-audio-finish-1`; its measured-output operation is `calming-narrated-postcard-loudness-measure-1`. Both durable records are completed with confirmed temporary-output removal and resource release. The two jobs reuse the existing video: no narration, music or image was regenerated.

## Qualification boundaries and efficiency

This is the second explicit quality-repair prompt after C540 stopped with lookup-only work. C541's three exact examples were loaded by a clean source-only restart and verified through the UI contract reader before sending. Retained normal-master history contains the prior video ID and lookups. It is a successful continuation, not an independent first-prompt quality detection, sterile-context test or proof of every creative engine.

Frozen prompt: "Go ahead and finish the existing Calming Narrated Postcard's audio at about -16 LUFS, keeping peaks below -1 dBTP. Preserve its picture, subtitles and timing. Save and check the finished version; reuse what is already made."

Full auto was selected for this message with existing permissions and cheap Codex gpt-6-sol. No policy/catalog change, build, install, activation, download, paid service or local LLM load. Unrelated Omni and installed application state remain outside the source test.

The bounded read-only observer now watches finishing documents as well as creator stages, so it cannot call the request settled while a finishing job is active. New correlated operation results and saved media are verified; prior full histories are not re-exported. C541's successful targeted tests were not rerun.

Helper mistakes, not product defects: one shutdown command used actions instead of the helper's required items and was refused before clicking; corrected commands then stopped the source cleanly. A local evidence print hit Windows console encoding on the minus sign and was replaced by ASCII JSON printing; it had no effect on the app. All related commands are retained. The ready player screenshot was captured while buffering, so completion credit uses the ended capture after a successful native-control click.

The ten creative blocks remain in progress. Next priorities are held-out reuse/skill benefit and the remaining specific creative/resource/recovery coverage, using the existing mechanisms rather than another scheduler or generalized workflow language.

Evidence: artifacts/maintenance/creative-finish-video-audio-live-20261006/manifest.json.
