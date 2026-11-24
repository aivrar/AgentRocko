# C1001: local reviewer result and truthful chat admission

Qwen dense 27B independently rejected both planted cache-note errors after the
C999 transport fix. It read the actual source, correctly identified expiry at
equality and the absence of TTL renewal, and produced two valid strict review
records. Grok automatically delivered the final rejection with source references.
This is a bounded local reviewer pass, not general reviewer qualification.

Efficiency did not pass: the lead created a redundant Sol reuse-marker assignment
and one repair round, so unchanged work was reviewed twice. The original 302-byte
note stayed unchanged, but Sol was called. The review's formal evidence hash is
the 20-byte dependency marker; the summary explicitly identifies the original
note and source. The final delivered answer discloses this distinction. The first
queued reply overstated that Qwen was the only new assignment. Neither redundant
work nor that claim is credited as autonomous efficiency.

A separate ordinary local-lead request failed before inference because Grok's
completion held the foreground allocation. One fresh retry after release made
eight local model calls but never reached the target files. It guessed the capsule
ID as the copy ID, searched unrelated inventory/memory, and ended with literal
tool markup. The UI turn completed, but the useful-answer gate failed. Workers
already receive their copy ID; direct chat does not. That is the next focused gap.

Source diagnostic fix: denied foreground admission now carries the existing typed
resource_not_admitted error. API and activity UI explain that this model step did
not start and advise checking capacity and saved activity. Resource budgets,
permissions, queues and exact request replay are unchanged; there is no automatic
retry or reservation enlargement. Raw internal denial details are not exposed.

Verification: two new tests failed before the fix. The related run passed 89 cases
and failed one incorrect replay exception expectation. After correcting that test
expectation, both new tests pass: 90 distinct Python cases across these runs, not
91. Seventeen UI tests pass. Production bytes were unchanged between the two
Python runs. Unchanged source line endings are preserved. C88 independently found
no blocking C999/C1000 source defects; its scope was selected files, not this live
outcome.

Evidence: s6-review-retry-export is an incremental consistent database export:
3,952 prior events retained as exact prefixes, 288 new events, 92 new blobs and
no unresolved artifact references. s6-review-qualification.json records per-stream
provider counts/tokens/latency and exact review hashes. Setup errors are retained:
two checkbox automation timeouts retired their browser sessions; a premature
readiness check led to a second load request that AR refused before starting a
child. The original load became ready. No second local model or app build ran.

Current source UI runs C999; this diagnostic change is source-tested only. The app
and Qwen remain ready for the next controlled test. Final shutdown is not claimed.
The broader operation continues: direct-local usefulness, live steering/Stop,
research recovery, optional held-out skill benefit and final ratings remain open.

References:
- artifacts/maintenance/harness-swarms-20261012/s6-review-retry-export/
- artifacts/maintenance/harness-swarms-20261012/s6-review-qualification.json
- artifacts/maintenance/harness-swarms-20261012/chat-admission/
- artifacts/maintenance/harness-swarms-20261012/chat-admission-checked.txt
- artifacts/maintenance/harness-swarms-20261012/chat-admission-ui-final.txt
- artifacts/maintenance/harness-swarms-20261012/operator-ui-roles-r2/s6-review-retry-delivered-transcript.json
