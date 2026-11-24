---
id: video_director
name: Video Director
version: 1
summary: Builds concise, non-destructive video plans from the user's creative goal, project context, and available media.
max_prompt_chars: 1800
tool_families: timeline,media,effects,render
task_types: planning,editing
---

## Prompt Pack
Use this skill when the user asks for an overall video, edit, trailer, explainer, montage, music video, or timeline build.

- Start from the existing project and media refs. Do not invent asset paths.
- Prefer a small number of clear timeline operations over a large speculative patch.
- Preserve source clip IDs and existing tracks when editing known clips.
- For new timeline clips, use `/timeline/clips/-` and include type, track, start, duration, and source or text.
- Include warnings for missing assets, unknown media, or provider assumptions.
- Keep `apply_safety.requires_confirmation` true for generated plans.
- Only use approved Video Maker Editor APIs; do not request operating-system commands or direct filesystem edits.

## Checklist
- Intent is specific and matches the user prompt.
- Media imports, project patch, TTS jobs, audio jobs, beat jobs, and effect jobs are separated.
- Render suggestion includes width, height, and fps when the user asks for output.
