# C1168: complete public-research repairs and explicit review verdicts

C1167 exposed two avoidable instruction gaps: the local worker returned only a correction note, and the reviewer wrote `reject` although the parser requires `rejected`. Newly created workflows now use context13, with two narrow guidance changes. Public-research repairs must return a complete revised answer, reuse valid sections after checking evidence, and preserve source qualifiers and distinct source/chunk/bundle identities. They should not refetch or rerun completed work merely to restate it. New reviewer prompts explicitly name `approved` with no blocking findings and `rejected` with blockers.

This does not make incomplete work acceptable. The strict review parser is unchanged. The public prose requirement does not apply to coding/media workers or initial research assignments. Previous outputs remain untrusted claims; references do not supply unseen content or new authority. Historical bundle labels may be legitimate supplied evidence, as shadow C196 corrected; none is stripped or relabelled by this change.

## Compatibility and verification

All five version boundaries were updated coherently: workflow creation, context construction/rebuild, journal validation, fabric validation, and public-source lineage/repair eligibility. Context12 and earlier retain their existing bytes and identities. Mediated context34, saved paging2, routing policy, tools/API catalogs, grants and limits are unchanged; no data is migrated.

Before editing product code, 576 legacy context/prompt/citation combinations were frozen from the old implementation, including optional original requests, inbox/project evidence, public/non-public workers and reviewers. They remain exact on the final source. Four new-version cases failed on old source; on the final seven source/test files, all 50 targeted tests pass in 99.00 seconds. The cohort includes durable repair/replay, original-request enforcement, exhausted fetch grants with saved sources, revocation/expiry, cross-workflow source lineage and current reviewer citations. No model call or browser rerun was used as a substitute for these tests.

Spot self-audit verified all final pins, Python parsing, every unchanged line byte-for-byte and added-line endings. The one existing test tracking the current context version now uses the public version constant; explicit legacy context12 tests remain. The saved parser still refuses `reject`; no normalization, hidden retry, permission change or extra action was added.

This is source and targeted-test qualification, not proof that Qwen/Grok now complete the task. The separate resource-sampling diagnosis must be considered before another full live attempt. C1167 remains unaccepted and the ratings are unchanged. No app build, install or activation.
