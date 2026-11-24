# Agent Rocko creative capabilities: after-operation report and return handoff

**Record C890 · 2026-10-09 local / 2026-10-10 UTC · technical evidence through C889**

**Purpose:** close out the current creative operation for a change of focus, preserve what actually works, and make the remaining work easy to resume. This is a documentation checkpoint, not a claim that every engine, creative mode, operating system or autonomous request is qualified.

## 1. Where we stand

**Rocko can make real, editable, playable creative products through the source app.** Tested paths cover speech, captions, procedural and weighted music, sound effects, weighted Comfy images/video, selected Omni understanding/generation, timeline editing, exact-revision review/render, audio finishing and Media Library delivery. There are real single-prompt completions, automatic background continuations, reviewer rejection/repair loops, saved-project reuse and selected multi-GPU/offload runs.

**The whole operation is not universally complete.** Five optional engine/mode cases remain gated; MiniCPM speech retains an exact-spelling qualification failure; Moshi two-way voice was deferred by the user. There are also delivery, quality, efficiency, recovery and scenario limits detailed below. These must not be converted into passes merely because the main products work.

This report reconciles **458 consecutive receipts, C432–C889**, the original **10 work blocks**, all **26 remaining-checklist rows**, and **39 engine/mode pairs across 12 families**. Those pairs use 28 distinct mode names; they are not 39 separate engines. The current census is:

| Disposition | Pairs | Meaning |
| --- | ---: | --- |
| Selected weighted path checked | 32 | Actual selected model/settings exercised; not all variants or roles |
| Speech intelligibility with strict spelling failure retained | 1 | MiniCPM recovered the spoken content; Rocko/Rocco fails the frozen literal criterion |
| Optional mode/backend/dependency/capacity gate | 5 | Two ACE modes, two Qwen3 modes, one Nemotron mode |
| Explicit user deferral | 1 | Moshi live two-way voice |

The latest technical step was **C889**, which restricted C888's successful Qwen7B GPTQ cold-memory optimization to its exact managed publication and default worker. **This C890 closeout launched nothing and changed no application code.**

### Read these first on return

1. **This report** — present capability, limits, product locations, open items and restart order.
2. [Current 26-row checklist](2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md) — retained R01–R26 requirement IDs.
3. [Original execution plan](2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md) — CR01–CR10 scope, original acceptance criteria, donors and decisions. Its older embedded status tables are historical; use this report for current status.
4. [C432–C889 receipt/reference index](artifacts/maintenance/creative-after-op-report-20261010/receipt-reference-index.json) — every receipt's summary, verification, delivery, changed files, report and evidence paths.
5. [Current source/test file index](artifacts/maintenance/creative-after-op-report-20261010/source-file-index.json) — 491 recorded code, test, configuration and tooling paths with latest receipt and fingerprints.
6. [Remaining-work register](artifacts/maintenance/creative-after-op-report-20261010/remaining-work.json) — stable CA identifiers, next action and acceptance condition; mirrored in section 8.

The [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json) is the receipt history. This closeout updates its stale C462 resume pointer; it does not rewrite old receipts or old sealed packets. General four-donor ratings in that ledger are not fresh ratings for this creative operation.

## 2. Original scope, decisions and delivery boundary

The operation started with C432 on October 3: give Rocko practical control over the creative capabilities a person can use manually, combine them into finished products, and use planning, delegation, review and repair where useful. The original donors were `E:/tts_server`, `E:/linux/template/app/apps/Omni_Studio`, `E:/video-maker-editor` and the production/brain patterns in `E:/linux/template/app/apps/TQ_Server`.

The scope includes the UI, model tools, service APIs, native workers, resource scheduling, retained jobs, projects, Media Library, completion reporting and learning experiments. It does **not** certify every upstream node, checkpoint, codec or donor feature merely because its interface exists. The four-donor comparison and `side_auditor` research remain broader background; they are not a reason to restart unrelated harness or installer work.

Important decisions to retain:

- **Code constructs the JSON.** Rocko selects known Comfy nodes, connections and parameters, or typed editor commands. AR validates and serializes them. Do not replace this with model-authored opaque workflow/project JSON as the normal path.
- **Guided and Full auto both exist.** Full auto is an explicit, request-scoped, finite grant with expiry, revocation and effect limits; it resets after the message. It is not an unlimited persistent grant.
- New creative grants use recipe 29. Recipes 21–29 allow 24 owner rounds within the same 900-second deadline, 64-tool ceiling and explicit action cap. Earlier saved recipes retain their original limits. This is not a global increase to coding, worker or reviewer limits.
- Approval-free reads use the existing read-only tools. Runtime-wide Stop/unload still requires approval where exclusive ownership cannot be proved. Production cleanup acts on its own recorded workers; do not stop a user's or another agent's jobs to make a test pass.
- The campaign excludes paid hosted creative generation and paid Comfy partner/API nodes. Availability of a local Comfy template does not establish that its execution is free. A funded hosted test needs a separate billing decision. Existing CLI subscriptions were allowed.
- Future GPT calls use **gpt-6.1-sol**, not Astra. Grok is also available. Keep GPU-local LLMs unloaded during heavy creative tests unless deliberately measuring their contention.
- Model acquisition uses AR's visible search/download UI. Existing credentials are not a reason to request copies or print secrets. The earlier proposed blanket 5 GB/60 GB limits were not adopted as user rules; ordinary storage/admission and authorization still apply.
- The machine tested has a 24 GB RTX 3090, a 12 GB RTX 3060 and about 64 GB host RAM. The 3060's desktop allocation is not evidence of another model workload. CPU offload trades GPU space for RAM/time; aggregate VRAM is not freely interchangeable for every model.
- Do not launch a full app build, activation or installed replacement under this documentation request. The user's final dependency-delivery authorization applied to C888's exact Qwen backend; it is not blanket release permission.

Most work was exercised in an isolated **source app** with visible Edge, controlled through AR's own browser runtime. Selected dependencies and model components were installed in that environment. **That does not qualify the immutable installed app, native host, fresh-machine onboarding or other operating systems.**

## 3. What the ten work blocks achieved

| Block | Current achievement | Remaining boundary | Key evidence |
| --- | --- | --- | --- |
| CR01 Controls and baseline | Donor/API/handler/UI/model control reconciliation; bounded engine/mode inventory and input preflight | Optional modes and installed coordinated delivery remain | C432, C434, C741, C758–C765, C881, C888–C889 |
| CR02 Planning and autonomous continuation | Direct work, explicit task lists, finite Full auto, progress, saved job recovery, background delivery, pause/resume | Not every natural request completes unaided; long discovery/reasoning remains costly | C453–C457, C650, C747–C753, C775–C776, C785, C843 |
| CR03 Speech and captions | Kokoro/Whisper, reference-input controls, audio-preserving subtitle repair, final-mix transcription and measured captions | Human listening/prosody and every language/voice remain unqualified | C435–C443, C650, C669, C819, C874 |
| CR04 Music and sound | Procedural music/SFX, selected ACE/AudioLab/MOSS/MiniMax modes, FluidSynth, analysis and loudness finishing | Two ACE adapters missing; subjective music quality not certified | C474, C497–C499, C744, C766–C778, C846 |
| CR05 Comfy | Symbolic compiler, weighted generation, native-template export, library inputs, lifecycle, retention and one extension lifecycle | Arbitrary templates/nodes/dependencies/codecs and installed update remain separate | C486, C504, C607, C658, C731–C743, C758–C764 |
| CR06 Placement and concurrency | Selected split components, two independent GPU jobs, CPU offload, fresh admission and bounded native CPU execution | No universal sharding, hard-RAM ceiling or all-combinations throughput claim | C486, C492, C544, C715, C719, C771–C779, C798–C879 |
| CR07 Editor and exact render | Typed timeline/project commands, live two-view updates, draft preservation, undo/refusal boundaries, exact-revision review/render | Native/installed acceptance and arbitrary UI interleavings remain unqualified | C436, C518–C531, C743–C753, C776, C781, C819, C872–C874 |
| CR08 Integrated story | Real single-prompt short postcard plus a completed, measured 48-second story | Longer story included continuation and repair help; aesthetics/listening limits remain | C650, C669, C785, C819, C874 |
| CR09 Music video and review loop | Real music video, persisted reviewer suggestions/owner decisions, independent exact-project review, repair and finish | Some runs needed operator help; final-mix hearing and efficient stopping remain open | C744–C753, C776, C827 |
| CR10 Skills and handoff | Inactive proposal capture/discovery, controlled comparison and complete reference handoff | No substantive learning improvement or automatic publication proven | C709, C744, C755, C890 |

The original plan's older tables still describe FluidSynth, native UI-template export, non-PNG Comfy inputs and persisted suggestion decisions as unqualified. Later receipts above supersede those limits on their tested paths. Do not reopen them from an old summary alone.

## 4. Tested capabilities by area

### 4.1 User experience and orchestration

The UI gained informative active stages, elapsed/progress feedback, pending/completed job views, retained operation inputs and clear completion artifacts. Selected screenshots and actual controls were checked through visible browser sessions; screenshot presence alone is not a functional pass.

Full auto removed the repeated approval bottleneck for permitted creative effects. Compact recipes, focused example lookup, read-only waits, result recovery and durable production stages reduced repeated instruction-reading and lost-result problems. Rocko can return saved work rather than generate it again, and managed production completion can automatically notify the owner after a foreground turn ends.

Selected evidence includes a single-prompt music completion, a single-prompt postcard, saved-video finishing, exact-project correction and an independent reviewer decision loop. C776 persists suggested work and the owner's decision rather than merely mentioning an optional improvement in prose. Failed or blocked historical runs remain failed/blocked; later linked success does not overwrite them.

The model still sometimes spends too many rounds on examples, rereads context, over-polishes a product already within tolerance or needs a fresh conversation/continuation. Full auto does not guarantee universal autonomy. Do not present operator-supplied job IDs, exact tool names, repaired prompts or test setup as model discoveries.

### 4.2 Speech, narration, transcription and captions

- Kokoro synthesis and Whisper transcription were exercised with saved Media output, actual playback, narration reuse and final-product checks.
- Reference voice inputs have consent/basis checks and exact-byte handling. C826 covers refusal without consent and accepted streamed reference bytes. This is a permission boundary, not a copyright detector or a live qualification of every cloning model.
- Production fixes cover speech placement, narration overlap/timing, retained results, cancellation, startup/resource handling and resumed stage delivery.
- The editor/production path can normalize narration and finish the mix. The early lighthouse at about −23 LUFS and near-inaudible music was a real quality failure; later compliant products supersede it as acceptance examples, without rewriting it.
- Final Last Beacon: 93 expected words matched the extracted finished mix with **0% normalized WER**; ten non-overlapping caption cues met the declared timing/readability limits. Details are in section 6.
- Titles and subtitles are distinct tracks. The duplicate-looking text observation was not dismissed as proof of correctness; later full-resolution inspection shows separated, legible title/subtitle content in the inspected frame. That is not an every-frame visual review.
- Existing Speech recovery can retain a contiguous successful prefix. It does not promise reuse of every later chunk after a gap.

Kokoro/Whisper checks sit outside the 39-pair Omni census. MiniCPM and MOSS speech limits are itemized separately below.

### 4.3 Music, sound effects and finishing

Procedural composition, sound effects and selected weighted music paths were exercised, including references, edit/extend/repaint, ranking, extraction/analysis and audio encoding/decoding. PCM/VAE handling and native playback defects were corrected during the operation.

FluidSynth's optional path was exercised after an isolated SoundFont repair: a 12-second acoustic-folk output reached actual Media playback (C768). MiniMax Music3's selected native generation/playback passed (C846). Its later cooperative cancellation and faster active-job stop handling were verified in focused source tests; their end-to-end native latency improvement was not measured.

AR can apply measured loudness finishing to existing media without changing the compressed video stream. C744 proved that cheaper repair path; C753 separately proved native editable-project correction. Do not confuse those two capabilities. Orbit Radio used an analyzed beat map and explicit timeline cut positions; that is not a claim of a continuously reactive beat-driven editor.

### 4.4 Comfy: construction, inputs, models, jobs and extensions

Rocko uses known node definitions and bounded parameters/connections; AR compiles and checks the graph. Native UI-format templates can be converted through the installed native exporter, including the two checked subgraphed templates (C763). Templates are not assumed executable API graphs merely because they are JSON.

Weighted SD1.5 images and Wan video were generated and imported; a native video output stored under an `images` descriptor was handled according to validated media content rather than assumed PNG. Selected outputs were decoded and actually played. Visual subject/style fidelity sometimes failed even though the media was valid. The user accepted moving past the style gap; it remains distinct from technical correctness.

**Inputs are not PNG-only.** C758–C762 cover library JPEG, masks, WAV, FLAC, MP3, Opus and MP4, exact input staging/binding, lineage and cleanup. Other accepted media have boundary checks, not universal weighted live qualification. Output parent relationships, reuse, rollback and retention were checked without mutating older manifests.

Submit, read-only wait, collect, exact-job cancellation, ownership and recovery paths were exercised or fault-tested with their evidence labels retained. Comfy process ownership is not inferred from a port being alive. An uncertain external effect is not silently resubmitted or treated as safely cleaned up.

C764 checked one real extension's discovery, acquisition/dependency review, install/enable, useful node execution, active-worker refusal, revision update, exact rollback and disable. Coordinated core/frontend/template/rootfs/guardian update authority exists in source. **Installed replacement/rollback still needs its separate delivery step.** New upstream templates, paid API nodes and arbitrary extension dependencies require their own compatibility and resource evaluation.

### 4.5 Omni engine/mode census

The exact per-mode records, receipts and limitations are in the [derived current census](artifacts/maintenance/creative-after-op-report-20261010/engine-mode-dispositions.json). No new generation was performed to produce that index.

| Family | Modes / selected result | Qualification boundary |
| --- | --- | --- |
| ACE-Step | **16 checked:** analyze_audio, audio_to_audio, complete, cover, create_sample, edit, extend, extract, format_sample, generate, generate_ranked, lego, repaint, simple, understand, vocal_to_bgm | **lyric2vocal and text2samples remain gated:** no qualified compatible mode-specific adapters; ordinary generate is not a substitute |
| AudioLab | **9 checked:** audio_to_audio, clap_score, generate, generate_ranked, inpaint, unconditional, vae_decode, vae_encode, vae_reconstruct | Exact installed settings; ranking/CLAP is not independent human listening |
| AnyGPT | chat checked with text-only BF16 on one 3090; plain/stream and active cancellation | Base/multimodal variants not qualified; do not advertise its chat integration as a sound-effects generator |
| MiniCPM | chat checked on selected text/image/narration-understanding paths | Speech decoder repaired and a 4.71-second output checked, but literal Rocko/Rocco spelling remains 1/9 WER; strict criterion failed |
| MiniMax Music3 | generate checked, with playback | Later cooperative stop fixes are source-qualified; no measured native stop-speed claim |
| MOSS-SFX | sound_effect checked | Selected model/settings only |
| MOSS-TTS | speech checked | Selected model/settings only |
| Qwen Omni 3B | chat checked: selected single-GPU text/image, two-GPU text, and 3090+CPU text | Those placements do not certify all multimodal combinations or concurrency |
| Qwen Omni 7B | Official Qwen2.5-Omni-7B GPTQ Int4: native text/image C886; source-UI text/load/stop C888 | Eager Torch, FP16 compute, Thinker-only, one 3090, no CPU offload; C889 exact provenance restriction; other quantizations/variants not qualified |
| Qwen3 Omni | chat and caption remain gated | Full selected backend/content/lower-memory path not qualified; CPU offload is part of capacity analysis, not a proved universal escape |
| Nemotron Nano Omni | chat remains gated | External C-RADIO/vision dependency closure, checkpoint/backend and Ampere quantization/capacity proof still needed |
| Moshi | chat/live two-way voice deferred | Explicit user scope deferral; native unsupported is not a pass |

#### Final Qwen7B dependency delivery

[C888 delivery](2026-10-10-CREATIVE-QWEN-GPTQ-DELIVERY.md) installed seven exact dependency wheels, approximately 5.3 MiB total: six local Python inference repacks and the selected upstream hf-transfer native wheel. There was no new native/CUDA compilation and no change to existing Torch 2.13.0, Transformers 5.15.1 or Accelerate 1.14.0. The dependency installation itself took 12.814 seconds and `pip check` passed. The normal model component install reused the already UI-downloaded official revision `6d33b6bb5114a84de7efd38310779242520e7d4e`; the approximately 12.7 GB pack transaction, including an interrupted early UI attempt and recovery, exceeded 12 minutes. Per-stage physical writes and verification passes were not measured. This is separate from GPU model loading and a full app build.

The original 42,039 MiB cold-host-memory estimate refused before loading. The correction removed only duplicated CPU staging for the proved direct-CUDA path, yielding 17,802 MiB with checkpoint pages, workspace and live host guards retained. [C889 provenance](2026-10-10-CREATIVE-QWEN-GPTQ-PROVENANCE.md) further requires the exact managed publication, all 21 path/hash/size bindings, unchanged default worker and no LoRA. Unknown variants retain the conservative path; do not apply the optimization to arbitrary loaders.

The visible source UI loaded, returned `READY`, then stopped with confirmed resource release. **A test-only startup composition seam was used** because the new catalog did not match the older immutable startup projection; actual dependencies/catalog were checked and ordinary services remained in use. `installed_image_qualified` and `immutable_startup_projection_exercised` are false. Cgroup-v2 hard enforcement was not exercised. No broad `weighted_runtime_qualified` flag was promoted from this one run.

### 4.6 Video Editor, assembly, review and Media Library

Rocko can construct and edit projects through typed commands: assets/layers/clips, timing, narration, captions, titles, music, transforms/transitions and render settings on the checked paths. Projects remain editable by the user. Live project-change events update open editor views; dirty drafts, stale revisions and undo conflicts are protected rather than overwritten.

Existing editor import/relink and draft checks were included in the evidence map: missing-media relinking, duplicate basenames, unknown-duration render refusal, atomic stale-revision refusal and bounded browser draft recovery. A browser draft is not canonical durable project state. A successful two-tab demonstration is not every possible simultaneous inspector edit; the exact live/source boundary is in [C781 control map](2026-10-08-CREATIVE-CONTROL-EVIDENCE-MAP.md).

Reviews bind to an exact project revision. Changing a project invalidates an old approval; final rendering must use the reviewed change token. C776 exercises persisted suggestions and an independent cross-model decision loop. C819's final caption repair and C827's last audio finishing have narrower review claims, called out with their products below.

Finished Media supports actual playback and checked processing operations such as audio extraction, normalization and frame extraction. C872–C874 confirm that the Finish panel retains pending/completed results through coordinator updates. Export/library/storage UI checks elsewhere are not retroactively counted as a fresh complete installed-app acceptance here.

### 4.7 Resource management, concurrency and cleanup

The active resource path observes fresh Windows and WSL CPU/RAM pressure plus per-GPU free memory, reserves atomically, preserves interactive/recovery headroom and rechecks before native effects. It can defer work that does not fit while allowing smaller ready work. Thread-pool limits, Linux affinity, background priority and coordinated cold-load phases address the observed desktop-pressure problem. Unknown or stale host observations fail closed; a retry must use a new valid observation, not reuse a convenient old sample.

Selected tests cover split diffusion/CLIP/VAE, independent simultaneous GPU jobs, real 3090 TTS, CPU FP32 image components and Omni split/offload. C778's controlled 12-second ACE Extract took **7.536 s on GPU versus 24.706 s warm CPU offload**: a real capacity/speed tradeoff, not a claim that offload is faster. C779 refuses unsupported ACE component maps instead of pretending to shard them.

Rendering's old 512 MiB RAM claim was insufficient: one run used about 2.2 GiB RSS. C820 introduced graph-sized reservation; the selected project reserved about 4.252 GiB and a later isolated run peaked about 2.78 GiB with one CPU. Admission estimates are **not hard OS memory limits**, and CPU affinity is **not a fractional CPU quota**. Whole dependency-pool peaks, every overlap and the original machine freeze's cause remain unqualified. The optional throughput autotuner was not enabled in the durable graph.

Ownership-based cleanup, retained-output acknowledgement, exact child fencing and conservative uncertain holds are deliberate. Most recent C888 cleanup recorded a stopped source/browser, no active broker work/listeners/load holds and idle 3090; the desktop 3060 was untouched. This is the last saved observation, not a fresh hardware scan performed for this report.

### 4.8 Learning and reusable skills

The app can capture an inactive proposal from reviewed work, retain provenance and discover/read proposals. Search does not activate skills or grant tools. Published skills and private proposals remain different lifecycle states.

C744 ran a matched control/treatment repair-planning comparison: both were accepted; treatment added modest procedural detail, **but no substantive quality improvement was established**. The candidate remains inactive. It was an operator-configured pair and is separate from the original 30-second nature-fact scenario. There is no claim of automatic useful learning, H5 qualification, publication or permanent behavior change from making a video. Do not rerun the same comparison until it happens to win.

## 5. Fixed scenario status

| Scenario | What the evidence supports | What it does not support |
| --- | --- | --- |
| P1 Ten-second welcome | C436/C439 saved welcome audio and playback; setup assistance recorded | Universal zero-setup first-user success |
| P2/P2b Story and visible task list | 48-second Last Beacon, task list, completed repair and final Media product; shorter one-prompt Firefly also works | Entire 48-second run unassisted from its first prompt |
| P3 Ambiguous “like that one” | C828 asked which reference and what to make; no speculative effect | Every ambiguous prompt |
| P4 Unrealistic Qwen3 4K deadline | C828 checked available modes, explained limits and offered a truthful route before loading | Measured performance of a ten-minute 4K render |
| P5 Missing relevant pack | Live AnyGPT absence/alternative response; C843 says size unknown instead of inventing it; C838 exact MOSS-SFX absent-pack preflight refuses before effects | One complete live natural-language missing-SFX setup/download-size flow |
| P6 Reference voice/song | C826 source-level missing-consent refusal and exact accepted reference bytes | Live licensed reference production, copyright verification, every voice/song case |
| P7 Shorten/revise only affected work | Selected native edits, undo, saved-project continuation, unchanged-input preservation | Arbitrary revision requests with no assistance |
| P8 Cancel music, preserve rest | C874 exact active ACE job cancelled, no output, pre-existing projects/products unchanged; source sibling-preservation checks | A model-driven music-only cancellation while another creative job actively continues |
| P9 Hosted generation | Full auto excludes paid effects; isolated configured-provider guard refuses without billing; live absent/missing-key handling | Funded end-to-end paid-provider cost/cancel UX; no paid generation was attempted |
| P10 Thirty-second nature fact / learning | Why Fireflies Glow in C620/C624 exists, with restart/manual-read assistance; separate C744 skill comparison tied | Clean original held-out autonomous learning win |

Source fixtures, operator UI controls and model-owned actions are intentionally separate evidence levels. The [scenario report](2026-10-09-CREATIVE-SCENARIOS-AND-RESOURCE-STATUS.md), [boundary checks](2026-10-09-CREATIVE-REMAINING-SCENARIO-BOUNDARIES.md), [fresh scenario checkpoint](2026-10-09-CREATIVE-FINAL-SCENARIO-CHECKPOINT.md) and [final active cancellation](2026-10-09-CREATIVE-FINAL-MIX-AND-CONTROL.md) provide the exact limits.

## 6. Finished products and where to find them

The saved source-app state is **`/var/tmp/ar-creative-narration-20261003` in WSL `linbox-Agent_Rocko`**. Named projects are under `projects/vme/named/`; Media bytes use `artifacts/blobs/sha256/<first-two-hash-characters>/<full-hash>` within that state. A `sha256:` Media ID identifies the actual stored bytes, not merely a filename. Some evidence packets also retain a Windows copy.

### The Last Beacon — principal long-story acceptance example

- Project: `projects/vme/named/Retro Space - The Last Beacon/project.json`, final measured revision 6.
- Video: **`sha256:fc2e8486a25bea130901c8c5916eb99752482fb675cb1fe6a41c43f08011e757`**.
- 48 seconds, 1280×720, 30 fps, H.264/yuv420p, AAC 48 kHz stereo, MP4 faststart; full decode and ended browser playback passed.
- Final mix: **−16.2 LUFS / −1.4 dBTP**; no black-frame failure in the recorded check.
- Ten non-overlapping captions: at most two lines and 42 characters/line; maximum 18.831 characters/s; boundaries within 200 ms under the recorded comparison and declared “2079” normalization.
- Final mixed WAV: `sha256:55aeb19bb6195fa8ff63e0d2c7f2e5091c4ec5e029403a7ad3ee743c72b40b28`.
- Final transcript: `sha256:378214cfbcc683b8d84ed4a585ba421430c548b8b39daee6d1c845aee79a2f56`; 93/93 normalized expected words, 0% WER.
- Full-resolution frame review: one 1280×720 frame shows legible, separated title/subtitle text. Human listening and every-frame aesthetic review were not performed.
- Assistance: original story needed continuation; later operator identified caption/frame-rate defects and requested repair. The repair completed with no follow-up after admission, but it was not an independent review of the entire final product.
- References: [quality repair C819](2026-10-09-CREATIVE-LAST-BEACON-QUALITY-REPAIR.md), [finished-mix/control C874](2026-10-09-CREATIVE-FINAL-MIX-AND-CONTROL.md).

### Orbit Radio — beat-aligned music video

- Project: `projects/vme/named/Retro Space - Orbit Radio/project.json`, revision 3.
- Video: **`sha256:a0fc1de8dc3805625a0b435e4a1d745d4400a1ef6b81da11d3413a1a702fb32f`**.
- Windows evidence copy: [final-video.mp4](artifacts/maintenance/creative-beat-music-video-20261009/final-video.mp4).
- Planned picture duration 20 seconds; mux/audio duration 20.105 seconds is documented, not described as exactly 20.000 seconds.
- 720p/30 fps H.264/yuv420p/AAC; two saved pictures and music, six sections, title/end card, five cuts matching the analyzed beat map within one frame.
- **−16.5 LUFS / −1.0 dBTP**, passed the run's −16±2 LUFS target, full decode and actual ended playback; no checked black interval ≥0.25 s.
- Three independent Grok revision approvals occurred. Final audio finishing followed review, so do not claim the reviewer heard/approved that final mix.
- Assistance: six messages; operator intervention and changed reviewer timing were disclosed. An intermediate −17.5 LUFS mix already met that run's tolerance, yet the model continued polishing until steered to finish.
- Reference: [C827 completion](2026-10-09-CREATIVE-ORBIT-RADIO-COMPLETION.md).

### Night Signals / Night Signals Short — repair and reviewer-loop examples

- Short project: `projects/vme/named/Night Signals Short/project.json`, revision 2.
- Short video: **`sha256:c9008dbceff8b122533ce929853e93f14815c4a15f21fed809545f41d037e44d`**, 3,643,933 bytes.
- Windows copy: [Night Signals Short.mp4](<artifacts/maintenance/creative-final-coverage-20261007/Night Signals Short.mp4>).
- Eight-second 720p H.264 product; independent measurement **−16.64 LUFS / −1.46 dBTP**, ended playback.
- C753 single request required no approval clicks/follow-up prompts. An inspector overstatement was rejected and repaired, then a native project normalization change was re-reviewed and rendered. Worker/reviewer differed; lead/editor and reviewer shared a model, so independence is narrower than C776.
- Separate C744 audio-only finished output: `sha256:ae95f4129cf5d450a4c14d81433bd60f97afc81bea215ab95b866b26f14cf42a`; independent **−16.15 LUFS / −1.97 dBTP**, exact compressed video preserved, 12.1 s mux versus 12 s picture duration. It did not edit the native project.
- References: [coverage/handoff C755](2026-10-07-CREATIVE-COVERAGE-AND-HANDOFF.md), [C744 comparison/finish](2026-10-07-CREATIVE-SKILL-PAIR-AND-AUTONOMOUS-FINISH.md).

### Earlier products retained as history

Welcome audio/video, the early lighthouse, Quiet Postcard, Firefly postcard, the 30-second Why Fireflies Glow baseline, weighted Comfy images/Wan videos, standalone music/SFX and later engine outputs are retained in their receipt packets and Media state. C650's ten-second Firefly is a useful single-prompt generation/delivery example; C669 verified its 18-word mixed audio, while its older caption endpoint comparison was not a universal 200 ms pass. Read [C650](2026-10-06-CREATIVE-FIREFLY-ONE-PROMPT-POSTCARD.md).

Do not delete weaker earlier products or unsuccessful attempts to make the record look cleaner. They explain why later fixes exist. The receipt index is the complete path map; copying every media asset into this closeout would add bulk without improving provenance.

## 7. Quality, speed and audit conclusions

### What is established

The work improved actual product paths, not just interfaces: valid media, exact project revisions, normal UI controls, saved output identities, real playback, measured loudness, transcript correctness, caption timing, ownership and release. The clean final files are supported by retained failed reproductions, focused regression tests and live receipts where stated.

No global pass total is claimed. Test suites overlap, some checks used fixtures, some files changed between intermediate runs and many receipts are evidence-only. Summing every receipt's numbers would exaggerate distinct coverage. Use each receipt's final-byte test logs and its disclosed limits. This closeout checked the recorded current file fingerprints and links; it did not rerun unchanged product tests or rehash every old media/database export.

### Why this took so long, and what still costs time

Early time went into avoidable product walls: harmless reads needing approval, approvals expiring the turn, repeated schema/example lookup, dropped job IDs, native output import, ownership recovery, project revision/approval coupling and insufficient placement estimates. Later work exposed real native dependency, tokenizer/decoder, cancellation, resource and quality issues. Operator setup mistakes and partial attempts are preserved rather than blamed on model capability.

Remaining measured cost is substantial. Selected examples:

| Run | Saved observations | Interpretation |
| --- | --- | --- |
| C744 saved-video finish | 288.95 s request-to-callback; 18 lead foreground/callback calls plus worker/reviewer | Useful one-request completion; still minutes for a small finish |
| C753 native short correction | 45 owner and 6 inspector/reviewer calls; about 1,055.64 s | Correct product, high orchestration overhead |
| C819 Last Beacon repair | 23 Sol calls, 37 tools, 290.690 s summed provider latency; about 7m37s UI elapsed | No follow-up after admission; large repeated context remains |
| C827 Orbit Radio | 107 observations, 169 tools, 73 lookups; 1,429.06 s summed provider latency | Not all lookups were waste, but over-polishing and assistance remain material |
| C843 existing-Orbit answer | 8 calls, 12 tools, no new media/edit | Reuse can avoid another expensive production |

Reported multi-million prompt-token totals largely include re-sent context. They are neither unique context size nor a verified invoice. Provider latency sums are not wall time under concurrency. Cold Python imports, model transfer and full content verification are different costs; optimizing one does not prove another became faster.

The latest joined audit withdraws CL-111's explanation that AnyGPT weights were loaded over Windows drvfs/9P: the recorded state is under Linux `/var/tmp`. Slow AnyGPT loading and the long pack transaction remain observations, not a proven shared disk bottleneck, measured three-pass conversion or Windows-CPU attribution. If a later planned copy/load is slow, record stage bytes/time and actual backing location then; do not run an extra benchmark just to support an old hypothesis. Eager GPTQ steady throughput and time-to-first-token remain unmeasured.

The next efficiency work should target observed repeated discovery and stopping once acceptance is met. Do not solve it by arbitrary time/context inflation, dropping source evidence, fake “healthy” resource readings or another unmeasured general cache.

## 8. Everything still open or explicitly bounded

These are the current return tasks/qualification gates. “Open” does not mean the existing tested path must be thrown away. “Bounded qualification” means expand only when that capability is actually selected; it is not an endless mandate to try every model/node/codec.

| ID | Type / priority | Remaining item | Smallest sensible next step and completion evidence |
| --- | --- | --- | --- |
| CA01 | Source defect · first recovery fix | **SA-C887-NATIVE-RECOVERY-GROUP-01:** governed POSIX launch starts a session but broker binding omits `process_group_id`; crash recovery can conservatively refuse cleanup after a stopped guard | Trace the exact saved binding/recovery contract; preserve uncertain-child holds; reproduce, fix and target recovery tests. Do not guess child death or release unknown resources. Normal confirmed Stop already works. |
| CA02 | Retained uncertain state | Original Whisper word-timing request `784d09da...` remains unknown; its 9,216,078-byte input and semantic fence remain | Add/use an explicit supported uncertainty-resolution path if cleanup is desired. Prove no duplicate submission or evidence erasure. A new successful text-only request does not resolve history. |
| CA03 | Optional implementation gate | ACE `lyric2vocal` | Identify a compatible mode-specific adapter/checkpoint and its contract before any acquisition; one bounded useful result through the normal path. Do not map silently to generate. |
| CA04 | Optional implementation gate | ACE `text2samples` | Same adapter/content/dependency-first process; independently qualify the actual mode. |
| CA05 | Optional backend/capacity gate | Qwen3 Omni `chat` | Verify compatible full-model backend/checkpoint and realistic GPU+host/offload budget, then choose whether acquisition is feasible. No margin reduction or “36 GB VRAM means impossible” shortcut. |
| CA06 | Optional backend/capacity gate | Qwen3 Omni `caption` | Qualify caption input/output after the backend is viable; a chat pass cannot close caption. |
| CA07 | Optional dependency/capacity gate | Nemotron Nano Omni `chat` | Resolve external C-RADIO/vision dependency closure and chosen BF16/FP8/NVFP4 support on Ampere; assess full-model capacity before download/load. |
| CA08 | Quality qualification | MiniCPM speech proper-name result | Preserve the frozen 1/9 literal WER failure. A new predefined intelligibility/pronunciation/listening check may explain it; do not change the old criterion after seeing output. |
| CA09 | User deferred | Moshi live two-way voice | No work unless the user reopens it. Requires its own supported native implementation and latency/audio-device qualification. |
| CA10 | Delivery gate | Immutable installed/native application and coordinated updates | Deliver compatible source, helpers, component/catalog/projection and native artifacts together under explicit build/delivery authorization; then installed startup, update/rollback, cleanup and representative playback. C888's source startup seam is not this pass. |
| CA11 | Platform qualification | Fresh machine / moved state / other operating systems | Test actual deployment targets and credential/model discovery without developer-only assumptions. Preserve relative state and model identities. Not a reason to repeat every generation on the current source setup. |
| CA12 | Perceptual quality | Independent listening, prosody, music balance/taste and full visual intent | Review exact final artifacts with declared questions and output; measured LUFS/ASR do not prove pleasant speech or audible music. Earlier visual-style gap is user-accepted, not a hidden mandatory rerun. |
| CA13 | Performance and autonomy | Excessive discovery/context, repeated lookups, over-polishing and assisted longer completions | Use a bounded existing task with frozen acceptance, count calls/time and stop once met. Improve a demonstrated bottleneck; no global speculative caching or limit inflation. |
| CA14 | Resource qualification | Whole child/dependency peak memory, heavy overlap, observer intermittency, original freeze | Measure a bounded real overlap with fresh host/GPU observations and explicit cleanup. Hard RAM/CPU ceilings and universal anti-freeze guarantee are not present. Do not start stress simply to fill a table. |
| CA15 | Native timing qualification | MiniMax cooperative cancellation / active-stop improvement | One targeted busy native cancellation/stop after relevant deployment, recording cancel-to-release and survivors. C876/C879 source tests do not prove a 30-second saving. |
| CA16 | Scenario qualification | Complete absent-SFX setup guidance and size disclosure (P5) | One new-user-style prompt with the actual relevant pack absent; truthful size/unknown distinction, alternatives and normal UI acquisition if chosen. Existing source refusal and AnyGPT response are retained. |
| CA17 | Scenario qualification | Live authorized reference voice/song handling (P6) | Select authorized material and a supported path; verify actual consent, reference binding, output and cleanup. Source consent tests are already done. |
| CA18 | Scenario qualification | Model-driven selective music cancellation with active sibling work (P8) | One bounded concurrent scenario; model cancels the exact music job while sibling/output identities remain intact. C874's operator UI cancellation must not be relabelled autonomous. |
| CA19 | Separate paid scope | Funded hosted provider/cost/cancel UX (P9) | Only after explicit provider/budget choice. Retain no-billing refusal and unknown-cost honesty; cancellation may not prevent billing. Local templates do not remove this gate. |
| CA20 | Learning qualification | Useful skill reuse/publication; clean original P10 comparison | Current tied experiment is complete. Reopen only with a new justified skill/hypothesis and neutral held-out task, frozen scoring, provenance and independent approval; no repeat-until-win. |
| CA21 | Bounded compatibility | Additional templates, extensions, formats, variants, precisions and placements | Qualify only newly selected combinations using live schema/content and exact dependencies. One working extension, two exported templates or one quantization is not all-upstream coverage. |
| CA22 | Retained cleanup decision | C746/C884 optional temporary directories after automatic deletion rejection | Preserve the recorded refusal and exact paths. Do not retry deletion through another shell/tool. Later cleanup needs a permitted, scoped path; it does not block documented products. |
| CA23 | Coverage limit | Every-frame caption aesthetics, lip sync, final-mix independent review and every UI interleaving | Run only the checks needed for a selected final-product claim. Current frame/ASR/revision evidence is retained. No talking-face lip-sync qualification was claimed. |

The authoritative source for CA01 is [native guard recovery audit](shadow_auditor/2026-10-10_peer_native_guard_recovery_030953/NATIVE_GUARD_RECOVERY_AUDIT.md). It is a pre-existing crash-recovery limitation identified during the final slice, not a failure of C888's normal Stop. C887's durable pre-spawn hold, post-kill wait and cold-phase guard must remain intact.

Five optional mode gates are CA03–CA07. CA08 and CA09 account for the other two non-passing census rows. The remaining rows describe delivery, quality, reliability and scope boundaries outside that numeric denominator. **Do not turn “32/39” into a whole-app completion percentage.**

## 9. Source and reference map

Paths below are the entry points for a future developer, not scripts to rerun. The [491-path index](artifacts/maintenance/creative-after-op-report-20261010/source-file-index.json) provides the exhaustive set recorded during this operation, including tests/configuration/tooling and latest receipt hashes.

| Area | Main entry points |
| --- | --- |
| Creative recipes and durable production | `src/agent_rocko/creator_production.py`, `vme_production.py`, `production_stage_delivery.py`, `production_stage_notice.py` |
| Workflow planning/review/continuation | `src/agent_rocko/orchestration_workflow.py`, `orchestration_workflow_plan.py`, `orchestration_workflow_runtime.py`, `orchestration_review.py`, `orchestrator_application_services.py`, `mediated_orchestrator_tools.py` |
| Comfy graph/template/input | `src/agent_rocko/comfy_symbolic_compiler.py`, `comfy_template_export.py`, `comfy_workflow_parameters.py`, `comfy_input_media.py`, `comfy_model_bindings.py` |
| Comfy execution/ownership/recovery | `src/agent_rocko/comfy_workflow_runtime.py`, `comfy_workflow_recovery.py`, `comfy_private_supervisor.py`, `comfy_output_ownership.py`, `comfy_completion_delivery.py`, `comfy_placement.py` |
| Comfy extensions | `src/agent_rocko/comfy_extensions.py`, `comfy_extension_acquisition.py`, `comfy_extension_dependencies.py`, `comfy_extension_publication.py`, `comfy_extension_verification.py` |
| Omni native work and catalog | `src/agent_rocko/omni_private_worker.py`, `omni_engine_catalog.py`, `omni_model_assets.py`, `omni_cold_memory.py`, `omni_runtime_supervisor.py`, `omni_result_spool.py`, `omni_generic_generation.py`, `omni_placement.py` |
| Speech/music | `src/agent_rocko/vme_speech_runtime.py`, `vme_speech_plan.py`, `vme_audio_generation.py`, `speech_effect_wait.py`, `speech_postprocessing.py`, `tts_resource_admission.py`, `audio_composition.py` |
| Finishing and inspection | `src/agent_rocko/finished_media_runtime.py`, `finished_media_loudness.py`, `finished_media_application_services.py`, `media_inspection.py`, `media_type_compatibility.py` |
| Resource authority | `src/agent_rocko/global_resource_broker.py`, `resource_governed_native_process.py`, `resource_governed_execution.py`, `system_resource_observer.py`, `host_resource_pressure.py`, `creative_resource_monitor.py`, `product_resource_policy.py` |
| Skills | `src/agent_rocko/production_learning.py`, `workflow_skill_candidates.py`, `agent_skill_packages.py`, `skill_candidate_inventory.py`, `skill_catalog.py`, `skill_search.py` |
| User-facing controls | `src/agent_rocko/ui/creative-workspaces.js`, `creator-production-panel.js`, `comfy-client.js`, `comfy-extensions-panel.js`, `omni-client.js`, `media-operation-inputs.js`, `media-library-controls.js`, `vme-speech-panel.js` |
| API examples/contracts/config | `src/agent_rocko/api_contracts.py`, `config/product/`; exact changed and generated paths in the file index |
| Audit and historical evidence | `shadow_auditor/`, `shadow_auditor/mail_archive/`, `artifacts/maintenance/creative-*/`; use the receipt index rather than directory timestamps as authority |

In the table, basenames following a full directory path share that directory. Donor code is a comparison source, not an excuse to bypass AR's resource, identity, approval or retention rules.

### Test/evidence lookup discipline

Start with the receipt for the changed path and its final test log. Then inspect the relevant caller boundary. Use the smallest meaningful regression covering the defect; include sibling shared paths when they really share behavior. Do not rerun broad suites solely because a handoff exists. For UI changes, exercise the changed control through the served UI and take a screenshot when visual inspection adds information.

Old helper scripts, edit scripts, launchers and saved sessions are **evidence, not reusable launch instructions**. Some encode old policies, IDs, routes, temporary grants or before-fix assumptions. Follow current supported APIs and resolve exact current policy hashes before a fresh model operation. Do not execute a historical script just because its path exists.

## 10. Stop state, preservation and return sequence

At the last recorded C888 live shutdown, the source app and browser stopped cleanly, no owned listeners/process/load holds or active broker work remained, and the 3090 was idle. C889 performed source tests and metadata checks only. C890 did not start anything. The older unknown ASR input and explicitly retained temporary directories are intentional exceptions to deletion, not active compute claims.

Keep the saved state, original Media blobs, projects, review/revision history, grant/revocation records, unknown-operation fences and sealed evidence. Model files and installed wheels are content/dependencies, not disposable render trash. A count of Media manifests may include model-pack or processing records; it is not a count of generated videos.

When returning:

1. Read this report, choose the relevant CA item and its acceptance condition, then read the linked latest receipt and source. Do not reopen all 458 receipts as active tasks.
2. Read any new `shadow_auditor/for_main_coder*.md` mail and its linked full report. After reading, archive the exact incoming bytes under `shadow_auditor/mail_archive/` with a read/hash record. Outgoing file mail uses `for_shadow_auditor_[datetime].md` and should name current files, evidence and questions.
3. Inspect the current environment and supported startup path. C888's immutable projection seam must not silently become a normal installed launcher. Keep model/catalog/worker identity checks and actual content verification.
4. If fixing recovery, take CA01 before a new crash test; handle CA02 only through explicit uncertainty resolution. Do not release conservative holds based on a guessed dead PID.
5. For useful creative work, reuse Last Beacon, Orbit Radio or the existing configured studio as appropriate. Avoid regenerating good assets. A new live test should have fixed duration, mode, resources, acceptance and stop criteria before spending model time.
6. If improving autonomy, target CA13 and one related scenario rather than all optional engines. Keep the operation on a visible UI, use Sol 6.1/Grok, and leave heavy GPU LLMs out of creative capacity unless testing that exact interaction.
7. Optional backend work should start offline with dependency/content/capacity proof. Ask for a delivery decision only when that concrete step is ready; do not initiate a huge model acquisition simply to turn every table row green.
8. Installed delivery, fresh-machine qualification, paid providers and deferred two-way voice are distinct decisions. Stop at their actual boundary, not at an invented requirement to re-audit unchanged work.

Recommended first return slice: **fix CA01, decide whether CA02 needs a product resolution path, then improve a measured autonomy/efficiency bottleneck on one existing project.** Large optional engines can remain explicit gates while users make products on qualified paths.

## 11. This report's validation and corrections

Documentation inventory found **458 contiguous receipts**, **491 recorded code/test/configuration/tooling files all present and matching their latest receipt hashes**, and **903 unique report/evidence references all present**. It also checked all 26 checklist rows and the 39-pair census. These are inventory/integrity results, not a new application regression suite.

Corrections made prospectively in this closeout:

- C888's census rows/counts correctly said 32 selected checks and five remaining gates, but its trailing prose retained 31/six. The new derived census corrects that text; sealed C888 evidence is unchanged.
- Qwen3/Nemotron remain unqualified backend/dependency/capacity paths. Their budget checks include CPU offload; aggregate GPU VRAM alone is not proof that a compatible lower-memory path cannot exist.
- The ledger's top resume pointer still named C462. C890 replaces that pointer with this intentional handoff and its open register, preserving the old ledger snapshot in the closeout packet.
- The running progress document's old “continuing operation” introduction is marked historical. The user is now deliberately changing focus.
- The original CR summary table predates several completed later checks. Section 3 reconciles it without rewriting historical evidence.

During closeout, shadow mail `for_main_coder_20261010_042255.md` and its [complete joined audit](shadow_auditor/2026-10-10_C888_completed_C889_wip/DELIVERY_PROVENANCE_AUDIT.md) were read, together with the linked peer correction. They confirm C889's provenance fix and the focused residency-schema closure. Their new **SA-C888-CENSUS-LIMITS-01** is addressed by this derived census; **SA-C887-NATIVE-RECOVERY-GROUP-01** stays open as CA01. The incoming letter was archived with exact hashes; no additional product tests were requested or needed. Parent helper exit observations were not promoted into an independently observed app-parent exit status.

No builds, installations, activations, downloads, model calls, WSL starts, browser runs or application tests were performed to write this report. Existing artifact measurements are attributed to their receipts; no human listening or current hardware state was invented. The closeout packet contains the indexes, original/final tracking documents, documentation validation, C890 receipt and manifest.

**Ready to leave this area:** yes, with a usable tested creative foundation and a specific return list. **Everything universally qualified:** no. The difference is recorded rather than hidden behind a rating.
