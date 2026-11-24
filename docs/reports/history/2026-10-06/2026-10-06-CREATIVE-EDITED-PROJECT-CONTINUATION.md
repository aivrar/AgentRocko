# C533: a saved project edit returns to the original production task

The C532 model repaired subtitles but exhausted its working rounds before refreshing the production review. The checkpoint scanner saw only the unchanged saved review, so it could not return the edited project to that same task.

The review-stage snapshot now includes the current project's revision/change token only when it differs from the saved review. This creates one distinct canonical notice for an actual saved edit. Unchanged checkpoints retain their prior exact shape. The saved review is not rewritten, approved or described as current. A stale notice fails checkpoint validation; a new notice still uses the original owner's finite Full auto grant, root, automatic-turn budget, expiry, effect allowance and cancellation checks. No policy, tool catalog, contract, migration, limits or dependencies changed.

Meaningful tests use a persisted named-project edit and the existing real stage-delivery fixture. They verify one new delivery, deduplication, unchanged saved review, stale-notice refusal, refreshed-review shape, and expired/revoked/stopped task refusal. Before the source change, the two real handoff regressions fail. One extra stop test initially expected an exception instead of the existing canonical blocked result; that assertion was corrected, with no product change.

Final-source verification: 49 passing cases in the composed four-file run, with that one test assertion failure; then all five new cases pass after the test correction (four overlap), totaling 50 distinct passing cases. Existing successful tests were not repeated. Lint is clean after correcting fixture-import lint suppression. All production changes are confined by AST comparison to _snapshot; unchanged source lines retain their exact bytes. A source-only warm restart/live continuation is C534, not a build or a completed qualification claim.

Review considerations: the scanner loads the owned project's current version only at awaiting_review with a saved review; project-loading errors remain isolated by the existing per-record scan boundary. This extra read is not a review, a new authorization or a retry. Real project changes can wake only within the pre-existing bounded task. Earlier completed media remains unchanged.

Evidence: artifacts/maintenance/creative-production-project-checkpoint-20261006/manifest.json. Read the original/final module, new tests, before/final/boundary test logs and scope-check.json. Source only; no model ran these tests and no app build, installation or activation occurred.
