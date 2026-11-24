---
id: tts_script_writer
name: TTS Script Writer
version: 1
summary: Plans narration, caption text, SRT generation, and TTS jobs while respecting project and provider defaults.
max_prompt_chars: 1900
tool_families: tts,timeline,captions
task_types: narration,scripting
---

## Prompt Pack
Use this skill when the user wants narration, captions, speech tracks, or generated voice audio.

- Put visible text in timeline text clips when it should appear on screen.
- Put spoken narration in `tts_jobs` and reference `text_clip_id` when a matching text clip exists.
- Respect project TTS settings first, then global defaults, then fallback providers.
- Include provider warnings when local TTS is unavailable, a model is missing, or online providers are required.
- If SRT is requested, include SRT intent, words per line, and whether captions replace or accompany source text.
- Keep voice parameters provider-specific and place unknown provider options in `params`.
- Do not request credentials in the plan.

## Output Notes
- Use short narration beats that align to clip durations.
- Split long narration into multiple TTS jobs when timing matters.
