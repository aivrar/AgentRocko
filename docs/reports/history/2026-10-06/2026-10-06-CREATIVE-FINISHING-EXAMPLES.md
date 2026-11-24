# C541: direct discovery of existing video audio finishing

C540's eight-call lookup-only turn exposed missing exact requests for the existing media.finish service. Three compact examples now cover video audio finishing, submitting the reviewed plan and reading its outcome. No runtime implementation, permissions, routing policy, tool catalog, public schema, dependency or model budget changed.

The finishing plan uses empty trim/video settings, AAC audio and video_codec copy. It preserves the existing video stream, picture and burned subtitles without regenerating source assets. Audio targets -16 LUFS / -1.5 dBTP; these are requested settings, not a guarantee or a measured finished result. Guidance directs submit to application.media.finish and reads to its observe projection, explains exact retry IDs, requires execution_ready and asks for measurement of the new output before quality claims.

All 16 API-contract cases pass on final bytes, including one new integration case. That case discovers each exact request, validates the real plan schema, compiles video copy with only loudnorm audio filtering, and sends analyze/submit/status through the actual service binding with an inert recording runtime. It verifies the same reviewed plan and owner/idempotency fields. It does not launch FFmpeg or prove live finishing quality. Ruff is clean.

The existing 237 examples are unchanged. OpenAPI and its manifest were regenerated against the complete existing schema inventory; unchanged line endings in configuration and tests are preserved. Two full-serialization guards refused before any source write because the existing JSON contains mixed line endings/encoding escapes. The edit then appended only the three new records, preserving existing bytes. No speculative line-ending cleanup.

A pre-restart UI contract lookup returned the old three examples, as expected from the binding's startup snapshot. A source-only warm restart is required before the next model test; browser reload alone is insufficient. No app build or install is needed.

The shadow auditor independently confirmed C539's TUI-F04 fix and C538's representative one-new-prompt functional completion, with retained-context and quality limitations. Its unchanged 02:51 message is archived and copied into this packet. C539's warm restart was already read-checked in C540; a live concurrent append race is not claimed.

Next: one fresh normal-Rocko UI continuation of the saved postcard, then measure any saved output and compare video packets/timing/lineage. Broad creative coverage remains in progress.

Evidence: artifacts/maintenance/creative-finish-examples-20261006/manifest.json.
