# Dead Air: native creative harness after-operation report

Recorded 2026-10-23 UTC. Main Agent Rocko project only. Evidence packet: `artifacts/maintenance/dead-air-native-creative-20261022`. Original scope: `docs/reports/creative/2026-10-22-DEAD-AIR-NATIVE-HARNESS-PLAN.md`.

## Outcome

The bounded production operation delivered an editable, playable 30-second vertical horror/music draft, **Dead Air**, with three generated motion subjects, original procedural music, three procedural sound effects, titles and a loop ending. The exact final film passes the measured format, loudness, peak, duration and layout checks. Real two-GPU component placement and a small CPU-only VAE execution were separately demonstrated. Relevant product faults were repaired, checked and adopted by the main installed app without rebuilding its Linux image or release packages.

This is **not** a cold one-prompt autonomy pass, qualification of every creative engine, an artistic/listening endorsement, a current-upstream ComfyUI qualification, or a universal 10/10 harness claim. Operator assistance and the remaining unqualified scenarios are explicit below. The accepted result is a technically sound draft, with visible repetition and generation limitations.

## Final product and identities

| Item | Saved identity |
|---|---|
| Editable project | `Dead Air`, revision **7**, seven tracks, 20 clips |
| Final render operation | `dead-air-final-native-picture-20261022` |
| Final video SHA-256 | `000d765e930bd126decfcc9fcca3b2aead423a1e99bb86ed09ea17345534caf0` |
| Render receipt SHA-256 | `7ab2e43d54393bb3a87d00d7c79ae9137a548a012518259f920fb4299695eeef` |
| Saved project SHA-256 | `066bed4587e9515ac56aa39f347fd730241ee2c6e290c95fcb44b286a81673d6` |
| Video size | 3,473,435 bytes, about 3.31 MiB |

Independent probe/decode and project verification: `443-native-picture-final.json`, `443-native-picture-final-contact.png`, `484-final-acceptance-integrity.json`, `484-final-project-revision7.json`.

- 30.000 seconds, 900 frames, 720 x 1280, 30 fps.
- H.264 High/yuv420p; AAC, 48 kHz, stereo. MP4 faststart verified: `moov` precedes `mdat`.
- Integrated loudness **-13.94 LUFS**, true peak **-1.96 dBTP**, within the plan's -14 +/-1 LUFS and <=-1 dBTP targets.
- Exact encoded first/last-frame downsample mean absolute difference **0.18663**, improved from 6.975 using a first-radio-frame closing hold with matched grade. This measures endpoint similarity, not seamless motion throughout the film.
- One title and three non-overlapping caption/title intervals. These are designed text cues, not transcribed speech subtitles; there is no narration.
- Separate editable visual, music, SFX and text tracks; final four audio clip source/gain/timing records match the prior audio-approved revision.
- The actual native Media player reached `ended=true`, `currentTime=30`, `duration=30`, 720 x 1280 and `error=null` in `449-playback-final-observation.json`. After source adoption, native `525` advanced exactly one frame to 0.033333 s, `526` returned to zero, and `528` again reached ended/30 s/error null on the exact final artifact. `529-final-verification.json` asserts those observations and the 38 source-manifest hashes.

The contact sheet and selected source frames were inspected by the Codex operator and shadow auditor. AR did not have a verified vision or audio-perception route in this operation. Numeric audio measurements are not a listening review.

### Source assets

| Asset | SHA-256 |
|---|---|
| Native radio video, node 15 | `5d622a7c3c910a18a9d662f70498d33ab3a4b665a9b482517ee265616b5faa3b` |
| Native telephone video, node 16 | `e82275caf85cc0ad957ead476b05bd287ef884c4b083f3a407b4c8940040b617` |
| Retained low-resolution corridor video | `919c666d47bceea9c40d4d5aa24e62d3c984e5b5701eeca69806015d2edcd044` |
| Original procedural music, 30 s | `752cb626f1b8f699210ecf08965a6654c420b2c363c0b3357dbe5dfa45494c61` |
| Impact SFX, 2 s | `85a381684a177052aa2af6b38d48e98076b0618f96aaeafb6f606fa2d9d7d5e3` |
| Riser SFX, 5 s | `478f76780808b6381447f693ee88434db4997ba5d0d29e7880d9b46077b5fb15` |
| Drone SFX, 8 s | `11314414dcd074d7615dde395608c62dc842b754458b73dd60fdcd9c5532664c` |
| First-radio-frame closing hold JPEG | `761f708f81570b9cdf4fcd444ac29ea55e2d4bde2d27a20eb03a9c8268bb6f68` |

Radio and telephone are 704 x 1280, 49 frames at 16 fps, 3.0625 seconds each. The corridor is 288 x 512, 49 frames at 16 fps, upscaled in the delivery. The two-output result array was reversed relative to subject order; exact node/filename mapping was checked before assembly (`420`, `421`, `430`). Superseded sources remain retained rather than silently overwritten.

### Remaining creative limitations

The short source clips repeat over the 30-second timeline, with visible motion seams/hand resets. The generated telephone hand has blur/anatomy uncertainty. The corridor is low-resolution footage enlarged for delivery. The red-phone caption is the weakest text contrast. The tone is deliberately dark; sampled frames do not establish every possible black-frame criterion. There was no audience test, virality guarantee, full listening review or independent model visual review. No further generation was justified merely to chase cosmetic perfection.

## Placement, resources and performance

### Two GPUs in one workflow: demonstrated

`138-bound-placement-and-cleanup.json` binds exact prompt `f933a162-502c-406f-b22b-1eac94e3b671`, the output, private history and device samples over 19:49:05-19:52:43 UTC. The 3090 performed diffusion, then the 3060 decoded the staged VAE. Output `afbd9abe0f50e9906081afd6a436979eb0ee9e346d3a20cb3571a22990dac5a1` decoded and played in the native UI.

This was **component placement**, not tensor/layer sharding and not a pooled 36 GiB allocation. The proof used a 288 x 512, 17-frame draft. It does not qualify full-resolution auxiliary-GPU VAE decoding. Submitted and private-history serializations differ; graph-hash equality was not claimed for this early proof.

### Successful production configuration

Operation `dead-air-native-radio-phone-20261022-r2`, worker `dead-air-primary-tiled-20261022`, used the 3090 only, four CPU threads, a 20 GiB RAM reservation and a 21 GiB GPU reservation. Wan 2.2 TI2V 5B, UMT5 FP8, shift 8, uni_pc/simple, 20 steps and cfg 5 produced the two final native subjects in **251.92 seconds**. Stock tiled VAE settings were tile 512/overlap 64, temporal 64/overlap 8. Supported pinned-memory disabling was present in the actual process command.

The finite observer `407` began partway through execution and recorded **19.66 GiB** peak process RSS over 269 seconds, below the 20 GiB reservation. This is not a whole-load peak or a hard OS memory limit. Logs show real CPU weight offload/unload during the successful GPU run; that is distinct from CPU inference. Exact commands, masks, live model bindings, graph, seeds and logs remain in the packet; no qualified engine library was patched.

A 24 GiB worker plan was refused with only about 21.4-21.8 GiB usable Windows budget. That refusal was preserved. The fitting 20 GiB plan was an explicit revised request, not weakened host headroom. An attempted scoped idle cache reclaim was unavailable without a workload cgroup; no global cache drop or unrelated user-app shutdown was used.

### CPU-only component execution: demonstrated at small scale

`486-reuse-cpu-receipt.json` binds the fresh CPU worker, actual `--cpu`, no GPU UUIDs, four-thread affinity and CPU float32 VAE log. A valid 128 x 128, five-frame empty latent decoded in **8.01 seconds**. Output `ad91fb90a292978ee7f127c7dec5529c0087b64ff879c78cb5c207e1df9cb4b3` fully decoded. Observed RSS peak was **4,245,098,496 bytes**, below its 6 GiB claim. The worker was subsequently stopped through the native approval path.

This is a tiny CPU VAE execution check, not CPU diffusion, full CPU video production, useful scene generation, or proof that a larger model becomes practical. The earlier 49-frame CPU run spent over 25 minutes constrained by a hard-coded one-core reservation; that defect was fixed rather than repeating the same heavy test.

## Faults found and repaired

The exact 38-path source manifest separates **17 runtime files** from published contracts/configuration, tests and one source-side reference ledger. Installed runtime/configuration proof is `515-installed-final-source.json`.

1. **Tool discovery hid read-only action distinctions.** Discovery v85 now supplies bounded role-visible `allowed_actions` and `read_projections`. Routing policy 2.110.0 enrolls new sessions. All 84 historical catalogs were preserved; v85 tool definitions match v84. No action authority was broadened.
2. **Comfy CPU sizing did not match its resource claim.** Explicit `cpu_threads` now drives the same broker claim, affinity and thread environment; impossible host requests are refused before launch. The unset legacy default remains supported.
3. **Small remote/procedural work was mistaken for a competing heavy load.** One adaptive competition predicate now applies consistently in precheck, locked admission and effect headroom. Real RAM/CPU pressure, GPU work, large cold loads and uncertain cleanup remain fenced.
4. **Listener/cleanup boundaries could degrade a still-observable worker or hold resources.** Finite renewal margins, typed lost-listener diagnostics, monitoring and exact-process output recovery were tightened. Reconciliation renews before publishing recovered state and quarantines known lost ownership without adopting a newer incarnation. Stable two-pass process/session absence checks retain fail-closed unreadable or multithreaded states.
5. **Useful pure reads still asked for approval.** Prospective Full-auto policies 54/55 cover existing pure creative reads, Comfy history and placement. Earlier policy versions and finite grants remain unchanged. Placement is a planning read, not a cheap status-poll loop. Standalone runtime stops/unloads still ask; that restriction was retained.
6. **Render admission errors looked like encoding failures.** A typed, pre-launch `NativeProcessAdmissionRejected` preserves a safe allowlisted broker reason. VME reports `resource_admission_rejected`. One separately admitted CPU fallback is permitted only for the supported GPU-capacity reasons when the saved plan permits it. Cancellation, deadline, RAM/loading pressure and uncertain cleanup do not trigger that fallback. Refused output/recovery probes retain output and indeterminate state with recover-not-duplicate guidance.
7. **Examples and diagnostics misled recovery.** Published launch guidance uses supported raw IDs, device ordering and enum values; the Wan smoke example explicitly labels its quality scope and uses shift 8/uni_pc. CLI errors retain only content-free shape/length/hash fingerprints. The native UI shows an actual zero tool count instead of a blank count.
8. **Model capabilities advertised user-only skill disposal.** The agent capability projection now omits archive/delete candidate actions from `actions` and labels them in `user_only_actions`. The actual user UI retains them; the existing prohibition on model disposal remains enforced. No tool catalog or approval boundary was loosened.

### Qualification actually run

| Saved run | Checks | Scope |
|---|---:|---|
| `256-final-targeted-cpu-admission.xml` | 137 | First combined runtime/diagnostic/read-policy changes |
| `280-final-collection-cpu-admission.xml` | 26 | Worker collection/recovery |
| `289-final-reviewed-boundaries-cpu-admission.xml` | 47 | Reviewed worker/process boundaries |
| `297-final-reconcile-boundary-cpu-admission.xml` | 3 | Later reconcile-specific edge |
| `358-comfy-planning-reads-cpu-admission.xml` | 24 | Prospective history/placement policy |
| `370-contracts-cpu-admission.xml` | 17 | Regenerated API contracts |
| `426-final-render-diagnostics-cpu-admission.xml` | 48 | Final admission/encoder/VME diagnostics together |
| `510-candidate-labeling-cpu-admission.xml` | 49 | Final capability/management/skill inventory together |

These scopes overlap and must not be added into a unique-test total. They ran at the indicated code checkpoints; no full repository-suite or all-tests-on-final-code claim is made. Contract regeneration was byte-identical on repeat. Several initial test/helper setups failed because of invalid fixtures or guessed APIs; they were corrected before counting the recorded passes, and the failed runs remain in evidence.

The final normal-user launch adopted source revision `18b3d99134cb36c1fb577d096d3a7765f9e2b072d41fb95101ae5ff1266c4d61`. All 17 runtime hashes match; policy 55 and the active normalized API examples/contracts match source. Tests and the non-runtime `recursive-phase-dispositions.json` reference ledger were not installed as runtime payload. No Linux image, guardian EXE, release or tester was rebuilt. No commit or publication occurred.

## Recovery, cancellation, editing and reuse

- The real native VAE crash did not kill the main app. Saved outputs/project/audio survived. A separately identified stopped worker and one supported alternative configuration recovered production. No process identity, lease state or database was manually forced.
- In the bounded post-product control request, render `dead-air-control-cancel-20261022` was cancelled **before start**, with no artifacts. Sibling `dead-air-control-sibling-20261022` completed with the exact accepted video hash and receipt `53a018c48298ff45c4e58c3e4f7ab6dae983dbafe41dbb8a7173b2abfda7d8c7`. The primary remained unchanged. This proves queued-render cancellation and sibling completion, not active music-generation cancellation.
- The native UI created a separate small control project, `Dead Air UI control 20261023`, then previewed/applied its output setting. After restarting, AR correctly read revision **2** and **24 fps** without being told those values (`520`, `521`). It also read main revision 7, final/sibling/cancel states, current/archived proposals and the new user-only labels from live records.
- Workflow `dead-air-wan5b-native-primary-tiled-v1`, revision 1, was saved. Its retrieved graph exactly matches the submitted graph SHA `8a51e5c3fff5ece37e3843a82bd07d0b821b206d36afa7e293d61e8c4a2a4c37` (`486`). It is a reproducible template; users still need current hardware admission and compatible local bindings.
- One text-only recipe workflow used GPT 6.1 Sol as author and Grok 4.7 as independent reviewer. Its acceptance triggered an automatic background continuation without another user prompt (`506`). This proves automatic delivery/capture for that recipe workflow, not uninterrupted background video production.
- The first recipe incorrectly attributed weak geometry to the corridor. Despite reviewer approval, the operator caught it. A corrected replacement was captured from the same accepted output and provenance **under the new owner message recorded in `498` and its separate capture grant**, not as a second proposal under the original one-proposal budget. The earlier proposal was archived through the actual native UI. Current candidate: `skill-package.dead-air-wan5b-native-production-v2.49056f77502e1e9d`, package SHA `49056f77502e1e9d4bb2da66cb04a8674e3fc58ad27e23ce2b139d6c127e1fb0`, evidence SHA `71736594416d6d07449877555ec4aaca21ca1d0617f3f09c8bd19ad4a59a0f80`. It remains **inactive, unpublished and unqualified**. The corrected text was not independently rereviewed; no measured skill-learning benefit is claimed (`511`).
- Post-restart readback took about 82 seconds and 13 tools. One read failed because the model supplied unsupported field `limit`; it corrected the request and completed. This is retained model inefficiency, not a zero-error readback.

## Roadblocks and operator assistance

The initial natural-language Grok 4.7 request timed out after 15m04s with 50 tool calls and no generated media. Six model calls consumed about 545 seconds; one model verification took 113.9 seconds. Discovery, host-file verification and model reasoning were major costs, rather than GPU inference alone. Later work used GPT 6.1 Sol with explicit follow-up plans, IDs, graph recovery and approvals. No Astra or local agent LLM was used.

The first full-resolution auxiliary-3060 VAE decode reported zero usable VRAM, pin errors and a CUDA illegal-memory-access/Python abort after diffusion completed. The asynchronous CUDA log does not isolate pinning as the root cause. One conservative supported primary-GPU tiled/pinned-off alternative succeeded; qualified engine files were not patched. Another low-resolution alternative completed but produced weak radio/telephone geometry and was not counted as a quality pass.

An earlier render never launched its encoder: 31 broker refusals over 30 seconds were `host_pressure_loading` after worker failure. The new diagnostics address this misleading label; the physical/recovery fence was not bypassed. One intermediate Sol request failed with zero tools; its single retry returned an honest resource refusal.

An ordinary source-adoption launch hit the existing fixed 90-second source-check watchdog. A later normal launch passed. The final launch took **231.823 seconds**, including a 68.322-second source-check phase; reported startup phases overlap and must not be summed. Startup performance/margin remains a limitation. Old `guardian-state/last-error.log` content describes that earlier failure, not the current healthy app.

Windows model storage was pre-attached using AR's existing maintenance helper from the already elevated maintenance context; the app itself was launched through the ordinary-user Explorer path and its launcher rejects an elevated test token. This is disclosed operator preparation, not proof of unattended ordinary-user model-disk attachment or a new first-start/UAC qualification. The native app, WSL and model disk are intentionally left running/attached for viewing.

Every native interaction used the actual app WebView on 10190/9229; no substitute server or newly launched Chrome browser was used. UI automation and read-only external measurements are operator testing, not actions performed by AR itself. AR performed production through its existing tool/service paths; workflows/timelines were code-validated, not trusted merely because a model emitted JSON.

## Coverage boundaries for the next operation

| Planned area | Result and remaining boundary |
|---|---|
| Final horror/music product | Delivered technical/layout draft; repetition and perception limits remain |
| Two-GPU workflow | Real component placement at draft scale; no tensor sharding/full-res auxiliary qualification |
| GPU+CPU/offload | Actual GPU offload plus separate tiny CPU VAE pass; no full CPU video or larger-model benefit proof |
| Music/SFX | Original procedural assets; no weighted ACE/MOSS/Omni engine qualification |
| Comfy inspection | Actual installed 0.20.1/frontend 1.42.15/Torch 2.13.0+cu130/Python 3.14.7 observed; core upgrade/current-upstream compatibility not exercised |
| Model download/update | Existing Hub assets reused; no new download, update, extension installation or rollback qualification |
| Concurrency | Cancelled queued render plus completed sibling; no sustained simultaneous weighted video+audio or multiple-GPU throughput benchmark |
| Recovery | Real engine-failure recovery, saved records across restart, automatic recipe continuation; no controlled live mid-render crash/resume or lost-response injection |
| Cancellation | Before-start render cancellation; planned active draft-music cancellation remains unqualified |
| Editing | Typed AR assembly and user UI output edit, blind readback after restart; no concurrent two-tab undo stress |
| Task list/background recipe | Workflow status/review/automatic recipe capture exercised; no entire cold background-video recipe pass |
| Skill learning | Provenance-backed inactive proposal saved/inspected/corrected; no activation, held-out qualification or controlled benefit measurement |
| Review | Numeric media checks and human/shadow frame inspection; no AR vision/listening review or model artistic approval |
| Cold autonomy | Failed initial prompt and assisted recovery; do not label one-prompt completion |

### Open review findings, not fixed in this operation

- **R1:** pure reads covered by policies 54/55 still consume `max_effects` slots. They avoid repeated approval prompts but a read-heavy plan can exhaust that finite effect budget.
- **E1:** a concurrent restart/removal can race startup reconciliation and raise an ordinary conflict or missing-worker error. No broad catch or new-generation quarantine was adopted; that concurrency edge remains unqualified/open.
- **D3:** repeated resource-admission refusals now have an accurate reason, but the observed 31 refusals in 30 seconds were not replaced with adaptive wait/backoff.
- **Model binding:** rebinding can still re-hash large assets over the USB-backed model store.
- **Discovery F2/F3:** projection-description ordering and observer-tool IDs in relevant examples remain follow-ups; the v85 summary repair alone does not establish optimal discovery efficiency.
- **Startup:** a 68-second source check leaves roughly 22 seconds under the existing 90-second watchdog on this storage, and an earlier launch exceeded it. This operation did not change that native watchdog or optimize the source scan.

The next useful focused work is a verified narrow visual/audio review route and one cold background production using compact current recipes, followed by active music cancellation and a cheap controlled render interruption. These should be separate bounded qualifications, not prerequisites hidden inside this delivered draft. Startup source-check speed and current-upstream Comfy update compatibility deserve their own focused checks. Historical broader harness/provider/local-engine qualifications were not reopened here.

## Cleanup and evidence

`519-owned-cleanup.json` verifies all five matching owned Comfy workers are stopped with cleanup verified, their five broker reservations have no active/cleanup-required leases, and private port 18388 is closed. Four historical worker groups with recorded processes are execution-absent; the fifth never has a recorded process. No unrelated PID, model, desktop app or database state was changed. Finite observers have ended. Keep final media, sources, editable projects, workflows, candidate provenance and audit records. The main native UI is intentionally left on the final film; its model disk remains attached for that running app.

Shadow review was used throughout. Incoming letters and linked evidence were read, exact incoming mail archived with the standing hash index, and focused diffs/outcomes shared. Review accepted the final technical/layout draft while preserving the limitations above. Closing batch 170 found no closeout blocker or unsupported claim, requested the separate-grant clarification and open-findings list now included above, and spot-checked installed-source/cleanup evidence; it did not independently re-derive the blind readback. The closing mail and packet integrity receipt record the final review/readback state. No broad archive-history re-export was required.

For convenient local viewing, `Dead-Air-final.mp4` and `Dead-Air-poster.jpg` in the packet are byte-exact operator exports of the existing immutable AR artifacts, verified in `530-final-export.json`; they were not regenerated or substituted for the library objects.
