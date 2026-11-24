# Live seeded repair qualification and workflow feedback

Source220 is installed and verified in the native app. Native197, guardian171
and routing2.14.0 are unchanged. Codex directly authored the production UI fix.
AR performed only an explicitly seeded isolated qualification; it did not build
its own harness. All older current/progress blocks below are historical.

LIVE-REPAIR-65: bounded live reviewer rejection -> automatic author repair ->
dependent revalidation -> independent approval -> owned main completion PASSED.
One native Chat submission; no external steering or replay. Two rounds, two
distinct unpromoted candidates, one repair, existing 300s task / 1200s workflow
limits. Total 856.589s. The deliberate Boolean bug was a
controlled fault injection, not a newly discovered application defect.

The seed candidate passed all three qualification checks (92 candidate + 6 host
tests), but Grok correctly rejected True acceptance and missing Boolean/integral-
float regression coverage. Codex then prepared the strict integer check and those
tests; fresh validation passed all three checks (95 candidate + 6 host tests).
Grok approved the corrected candidate. The reviewer covered both workers and
correctly deduplicated their identical output hashes. Only the two authorized NEW
fixture files appear in each candidate; neither exists in shared source. No
baseline, promotion, dependency installation, local-model use or OpenRouter spend.

Grok4.6 used the configured xhigh reviewer route: 8 completed model calls,
287.982s total model latency across both reviews. Codex
made 21 completed calls across main, author and validator; its recorded model
identity is configured-default, so no exact Codex model claim is made. All 35
recorded tool calls succeeded. No model/tool failure or repair-round resubmission
was recorded. This is good bounded reviewer evidence, not general reliability.

ASSIGNMENT-READ-213 LIVE VERIFIED: main read all three complete final assignments
and inherited original request using the new API. The audit matched exact saved
workload specs, user request and content hashes. No excluded-history search or
archive refresh. DELIVERY-FEEDBACK-63 LIVE VERIFIED for this trial: final prose
reported the outcome/evidence without claiming its transient delivering snapshot
was current. Canonical delivery became delivered; all four resource counts zero.
Prior history was not rewritten. Broader wording/model reliability is not implied.

Audit: 269 events and 87 referenced
artifacts verified; read-only database snapshot 2.578ms.
No model or qualification replay for post-run inspection. Reuse this evidence and
the already passing trial64; do not repeat either simply to re-establish success.

WORKFLOW-REPAIR-FEEDBACK-220 CLOSED: the UI previously called a round sent for
automatic repair simply Failed. It now says Changes requested only when a later
round is recorded. Actual latest/unrepaired failures retain Failed; saved states,
review evidence, controls and ownership are unchanged. A three-line production
change in orchestration-workflow-panel.js; 24 existing UI checks passed in
0.752s. No extra test suite or model task for this display fix.

Installation 25.171s, exact installed identities verified.
Initial native220 acceptance FAILED because the observer tried Process before
navigating from Home to Chat (Ready 144.965s; full failure
177.831s). Retain that receipt; it is a QA navigation defect, not an
app failure. Corrected observer reused the same running app and PASSED in
24.568s, no page errors, no workflow mutations, resources zero.
No second install, restart or live trial. Native screenshots show Changes requested,
Complete, Agent response saved in Chat, then ordinary idle Chat with empty draft.
The 1.082s Ready observation in the second receipt is a warm observation, NOT a
startup improvement. Original observed startup latency remains unresolved.

QA note: the offline summary helper initially assumed every successful native tool
returned the application-service 'ok' envelope. Repository/catalog tools return
their own payloads. Corrected the helper to require successful events for all tools
and 'ok' for application tools; no production change, test rerun or weaker app check.

Remaining harness priorities: startup/storage latency; remaining interruption and
provider coverage; full graph-export size; unexplained prior interpreter crash;
general reviewer role fit and representative unattended reliability beyond these
bounded fixtures. Seeded live repair is now demonstrated; natural coding repair
and harder recovery combinations are not established by this one trial.
Ratings remain 8/10 capability and 7/10 dependable unattended use (judgments,
not completion percentages). No 10/10, full TQ or four-distro completion claim.
Broader app/creative construction remains deferred.

Presentation backlog: UI-ROUND-NUMBERING-65 — main's saved prose uses zero-based
round numbers while Process displays one-based numbers. Execution agrees, but
user-facing numbering should be made consistent in the later presentation pass.
API-DOC-METRIC-SPACING-219 and the existing wider UI backlog remain open.
Next prioritize measured startup/storage and remaining recovery gaps; retain
passing backend, assignment, live-repair and native evidence without broad reruns.

Evidence directory: artifacts/qa/harness-readiness-20260907.
Primary receipts: native65-qualified-summary.json, native65-analysis.json,
operation-audit-native-seeded65.json,
native-harness-seeded-repair-20260913-65-observed.json,
linux-preflight220.json, install-preflight220.json,
native220-acceptance.json (retained failed observer),
native220-ui-acceptance.json (corrected observer passed).
Screenshots: native219-seeded65-process-opened.png,
native219-seeded65-rounds.png (before), native220-repair-rounds.png (after),
native220-chat.png. All inspected through AR's native WebView, not Chrome.
