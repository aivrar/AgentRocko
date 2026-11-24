# Claude audit: creative orchestration C432–C441

2026-10-04. This is an independent, read-only audit of the whole creative batch, from the C432 plan to the C441 lighthouse story. It covers:
- the ledger receipts;
- the 31 changed files and their saved originals;
- the 9 evidence packets;
- the brief `2026-10-04-CLAUDE-CREATIVE-C432-C441-AUDIT-BRIEF.md`.

Evidence is in `artifacts/maintenance/claude-creative-c432-c441-review-20261004/`; its README lists every file.

## Verdict

**The engineering is careful and the reporting is honest.**
- The hash chain, line endings and all nine packets verify.
- Every changed test and its callers pass on the final bytes: 148 Python and 203 UI tests. The API contracts regenerate byte for byte.
- No permission was widened: the routing policy is still 2.78.0, and reviewers and helpers gained nothing.
- C441 is honestly labelled as an assisted product pass, not one-prompt autonomy.

**The lighthouse video is real and technically valid.** It plays, decodes cleanly, has the right format and is model-rendered. But it **fails three of the plan's own quality gates when measured**:
- audio is −23.0 LUFS against the −16 ±1 target;
- the "quiet music" is 33.5 dB below the narration, so it is effectively inaudible;
- the whole picture is near-black (average luma 16), so the plan's black-frame check flags all 18.5 s.

The captions are three paraphrased titles, not subtitles timed to speech, as Codex already said.

**The autonomy failures are mostly product and design gaps, not model ability.** Three causes dominate, and each has a small fix using existing parts:
1. **The 5-minute turn budget keeps running while waiting for approval.** A pending approval also stays actionable after the turn has run out of time. In turn 4 the render finished 14 s before the deadline. The status-check approval that would have reported it was clicked 94 s *after* the deadline, and the call never ran (D1).
2. **The master has no approval-free reads for creative services.**
   - 28 of the 32 approved calls were reads, and only 4 were real effects.
   - 21 of those 28 reads are already served by existing read-only "observe" tools.
   - The master role simply isn't given them (D2).
3. **A failed turn leaves nothing for the next turn to continue from.** Conversation history only stores messages, so the render's operation ID existed only in the dead turn's tool receipts.
   - The C441 capsule couldn't read those receipts. A normal master could, through `orchestrators.read` `saved_chat_activity`, but no example teaches that path (D3).
   - **No new render-history API is needed.**

## Integrity

- **Chain.** 57 recorded changes to 31 files, and every stage continues its predecessor. Four files appear in the ledger for the first time, and their saved originals match the recorded before-hashes. Current bytes equal the last after-hash for all 31 files.
- **Line endings.** All 45,841 unchanged lines are byte-exact. **No added line breaks its file's convention**, so the C429 D7 lesson was applied.
- **Packets.** Manifests verify:

  | Packet | Files verified |
  |---|---|
  | Plan | 7/7 |
  | Follow-up | 9/9 |
  | C435 | 33/33 |
  | C436 | 35/35 |
  | C437 | 30/30 |
  | C438 | 27/27 |
  | C439 | 23/23 |
  | C440 | 69/69 |
  | C441 | 967/967 |

- **Unmanifested files (H1).** Two packets hold files their manifests don't cover; all predate sealing:
  - C438: 92 files, including pytest temp folders with SQLite stores, three logs, and three unused copies of unchanged schemas;
  - C440: 143 pytest temp files.
- **What this review did not do.** It changed no source or evidence and opened no SQLite file. Afterwards no `.pyc` file existed in the packets, and `.pytest_cache` is unchanged (dated 2026-09-19).

## Findings

| ID | Severity | Type | Finding | Smallest fix and regression test |
|---|---|---|---|---|
| D1 | **Medium** | Product defect (approval UX and turn budget) | Approval waits use up the 300 s turn budget (`mediated_model_tools.py:70`, `:115`). Yet `pending` keeps offering the approval after the deadline (`orchestrator_fabric.py:3972-3976`), and `approve` then demands a resume that can only time out (`:3980-3996`).<br>C441 evidence:<br>• turn 4 budget ended at 1813.2 s; the render completed at 1798.9 s;<br>• the poll approval was offered and clicked at 1907.4 s; no receipt follows;<br>• screenshot 377 shows "Approval needed 4m 39s" with no deadline shown. | **(a)** At the turn deadline, mark the turn's pending approvals expired. Show "This turn ran out of time — continue in a new message" in place of Approve. Show the remaining turn time on the approval card. Test: an approval past its deadline is refused before resume, and the UI offers no Approve button.<br>**(b) Decision for you:** stop the model-work clock while waiting for the user, within the approval's own `expires_at_ns` (already part of `approve`). Exact per-effect approval stays. Test: a 10-minute approval wait leaves the model-work budget unchanged. |
| D2 | **Medium** | Design gap (speed and autonomy) | `orchestrator.primary` has no observe skills or authorities (`harness_routing.py:934`, skills at `:1060-1065`; authorities lack `media.read`, `tts.observe` and `omni.observe`). So the read-only projections at `mediated_application_services.py:381+` (`tts.manage.observe`, `vme.projects.observe`, `vme.render.observe`, …) never reach the master. Every status, list, load, analyze or poll call needs an approval.<br>C441: 32 approvals = 4 effects + 28 reads; 21 of the reads are covered by existing projections. | Give the master and recursive orchestrator roles the existing `tts.observe`, `vme-media.observe` and `omni-comfy.observe` skills and authorities. This needs a policy and discovery version bump, as in C429. Also add three things no projection covers yet:<br>• `history` to `application.tts.synthesize.plan`;<br>• a `vme.production` observe projection for `list`, `status` and `preview`;<br>• optionally a dry-run `tts.manage load`.<br>No effect authority changes. Test: a master can call those reads without approval, and the effect actions still require it. |
| D3 | **Medium** | Product gap (continuing after a failure) | A failed turn records only the user message and a failure event (`orchestrator_fabric.py:4690-4724`). Conversation history indexes messages only (`historical_archive.py:261-281`).<br>The execution archive needs an operation ID the model doesn't have, plus a manual refresh. `saved_chat_activity` (`orchestrator_fabric.py:3710-3735`) does expose the dead turn's prepared tool arguments, including the caller-chosen render `operation_id`, but **no published example mentions it**.<br>Result: C436 and C441 both lost an operation ID. In C441, turn 5 never queried the render. | **Smallest:** run creative work on the normal master, which has `orchestrators.read`, and publish one example: "Recover work from a failed turn" (transcript → `saved_chat_activity` → exact status).<br>**Most reliable (small code):** when a turn fails after successful effects, have the host append a bounded `chat.notification.message`. It would list each succeeded effect's tool, action, caller-chosen operation or idempotency ID, project selector and returned artifact IDs. This uses the existing saved-activity projection, and notifications already reach the model as user-role context (`harness_context.py:24`).<br>Test: a timed-out turn after `vme.render submit` → the next turn's context contains that operation ID. |
| D4 | Low-medium | Quality gap | The compact production builder hard-codes `normalize_audio: False` (`vme_production.py:306`). So a model cannot reach the render's existing per-clip loudness normalization (`vme_ffmpeg_compiler.py:2398-2400`, default −16). Nothing checks the music level relative to the narration.<br>Both story videos (C440 and C441) measure −23.0 LUFS. In C441 the music sits 33.5 dB under the narration (about −60 dBFS in pauses). | Accept `normalize: true` for `narration` and `dialogue` audio tracks, mapping to the existing per-clip normalization, and default it on for narration in the examples. Recommend a music level of about 15–20 dB under narration.<br>Also add an audibility bound to the plan gate: "music audible: 12–24 dB under narration".<br>Test: the builder emits `normalize_audio` for narration, and the compiled chain contains `loudnorm`. |
| D5 | Low | Product defect (usability) | Speech `history` pages in operation-ID order, not by recency (`job_document_store.py:645`; `tts_application_services.py:1887-1914`). Model-chosen and UI IDs sort arbitrarily, so the newest job can be on any page. The example promises "Find saved Speech operations after an interrupted chat". | Order by `(updated_at_ns DESC, document_id)` with a matching keyset cursor, or state the order in the example. Test: the newest of 25 jobs appears on page 1. |
| D6 | Low | Fragility | The Omni idle status is recognized by exact equality on the English `reason` text (`creative-workspaces.js:28-29`, `:214-215` ↔ `omni_application_services.py:3502`). Backend wording drift caused the C437 regression. The new test hard-codes the same sentence (`tests/ui/omni-idle-discovery.test.mjs:5`), so it cannot detect the next drift. | Match on a machine-readable state, such as an idle code. Or add one test that reads the backend constant. |
| H1 | Low | Evidence hygiene | Two sealed packets contain 92 and 143 unmanifested files, including pytest temp state with SQLite stores (see Integrity). | Point `--basetemp` outside sealed folders, or list those files in the manifest. |
| H2 | Low | Tracking | The ledger `checkpoint` is still the C434 one: it says "active_item CR01a" and "no creative product run". The progress document is current; the ledger resume pointer is not. | Update the checkpoint with the next receipt. |

## What caused each C441 timeout

Every one of the 73 tool calls ran in 0.44 s or less, so the budget went to approvals, operator waits and model steps.

| Turn | Result | Time sinks | Cause class |
|---|---|---|---|
| 1 | Timed out | • 8 approvals, all reads<br>• 4 operator inspections of reads the helper didn't allow, 82 s in total<br>• 7 example reads | Product (D2), operator, model discovery |
| 2 | **Completed**, with an honest "unfinished" reply after submitting narration | • 8 approvals (7 reads)<br>• 12 s inspection of the submit | Good model behaviour |
| 3 | Timed out after creating the project | • 7 approvals (5 reads)<br>• 94 s of operator inspection on import and create | Operator, product (D2) |
| 4 | Timed out, while the render completed | • 7 approvals (6 reads)<br>• 107 s gap between two reads (model or helper time)<br>• 57 s inspection of the render submit<br>• the last poll approval came after the deadline | Product (D1, D2), operator |
| 5 | Timed out without querying the render | • a 237 s gap between two read calls, probably while the attendance helper wasn't running (the export lacks prepared-event times, so this can't be separated)<br>• no knowledge of the render's ID | Setup (no `orchestrators.read`), product (D3), operator |

**Model behaviour that should be credited:**
- It chose deterministic, replay-safe IDs (`lighthouse-render-20261004-revision-1`).
- It never repeated an effect.
- It made no false completion claim.

**Model behaviour that cost time:**
- It reread `contracts.read` examples in every turn (26 calls, roughly 10 s of model time each).
- It used direct tools although the async recipe fits better (Next slice, step 4).

**Setup issues:**
- The narrow capsule lacked `orchestrators.read`, `history.read` and `operations.read`.
- The helper's allow-list and run window caused stops and gaps.

These should not be counted as product defects.

## Smallest reliable remedy for the unreported render

1. **Today, with no code.**
   - Use the normal master: it has `orchestrators.read`, which is read-only and needs no approval.
   - Publish one example: transcript → `saved_chat_activity {capsule_id, request_id}`. The prepared `vme.render submit` arguments there contain the caller-chosen `operation_id`.
   - Then `vme.render operation`. Resubmitting with the same `operation_id` and `idempotency_key` replays instead of rendering twice.
   - Verify once on the existing saved C441 state, without regenerating.
2. **Make it reliable** with the host-written failed-turn digest (D3). This fixes every service at once, so there is no need for per-service history APIs such as a new `vme.render history`.
3. **Reduce how often turns fail** with D1 and D2, then route multi-step stories through the existing recipe.

## Claim corrections

- **K1, "Three visual scenes" (C441 qualification).** All three shots use one 640×360 solid dark image (`444a549b…`). With the vignette, average luma is about 16. The scenes differ only in caption text. The prompt allowed simple backgrounds, but the product reads as a black screen with captions.
- **K2, quality gates are measured failures, not just "unreviewed."** Loudness is −23 LUFS against −16 ±1. The music is effectively silent. The black-frame check flags the whole video. Captions are titles and so fail the plan's word-timed caption gate by design. The frame rate is 24 fps, while the plan's video baseline says 30 fps; either declare it or amend the gate.
- **K3, test receipts.** The packets record pass counts but not the source hashes they ran against, so I reran everything on the final bytes. Every changed test file passes, and nothing contradicts the counts.
- **K4, Markdown test.** It is still unrun on the qualified runtime. Its script passes on the system Node.
- **K5, my own C433 correction.** Images reach models at 512 **or 1024** px depending on context (`model_images.py:22-24`), as Codex's follow-up noted. My blanket "512 px" was wrong.

## Requested areas

- **Permissions: good.**
  - No policy or catalog change happened in C435–C441.
  - Speech history is read-only, owner-filtered in SQL and leaks no private job ID; owner override is refused (tests pass).
  - Chat artifact buttons only navigate: they accept lowercase `sha256:` IDs at word boundaries, at most 4, from the first 64 KiB of text. Media still checks access, and nothing loads automatically.
  - The private-retention response is strictly validated.
- **Speech generation, import and recovery: proven with assistance.**
  - Kokoro generated and imported; Whisper transcribed the welcome clip with WER 0.
  - In C441, narration was recovered after a restart using the ID from the model's previous reply.
  - Discovery from history is proven only after an ID handoff.
- **Omni discovery: UI fixed.** The idle catalog shows nine audio engines (C437). There is no weighted Omni generation (see D6).
- **Comfy: operator-only baseline.**
  - A live CPU instance listed 518 node classes.
  - AR compiled `EmptyImage` → `SaveImage` from named nodes into an exact-colour PNG (verified as 640×360, RGB 12,22,35).
  - No model-owned workflow, weighted model, extension or template conversion was tested.
- **Editor sync: sound.**
  - One read is in flight at a time, and the watch stops during the view's own commands and on suspend or dispose.
  - Stale or late results are discarded, and an evicted cursor reloads.
  - Focused inputs defer updates. Dirty inspectors show "clip changed; reload before preparing". JSON replacement requires a fresh review against the current base.
  - Minor: a first open pages events from cursor 0 back to back. It is bounded, but starting at the head would be cheaper.
- **Rendering: sound.** The model-submitted render is exact-revision, used one attempt, and has three dependencies. There is a revision-checked selector rule (named = revision, current = change token), tested at the real binding.
- **Media delivery: good.** The C439 buttons open the exact WAV, and naming is still basic.
- **Progress feedback: truthful.**
  - Waiting for approval shows no spinner and says to review the request. Spinners respect reduced motion through the global `!important` rule (`app.css:7472-7490`).
  - Gap: the approval card shows elapsed time but not the turn deadline (D1).
- **Shutdown: proven for the isolated source run only.** Owned PIDs exited, ports 10218, 10228 and 18388 closed, and browsers closed with zero resources. No native qualification is claimed.

## Proven versus not yet proven

| Proven (with the stated assistance) | Not proven |
|---|---|
| Kokoro narration plus import; Whisper ASR on one clip | Weighted Omni music, SFX or speech; any multimodal engine |
| Procedural ambient WAV (numpy) | Weighted Comfy image or video, extensions, updates, native-template conversion |
| Weight-free Comfy graph compile, run and import (operator-driven) | Model-owned Comfy workflow |
| Two-view live editor sync with draft and undo protection | Multi-GPU placement, offload, concurrent jobs |
| Model-built editable projects; model-submitted render (C441) | One-prompt completion; async recipe live run |
| Media navigation and playback; source shutdown | Reviewer, tasklist and repair loops; listening review; WER for C441 |
| | Broader cancellation and crash recovery; music video; skill capture and reuse |

The plan's status table matches this: nothing is marked `live_verified`. Per-sub-block status (for example CR07a) would show the progress more clearly.

## Verified, rerun, still open

- **Verified from saved evidence without rerunning:**
  - transcripts, tool receipts and approval logs;
  - render and product records;
  - shutdown records;
  - screenshots 377, 397 and the scene frames;
  - the C436/C437 verification JSON.
- **Rerun, because final-source receipts were missing:**
  - Python: 148 passed;
  - UI: 203 passed;
  - Markdown on system Node: passed;
  - contract regeneration: 122/122 identical;
  - decode-only media analysis.
- **Still open:**
  - ASR/WER and listening for C441;
  - any live check of D1–D3 fixes;
  - the 237 s gap in turn 5, which can't be split into model and operator time without the prepared-event times;
  - native or installed behaviour.

## Prioritized next slice: fewer prompts using existing services

1. **D1(a):** expire pending approvals at the deadline and show the remaining time. **D1(b)** is your decision.
2. **D2:** give the master the existing observe tools, plus Speech `history` and `vme.production` reads. Expected effect: approvals in a C441-like run fall from about 32 to about 11.
3. **D3:** add the recovery example now, and the failed-turn digest next. Verify both against the existing C441 state with no regeneration.
4. **Qualify the async recipe once** (`vme.production` preview → start → status → exact review → render) on a fresh small P2 story, using the normal master.
   - The recipe runs in the background, so chat timeouts can't lose it, and it is listable.
   - It needs only the start and review effect approvals.
5. **Quality on that run:**
   - narration normalization (D4) and an audible music bed;
   - a different background per scene, from the library or the weight-free Comfy colour graph;
   - ASR WER plus a reviewer pass;
   - frame extraction, loudness and black/freeze facts recorded.
6. **Then continue the plan:** weighted Omni/Comfy (CR04b/CR05b), placement, cancellation/recovery, music video, and skill reuse. Fold in D5, D6, H1 and H2 opportunistically.

Please have Codex record this audit as a receipt.
