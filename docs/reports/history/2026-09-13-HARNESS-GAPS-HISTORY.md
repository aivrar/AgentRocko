<!-- audit237-progress:start -->
CURRENT AUDIT: source236/native197/guardian171 remain installed. No production
changes, restart, model calls or AR self-build during this audit. Existing 52.118s
cold-launch result remains the accepted baseline. Ratings unchanged.

OPEN A237-01 (P1): installed native-host source differs from native197's receipt on
11 files; current native workspace matches all35 receipt files. Qualified Python/UI
source matches installation. Reconcile cross-component source provenance; default
self-build source coverage omits the native host, so keep that boundary explicit.
OPEN A237-02/03 (P1): telemetry at sequence517971,945471488 bytes, with1M-event/2GiB
bounds, lacks searchable rollover; routine synchronous read audits add growth and
latency. Preserve evidence and define lifecycle/pressure behavior before more tuning.
OPEN A237-04/05 (P1/P2): graph full-journal verification and capsule/event bounds,
plus per-blob-only artifact limits, need an explicit retained-state lifecycle.
OPEN A237-06/07 (P2): CLI update discovery blocks every startup; no freshness gate.
Python>=3.10 package metadata conflicts with3.11+ facilities and qualified3.14 runtime.
OPEN A237-08/09 (P1 process): reduce copied QA/install cycles, time source preparation
too, and keep a concise current index instead of repeating large historical blocks.
Use explicit UTF-8; confirmed reference-file encoding damage is documented.

Positive evidence: installed Python/UI identity matches; no F821/F822/F823 static
findings; bounded concurrent scheduler and non-overlapping/hidden-view-aware UI
polling remain. A suspected PERSIST/DELETE maintenance mismatch was disproved in
a disposable fixture and is not an open issue. Audit mapped392 files/290357 lines
and checked1719 manifest entries; it is not a manual review of every source line.
Recommended next: coherent baseline/current issue index, telemetry lifecycle and
audit pressure, then one integrated installation and scoped coding acceptance.
Details and closure checks: [docs/reports/audits/2026-09-13-CODEBASE-AND-COMPLETION-AUDIT.md](../audits/2026-09-13-CODEBASE-AND-COMPLETION-AUDIT.md).
<!-- audit237-progress:end -->

<!-- cold236-progress:start -->
CURRENT: source236 installed, identity-verified and accepted in a full native
cold launch after confirmed distro stop. This slice addressed cold-start latency
only. Direct Codex repair; no AR self-build or model calls. Older current blocks
below are historical. Native197, guardian171, routing2.14.0 and portable E: retained.

CLOSED observed COLD-RESOURCE-INTEGRITY-236 stall and COLD-GRAPH-FRAGMENTATION-236:
the15.2MB resource database had1080 extents and76.3MB harness history had2648.
An offline same-filesystem rewrite consolidated each into1 extent, with exact
SHA-256 equality, full SQLite integrity verification and original rollback copies
retained as .before-cold236. Normal supervisor lock held; open handles and sidecars
refused; files/backup directory entries synced. No schema/history change or pruning.
Startup's resource-configuration connection now has a32MiB local SQLite page cache,
released on close. Full integrity_check and synchronous durability remain unchanged.
All14 focused configuration checks passed, including corruption rejection, preserved
receipts/fencing, live-ownership rejection, rollback and connection-local caching.

MEASURED: native236 launch-to-Ready52.118s, versus approximately112–154s in earlier
successful launches. Resource integrity109.361s in the retained235 stall ->1.214s;
orchestration restoration25.899s in234 ->3.287s, master graph19.821s ->1.645s,
directory5.677s ->1.342s. First settings2.277s and first status5.508s both succeeded
within unchanged budgets. Install22.234s. No view reload, injected fault or manual
request retry for this acceptance. Final Ready, empty Chat, no page errors, all4
resource counts0; native screenshot inspected. One subsequent automatic status
poll completed in0.350s with0 directory continuation requests and150 selector
options retained. No extra HTTP requests or test hooks were added by that observer.

CORRECTION: retained235 bootstrap stages prove a110.805s resource-configuration
stall before the service started; its old about:blank failed acceptance cannot be
attributed solely to QA interception. Preserve the failed evidence. Isolated
cache/read-ahead measurements are not app cold-start timing; no production
read-ahead workaround was added after identifying actual file fragmentation.

COLD-STATE-AUDIT-DEADLINE-223: measured cold-read headroom is substantially improved
and the observed initial settings/status failure did not recur in236. Total startup
is still about52s here, including portable runtime/guardian/package verification,
service setup and audited UI reads. This is one measured full application launch,
not a Windows reboot/cold-host-cache guarantee or universal latency bound. Existing
timings expose future regression; database growth can fragment files again. No
recurring auto-consolidation, large observability-db rewrite, deadline increase,
global disk/OS tuning, C: move or weakened validation. Other harness/app gaps were
not worked this slice; existing8/10 capability,7/10 unattended judgments unchanged.
Details: [docs/reports/runtime/2026-09-13-COLD-START-LATENCY.md](../runtime/2026-09-13-COLD-START-LATENCY.md).
<!-- cold236-progress:end -->

<!-- settings235-progress:start -->
CURRENT: source235 is installed, identity-verified and native-accepted with one
controlled initial-settings timeout. Older current blocks below are historical.
Direct Codex harness work; no AR self-build or new model calls. Portable E:
runtime, native197, guardian171 and routing2.14.0 preserved.

CLOSED STARTUP-SETTINGS-RECOVERY-CONTENTION-235: native234 failed acceptance after
the single settings retry reached5.006s while its starting audit waited2.107s
behind background reads. Source235 reserves that existing recovery interval for
settings; discovery and graph pagination start only after the retry settles.
No extra retry or deadline increase. Final59 UI checks cover success, exhausted
recovery, suspension, disposal and directory reuse. Native235 deliberately delayed
one initial settings read until its own client budget expired; the real automatic recovery then completed in
0.833s. Passive timing verifies discovery and initial
directory pages started after recovery. This is labeled fault injection, not a
natural cold-start speed claim. Failed native234 remains preserved.

CLOSED DIRECTORY-REPEAT-PAGING-233/234: a fresh authorized first page supplies the
graph identity, revision and journal hash. A completed bounded directory is reused
only when all match. Missing hash, unhealthy/omitted data, failed/incomplete reads
or mixed graph versions prevent reuse. Older adapters without the optional hash
keep normal pagination (failed233 exposed that compatibility case;234 fixed it).
Source234:19 Python/57 UI checks passed. Native235 observed
1 normal status poll(s) with0
continuation requests and150 selector options retained,
versus3 repeated continuation requests per unchanged poll observed in232.
No explicit refresh or model call was used for this check.

Also CLOSED: automatic graph checkpoints231, managed CLI admission230 and initial
status/discovery ordering232. Native graph restore verified all2022 journal events
for the unchanged258-agent/revision2021 graph and replayed0 graph changes. Missing
or corrupt checkpoint artifacts fall back to full verified replay; optional archive
failure does not undo committed graph commands. Exact integer-prefix validation
prevents False==0 from weakening revision checks. No history trimming, permission
expansion or process ownership reactivation. Saved3.8MiB fixture restored identically
in0.639s versus1.275s full reconstruction; isolated live startup speedup is not proven.
Managed Windows.exe CLI routes fail before prompt/process creation; native Linux
routes retain containment. Source22936 Python/15 UI,23110 checkpoint and23016
admission/resource checks are retained evidence, not disjoint test totals.

The initial235 helper was blocked on about:blank with0 injected faults; its failed
receipt is preserved. Final235 acceptance below uses a native-view reload with
a one-shot fetch fault, removed afterward; no runtime restart or natural cold-
startup pass is claimed. Final235 install35.615s. Controlled view Ready10.416s,
acceptance15.573s; first status0.216s under15s.
Ready was rechecked before the final screenshot and during the automatic-poll check.
Empty Chat, no page errors, all four resource counts0. Screenshots inspected.
Final cleanup reloaded the native view in16.063s, verified native fetch
and no test hooks, and confirmed Ready/empty Chat/all four resource counts0 again.
The first preload attempt did not inject its script; explicitly enabling the CDP
Page domain fixed the QA setup. That failed receipt remains beside the accepted
native235-acceptance-recovery2.json. A requestfinished listener also missed finite
SSE completion; explicit Network request starts plus passive resource timings
verified the normal poll in8.101s. These were QA instrumentation
limitations, not additional application defects or reasons to rebuild the harness.
Native232 had a later unavailable screenshot after initial Ready; separate automatic
recovery was verified and QA now checks final Ready. That evidence is retained too.

STILL OPEN: overall cold startup/live-update latency (COLD-STATE-AUDIT-DEADLINE-223),
the historical interpreter crash without a reproduced cause, and broader unattended
model reliability. A successful controlled launch does not close general cold-start
reliability. Source232 master-capsule stage19.066s and due CLI update check15.384s
show remaining startup cost. Current installed fatal log had no new trace when
inspected. Existing Linux containment170 and coding trials64/65 remain bounded
evidence; no model trial reruns. Legacy unowned/external Windows recovery remains
unsupported: admission safety does not add arbitrary host-process recovery. Full
runtime backup and full four-distro completion are not claimed. Ratings unchanged:
8/10 capability,7/10 dependable unattended. No speculative crash/storage workaround,
deadline inflation, C: move, weakened audit or10/10 claim.
Details: [docs/reports/harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md](../harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md).
<!-- settings235-progress:end -->
<!-- directory233-progress:start -->
CURRENT: source232 remains installed and accepted with separately verified recovery
from a transient post-Ready unavailable state. Candidate234 is being qualified. Source233 exposed adapter snapshots without
a journal hash: optional missing hashes now retain normal pagination and
never authorize reuse. The failed233 receipt is preserved.
DIRECTORY-REPEAT-PAGING-233 FOUND/IMPLEMENTED: passive native timing showed3 graph
continuation requests on each unchanged status poll. Reuse the already complete,
bounded directory only after a fresh authorized first page proves the same graph
identity, revision and canonical journal hash. Changed/missing hash, unhealthy or
omitted data, failed pagination, mixed graph versions and incomplete lists invalidate
reuse. No timers, unbounded cache, durable authority cache or permission changes.
This removes repeated directory reads/audits; first load still reads all pages.
Native232 final screenshot's unavailable state was real, then automatically
recovered without request replay. Preserve the evidence and keep cold live-update
latency OPEN. Tighten future QA to recheck Ready before final screenshot.
All model/provider trial evidence remains reused; no AR self-build or model calls.
Ratings unchanged8/10 capability,7/10 dependable unattended. Portable E: intact.
Details: [docs/reports/harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md](../harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md).
<!-- directory233-progress:end -->
<!-- checkpoint232-progress:start -->
CURRENT: source232 is installed, identity-verified and native-accepted. Older
current blocks below are historical. Direct Codex harness work; no AR self-build
or new model calls. Portable E: runtime, native197, guardian171 and routing2.14.0.

CLOSED GRAPH-AUTOMATIC-CHECKPOINT-231: automatic bounded graph checkpoints every128
revisions and at populated startup. Native Evidence verified restoration at graph
revision2021: all2022 journal events checked,0 graph changes replayed. The live
258-agent graph was unchanged by checkpoint creation. Missing/corrupt archives
fall back to full verified replay; optional archive failure cannot undo a committed
graph command. No history trimming, permission expansion or process reactivation.
Final strict integer-prefix validation prevents False==0 from weakening revision
checks. Source229:36 Python/15 UI checks; final231:10 checkpoint checks. Saved
3.8MiB fixture:1.275s full reconstruction versus0.639s checkpoint restore, identical
graph hash. Live cold startup improvement from checkpoint alone is NOT proven.

CLOSED MANAGED-CLI-RECOVERY-ADMISSION-230: unsupported managed Windows.exe CLI
routes fail before prompt/process creation. Native Linux CLI routes remain
supported;16 focused admission/resource checks passed. This closes unsafe admission,
not arbitrary Windows-child or legacy unowned-PID recovery. Those are explicit
unsupported boundaries; never guess process ownership or silently replay work.

CLOSED STARTUP-DISCOVERY-CONTENTION-232: source231 showed first status-audit lock
wait1.219s while initial discovery overlapped it. Discovery now starts once after
the first bounded status request succeeds OR fails. Failure, suspension, disposal,
repeated readiness and existing settings recovery passed46 focused UI checks.
Native232 passive browser timing confirms order: first status ended at
19.312s from navigation; discovery began at19.316s.
No added timer, duplicate refresh, audit loss or deadline inflation.

Install232 25.523s. Native Ready126.663s;
full acceptance151.308s. First status13.036s
with its unchanged15s limit. Empty Chat, no page errors, all four resource counts0.
Screenshot review found a later transient unavailable state despite initial Ready;
automatic recovery was separately verified in native232-settled.json, with an empty
draft and a recovered screenshot. The original screenshot/receipt are retained.
Initial Ready alone is insufficient for final UI acceptance; subsequent helpers
must check Ready again immediately before their final screenshot.
Native231 checkpoint Evidence screenshot was inspected; no duplicate checkpoint
UI/model trial was needed for the subsequent app-start ordering-only change.

OPEN COLD-STATE-AUDIT-DEADLINE-223: avoidable discovery competition is fixed, but
overall cold startup/storage performance remains limited. Source231's master-
capsule stage was19.450s even with restored checkpoints. Preserve all journal
verification and durable audits; do not hide the remaining storage cost by raising
deadlines, moving runtime to C:, or adding speculative caches/background writers.
Historical interpreter crash: no new fatal trace in the current installed capture
at this slice's inspection; no reproduced cause, therefore no root-cause fix claimed.
Broader unattended model reliability: trials64/65 and existing provider qualification
remain bounded evidence, not a universal guarantee. Unsupported recovery and full
runtime backup are capability boundaries, not falsely completed port features.
Ratings remain8/10 capability,7/10 dependable unattended; no10/10/full-port claim.
Details: [docs/reports/harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md](../harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md).
<!-- checkpoint232-progress:end -->
<!-- checkpoint231-progress:start -->
CURRENT: source227 remains installed and native-accepted. Combined candidate231
is being qualified for the next normal install; older current blocks are history.
Codex authored these harness changes directly. No AR self-build or model calls.

GRAPH-AUTOMATIC-CHECKPOINT-231 IMPLEMENTED, installation pending: automatically
capture every128 graph revisions and on populated-graph startup. Immutable bounded
archives are anchored in the canonical journal. Restoration still verifies every
journal event and its chain; only graph reconstruction before the checkpoint is
skipped. Missing/corrupt checkpoint artifacts fall back to full verified replay.
No event trimming, process ownership restoration, background timer or permission
expansion. Evidence shows restore method, checkpoint state, and replay counts.
Source229:36 Python and15 UI checks passed. Saved isolated3.8MiB/252-agent graph
restored identically:1.275s full reconstruction vs0.639s checkpoint restore;
all2010 events verified,0 graph changes replayed. This is fixture evidence, not
an isolated live startup speed claim. Source228 had a QA helper idempotence mistake,
corrected in229; frozen failed evidence is retained. Final review found Python's
False==0 could weaken checkpoint prefix revision validation;231 enforces exact
integer types and adds a malformed-journal regression. Qualification pending.

MANAGED-CLI-RECOVERY-ADMISSION-230 IMPLEMENTED, installation pending: managed
Windows.exe CLI routes now fail before prompt/process creation with a clear
unsupported_process_recovery error. Existing Linux CLI routes remain supported.
All16 admission/resource checks passed in3.597s with no surviving test threads.
This prevents admitting a route the harness cannot reclaim after a crash; it does
not implement arbitrary Windows-child recovery or claim legacy unowned PIDs.

Remaining: native installation/verification of these changes; cold startup audit
latency; legacy unowned/external Windows recovery boundary; historical interpreter
crash without a reproduced cause; broader unattended model reliability. Existing
fault capture, Linux containment170 and live coding trials64/65 remain evidence;
do not rerun unchanged model trials. Full runtime backup remains a separate
capability boundary, not an added acceptance condition. Portable E: runtime intact.
Ratings remain8/10 capability,7/10 dependable unattended; no10/10/full-port claim.
Details: [docs/reports/harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md](../harness/2026-09-13-VERIFIED-GRAPH-CHECKPOINTS.md).
<!-- checkpoint231-progress:end -->
<!-- archive227-progress:start -->
CURRENT Source227 is installed, identity-verified and native-accepted. Older current blocks below are historical.
Source226 passed native acceptance after recovery (Ready180.671s, total204.932s),
empty Chat, no page errors, all four resource counts zero. Journal retention did
NOT fix the first15s Product State timeout. Keep COLD-STATE-AUDIT-DEADLINE-223 OPEN.

STARTUP-DUPLICATE-TIMEOUT-227 CLOSED (focused regression passed): the UI immediately repeated a timed-out
initial settings read while its server audit was still completing. Two rejection
audits took11.912s/14.620s, with5.927s/7.934s writer lock waits. Source227 defers this
read to the existing single recovery after Product State readiness. No deadline
increase, audit drop or migration replay. Focused checks:1 API +58 UI passed.

ARCHIVE-AVAILABILITY-227 CLOSED (native UI verified): the live user's graph save correctly received
403 because some private historical agents are not readable. Directory metadata
now reports full-content availability, and Evidence disables Save with an inline
explanation. Authorization is rechecked server-side; no permission grants changed.
Successful archive/verify/offline restore above2MiB is qualified on the saved3.8MiB
isolated graph, not falsely claimed as a successful restricted live UI export.
Graph data snapshots preserve checkpoint references; they are not full runtime
backups and never reactivate work or process ownership.

Remaining: startup/storage performance, automatic graph
checkpoint activation, unsupported legacy unowned/external Windows recovery,
unreproduced historical interpreter crash, broader unattended model reliability.
Existing crash-log capture, Linux recovery170 and live trials64/65 remain valid
bounded evidence. No new model trial or AR self-build. Portable E: runtime intact.
Final source227 evidence: first settings read succeeded in 4.309s; first Product
State refresh succeeded in 14.119s with its existing 15s deadline. Ready 112.643s,
full acceptance 135.605s, empty Chat, no page errors, all four resource counts zero.
First refresh headroom is only 0.881s, so cold startup reliability/performance is
still OPEN. The initial settings read succeeded; the removed timeout fallback
branch is verified by regression, not falsely claimed as exercised in this launch.
No isolated speedup attribution is made between these different cold starts.
Native Evidence permission check passed in 9.463s: disabled Save with explanation,
zero archive POSTs, no page errors; screenshot visually inspected; returned to Chat.
The new archive interface itself never alters permissions or starts work.

No new code defect/reproduction explains the historical interpreter crash. Keep
its existing diagnostic capture and recovery evidence; do not invent a root-cause
fix. Full runtime backup is a separate capability boundary, not a new required
acceptance criterion added by this slice. Automatic graph checkpoint activation
remains unimplemented; normal verified event replay remains the active authority.
Ratings unchanged: 8/10 capability, 7/10 dependable unattended.
Details: [docs/reports/harness/2026-09-13-GRAPH-ARCHIVES-AND-JOURNAL.md](../harness/2026-09-13-GRAPH-ARCHIVES-AND-JOURNAL.md).
<!-- archive227-progress:end -->
<!-- archive226-progress:start -->
CURRENT Source226 is installed and identity-verified (35.440s normal install over223).
Native verification is running. Codex authored the harness directly; no AR self-build
or model calls. Portable E: runtime preserved.

Graph snapshot save/verify/offline data restore is now implemented above 2 MiB,
using bounded immutable chunks and canonical hashes. Added the authorized
archive_graph API action and native Evidence > Save graph with inline feedback.
Cancellation/deadline checks stop before publishing an incomplete manifest.
Source224 journal checks: 34 passed. Final source226 archive/API checks: 15 passed;
unchanged UI checks225: 15 passed. No surviving test threads. Saved 3,794,416-byte,
252-agent graph archived/verified/restored exactly in 2.156s; no live task replay.

COLD-STATE-AUDIT-DEADLINE-223 remains OPEN until native measurements are captured.
The retained SQLite rollback journal has only a modest isolated fixture gain so
far. No deadline inflation, WAL, persistent writer or weakened audit durability.

Full runtime backup/automatic graph checkpoint activation remain OPEN and distinct
from the now-implemented graph data restore and existing conversation checkpoints.
Legacy unowned/external Windows process recovery remains unsupported and fail-closed.
Historical Python crash has installed fault-stack capture but no reproduced root
cause; broader model reliability remains bounded evidence, not a 10/10 guarantee.
Ratings unchanged: 8/10 capability, 7/10 dependable unattended.
Details: [docs/reports/harness/2026-09-13-GRAPH-ARCHIVES-AND-JOURNAL.md](../harness/2026-09-13-GRAPH-ARCHIVES-AND-JOURNAL.md).
<!-- archive226-progress:end -->
<!-- graph223-progress:start -->
CURRENT Source223 is installed, identity-verified and native-accepted. Older current
blocks below are historical. Codex authored the harness repair directly; no AR
self-build or model calls. Native197, guardian171 and routing2.14.0 remain.

GRAPH-SNAPSHOT-SIZE-203 PARTIALLY CLOSED: valid graphs above 2 MiB now hash through
normal sha256() and export through iter_json() in coalesced chunks <=64 KiB.
Existing canonical bytes/digests, graph validation and small-document limits stay
intact. No full encoded-document allocation for hashing. 27 focused tests passed
in 2.00s (3.553s runner), no surviving threads. Saved isolated 252-capsule /
2,009-revision graph exported 3,794,416 bytes in 58 chunks, 0.134s, exact prior
hash and snapshot round trip preserved; complete fixture check 3.804s. Live history
was not changed. User-facing bounded archive/restore and checkpoint integration
remain OPEN; this is the core serialization/hash fix, not their completion.

Install 75.524s; native acceptance 158.101s, Ready
135.403s. Idle Chat, empty draft, no page errors, all four resource
counts zero. Screenshot inspected. Reused unchanged round-feedback evidence222;
no trial64/65 or provider test replay. Portable E: runtime preserved.

Startup/storage remains OPEN. Warm native 25-row Product State collection took
21.271ms (operations17.719ms, artifacts2.908ms, graph0.642ms), within a 1.550s
request. It does not explain cold startup or justify a broad projection rewrite.
Two explicit reads: first QA parser used wrong collection key; passive SSE body
capture was also unavailable through CDP. Both helper limitations are recorded,
not classified as app failures. No production instrumentation or new cache.

COLD-STATE-AUDIT-DEADLINE-223 OPEN: initial browser state refresh reached 15.009s
and its 15s limit. The server recorded initial collection/emission completion at
13.085s followed by 3.871s completion-audit delivery, including 3.058s SQLite commit.
Start audit took 2.401s. A later 1.839s refresh recovered Ready. Native acceptance
therefore passed after existing recovery, not a successful first refresh. Preserve
the cold-product receipt; fix commit cost without weakening durability or claiming
the graph serialization change improves startup. No deadline inflation or replay.

Remaining: startup/storage, bounded archive/restore/checkpoints, unsupported recovery
boundaries, historical interpreter crash, representative unattended reliability.
Ratings remain 8/10 capability and 7/10 dependable unattended, not percentages.
Details/evidence: [docs/reports/harness/2026-09-13-BOUNDED-GRAPH-EXPORT.md](../harness/2026-09-13-BOUNDED-GRAPH-EXPORT.md).
<!-- graph223-progress:end -->
<!-- provider222-progress:start -->
CURRENT Source222 is installed and native-accepted; source220's current block below
is historical. Direct Codex harness repair, no AR self-build or model trial.
HTTP-ERROR-BODY-222 CLOSED: known HTTP failures no longer wait for an unused body
and become misleading timeouts. Source221 reproduced the bug with a real socket;
source222 passed 125 focused checks, including six stalled-body cases covering
401/429/503 and both stream modes. Retry bounds, deadline/cancellation, ownership
and durability remain intact. No paid calls, live task replay or broad test suite.
Install 24.780s, installed identity verified. Native acceptance
177.874s; Ready observed 129.209s. No page errors,
empty Chat draft, all four resource counts zero. Trial65 saved repair feedback
verified without rerunning its workflow. Screenshots and failed red test retained.

Startup/storage remains OPEN. Source220 listener 101.346s after launch,
master-capsule restoration 22.891s, Ready 144.965s. Source222 captures native
browser request timings and saved server milestones during this required restart.
No startup speedup is attributed to the provider fix. Keep full graph-export size,
unsupported recovery boundaries, historical interpreter crash, and broader
unattended reliability open. Existing Linux CLI crash/launch-gate/detached-child
recovery qualification170 is reused. No unsafe replay or integrity shortcuts.
Ratings unchanged: 8/10 capability, 7/10 dependable unattended, not percentages.
Details/evidence: [docs/reports/runtime/2026-09-13-PROVIDER-FAILURE-STATUS-AND-STARTUP.md](../runtime/2026-09-13-PROVIDER-FAILURE-STATUS-AND-STARTUP.md).
<!-- provider222-progress:end -->

<!-- seeded65-ui220-current:start -->
CURRENT Source220 is installed and verified in the native app. Native197, guardian171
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
Details: docs/reports/harness/2026-09-13-LIVE-SEEDED-REPAIR-AND-ROUND-FEEDBACK.md.
<!-- seeded65-ui220-current:end -->

<!-- seeded65-progress:start -->
CURRENT source219 remains installed and native-accepted. One NEW controlled
fault-injection trial65 was submitted ONCE via native Chat. No production changes.
Request: chat-bef417c3-d76d-408c-bcfb-aedd9d69c29b.
Codex author and validator -> independent Grok4.6 xhigh reviewer -> automatic
author repair and dependent revalidation -> owned main completion. Two new fixture
files only, at most two unpromoted candidates and one repair, existing 300s task /
1200s workflow bounds. Round0 deliberately uses isinstance(value, int), accepting
True; incomplete seed tests pass. Final acceptance requires Boolean rejection.
This is an explicit synthetic defect, never evidence of a discovered app bug.
No replay of trial64 or rejected subtitle work, no baseline, downloads or promotion.
Observe the native app at 30s intervals; no external steering. Combine this trial
with live exact-assignment reads and delivery-wording checks. No readiness increase
until evidence is captured. Remaining issues in the following source219 entry apply.

WORKFLOW-REPAIR-FEEDBACK-220: native trial65 showed Round 1: Failed while the
automatic repair round was running. Source220 changes that round label to
Changes requested ONLY when a later round is recorded. Latest/unrepaired failures
retain Failed. This is display-only; saved states, review evidence and controls
are unchanged. Directly authored UI correction, qualification and installation
pending. The live trial remains on installed219 and must finish before restart.
Evidence: native219-seeded65-rounds.json/png. No new model trial for the UI fix.
<!-- seeded65-progress:end -->

<!-- reporting219-current:start -->
CURRENT Source219 is installed and native-accepted; native197, guardian171 and routing2.14.0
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
Details:docs/reports/harness/2026-09-13-EXACT-ASSIGNMENTS-AND-DELIVERY-SNAPSHOTS.md.
<!-- reporting219-current:end -->

<!-- api219-progress:start -->
Source218 INSTALLED. Native218 assignment/data/API-example checks passed, but full
acceptance FAILED due to two DOM replaceWith errors during documentation filtering.
API-DOC-FILTER-REENTRY-219: Enter applies the query and redraws; removing the focused
input emits change, which repeats the same redraw during DOM replacement. Guard
against unchanged query values before redrawing. No timing trick or DOM bypass.
Source219 qualification pending; native regression will exercise Enter, unchanged
Enter, changed-query blur and repeated filtering. Backend217/218 evidence reused.
Native218 Ready113.520s/full155.031s; all4 resource counts zero. No model calls.
<!-- api219-progress:end -->

<!-- api218-progress:start -->
Source217 INSTALLED; reporting backend verified against all3 saved trial64 assignments
and inherited requests, but FULL NATIVE ACCEPTANCE FAILED at API Documentation.
API-EXAMPLE-SCHEMA-218: UI requires string schema_version "1.0.0"; canonical examples
and schema require integer1. This pre-existing mismatch makes Documentation unavailable.
Source218 corrects the UI and tests the actual published catalog plus bad versions
and the existing count bound. No version/bound widening. Qualification pending;
reuse source217's172 backend checks. Source217 Ready211.030s, full failure283.655s,
no page errors. Existing startup/storage latency remains open; no model calls.
<!-- api218-progress:end -->

<!-- reporting213-current:start -->
Source212 remains installed. Source213 reporting fix IN DEVELOPMENT, directly authored
by Codex. ASSIGNMENT-READ-213 adds bounded owner-authorized reads of one exact saved
assignment and its inherited user request, using the verified operation plan and
existing task artifact. Metadata-only callers get no assignment content or links.
DELIVERY-FEEDBACK-63 adds explicit delivery snapshot semantics and model guidance;
canonical state and existing live Process feedback remain authoritative. No early
delivered write, historical transcript rewrite or automatic model replay.
API-ACTION-DISCOVERY-213: OpenAPI action enum omitted existing output_evidence,
workflow_builds and chat_work_activity reads. Synchronize these alongside assignment.
Qualification and installed acceptance pending; no closure or readiness increase yet.
<!-- reporting213-current:end -->

<!-- staged64-ui212-current:start -->
CURRENT source212 INSTALLED AND NATIVE-ACCEPTED; native197 / guardian171 / routing2.14.0.
HARNESS ONLY. Production fixes directly authored by Codex; AR only ran an isolated
coding qualification. Older CURRENT blocks below are historical and superseded.

TRIAL64 PASSED: Codex author → Grok4.6 xhigh validator → independent Codex reviewer
→ owned main completion, 426.291s, one candidate/round,
one qualification, no external steering/replay/promotion. Three checks passed,
108 candidate tests +6 host tests, no failures. Two authorized NEW fixture files
only; both absent from shared source. Workflow accepted, completion delivered,
all four resource counts zero.163 audit events/52 artifacts verified,1.958ms
read-only database snapshot. Grok two completed model calls/74.768s in validator
role. No exact Codex model claim beyond its recorded configured-default identity.
No baseline or historical regression claim; no invented defect/repair. This closes
the bounded staged-coding trial, NOT live repair-cycle or broad harness qualification.

GOVERN-CATALOG-DEPTH-212 CLOSED:58 capabilities and6 domains now use standard
collapsed details controls.12 affected UI checks passed in5.252s. Native UI
expanded/closed both lists and retained every item, no page errors. Installation
23.668s; native Ready 118.231s,
full acceptance 167.490s. Exact installed identities verified.
Source211 fast self-model and explicit donor integrity verification remain intact;
backend/button evidence reused. No extra model or donor-verification trial for212.
Native Chat restored idle. Timings are operational observations, not benchmarks.

Still OPEN: startup/storage latency; general reviewer fit and live repair-cycle
proof; remaining interruption/provider evidence; exact assignment-history access;
DELIVERY-FEEDBACK-63 stale final delivery prose; graph full-export size; original
unexplained interpreter crash. Assignment-history and delivery prose gaps recurred
in trial64, while canonical workflow/delivery and resource cleanup succeeded.
REPORTING64 ROOT CAUSES CONFIRMED FROM SAVED TOOL RECEIPTS:
Execution history explicitly excludes operation_plans; operation reads provide
metadata/output pages but no exact assignment prompt. The plan remains retained
and hash-checked internally. Add bounded owner-authorized exact assignment reads;
do not relax history exclusions or spend repeated refresh calls looking there.
Delivery was truthfully delivering when read inside its own completion turn; the
model copied that transient state into durable final prose. Correct snapshot
interpretation/live feedback without prematurely committing delivered or editing
historical messages. These are diagnosed, not yet fixed in source212.
Next bounded implementation priority: exact saved assignment access and truthful
completion feedback, with focused checks and no replay of this passing trial.
Assessment remains8/10 capability,7/10 dependable unattended (not percentages).
No10/10/full TQ or four-distro completion claim; broader app/creatives deferred.
Details:docs/reports/harness/2026-09-13-STAGED-CODING-QUALIFICATION-AND-GOVERNANCE.md.
<!-- staged64-ui212-current:end -->

<!-- donor211-current:start -->
CURRENT source211 INSTALLED; native197 / guardian171 / routing 2.14.0.
HARNESS ONLY, directly authored by Codex. Routine self-model no longer waits for
retained donor verification. It reports not_checked until complete evidence is
published. Explicit verify_donor_sources and donor page reads retain all source
hash/integrity checks. UI offers Verify donor sources with inline progress,
verified and incomplete/error feedback. No new retry, timeout increase, background
worker, source execution or cross-process evidence cache.
35 backend and 19 UI tests passed in6.644s. Native acceptance PASSED: Ready
113.370s, ordinary self-model 2.897s,
explicit donor verification 2.024s, full UI check
161.909s. Both normal and explicit paths used the real native app;
pending and verified screenshots captured and visually inspected; no page errors;
all four resource counts zero. Source211 install23.036s, file identities verified.
Routine report/source-check coupling CLOSED. General cold startup/storage latency
remains OPEN; timings are individual operational checks with uncontrolled caches.

Next: one NEW bounded coding fixture trial64, source unchanged and no promotion.
Codex author -> Grok4.6 xhigh validator -> independent Codex reviewer -> main.
Only two new test-fixture files in an isolated candidate; no app/harness behavior
changes and no continuation of the rejected subtitle repair. Up to2 candidates,
one genuine repair if needed, existing300s task /1200s workflow limits. No baseline
run for this additive fixture, and no historical regression claim. Observer reads
at30s intervals; no external steering or replay. Trial issued once; see update below.
Other remaining gaps/8 capability and7 dependable-unattended ratings unchanged.
Details: docs/reports/audits/2026-09-13-EXPLICIT-DONOR-VERIFICATION.md. Older entries are historical.

GOVERN-CATALOG-DEPTH-212: native211 visual inspection showed the 58-capability
directory and six expanded domain cards burying self-awareness controls. Source212
folds these existing lists into native details/summary controls; every item remains
accessible. Twelve affected UI tests passed in5.252s. Source212 is QUALIFIED ONLY,
awaiting trial64 completion before installation. Source211 remains installed.
Trial64 was issued once as chat-d6328c14-6031-4137-bb64-bc542774f1a7; main created
and queued its workflow without external steering. It is currently running.
<!-- donor211-current:end -->

<!-- selfmodel209-current:start -->
CURRENT source209 INSTALLED; native197 / guardian171 / routing 2.14.0.
HARNESS ONLY, directly authored by Codex. Older entries below are historical.

SELFMODEL-CATALOG-RESCAN-209 FIXED: one self-model request previously scanned all
capability statuses three times. It now reuses one request-local catalog for its
service report and two tool projections. Real invocation still checks live
availability and permissions; no cross-request cache, timeout increase, model
retry or durability change. 33 focused checks passed in 5.850s, no extra threads.
The reporting test now matches the existing policy 2.14 (20 roles / 32 phases),
including the already-present author and validation roles. No routing change.
New structured stage durations correlate with the exact UI request.

Installation: {"returncode": 0, "seconds": 23.137, "manifest_sha256": "c3da30f7713e13442a64ee87ad99a5de89d2167abcd6230a1e2579823677f215", "installed_verification_exit": 0}.
Native acceptance: {"accepted": true, "page_errors": [], "model_calls_issued_by_tester": 0, "source_batch": "209", "native_host": "197", "ready_seconds": 113.156, "policy_version": "2.14.0", "resources": {"active_count": 0, "active_activity_count": 0, "active_process_count": 0, "cleanup_required_count": 0}, "seconds": 146.933}.
Self-model assembly: 15.379s;
exact server lifecycle completion: 16.493s.
Largest measured stages: {"donor_verification": 14285.379441, "learning": 784.912401, "response_assembly": 199.966901, "tool_projection": 52.296} (milliseconds).
COLD-DONOR-VERIFY-209 OPEN: first-use retained donor verification dominates this
request (14.285s), versus the service catalog
(7.779ms). The isolated warm donor profile was 2.902s.
No evidence attributes the large wall-time change to the duplicate-scan fix.
Ready latency improved before self-model ran, so this post-Ready change cannot
explain that improvement either. Keep cold storage/cache variability explicit.
This is one cold operational check, not a controlled benchmark or reliability
distribution. Preserve all failed source205/206/207/208 evidence.

Startup/storage performance remains OPEN; do not infer overall readiness from a
single successful read. Remaining harness gaps include reviewer role fit,
unattended staged coding/repair qualification, interruption/provider evidence,
exact assignment history, stale delivery prose, graph full-export size and the
unexplained interpreter crash. Broader app/four-distro work remains deferred.
Assessment unchanged: 8/10 capability, 7/10 dependable unattended use; no 10/10
claim. No model calls were issued in this slice.
Details: docs/reports/harness/2026-09-13-SELF-MODEL-REQUEST-COST.md.
<!-- selfmodel209-current:end -->

<!-- startup-order205-current:start -->
CURRENT source205 INSTALLED;
native197 / guardian171 / routing 2.14.0. HARNESS ONLY, directly authored by Codex.

STARTUP-AUDIT-FANOUT-205: UI startup launched Settings, Product State and
orchestrator discovery concurrently, competing for serialized durable audits.
The initial bounded Settings initialization now settles before those automatic
background clients start. Visibility resume cannot launch a duplicate settings
read during initialization. Failure still permits status/discovery and existing
bounded recovery; disposal prevents late startup. No arbitrary delay, timeout
inflation, audit bypass, new retry or worker-concurrency restriction.
62 affected UI checks passed in 5.617s including runner overhead, threads empty.
Installation: {"returncode": 0, "seconds": 25.263, "manifest_sha256": "3ac6b0073b0f8bf604c7dce8da55e25d4c733925eee1164ee51014ecfe46437d", "installed_verification_exit": 0}.
Native acceptance: {"accepted": false, "page_errors": [], "model_calls_issued_by_tester": 0, "source_batch": "205", "native_host": "197", "ready_seconds": 193.639, "seconds": 223.652}.
Full native acceptance FAILED: Ready 193.639s; self-model timed out; total 223.652s.
No page errors. Latest native Chat state: {"full_native_acceptance": false, "self_model_retried": false, "model_calls": 0, "draft_empty": true, "resources": {"active_count": 0, "active_activity_count": 0, "active_process_count": 0, "cleanup_required_count": 0}, "chat_ready_and_idle": true, "seconds": 13.955963600019459, "service_state": "Ready"}.
Selected startup diagnostics improved: worst recorded audit delivery 4.831s versus
16.394s in source202, with the Settings start audit 4.831s (lock 2.480s). These
are selected slow-event traces from individual runs, not controlled benchmarks
or all-request distributions. Total startup did NOT improve. Retain the small
ordering fix for measured contention reduction; startup performance remains OPEN.
COLD-SELFMODEL-205 confirmed: the exact request completed server-side at 30.281s,
after the client's 30s timeout. Its start/end audits were only 0.539s / 0.832s.
Next isolate self-model assembly/read cost; another logging optimization alone
does not address this evidence. No timeout increase, retry or model call was used.

Source203 reusable-writer experiment WITHDRAWN. Its 48 focused checks passed,
but Ready took 180.511s and the self-model request timed out (full acceptance
FAILED at 210.525s); audit lock waits still reached 11-13s. No gain justified
retaining the extra lifecycle complexity. Source204 restored the exact source202
backend, verified by hash using existing 53-test evidence, with zero tests rerun.
The app shut down normally with all four resource counts zero. Source205 was
installed during that same offline window. Original failure receipts remain.

GRAPH-REPLAY-203: exact graph replay from an isolated fixture took 2.733s for
2,009 revisions / 252 capsules, versus source202's cold master initialization
35.434s. Earlier mailbox optimizations were already installed; storage/cache
costs remain the leading diagnosis, not a proven single hardware cause.
GRAPH-SNAPSHOT-SIZE-203 OPEN: full graph JSON is 3,794,416 bytes, above the 2 MiB
to_json()/sha256() contract. Found by QA; no production failure attributed yet.
Directory/paged views remain usable. Preserve this bounded-export contract gap.

Source202 index/atomic-accounting fixes remain installed; do not repeat their
backup/migration. Still open: startup/audit performance, reviewer role/phase fit,
unattended staged coding/repair qualification, remaining interruption/provider
evidence, exact assignment history, stale delivery prose and interpreter-crash
cause. Broader app/four-distro work deferred. No models invoked in this slice.
Engineering assessment remains 8/10 capability, 7/10 dependable unattended use;
no 10/10 claim. Older sections below are historical, including source203.
Details: docs/reports/runtime/2026-09-13-STARTUP-AUDIT-ORDERING.md and
docs/reports/harness/2026-09-13-AUDIT-WRITER-LIFECYCLE.md.
<!-- startup-order205-current:end -->

<!-- audit-writer203-current:start -->
CURRENT source203 INSTALLED;
native197 / guardian171 / routing 2.14.0. HARNESS ONLY, directly authored by Codex.

OBS-WRITER-CACHE-203: every audit append reopened SQLite and discarded its page
cache. The server now explicitly owns one reusable writer under the existing
append lock, with an 8 MiB page-cache target. Other authority callers retain short
connections unless they opt into ownership. FULL sync, DELETE journaling, atomic
event/accounting and capacity enforcement remain. On failure or interruption the
connection is discarded without replay. The server closes it after shutdown and
on handled startup failure. There is no background queue or model retry.
Qualification: {"returncode": 0, "seconds": 8.604, "source": "/tmp/ar-harness-hardening-20260907-203", "changed": ["src/agent_rocko/cli.py", "src/agent_rocko/observability.py", "tests/foundation/test_observability_atomic_audit.py", "tests/foundation/test_observability_writer_lifecycle.py"], "threads": []}.
Installation: {"returncode": 0, "seconds": 42.262, "manifest_sha256": "a22917fba4c898a311ee5847065a9c54dd71ba3fba5a2ac9bc1c93c10b5af2d5", "installed_verification_exit": 0}.
Native acceptance: pending.
No startup/audit speed gain is claimed before measuring the installed change.

GRAPH-REPLAY-203 diagnosis: a read-only capture of the exact live graph stream
(2,009 revisions / 252 capsules) reconstructs in 2.733s under cProfile from an
isolated SQLite fixture. Actual source202 startup took 35.434s at master-capsule
initialization. Earlier mailbox optimizations are already installed. The current
evidence points toward storage/cache costs rather than a new CPU replay fix;
the isolated timing is not a cold-start benchmark. No live canonical writes.

GRAPH-SNAPSHOT-SIZE-203 OPEN: this valid graph's full JSON is 3,794,416 bytes,
exceeding AgentGraphSnapshot.to_json()/sha256()'s 2 MiB persistence limit. The
profiling helper exposed this; no production failure is attributed to it yet.
Paged/directory views still work. Keep this contract gap in scope for later
bounded export/checkpoint work; do not inflate prompt or persistence limits.

Source202 index migration/atomic incident accounting remain installed and verified;
do not repeat that backup/migration. Current unresolved priorities include startup
and audit contention, general reviewer reliability/phase selection, unattended
staged coding/repair qualification, remaining interruption/provider evidence,
exact assignment history, stale delivery prose and the unexplained interpreter
crash. Broader app/four-distro completion stays deferred. Engineering judgments
remain 8/10 capability and 7/10 dependable unattended use; no 10/10 claim.
Details: docs/reports/harness/2026-09-13-AUDIT-WRITER-LIFECYCLE.md.
<!-- audit-writer203-current:end -->

<!-- audit-storage202-current:start -->
CURRENT — source202 INSTALLED;
native197 / guardian171 / routing 2.14.0. HARNESS ONLY, directly authored by Codex.

OBS-LEGACY-INDEXES-202: installed telemetry retained 17 full indexes, including
NULL identities, across roughly 481,000 events / 900 MiB. New stores already omit
those entries. Source202 adds explicit, atomic maintenance for existing stores,
with schema validation, bounded SQL work and memory, rollback, and idempotence.
Startup does not rebuild indexes. Events, collector data and generation remain.
OBS-INCIDENT-ACCOUNTING-202: incident records now commit with collector accounting
in one durable transaction, eliminating the extra commit and interrupted-count
gap. Replay/partial-delivery accounting is preserved without duplicate counts.
No asynchronous logging queue, deadline inflation, data deletion or weak sync.

Qualification: 53 focused checks passed in 19.929s, no surviving threads.
Installation: {"returncode": 0, "seconds": 22.963, "manifest_sha256": "1c8dbd8eb976feb1ee4f2e8013fe51e2af703be27e021af708e120e66537fd8a", "installed_verification_exit": 0}.
Offline migration status: complete.
Migration evidence: {"backup_seconds": 585.252, "update_seconds": 25.359, "events": 481600, "partial_identity_indexes": 17, "reusable_pages": 28501, "contents_inventory_unchanged": true}.
Native acceptance: {"accepted": true, "page_errors": [], "model_calls_issued_by_tester": 0, "source_batch": "202", "native_host": "197", "ready_seconds": 178.825, "policy_version": "2.14.0", "resources": {"active_count": 0, "active_activity_count": 0, "active_process_count": 0, "cleanup_required_count": 0}, "seconds": 230.052}.
The migration requires a verified backup and before/after content inventories.
STORAGE-READS-202: source telemetry has 20,048 filesystem extents; observed disk
reads about 2 MB/s despite roughly 47 GiB of free host RAM. This is a measured I/O
constraint, not a proven single hardware cause. First cross-filesystem backup
was interrupted before migration and is explicitly INCOMPLETE, not restorable.
The replacement backup stays in the distro volume registered at E:\AgentRocko.
Source202 native acceptance passed automatically: Ready 178.825s, full 230.052s,
no page errors, empty draft and all four resource counts zero. Native screenshot
was visually inspected. No assisted Settings retry or model call was needed.
No startup speed improvement was measured; cold distro restart and uncontrolled
host/device caches limit this single operational comparison.
Baseline201: Ready 173.490s, full acceptance 220.452s. Fabric startup separately
took 42.608s; audit improvements are not proof that all startup delays are fixed.
STARTUP-AUDIT-LATENCY remains OPEN: source202 saved diagnostics show Settings
rejection audit 16.394s, incident lock wait 7.662s / commit 2.224s, and fabric
startup 42.211s including master-capsule initialization 35.434s. These are selected
slow events, not all-request latency distributions. Next isolate the remaining
serialized audit writes and master graph initialization before another model run.
Reuse the successful source202 qualification/migration evidence; no repeat needed.

Prior source199–201 review-summary and policy-feedback repairs remain installed.
Live trial63 succeeded as a review-only workflow: Grok4.6 xhigh evidence gathering,
Codex independent candidate rejection, delivered in 286.767s, resources 0.
General reviewer reliability, phase selection and the full unattended staged
author/validation/review/repair/return loop remain unqualified. Also open: remaining
interruption/provider evidence, exact assignment-history access, stale delivery
prose, and the original unexplained interpreter crash. Broader app/four-distro work
is deferred. No 10/10 claim; capability about 8/10, dependable unattended use 7/10
remain engineering judgments. Older checkpoints below are historical.
Details: docs/reports/runtime/2026-09-13-AUDIT-STORAGE-MAINTENANCE.md.
<!-- audit-storage202-current:end -->

<!-- policy-feedback201-current:start -->
CURRENT — source201 INSTALLED;
native197 / guardian171 / routing 2.14.0. Harness-only direct Codex work.

POLICY-BLOCK-REFRESH-201: native testing caught background activity reconciliation
resetting a definite policy rejection to Ready. Source201 preserves the block
through automatic history refresh; explicit refresh clears it. Canonical pauses
and unresolved turns retain priority. No replay, added retry or model dispatch.
60 affected UI/client/activity checks passed in 6.639s, no surviving threads.
The 15 backend + 35 client/UI source200 checks remain valid for unchanged code.
Source200's native startup passed (Ready 173.960s / full 215.489s), but its native
rejection fixture FAILED and prompted this repair. Do not count it as a pass.
Source199's failed automatic startup and assisted recovery remain retained.

Source201 installation: {"returncode": 0, "seconds": 30.28, "manifest_sha256": "8612ee178f9036c6a31ac2405a5039ee6e18df4265ce9fed7b0901996b293ba6", "installed_verification_exit": 0}.
Source201 native automatic acceptance: {"accepted": true, "page_errors": [], "model_calls_issued_by_tester": 0, "source_batch": "201", "native_host": "197", "ready_seconds": 173.49, "policy_version": "2.14.0", "resources": {"active_count": 0, "active_activity_count": 0, "active_process_count": 0, "cleanup_required_count": 0}, "seconds": 220.452}.
Labeled native rejection fixture passed: True.
The native fixture simulates one server rejection; it cannot invoke a model.
Native200 failed evidence: native200-policy-first-check.json/.png. Backend proof
uses separate deterministic tests, including prior request IDs and failed reads.

The underlying source199/200 review-summary, typed rejection and streamed-status
fixes are retained. Live trial63 independently rejected the saved candidate and
delivered its successful review-only workflow in 286.767s, resources 0, using Grok
evidence + Codex review. This is not a passed candidate build or automatic fallback.

Still open: startup/audit persistence, general reviewer reliability and phase
selection, unattended staged repair acceptance, remaining interruption/provider
evidence, exact assignment-history access, stale delivery prose, and the original
unexplained interpreter crash. Broader application/four-distro work stays deferred.
Engineering assessment remains about 8/10 capability and 7/10 dependable general
unattended operation; no 10/10 claim. Earlier checkpoints below are historical.
Details: docs/reports/harness/2026-09-12-POLICY-REJECTION-FEEDBACK.md.
<!-- policy-feedback201-current:end -->

<!-- policy-feedback200-current:start -->
CURRENT CHECKPOINT — installed source200 / native197 / guardian171; routing 2.14.0.
Codex directly builds and repairs the HARNESS. AR only performs bounded harness
qualification assignments. Broader app, creative and four-distro completion remain
deferred. TQ supplies the expected orchestration behavior, with evidence-driven
improvements; source presence is not proof of tested parity.

Closed in code: POLICY-REJECTION-FEEDBACK and SSE-ERROR-STATUS-200. A definite
policy rejection is issued under session execution ownership only when the exact
request ID has no prior canonical turn. Prior attempts or unavailable evidence
retain ordinary reconciliation. The native chat now identifies routing/system
policy blocks, preserves the draft and prevents resending until manual refresh.
Streamed errors retain the application status instead of the opening HTTP 200.
No model replay, timeout inflation, authority bypass or audit-durability weakening.

Qualification: 15 backend + 35 UI/client checks passed in 32.735s; no surviving
threads. Install 29.223s, installed-runtime verification exit 0. Manifest:
6a74a6bad256318616fd2c18fca19dcdf4cda600d8d4d9fbaf45d86247eba103.
Native automatic acceptance: in progress.
Labeled native rejection fixture passed: False.
That fixture intercepts its one QA request before backend dispatch: no model work,
no live server rejection claim. Backend evidence is the separate focused tests.

Latest live review milestone: trial63, Grok4.6 xhigh evidence worker + independent
Codex reviewer, accepted and delivered in 286.767s; resources 0. The reviewer
recorded an actual CANDIDATE REJECTION with actionable findings. The review-only
workflow passed; the failing candidate was not approved, rebuilt or promoted.
Audit: 121 events / 40 verified artifacts, no missing operations, no forbidden
candidate effects. Trial62's Grok review reduced reads from 10 to 4 but timed out;
general Grok reviewer reliability and automatic fallback remain unqualified.

Remaining priorities:
1. Durable audit persistence and startup/cold-read latency. Native199 Settings
   acceptance failed; one manual retry recovered. Start-audit consumed 5.865s
   before the Settings handler; other audit deliveries reached 17.959s.
2. Complete staged author / validation / independent review / repair / return
   qualification without operator rescue; correct phase and role selection.
3. Remaining interruption/provider evidence and the unexplained interpreter crash.
4. DELIVERY-FEEDBACK-63: generated final prose retains “currently delivering” after
   delivery completes. The live UI does reach Ready. Verify exact original
   assignment access after the completion reported incomplete history coverage;
   saved worker/reviewer outputs were available, archive loss is not established.

Engineering assessment remains about 8/10 capability, 7/10 dependable general
unattended operation; these are judgments, not measured percentages. No 10/10 or
full self-building readiness claim. The older checkpoints below are historical.
Details: docs/reports/harness/2026-09-12-POLICY-REJECTION-FEEDBACK.md and
docs/reports/harness/2026-09-12-REVIEW-EVIDENCE-EFFICIENCY.md. Reuse this evidence; do not rerun the same
model review or rebuild the saved subtitle candidate as an app-completion task.
<!-- policy-feedback200-current:end -->

<!-- review-evidence199-current:start -->
CURRENT — source199 / native197 / guardian171 installed; routing2.14.0.
Harness-only direct Codex work.44 focused checks passed in7.642s, no surviving
threads. Install52.305s/verification0; manifest
14ed6d7581284037017f5f265f11d8ce258939040c08800b7d0ea3cdc0d5c7c6.

REVIEW-SUMMARY-DIAGNOSTICS-60 FIXED IN INSTALLED CODE: completed invalid baseline
and reproduced-regression runs now expose the existing bounded diagnostic excerpt.
Review refreshes old baseline summaries from verified saved logs without execution
or journal writes. Tool instructions accept review_summary as the state source,
reuse supplied diagnostics, and distinguish rejection on a verified blocker from
the full review required for approval. Independent authority and deadlines remain.
Native exact saved-candidate summary check accepted: True.

COLD-SETTINGS-199 OPEN: automatic native acceptance failed at240.020s because
Settings timed out. Failed receipt and screenshot retained. One explicit native
Retry Settings succeeded HTTP200 in1.360s, restoring Ready. This is assisted recovery,
not a passing automatic startup or a demonstrated startup performance improvement.
The exact startup log shows5.865s in Settings start-audit delivery, followed by
deadline rejection before its handler. Writer lock/commit/insert and synchronous
operation-log delivery contributed; some audit deliveries reached17.959s.
Bounded durable audit persistence remains a direct harness priority. No timeout
increase or dropped audit evidence. See native199-startup-window.json.

QA-SAVED-EVIDENCE-KIND-61: tester requested a plain worker in a phase requiring
sub_orchestrator. Host rejected workflow creation; no child/model review occurred.
Main reported the blocker after194.480s/resources0. Trial62 corrects only that
capsule kind with fresh identities; no guard weakened or candidate rebuilt.
Trial62 reduced Grok review tools from 10 to 4, but its independent review still
hit the 300s task deadline; no verdict was recorded. Delivery settled in 470.127s,
resources 0. Exact audit: 117 events / 38 artifacts, no missing operations.

Trial63 changed roles: Grok4.6 xhigh gathered evidence; Codex independently reviewed.
The review-only workflow was accepted and delivered in 286.767s; all four tracked
resource counts returned to 0. Codex recorded the CANDIDATE REJECTION with the exact
qualification evidence ID and actionable findings. This is a successful review
test, not approval of the failing candidate, automatic fallback, or a repair pass.
Exact audit: 121 events / 40 verified artifacts, no missing operations, canonical
audit writes 0; indexed read snapshot 1.930ms. No forbidden candidate effects.
Actual native Chat settled to Ready, displayed the findings and retained an empty
composer. native63-settled-chat.png confirms this without manual refresh.
Targeted harness review63: terminal.
Latest observed state: {"seconds": 286.767, "main_status": "completed", "summary": "Turn complete\n1m 24s · 4 tools\nDetails", "workflow_status": "accepted", "delivery_state": "delivered", "resources": {"active_count": 0, "active_activity_count": 0, "active_process_count": 0, "cleanup_required_count": 0}}.
Saved candidate only; no code authoring, application repair, qualification rerun,
installation or promotion is assigned to AR. Candidate60 remains historical test
evidence. The trial tests reviewer evidence use and actual recorded verdict/delivery;
it is not a new full staged build or repair-loop qualification.

Remaining: bounded review reliability/phase selection; unattended staged repair
acceptance; startup and cold-read latency; typed pre-execution rejection feedback;
remaining interruption/provider evidence and the unexplained interpreter crash.
DELIVERY-FEEDBACK-63 OPEN: final model prose says delivery is currently delivering;
that snapshot becomes stale after the same response is saved and delivered. The
native live state does correctly settle to Ready. The completion also reports
incomplete assignment-history coverage despite saved worker/reviewer outputs;
verify exact assignment access separately before claiming full history recovery.
Next direct change: typed routing/system policy rejection, preserving uncertainty
and replay protection for any request with prior canonical execution evidence.
No10/10 claim. The source198 checkpoints below are historical. Current harness-only
user scope remains in force. Details:docs/reports/harness/2026-09-12-REVIEW-EVIDENCE-EFFICIENCY.md.
<!-- review-evidence199-current:end -->

<!-- harness-only-user-clarification-20260912:start -->
CURRENT USER SCOPE — September 12, 2026, following source198 acceptance.
Codex directly builds and repairs the AR harness, using the required TQ donor
behavior as its baseline and improving it where supported by evidence. Do not
delegate harness implementation or harness repairs to AR. Native UI testing is
part of this harness work; Codex directly fixes harness defects it exposes.
Broad application/creative/four-distro completion waits until the harness is ready.
Do not continue the subtitle application repair as an app-completion assignment.
Retain task60's unpromoted candidate as evidence of the failed qualification and
review timeout. Older instructions below to have AR repair that candidate are
superseded by this clarification. Model calls may exercise bounded harness tests;
that is qualification of the harness, not delegation of its construction.

Expected flow remains main orchestration, dynamically assigned bounded workers and
independent reviewers, durable results back to main, and further work when needed.
An explicit task list is optional and created when requested; reviewers receive
its relevant scope and may recommend additions. TQ is a behavior baseline; AR has
its own implementation. Inventory/source presence does not establish tested parity.

Current engineering assessment remains about8/10 harness capability and7/10 for
dependable general unattended operation. These are judgments, not completion
percentages, measured success rates or time estimates. No10/10 claim.

Installed milestones: durable orchestration and bounded recovery controls; retained
history with deterministic8K/16K rollover/search checks; separate author/validation
stages with exact host-verified candidate handoffs; independent review gates;
pause/resume admission; visible delegated activity and manual phase controls;
portable native storage. Latest focused evidence:53 staged/control checks,47 UI
checks,3 native checks, plus real native198 acceptance and manual UI interaction.
Latest live staged trial proved the author/validator handoff and rejection of an
invalid candidate, but did not complete independent review or a repair cycle.

Remaining harness priorities:
1. Bounded reviewer completion/recovery and correct phase/tool selection. Task60's
   Grok reviewer repeated evidence reads and exhausted its300s task deadline.
2. Qualify the new complete staged author/validation/review/repair/return flow with
   representative bounded evidence and no operator rescue; reuse passing evidence.
3. Resolve remaining interruption/provider recovery evidence gaps. The original
   interpreter crash has no established cause; do not invent a workaround.
4. Improve startup/cold-read responsiveness. Native198 Ready took151.435s; first
   session/self-model delays remain open. Zero tracked idle work is not fast startup.
5. Correct harness UI feedback, notably a definite routing-policy rejection shown
   as Result unconfirmed, and ambiguous workflow/context status presentation.

Source198/native197/guardian171 is installed and natively accepted; no live model
task remains. Broader TQ capability and four-distro parity are not certified by this
harness assessment. Historical receipts and application issues remain below.
<!-- harness-only-user-clarification-20260912:end -->

<!-- staged196-native197-checkpoint:start -->
CURRENT CHECKPOINT — 2026-09-12: source198 / native197 / guardian171 INSTALLED AND
NATIVELY ACCEPTED. Routing2.14.0/discovery7; browser storage verified at
E:\AgentRocko\cache\EBWebView. Source install30.081s/verification0. Native Ready
151.435s; full acceptance175.266s, no page errors/all four resource counts0.
Manifeste20b358beaf853933ce96360fd7a54acbf80cc758c100b9e322043972687c632.

Direct harness work: explicit author/validation stages in the existing durable
graph, restricted catalogs, host-verified exact candidate handoffs, and pause/resume
admission propagated to verified operations. Candidate195 passed45 focused checks
including real contained qualification and reconstruction after completed author
work; candidate196 passed8 control/recovery/repair/deadline checks. No surviving
threads, timeout inflation, new scheduler or unrestricted retry. These checks use
deterministic model fixtures; live staged qualification is separate.

Native repair: standard SDK static loader replaces the wrapper's private fallback.
Three native checks passed; exact guardian envelope verified. Environment-based
debugging still failed; an isolated probe established the documented explicit host
switch works. The QA launcher now uses it. Live native browser connection and
portable path passed. No current SDK upgrade installed, registry edits or user
profile migration. Retain both failed native acceptance attempts.

AR task59 was rejected before workflow creation by the existing routing-policy
compatibility guard. The tester had not rebound the saved main session after the
policy upgrade. Existing native Manage controls successfully rebound the idle
session to the exact installed digest; old request/draft evidence is retained.
NEW OPEN CHAT-PREFLIGHT-STATUS-59: this definite compatibility rejection is shown
as Result unconfirmed; the actionable Update model routing text is only an inline
error below the composer. Make the state/action clearer; do not weaken the guard.
MANUAL-STAGED-PHASES-60 and PAUSE-COPY-60: source198 adds author, validation and
existing combined self-build phases to the manual planner and updates Pause copy
to describe stopping new tasks while running tasks finish.47 focused UI checks
passed Windows509.734ms and frozen Linux1.062s (no surviving threads). Installed;
native198 acceptance passed. Actual native Process/New workflow controls allowed
selection of all three phases; served bytes matched both installed source assets.
Screenshot native198-manual-phases.png retained. No workflow submission/model calls.
A QA runner PATH error occurred before tests began; recovery
used AR's existing locked JavaScript runtime, without changing frozen source.

Live test60: terminal; workflow=blocked;
delivery=delivered; accepted=False.
Request chat-bdfba72f-cd95-4571-8b57-49ea43452d50.
We authored the harness directly. AR was assigned the bounded subtitle1ms repair
through Codex author, separate Codex validator and Grok4.6xhigh independent reviewer.
Only the subtitle source and one focused test module are in scope. Maximum2
candidates/1repair, existing300s task limits and1200s overall deadline. No promotion.

Task60 result: author and validator handed off the same host-verified candidate
candidate-plan-1fcde3a24c5ada65a7921cdfc56a353a, tree
3fbc94a726a7b0b0502f535ddebad2a66b88ac38b542efb452b0fc0ed50bdeb2.
NEW OPEN AR-SUBTITLE-REPAIR-60: baseline7tests/6errors/0failures is invalid;
qualification97candidate tests/1error and6host tests/0errors correctly rejected it.
The decimal duration comparison fixes explicit cues but SRT's earlier float
timestamp construction still distorts1.234–1.235. Tests should classify the known
behavioral exception as an assertion failure for a useful baseline. AR's code is
retained and UNPROMOTED; do not call this a passed repair.
NEW OPEN GROK-REVIEW-DEADLINE-60: Grok4.6xhigh read the summary, two diffs, source
and logs, including repeat log reads. Four completed model responses took230.920s;
the last alone took131.741s and emitted7874 response tokens. The fifth response hit
the existing300s task budget before a review verdict was saved. Workflow blocked;
completion delivered679.955s/resources0. No deadline reset or forced acceptance.
Audit verified193events/66artifacts, no missing operations, zero canonical writes,
indexed snapshot3.283ms. Need bounded review completion/recovery. The later user
clarification defers this application repair; retain the candidate as evidence.
Harness fixes are authored directly by Codex, with no blind full-build rerun.

Staged author/validation handoff now has live proof; full accepted end-to-end build
and review-directed staged repair remain unqualified. Still open: semantic phase choice; cold
session/self-model/startup delays; the unexplained original interpreter crash;
broader UI/four-distro/creative completeness. No10/10/unattended readiness claim.
Seedocs/reports/history/2026-09-12-STAGED-BUILD-HANDOFF.md anddocs/reports/runtime/2026-09-12-NATIVE-LOADER-REPAIR.md.
Earlier checkpoints below are historical and superseded by this installed state.
<!-- staged196-native197-checkpoint:end -->

<!-- source192-chat-feedback-installed -->
CURRENT CHECKPOINT - 2026-09-12: source192 / native141 / guardian171 INSTALLED AND
NATIVELY ACCEPTED. Routing2.13.0/discovery7; portable runtime remains on E:.
Manifest8da24384b4f40cf8106beedb2821b45c094b6c5d4c34d6d33d9529f52ecf2248.
Install35.823s/verification0; native Ready204.17s. The first detailed
self-model read timed out; initial acceptance failed234.201s. One subsequent warm
acceptance read passed in16.235s without restart, no page errors and all
four resource counts0. Source191 was a qualification-only
harness snapshot. No model task or review remains active. No overall10/10 claim.

CLOSED / INSTALLED
- DELEGATED-ACTIVITY-190: bounded authenticated runtime ownership feed, preserving
  v1; creation/tail journal verification, no historical replay/new polling thread.
- CHAT-DELEGATED-FEEDBACK: AR-authored client consumes strict v2 through its existing
  shared watcher. Frozen team state stays separate from chat/Stop ownership. Team
  working, result delivery, cleanup and uncertainty are visible; Turn complete
  describes the parent turn; View work opens the exact owned Process workflow.
- NARROW-COMPOSER-188: AR-authored ordinary panel scrolling makes Send and expanded
  build/review controls reachable at1441x901,940x760,940x640. Native screenshots and
  ancestor-clipping checks passed; resize draft preserved. Appropriate user scrolling
  is part of the small-height behavior, not a promise that all controls fit at once.
- REGRESSION-DISPOSE-54: AR55 used the correct disposeAll teardown while retaining
  actual JS ownership, validation, stale-result and cleanup assertions.
- EXECUTOR-CAUSE-57: direct harness fix reports the initiating execution failure
  before absent dependent receipts. Existing timeout behavior and genuine reviewer-
  directed repairs stay intact. Saved-review coordinator guidance explicitly names
  the candidate-capable phase for evidence-only workers; no extra authority granted.

QUALIFICATION AND REVIEW
Candidate candidate-plan-953db027a131fb7efc92a0f38ce14065, tree
2efc448ceed1b6e1d9befe5adfa9cb5d1bda31a855569e43b88112c518cf6ccb.
AR54 authored four files; AR55 repaired its direct JS test. Manual56 used existing
PUBLIC manual build controls on unchanged hash-verified AR55 code: baseline1test/
1behaviorfailure/0errors in11.683s, qualification90candidate+6host checks passed26.449s.
Independent AR58 approved the exact candidate: Grok evidence74.849s, Codex review
279.529s; accepted433.088s, delivered521.856s/resources0. Review ID
independent-native-chat-format53-review-phase58. Final audit127events/43artifacts,
no missing operations or canonical writes, indexed read snapshot1.880ms.
36 existing activity checks passed against IDENTICAL client/test bytes (3.390s);
their evidence was reused by hash.7focused harness191 checks passed32.506s without
surviving threads. Final frozen192 integration check passed1.214s. The96check
qualification was not rerun after approval.

NATIVE UI EVIDENCE AND LIMITS
Real native v2 idle and live-owned-work reads were verified on190; native Process
controls and screenshots were inspected during real AR55 work. Installed192 layout
uses actual native window resizing and normal scrollable ancestors. Installed192
status checks use an explicitly labeled SIMULATION through the actual ConversationClient
watcher, with no model/canonical mutation: team work, returning results, cleanup,
unconfirmed state, usable Send/no borrowed Stop, exact View work navigation and
restoration to real idle. This is not a whole-app or four-distro visual certification.
The state fixture and draft are removed and the original window is restored.

REMAINING PRIORITIES
1. AUTHOR-PHASE-BUDGET-54/55: drafting/preparation and deterministic validation share
   one300s task budget. Two actual attempts timed out; manual validation proved the
   final code passes. A bounded durable handoff between authoring and validation is
   still needed. No automatic deadline reset, timeout inflation or unbounded retry
   was added. This slice demonstrates ASSISTED self-building, not unattended readiness.
2. REVIEW-PHASE-57: wrong worker phase lacked candidate tools. Correct explicit phase
   succeeded58; guidance is improved, but automatic semantic phase selection is not
   guaranteed. Underlying provider_cancelled trigger on57 remains unproven.
3. SESSION-OPEN-TIMEOUT-190, COLD-SELFMODEL-192 and slow startup remain open. The192
   first detailed self-status read exceeded its normal30s timeout after Ready; the
   failure is retained beside the one successful warm check. The190idle timeout
   recovered before shutdown. No timeout increase or claimed startup speed gain.
4. Broader UI/four-distro/creative completeness, raw workflow JSON and ambiguous
   Process context-freshness badges remain open, as does the unproven original
   interpreter crash. Further live concurrency/provider qualification stays bounded.
   Visual inspection confirms small-height controls are reachable, but the message
   box is not always initially visible; nested panel/transcript scrolling remains
   a usability follow-up. This slice closes clipping, not all responsive UI polish.

QA-DISPATCH-TRIM-57 was a TESTER assertion defect: a trailing draft newline is trimmed
by normal UI submission. Canonical identity recovered; no duplicate send. Helpers now
save wire identity before checking and compare the normalized draft. A notification-
only transcript row was also handled in the recovery reader. Keep all failed receipts.
Reference evidence:docs/reports/ui/2026-09-12-CHAT-WORK-FEEDBACK.md and artifacts/qa/harness-readiness-20260907/.
Earlier checkpoints below are historical and superseded by this installed state.

<!-- chat-feedback190-192-in-progress -->
CURRENT CHECKPOINT - 2026-09-12: installed source190 / native141 / guardian171,
routing2.13.0/discovery7, portable on E:. Native190 accepted: Ready196.816s,
full237.236s, no page errors/all four resources0 before AR tasks. The v2 delegated
activity read passed idle851.3ms and real owned-work898.8ms: parent request empty,
workflow54 still working. UI consumption remains pending installation.

Manual56 qualified EXACT AR55 code with a new public manual approval; old cancelled
54/55 receipts stay unchanged. Candidate-plan-953db027a131fb7efc92a0f38ce14065,
tree2efc448ceed1b6e1d9befe5adfa9cb5d1bda31a855569e43b88112c518cf6ccb.
Baseline1test/1failure/0errors reproduced delegatedWork behavior11.683s.
Qualification90candidate+6host checks passed26.449s, resources0.36existing activity
checks passed3.390s against IDENTICAL client bytes; preserve their hash constraint
instead of rerunning. AR authored all four UI/test paths, including disposeAll fix.
Manual tester dispatched validation, no new model/code drafting or approval bypass.
This is assisted recovery: AUTHOR-PHASE-BUDGET-54 remains OPEN after55also timed out
in behavioral qualification. The combined300s budget is inadequate for these actual
draft/prepare/baseline/qualification turns; no timeout increase or unlimited retry.

NEW REVIEW-PHASE-57: main chose operation.repository-analysis.worker for a saved
candidate evidence read. That phase has no candidate-read tools. Grok execution
failed provider_cancelled after216s; its underlying cancellation trigger is still
unproven. Reviewer never ran. Workflow misleadingly reported the dependent review's
missing output.70events/21artifacts verified after delivered404.042s/resources0.
Do not attribute this contaminated attempt to Grok reasoning quality. AR58 explicitly
uses operation.repository-self-build.worker and the existing independent reviewer
phase. Its Grok evidence step has completed and Codex review is running.

DIRECT HARNESS191 QUALIFIED, NOT INSTALLED: preserve initiating executor failure
before inspecting missing dependent receipts; keep actual review rejection/repair
and task-timeout reporting intact. Coordinator guidance now explicitly names the
candidate-capable phase for EVIDENCE-ONLY workers on saved-review grants; it grants
no new authority.7focused checks passed32.506s/pytest31.12s, no surviving threads.
Freeze191 is intermediate; planned192 combines these fixes and approved UI bytes
in one install/restart. No claim of enforced semantic planning or automatic handoff.

QA-DISPATCH-TRIM-57 (tester defect): UI trimmed a trailing draft newline, but the
helper asserted against the untrimmed prompt AFTER sending. Canonical transcript
verified requestchat-64decc86-7cf8-4987-a05e-6322237f8c34; observer resumed without
redispatch. Both dispatch helpers now trim the submitted draft and save actual wire
identity BEFORE assertions. Recovery reader also skips notification-only turns.

Native Process screenshots were taken through existing controls. Exact55workflow
status was visible after selecting it and clicking View. Further UI clarity remains
open: capsule Ready/Fresh badges beside a Running workflow can confuse status with
context freshness; a blue Run control also warrants checking its effective disabled
state. These are recorded observations, not a proven duplicate-run defect. Full
four-distro/creative readiness, raw workflow JSON presentation, startup latency,
SESSION-OPEN-TIMEOUT-190 and the original unproven interpreter crash remain open.

Next: actual independent58verdict, exact integration, one normal restart, native
layout/status checks and screenshots. No overall10/10 or complete UI claim.
Earlier checkpoints below are historical and superseded by this current state.


AR54 blocked, 2026-09-12: workload_task_timeout:author, delivered519.015s,
all four resource counts zero. Idle audit142events/52artifacts, no missing
operations, read snapshot2.350ms. Candidate-plan-3ae07af0d87f81b612c98873288f0d1f
contains four complete AR-authored paths, verified through native candidate reads.
Six successful Codex model calls consumed256.610s; drafting call4 took134.703s.
The300s task deadline cancelled baseline; qualification/review never started.
This is productive authoring exhausting one combined budget, unlike Grok52's
silent model timeout. No task-budget increase or automatic replay was added.
NEW OPEN AUTHOR-PHASE-BUDGET-54: author source reading/drafting plus deterministic
validation share the same300s allowance; need a bounded resumable phase handoff,
not repeated drafting or unbounded timeout extension. AR55 will reuse verified
saved changes under an explicit new request, an ASSISTED recovery only.
NEW OPEN REGRESSION-DISPOSE-54: AR regression used dispose() without its required
handle; disposeAll() is the real whole-client API. Requested correction in AR55,
keeping late-response and timer assertions. Neither cancelled baseline nor saved
unqualified code establishes acceptance. UI gaps remain open pending qualification,
independent approval and actual native visual checks.

<!-- source190-installed-pending-native -->
CURRENT CHECKPOINT - 2026-09-12: source190 / native141 / guardian171 installed;
normal native acceptance is running. Source189 was a qualification snapshot only.
Manifest426ef5a110dfbe9dcb0667a112d9078fc1d932fb440da2c3122b9f194738f455.
Install190 passed32.789s, installed verification exit0. Runtime remains portable on E:.

DELEGATED-ACTIVITY-190: direct harness fix adds authenticated chat_work_activity v2,
preserving v1. Uses detached runtime/delivery ownership and bounded verified journal
creation/tail reads, no full history/round replay, new polling thread or model call.
Reports available/unconfirmed and bounded queued/working/returning/finishing/cleanup
rows for the exact capsule. Delivery thread shutdown makes status unconfirmed.
Nine distinct focused checks passed189; only two affected checks rerun after190's
delivery-lifecycle refinement. All passed, no surviving test threads. UI consumption
and NARROW-COMPOSER-188 repair remain pending in AR54, not closed by this backend.

NEW OPEN SESSION-OPEN-TIMEOUT-190: first pre-shutdown status read on idle188 timed out
in FirstPartyApplicationClient._openSession before shutdown/install mutations.
Screenshot native188-stop190-read-timeout.png shows Ready plus live-updates unavailable.
Bounded log tail showed live backend PID96 and later normal158-193ms reads; one
subsequent normal shutdown succeeded. Log rotation coincided, but cause is UNPROVEN.
No increased timeout, retry loop or speculative source workaround added. Investigate
with existing responsiveness/startup gap if it recurs. No model task was active.

Planned AR54: Codex author plus independent Codex reviewer, one bounded UI candidate
flow and at most one genuine repair; no repeated stalled Grok52review, broad provider
gauntlet or repeat formatting qualification. Exact candidate qualification/approval
and native visual proof required before closing UI findings. No overall10/10 claim.

Earlier checkpoints below are historical; this block supersedes installed state.

<!-- source188-installed-final -->
CURRENT CHECKPOINT - 2026-09-12: source188 / native141 / guardian171 is installed
and accepted. Routing 2.13.0 / discovery7. Runtime stays portable on E:.
Installation passed in 30.241s; installed verification exit0. Source manifest:
b7c775ae8e9b0a2e615fecc6274ed72b6e15375ce0a112d000140793e23dcfd5.
Launcher17736 started 2026-09-12T21:39:38.1629606Z. Native Ready188.881s,
full acceptance231.894s, no page errors, all four resource counts zero.
Chat is restored to Rocko at its original1441x901 window; composer is empty,
QA fixtures removed and isolated-build permission cleared. No model task,
qualification, install or observation helper remains active. No overall10/10 claim.

CLOSED / INSTALLED IN THIS SLICE
- JAVASCRIPT-QUALIFICATION-RUNTIME-184: pinned, hash-verified Node interpreter and
  license inside the portable Linux runtime. Actual JavaScript regressions execute
  under existing containment/resource limits, with JIT disabled for the1GiB bound.
  Normal startup does not download it. Installer rejection/containment tests passed.
- UI-REGRESSION-GATE-185: UI JS/MJS/CSS/HTML changes now require an executable direct
  regression test. Test relevance still requires independent review and visual QA.
- TASK-HANDOFF-CONTEXT-49: coordinator guidance explicitly explains full verified
  original_request.content alongside the4096-character assignment. No authority or
  context limit increased; large-request reconstruction/repair regression passed.
- REVIEW-DIFF-CAPACITY-51: bounded input limits now cover actual served UI files
  (512KiB/16384lines); output limits/hashes are unchanged. All five real diffs passed
  native reads and Grok52tool execution. No verification bypass or speculative cache.
- CHAT-MARKDOWN-ASSET-48: exact five AR-authored files are installed after independent
  approval. Completed assistant replies render basic bold/code/lists/paragraphs;
  user and streaming text stays literal. Raw HTML is inert; malformed/long replies
  remain readable. New module is served with the correct JavaScript MIME type.
- MASTER-BOOTSTRAP-DUPLICATE-184 removes one redundant cached snapshot head query.
  It does NOT remove a full replay and has no demonstrated startup speed gain.

AR SELF-BUILD / REVIEW EVIDENCE
Candidate candidate-plan-9b3c8577a8dcfe82a91f13866f567764, tree
f3a08a68c27d169dec821a5c9527d1c238f9f54f9047f885d85eca24e5eadc5c.
AR51 baseline1test/1failure reproduced the defect;89candidate+6host checks passed.
AR53 reused that exact candidate without build/baseline/qualification reruns. Main
created a Grok4.6 xhigh evidence worker (76.645s) and fresh independent Codex reviewer
(93.836s), using supported per-capsule routes without changing the global profile.
Reviewer inspected summary/all five complete diffs and recorded approval:
capsule/native-chat-format53-reviewer / native-chat-format53-reviewer-independent-verdict.
Workflow native-main-chat-format-review-20260912-53 accepted263.606s, completion
fully delivered385.887s/all resources0. Final idle audit131events/45artifacts,
no missing operations or canonical audit writes, indexed SQL snapshot2.034ms.
This was an ASSISTED recovery and explicit reviewer rerouting, not automatic failover
or proof that arbitrary unattended coding is complete. AR authored the app changes;
Codex directly repaired the harness and integrated only the exact approved app bytes.

VALIDATION / VISUAL LIMITS
31 distinct focused harness checks184-187 plus four affected integration tests188
passed, no surviving threads. The four integration tests took7.290s overall
(pytest5.52s); the95candidate/host qualification checks were not repeated.
Native188visual check passed:46 actual formatted assistant messages,33strong/143code
nodes, zero formatted user messages; native1441x901 and940x760 fixtures showed local
code scrolling and zero document horizontal overflow, preserved draft/code whitespace,
inert HTML and readable malformed/long input.135,000-character fallback used one node
and measured0.1ms in that observation. Three screenshots were visually inspected.
These checks establish formatting behavior, not a complete UI or four-distro pass.
The temporary fixture's labels contained tester-authored mojibake; they were removed
and the helper labels corrected to ASCII. This was not app-text corruption.

NEW OPEN: NARROW-COMPOSER-188
Visual inspection caught partial Send-button clipping at940x760. A separate native
check of REAL chat without fixture confirmed button bottom749.589 versus its hidden-
overflow panel bottom744.000: about5.6px clipped. Composer bottom761.589, panel
scrollHeight502 versus clientHeight484. Existing conversation-layout transcript
min-height180px plus nonshrinking composer/chrome exceeds the panel's height; those
layout rules were not changed by the formatting patch. This requires the next bounded
AR-authored UI repair, including actual vertical visibility checks, not another
formatting test. Evidence:native188-real-narrow-composer.json/png.

STILL OPEN / NEXT PRIORITIES
1. Repair short-window composer visibility and H10-DELEGATED-CHAT-STATUS-49: Chat
   reports Ready/Response complete while owned delegated work is active. Show actual
   workflow progress and failure detail; retain access to saved tools/evidence.
   Raw workflow JSON presentation is also still recorded as a UI gap.
2. GROK-REVIEW-TIMEOUT-52: summary and all five diffs succeeded (19.057s total), then
   the next model call returned no completed response for the remaining225s of its
   300s task budget. No verdict was recorded. Trace does not distinguish upstream
   reasoning latency from provider/CLI stall. Explicit53route recovery does not fix
   Grok xhigh review reliability or establish automatic fallback.
3. STARTUP-LATENCY / portable cold reads:188Ready188.881s versus187180.508s. No speed
   gain claimed. Keep integrity validation and E: portability; no storage migration,
   WSL update, cache shortcut, or speculative concurrency tuning performed.
4. Original Python interpreter crash cause remains unknown: retained fatal tracing
   is installed, but no original matching traceback/reproducer. No crash/GC workaround.
5. Broader unattended coding/repair and four-distro creative/UI backlog remain open.

TESTER CORRECTIONS / TIME ACCOUNTING
AR48scope omitted the required static-asset registration file; AR49main used an
unnecessary candidate-read path despite full original context. AR50was contaminated
by tester UTF8/cp1252 input corruption and a live full-scan audit holding a22.420s
read lock. QA JSON reads now explicitly useUTF8; audits use the existing indexed
owner-stream/correlation key, a1s read deadline, guaranteed close, and only run after
terminal completion/idle. Re-auditing49 preserved all151event hashes/50artifacts while
reducing the SQL snapshot from71,397.543ms to4.243ms. That is QA efficiency, not a
production startup improvement. Do not conceal these failed attempts or repeat them.
No local/OpenRouter inference this slice; retained OpenRouter spend$0.06470370/$4.

Evidence directory:artifacts/qa/harness-readiness-20260907/ (batch184-188, preflights,
install/launch/native188acceptance, main51-integration files, main53-reviewed-candidate,
main53-review-result, operation-audit-main53-final, main52-review-diagnosis,
native188-chat-markdown.json and screenshots, native188-real-narrow-composer.json/png).
This checkpoint supersedes older status/running text below; earlier blocks are history.

# Remaining harness work — 2026-09-12

<!-- source183-installed-final -->
CURRENT 2026-09-12: source183 / native141 / guardian171 installed and accepted.
Routing2.13.0/discovery7. Launcher1604 at2026-09-12T19:25:59.5477341Z.
Install29.192s, installed verification0; source manifest
08ceec8ea57bc5befdf1a59592549effa7334047f79b5cb8fbe66e542d8564d0.
Native Ready154.835s/full176.075s, no page errors and
all four workload/activity/process/cleanup counts0. Native Chat is restored to Rocko;
composer empty, QA build permission cleared. No model workflow or install remains active.
USER DECISION: keep AR portable on E:. No SSD migration, WSL update, registration
change or export is pending. The storage proposal is not selected.

CLOSED AND INSTALLED in this continuation:
- RESOURCE-CONFIG-HASH-180: even unchanged configuration verifies the saved budget
  and quota SHA256 before reuse. Corrupt hashes fail before state/file changes.
- CRASH-TRACE-RETENTION-181: fatal Python output has its own locked log, enabled
  before application imports. Three archives retain the last2MiB each, preserve
  timestamps, and survive clean restarts; links/nonregular files are rejected.
  Isolated real abort verified capture. This repairs evidence retention, not the
  original interpreter crash's unknown cause. No core/crash retry/GC workaround.
- FAILED-QUALIFICATION-DIAGNOSTICS-182: valid failing test receipts retain counts;
  passing still requires successful tests, return code and clean containment.
  Failed diagnostics expose at most4096UTF8bytes from a verified saved log. Malformed,
  contradictory, oversized or duplicate records cannot confer acceptance.
- VME-PROJECT-NUMERIC-46: AR authored the shared finite-number overflow conversion
  and public-save regressions. Exact two independently approved files installed183.
  Huge signed numeric values now raise field-specific ValueError; rejected saves,
  existing NaN/inf JSON rejection, valid values and stale-token conflicts are preserved.
48 distinct focused harness/integration checks passed across180-183, no surviving
threads. AR's separate candidate qualification passed88candidate+6host checks;
integration reran only its8public regressions, not the full qualification again.

AR47 MILESTONE: native Chat -> main-created Codex worker -> Grok4.6 xhigh reviewer ->
main completion. New source182 candidate built and qualified once; baseline8tests,
14assertion failures including subtests/0errors reproduced the overflow. Accepted at
523.607s, delivered578.097s/all resources0. Candidate
candidate-plan-b19d8e7fe8ff659e8244c691fe8d7e20, tree
2721164f6059fd86d80b998169fbcd194321a97746f5a53adbfd1fa673ae3bf5.
No steering after dispatch and no repair round needed. The initial objective supplied
Grok's saved46finding, so this is successful autonomous execution of an ASSISTED
follow-up repair, not proof of arbitrary unattended coding or automatic repair loops.
The final audit verified178events/64artifacts, no missing operations/canonical writes.
AR46 remains rejected/blocked: three test assertions expected the wrong existing
NaN/inf error text. Grok correctly rejected it; the repair round exhausted the600s
workflow budget.47 used1200s for up to four300s stages, correcting the QA job budget;
per-task limits, retries, permission gates and production defaults did not increase.

STILL OPEN:
1. Original Python interpreter crash cause: no original core/fatal traceback or
   matching reproducer. Retained tracing and qualified containment now protect the
   next necessary real-work observation; no speculative runtime workaround.
2. STARTUP-LATENCY / cold reads on portable storage. Measured182 resource setup29.943s,
   including29.058s full SQLite integrity_check and only0.159s import/main entry.
   E: is a USB HDD; active runtime~64.94GiB. This identifies a constraint, not all
   startup cost or a measured speed gain.47audit SQL snapshot took19,596.615ms.
   A two-read private-copy cache check (2MiB vs16MiB) took1.559619s vs1.375217s.
   Logical reads halved but physical bytes stayed12,124,160. No cache tuning was
   shipped on that evidence; integrity checks remain intact. Optimize within E:.
   Required183restart measured28.341s resource setup and27.706s integrity check;
   fault log remains empty. Normal run-to-run variation is not a cache-tuning gain.
3. Broader unattended coding and automatic repair reliability.47 is a useful accepted
   repair, not a10/10 claim. Use necessary bounded app work for future evidence;
   do not replay46/47 or repeat broad passing suites just to raise the rating.
The four-distro/creative/general-UI backlog remains open where recorded. The actual
47terminal screenshot still shows literal Markdown (H10); this is not a full UI pass.
No OpenRouter/local inference this continuation; retained OpenRouter spend$0.06470370/$4.

Evidence: artifacts/qa/harness-readiness-20260907/ (batch180-183, Linux preflights,
install-preflight183, launch183, native183-acceptance/chat screenshot, main47-integration,
main47-integration-candidate, operation-audit-main47-final, native-main-project-repair-
20260912-47-observed/terminal screenshot, startup182-resource-timings, runtime-storage182,
integrity-cache183-profile). Storage detail:docs/reports/runtime/2026-09-12-RUNTIME-STORAGE-PLAN.md.
Earlier progress blocks are historical; this checkpoint is authoritative.

## Previous checkpoints

<!-- source179-installed-final -->
CURRENT 2026-09-12: source179 / native141 / guardian171 installed and accepted.
Routing2.13.0/discovery7; launcher19424 started2026-09-12T18:26:37.9103926Z.
Install28.378s, verification0, 688files/14,077,206bytes; source manifest
3a993c9249270a0a6a3b70fddb10fabcfbd944324f9fa0395908807e4645392e.
Native Ready160.794s/full181.376s; no page errors/all4resource
counts0. Chat restored to Rocko, QA drafts/build permission cleared. No model/helper work
or installation remains active. Native feedback acceptance:46.9s.

LIVE MILESTONE: review45 accepted474.247s, completion delivered540.016s/all4resources0.
The actual Chat request carried the exact saved candidate review permission. Codex read
the existing evidence; independent Grok4.6 xhigh recorded approved review
subtitles-review45-independent. Candidate-plan-3602523124820348e252c659e4e63eeb is qualified.
Codex integrated its exact two AR-authored files after saved-hash, qualification, review,
preimage and current-state verification. Both files are now installed. Original baseline:
8failures/0errors; qualification80candidate+6host checks passed. Final integration ran only
the8targeted subtitle regressions (all passed,0.539s,no threads), not the86checks again.
The final audit verified117events/38artifacts/no missing operations/no canonical writes.
This is an assisted FOLLOW-UP REVIEW success.42/43/44 remain failed/blocked historical
trials. It is not a new unattended end-to-end build qualification or a10/10 claim.

CLOSED, INSTALLED in this slice:
- GRAPH-CONTENT-AUTHORIZATION-01: capsule/full-graph reads enforce content authority.
- GRAPH-NAVIGATION-PAYLOAD-01: authorized directory excludes mailbox bodies; large-state
  retention and36-turn8K/16K context/archive/restart checks passed with deterministic models.
- SQLITE-READ-CONTENTION-42: release read transaction before JSON/hash verification;
  exact snapshot/integrity checks remain. Result append has one SQLite-BUSY-only retry
  with the same receipt, cancellation/deadline checks, and no repeated inference/tool.
- QUALIFICATION-RECEIPT-01: verified saved test counts available in author/review receipts.
- NATIVE-SOURCE-SYNC-01: source/native envelopes match the qualified guardian171.
- REVIEW-PAGING-LATENCY-43: optional16K review pages,32KiB serialized text ceiling,
  authoritative offsets and integrity checks; live45 completed within unchanged limits.
- FOLLOWUP-CANDIDATE-REVIEW-AUTHORIZATION-44: local user may explicitly grant independent
  review of up to8 existing candidate IDs. No implicit cross-task grants, self-review,
  expired authority, rebuild/qualification permission or promotion of saved candidates.
- WORKFLOW-PERMISSION-FEEDBACK-44: bounded verified unresolved task/tool names appear inline,
  with no arguments; approved/stale/foreign records excluded.8backend+89UI checks passed.
  Installed native check used real saved44evidence; visual path: native Chat notification to Process, Rounds and reviews, then Inspect.
  The first QA attempt left Rounds and reviews collapsed; its timeout was a test
  interaction error. The follow-up corrected locator waits and CSP-incompatible test
  evaluation without changing app code or repeating model/qualification runs.
  New review fields and unsent composer draft survived switching tabs; QA state cleared.
  Composer no longer clones conversation state again just to synchronize permission fields.
- VME-SUBTITLE-NUMERIC-OVERFLOW-01: AR-authored, independently approved conversion fix and
  regression tests installed; huge integers produce field-specific VmeSubtitleError.

STILL OPEN, not erased by these fixes:
1. Original Python interpreter crash cause: no original core/fatal traceback or matching
   reproducer. Fault tracing and previously qualified child containment remain enabled.
   Capture evidence on a necessary real-work recurrence; no speculative runtime workaround.
2. STARTUP-LATENCY-01 / cold reads: measured resource setup30.477s and Python serve48.089s
   on174. Private full-route cold DB profile3.624s supports I/O contribution, not the whole
   cause. Final45audit's bounded SQL capture took20,153.308ms, unlike warm44's0.679ms;
   transaction shortening does not qualify cold-read speed. Keep integrity checks.
   Guardian CNG hashing microbenchmark improved; full startup has NOT demonstrated a gain.
3. Broader unattended coding qualification:45 reuses42's candidate and operator-specified
   review scope. A fresh build-to-review workflow without that assistance remains unproven.
   Use a necessary next small app repair for this evidence; no blind42/43/44 replay,
   extra deadline inflation, duplicate candidate qualification or broad unchanged suites.
The four-distro/creative/general-UI backlog, including H10 historical raw notifications/
literal Markdown, remains separate and open where previously recorded.
No OpenRouter/local inference added; retained OpenRouter spend$0.06470370/$4.

Evidence: artifacts/qa/harness-readiness-20260907/ (batch179, candidate-source-179,
linux-preflight179, install-preflight179, launch179, native179-acceptance,
native179-feedback-acceptance and native screenshots; main45-integration,
main45-integration-candidate, operation-audit-main45-final, review45-observed).
Detailed narrative:docs/reports/harness/2026-09-12-HARNESS-REMAINING-GAPS.md. Earlier progress blocks below
are historical snapshots; this block is authoritative for the installed checkpoint.

## Historical investigation and intermediate checkpoints

This operation started at 15:56:32 UTC to address the four remaining categories from
source170: interpreter crash cause, long context/archive/large state, startup/read
performance, and broader unattended qualification. Codex directly repaired the harness.
Source172 native acceptance passed. Trials42 and43 failed. The follow-up fixes in
source173/174 passed qualification. Follow-up authorization fixes in176 are now installed
and native acceptance passed. Review45 is running;178's permission feedback is qualified.
This is not a10/10 claim.

## Implemented and qualified

- **Graph authorization:** `orchestrators.read` snapshot and capsule detail previously
  bypassed the capsule `read_content` checks already enforced by transcript/inbox.
  Full graph reads now require access to every capsule. The explicit directory view
  returns authorized capsules and related graph records, with mailbox counts only.
  Capsule-detail reads enforce `read_content`. Tests cover UI, main-capsule and unrelated
  principals, explicit sharing, revocation, and absence of private objectives/messages.
- **Navigation payload:** Process/Team/Context/Artifacts/Evidence/Manage and Work Schedules
  request the directory view. It never serializes mailbox message bodies. A real retained
  graph with ten capsules and eighty roughly30KB messages exceeds2MiB; its directory is
  under one fiftieth of the full response. Reopening the authority preserves metadata
  and the exact retained messages. Full graph semantics and paged inboxes remain separate.
- **Long conversations:** two36-turn deterministic harness runs, with advertised route
  contexts8192 and16384 tokens, produced repeated checkpoints. The last request fits its
  budget; the initial message leaves active context but remains exactly searchable and
  recallable from canonical history. Reopening and replaying the original completed
  request performs no new model call. This qualifies harness behavior, not local-model
  reasoning quality or arbitrary unbounded history.
- **Guardian hashing:** large file verification now uses Windows CNG streaming SHA256.
  All original size, path, byte-count, expected-digest and replacement checks remain.
  There is no new dependency or skip-verification cache. Empty/abc/million-a vectors and
  chunk boundaries pass. A128MiB release sample produced identical digests in1951ms
  (software) and1395ms (Windows). This is a hashing sample, not full-startup evidence.

Qualification: one large-state check passed in171; a fixture serialization mistake was
corrected, then fourteen remaining Python/API checks passed in172 (108.80s, no threads).
Twenty-one affected UI checks passed (0.859s). Guardian qualification passed twelve tests,
Clippy with warnings denied, release build and actual replacement/rollback/tamper/handoff
scenarios; its explicit ignored benchmark also passed. Passing unchanged suites were not
repeated. No paid model or local-model qualification was used for these checks.

## Interpreter crash diagnosis

The earlier Python3.14.7 crash resolved to `_PyTuple_FromStackRefStealOnSuccess`, with an
invalid address0x60 in the workflow dispatcher thread. No core or Python fatal traceback
was captured at that original failure. The examined upstream reports do not establish a
matching cause: CPython issue141784 concerns a32bit3.15 profiling configuration; issue154318
concerns a different tuple-hash stack overflow. Neither justifies an AR workaround.

Fault-stack capture is already enabled with `-X faulthandler`. Source170's Linux child
containment remains qualified. The crash cause stays **unresolved pending a reproducer or
new diagnostic evidence**. Do not replay Grok35, disable GC, lower concurrency, change
interpreters or add speculative retries to conceal the crash. A recurrence during necessary
real work should preserve its fault stack and exact operation/ownership records.

## Startup observations

The previous source170 serve milestones total35.254s, including24.963s constructing the
fabric (19.421s reconstructing the master graph and4.705s operation-directory startup).
The native observer measured128.291s to Ready; these are different observation boundaries.
The old isolated warm graph profile was3.790s, so it does not explain cold live delay on its
own. A65MB/16,475-event database and the1.28GB rootfs are retained. Integrity checks were
not removed. Source172 measured164.320s to Ready and40.295s inside Python serve, including
28.233s in fabric initialization. The CNG hashing sample did not demonstrate a full-startup
improvement. Source174's shell timestamps will split settings/resources/checkpoint/import
time during its required restart.

## Installation and next acceptance

Guardian171 was applied by the existing native transaction, which reached `activated`.
Rollback binary and envelope backups remain. Source172 installed in40.785s and passed
installed verification (686files/14,057,146bytes).

- source manifest: `f83739c1af07457fc8ba28a5fb3d057089ae0cf8a3623b757e95bfc09b6542f0`
- guardian SHA256: `fbdfb2b1ee28bf73424a7b87e46bf08fb7dbfd1198ca31fb07e9c75e94843f00`
- native host remains141; routing remains2.13.0/discovery7.

The fresh trial is `native-main-subtitles-20260912-42`: AR main coordinates a Codex author
and independent Grok4.6 xhigh reviewer. The app defect is a large integer subtitle input
raising raw `OverflowError` instead of field-specific `VmeSubtitleError`. Its baseline is
reproduced. Scope is one isolated candidate repair, two candidates maximum, one review
repair round, no installation/shared-source writes or harness edits. Main41 is not replayed.

### Follow-up findings

Native172 Ready164.320s/full192.968s, all4resource counts0, no page errors. Team/Process/
Schedules directory reads all passed at142,992bytes for90authorized capsules/340retained
messages, without mailbox bodies. Screenshots inspected; Process's inner workflow list
was still loading at capture, so that screenshot is not full workflow-list acceptance.

Trial42 blocked at466.212s overall because the author reached its300s task limit. It had
already prepared `candidate-plan-3602523124820348e252c659e4e63eeb`: baseline8tests/8failures/
0errors, qualification80candidate+6host tests and all3checks passed. It then read full state
and the successful log before timing out on its next model turn. The qualifier descriptor
incorrectly named `qualification_outcome.accepted` although the compact response exposes
`accepted`; verified test-count summaries were absent from that author response.

Completion delivery failed at16:42:07UTC with SQLITE_BUSY during result_record, overlapping
the live diagnostic audit (finished16:42:10). Its reader transaction included JSON/hash
verification. The audit now releases captured rows and heads before that CPU work.
Product full-stream/page reads had the same pattern and now release their read transaction
before verifying the captured snapshot. New concurrency regressions prove a writer can
commit while verification pauses, without changing the reader's captured head or events.
One extra model-observation receipt write is allowed after SQLite BUSY, using the same
command/result/artifact. Inference and tool effects never repeat; other errors and exhausted
retry remain failures. Tests cover failure before commit and a lost commit acknowledgement.

The qualifier now returns hash-verified count summaries and correct instructions. Source173
also aligns the new guardian source/manifest with the installed source archive and adds
five fixed bootstrap timestamps without spawning helper processes. Forty focused checks
passed55.05s/no threads. These fixes are included in installed174. Review-only workflow43
reused42's successful build/checks; it cannot turn42 into an unattended success.

Review43 also blocked on its independent reviewer's300s task budget. Grok4.6 xhigh read
the saved summary, both diffs and three4KB pages from the13KB source file; it requested
another state read after the summary. Its model turns took approximately37,15,35,40 and
78seconds before the next turn exceeded the budget. No independent verdict was recorded.
Completion delivered at701.884s overall and all4resource counts cleared. The candidate
remains qualified, isolated and unapproved. Neither42 nor43 is an unattended success.

The tool instructions required reviewers who started a file read to finish every page,
even when they already had a complete diff and only needed surrounding context. Source174
clarifies that distinction and allows an explicit limit up to16384characters. The default
stays2048; escaped UTF-8 content is capped at32KiB, leaving room inside the existing64KiB
tool envelope. The returned next_offset is authoritative when the byte cap shortens a page.
Exact full-file/diff hashes, independent verdict requirements and both deadlines remain.
Fifty focused checks passed21.48s/no threads, including exact Unicode/control-character
reconstruction, the small default, large ASCII pages, schema/API bounds, integrity refusal
and role/tool boundaries. No extra inference, build or candidate test execution was used.

Source174 installed in47.005s; verification passed686files/14,060,476bytes. Its source
manifest SHA256 is830e871dc673295fe932e92725f98a9288e1775c698ee61239fad86b71e7ae05.
Guardian171/native141 and routing2.13.0/discovery7 are retained. Native acceptance passed:
Ready180.524s/full211.639s, no page errors/all4resource counts0. The actual Process workflow
directory loaded14.100s with eight options. Chat and loaded Process screenshots were
inspected; the helper restored Chat rocko/empty draft. The installed candidate_file
endpoint returned all13,083characters with the exact saved SHA256 in one read. This was
read acceptance only, with no model call, build, test replay, approval or promotion.

The final startup trace records shell entry46.122s after launch, settings1.681s, resource
configuration30.477s and checkpoint0.671s. Python serve48.089s includes34.279s fabric
construction (25.925s master graph and6.847s operation directory). Guardian Ready is
132.911s; UI Ready uses a later boundary. Resource configuration imports and a full
SQLite integrity_check are inside its measured stage, but the dominant inner step is
not proven. The active resource database is12,165,120bytes. Do not remove its integrity
check or alter persistence based on this stage timing alone.

## Remaining limits and next bounded work

- The original interpreter crash cause remains evidence-blocked: no matching reproducer,
  core or original fatal traceback. Preserve fault tracing and qualified containment.
- Startup and first-page reads remain too slow. Profile the measured resource-preparation
  stage and cold graph replay; preserve integrity checks. No full-startup gain is claimed.
- General unattended coding/review is not qualified.42's author and43's Grok reviewer
  timed out before independent acceptance. The new receipt/page mechanics are installed
  and deterministic/read acceptance passes, but there has been no live model rerun after
  these changes. Avoid repeated full builds or automatic deadline inflation. Any next
  targeted review should reuse the exact saved qualified candidate and label assistance.
- The subtitle app bug has an AR-authored tested candidate, but remains unapproved and
  uninstalled. Four-distro/creative/UI completion is separate from this harness slice;
  existing literal Markdown/raw notification findings stay in the canonical backlog.

After that acceptance, targeted review44 was launched once against the newly installed
receipt/page changes, retaining the saved candidate/tests and existing deadlines. Its
result is pending; no new candidate or test execution is authorized in this trial.

Resource diagnosis on a private SQLite backup took1.169s to capture; imports0.182s and
unchanged configuration/integrity validation0.120s. The profile does not reproduce the
cold30.477s stage. The call omitted phase-route reconciliation; that bounded mapping
construction remains separate from this measurement. No live canonical writes or skipped
validation were used. Evidence:resource174-profile.json/.txt and profile_resources174.py.
A second, distinct diagnostic included the existing phase/provider mappings and requested
cache eviction only for that private backup. It read12,165,120physical bytes and took
3.624s, with3.500s in SQLite execute calls. This supports a cold-I/O contribution but
does not reproduce all original filesystem/startup conditions or the full30.477s delay.
No cache eviction, configuration write or SQLite command was issued to the live database.
Evidence:resource174-cold-profile.json/.txt and profile_resources174_cold.py.

Review44 ended blocked at495.317s and delivered572.451s/all4resources0. Contrary to an
initial commentary inference, it did not time out: Grok attempted an approved candidate
review within its task deadline. Its tool call lacked authority because the candidate
originated in42's different user-request grant. Grok model turns took36.142s,11.281s,
145.365s and68.603s; the new page sizes worked. No approval was actually recorded.

## Explicit follow-up review permission

Source176 adds optional review_candidate_ids to local user build permissions, limited
to eight unique existing candidate IDs. Only independent review can use this extra scope.
Unlisted candidates, self-review, baseline/qualification of those candidates, promotions,
model-created grants, expired grants and changed request/workflow identities remain denied.
The saved H1 grant retains exact request binding and replay identity. No prompt parsing,
automatic cross-task trust or permission inheritance from arbitrary earlier messages.
Chat and manual-workflow UI expose a collapsed Review saved work field. Draft state is
retained across mounts, validated before send, sent once and cleared with the request's
build permission. Manual permission reads report the authorized IDs explicitly.

175/176 qualification passed37distinctPython checks and135distinctUI checks. During
qualification we corrected optional-field compatibility, mutation of an immutable API
response, and a missing served route for the new UI module. The existing real candidate
qualification caught that missing route before installation; its final73candidate and
6host checks passed. This was an independent test fixture, not a rerun of candidate42.
176 installed29.839s/verification0 (687files,14,067,451bytes); manifest
eb04a90674c3db18c1f0b619cb32d06ed791720684971e9c0844cc7dfab6f0b3. Native Ready157.323s/
full183.093s, no page errors/all4resources0. Launcher20800 at18:04:27.7255347Z.
The actual Review saved work draft screenshot was inspected and the sent45request was
verified to carry its exact review_candidate_ids.45 remains in progress; do not infer a vote.

Source178's feedback fix is qualified but uninstalled. It exposes the workload/tool names
of unresolved approval requests in the bounded partial-work notice, without arguments.
It verifies invocation hash, graph owner, original worker binding and current attempt;
already-approved calls are excluded. The native run panel renders this notice. Eight
distinct backend checks passed (one in177 and seven in178);89affectedUI checks passed.
The first new fixture incorrectly used42above its value limit10; corrected to4 before
rerunning remaining cases. There is no new inference retry or generic exception suppression.

No further broad tests are needed. Finish45 and inspect its saved verdict/completion;
then install the qualified feedback fix with any independently approved exact app repair.
Do not rebuild/requalify candidate42 or replay42/43/44. Original crash cause and cold
startup performance remain evidence-limited; do not add speculative runtime/cache changes.
No OpenRouter/local inference was added; retained spend is$0.06470370 of the authorized$4.
Installed launcher21576 started2026-09-12T17:23:35.6633436Z. NativeCDP9229/public10190.

Evidence lives in `artifacts/qa/harness-readiness-20260907`: batch171/172, Linux preflight
receipts/XML, ui171-tests.txt, guardian171 qualification/benchmark/prepared/installed files,
install-preflight172, launch172 and the new trial42 files. All findings are also entered in
the canonical `2026-09-06-OVERALL-READINESS-SCORECARD.md`.
