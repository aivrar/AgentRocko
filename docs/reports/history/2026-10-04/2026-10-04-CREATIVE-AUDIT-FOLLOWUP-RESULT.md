# Creative audit follow-up: C443

2026-10-04. Source-only continuation of C442 / Claude's C432-C441 audit.
Authority: [creative execution plan](2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md).
Evidence: [C443 packet](artifacts/maintenance/creative-audit-followup-20261004/README.md).

## Actual result

Rocko started the durable narrated-production recipe, Kokoro produced three
recordings, Codex Sol repaired the project timing, and Grok approved the exact
review token that started the background render. The operator did not submit
the render. The production is durably `completed`.

The [finished video](artifacts/maintenance/creative-audit-followup-20261004/products/retro-space-story.mp4)
is 16.57 seconds, 1280 x 720, 30 fps, H.264/AAC, 5.11 MiB.
Artifact: `sha256:f671f7120b67d3a710d1b25b63e652da29dab68f70cc2fd113e909f15d66662f`.
Project: `Retro Space Story`, revision 3.
Production: `retro-space-story-20261004-1`.

Measured checks pass: -16.2 LUFS, -1.5 dB true peak, no long near-black
intervals, and no decode errors. Installed Whisper base independently
transcribed all three narration clips with zero normalized word errors; all
33 word timings are ordered and inside their respective recordings. The
12 subtitle groups contain the exact scripts. Those transcription jobs were
started by the operator through the visible Speech UI, not by Rocko.

The final video was loaded and played in visible Edge through AR's governed
Playwright runtime. The purple scene and its subtitle were visually inspected;
the screenshots and browser journal are retained. This is native Edge playback,
not installed native-host qualification. Audio listening quality, exact
subtitle-to-sound alignment and the final music-stem level remain separate
checks. The mixed-video measurements do not establish those claims.

The three backgrounds are real model-submitted, weight-free Comfy color cards,
not neural image generation. Procedural music ends at 15 seconds; the final
picture ends around 16.55 seconds. The operator explicitly accepted this short
music-free ending. Do not call this a polished illustrated film or a music video.

## Source fixes in this slice

- Existing creative observe tools are available to the master, including owned
  Speech receipt history and durable-production preview/status/list. Effects
  still require approval; helpers/reviewers gain no generation authority.
- Approval controls show a deadline and refuse expired approval. Waiting still
  counts against the current active-turn wall clock. No timer-pause decision
  was silently applied.
- Failed or cancelled turns retain bounded host-written references to completed
  effects and service IDs. The note is evidence, never an instruction or a claim
  that background work finished. Grok's failed render turn demonstrated this
  live: the production ID and two effect receipts survived.
- Speech history has an optional newest-first order. Earlier defaults remain.
- Narration normalization is selectable in the recipe, builder and manual UI.
  FFmpeg now normalizes before applying clip gain; the previous order could
  raise quiet normalized music back to full volume.
- Omni idle discovery uses readiness states rather than one English sentence.
  Approval-panel labels reset correctly after continuation.
- Focused examples cover actual Comfy setup, compile/submit/status/output
  collection, Media inventory, failed-turn recovery, compound timeline repair
  and durable-production resume. They use the real routes and existing controls.

## Autonomy and failures: keep the narrow conclusion

**A completed assisted background-production chain is proven. One-prompt
autonomous delivery is not.** The transcript retains every continuation,
failed discovery call, safe refusal and operator setup correction.

Operator assistance included live-role setup, normal exact approvals, several
continuation prompts, Comfy-node hints and collection of completed color-card
outputs, acceptance of the shorter music bed, corrected test CLI context
settings, source restarts to load edited examples, and final UI/quality checks.
The model repaired the timing and submitted the final render; no operator
timeline edit or render submission is credited to it.

Earlier calls in this slice used Astra before the user's latest steering.
After that instruction, only Codex Sol and Grok were used. The isolated saved
configuration now uses Grok 4.6 / medium for the lead and gpt-6-sol for review,
both at a declared 65,536-token context. Installed settings were not changed.

Codex Sol first hit a refused outside-catalog call, then missing timeline/resume
examples, then incorrectly claimed tools were unavailable without calling them.
An initial Grok attempt was refused before inference because the test settings
had saved an 8,192-token context. This was corrected and verified. Grok then
started the render successfully but exhausted context afterwards; the render
continued and finished. Its separate read-only confirmation turn also exhausted
context after repeated discovery and metadata reads. Both streams are retained.
Do not infer a provider defect or a context-limit fix from these records alone.

## Verification and self-audit

Targeted checks cover normalization, real FFmpeg gain, registry examples,
read-only routing, approval expiry/cancellation, failed-turn notes, history,
UI controls and API generation. Failed intermediate logs are kept next to the
successful corrections. No full suite was run and overlapping runs are not
summed into a misleading grand total. The evidence index identifies the relevant
final checks and their limitations.

All 8,236 older tool definitions in discovery versions 1-58 are unchanged.
The new policy is 2.79 / discovery 59. API regeneration v9 succeeded and the
running app served the final examples. Seven new test files are explicitly
recorded. Every unchanged line keeps its original ending. The final added
example test file passes Ruff.

The implementation reuses existing authority, registry, durable-job and artifact
stores. It adds no dependency, new scheduler, effect bypass or model-generated
raw Comfy graph. The live result validates the narrow background recipe; it
does not qualify every creative engine or every recovery path.

Efficiency correction: no further model confirmation attempts or rerenders are
needed for this product. Keep the failed evidence and use it to address discovery
and delivery. The operator also made several label/path mistakes; these are
retained and must not be attributed to model capability.

## Open work and sensible order

1. **CN04: manual/model production ownership parity.** The model-created
   production is owned by `capsule/rocko`. The authenticated user can open its
   saved project and Media video, but the same production's manual status
   endpoint returns 404. Add explicit, permission-checked delegated access;
   do not treat every capsule as the user or change only the parent's owner
   while its Speech/render children retain a different owner.
2. **CN05: reliable final reporting.** The failed-turn note preserves IDs and
   Grok found the finished product in its continuation, but it did not return a
   final reply. Inspect saved context/discovery cost before changing budgets.
   Avoid further blind provider retries on this completed product.
3. Finish CR08's independent listening/mix/sync and reviewer assessment against
   this saved product. Do not regenerate it for a fresh evidence packet.
4. Continue CR04b/CR05b with one affordable weighted engine at a time, then
   cancellation/recovery, resource placement, multi-GPU/offload, music-video
   tasklist/reviewer loops and measured skill reuse. No weighted creative
   engine, general tasklist loop or learned-skill benefit is claimed here.

## Resume and cleanup

The source backend exited 0 through the visible shutdown control. Owned ports
10218, 10228 and 18388 are closed. The separate browser helper reported zero
remaining workers, resources and cleanup. Unrelated Omni was not terminated.
No packaging, installation, activation, model download or paid media generation
occurred.

Saved state remains `/var/tmp/ar-creative-narration-20261003`. The packet's
`source_launch.py` starts current source against it; `ui_console.py` opens one
visible governed Edge session. Inspect current capacity/configuration before
continuing. One-time edit, record and seal scripts are historical records,
not restart commands. C441 and all earlier sealed packets remain unchanged.
