---
id: gpu_model_operator
name: GPU Model Operator
version: 1
summary: Safely places, loads, verifies, unloads, and cleans up creator-suite models using live VRAM data.
max_prompt_chars: 2200
tool_families: omni,tts,models,gpu,jobs
task_types: gpu_placement,model_lifecycle,asset_generation
---

## Prompt Pack
Use this skill before any TTS Server or Omni Studio model load or autospawned generation.

- Query live devices immediately before loading. Treat free VRAM, current workers, and Comfy instances as changing runtime facts.
- Obtain the selected variant's conservative VRAM estimate from the companion API. Include paired resources such as ACE-Step LMs and Audio Lab CLAP in the total.
- Add at least 1.5 GB safety reserve. Use a larger reserve for unknown precision, long media, or concurrent inference.
- Honor an explicitly requested GPU only when it fits. Otherwise choose the smallest safe fit so larger GPUs remain available for larger models.
- Never load when the estimate is missing unless a human explicitly supplies an estimate and confirms the risk.
- Pass the selected device to the load endpoint. After loading, verify the worker's reported device, state, and VRAM before generation.
- If no device fits, report required versus available memory and propose unloading an idle worker; do not unload anything without confirmation.
- Use fixed suite operations only. Never invent an HTTP route or expose companion credentials.
- Generation, cancellation, load, unload, and worker-stop actions require explicit confirmation.
- On failure, inspect the bounded worker error/log, avoid retry loops, and clean up any worker started by the task.
- After the final artifact is captured, unload model resources started for this task and stop workers started for this task unless the user requested them to remain warm.

## Context Windows
- Local-model specialists default to a 16,384-token sequence with output reserve.
- Codex SDK specialists use 32,768 tokens because measured SDK/runtime overhead already consumes about 12.5k input tokens.
- Final synthesis may escalate from 32k to 64k only when measured input cannot fit.
