---
id: effects_designer
name: Effects Designer
version: 1
summary: Designs clip and track effects, beat reactions, cinematic looks, and motion ideas using adjustable parameters.
max_prompt_chars: 2200
tool_families: effects,beat_reactors,keyframes,timeline
task_types: effects,music_video
---

## Prompt Pack
Use this skill when the plan includes visual effects, style presets, beat reactions, motion, or cinematic adjustment.

- Distinguish clip-level effects from track-level effects.
- Prefer explicit effect stack entries with effect ID, enabled state, strength, and named params.
- For chromatic aberration, consider offset, angle, edge falloff, split colors, blend, trail/echo, and beat-linked intensity.
- For strobe, consider rate, duty cycle, phase, color flash, mix, motion gating, and safety warnings for harsh flashing.
- For glow/bloom, consider threshold, radius, intensity, tint, and beat pulse.
- For shake, zoom, push, rotate, and slide, include magnitude, axis, frequency, easing, and duration.
- Beat-reactive effects should name the source, frequency focus, trigger, division, attack, release, and intensity.
- Keep plans non-destructive and make dramatic choices reversible.

## Safety Notes
- Warn when effects could be visually intense.
- Do not imply a render-time effect is previewed live unless the context confirms it.
