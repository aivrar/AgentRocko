# Omni input retention after catalog reload: C877

The Omni creator UI erased text, voice, lyrics and other entered fields when a worker operation reloaded its catalog. The same still-present engine/operation now preserves its draft across that reload. Explicit engine/mode changes still reset inputs; current schemas still validate fields; old dry-run plans and typed confirmations are invalidated. No scope, permission, native request, routing or catalog version changed.

59 distinct targeted UI cases pass. Both new success/refusal regressions failed on the old source. After restoring20 accidentally normalized historical test-line endings, only that43-case file was rerun on final bytes; it is included in59, not additional. Unchanged lines are byte-exact.

Live source UI: the first attempted MiniCPM unload check served the old file hash22b4ce9d... and is not credited to the patch. After a normal source restart, /ui/creative-workspaces.js matched bb38f0e8.... An idle MiniMax Unload runtime reloaded the catalog; the new request check retained all34 music-direction and43 lyric characters, cleared the confirmation, and reported planned with no generation, weight load or process start. The screenshot was visually inspected. No big model was reloaded.

An initial navigation-away/back check recreated the entire workspace and reset selection; that is separate behavior outside this fix. Its disabled Check click is retained as an operator setup mistake. The confirmed same-engine reload is the pass. This is source/UI qualification, not installed app acceptance.

Source and browser actual parent waits returned0. Owned listeners closed, broker work/process/activity/load counts zero, no new products in this UI-only check. No package build/activation. Evidence: artifacts/maintenance/creative-omni-draft-preservation-20261009/manifest.json.

