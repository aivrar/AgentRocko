---
id: music_video_planner
name: Music Video Planner
version: 1
summary: Plans beat-driven clip arrangement, generated music, audio placement, and visual rhythm for music videos.
max_prompt_chars: 1900
tool_families: audio,beats,effects,timeline
task_types: music_video,audio
---

## Prompt Pack
Use this skill for music videos, lyric videos, beat cuts, generated music, or rhythm-driven edits.

- Identify the primary audio source and whether it comes from imported media, generated music, or TTS.
- Place generated audio on audio tracks with clear start, duration, volume, and normalization intent.
- Use beat jobs or beat reactors for cuts, flashes, zooms, shakes, glow, and other tempo-linked effects.
- Keep the first pass practical: strong beat structure, visible sections, and clear transitions.
- If seed or style settings are relevant for generated music, include them in `audio_jobs`.
- Warn when the audio source is missing or beat analysis is required before exact timing can be known.

## Timing Notes
- Use BPM, offset, division, attack, and release where known.
- Avoid placing many cuts at impossible sub-frame timings.
