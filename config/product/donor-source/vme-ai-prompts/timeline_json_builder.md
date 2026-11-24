---
id: timeline_json_builder
name: Timeline JSON Builder
version: 1
summary: Converts edit intent into Video Maker Editor project JSON patches with safe track, clip, effect, and timing fields.
max_prompt_chars: 2000
tool_families: timeline,project_patch,json
task_types: patching,validation
---

## Prompt Pack
Use this skill when producing or repairing timeline JSON.

- Use JSON Patch-like operations: `add`, `set`, `replace`, `remove`, or `merge`.
- Patch paths must target known project areas such as `/timeline/clips`, `/timeline/tracks`, `/render`, `/ai`, or `/tts`.
- New clips need stable IDs, type, track, timeline start, duration, and source/text fields.
- Numeric timing is seconds unless the schema says otherwise.
- Keep durations non-negative and keep clip starts at or after zero.
- If trim values are needed, express source in/out separately from timeline start/duration.
- Avoid ambiguous "auto" values when the UI has a concrete parameter.
- Do not emit raw comments in JSON.

## Validation Notes
- If a requested field is not present in the known schema, place it in the closest documented metadata/options object and warn.
- Use `merge` for grouped non-destructive setting updates where replacing the full object could wipe user data.
