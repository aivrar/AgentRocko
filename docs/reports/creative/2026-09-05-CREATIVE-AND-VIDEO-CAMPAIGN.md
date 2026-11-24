# Creative libraries and Linux video editor campaign

Status: in progress. This report records live findings, not complete donor
qualification or a promoted portable. Chris requested creative-library testing,
UI diagnosis, and Agent Rocko authoring its own repairs. The Linux VME donor is
the reference; the separate Windows VME remains excluded.

## Live execution so far

- All 51 VME audio recipes were checked through the same typed application
  client used by the native UI. All 36 NumPy recipes generated two-second WAV
  outputs. All 36 complete artifact payloads matched their manifest hashes,
  decoded as 44.1 kHz stereo 16-bit PCM with exactly 88,200 frames, were
  non-silent, and had no clipped samples. This is short technical smoke
  coverage, not listening, long-duration, determinism, or load qualification.
- All 15 FluidSynth recipes are blocked by the explicitly unfinished qualified
  binary/SoundFont execution binding. The installed SoundFont alone does not
  make these recipes executable.
- A new isolated named project, `QA Creative Video 20260905`, saved a two-line
  title and rendered a real two-second 640x360 MP4 through `vme.render`, H2, and
  CAS. Submission returned in 316 ms. The output hash was verified and a frame
  was decoded and visually inspected: both title lines appear correctly on the
  requested dark blue background. The user's current project was not edited.
- The live component availability projection reports all 20 optional TTS
  offers and 13 optional Omni offers blocked. Whisper has a qualified component
  pack but shared dependency activation is unavailable. Other offers also lack
  qualified component locks. No blocked offer is counted as installed/tested;
  no model downloads or local model execution occurred in this pass.

## Repairs installed and hands-on editing

Rocko authored the repairs below through its actual `smoke_finch` chat. The
external assistant reviewed, applied and tested those exact outputs. These are
bootstrap repairs, not sealed H4 candidates: the current whole-file candidate
interface cannot patch these large modules within its 4096-character limit.

- The strict Beat Analysis client now accepts the backend's current manual
  preview contract while retaining malformed-response rejection.
- Ordinary title clips accept tabs and line breaks while still rejecting
  other control characters. The two-line QA project opens again.
- The editor header and timeline toolbar are more compact. Technical project
  identity is collapsed; source preview is explicitly labelled; selecting a
  title clears unrelated selected source media.
- Native manual import, source playback and adding a video clip passed. Manual
  trim then exposed a backend defect: immutable JSON arrays arrive as tuples,
  but compound edits and subtitle replacement accepted lists only. Rocko's
  three-line repair accepts both while preserving limits and atomic rollback.
  It passed under the installed direct CPython 3.14.7 as well as host tests.
- The native trim controls now saved `qa-video` at 1.5 seconds, revision 4, and
  the Render controls exported the edited two-second project. The remaining
  title lasts two seconds. The real render contains one video, one audio and
  one text layer. Full output bytes matched CAS SHA-256
  `4ad68a4a40f2da9c394776fa538a725cbfed4fd658cb836a23a8eb4de4da1ea0`.
  A stale revision-3 edit was rejected and left revision 4 unchanged. The
  user's `current` project remained unchanged throughout.
- Beat Analysis opened through the native Create > Music & Audio controls,
  checked and analyzed the generated `acid` WAV. Submission took 1.35 seconds;
  the completed map contains six beats over two seconds, estimated 121.243 BPM.
  Full map bytes matched its CAS hash. This confirms execution and artifact
  integrity, not perceptual beat-detection accuracy.

The installed UI batch adds bounded recovery for read-only requests
rejected before admission with `429 ui.concurrent_limit`, and replaces the
creative result JSON wall with visible status/beat metrics and closed Details.
Other 429 causes, transport failures and effect requests are never replayed.
One monotonic deadline covers retries and backoff. At this checkpoint source
tests pass. The native result check now shows `Completed`, six beats,
`~121.2 BPM`, and `2.0 s`; Details starts closed and expands to the retained
operation data. No page errors occurred. Repeat analysis reused the original
map manifest and created a distinct new receipt. This repeat took 8.07 seconds,
including a roughly seven-second decode; it is not a speed improvement over
the first 1.35-second run, and those two samples are not a performance benchmark.

### Repeat-run finding and Grok authoring

The repeated native Beat Analysis test exposed another genuine defect:
`vme-beat-operation-d2e05b8c-e50b-45dd-9fe0-505c7f5451a4` reached
`vme.beats.persistence_indeterminate`. A focused reproduction confirmed
`ProductArtifactConflict`: identical map bytes already existed with the first
operation's immutable creator metadata. Source analysis was not the failure.

On the `grok-codex` routing profile, Grok answered a direct two-sentence video
question in 20.4 seconds without tools/delegation. It then authored a content
reuse repair in 143 seconds and a correction in 30.7 seconds. The external
review caught its missing `sha256:` identity prefix before application. The
repair verifies existing bytes and exact compatible producer/media/source/
request metadata, preserves the original manifest, and creates a new receipt
and reference for the new operation. It also adjusts the client and product
attachment adapter to distinguish map origin from receipt operation.

Two new client cases and the existing focused client tests pass (14 total).
Rocko authored the remaining pure-core correction. The complete beat analysis,
artifact loader, core attachment and new regression batch passes 67 tests.
The full-chain test attaches a new operation's receipt to the original map;
competing publication and incompatible metadata still behave correctly.
The final pure-core install and actual-artifact chain check pass under the
installed direct CPython 3.14.7. All five hashes match the reviewed bootstrap
records. The actual six-beat map from the first operation attaches with the
new operation's receipt and reports the new analysis identity.
Do not remove or overwrite the retained failed operation or its PCM.

Visual QA also found the shortened source preview could crop an intrinsic
video inside an auto-sized grid track. Grok authored explicit bounded grid
tracks and image/video sizing. That CSS is installed in the current restart
and the final loaded native frame is visible without cropping. The video has
readyState 4, its full element fits within the surface, native controls remain
visible, and no media error occurred. Five layout widths still have no page
overflow, but the timeline remains too low in shorter/narrower windows. No
full composed preview or completed editor usability redesign is claimed.

### Additional restart finding

After a normal restart, both the earlier completed beat job and the retained
indeterminate job return `vme.beats.operation_not_found` through the native
typed client. Read-only inspection confirms that `require_owned` keys these
jobs to a `first-party-ui:<session>` principal, which changes at restart.
The durable operation and artifacts still exist. This is a separate ownership/
resume defect, not deleted history, and remains open. No owner records were
rewritten and no identity checks were bypassed to conceal it.

## Final checkpoint for this continuation

- AR is open and idle on the OpenRouter worker/chat plus Grok reviewer profile.
  Final normal launch: 2026-09-05T11:32:05.8347797Z; launcher PID 18464,
  native runtime PID 15900. No model work is left running by this campaign.
- Broker integrity is `ok`: no active leases, activities, native-process
  bindings, cleanup-required entries or provider-quota reservations.
- Native installation controls were inspected for Whisper, ComfyUI and
  FluidSynth. Each visibly reports its blocker; installation review is disabled
  or absent. No unavailable engine is counted as tested or installed.
- Validation totals by focused batch: 26 edit-service cases plus four
  subtests; 67 beat/attachment/reuse cases; 47 client/editor cases followed by
  14 beat-client cases (12 overlap, two additional reuse checks). Changed
  Python modules pass Ruff. The focused new probes live in the QA evidence
  folder; this is not a full repository CI run or every-engine qualification.
- Grok supplied real repair code as the chat provider. Its simple answer,
  slower repair response, missing-prefix defect and failed independent review
  are retained evidence; no blanket model-quality conclusion is drawn.

Next dependency-ready work: fix durable creative-job ownership across UI
sessions; repair in-turn context management and large-file self-build support;
complete composed timeline preview/direct editing and large video ingestion;
qualify shared activation and individual optional creative engines before
actual model downloads/execution. Keep the user's no-local-model constraint,
existing exact effect boundaries and Rocko-authored repair workflow. The full
creative-library and donor-parity campaign remains open.

## Remaining defects and port gaps

1. Editor vertical density still needs work, especially at narrow heights.
   Removing the oversized header is only part of the usability work. The
   first installed layout passed five widths (390 through 2048 pixels) with
   no horizontal page overflow; the second compact toolbar needs its final
   live layout measurement.
2. The native editor reload once received `429 ui.concurrent_limit`; a manual
   retry recovered. The new bounded client recovery addresses that rejection,
   but the exact source of the original request overlap is not established.
3. Main-agent context handling still fails after moderately large tool results,
   despite durable history/checkpoint authorities. A manually prompted short
   continuation worked; automatic in-turn compaction is not thereby proven.
4. The original Linux donor has a composited timeline preview, including dual
   video layers, text/effect overlays and transitions. AR currently previews
   selected source media. No full timeline-preview parity is established.
5. The native editor imports files through the bounded inline 5 MiB ingress.
   This is inadequate for typical video footage; large-file artifact ingestion
   and the editor's use of it remain a separate major gap.
6. Interactive editing still relies heavily on generic command/JSON inspectors,
   including a prepare/preview/apply sequence. Backend command support is not
   equivalent to donor trim handles, split/snap/undo controls, or effect and
   keyframe editors. GPU rendering, AI scaling/interpolation, animated
   backgrounds and remaining beat/effect behavior are explicitly deferred by
   the production render capability projection.
7. The first concurrent audio catalog read returned a generic internal failure.
   Subsequent serial reads returned all 51 styles; a fresh installed CPython
   process with two concurrent catalog readers also passed. Cause unresolved;
   do not call it repaired or attribute it to the power outage.

## Rocko authoring and review observations

- The main agent's first repository audit failed after three tools with
  `context_budget_exhausted`. Its next assignment requested a new beat-repair
  operation, but it proposed running the old cancellation-repair operation.
  Exact arguments were inspected and that request was cancelled without
  approval or execution.
- The existing `smoke_finch` sub-orchestrator was given an explicit user chat
  grant and authored the beat validator, multiline text repair and editor
  snippets. Several editor drafts contained syntax, invented field, or CSS
  selector mistakes; those drafts were rejected before source application.
- Direct chat with reviewer capsules is unsupported by the product. A grant
  does not change that contract. Grok was therefore exercised through the
  actual reviewed operation path.
- Manually submitted `creative-ui-repair-review-01` ran the OpenRouter worker
  and independent Grok CLI reviewer. Grok rejected the CSS because it changed
  the existing grid stack into flex despite the bounded assignment. It found
  the supplied JavaScript contract/text/splice changes consistent. No executed
  tests were claimed by Grok. The main agent was then tasked with creating a
  new reviewed operation to correct that exact rejection.
- The main created `creative-ui-css-corrected-02`, then exhausted its context.
  A short new instruction let it run that existing operation. The worker
  corrected the two rejected CSS declarations, and Grok approved the actual
  dependency (`480e39cb416d28e5ea2d870297a02c52ece5f3a9485e57a084a0f5e765552740`).
- Read recovery was authored in two drafts. The first could dispatch after
  an expired session-acquisition budget; the external reviewer rejected it.
  The corrected method passed the bounded timeout/cancellation probes.
  `creative-read-retry-review-01` completed its OpenRouter audit, but its Grok
  review failed with `executor_error:ModelProviderError` after about 180 seconds.
  There is no Grok verdict for this batch; it is not recorded as approval.
- Beat feedback also required a correction: the first draft hid operation
  state when metrics existed and missed top-level audio artifact responses.
  Rocko supplied a corrected full function before application.
- Validation so far: 26 Python tests plus four subtests pass, including
  immutable array handling, undo and rollback; the installed CPython repeats
  the four relevant immutable-array cases successfully. The latest focused
  Node batch passes 47 tests, including current beat/title contracts, existing
  client/editor behavior and 16 read recovery cases. Native visual checks are
  separate evidence, not inferred from these test counts.

## Evidence

`artifacts/qa/creative-campaign-20260905/` holds the live inventory, installation
availability, every recipe result/progress row, full WAV validation, MP4/frame,
before-repair regression output, exact AR prompts, authored code, and a staged
bootstrap preview with before/after hashes. This preview is not a sealed H4
candidate. The existing mediated self-build interface cannot patch large files
within its 4096-character whole-file limit, so any installed repair must be
reported as externally applied AR-authored bootstrap work.

Some conversation/operation receipts are saved by the reused native UI driver
under `artifacts/qa/chat-canvas-20260904/`, including
`creative-css-output.json`, `creative-grok-review-output.json`, and the
`rocko-*-result.json` authoring receipts. The real CSS review output hash is
`523575814dd02b392d0f36d4fb6e8254f7012b5db739a558fefbb1be2eb6be8e`.
