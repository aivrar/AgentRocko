# C461: saved-project repair stopped in discovery

A natural UI request asked Rocko to fix the clipped title/overlapping labels, make a 720p version, reuse saved media and preserve narration timing. It ran on C460 source with Full auto, no approval clicks and no operator tool/ID handoff.

The result is a failed qualification: five model calls, 29 tools (26 successful reads, three failed calls), zero automatic effects. Context exhausted after about 142 seconds, before any edit or render. The saved named project is still revision 3; the original artifact is preserved. No new generation or claimed quality acceptance.

The saved calls explain the failure: 19 example lookups, including repeated misses for preview/capabilities/update; two 14-KB catalog pages; a full project read; and 13.7-KB/6.2-KB capability responses. The actual update_clip/set_output operations exist, but the only timeline-edit example demonstrates timing repair. Its generic JSON tool schema does not supply the needed text-layout usage. Three failures are model arguments (one malformed JSON, two schema lookups using capability_id instead of schema_id). The provider made real calls; permission checks were not the barrier.

Small next fix: publish one executable native text-layout/output example and point new Full auto requests to it through a versioned compact recipe. Preserve V1/V2 request context exactly. Do not raise model/time/action limits or add an editor DSL. Then make one bounded natural continuation. If that still repeats the lookup loop, pause for focused diagnosis rather than spending more calls.

Existing narrow-review opportunity: BrowserVision already describes immutable image artifacts without a live browser session; its current exposure still carries broad browser rights. Media finishing already extracts frames and measures loudness. A future narrow review should reuse those owners, not duplicate an inference runtime.

Cleanup: owned source and governed browser closed cleanly, no remaining productions/workers/resources. No global WSL shutdown, downloads, paid services, native builds or unrelated runtime controls. The optional preflight-file copy mistake is recorded in setup-note.txt; it caused no duplicate source launch or model request.

References: artifacts/maintenance/creative-video-quality-repair-20261004/manifest.json; operator-prompt.txt; repair-request-result.json; qualityrepair-operation.json; operator-ui-reconnect/project-after-failed-repair.json; next-review-capability-note.json; owned source/browser shutdown receipts; 2026-10-04-CREATIVE-PRODUCTION-TEXT-LAYOUT.md. All helper scripts are records, not instructions to replay effects.
