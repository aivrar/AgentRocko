# C760: native Comfy Opus compatibility

The actual UI WAV-to-FLAC/MP3/Opus job completed in Comfy, but AR collection refused its first output: the server reports audio/opus for SaveAudioOpus's Ogg container. The three exact completed files (162697 bytes total) and native history were retained in the ongoing live packet; no generation failure or model-quality issue is claimed. Current running app still uses C759 bytes and has not received this fix.

Both in-memory and streamed Comfy output collectors now normalize only that transport alias to AR's existing audio/ogg type. Ogg signature, output-kind match, byte limit and hash checks still apply. Arbitrary unsupported types remain refused. A library artifact already labeled audio/opus can also bind to LoadAudio, retaining its exact bytes and using an allowlisted .opus staging suffix. No immutable artifact metadata is rewritten.

60 targeted cases pass on final source. Five new compatibility cases fail on saved C759 API/input-map bytes and pass now. The sixth new check isolates operation input-lineage retention: after the fixture-only extra pin is removed, the new lineage pin alone excludes the input from retention and makes an exact atomic delete refuse. Existing unrelated-pin/replay/rollback tests remain unchanged. Ruff and unchanged-line checks pass. No build/install/activation, model, permissions or catalog changes.

R03 storage disposition: ordinary cleanup/history forgetting preserves Comfy operation references. Generic explicit artifact reference removal/deletion already exists; Comfy has no dedicated coordinated terminal-release screen. Manifest lineage can independently protect an input after reference removal. No historical cleanup or new release feature is performed here. Both auditor13:37/13:40 reports were fully read and archived, with exact receipts.

Next: retain the failed live collection honestly, restart source at a suitable safe boundary, and verify actual UI collection with corrected bytes. The original CR01-CR10 full checklist remains open. JPEG decoding, video-frame/mask processing and MP4 audio extraction from the ongoing live session are not counted as evidence of this still-unloaded fix.

Evidence: artifacts/maintenance/creative-comfy-opus-compatibility-20261008/manifest.json.

