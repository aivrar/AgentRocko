# MiniCPM speech decoder repair and honest live result: C878

The installed Transformers5.15.1 loader replaces nonpersistent buffers while moving missing keys. MiniCPM's constructor-derived FSQ decoder constants were not subsequently rebuilt. The existing CPU-initialization guard was insufficient. In the real installed-library tiny CPU checkpoint, all14 reference constants differed after the old load; the fixed load preserves all14, with learned weights unchanged.

The serialized MiniCPM load now snapshots constructor-derived nonpersistent buffers within the created GroupedResidualFSQ objects and restores them in place after from_pretrained succeeds. It refuses missing/meta/wrong-shape buffers rather than advertising readiness. Original constructor restoration and failed-load cleanup remain enforced. Learned parameters and other engines are untouched. No dependency, content, admission, permission or prompt change.36 focused final tests pass; old-source regression, actual-library CPU probe, Ruff and byte-preserving self-review are retained.

## One justified live synthesis

Visible AR UI, MiniCPM2_6 on the3090, unchanged text "Welcome to Agent Rocko. Your creative tools are ready." and voice "clear natural voice". The native auto dtype was bfloat16 (the variant display says FP16). The load took roughly367seconds; the watcher runtime is only a later observation interval, not the complete load. No GPU LLM competed. Resource refusals before admission are preserved; no guard or memory estimate was lowered.

One synthesis made sha256:75ac0c53e07420aa210ccd929e765f1bd7dc9da24e44c1acf2a03aeeff314510: mono24kHz WAV,226348bytes,4.714667seconds. Actual Media playback reached ended without a media error. One CPU Whisper-base transcription (English, no word timestamps) returned: "Welcome to Agent Rocco. Your creative tools are ready." Transcript artifact: sha256:d7ce6a00441086d9bbaf7364246a0983ec99e9350982299bcb7b3696e20ae249.

The original frozen exact-word criterion is NOT passed: Rocko/Rocco is one written substitution in9 words, literal WER11.11%. It was not normalized away after seeing the result. The earlier clip yielded "No speech detected"; the new result strongly supports recovered intelligibility but is not a human listening/prosody/taste rating. No retry was made to chase a perfect score. This was an operator diagnostic, not a fresh autonomous-orchestration claim.

## Preservation and remaining boundaries

593 old harness heads,568 media manifests and21 projects remain exact;0 new harness events and only the audio/transcript products were added. Both workers were unloaded/stopped; source/browser actual parent waits returned0.10218/10228/10229/18400 closed; broker work/process/activity/load counts0. Original unknown ASR record784d09da... and its9,216,078-byte input stay intact; a later successful request does not resolve that old uncertainty.

All operator mistakes/refused attempts are retained in operator-notes.md. The source run served the older creator UI; C877 independently qualifies the UI fix after restart. C874 exit-status wording is prospectively corrected: its sealed values are producer-attested constants, while these new parent-wait receipts capture actual waits. No old seal was rewritten.

The complete shadow legacy-resource disposition report was read: C842 was the current source defect and is fixed by C876;16 other entries remain scoped historical corrections, conditional optimizations or unmeasured qualification. The separate active-stop parent policy is C879. Bounded official ACE inventory/named searches found no identified compatible Lyric2Vocal/Text2Samples adapters; this is not proof of universal absence. Moshi still lacks a supported live duplex interface. Larger Omni memory/backend/dependency gates were not weakened. No new model download, package build or activation.

Evidence: artifacts/maintenance/creative-remaining-diagnostics-20261009/manifest.json. Includes originals/finals, CPU probes, actual native log, UI/launch captures, audio/transcript, preservation and parent receipts. Reuse the saved outputs; do not rerun the one-use scripts or existing operation IDs.

