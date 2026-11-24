# C1123: a distinct local-worker expense-report task

One natural UI request completed implementation, test repair, independent review
and final delivery without another user prompt. The code passes all eight frozen
tests and the reported usage examples are correct. It still misses the five-minute
target and misdescribes the cause of the earlier failure. Overall explanation
accuracy is therefore not a full pass. Ratings are unchanged.

## Exact work and outcome

Owner `c1123-expenses-lead`, copy `c1123-expenses-copy`, workflow
`c1123-expenses-wf`. Policy 2.91.0, selected workflow-review skill 1.4.0,
discovery 67. Grok low planned and reviewed; the existing dense Qwen27B profile
performed the coding with four available 16K slots and reasoning off. Only one
worker was needed. Sol 6.1 was available but not used. No model/runtime sweep.

The operator supplied a fresh three-file fixture, a minimal natural request and
one six-write/three-test permission through the visible UI. The specification,
tests and acceptance criteria were frozen before startup/model calls. No graph,
tool IDs or correct example answers were supplied in the chat prompt. Full auto
was limited to that message. No grant renewal or operator code change occurred.

Qwen wrote `expenses.py`, ran the tests, repaired the failed comma-only row
validation and ran them once more. Eight tests passed. The initial code skipped
all rows whose fields were empty; the repair skips only a genuinely blank CSV
line. Both test records and both exact writes remain saved. No additional edit
or test was needed after the pass. Final file:
`320e02806510c639ceafceed0faa52664516a1e6ab2cec8f00dd394f4ee5f673`
(1,752 bytes). README and tests are unchanged.

Passing run `run-expenses-impl-2`, record
`0a33ba6c1f2bb66187a28c56a11adb9e109e537741d16bc2a36380e9828978bd`.
Grok approved worker artifact
`40b157676bbae3674c6e42bcf0654f74f9c64a64245107cf1b593ad31c4a7afd`
with exact evidence identity. The normal completion notification delivered the
file location, checks and examples to the chat.

## Accuracy and time

The example correctly adds food 12.50 + 3.25 = 15.75, travel 100.00, total
115.75, three rows. Rendering and ordering agree with the code. However, the
worker says the failed comma-only row had fewer than two fields; it has two
empty fields. The parent calls it a short row. Review does not correct this and
also calls the worker's examples README examples. These are retained model
explanation limitations, not reasons to alter the correct implementation or
rerun its passing tests. Extreme numeric precision and every malformed CSV form
are outside this small fixture's qualification.

Send-start to Run: **238.644 s**. Send-start to saved final answer:
**541.897 s** (9m02s). Terminal observer: 563.873 s from Send-start. Twenty-one
completed exchanges report 641,348 tokens and 488.272 summed model seconds;
summed latency is not wall time. Planning alone used eight calls/432,404 tokens.
This is a different task, not a matched speed comparison. Cold load plan
228.882 s and model load 222.764 s are separate from warm task time.

## UI, audit and cleanup

C1119 now has narrow live confirmation: the grant changed from early pending to
active without manual refresh, then showed 2/6 writes and 2/3 tests during review.
The screenshot stayed at earlier progress despite the saved final answer; C1124
separately reproduces and fixes a pending-frame scroll race. Its later UI-only
restart does not count as another model trial or correction to this answer.

Normal UI shutdown released the source app, browser, Qwen and all four source
broker counters. Resource configuration is unchanged. Export preserves all
13,901 earlier events across 836 streams and verifies 231 new events and 102
artifact bodies. No app build, installed/native qualification, global WSL stop,
unrelated cleanup or learned-skill benefit is claimed.

C167 was wholly read and its incoming reply archived unchanged. FULL237 is
confirmed; exact report/reply/ack identities and two earlier clock/command-shape
corrections are in `audit-custody.json`. The audit accepts the preceding narrow
source corrections while preserving semantic-quality and efficiency limits.

Evidence: `artifacts/maintenance/harness-expense-report-20261014/manifest.json`.
Next: one bounded, explicitly assisted report-only correction through normal UI,
with the passing source/tests and original accepted history preserved. No further
calendar or expense implementation replay.
