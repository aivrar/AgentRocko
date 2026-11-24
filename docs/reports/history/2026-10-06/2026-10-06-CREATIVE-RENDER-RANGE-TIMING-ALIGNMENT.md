# C528: timing checks use actual renderer ranges

Read and archived shadow mail0055 unchanged. Its47isolated checks support canonical story coverage but identify visual start/end alias mismatches and nominal audio/caption durations. Those imported-project edge cases were reproduced by5new meaningful regressions, all failing on C525.

Narration timing now uses the renderer's existing pure _clip_start/_clip_duration helpers for visual, TTS and caption intervals. Canonical and legacy in_time/out_time/start/end precedence, end-only ranges and trimmed lengths match what FFmpeg receives. Continuous coverage, scene/track/gap boundaries, overlap, caption tolerance and ordinary-music exclusion remain. No project migration, saved clip mutation, duplicated range parser or new authority flow was added.

The final relevant suite passes30/30 on final code, including the5before-failing cases and existing composed recovery/review/approval tests. Lint is clean and unchanged line endings are exact. The current story is canonical and was already structurally valid; this repairs supported imported shapes, not its visual content.

The source app shut down cleanly through its UI, exit0. One source-only restart loads this final small fix before the draft-render qualification. No build, install, activation, download, model generation or paid call occurred. Perceptual qualification and final render/playback remain separate and open.
