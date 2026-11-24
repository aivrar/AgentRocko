# Workspace listing accepts a harmless directory suffix

C1096 fixes the concrete listing refusals observed in both C1094 reviews. A directory such as `nested/` or `nested\` now lists the same owned files as `nested`, with the same normalized result and continuation cursor. Only directory listing removes one terminal separator. File reads, edits and the shared strict path validator are unchanged.

Absolute paths, traversal, hidden directories, links/reparse points, repeated separators, overlong paths and non-directory targets remain refused. Existing ownership, read locks, cancellation, size/count bounds and mutation checks are unchanged. There is no new grant, tool, policy version or catalog change.

Verification: 35 final targeted listing cases pass, including both suffixes, pagination, unchanged bytes, escape/hidden/link refusals and existing legacy catalog fingerprints. No skips. Two new success cases fail on the old source. The first before-run placed fixture state under the repository and failed at setup; the corrected run used an external temporary folder and failed for the actual suffix refusal. Both logs are retained. Lint and unchanged-line-ending checks pass. No model, app, browser, build or dependency operation was needed.

## Correction to C1095

C1095 wrongly says C1094's copied files were at the copy root and the reviewer used a repository path there. The copies preserve their full relative paths, as the successful workspace reads prove. The actual offending directory was correct except for its trailing slash. `workspace_file_edits._path` rejected that empty final component. This report supersedes that root-path diagnosis; frozen evidence is unchanged. Both reviewers recovered, so C1094's complete-source/answer acceptance still stands. No part of the 114-second model call is attributed to the refusal without evidence.

## Shadow C154

The full letter and linked report were read, hashed and the letter archived; linked supporting probes are not claimed read. C154 accepts the scoped C1094 result and reviewed the measurement changes. C1095 now provides sealed final validation for those changes. Its usage diagnostic combines invalid and nested fields in one ignored count; it does not separately classify those categories. No extra code is needed for that wording qualification.

The zero-cache observations remain observations, not a confirmed engine bug. Near-equal prompt sizes do not prove identical prefixes or retained slots. No speculative cache setting or new model campaign follows. Future useful runs may record existing effective sampling/cache provenance; missing settings must stay unknown.

Evidence: `artifacts/maintenance/harness-workspace-directory-suffix-20261013/`. The next useful gate is one ordinary coding follow-through on the lean CLI boundary with local workers, not another unchanged source-classification pair.
