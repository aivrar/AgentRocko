# C632: scene labels versus spoken subtitles

The user's observation is correct: the Firefly video displays a separate upper scene label and a lower spoken subtitle together. C630's inspected14.2s frame shows both. It is not a duplicate subtitle import, but repeating subject matter can be visually distracting.

The production preview now gives one advisory when narration captions and per-shot scene labels are both present: labels appear above spoken subtitles, and omitting per-shot caption text gives narration subtitles alone. Explicit labels remain optional/editable. No chosen text is silently removed, no saved project is migrated, no existing video is rendered again and no text-generation heuristic is introduced. The existing lane separation remains intact.

The three existing scene-label cases pass on final source, covering subtitle-enabled narration, disabled subtitles and absent narration, with no generation/render jobs started. Ruff is clean; unchanged source lines retain their original bytes. No low-value new test, UI element, API contract, tool-catalog/routing change or model call was added. Initial edit refused before mutation because the targeted line used LF rather than assumed CRLF; the inadvertently run unchanged-source checks are labelled separately, and the final-source checks followed the successful byte-preserving edit.

This is planning guidance, not proof that a model will always choose a cleaner layout. The existing C630 picture/caption/style choices remain preserved. No build/install/download/activation. Continue canonical transcription recovery and natural creative qualification; CR01-CR10 remain in progress.

Evidence: artifacts/maintenance/creative-scene-label-guidance-20261006/manifest.json.
