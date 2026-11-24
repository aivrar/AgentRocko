# C463-C464: saved-project repair and 720p output

The same Observatory Story project is now revision 4, with a playable 1280x720
render in Media. Rocko made the edit and submitted the render. The operator then
opened the completed output from the Library; Rocko's final chat reply still
reported the last running state. This is a completed technical output, not a
one-prompt autonomy pass or an independently reviewed final product.

C463 used the C462 example from a natural continuation with no IDs or tool names.
It changed only the title font, three scene-label fonts/y curves and output size
and filename. Narration timings, subtitles, source assets and other curves stayed
exact. The project changed once, revision 3 to 4. Five model calls completed and
a sixth was prepared before the five-minute deadline. Of 17 tool calls, 16
succeeded; one invalid list limit was refused. One Full auto effect, zero approval
clicks. The failed turn correctly exposed its saved work. Preview and the repeated
apply payload took model calls of about 89 and 73 seconds: a material opportunity
to avoid retyping an identical compiled command, not yet a shipped feature.

C464 used a second natural continuation asking to render the saved project.
Eight model calls and 19 tool calls (18 successful, one malformed preflight read)
submitted exactly one render of revision 4. One Full auto effect, zero approval
clicks. The chat ended honestly while rendering continued. The job finished in
the background and appeared in Media without another prompt. Returning this
completion to the chat remains an open product handoff gap.

Video: sha256:636e275b210c1195f90b694cabfde7df7714beb8b19bf44e07b51103920b80d1
Render receipt: sha256:47a1d86e729de708277e0f0e94fa81b2d65a47e0bfa3268f6c0998e9c524d243
Operation: observatory-story-720p-rev4-render-1
Editable project: Observatory Story, revision 4

Verified once: exact file hash, full FFmpeg decode, H264/yuv420p at 720p/30 fps,
AAC 48 kHz stereo, -15.92 LUFS, -1.5 dBTP, zero narration overlap and no black
interval of at least half a second. Rendered frames show the whole title and
separate upper scene labels and lower spoken subtitles. In visible Edge, the
native player advanced from 0:00 to 0:16, then was stopped. Existing assets and
the old output are retained. No existing successful source tests were repeated.

Still open: subtitle peak reading speed 24.24 characters/s exceeds the plan's
20 target; draft pavilion imagery is not a proven retro-observatory match; ASR
alignment, listening quality and independent perceptual review are unqualified.
No skill was learned, published or reused in this slice. Full creative coverage,
weighted engines, multi-GPU, task-list/reviewer loops and restart tests remain in
the ten-block plan.

Assistance: this story used seven messages overall, six follow-ups; the visual
repair portion used three messages including C461. Earlier image selection was
operator assisted. Do not credit all setup or the final Library/player check to
Rocko. A separate FirstPartyUiProbe render-status request returned owner-scoped
404; it does not establish that the job was missing. The Library provenance and
actual rendered file prove completion. No authorization was bypassed.

Owned cleanup is clean: source process and visible browser exited, no active
lease, process binding, render worker or Speech worker survived. No global WSL
shutdown, new local LLM load, build, install, activation or download.

References:

- artifacts/maintenance/creative-video-layout-repair-20261004/manifest.json: complete immutable packet.
- repair-request-result.json, layoutrepair-operation.json and edit-preservation-check.json: C463 behavior and exact edit.
- finish-request-result.json and rendered720-operation.json: C464 behavior and single render.
- product-checks.json, ffprobe.json, decode-loudness-black.txt and products/: technical checks, rendered video and frames.
- operator-ui-reconnect/: visible project, Media, player snapshots/screenshots, governed journal and clean shutdown.
- review-packet-source-index.json: 15 current source/test/contract files checked against C455-C462; this live slice changed none.
- 2026-10-04-CREATIVE-EDITOR-REPAIR-RECIPE.md: source guidance used in this run.
- 2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md: remaining scope and acceptance gates.

Next: reduce completion/discovery friction using existing authorities, then finish
subtitle readability and bounded independent review. Do not regenerate or rerun
this video merely to confirm already measured success.
