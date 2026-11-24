# C460: small-frame text defaults and subtitle separation

The C459 video exposed two concrete layout defects: a clipped title and decorative scene labels covering spoken subtitles. New production plans now reduce title/label font sizes below 1080 pixels high and move decorative labels into the upper lane when speech subtitles will be present. Standalone labels and productions without spoken captions retain their old lane; 1080-and-larger font defaults are unchanged.

This is a small source fix in the existing builders, with no scheduler, JSON authoring layer, font dependency, authority or tool change. It is not a universal long-text fitting system. Existing projects and persisted prepared plans are not rewritten; exact production-start replay still returns the saved record before previewing a new plan.

Verification: the five added regression cases produced two expected failures and three passes on the old source. All 20 cases in the production builder, durable production and production-example files pass after the fix. Ruff is clean; unchanged lines preserve their original endings. No full suite, build, installation, activation, download or model call was needed for this source check.

Live qualification is next: load this source and give ordinary user feedback about the existing video. Rocko should edit the saved project and render a corrected version while preserving narration timing and all generated assets. New defaults alone do not repair the already-saved C459 project.

Reference index:

- `artifacts/maintenance/creative-production-text-layout-20261004/manifest.json`: four code/test originals, final files, exact patch and test logs.
- `src/agent_rocko/vme_production.py`: output-height-aware defaults for newly built title/label clips.
- `src/agent_rocko/creator_production.py`: decorative label lane when a narration batch supplies spoken subtitles.
- `tests/foundation/test_vme_production.py`, `tests/foundation/test_creator_production.py`: small-canvas and subtitle-lane regressions, including unchanged standalone/no-caption behavior.
- `2026-10-04-CREATIVE-VIDEO-DELIVERY-AND-QUALITY.md`: the live defect and measured product limits.
- `2026-10-03-CREATIVE-ORCHESTRATION-WORK-PLAN.md`: independent review, HD/readability, one-prompt autonomy, weighted engines, multi-GPU and learning remain open.

Self-audit: the change applies only to newly prepared documents, not saved history. The source-of-truth plan remains honest about unqualified products. Twenty targeted cases are sufficient for these two builder changes; the FFmpeg compiler was unchanged, so its already-passing broader suite was not rerun.
