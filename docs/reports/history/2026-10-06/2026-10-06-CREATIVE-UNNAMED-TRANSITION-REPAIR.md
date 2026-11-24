# C522: address existing unnamed transition pairs

The production builder stores transition pairs without IDs. Repeating short visual sources made two saved pairs non-adjacent, but the native update command required an ID those pairs did not have. Whole-timeline replacement would exceed the model wrapper and unnecessarily rewrite unrelated content.

`update_transition` now accepts the exact current `from_clip_id` and `to_clip_id` for `collection=transition_pairs`, instead of an ID. It requires one unique existing pair, refuses mixed selectors and destination collisions, limits changes to endpoints/type/duration, and retains the existing project permission, revision, validation and idempotency fences. Its inverse selects the updated endpoints and restores absent optional fields. No saved IDs or schemas are injected; the prior ID path is unchanged.

A compact native example and new Full auto grant recipe16 explain the selector and checking preflight.ok/errors. Recipes1-15 are byte-exact. No action allowlist, tool catalog, routing policy or authority widening occurred. Native preflight already reports the transition error, so it was deliberately left unchanged. Manifest transition_count=0 alone never proves readiness.

Verification: the new optional-field/undo regression fails on the earlier source. The focused run reports97 passed and one stale catalog expectation; that same failure reproduces on the saved pre-change source. The expectation was corrected to include the two previously shipped services, and passes on final bytes. The final15-case API run also passes after regenerating checksums. These are98 distinct relevant passing cases across final runs, not repeated totals. A no-process compile of a copy of the actual saved revision8 succeeds with the two repaired endpoints, preserving10.956s duration. This is not a render or live edit. Lint is clean and unchanged line endings are preserved.

Efficiency corrections: one test selection used a nonexistent filename and ran zero cases; retained in evidence. A first source edit marker expected the wrong line ending and changed nothing. A test-only marker had the same issue and was corrected without source behavior changes. JSON unchanged-line endings were restored before final contract regeneration. Successful native tests were not repeated. No build, package, install, model generation or activation occurred.

The source app shut down cleanly through its UI, exit0. One source restart and a saved-work continuation follow as C523; final review, resumed production, render and playback remain open.
