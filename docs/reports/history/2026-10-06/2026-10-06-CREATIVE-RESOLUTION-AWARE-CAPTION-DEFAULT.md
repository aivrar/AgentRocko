# C655: new production subtitles use the selected output resolution

C654 caught a real quality defect: a640x360 project inherited38px subtitles, which clipped after being merged into full sentences. The fresh creator production preview now supplies an explicit proportional font size based on the narrower width/height ratio to1920x1080, within the existing12-240px bounds.1080p remains38,720p25,360p13,4K76 and a640-wide portrait13. This is a production-only default, not a global rewrite of imported subtitles or manual editor styles. It preserves exact narration words and timings and performs no generation. Very long text can still need wrapping or a user/model edit; the change does not claim universal font-fit/perceptual validation.

Five new sizing regressions fail on before source; the legacy prepared-plan control passes there. Final31 targeted production/readability/subtitle cases pass, plus Ruff. The tests exercise actual preview and speech placement, and the control completes a stored old-style batch with38px then retries without replanning. Existing same-ID start resolves its saved request before preview; old preparedplans/batches and manually saved edits remain frozen. Unchanged source-line bytes are exact. One targeted command named a nonexistent test file and collected nothing; the corrected actual filenames ran once. No full-suite/build or installed-delivery claim. Source is stopped; fresh default live qualification is still separate from C654's manually selected30px correction.

CR01-CR10 remain in progress. C656 records the paired replay/status fixes independently. No build/install/activation/model/download/paid call.

Evidence: artifacts/maintenance/creative-resolution-caption-default-20261006/manifest.json.
