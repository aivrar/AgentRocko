# AudioLab modes and delivery: C766

Seven additional AudioLab modes completed through the visible source UI on the installed `sao-open-1.0` model; CLAP used `larger-clap-general` on physical GPU 3060. Earlier ordinary generation (C497) and reconstruction (C499) complete the nine declared modes for this installed combination. This is operator qualification, not model-led autonomy, every variant, or independent sound-quality approval. No build, installation, model download, dependency update or installed activation occurred.

## Live results

| Mode | Saved result | Operation time |
| --- | --- | --- |
| audio_to_audio | Five-second stereo WAV; completed before the old UI rejected the new result fields | 16.25 s |
| inpaint | Five-second WAV; samples outside the one-to-two-second mask plus 40 ms crossfades are exactly unchanged | 8.60 s |
| clap_score | Actual native score 0.30512 after the installed-library compatibility fix | 1.98 s |
| generate_ranked | Two five-second candidates scored 0.48258 and 0.39053; ordering and selected artifact agree | 15.17 s |
| vae_encode | Saved latent tensor, shape [1,64,107] | 0.85 s |
| vae_decode | 4.96907-second audio; a separate repeated decode produced identical bytes, retained the original immutable manifest and created current operation references | 0.75 s |
| unconditional | Five-second WAV; visible browser playback reached the end without a media error | 4.88 s |

All six retained WAV products have verified format/duration/sample facts and zero hard-clipped samples. VAE output is about 31 ms shorter than its five-second input, consistent with its temporal grid; exact duration preservation is not claimed. Inpainting here uses Diffusers waveform splicing, not native latent-mask generation. CLAP similarity is a ranking signal, not listening approval. Full operation identities, lineage and artifact hashes are in `completed/`, `product-checks*.json`, `live-vae-reuse-check.json` and the recorded UI journal.

## Changes and failures

1. The exact UI response validator now accepts and bounds the two new C765 result fields, while preserving legacy acceptance and unknown-field refusal. The first A2A generation succeeded; the defect was consuming its response. Its saved actual response validates on the fix without regeneration.
2. Prospective context version 29 recognizes verified current output references and audio facts when identical bytes reuse an older immutable manifest. Saved versions retain their previous behavior; the 28 existing reader definitions are unchanged. This observer remains limited to the existing selected direct audio modes, not every new mode.
3. The CLAP loader now uses the processor's tokenizer and feature extractor, then joint model output embeddings. Transformers 5.15.1 changed the older processor/feature-method assumptions. The initial real CLAP failure is retained as indeterminate; it is not relabelled successful. After an owned worker restart, real scoring and ranking succeeded. No library upgrade occurred. This engine-source change changes the next delivered component identity.
4. VAE encode is labelled "Encode audio". A latent result is "Output saved" and offers no audio player; current technical facts take precedence over first-manifest duration. These last presentation changes have final UI unit coverage but await the next ordinary source restart for a live check.

Failed patch assertions, the test run mistakenly performed before the CLAP patch landed, and the incorrect Ruff invocation against JavaScript remain in the packet. They are operator errors, not passing verification. The two pre-fix CLAP test failures reach the same processor mismatch first; they do not represent two independent live API failures.

## Verification and custody

Final distinct tests: **83 Python and 54 UI**, with overlap removed. Context tests: 75; scorer/mode tests: 8. The final 29-case feedback run includes the last added encode-label case; the unchanged client/workspace/schema cases provide the remaining UI coverage. Lint of the changed Python code passes. `test-counts.json` names the logs and UI cases; no full suite was rerun. Source proof checks unchanged line bytes and hashes the final ten source/test files.

The auditor's 165829 and 173837 messages and full reports were read and archived with exact custody receipts. Its 76 isolated checks support the selected fixes; they are not added to our test totals. Its snapshot predates the successful native CLAP/rank/VAE outcomes. No old sealed packet was changed.

The first source process exited cleanly through the UI; the first two owned AudioLab workers stopped. The last browser closed cleanly with no surviving owned browser resources. The current source app and AudioLab scorer remain intentionally running for the next ACE cross-engine ranking check, using one replacement visible browser in the C767 packet. Full app shutdown is not claimed at this checkpoint.

The full CR01-CR10 operation remains open. R06/R07 gain this exact model/mode evidence. ACE ranked composition and base/LM prerequisites, other affordable engines, remaining resource comparisons, orchestration and final-product requirements are still tracked in `2026-10-08-CREATIVE-FULL-REMAINING-CHECKLIST.md`. Evidence: `artifacts/maintenance/creative-audiolab-mode-qualification-20261008/manifest.json`.

