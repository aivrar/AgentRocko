# C1129: exact intermediate edit evidence

The operation readout now includes a small set of links to successful workspace edits, including edits by workers that have finished. A lead can inspect the exact saved arguments and result before explaining a repair. This addresses C1123's inaccurate explanation without reconstructing missing code from a final answer.

The links require the caller's existing permission to read that worker's history. Reading the enclosing operation alone does not grant it. Direct recall verifies the canonical stream, sequence, record identity, prepare/result binding, artifact bytes and current access; it does not require archive indexing or execute anything. Unknown and unauthorized locators share a refusal. Counts are also withheld if permission changes during the read.

The summary is limited to four recent edits and 4,096 encoded bytes. It explicitly is not a whole-file snapshot, complete history or test-coverage claim. Earlier records, tool catalogs, routing policy and execution permissions are unchanged.

Verification:

- 66 focused tests passed before the final count-revocation strengthening. The final 14-case edit-evidence file passed afterward, including the new revocation case. These cohorts cover 67 distinct cases; this is not a claim of one 67-case command. Existing archive, source-binding, service and partial-work cases were included in the first cohort.
- A no-model reconstruction of the sealed C1123 operation followed both intermediate edit locators with the original historical access grants. It recovered the exact first source and subsequent blank-row patch, without an archive index or modifying the original state. This qualifies historical reconstruction, not a live current permission grant.
- Self-audit checks final source syntax, original-byte/hash continuity, unchanged-line endings, bounds and permission checks. No app build, model call, UI launch or new model qualification was needed for this source fix.

Two local replay-script setup mistakes are retained: SQLite fixture payloads initially used text instead of canonical bytes, and a connection was not closed before temporary cleanup. The corrected reconstruction passes. Automatic approval review rejected deletion of the remaining owned temporary folder, with `blocked by policy` and no further reason. Its inert contents are inventoried in the packet; deletion was not retried.

Evidence: `artifacts/maintenance/harness-edit-evidence-20261014/manifest.json`. `source-changes-final.json` and `final-source/` are authoritative; `source-start.json` predates the self-audit strengthening. The first test log preserves tool-output chunks, while the final test log is the captured command output.

This completes the source evidence-link fix. It does not prove that a model will follow the links or improve its explanation. Broader work remains active: reduce planning and repeated context reads, then qualify useful skill reuse on a distinct task. C1128's one-prompt completion stands, but 975 seconds remains inefficient. Ratings are unchanged.
