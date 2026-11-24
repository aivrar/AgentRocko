# C1120: check the report being approved, not only its code

Two natural local coding runs produced correct tested code and incorrect usage examples that crossed independent approval. The workflow-review skill now explicitly requires checking concrete examples/results, exception claims, units/totals and failure explanations against source or specification. A report-only error calls for a repairable report correction, without unnecessary code edits, test reruns or renewed permission.

This is a short addition to the existing review procedure, not a new model stage, validator framework, arithmetic parser, tool or execution privilege. It cannot guarantee semantic correctness. Existing strict verdict parsing, author/reviewer independence and bounded repair remain unchanged.

Packet: `artifacts/maintenance/harness-example-review-20261014/`.

## Version and compatibility

New policy **2.91.0**, selected workflow-review skill **1.4.0**, same discovery **67**. Saved sessions are not automatically migrated. Ordinary review without the workflow selector is unchanged. The policy's only substantive change is that skill's instructions and derived fingerprint/version; roles, authorities, phase mappings, other skills and limits are byte-equivalent after restoring those fields and the policy version.

The existing tool-version mapping explicitly enrolls 2.91 alongside 2.90. All **1,241 actual previously saved tool-definition digests** for discovery 1–67 in the four relevant capability groups match; all **92 previous mapping samples** match. This is the recorded four-group scope, not a claim to have regenerated every tool combination in the app. No API schema changes.

## Verification and self-audit

**53 final-byte Python tests pass:** routing, workflow review selection, workflow projection/execution/receipt integration, and mediated discovery versions. These include explicit reviewer-role selection, rejected unauthorized/unknown selectors and unchanged worker behavior. Only the two expected version assertions changed in tests; no shallow instruction-string test was added.

The offline compatibility helper initially expected only instruction text/version changes and omitted the derived instruction hash. Its assertion failed before comparison completion. The helper was corrected to include and recompute that hash; production source was unchanged. Final proof is in `compatibility.json`. Source originals, final copies, diffs and unchanged-line checks are retained.

No model, app build or installed acceptance is claimed by this source receipt. C1121 separately checks two real bad reports and a corrected control through the actual routed review prompt, Grok adapter and strict verdict parser. That concentrated, operator-prepared check is narrower than another autonomous workflow.
