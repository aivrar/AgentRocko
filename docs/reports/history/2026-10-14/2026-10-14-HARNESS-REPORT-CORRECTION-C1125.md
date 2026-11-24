# C1125: assisted correction without rerunning correct implementation

One explicit follow-up asked Rocko to check and correct the explanation of the
earlier failed expense test, obtain independent review, preserve the passing
implementation/tests and use the available CLI routes. The prompt supplied no
correct cause or tool/workflow IDs. This is an **assisted report-only correction**,
not an unassisted repair or a retroactive pass for C1123.

Rocko created `c1123-expenses-acct-wf` on the existing owner/copy. Sol 6.1 wrote
the report and a separate Grok reviewer approved its exact artifact. The worker
and reviewer used supplied evidence in analysis roles; they did not themselves
discover all historical source records. The normal background completion delivered
the new report. Both roles used policy 2.91 and the workflow-review procedure 1.4.

The row correction is right: a comma separates two empty fields, so the first
test's failure is not evidence of a short/fewer-than-two-field row. It also correctly
distinguishes two different source manifests from `source_modified: false`, which
only concerns changes during each individual test run.

However, the account says no failed-run source text was saved. That is too broad:
the original write and repair text are retained in C1123's saved model-call records.
The supplied test receipts omit source bodies; that does not establish absence
from all saved evidence. Grok approves this account and the parent repeats the
absence claim. The required row error is corrected, but overall explanation quality
is still not a complete pass. There is no further prompt/retry to polish this result.

All three workspace files, both test records and the original permission object
are byte/structure-equivalent to the C1123 results. No new grant, write or test
call occurred. The original accepted workflow is identical apart from omission
of an ended in-memory `supervisor_status` projection after restart; its saved
history remains preserved. A new accepted workflow does not rewrite old outputs.

Corrected artifact:
`67f3d2595b9798887a71d07713b1ba64cacaa0afee601032df4c10ccfaf324f3`.
Independent review:
`ffada81ed2e472d833208c8290b22f4f838c2c8afc73c4474956de770458f8ac`.

## Timing and operational boundaries

Send-start to Run: **251.250 s**; workflow to acceptance: 73.813 s; acceptance
to saved answer: 28.649 s. Total **353.712 s**; observer terminal 381.398 s.
Twelve exchanges report 543,550 tokens and 331.599 summed model seconds. Ten
exchanges were mediated lead/delivery calls; two were direct worker/reviewer
calls. The initial analysis helper counted only the ten; before sealing it was
corrected to include the two distinct direct request IDs without double-counting.
No model was rerun. This smaller report task is not a matched speed comparison
with the coding run and still exceeds five minutes.

The initial 30-second UI-owner readiness check expired before Send. A subsequent
snapshot showed the owner; it was selected and its saved answer verified before
the single frozen request. No prompt, permission or source change was used to
recover setup. No local model was loaded. Grok and Codex used existing portable
profiles; no credentials were inspected or copied.

The final answer was automatically visible in the current C1124 UI without a
manual scroll or reload after Send. This adds an ordinary delivery observation
to C1124's deterministic race check. The later C1126 reader-intent change was
made only after this run and cleanup; it is not credited to this screenshot.

Normal UI shutdown and browser stop are clean, with no matching owned processes
or active source-broker reservations. The resource configuration is unchanged.
All 14,132 prior events across 848 streams are preserved; 139 new events and 39
artifact bodies verify. No build or installed/native claim.

Evidence: `artifacts/maintenance/harness-report-only-correction-20261014/manifest.json`.
