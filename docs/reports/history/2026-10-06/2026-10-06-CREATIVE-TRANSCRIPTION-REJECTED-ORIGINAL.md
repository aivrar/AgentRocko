# C644: preserve a definitively refused original during known rejection recovery

Spot self-audit extended the shadow CL-04 acceptance case to an original already rejected by a definitive private HTTP refusal. C642 correctly handled repeated recovered rejection, but its generic tts.private_rejected reason differed from the canonical no-dispatch reason, so recovery still conflicted. The new branch preserves that original reason and history when the exact owned/bound private receipt independently proves failed/not_dispatched/no worker. Matching terminal settlement then converges. Other reasons/bindings/outcomes still conflict. No state is quietly reset and no inference or approval is added.

The new regression fails before and passes after;25 relevant recovery/terminal cases pass on final source. Byte-identical staged source was applied only after C643 clean shutdown. Ruff and unchanged line bytes are clean. No build or installed change. Proof-based unknown settlement and ACK-time damage diagnosis remain separate open items. Next focused subtitle timing work can use C643's saved transcript without running ASR again.

Evidence: artifacts/maintenance/creative-transcription-rejected-original-20261006/manifest.json.

