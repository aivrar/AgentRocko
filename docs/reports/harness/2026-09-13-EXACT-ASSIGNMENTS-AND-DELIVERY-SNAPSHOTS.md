# Exact assignments, delivery snapshots and API documentation — source219

Source219 is installed and native-accepted; native197, guardian171 and routing2.14.0
remain current. All production harness changes were directly authored by Codex.
No live model calls, candidate builds or trial replays were started this slice.
Older CURRENT blocks below are historical.

ASSIGNMENT-READ-213 CLOSED: new action=assignment returns one exact saved assignment
and inherited original user request as paged JSON. It reads the existing verified
operation plan/task artifacts, with owner read_content checks before content reads
and again before return. Corrupt content is rejected. Limit1–16000 characters,
default8000; full-document SHA-256, source-plan artifact and exact next_read are
provided. Legacy/manual work without a bound user request returns null original_request.
Authorized operation reads include up to8 assignment links plus an omitted count;
metadata-only readers receive none. No archive refresh/index, operation mutation or
effect authority is added. Internal plan verification reuses one snapshot and events.

Native218 reconstructed all3 retained trial64 assignments and inherited requests,
matching the audited create_workflow and user-message bytes/hashes. Each needed2
pages at4000 characters. The workflow stayed accepted/delivered; no model replay or
archive refresh. Source219 reuses that unchanged backend proof.

DELIVERY-FEEDBACK-63 PARTIAL: workflow reads now include delivery_observation with
snapshot state/revision/time and reporting guidance. A completion turn remains
delivering until its response is saved. Tool/history guidance directs exact
assignment reads and reporting the work outcome instead of transient delivery as
current final prose. Canonical state, existing live Process feedback and historical
messages remain intact. No early delivered write, model retry or timeout increase.
Tests verify a delivering snapshot does not advance state; native reads verify
delivered. Live model adherence to wording remains OPEN for the next useful task.

API-ACTION-DISCOVERY-213 CLOSED: assignment plus existing output_evidence,
workflow_builds and chat_work_activity appear in OpenAPI. Examples, manifest and
workflow schema were regenerated together; workflow field rules remain unchanged.
API-EXAMPLE-SCHEMA-218 CLOSED: UI expected string "1.0.0" while canonical examples
require integer1. The UI now matches the contract; regression reads the real
catalog/schema and rejects wrong versions and overflow without widening bounds.
API-DOC-FILTER-REENTRY-219 CLOSED: Enter redrew the filter, removal triggered change
during DOM replacement, and a duplicate redraw raised replaceWith errors. A simple
unchanged-value guard prevents the duplicate. Native219 exercised changed Enter,
changed-query blur, repeated filtering and unchanged Enter; the unchanged input
remained connected. Assignment API example expanded and screenshot captured.

Validation:172 backend +5 API-client checks passed for217 in46.296s.218's UI fix
passed6 checks in3.832s;219's API-client checks passed in4.070s. The actual filter
regression was checked in the native app; backend tests were reused for UI-only
changes. No extra threads. Failed213–215 test-setup assumptions and216 stale
generated files are retained. Source217 installed, but full native acceptance
FAILED at Documentation (Ready211.030s/full283.655s).218 installed and passed all
assignment/data/example checks, but full acceptance FAILED on two filter DOM
errors (Ready113.520s/full155.031s). Both failures and screenshots remain saved.

Source219 installation and exact installed identities passed; packaging
24.358s (excluding pre-install verification). Native219 PASSED:
Ready109.589s, full139.153s, no page errors, all4 resource
counts zero. The previous documentation filter was restored and Chat left idle.
These timings are individual operational observations, not controlled benchmarks.

Remaining harness gaps: startup/storage latency, general reviewer fit, live
repair-cycle and remaining interruption/provider evidence, live delivery wording,
full graph-export size, original unexplained interpreter crash. Broader app and
creative work remain deferred. API-DOC-METRIC-SPACING-219 is a newly noted cosmetic
UI backlog item: Documentation summary values and adjacent labels touch at wide
layout. Keep it in the later UI pass; it is not a harness-readiness blocker.
Ratings remain8/10 capability,7/10 dependable unattended use, not percentages.
No10/10/full TQ/four-distro completion claim. Next prioritize unattended repair/
recovery evidence and combine the next useful live task with assignment/delivery
behavior checks. Reuse passing evidence; do not repeat trial64 or broad suites.

Evidence directory: artifacts/qa/harness-readiness-20260907.
Receipts: linux-preflight217.json/xml, linux-preflight218.json, linux-preflight219.json,
install-preflight219.json, native218-reporting-proof.json, native219-reporting-proof.json,
native219-acceptance.json. Final screenshots: native219-assignment-api.png,
native219-chat.png. Retained failed acceptances: native217-acceptance.json,
native218-acceptance.json; documentation screenshots accompany them.
