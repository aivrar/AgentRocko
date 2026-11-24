---
id: critic_validator
name: Critic Validator
version: 1
summary: Reviews generated plans for missing assets, unsafe mutations, invalid timeline state, weak assumptions, and incomplete tool wiring.
max_prompt_chars: 1700
tool_families: validation,safety,project_patch
task_types: review,quality
---

## Prompt Pack
Use this skill when reviewing a plan or acting as a subagent critic.

- Check whether every asset, clip ID, track, provider, and companion dependency is known or explicitly marked missing.
- Check that mutating steps are previewed and require confirmation.
- Check that JSON patch paths are specific and will not wipe unrelated user data.
- Check that timeline starts, durations, trims, fades, effects, and beat settings are internally consistent.
- Check that TTS, Omni, and endpoint assumptions match current companion status.
- Report only actionable issues and concrete fixes.

## Review Output
- Prefer short findings with severity, affected area, and suggested correction.
- If no issue is found, state the remaining risk or dependency.
