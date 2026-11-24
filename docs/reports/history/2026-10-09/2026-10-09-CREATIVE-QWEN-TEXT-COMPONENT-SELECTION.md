# Omit unused Qwen speech-output components before construction: C848

AR's standalone Qwen2.5-Omni and Qwen3-Omni adapters produce text. They previously instantiated the speech-output modules anyway, even though inference requests suppress audio output. Both loaders now set enable_audio_output=False on the loaded model configuration before model construction. This preserves understanding inputs, the exact GPU/CPU map, precision and GPTQ configuration. Generic and model-specific fallback factories receive the same config; no audio-synthesis API was removed from these adapters.

The installed Transformers5.15.1 constructors were read without importing or instantiating them. Both construct their speech components only when this flag is true; deleting an already allocated talker would not prevent the loading peak. Qwen2.5 still runs its existing speaker-dictionary loader. No amount of memory saved is claimed until observed live, and the existing model-capacity gates were not lowered from an unmeasured estimate.

Twenty-three focused loader/protocol cases pass on final source, including explicit GPTQ, native/fallback factories, original placement guards and the preceding AnyGPT protocol. Ruff passes; unchanged line bytes preserved. No model calls, packages, catalog/API/routing changes or build. First changed-worker Qwen qualification remains pending; the running source parent will launch the current worker file.

The larger operation remains OPEN. AnyGPT UI acquisition continues independently; Nemotron's missing recursive code/dependencies are independently recorded before any weight download. Existing media and source UI stay intact.

Evidence: artifacts/maintenance/creative-qwen-component-preflight-20261009/manifest.json.

