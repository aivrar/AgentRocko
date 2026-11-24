# C466: measured subtitle speed before rendering

The narrated-video recipe now warns in its existing pre-render review when a
validated subtitle clip exceeds the plan's 20 characters/s target. It reports the
peak rate and up to eight affected clip IDs, with a count for the remainder. Full
and compact reviews carry the same warning. The text explicitly says this
measurement does not verify transcription accuracy or speech alignment.

Caption text, duration, placement, media, speech generation, approval, review
identity, API shape and render behavior are unchanged. Existing persisted reviews
are not rewritten. Review restart/replay stays idempotent. This is a quality
warning, not automatic repair or perceptual approval.

Verification: one meaningful failure on old code, then eight targeted passes on
final bytes: three subtitle-speed cases, four compact-review cases and the
existing review-before-render/restart/no-regeneration case. Exactly 20
characters/s produces no warning; fast subtitles do. Lint passes. All 541
unchanged source lines retain their exact endings. No broader suites or UI
restarts were needed for an unchanged review field.

The pure check against the saved revision-4 Observatory project reports two
clips peaking at 24.24 characters/s. The saved project and playable 720p video
were not changed or rendered again. They still fail that quality target. No
claim of repaired captions, audio listening, ASR alignment or independent
perceptual approval is made.

No model, browser, job, GPU, download, build, installation or activation here.
Test scratch folders are retained and explicitly excluded from sealing;
previous automatic approval review rejected scratch-folder removal with
"blocked by policy" and no detailed reason. No alternate deletion was tried.

References:

- artifacts/maintenance/creative-subtitle-review-20261004/manifest.json: exact originals, edit, test logs, lint, ending proof and saved-project measurement.
- src/agent_rocko/creator_production.py: pure rate check and existing review warnings.
- tests/foundation/test_creator_subtitle_readability.py: rates, compact result, unchanged captions and no regeneration.
- 2026-10-04-CREATIVE-RENDER-USER-ACCESS.md: prior live controls and corrected completion timing.
- 2026-10-04-CREATIVE-720P-REPAIR-AND-DELIVERY.md: playable artifact and remaining acceptance gaps.

Next: trusted background completion in chat, then actual subtitle repair and
remaining media quality checks. The larger CR01-CR10 creative operation remains
open; this receipt is a source checkpoint, not operation completion.
