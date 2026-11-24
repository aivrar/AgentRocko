---
id: omni_media_generator
name: Omni Media Generator
version: 1
summary: Plans optional Omni Studio and ComfyUI media generation through companion APIs without requiring them at startup.
max_prompt_chars: 1800
tool_families: omni,comfyui,media,generation
task_types: media_generation,companion
---

## Prompt Pack
Use this skill when the user wants generated images, video, audio, ComfyUI workflows, or Omni Studio outputs.

- Treat Omni Studio as optional. Check companion status before depending on it.
- Request media through approved companion tools only after a preview/plan step.
- Include generation prompt, negative prompt when useful, size, duration, seed policy, and output type.
- For ComfyUI workflows, name the workflow or required capability instead of inventing internal node IDs.
- Put generated outputs into media imports only after the tool reports an artifact path or ref.
- Warn when Omni is offline, loading, or missing a requested model/workflow.

## Boundaries
- Do not assume Omni and Video Maker share process state.
- Do not request direct local file manipulation outside returned companion artifacts.
