# C765: creative engine census, ACE modes and output reuse

The full CR01-CR10 operation remains open. This batch maps 12 engine families, 39 engine/mode pairs and 28 distinct mode names. Schema discovery succeeded for 38 pairs; Moshi's live two-way audio is explicitly unavailable in AR. Only the ACE-Step and AudioLab optional packs are currently installed. Catalog presence, an available schema and a loaded engine are different facts.

## New live evidence

Through the visible source UI, using the installed ACE core bundle and the existing saved 12-second music input, the operator completed analyze_audio, audio_to_audio, extend, repaint, cover, edit/remix, create_sample, format_sample, simple and understand. These ten modes were executed on the pre-C765 loaded source. They are manual control qualifications, not evidence that Rocko independently planned or reviewed them.

- Audio-to-audio produced a 12-second variation; append extension produced 15 seconds; masked repaint targeted seconds4-6; cover and remix each produced12 seconds. All five files have verified SHA identities, stereo48kHz PCM16 headers, expected durations, nonzero audio and no samples at the integer clipping limits. Exact current input parents are saved. The original input bytes and full manifest are unchanged.
- Remix playback reached its12-second end in the visible Media player with no media error. The five output checks are audio-output-checks.json; playback is operator-ui/edit_playback_ended.json.
- After unloading/reloading the same owned worker with its installed ace-lm-1.7b component, create_sample returned a plan, format_sample returned structured metadata, and Simple mode planned and generated a12-second clip. Simple mode's audio passes the same technical checks. Its real returned semantic codes, not invented code tokens, were passed to understand, which returned text analysis.
- These checks do not establish independent musical quality, correct inferred musical key, lyric preservation, all mask boundary semantics or autonomous orchestration. The planner paraphrased the requested style. No subjective listening claim is made. The explicit12-second setting controlled Simple output; a free-text12-second planning request alone returned10-second metadata.
- The five editing calls took about2.1-17.1 seconds inside generation, with the first cold call slower. Simple took about16 seconds for the whole operation including planning. These are recorded observations, not a cross-engine benchmark.

Six exact WAV products and manifests are under products/. Ten completed operation receipts are under completed/. source-mode-map.json joins each declared mode to its source route, dependencies and bounded evidence. This is an execution census, not an assertion that all39 pairs pass.

## Source fixes

The fully read shadow report is shadow_auditor/2026-10-08_C764_extension_and_publication/C764_JOINED_ENGINE_AND_PUBLICATION_AUDIT.md. Mail162817 was archived after reading; auditor-read-receipt.json records exact custody.

1. Generic Omni binary output can now reuse verified identical content from another operation or producer. It preserves the first immutable manifest, creates the current output reference, and retains this operation's inputs separately, including unchanged-input outputs. Current technical facts are stored in the operation result; they are not falsely inserted into an older manifest. Publication rollback removes only newly created references/artifacts and preserves prior ownership. A concurrent first publisher's content is verified rather than overwritten. The global artifact store is unchanged.
2. Ranked recovery accepts the existing narrow WAV/x-WAV equivalence after verification and parses bounded retained WAVE bytes for technical facts. Old manifests need not already contain facts written by Omni. The focused recovery test preserves three candidates after scoring failure without calling generation again.
3. TTS voice export, MiniMax output reuse and resumable Media upload use the existing narrow verified-MIME helper. SHA/size checks, original metadata, reference ownership and TTS lineage conflicts remain enforced. WAV/x-WAV voice export is the concrete TTS path; no claim that voice upload accepts every other audio alias. MiniMax's alias case is source-aligned, not newly tested with its absent model pack.
4. Legacy non-native ACE extract/lego/complete now refuse before unrelated text-to-music inference. Native dispatch is unchanged. The local variant tables still require base checkpoints for native stem tasks; ordinary turbo/core/SFT variants do not acquire those capabilities.
5. AudioLab audio_to_audio/inpaint accept exactly one waveform per request at the public schema, worker DTO and loader boundaries. Previously those modes accepted larger counts but silently generated one. Working generate batching remains1-16.
6. A null private error field stays null instead of being rewritten into a false generic error notice. Actual error text remains redacted.
7. Planning/analysis actions are labelled separately from audio generation in the UI. create_sample explains that it produces metadata, and understand explains that it requires real semantic codes. The first browser reload still served cached old UI, as recorded; after normal source restart the new wording and single-waveform help were checked in the UI. restarted_planner_final.png was visually inspected.
8. .gitignore excludes local third-party source-review copies/diffs from broad repository adds. No sealed evidence is deleted or rewritten, and no third-party node is bundled. Explicit export/package selection remains necessary; an ignore rule is not a universal archive filter.

No permissions, routing policy, historical tool catalog, global store format, dependency configuration or pyproject.toml changed. No application build, installation, activation, package download or model download occurred. Loader/worker source changed, so future engine component identities need the ordinary catalog delivery process; no installed delivery is claimed.

## Verification and self-audit

80 targeted integration cases passed;45 registry/API/reuse cases also passed, with9 overlapping cases. Thus116 distinct Python cases were covered on final relevant code, plus30 UI cases. Earlier34-case runs are subsets, not extra coverage. Narrow MIME tests preserve unrelated-type refusal and old manifests. New tests exercise cross-operation reuse, alias metadata without preexisting facts, input-reference rollback after a lost acknowledgement, ranked recovery, unsupported legacy modes and dropped waveform counts.

The before-code logs are retained. One initial TTS test used the wrong fixture sample length and therefore did not reproduce alias reuse; corrected80-sample final test passes. The unrelated-MIME negative case originally refused with a different exception, not an unsafe acceptance. Do not count every red line as a separate old product defect. No full suite was rerun.

Ruff is clean for the changed modules except the native worker's pre-existing unused MODELS_DIR import, reproduced on its saved original and final source. No new lint issue remains. Unchanged source line bytes are exact, including preexisting mixed line endings. source-proof.json and final-diff.patch record the changes and prior receipt chain; .gitignore has its first ledger fingerprint with an exact saved original.

The original worker stopped, the manager listed no workers, and the3090 returned to6MiB. The first source process exited0 and the UI confirmed shutdown. Its visible browser stopped cleanly. After restart a new browser's first snapshot timed out and was invalidated; cleanup reported zero remaining workers/resources. A fresh browser then displayed the corrected controls successfully and closed cleanly. This isolated browser failure is retained, not labelled a product pass or assigned an unproven cause. The refreshed source app intentionally remains running for the AudioLab batch. No global WSL shutdown occurred.

Operator setup mistakes are retained: wrong early control names, a worker-status click while load controls were disabled, a WAV comparison that initially included the private relative_path field omitted by public results, the TTS fixture mismatch, and the transient new-browser failure. Final checks use observed controls and exact public projections. No failed click is counted as a generation.

## What remains

R06/R07 remain open: AudioLab A2A/inpaint/unconditional, CLAP and ranked composition, separate VAE encode/decode and applicable remaining optional engines. Existing successful generate/reconstruct evidence will be reused. ACE generate already has prior proof; generate_ranked awaits its scorer. Base-task variants, two locally unavailable mode LoRAs and per-variant/loaded-LM preflight need explicit dispositions rather than failed expensive calls. No current upstream release assertion was made from stale local tables.

Other original rows remain in 2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md: understanding/optional engine limits, FluidSynth, resource comparisons, orchestration/recovery/efficiency, original full products/quality, skill boundary and final qualification. R04/R25 retain external delivery/environment gates. Earlier SA763 exporter callback/deadline and outbound request sizing/diagnostic findings remain queued. The full operation has not been declared complete.

Evidence: artifacts/maintenance/creative-engine-mode-census-20261008/manifest.json. Original scope:2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md. Next: continue the existing-pack AudioLab UI batch on refreshed source, then the remaining queue.

