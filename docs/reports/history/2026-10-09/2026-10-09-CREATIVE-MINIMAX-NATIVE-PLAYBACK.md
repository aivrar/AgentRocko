# Native MiniMax audio and playback: C846

The installed MiniMax Music 3 native worker loaded under BF16 with CPU offload on the 3090, then produced one requested eight-second arcade instrumental through the visible Music & Audio UI. The artifact is sha256:49280c6bf0afc0ce5ccc7f9bce8f46437f8fc881eca986dfae072ced1243adca (2,116,652 bytes; 44.1 kHz, stereo, 24-bit PCM; 7.999274 s). A read-only store check verified its exact content hash. Media Player reached ended=true at the full duration, no media error, normal speed, no loop and unmuted. This proves technical generation/playback, not human listening or independent musical quality.

This was operator UI qualification, not autonomous orchestration: no new model/harness events were generated. Native code was C842; UI device parsing was repaired in C844 while preserving the already loaded model. No repeat load/generation was used to work around that UI issue. The old parent unload returned degraded->unloading after its fallback had actually stopped the exact worker; stopped state was confirmed. C844 fixes that misleading success/error result and native teardown edges in source/tests; those later changes are not claimed live here. Active cancellation remains unqualified for this worker.

Resource limits: one-core affinity was observed, but the host reached less than 6 GiB available RAM and one sampled whole-system CPU reading was 100%. Whole-system cause is unresolved; there is no freeze-prevention or hard-memory-cap claim. The worker was retired and the output preserved. C845 replaces undersized default admission estimates with content/dtype staging estimates; that is a separate source correction, not a measured peak ceiling.

Normal source UI shutdown completed, and the sole owned visible browser closed with zero remaining browser workers/resources. The next source app starts separately on C845. After shutdown, 593 prior stream heads and 527 original product manifests were preserved, all 21 prior projects stayed exact, and no new harness events were found. The baseline product delta contains 27 items: the 26 already classified in C843 plus this one generated audio artifact. No prior media was removed. No package build, installed activation, paid service or GPU LLM.

R06 selected MiniMax generation/playback is now demonstrated. Other engine families, active cancel, independent listening and the final whole-checklist review remain OPEN.

Evidence: artifacts/maintenance/creative-minimax-playback-20261009/manifest.json.

