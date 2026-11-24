# C794: MiniCPM speech cache compatibility

The native speech attempt failed before producing audio: the pinned TTS decoder supplies legacy lists of KV tensors, while Transformers 5.15.1 expects a Cache object. The same pinned code also indexes the returned tensors and fills reserved text positions between audio steps. Merely changing a length lookup or returning a tuple would not fix both directions.

A narrow adapter now wraps only this loaded MiniCPM TTS decoder instance. On modern cache APIs it wraps the existing tensor references in the installed DynamicCache before the native forward call, then exposes the returned references in the legacy list form. Native Cache inputs pass through unchanged, older library APIs keep their existing behavior, invalid layer counts and unexpected returned caches fail clearly. No tensors are copied to CPU, cache values fabricated, global classes patched, limits changed or dependencies downloaded. The existing inference lock owns the operation.

The exact pinned upstream prefill method and a tiny random CPU Llama reproduce the original get_query_offset error. With the final production helper, text prefill preserves reserved slots; two successive audio steps produce identical hidden states and every KV tensor compared with native Cache calls; later text prefill preserves the audio tail. CUDA remains uninitialized. This is an actual installed-library contract probe, not a successful full speech render.

24 targeted final cases pass, including output cleanup, stream ownership and source-transfer checks; Ruff is clean. The worker manifest matches final source. Earlier text, audio transcription and streaming native successes remain recorded in the active live packet. C792's worker stopped through the UI with clean lifecycle, no survivor PIDs and its resource lease released. A fresh worker will test speech and the C793 direct Cancel button after a normal source-app restart.

The C793 cache-failure follow-up and this speech fix are reported to the shadow auditor. No app build, installation, activation, new model download, policy/catalog/grant change or claim that the full creative operation is complete.

Evidence: artifacts/maintenance/creative-minicpm-tts-cache-20261008/manifest.json.

