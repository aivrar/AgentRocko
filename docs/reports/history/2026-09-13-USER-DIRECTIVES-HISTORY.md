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

<!-- review-diff-capacity-51-qualified187 -->
NEW REVIEW-DIFF-CAPACITY-51: Clean AR51 prepared candidate-plan-9b3c8577a8dcfe82a91f13866f567764,
treef3a08a68c27d169dec821a5c9527d1c238f9f54f9047f885d85eca24e5eadc5c.
Baseline1/1failure/0errors; qualification89candidate+6host passed. Grok xhigh hit300s;
all three larger existing-file diffs were refused by128KiB/2048line caps. It then
read scattered file pages and redundant successful logs; no verdict was saved.
AR51blocked/delivered751.027s/all4resources0; final audit196events/68artifacts.
Direct187 raises bounded diff INPUT caps to512KiB/16384lines (covers existing UI
assets); output remains16384characters/32KiBescaped, exact full-file hashes verified.
9focused checks passed4.544s/no threads: large real sealed fixture, oversize rejection,
tampered-source/candidate rejection, Unicode/line endings and output paging.
31direct focused checks passed cumulatively184-187.187installation in progress after
normal186shutdown. AR52 review-only is prepared: reuse existing qualified51candidate,
no new build/baseline/qualification, use compact diffs once; review permission exact
candidate via native UI. No52dispatch yet. App formatting remains uninstalled.
Additional observation: main51completion tried forbidden child read_content calls;
it could use saved operation outputs instead. No permission expanded for that detour.

<!-- source186-ar51-active-clean-tester -->
CURRENT2026-09-12:186/native141/guardian171 remains installed/accepted.
AR51 ACTIVE native-main-chat-format-clean-20260912-51;
request chat-9b1108ce-078f-4f3d-a0c4-145a259965f2; observer17760.
Main reused existing49team and dispatched in2tools; returned81s/observedcompleted91.859s.
Exact UTF8 source data verified before dispatch. No live SQL audits; use normal
native UI observer until terminal/delivered/all4resources0. Audit helper now uses
indexed owner-stream correlation queries and a1s progress deadline;50was contaminated
by tester UTF8 corruption and22.4s full-scan read lock, not a clean AR test.
AR51 must qualify and obtain independent Grok review before source integration.
Next app bundle187 remains unused. If accepted, verify actual native rendering with
verify_chat_markdown.py187 after installation. Startup latency and H10delegated
progress remain open. No other model/inference/provider changes.

<!-- qa-audit-and-utf8-50-corrected -->
CURRENT2026-09-12:186 remains accepted; AR50terminal blocked, delivered469.218s,
all4resources0. No new candidate/qualification/review/promotion. Do not rate50as a
clean AR recovery test: TWO TESTER DEFECTS contaminated it.
QA-UTF8-50: Windows QA JSON reads used default cp1252 on UTF8. This repeatedly
corrupted the supplied patch's middle-dot character. Original AR48 text and actual
source matched;50worker copied the corrupted input and correctly received
patch old must occur exactly once. Fixed explicitUTF8 reads in run_native_main_trial
and integrate_media38; rebuilt input from verified original artifact and validated
every preimage/addition hash. No fuzzy patching or altered source acceptance.
QA-AUDIT-LOCK-50: live SQL audit searched correlation_id without its indexed
stream_id prefix, holding a22.420s read transaction. This overlapped database-is-locked
logs and worker harness_storage_busy/OperationalError. Fixed audit to exact owner
stream/correlation index,1s SQLite progress deadline,100ms busy bound and guaranteed
connection close. Full audits are now only after idle. Indexed49re-audit preserved
all151event hashes/50artifacts, SQL snapshot4.243ms versus prior71,397.543ms;
this is QA efficiency, not a measured production startup gain. Final50audit verified
128events/42artifacts after idle. The failed safe-regex alternation request was a
model tool-use error; do not confuse it with the tester-induced database lock.
AR51 prepared as a clean ASSISTED follow-up. Reuses four verified AR48changes plus
AR50's valid static asset patch; all five preimages/added hashes verified. No direct
app edits by Codex, no51dispatch at this checkpoint. No more live SQL audits.

<!-- source186-accepted-ar50-active -->
CURRENT2026-09-12: source186/native141/guardian171 installed and accepted.
Launcher22824 at20:28:27.7208540Z; Ready173.023s/full207.326s; no page errors,
all4resource counts0 before dispatch. Manifest458644d5494480a5d9fac2c8926ac4b3b39eea5ec97f0c5e793985f98fa6e584.
AR50 ACTIVE:workflow native-main-chat-format-context-20260912-50,
request chat-07803037-69e8-48ba-8f73-e9e97e2dc290,
operation workflow-2cd8b2c6107cc83fbc0c86a568762aed-r0; observer session27723.
Main reused49author/reviewer and queued in3tools, finished its turn134.153s.
Do not replay or externally steer. Wait for independent review/completion/cleanup;
only integrate exact approved files. Intended next app bundle187. Native visual
helper verify_chat_markdown.py takes batch number. App formatting is NOT installed.
22focused direct checks passed184-186. AR48 rejected on missing static asset route;
AR49 blocked on an unnecessary author-read instruction. Both delivered/all resources0.
TASK-HANDOFF-CONTEXT-49 clarification installed186; live efficacy remains unproven.
Keep portable E:. No storage migration, local/OpenRouter inference, or additional
model permission. Original crash cause, startup latency and H10delegated progress
remain open. Seedocs/reports/ui/2026-09-12-CHAT-FORMATTING-AND-JS-QUALIFICATION.md.

<!-- source186-qualified-ar49-final -->
CURRENT2026-09-12:186 qualified22focused checks cumulatively184-186;1strengthened
large-original-request reconstruction/repair check passed6.825s/no threads.186install
is in progress after normal185shutdown. AR49terminal blocked(review_blocked:harness),
no candidate created, delivered557.854s/all4resources0. Final audit151events/50artifacts.
Grok rejected the missing author-read path; that path was unnecessary because full
supplied source data was already in original_request.content. Clarified coordinator
handoff guidance is included in186. No added tools/permissions or increased limits.
AR50 is prepared, not issued: reuse existing idle Codex/Grok capsules, use original
request data explicitly, then qualify/review one focused asset-registration repair.

<!-- task-handoff-context-49 -->
NEW TASK-HANDOFF-CONTEXT-49: AR49 main noticed the4096-character assignment limit,
but instructed its author to fetch old candidate_file/candidate_diff actions that
are reviewer-only. Author returned blocked without creating a proposal/candidate.
Full14,423-byte original user request, including exact saved changes, was already
hash-bound in the workflow and supplied to each worker/reviewer as
original_request.content. The data was not lost; coordinator/author failed to use it.
Direct harness guidance now explicitly describes that existing context, without
expanding permissions or prompt limits. Strengthened the existing reconstruction/
repair test to use a root request larger than4096 characters. These local changes
are pending focused qualification/install. Grok review of49 is still running.
Evidence:operation-audit-main49-handoff.json119events/41artifacts; verified author
output5bf3560b3773ddbd924859bfe1dae873154fda73ef7186d68b9e85c7c9d8ece0.
Do not call this a missing original-request archive or grant extra review authority.
A separate author need to inspect prior candidate files directly remains a future
capability-design question, not a prerequisite for reusing source already supplied.

<!-- ar48-blocked-ar49-prepared -->
CURRENT2026-09-12:185/native141/guardian171 remains installed. AR48 terminal blocked;
author hit300s. Baseline1test/1failure reproduced original bug; qualification89candidate
checks/1failure/0errors and6host checks passed. The sole failure is unserved new
/ui/chat-markdown.js. Its JS behavior test passed. Existing import gate prevented a
broken UI from installation. No Grok review ran; no candidate integrated. Completion
delivered at609.533s and all4resources0. Final audit138events/48artifacts verified.
Task-design correction: optional new UI module requires its static served_ui.py entry;
our four-file scope excluded it. AR49 prepared as ASSISTED reuse of verified prior
AR changes plus this asset entry, under the existing limits. Not issued at this block.
No blind timeout retry or weakened acceptance. This does not prove unattended repair.
Startup185 narrow read-only graph profile:1955events/239capsules,0.029s warm SQL,
0.648s hash verification,5.705s instrumented pure replay. Full private DB backup was
stopped at15s; no canonical writes or further backup. Cold master26.806s includes
additional latency; no startup speed gain or validation shortcuts claimed.
NEW tracked integration issue CHAT-MARKDOWN-ASSET-48 remains open until approved
repair installed and native UI verified. Worker deadline exhaustion remains an
observed limit of this task, not grounds for automatic re-execution of effects.

<!-- source185-accepted-ar48-active -->
CURRENT2026-09-12:185/native141/guardian171 accepted; Ready166.927s/full195.484s,
no page errors/all4resources0 before dispatch. Launcher12516 at19:56:51.6215890Z.
AR48 issued through native Chat:chat-38def080-a9e5-4734-abb9-4ec5bd724b71, workflow
native-main-chat-format-20260912-48. Do not replay or externally steer it.
CORRECTION: the second master graph snapshot read already used a verified in-memory
cache. Removing it avoids one cached head query, not a full event replay.185master
stage26.806s vs18324.355s; no measured startup gain. Browser trace showed transient
Settings unavailable during initial API timeouts; recovered automatically to Ready.
Private first-reconstruction CPU profile is running to separate work from disk cost.
Runtime/gate fixes are installed and21targeted checks passed; original crash cause,
portable startup latency and broader unattended coding evidence remain open.

<!-- source185-installed-acceptance-pending -->
CURRENT2026-09-12:185/native141/guardian171 installed; native acceptance pending.
AR48 chat-formatting task prepared, not issued yet.21targeted checks passed across
JS runtime installation/containment, UI regression gate and master-bootstrap reuse.
No containment limits increased. Keep portable E:; no migration. See
docs/reports/ui/2026-09-12-CHAT-FORMATTING-AND-JS-QUALIFICATION.md for this active slice.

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

<!-- portable-runtime-user-decision-20260912 -->
USER DECISION: Keep AR portable. Runtime, app and source remain on E:.
The SSD migration proposal is not selected; no migration, WSL update or registry
change is pending. STARTUP-LATENCY remains open for measured software optimization
within the USB HDD layout. This choice does not close the measured cold-read issue.

<!-- source182-installed-review47-next -->
CURRENT2026-09-12:182/native141/guardian171 installed and accepted. Install29.422s,
manifest8beb128c52df319415f010ad379feece956a7eeaaba2883834610ccea12dfcbe,
verification0. Native Ready162.55s/full182.02s/no page errors/all4resources0. Launcher
11540 at19:04:05.2352703Z. Runtime fault log initialized empty with held owner lock.
180/181/182 qualification:40distinct targeted tests passed, no surviving threads.
Source182 fixes unchanged resource-hash validation, retained fatal traces and failed
qualification counts/excerpts; the normal native entry point is proven. Exact resource
startup phase29.943s: imports/main entry0.159s; SQLite integrity_check29.058s. Keep full
integrity checks. Storage evidence confirms registered runtime on E:USB HDD. User storage
preference pending; no move/update/registry edit authorized or attempted. C has room for
a~65GiB runtime, but current WSL lacks --manage --move. Supported migration needs review.
AR47 is the next bounded follow-up to finish46's actual Grok-identified test defect,
with current source182, Codex author/Grok xhigh reviewer and two-file app scope. The QA
workflow budget is1200s for up to four300s stages (one repair), correcting the prior
600s test budget mismatch. Per-task/runtime limits, retry and permissions are unchanged.
No broad qualification repeats; original46 remains rejected/blocked/delivered.

<!-- source182-failed-qualification-feedback -->
2026-09-12:181 passed12targeted tests6.214s/no threads, including real isolated fatal
trace retention and CLI wrapper execution. Not yet installed. AR46 finished blocked at
724.737s and delivered801.61s/all4resources0. Grok correctly recorded rejection: the
candidate test asserted the wrong existing error text for inf/-inf/nan. Author completed;
review identified the exact3failed subtests and gave a bounded repair, then automatic
repair reached the600sworkflow deadline. Candidate is unapproved; no app bytes integrated.
Audit verified220events/78artifacts, no missing operation or canonical write; its SQL
capture took15,729.046ms, so cold-read latency remains open.
NEW FAILED-QUALIFICATION-DIAGNOSTICS-182: the behavioral gate conflated valid completion
with passing tests, dropping counts for normal failed runs. New parsing retains valid
failed counts while preserving rejection, return-code and containment gates; contradictory
or duplicate/malformed records still fail closed. Hash-verified author/reviewer summaries
include at most4096UTF8bytes of failed-test log tail, clearly diagnostic, never acceptance.
Tests qualify new failed, malformed and baseline cases plus one actual6host/1failing-test
contained fixture. This does not rerun AR46's85candidate checks or alter historical receipts.

<!-- source181-qualifying -->
2026-09-12: RESOURCE-CONFIG-HASH-180 fixed and qualified:12affected packaging checks
passed2.982s/no threads. Source181 adds fixed resource-startup timings to distinguish
entry/import time, full integrity_check and configuration validation on the next required
restart. NEW CRASH-TRACE-RETENTION-181: native service.c starts each service with > on
/tmp/linux_template/svc_app.log, erasing the previous fatal Python trace on restart.
Repair retains faulthandler output separately under AR_LOG_ROOT/python-faults, keeps3
archives capped at2MiB each, preserves nonempty traces across clean restarts, and holds
an exclusive nonblocking file lock while the service owns its trace descriptor. No core
creation, process supervision changes, crash retry changes or crash-cause claim.
Qualified wrapper will enable capture before importing the CLI; native141 remains.
New checks include an actual isolated abort with core disabled, ownership/link refusal,
bounded rotation and wrapper CLI exit. Source181 is qualifying;179 still installed.
AR46 reached independent review then a repair round; final result remains pending.

<!-- source180-active -->
2026-09-12: continuation of installed179. NEW RESOURCE-CONFIG-HASH-180: the startup
unchanged-budget fast path returns reused before checking saved budget/quota digests.
Reproduced in a private database with budget_sha256 zeroed; no live state mutation.
Direct harness repair pending. NEW VME-PROJECT-NUMERIC-46: public save_current with
output.fps=10**400 raises raw OverflowError; existing project/token remains unchanged.
AR main46 is the next fresh isolated author/reviewer trial for this necessary app fix.
Codex worker/Grok xhigh reviewer,600s workflow, original per-task bounds, no replay.
Only vme_project_store.py plus its new public-API unittest may change. Native179 stays
installed while the trial runs. Startup/cold-read diagnosis remains in scope; no broad
suite repeats, runtime workaround, integrity bypass or speculative timeout changes.
Evidence:artifacts/qa/harness-readiness-20260907/slice180-baseline-findings.json.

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

<!-- source176-installed-review45-active historical -->
CURRENT 2026-09-12:176/native141/guardian171 installed and native acceptance passed.
Manifesteb04a90674c3db18c1f0b619cb32d06ed791720684971e9c0844cc7dfab6f0b3;
install29.839s/verification0/687files14,067,451bytes. Launcher20800 at18:04:27.7255347Z.
Native Ready157.323s/full183.093s/no page errors/all4resources0 before the next trial.
Review45 is now running through the actual Chat Review saved work control. Its emitted
request includes review_candidate_ids=[candidate-plan-3602523124820348e252c659e4e63eeb].
Draft screenshot inspected; explicit permission travels with this request only. No build,
baseline/qualification replay or promotion permitted. Grok4.6 xhigh retains original limits.
Source178 is qualifying bounded partial-work permission feedback: unresolved approval
requests name task/tool, exclude already approved calls, verify graph/attempt/hash bindings,
and expose no arguments. UI renders that notice.177 fixture used42above its maximum10;
fixed fixture to4, rerunning only remaining cases.89affectedUI checks passed0.716s.
Finish45 once; do not launch another retry blindly. Preserve original42candidate/evidence.

<!-- source176-qualified-installing historical -->
2026-09-12:176 qualified10remaining checks66.13s/no threads. Together with175's27passed
checks,37distinctPython checks passed, including exact saved-review permission/expiry/
replay/independence and real candidate build qualification.135distinctUI checks passed
across focused follow-ups (no repeat of passing unchanged groups). Optional-field,
frozen-response and served-asset regressions corrected before install. Normal176install
over174 is now in progress. No model request running;44 remains blocked/delivered/all0.

<!-- source176-followup-review-authorization-qualifying historical -->
CURRENT 2026-09-12:174/native141/guardian171 still installed.44 ended blocked/delivered,
all4resources0. It DID NOT time out: Grok attempted an approved candidate review within
its task deadline, but42's candidate is outside44's original task-scoped grant. No vote
was recorded. Preserve operation-audit-main44-review-terminal.json and exact candidate.
Direct repair adds optional review_candidate_ids (up to8 explicit existing IDs) to local
user build options; only independent review may use those IDs, never baseline/qualify/
new builds/promotion. Exact grant history/replay/expiry/lineage remain enforced. Chat
and manual-workflow UI expose collapsed Review saved work controls with bounded input.
175 passed27Python checks, then a real qualification caught an unserved new JS import.
Two UI errors (optional fields; mutation of frozen data) also caught and fixed BEFORE
installation.176 fixes/registers those assets and is qualifying remaining affected cases.
Authority tests already passed; do not rerun them or prior candidate42's passing checks.
UI tests: final86workflow-client cases pass; other affected groups already passed.
Finish176 qualification, normal install/native UI and permission-draft acceptance. No
new Grok retry is running.176 must be accepted before any further targeted authorization
trial. Missing failure detail in parent partial evidence is also a finding to preserve;
44's owner saw only MediatedToolPermissionDenied, not the exact denied tool/task-scope reason.

<!-- source174-targeted-review44-running historical -->
2026-09-12 continuation: source174 installed/accepted. Native-main-subtitles-review-
20260912-44 is a single targeted live acceptance of the NEW receipt/page fixes. Same
saved42candidate; no rebuild/requalification, explicit16K review reads, same300s task/
600s workflow deadlines and Grok4.6 xhigh. Finish its owned completion and capture outcome.
Warm private resource snapshot profile: backup1.169s, imports0.182s, configuration0.120s;
does not reproduce the cold30.477s stage. No live canonical writes or integrity bypass.
Prior completed-state entry below predates44; do not stop/restart the running trial.

<!-- source174-installed-final before targeted44 -->
CURRENT 2026-09-12: source174/native141/guardian171 installed and native acceptance passed.
Manifest830e871dc673295fe932e92725f98a9288e1775c698ee61239fad86b71e7ae05.
Launcher21576 at2026-09-12T17:23:35.6633436Z; nativeCDP9229/public10190. Routing2.13.0/
discovery7 retained. No pending installation, qualification, model request or QA helper.
Chat rocko/empty draft restored. Native Ready180.524s/full211.639s, no page errors and
all4resources0. Process's actual first page loaded14.100s/eight workflows; screenshot
inspected. Installed candidate_file returned the saved13,083-character source in one
hash-verified read. It did not approve or promote candidate42.
172 qualified graph authorization, lean navigation and36-turn8K/16K archive/restart/replay.
173/174 follow-ups passed90focused checks: short H1 read transactions; one idempotent
SQLite-BUSY observation-write retry; verified qualification counts/correct instructions;
optional16K-character review pages with32KiB escaped-content cap/default2048; guardian
source/envelope synchronization and fixed startup timestamps. Integrity, provider replay
protection, independent review and task/workflow deadlines remain intact.
Trials42/43 FAILED.42's AR-authored subtitle candidate remains qualified/unapproved/
isolated: baseline8failures/0errors, qualification80candidate+6host checks passed.42author
and43Grok4.6 xhigh reviewer exhausted300s task budgets.43completion delivered/all4resources0.
Do not replay42/43, rebuild/requalify that candidate, or rerun passing unrelated suites.
Remaining: original interpreter crash cause lacks a reproducer/fault stack; startup/read
performance; broader unattended acceptance. No10/10 claim. Fixed-stage startup174 shows
46.122s before shell entry,30.477s resource configuration,48.089s Python serve including
34.279s fabric/25.925s master graph. These are measurements, not a proven cold root cause.
Next targeted work: profile resource configuration (imports vs validation/SQLite) and
cold graph replay, without removing integrity checks; any next live coding/review trial
must target the newly installed receipt/page changes once, preserve42's evidence and
clearly separate operator-assisted work from unattended acceptance. No blind deadline
extensions, speculative runtime/GC workarounds or repeated high-reasoning retries.
Codex directly repairs harness; AR authors app work. No Chrome. OpenRouter spend remains
$0.06470370/$4; no endpoint/local-model calls added this turn. Canonical reference:
2026-09-06-OVERALL-READINESS-SCORECARD.md; detailed reportdocs/reports/harness/2026-09-12-HARNESS-REMAINING-GAPS.md.

<!-- source174-install-in-progress historical -->
CURRENT 2026-09-12: final source174 qualified50checks21.48s/no threads. Source173's
40checks55.05s also passed. Installing174 over172/native141/guardian171 with the normal
shutdown/verified source archive workflow. Trial43 blocked on Grok reviewer300s timeout;
completion delivered701.884s, all4resources0. Candidate42 remains qualified/unapproved.
No app candidate integration or unattended-success claim. Do not rerun42/43 or candidate
checks.174 adds optional16K-character review pages with32KiB escaped-content cap and
unchanged2048 default; full diff review remains required, additional file reads need
only answer specific questions. Existing task/workflow deadlines are unchanged.
Finish installation/native acceptance, wait for Process's actual workflow directory,
inspect screenshot, collect bootstrap/serve timings, restore Chat rocko/empty draft.
Remaining limitations must stay explicit: unknown original interpreter crash cause,
slow startup, and broad unattended acceptance (42/43 failed before independent verdict).

<!-- source173-qualified-review43-running -->
CURRENT 2026-09-12: source172/native141/guardian171 installed/accepted; source173 qualified
and pending the final update. User asked to address all four remaining harness categories.
172 closes graph mailbox authorization bypass and adds a lean authorized navigation view;
large-state and36-turn8K/16K archive/restart/replay tests passed. Guardian171 uses Windows
CNG file hashing with all previous verification/rollback checks. Native startup remains
slow:172 Ready164.320s; no full-startup speed improvement claim.
Trial42's Codex author created candidate-plan-3602523124820348e252c659e4e63eeb, baseline
8tests/8failures/0errors and qualification80candidate+6host tests/all3checks passed. Extra
state/log reads consumed its300s task budget. Workflow blocked and completion delivery
failed with SQLite busy during an audit overlap; all4resource counts cleared.
173 adds short read transactions before payload verification, one idempotent observation
write retry without inference replay, clear qualifier instructions/verified count summaries,
guardian source/envelope synchronization and bootstrap timestamps.40checks55.05s passed.
Review-only native-main-subtitles-review-20260912-43 is running on172. Preserve42's exact
candidate; do not rebuild/requalify/replay42 or historical41. Finish43, inspect its evidence,
then combine any approved exact app changes with173 and perform a normal final install.
The interpreter SIGSEGV cause remains unresolved: fault tracing is enabled; no speculative
runtime/GC/limit changes. Canonical ledger:2026-09-06-OVERALL-READINESS-SCORECARD.md.
Working report:docs/reports/harness/2026-09-12-HARNESS-REMAINING-GAPS.md. Codex repairs harness; AR authors app.

<!-- source170-cli-crash-containment-installed -->
CURRENT 2026-09-12: source170/native141/guardian112 installed and accepted; app open/Ready.
New Linux CLI launches contain detached tools and interpreter death through Bubblewrap
PID/user namespaces, parent-death handling and an exec-only ownership acknowledgement.
Pre-binding work cannot execute; saved local-owner activity supports unused-capacity recovery.
Existing H1/H2/child/group proof, blocked outcome and unknown-quota accounting are retained.
Nested Grok sandbox compatibility was corrected before install.114 distinct focused checks
passed; final12 containment checks20.961s. Actual Codex and Grok4.6 xhigh marker requests
passed, all4resources0. No OpenRouter/local model use added; retained spend$0.06470370/$4.
One install27.824s/verification0 after normal native shutdown200/exact distro exit.
Manifest b100352550bb85cc8349ea6234ff029a5a640eeb274f6eaf9242c460b21cfcc4.
Launcher7820 at2026-09-12T15:50:58.8078103Z; routing2.13.0/discovery7 unchanged.
Native Ready128.291s/full148.373s observer-relative; no page errors/all4resources0;
Chat rocko/empty draft restored and native170-chat.png inspected. About24minutes to
native acceptance before final docs. No pending installation, qualification, model request
or QA helper. Do not rerun these unchanged checks or main41 to reconfirm acceptance.
Underlying interpreter-crash cause, long context/archive/large state, startup/read performance
and broader unattended acceptance remain. Legacy uncontained/Windows interop/missing
ownership records retain conservative limits. No10/10 claim; ratings remain about8/10
capability and7/10 dependable general unattended use. Main41's accepted app repair stays154.
Codex directly repairs the harness; AR authors app work. Use native Playwright, no Chrome.
See [containment results](../runtime/2026-09-12-CLI-CRASH-CONTAINMENT.md) and
[canonical issue ledger](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).

<!-- source166-active-cli-recovery-installed -->
CURRENT 2026-09-12: source166/native141/guardian112 installed and accepted.
Active CLI interruption recovery now verifies exact H1/H2 ownership, child incarnation
and an empty recorded POSIX session/group before releasing capacity. Both direct and
mediated CLI routes retain group evidence. Windows .exe interop/legacy missing groups,
unbound launches, live/unknown children/groups and foreign fences remain blocked.
Blocked workflows and Verify cleanup can retry proven resource cleanup while preserving
the historical blocked result and never dispatching pending work. Post-crash cancellation
settles only after proven cleanup. Recovery keeps unknown provider quota charged.
130 distinct focused checks across qualified164/165/166; final affected set66passed58.892s,
no threads. Real child processes cover worker/reviewer cancellation, five hard-exit cases,
surviving tool subprocesses, API/lock/fence refusal, lost acknowledgements and single completion.
One normal shutdown200/exact distro exit; one install38.272s/installed verification0.
Manifest943482e336f1c786310062a569fb3ca03d45a8c8c5afc157982f7b0fb1230f38.
Native Ready125.687s/full154.754s from observer start; no page errors/all4resources0.
Chat rocko restored/empty draft; native166-chat.png inspected. About23minutes to accepted
native evidence, before final docs. Native/guardian and routing2.13.0/discovery7 unchanged.
Launcher26260 at2026-09-12T15:17:06.0594091Z; nativeCDP9229/public10190.
No pending install, model run or QA process. No model/local load/OpenRouter spend added;
retained campaign spend$0.06470370/$4. Main41 was not rerun; its reviewed repair stays154.
CLI-CRASH-CONTAINMENT-01 remains: no automatic termination of survivors after interpreter
death, no proof for descendants that detach into another session, and the unbound launch
window remains. Do not substitute guessed ownership or repeated model dispatch for proof.
Broader interpreter-crash cause, long context/archive/large state, startup/read performance
and representative unattended lifecycle acceptance remain in the scorecard. Ratings remain
about8/10 capability and7/10 dependable unattended operation; four-distro backlog is separate.
Codex directly repairs the harness; AR authors app work. Use native Playwright, no Chrome.
See [active CLI recovery results](../harness/2026-09-12-ACTIVE-CLI-INTERRUPTION-RECOVERY.md)
and [canonical issue ledger](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).

<!-- source161-baseline-finalization-installed -->
CURRENT 2026-09-12: source161/native141/guardian112 installed and accepted.
Both named baseline finalization repairs are implemented and verified: retry missing
completion events once in the saved original session, and retry recorded owned-directory
cleanup while preserving the historical failed result/reason/completion time.
The existing baseline action/lock/H1 event identity and H2/process proof are reused.
No execution replay, new routing/tool schema, UI code or background recovery framework.
51 focused checks passed22.784s/no threads, including13 new finalization cases and real
process-exit/cleanup recovery. One install38.571s/verification0; native Ready/no page errors/
all4resources0, empty draft and screenshot inspected. Installed main41 replay+summary
check3.748s preserved exact saved evidence/qualification/review; no execution was repeated.
Manifest880ba0be9c8dcbd00997f7d3c9318cd9949ffd10d003db3a8e3e6a4b7b109ab7.
Launcher2272 at2026-09-12T13:24:12.7090556Z; nativeCDP9229/public10190.
Routing2.13/discovery7 and native/guardian executable identities unchanged.
No pending qualification/install/model operation. Retained OpenRouter spend$0.06470370/$4.
Legacy missing event-session/directory ownership, unbound launches and live resources
remain inspection/blocked cases. Do not guess ownership or upgrade a historical failure.
Broader interpreter-crash/nested-CLI interruption, long context/archive/large state,
startup/read performance and unattended lifecycle acceptance remain in the scorecard.
Do not rerun main41/model comparisons just to reconfirm these unchanged routes. Ratings
remain about8/10 capability and7/10 dependable general unattended operation.
Continue AR's existing Playwright/native WebView; no Chrome. Codex directly repairs the
harness; AR authors app work. Main41's reviewed app repair remains integrated from154.
Keep UI presentation/port/creative backlog separate from a bounded harness operation.
See [finalization results](../harness/2026-09-12-BASELINE-FINALIZATION-RECOVERY.md)
and [current issue ledger](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).

<!-- time-review-20260910 -->
Latest user request: analyze the prior9.5hours to optimize the next slice.
Completed [Time review and next-slice limits](../harness/2026-09-10-NINE-HOUR-SLICE-TIME-REVIEW.md);
TIME-01 is tracked in the readiness scorecard. Use concise status pointers here instead of
duplicating detailed checkpoint history. Existing instructions/history remain authoritative.

<!-- source151-native141-accepted-checkpoint -->
CURRENT INSTALLED source151/native141/guardian112. Launcher748 at
2026-09-10T14:22:52.1397786Z; exact distro linbox-Agent_Rocko, nativeCDP9229/public10190.
Install31.719s/runtime verification0; manifest6da10cfbd3ec487289c11491e4eceeef713237468dab85e231a3292e443a1491.
Native Ready181.948s/full199.116s, no page errors and
all4resource counts0. Actual Codex38 Chat restored with empty draft; native151-chat.png viewed.
No pending model run, owned LM model, source change or install from this slice.

Accepted151 completes the bounded provider diagnostic fix: fully received rejected tool
calls now retain exact valid usage/finish reason/response fingerprint through saved failure
and reconstruction. Malformed calls are still rejected, never executed.59focused checks
passed13.729s/no threads; no broad/paid trial. Missing-DONE or early rejected stream fragments
retain their incomplete/unknown semantics. No retry, quota settlement, authority, routing
policy or context/turn/deadline change. Native UI bytes unchanged from accepted149.
Source150's typed shutdown explanation and conservative cleanup guard remain installed;
source149's exact AR-authored media fix/compact receipt controls remain installed.

Read-only process sample during this already-required startup observed exact LinuxPID95
with stable start token3296:0.47process CPU seconds across15wall seconds, stateS in4samples,
read_bytes rose4489216 and write_bytes933888. This supports further I/O/wait investigation
for that sampled interval, not a proven whole-startup cause or an optimization result.
No process signal, extra restart, model call or production write from the sampler.
Existing150milestones and isolated copied-graph profile remain the authoritative earlier
diagnostic evidence; full-graph2MiBserialization boundary remains open without a live-UI
failure claim. No speculative graph rewrite, bound increase or history deletion.

Qwen higher roles remain unqualified: simple-worker26 passed;13successful tools in37 did
not produce a candidate within8turns. Codex38/Grok4.6xhigh completed the real media repair
and main return without in-run tester steering, with tester-defined task/team. This supports
bounded app coding, not universal unattended readiness or a10/10 claim.
Critical/open items remain: Python crash cause; explicit cleanup-latch recovery; detailed
shutdown report visibility; startup latency; owner-aware workflow directory; scoped friendly
names; live activity; aggregate failed-call accounting; large graph views; broader unsupervised
workflow gates and the remaining four-distro/UI/creative work. Scorecard history preserved.
OpenRouter campaign spend remains$0.06470370 of authorized$4; no added local-model trial.

<!-- source151-malformed-tool-observations-qualified -->
CURRENT source150/native141 remains installed and Ready. Source151 is QUALIFIED:
59focused endpoint/tool/observation checks passed13.729s with actual external0/no threads.
Changes only model_provider.py and its2existing affected test files. No UI/routing,
turn/deadline/retry/authority changes. No new model or local-GPU run.

Direct harness fix retains the existing ModelResponseObservation when a fully received
HTTP response or completed SSE response contains rejected tool calls. It preserves exact
request ID, valid usage, finish reason, full received SHA/bytes and content length without
copying arguments or content. The existing canonical failure/reconstruction path stores
and restores those facts. Rejected calls execute zero tools; reopening the exact failed
turn invokes zero extra models. Unknown/invalid diagnostic metadata preserves the original
failure rather than inventing usage or changing its classification. Completed SSE index
gaps are observed; malformed fragments rejected before DONE and missing-DONE streams do
not claim complete-response observations. Existing structured-JSON failure behavior remains.
Tests cover real saved/reopened failures, invalid-usage priority, early stream rejection,
complete/incomplete stream gaps, output cutoffs, response hashes and ordinary endpoint paths.
No full regression suite or paid trial repeated. Installation/native acceptance is pending.
Incomplete-stream observations and aggregate failed-call accounting remain open; this does
not settle quota/billing or prove malformed calls are safe to retry. Previous opens retained.

<!-- source150-native141-accepted-slice-checkpoint -->
CURRENT INSTALLED source150/native141/guardian112; native launcher15492 and runtime17772,
launch2026-09-10T13:58:28.1470786Z. CDP9229/public10190, exact linbox-Agent_Rocko distro.
Install28.406s/runtime verification0, manifest
33d3a8e417be72766ac936c63bb55f1b809d3ba01733e1685a34b68e74b57d5b.
Native Ready182.800s/full198.309s, no page errors/all4resource counts0. App remains Ready
on accepted Codex38 Chat, empty draft, no local model resident or active model/workflow.
No pending source changes, qualification, install, native transaction or model trial in this slice.

COMPLETED: Codex38 AR-authored media overflow repair integrated exactly after qualification
and independent Grok approval; shared main completed without in-run tester intervention.
Frozen1492targeted integration+3UI checks passed; candidate qualification6host/65candidate
tests and3required gates reused, not repeated. Compact tool receipt controls verified in
native149 screenshot; native148 running worker showed8completed tools before final output.
Source150 directly fixes known shutdown failure presentation: DistroShutdownIncomplete
maps to system.shutdown.incomplete409 with a bounded useful explanation at the shared
application service boundary. Only that exception is mapped; unknown failures stay redacted500.
Seven focused checks passed4.904s/no threads: real failed participant receipt retained,
single invocation/no retry, confirmation/scope guards, generic error redaction, ordinary
success/unavailable behavior and the workflow cleanup latch. No cleanup guard is cleared.
Native150 dialog verified with one intercepted409response: explanation visible, confirm
reenabled, window stays open, no automatic retry, Keep running dismisses it; all resources0.
native150-shutdown-message.png viewed. This UI case was simulated; it did not force another
real incomplete shutdown. Normal149shutdown before150installation was200/clean.

STARTUP DIAGNOSIS, NO NEW RESTART OR PRODUCTION INSTRUMENTATION:
Existing150milestones: lifecycle70.281s from launcher, CLI update check1.398s,
model harness14.659s, fabric38.559s, listener131.131s. Fabric stages localize29.697s
to master-capsule initialization and7.812s to operation-directory restoration.
Copied only the exact graph stream from a bounded read-only SQLite snapshot:1903events,
5473802payload bytes, exact head ded8b0a279dcce78c97988d9be7310c465b84ce149f6535373f8c8c6ece7ffdb.
Normal H1 reconstruction verified the copied full chain; cProfile snapshot3.790s including
profiling overhead. Warm CLI import profile1.525s. These isolated timings do NOT reproduce
the startup delays or establish a performance fix. Do not rewrite graph validation or
skip integrity checks based on that discrepancy. Next startup investigation should measure
bootstrap scripts and actual startup I/O/lock intervals once, without blanket restart trials.
Evidence:native150-startup-timings.json,native150-fabric-timings.json,graph150-profile.json,
graph150-reconstruction-profile.txt,native150-cli-import-profile.json.

H09 LARGE-HISTORY EVIDENCE: successful copied graph reconstruction was followed by a QA
snapshot.to_json call, which raised ValueError: agent graph JSON exceeds its persistence
limit (2MiB). Completed profile files retained; finish_profile150.py recovered its metadata
without repeating reconstruction. This proves the full serializer bound was reached for
this saved history; it does not prove failure of paged product-state UI or a live API.
Keep bounded graph views/export behavior in the existing large-graph follow-up; no bound
increase, message purge or archive deletion was attempted. QA postprocessing failure retained.

MODEL ROLE EVIDENCE: Qwen26 accepted simple coding worker. Qwen37 used13tools successfully
and avoided repeated source ranges but exhausted8turns before any candidate. No promotion
to general app coder, reviewer or coordinator; no blind repeat or increased limits.
Codex38 author/Grok4.6xhigh reviewer accepted525.725s/main delivered548.235s; tester supplied
the task/team, so this is bounded coding evidence, not autonomous planning or universal10/10.
No new OpenRouter spend: campaign$0.06470370 of authorized$4; no added local model load.

REMAIN OPEN: Python3.14.7 SIGSEGV root cause (fatal-stack capture installed, no speculative
workaround); explicit evidence-based cleanup-latch recovery; detailed shutdown diagnostics;
startup latency; owner-aware workflow directory/legacy index; permission-aware friendly
agent names; automatic activity updates; failed-call accounting; larger graph/API views;
general unsupervised task selection/repair/restart gates and four-distro/UI/creative parity.
Finish this verified slice without another blanket test suite or replaying completed work.

<!-- source149-native141-accepted-shutdown-feedback-next -->
CURRENT INSTALLED source149/native141/guardian112. Exact AR38 media overflow repair and
compact receipt controls installed29.441s, runtime verification0. Manifest
913656d3b2b6ccfebe02abb03f5401e073556bc26ccad2a7d2d5ba9e9a3a9ad1.
Native launcher17376 at2026-09-10T13:47:24.5808768Z; Ready177.231s/full190.756s,
no page errors/all4resource counts0. Real saved Qwen37 controls verified: tool/status
visible, receipt hashes hidden then expanded and collapsed with actual native UI clicks.
Screenshot native149-compact-feedback.png directly viewed. Returned to accepted Codex38
Chat with empty draft. No model dispatch or operation replay during installation QA.
Codex38 diagnostic shows14observed author/reviewer responses and25successful tools:
Codex8responses/12tools; Grok6responses/13tools. Model response latency dominates the
9minute result, not qualification tests. No reasoning/turn/deadline change was made.

NEXT direct harness fix: map DistroShutdownIncomplete at the shared application boundary
to a typed shutdown-incomplete error and useful inline explanation. Actual142 wire error
was generic capability.internal_error500 despite saved failed participant evidence.
Keep the cleanup latch, unresolved ownership and stop/replay rules intact. This closes
the feedback defect only; it is not proof of cleanup or automatic latch recovery.
Owner-aware workflow paging still requires a durable owner index/legacy handling because
the owner lives in a verified immutable config artifact; no unbounded scan added.
Friendly selector names require the scoped supplemental projection to expose existing
capsule.name; no per-agent requests or speculative ID prettification added.
Qwen simple-worker qualification remains unchanged; no higher role promotion or repeat
local trial. Python crash cause, recovery, startup, other harness/UI/creative parity stay open.

<!-- codex38-accepted-source149-qualified -->
Codex38 ACCEPTED525.725s, main completion delivered548.235s, all4resource counts0.
Workflow native-codex-media-20260910-38, operation workflow-e78b735f88ffaa9024711ae784cd98cf-r0.
Canonical audit141events/52immutable artifacts, missing0. Codex authored the exact media
numeric overflow fix; independent Grok4.6/xhigh approved the saved candidate and workflow.
No operator intervention during the issued author/reviewer/main run. The task and roles
were tester-prepared; this does not establish autonomous task selection or all-app readiness.
Candidate candidate-plan-dea09d938ed31aa9bdac31692d254def qualified all3required checks;
saved behavior log reports6host/65candidate tests, no failures/errors/skips. No qualification
rerun. Candidate catches only float(value) OverflowError, raises field-specific ValueError,
preserves bool/non-number/finite/range behavior and nested immutability;7new public tests.
Media afterSHA7a1e7e7ff5c9d1421ca2d990cf520065dfdd5d7ce3cebc501c54bbc7a0a0f37f;
new numeric-tests SHA4cd317c7f687f1135e426ab000cd85feea68ba60fddc24eb88eb300154beeef4.

Exact AR-authored2files integrated into workspace after saved H4approval and independent
workflow review. Source149 bundles the pending2-line UI receipt disclosure change:
tool/status stays visible; hash/candidate detail expands on demand. Frozen2affected Linux
integration checks passed4.615s/no threads;3affected UI checks passed,667input hashes verified.
Source148 shut down normally200/clean; exact processes absent/distroStopped verified.
149 installation/native acceptance is in progress; do not infer installed acceptance here.
Actual148 running-task UI proof: native148-codex38-live-inspected.png showed8completed
tool receipts while author was running,0omitted/0unverifiable; screenshot directly viewed.
Final38 native review screenshot codex38-final-inspected.png directly viewed.
Snapshot refresh is explicit; automatic live updates and remaining UI clarity remain open.

QA retained: first integration guard addressed workload as reviewer instead of its actual
ID review, raised KeyError before any source write/API request. Correct exact key passed
in integrate-media38-v2; no candidate/model replay or changed approval requirement.
Qwen remains simple-worker-qualified only. Qwen37's better tool navigation produced no
candidate; general app coding/reviewer/coordinator promotion remains unjustified.
No further local trial, no OpenRouter spend, no turn/context/deadline increases.
Python SIGSEGV root cause, latched cleanup/shutdown feedback, cold startup, owner-aware
workflow paging, readable agent names and broader readiness/creative parity remain OPEN.

<!-- source148-native141-accepted-codex38 -->
CURRENT INSTALLED: source148/native141/guardian112; full install/runtime verification0,
manifestc154ce8a1a280bb3684f843b42d115a6adf4ff782a699f03900018d078570161.
Normal shutdown148200/clean, exact processes/distro exit verified. Native Ready179.529s,
acceptance196.149s; all4resource counts0/no page errors at acceptance, no local model.
Source147/148 activity fix qualified6Linux+24UI checks; legacy source146 contextv10 and
source145 search1.2/routing2.11 remain. No blanket retest or claim of complete harness.

Actual saved Qwen37 native inspection verified readable step-limit/dependency messages,
raw failure details hidden then revealed with their real controls, and5omitted receipts
explicitly reported. Screenshot native148-failure-feedback.png viewed. Running receipts
passed authority/bounds and UI tests; native active-task display will be checked during
the next useful coding task, not a synthetic paid model run. Snapshot refresh remains
explicit; no live-push/automatic polling claim.

Codex38 prepared through AR: native-codex-media-20260910-38, owner
codex-media-control-20260910-v38, configured-default Codex author and independent
Grok4.6/xhigh reviewer. The same still-open media numeric overflow repair uses the
correct narrow source handoff and accepted harness; no local inference or extra
Qwen attempt. Original turn/task/600s workflow limits; max2candidates/one repair.
No automatic promotion or installation of model-generated code. Setup alone is not
dispatch; inspect issued/observed receipts for actual status. Qwen37 remains unqualified
for general app coding/reviewer/coordinator;13successful tool calls did not produce code.
QA38 script preparation initially rejected a harmless field name containing 'instance';
the pre-effect check now verifies actual Python variable references. No model/state
effect occurred during that fixture correction. All prior critical/open issues remain.

<!-- source148-activity-qualified -->
Source148 QUALIFIED:6affected Linux checks across147/148, plus24UI checks from147;
UI inputs667hash-verified before/after. No product change after147;148 only corrected
the fixture's mistaken expectation of exactly8 returned receipts. Existing independent
source-verification budget may return fewer, with exact omitted count. No budget relaxed.
Running task inspection now exposes bounded verified completed tool receipts; UI uses
in-progress language, opens recent actions, preserves raw failure details and explains
step/time/dependency stops. This remains an explicit inspect-to-refresh snapshot.
No automatic polling, new model trials, or action replay. Source146 remains installed
until the qualified148 bundle is installed and native acceptance completes.

<!-- source147-activity-bounds-correction148 -->
Source147:5focused permission/ownership checks passed; the new12-call fixture expected
exactly8 receipts, but the independent source-integrity budget correctly returned3.
Eight is a ceiling, not a promise. Source148 changes only that fixture to require a
nonempty bounded exact prefix and accurate omitted count; no production bound is relaxed.
The UI correctly accepts running receipts, rejects wrong states/over-limit rows and
preserves explicit user-initiated paging/requests; affected UI test groups passed with
667input hashes verified before/after (ui-preflight147.json, actual Node exit0).
QA notes: first UI launch ran before frozen manifest existed and performed no tests;
after the successful Node run, console printing hit Windows cp1252 on a checkmark.
The saved result is valid; stdout encoding fixed, no passing UI tests rerun.
Source146 stays installed. Finish the one corrected Linux case, then native acceptance.

<!-- source147-running-activity-in-progress -->
Source147 IN PROGRESS over installed146. Explicit Process inspection now includes
running workers in the existing8-receipt verified summary; matching UI client permits
only running/failed/cancelled unfinished task rows. Ownership checks, exact receipt
validation, read_content before/after, body exclusion and scan budgets remain intact.
No polling, indexing, model requests, background processes or added resource reservations.
UI opens recent actions for running tasks, distinguishes not-started/running/stopped,
explains common step/time/dependency failures, retains raw failure details, and discloses
omitted or unverifiable receipts. This is an inspect-to-refresh snapshot, not live push.
Focused authority/bounds checks, existing UI checks and native inspection are pending.
Qwen37 final metadata confirms its eighth response asked for archive reads (including
one already-read page); those calls were not executed after the final-turn limit.
No candidate/self-build effects occurred. No further Qwen copy or promotion is underway.

<!-- qwen37-terminal-source146-idle -->
CURRENT: source146/native141/guardian112, native Process inspected; model instance
ar-lms-a77683cd4a41433786546916b6774ab4 released through AR after requests0 and exact
instanceReference verification. All4resource counts0. No active work/page errors/crash.

Qwen37 BLOCKED125.710s (executor_error:MediatedModelToolTurnLimit), main completion
delivered238.717s. Canonical audit91events/42artifacts, missing0. All13 executed tools
succeeded: precise file reads, working file-target searches and3exact archive-reader
calls, contextv10 recorded. No repeated source ranges, unlike34. Nevertheless no
self-build assessment/proposal/preparation/qualification/candidate; independent Grok
review never ran. Tool/context handling improved in this observed case, but Qwen
still did not finish real app coding under the original8turn limit. No promotion to
reviewer/coordinator or general autonomous coder. No further copy/limit increase is
justified without another concrete change. Preserve simple-worker26 acceptance only.
Actual final model metadata is in qwen37-final-diagnosis.json; do not infer capability
from successful navigation alone. No OpenRouter spend added.

UI ACTIVE FEEDBACK CAUSE CONFIRMED: operation_partial_work.partial_work_summary selects
only failed/cancelled workloads, so explicit Inspect while running hides already
completed tools (seen in qwen37-live-inspected.png); after failure their receipts appear.
Investigate exposing the same bounded, permission-checked recent receipts while running,
with accurate in-progress wording and readable step/dependency failure text. Preserve
raw diagnostics and disclose omitted history; no unbounded scan or background polling.
Media numeric overflow remains OPEN, with no candidate. Prior critical/open items remain.

<!-- source146-native141-accepted-qwen37-preparing -->
CURRENT INSTALLED: source146/native141/guardian112. Contextv10 factual read observations
and earlier search1.2/routing2.11 fixes are installed. Full verification0; manifest
37bf968b6f6b43aee2d0d35a67f3df91d0ba3175ddd7af253d039f7cfe0720e6.
Normal native shutdown146200/clean and exact processes/distro stopped before install.
Ready176.494s/acceptance188.978s; page errors0, all4resources0 at acceptance, no model
call issued. Native146 Chat screenshot viewed. Existing saved Grok36 failure preserved.

NEW HANDOFF FINDING: my Qwen34 task said to read source using implementation.read;
that capability describes implementation ownership, while the source tool is
repository.read_range. The model queried implementation.read unsuccessfully. Correct
the handoff; do not attribute this wasted discovery entirely to model ability.

Qwen37 fresh worker trial is now justified by specific accepted changes, replacing
the earlier decision not to copy the uncorrected task again: exact file searches now
work, previous read ranges survive compaction, and the source handoff now names the
correct tool and relevant lines. Same real media overflow defect, same16K/4096 output
and original task/turn limits, independent Grok4.6/xhigh review, max2 candidates/one
reviewer repair. No replay of34/35/36 or blind deadline/turn increase. Setup is not
dispatch; actual run/result must be recorded. Model load via visible AR LM Studio
controls; exact instance will be unloaded after terminal work. No automatic candidate
promotion/installation and no Qwen higher-role promotion without new evidence.
All earlier critical/open harness, UI, creative parity and media repair items remain.

<!-- source146-context-qualified -->
Source146 QUALIFIED:41focused checks13.33s, no surviving threads. New v10 observations,
optional-capacity fallback, exact recall, forged observation rejection, prior projection
versions, protected latest answers/reader pages and actual scripted8K reconstruction
all passed. No blanket retest or paid/model request.

Offline reproduction on all4 exact Qwen34 v9 checkpoints passed0.764s. Every original
v9 source/projection still validates. V10 retains all6 instances of older read ranges
across turns6-8, using232/466/698additional bytes within original32083/32083/32051byte
message budgets. Original instructions/base and latest exact call/answer are unchanged.
Canonical writes0, model calls0. This supports the context fix; improved live Qwen
behavior and any role promotion remain UNPROVEN. Evidence:qwen34-context146-offline.json.
Source145 remains installed while146 is prepared for normal idle installation.
Existing search145/native141 acceptance is preserved; no replay of failed35/36 or34.

<!-- source145-accepted-context146-in-progress -->
CURRENT INSTALLED: source145/native141/guardian112. Qualified search1.2 file/directory
support is installed, full verification exit0, manifest
7c2acbaaf98bc770f014af8d186807503bb92fc5bb08d2f5b7bd2952f7557d13.
Normal idle UI shutdown returned200/clean; exact processes and distro stopped before
installation. Native145 Ready163.605s, acceptance179.399s, no page errors, all4resources0,
empty draft, saved Grok36 Chat preserved. Screenshot native145-chat.png viewed. Installed
read-only handler inspection searched exactly1 real source file with1 match; no model
request or mediated invocation was issued. Routing2.11/discovery5 confirmed through
the native first-party self-model endpoint. No universal10/10 or startup speed claim.

NEW EVIDENCE: qwen34-context-coverage.json inspects all4 verified saved v9 projections.
Turns6-8 retain receipts and archive handles for older repository.read_range calls but
omit their source path/range. Full text is still saved; this is lost useful working
context, not archive loss. It plausibly contributes to repeated source reads; it is
not proof that the model's behavior is solely caused by compaction.

Source146 IN PROGRESS: contextv10 adds optional observed_read metadata copied from
successful source-read results (path/range/EOF/content digest). No generated semantic
summary or cached-current-source claim. Hints use only space left after original
instructions, receipts and latest exact answers; an otherwise fitting context may
never fail just because hints do not fit. Full archive recall and exact legacy replay
are preserved; regenerated projection must match its exact source. Focused boundary
checks and offline reproduction on saved Qwen34 context are next. No paid/model trial
or Qwen role promotion until evidence warrants it. All earlier critical opens remain.

<!-- source145-file-search-qualified -->
Source145 QUALIFIED:74 focused checks across143(44),144(28),145(2), covering file-target
literal/safe regex, exact legacy identities, no neighbor enumeration, saved result
replay, role restrictions, links/traversal/FIFO rejection, size/binary/stability and
cancellation, production routing/index coherence. Production changes remain exactly
the143 implementation;144 corrected the policy fingerprint and145 a stale test.
No passing checks repeated just for reassurance; zero surviving test threads.
Installing the qualified bundle is next; current installed source remains142/native141.
No model/provider trials, budget increase, authority expansion or Qwen role promotion.

<!-- source144-stale-test-correction145 -->
Source144:28additional checks passed19.66s (updated policy index, live self-model/team
routing and all preceding legacy search cases). The final legacy invalid-mode test
still expected ValueError/no event; the existing executor now intentionally persists
invalid_arguments before preparation. Source145 changes that stale test only, checking
the established failure receipt/no prepared event for both old and new search versions.
No production correction or widened authority was needed. Source143's44passed remain
valid; only this final2-case test will run. Source142 remains installed until145 passes.

<!-- source143-envelope-correction144 -->
Source143 focused QA:44passed5.59s, then the production-basis guard correctly rejected
the donor index's stale policy SHA after the version bump. This was my packaging
omission, not an AR/model failure. New file search, legacy identities, discovery and
routing checks passed. Source144 changes only the recorded policy fingerprint, computed
from the fully verified143 bundle. Production code is unchanged; only the affected
index checks and remaining unrun targets will execute. Source142 remains installed.

<!-- source143-file-search-prepared -->
Source143 IN PROGRESS over installed142/native141. Grok36 made three failed searches
using a file path against repository.search1.1's directory-only contract. New routing
2.11/discovery5 advertises repository.search1.2 accepting a file or directory. Exact
file search uses the existing bounded read/matching path without enumerating neighbors;
path/link/hardlink/special-file restrictions, cancellation, byte caps and safe-regex
limits remain. Old routing/discovery versions retain their exact catalog identities
and directory-only behavior. No authority expansion, retries or deadline increases.
Frozen142 catalog hashes were captured before editing. Focused new/legacy search,
discovery and routing checks pending; no model run or installation claim yet.
Qwen remains qualified only for the earlier simple worker case; higher roles unproven.

<!-- grok36-terminal-native142-idle -->
CURRENT: source142/native141/guardian112, native UI Ready/Chat, no active model
work, all4resource counts0, no LM instance retained. Grok36 fresh bounded app attempt
BLOCKED at308.217s by author task_timeout (300s node budget within600s workflow),
main delivery complete375.396s. No page errors or new interpreter crash.
Canonical audit verified94events/32artifacts, missing0.
Worker emitted5observed model turns,
executed17tools (14succeeded/3failed),
and reached assessment, but never proposed/prepared/qualified a candidate. Three
repository.search failures reported a directory requirement when given a file path;
inspect exact arguments and the search contract before changing the harness.
Independent reviewer did
not run because its dependency failed. Grok4.6/xhigh has prior accepted review evidence,
but this real app author trial did not qualify it. No deadline extension, replay, or
further copy of this task; media overflow repair remains OPEN for a better bounded
author handoff. Task/source discovery efficiency is now a concrete priority for
both Qwen34 and Grok36. Inspect grok36-final-diagnosis.json before selecting a fix.

UI feedback gap observed directly: Process task snapshot only showed running/no final
output while the worker had already completed model/tool turns. My initial user update
mistook this for a still-pending first turn; corrected after reading actual event metadata.
Expose bounded live intermediate activity and readable failure labels in Process; keep
saved snapshots clearly dated and preserve raw diagnostics behind details. Screenshots
grok36-live-inspected.png and grok36-terminal-inspected.png viewed. Do not claim UI complete.

Source142 ownership cleanup/fatal diagnostics remain installed and verified21tests;
this successful service survival does not resolve the earlier Python SIGSEGV root cause.
Qwen remains limited worker (one simple accepted26; failed32reviewer/34real repair),
with no higher-role promotion. Critical unresolved items stay in this reference:
interpreter crash cause, post-cleanup shutdown error clarity/latch recovery, compact
working memory/tool discovery, historical blocking reason versus current clearance,
media numeric validation, and previously recorded directory/startup/parity gaps.
No OpenRouter spend added ($0.06470370 of authorized$4 remains campaign spend).

<!-- grok36-bounded-diagnostic-attempt -->
Fresh Grok36 prepared on installedsource142/native141 after canonical35 audit proved
zero saved build tools/candidate. One bounded600s Grok4.6/xhigh author with independent
Codex review for the same media numeric defect. Standard fatal-stack diagnostics active;
this attempt is intended to finish actual app work or capture a reproducible crash trace.
No replay/resume of35, no local models, no automatic installation, max2candidates/one
reviewer repair. Record actual result; no crash fix or model-role promotion claim.

<!-- source142-native141-current-accepted -->
CURRENT INSTALLED: source142/native host141/guardian112. Python/UI full installation
and runtime verification passed; manifest3e807ffd8366a043462c19701cf954700dcdf90b14bcaf586efb3278c07dda09.
Source142 recovery/fatal-diagnostic changes passed21 focused tests4.33s; no broad retest.
Native launch6856/runtime7040 at2026-09-10T12:02:14.543Z. Ready179.368s,
full observed recovery267.721s including the original owned completion delivery.
Native142 screenshot viewed; no page errors, empty composer, all4resources0, no LM
instance retained. Linux servicePID96 verified with -X faulthandler in argv and
exact installed launcher hash. No claim that diagnostics fixed the interpreter crash.

Grok35 is BLOCKED with final main delivery complete. Canonical final audit verified
40events/12artifacts, missing0; interrupted worker has exactly
one model_prepared, zero model_observed, zero mediated_tool.prepared. No worker replay,
candidate or new code; only the original completion was delivered after recovery.
The original blocked reason is historical (resources were unresolved at that time);
current resources are clear. Improve UI/history wording so this is not presented as a
contradiction or as proof of successful work. Grok35 has no coding qualification result.

Installed recovery verifies the exact service owner AND each recorded CLI child are
gone/replaced before releasing their fenced reservation; live/unreadable identities
retain capacity and unknown provider charges remain retained. Actual stranded lease680
was recovered under its H3 executor lock using qualified142 with no effect replay.

Shutdown142 first attempt returned HTTP500. Saved distro receipt identifies only
activity-orchestration-workflows as failed (DistroShutdownIncomplete); all other
participants including H2 finalizer were clean. The runtime had latched cleanup failure
from the earlier interrupted run even after capacity was repaired. Native normal close
then stopped exact processes/distro; this is NOT normal API shutdown acceptance.
Preserve the conservative cleanup guard; improve explicit recovery/error feedback rather
than clearing flags without evidence. No repeated shutdown or broad restart test required
just for reassurance. Evidence:native141-preflight142-shutdown.json,native142-runtime-diagnostics.json.

OPEN priority: Python3.14.7 SIGSEGV root cause (grok35-python-crash.json), unconfirmed-call
recovery presentation and shutdown error clarity, Qwen source reread loop under compacted
16K context, and media numeric overflow. Qwen26 passed simple worker coding;32reviewer and
34real app repair failed. In34 the model's EIGHTH TURN proposed another read, which was
not executed; eight earlier tool calls were executed. No promotion to reviewer/coordinator.
Owner-aware workflow directory, cold startup (~3min), failed-call accounting, larger graph
snapshots and broader UI/creative/four-distro parity remain OPEN. No universal10/10 claim.
Budget remains$0.06470370/$4 for hosted API work. No model/provider is blamed for the
interpreter crash without evidence. Do not replay35 or invent a crash workaround.

<!-- source142-qualified-recovery -->
Source142 QUALIFIED (not yet installed): recover_stopped_local_requests now verifies
the exact local request owner and every bound CLI child before confirming stale
bindings and releasing the fenced lease. Scope is one exact operation, bounded
queries; running/inaccessible/unsupported identities retain capacity; unknown
provider outcomes and quota charges remain unknown/charged. Standard -X faulthandler
enabled in launcher for future fatal thread stacks, not an interpreter-crash fix.
21 focused Linux tests passed4.33s (qualification5.22s), no threads. No broad rerun.
Qualified142 recovery also exercised against actual Grok35 lease under the exact H3
supervisor execution lock: old servicePID95 and childPID1751 both proven absent,
lease680 released, all4resource counts0, no replay/model/tool/candidate dispatched.
Evidence:grok35-bound-owner-observations.json,grok35-capacity-recovered.json,
linux-preflight142.json, candidate-source-142.json. Installer is next; retain native141.
Interpreter SIGSEGV cause and media numeric defect remain OPEN. Grok35 must not replay.

<!-- grok35-interpreter-crash-open -->
IMMEDIATE OPEN: Grok35 submission was followed by Python3.14.7 SIGSEGV in
ar-workflow-dis thread; native host141 and guardian112 remained running, HTTP10190
went down. Kernel address resolves to _PyTuple_FromStackRefStealOnSuccess in the
existing optimized/LTO GIL-enabled interpreter. This identifies a crash location,
NOT its root cause; no speculative interpreter, GC or concurrency workaround.
No core or Python fault traceback was available. Saved canonical history ends at
first model_prepared for workflow-4a3eedcaee290c56f10b86aec95ed4fe-r0; no observed
Grok response or self-build tool mutation. Outcome must remain unconfirmed until
ordinary restart recovery resolves it. Do not replay native-grok-media-20260910-35.
Preserved grok35-python-crash.json includes service log, kernel tail, runtime identity
and recent event metadata. Native existing-owner appCheck/appStart restart issued;
record resulting recovered state before proceeding. Source140/native141 remain
the installed versions; prior acceptance is not proof against this newly observed crash.
Need low-overhead fatal-stack diagnostics for future failures and a concrete root cause
before any code workaround. Qwen34 was unloaded before Grok35; it is not evidence
that Grok or LM Studio caused the interpreter crash. No hosted budget spending added.

<!-- qwen34-blocked-grok35-next -->
Qwen34 app coding trial FAILED, not promoted: native observed blocked110.134s,
main delivered187.621s, no page errors. Eight model calls, eight executed read-only
tools, no candidate or self-build mutation. Catalog correctly exposed9 self-build
tools; implementation.read query returned no tools (capability name), then read query
found repository.read_range. After discovery Qwen repeatedly read lines1-200 and
201-456; context rollover4 times. All8responses were tool_calls with modest output;
no provider/context/output-limit failure. The eighth proposed read was not executed
because the turn limit was reached. Limits/capabilities/failure delivery held.
Verified79 canonical events/34 artifacts, missing0. Owned LM instance released,
resources all0. Parent capability setup refusal was a tester fixture mistake;
corrected with a fresh authorized parent before any model call, no authority bypass.
Evidence: operation-audit-qwen34-final.json, qwen34-diagnosis.json, qwen34-live-inspected.png.
Repeated source reads under compaction remain an OPEN usability weakness for small
workers. Do not expand limits or replay without a concrete improvement. Qwen26 remains
one accepted simple coding worker trial;32reviewer and34real repair failed.
Fresh Grok35 takes the same media overflow defect as author on Grok4.6/xhigh, with
independent Codex review. This is a new isolated candidate workflow, not replay of34.
Source140/native141/guardian112 remain installed. No hosted-budget spend added.

<!-- qwen34-media-validation-open -->
Qwen34 scoped app trial: Qwen3.8 27B at16K remains worker only, Grok4.6/xhigh
independent reviewer. Reproduced finished-media _number overflow for positive and
negative 1000-digit integer gain settings: OverflowError leaks instead of normal
ValueError validation (qwen34-baseline-defect.json). Repair delegated to an isolated
candidate, max2 candidates/one repair round; no automatic installation/promotion.
UI agent selector also still shows raw capsule IDs despite friendly names in the
conversation; OPEN for the UI pass. The numeric repair is selected because existing
candidate qualification can execute its behavioral tests without adding dependencies.
Source140/native141 remain accepted. This trial does not promote Qwen to reviewer or
orchestrator. No previous model trial is replayed. Update this entry with actual result.

<!-- source140-native141-current-accepted -->
CURRENT ACCEPTED: source140/native host141/guardian112. Native141 installed through
the exact six-file envelope transaction native-health141-20260910; same distro and
guardian preserved. Runtime SHA256:2efaae6ee2267e70958da7e85fbdac40dabd41fdbb9f5c093e13829724c4fb9e.
Launch21852/runtime10432 at2026-09-10T11:15:04.655Z. Automatic native UI Ready
175.833s/full recovery181.675s, no page errors, saved Grok33 accepted
conversation restored, empty draft, all4resource counts0. Endpoint4/harness5 applied.
Native141 controls screenshot viewed. No new model call, model loading or hosted spend.

H09 service lifecycle fixes INSTALLED and ACCEPTED: identical registration reuses
one service; conflicting reuse is refused. A duplicate start cannot spawn again;
start/stop overlap is refused while shutdown owns the process. Lifecycle generation
checks discard delayed port/process observations after stop/restart (including the
same PID reused by the fixture). Explicitly stopped services are not probed/revived;
existing HTTP recovery after a failed observation remains available. PID is cleared
after stop; service lookup and index bounds are lock-protected. Native command
bindings now reject command failures/unknown actions; bootstrap distinguishes start
failure from missing configuration and recognizes an already-running service.
Final CTests3/3 passed5.18s with30 service checks plus the actual WinHTTP fixture.
Native concurrent proof: two appStart calls together each returned started:true,
already_running:true,port10190; app remained Ready and all4resources stayed0.
Generic svcStatus/svcAction bindings exposed in direct AR app mode:False.
These legacy bindings therefore have no live GUI acceptance claim when absent;
the direct appStart path and shared lifecycle component are the tested surfaces.
Evidence: native141-build-receipt.json, native141-ctest.txt, native141-installed.json,
native141-acceptance.json, native141-controls-verified.json/.png.

Source140 diagnostic fix remains installed/verified (105 affected passing cases,
manifest15796ffbd718890123983cd26fb2cf446064e67aa5980a71e1bdd8e9519ff6cc). Fully received
but invalid/incomplete required-JSON responses retain validated request-bound usage,
finish reason, response SHA/size and content length in durable failed-turn facts.
Recovery preserves them without repeating model/tools or inventing successful output.
Malformed tool payloads, incomplete streams and aggregate failed-call accounting
remain OPEN. The139 test-fixture hash failure and its140 correction are preserved.

The137 native localhost regression/failed startup and manual recovery remain in
history;138 corrected the constructed health URL to the declared127.0.0.1 ingress.
The actual WinHTTP probe retains its2s I/O deadline, no body wait/no redirect follow,
and proper callback cleanup. Cold startup remains about3minutes; no speed-gain or
universal2s service-control claim. Further cold-start diagnosis is still open.
Owner-aware workflow browsing, compact reviewer working memory, larger graph
snapshots and broader UI/creative/donor parity remain OPEN. No universal10/10 claim.
Qwen26 remains a qualified16K coding worker; Qwen32 reviewer exhausted4096 tokens
without a verdict. Promotion requires a successful scoped role trial. Grok4.6/xhigh33
accepted independent review and exact AR media28 integration remain valid. No prior
trial was replayed. Campaign spend$0.06470370 of authorized$4; no AR-owned LM model.

<!-- source140-current-native141-pending -->
CURRENT ACCEPTED: source140/native138/guardian112. Source140 installed28.356s,
full installed verification0; manifest15796ffbd718890123983cd26fb2cf446064e67aa5980a71e1bdd8e9519ff6cc.
Native launch3904/runtime21884 at2026-09-10T10:52:41.290Z; Ready172.320s/full181.760s,
no page errors, saved Grok33 accepted conversation restored, empty composer, all4
resources0. Native140 screenshot viewed. Endpoint4/harness5 still applied.

New diagnostics CLOSED for this defined boundary: complete buffered/streamed
required-JSON failures now retain a typed content-free ModelResponseObservation
(exact request ID, usage, finish reason, response SHA/bytes, content length). The
mediated model_failed record saves and strictly validates these facts on recovery.
No provider/tool replay, success result, review approval or retry permission is
created. Historical failures remain readable without inventing missing facts.
30 adapter tests passed139; the first new decoder-negative fixture incorrectly
tried constructing an H1 event with a changed payload and original hash. H1 correctly
rejected it before the decoder. Fixed only the fixture in140; reused the30 passing
adapter cases because production hashes were unchanged. Remaining75 checks passed
4.22s/4.361s qualification, no threads. Total105 passing affected cases, not a broad
suite rerun. Evidence: linux-preflight139/140, candidate-source139/140, batch140.
Incomplete streams/malformed tools and aggregate failed-call accounting remain OPEN.

NEW H09 source audit: native service status checked an endpoint even after stop,
and an unlocked port/process probe could overwrite a newer stop/restart. Start
could create duplicate processes; repeated named registration bypassed its guard;
native bindings discarded command errors and reported success. Direct candidate141
adds a lifecycle generation, stop-in-progress guard, no probing of explicitly
stopped services, idempotent identical registration/conflict rejection, duplicate
start refusal, lock-protected lookup/bounds, and truthful binding/start errors.
Existing HTTP recovery after a failed observation is preserved. Deliberately reused
PID42 in controlled interleaving checks ensures the guard is lifecycle-based.
The bounded HTTP probe and declared IPv4 health URL from138 remain unchanged.
Candidate141 is NOT installed yet; final C build/CTest and native acceptance pending.
Early141 builds passed; review added preserved failed-observation recovery and
registration/binding/lookup protections before any installation. Keep actual receipts.

Open: owner-aware workflow directory (currently post-page filtering), cold startup
(~3min, no speed-gain claim), compact reviewer working memory/model fit, larger
portable graph snapshots, broader UI/creative parameter parity/four donor ports.
Qwen remains a qualified16K coding worker26; reviewer32 spent4096 tokens without
a verdict and is unqualified. Grok4.6/xhigh33 and AR media28 integration remain
accepted; no model calls/new hosted spend during these direct fixes. Campaign
spend remains$0.06470370 of authorized$4, no AR-owned LM model loaded.

<!-- native138-current-139-diagnostics-in-progress -->
CURRENT ACCEPTED: source136 plus native host138, guardian112 unchanged. Native138
opened the app itself: Ready174.168s/full recovery182.175s, no page errors, saved
Grok33 accepted conversation restored, empty draft, all4resource counts0. Screenshot
native138-recovered-chat.png viewed. Guardian10364/runtime10944 launched
2026-09-10T10:37:33.677Z. Endpoint revision4/harness revision5 remain applied.
Runtime SHA256:6fa3ae58bf028d84ae50673469db4c2d2303b7ae54b77e7d9e3f4750222aeca4.
Exact six-file envelope transaction native-health138-20260910 verified/activated;
same distro/build retained. Source136 null-content cutoff fix already installed
and verified27.110s during137; not reinstalled for138. Source manifest
80eb7ee25fe887a5b7f82793811f26aab7a9ea7e0e0a524f36287698a62e22a1.

H09 native HTTP: the async probe has one2s I/O deadline, caller-only handle APIs,
callback ownership until HANDLE_CLOSING, no response-body wait/no redirect follow.
Native app health now uses its declared127.0.0.1 ingress. Native138 CTests3/3
passed4.85s. The prior localhost deadline regression, failed137 native acceptance,
manual UI recovery and two QA helper corrections remain recorded, not rewritten.
First recovery helper wrongly JSON-parsed an already decoded binding result (no
navigation); corrected call navigated once but hit the expected destroyed JS
context. A read-only follow-up confirmed success; navigation was not replayed.
Native startup remains about3minutes; no measured speed gain or universal2s
service-control guarantee. The service manager still owns its existing lock and
failure-path process checks. Broader cold-start cost remains OPEN.

NEXT candidate139 IN PROGRESS, not installed: bounded content-free observations
for fully received but rejected required-JSON responses. Proposed canonical
model_failed facts retain exact request ID, provider usage, finish reason, response
SHA/bytes and content length; restart validation preserves them without reissuing
the provider/tool call. This is diagnostic evidence, not a completed model result,
review approval, quota settlement or a retry instruction. Malformed tool payloads,
incomplete streams and aggregate failure accounting remain outside this small fix.
Focused offline qualification running; no new paid/local model trial.

Workflow owner browsing remains OPEN: endpoint filters global pages AFTER paging;
fix needs an owner-aware directory, not unbounded hidden page scans. No owner-index
or analytics code changed. Qwen26 accepted coding-worker evidence is retained;
Qwen32 reviewer still unqualified (4096 reasoning tokens/no verdict); Grok4.6/xhigh33
accepted independent review and exact AR media28 integration remain intact. No new
hosted spend: campaign$0.06470370 of authorized$4. No owned LM model loaded.
The four donor ports/UI/creative parity and other scorecard items remain separate.

<!-- native137-installed-ui-not-accepted -->
CURRENT: source136 installed/verified27.110s, native host137 installed through exact
guardian transaction native-health137-20260910; guardian112 unchanged, same distro.
Native CTests3/3 passed5.26s; silent headers2000ms/trickled headers2015ms, subsequent
successes0-31ms with no response body or redirect follow. Receipt retained separately.
Native UI acceptance FAILED210.013s: the page stayed at the startup document
(about:blank, visibly "Starting UI..."). Guardian independently verified healthy
server/build and completed the transaction. This is NOT accepted native UI recovery.
Actual installed endpoint probe:127.0.0.1:10190/health200 in31ms, localhost:10190/health
failed2000ms,127.0.0.1:10190/200 in16ms. Native app constructed its health URL with
localhost while AR ingress is explicitly IPv4. Direct fix138 changes that constructed
URL to127.0.0.1; no global hostname rewriting or longer timeout. Not yet built/installed.
Evidence: native137-stalled-startup.png/.json (viewed), native137-acceptance.json,
native137-installed.json, native137-build-receipt.json and native137-ctest.txt.
Workflow owner index and provider-failure usage retention were inspected, not modified.
No model calls or new provider qualifications. Qwen remains qualified as worker only.

<!-- native137-health-deadline-in-progress -->
Native H09 update: installed135/guardian112 remain unchanged. First native137
candidate compiled but FAILED runtime_http_health: complete headers returned in31ms;
silent headers failed4031ms; trickled headers exceeded the6s test deadline.
WinHTTP phase/header timeouts alone were insufficient. Failed build is NOT qualified
or installed. Evidence: native-health137-build.txt / CTest LastTest.log.
Revised source uses standard asynchronous WinHTTP with a shared2s deadline, caller-
only handle operations, and callback context retained through HANDLE_CLOSING.
Focused tests now exercise cancellation followed by success within one process.
No claim about observed startup speed yet. Source136 remains qualified/uninstalled.

<!-- native135-current-136-qualified-startup-open -->
CURRENT INSTALLED:135, guardian112 unchanged. Install27.571s, full installed
verification0; manifest6613c3c7fd511131a0af54d3a677c020f780d0a0cad6f7860b169f644865d770.
Native launch8780/runtime16888 at2026-09-10T09:43:00.120Z. Ready168.113s and complete
recovery173.507s, no page errors, saved Grok33 accepted conversation restored,
empty draft, all4resources0, endpoint revision4/harness revision5 applied.
Exact installed View workflow link opened accepted Grok33 directly from Chat and
its Rounds/reviews disclosure; screenshot native135-installed-workflow.png viewed.
Native preview already proved unsent draft retention with no orchestrator POST;
do not repeat the same acceptance checks. AR media28 exact repair is installed
since134, with real candidate qualification and independent Grok33 review preserved.

NEXT QUALIFIED (not installed):136 fixes the buffered null-content variant of an
output cutoff. finish_reason:length + content:null now becomes empty partial
content, consistently with streaming, so required JSON fails output_budget_exhausted
instead of invalid_response. Normal non-length null validation remains unchanged.
30 focused real adapter cases pass0.23s/1.741s qualification, no threads. This is
an offline compatibility regression, not a new successful local-model review.
Batch136 frozen; combine it with the next justified change to avoid another small
standalone restart. Broader provider failure usage/partial-response recording is
still OPEN: adapter validation can fail before a complete ModelExecutionResult is
recorded. No claim that current error classification restores all provider metrics.

Startup diagnosis from EXISTING134/135 logs (no new restarts/model calls):135
guardian starts runtime13.010s after launch; first serve lifecycle62.966s, implying
serve begins62.472s. Server composition56.559s, listener119.032s, guardian ready
120.006s; UI ready is later. Model harness13.387s, operation directory7.329s,
master capsule27.605s. Native setup log birth14s/end25s; distro-instance file57s.
The roughly32s gap between setup completion and instance creation is not yet
attributed. Warm import-only processes: settings0.129s/resources0.170s/checkpoint
0.231s/CLI1.135s. Warm installed RECORD verify0.420s/pip check0.371s. These do NOT
establish cold-start costs or an improvement. One diagnostic call initially omitted
the required guardian build identity and was correctly rejected before verification;
helper corrected, product unchanged. Do not rerun these diagnostics for reassurance.
Evidence: startup134-135-stage-correlation.json, startup135-import-costs.json,
startup135-verification-costs-b.json. The first native preview's callback mistake
and its corrected successful result also remain recorded.

NEW H09 native health-check gap from source audit: Windows service readiness calls
the generic WinHTTP GET while holding the service-manager lock. That GET has no
explicit short health timeout, uses default proxy behavior, and reads the entire
body before returning status. A stalled body can delay readiness/control even after
successful headers. This is a concrete robustness gap; its contribution to the
observed32s/late UI readiness has NOT been proven. Next investigate a dedicated
bounded status probe using normal WinHTTP APIs; preserve existing health identity
and no inference from a merely live process. No native C/guardian change made yet.

Qwen: accepted16K coding-worker26 retained; reviewer32 spent all4096 output tokens
reasoning with no verdict and is unqualified. No further local reviewer trials
this slice. Grok4.6/xhigh33 accepted/delivered; Codex coordination remains in use.
No further hosted spend; campaign spent$0.06470370 of authorized$4. All provider
trial histories are terminal and must not be replayed. No AR-owned model loaded.
Other open work: owner-filtered workflow directory browsing, compact review working
memory, cold startup, large-graph portable snapshot limits, broader UI/creative
parameter parity and the four donor ports. No universal10/10/completion claim.

<!-- ui135-native-preview-qualified -->
135 qualified for installation.84 focused UI checks (48 activity +36 navigation)
passed in under1s combined;7 saved-history Linux checks2.74s, qualification3.774s,
threads0. Actual native WebView candidate-asset preview PASSED22.902s: Chat's saved
team result opened exact accepted Grok33 workflow on Process despite empty first
directory page; unsent draft survived Chat->Process->Chat, then QA draft removed.
No orchestrator mutation POST/model call/page error, all4resources0. Screenshot
native135-ui-preview-b-process.png viewed. Installed134 assets restored after preview.
First preview failed before the feature ran: QA route callback accidentally bound
Playwright's Request argument as response bytes; fixed helper only. Actual product
candidate unchanged, no model work repeated. Failed32.097s receipt retained.
Next normal idle install135 and one startup/recovery observation. Underlying global
workflow-directory pagination remains open; exact saved-result access is now fixed.

<!-- native134-accepted-ui135-in-progress -->
CURRENT: complete134 installed and native accepted, including exact AR media28
candidate and direct133 output-limit diagnosis. Install26.775s/full verification0;
manifestSHA9978000fef2cb6dae676785241c63ffde04535ff1870d3f6144c73e25d54b668.
Guardian112 unchanged; native launch22072 at2026-09-10T09:26:28.666Z.
Ready167.177s/recovery182.404s; screenshot viewed, saved Grok33
accepted result recovered, no page errors, all4resources0, endpoint revision4 applied.
Cold startup remains slow; no latency improvement claimed. No model left loaded.

Direct135 UI follow-up in workspace: context/output/format/empty-response failures
now have plain explanations in saved Chat; original diagnostic details preserved.
Team result gains View workflow, using its validated owner/workflow identity to
open the existing Process panel directly. Last viewed workflow is retained for
that owner in this browser session; changing owner cannot reuse a foreign target.
One normal bounded directory read remains; no automatic page-scanning, model call,
Run/permission POST, new cache/index or server authorization change. Initial exact
read retains existing owner/schema checks and late-response/disposal controls.
48 affected saved/live activity checks pass0.422s;36 workflow/Process checks pass
0.437s, including exact open from empty page, foreign-owner rejection, selection
restoration and no POST. Native draft/navigation check next before installation.
Underlying global directory pagination remains OPEN for browsing without a known
workflow; this direct result link resolves a common access path, not that index gap.
Qwen worker26 qualified; reviewer32 failed; broader local roles still unqualified.
No further local reviewer retries or hosted spending this slice.

<!-- media134-integrated-qualified-grok33-delivered -->
Current checkpoint: installed132; combined133+134 qualified, installation next.
Fresh Grok4.6/xhigh33 ACCEPTED at318.583s; main delivery completed351.361s,
all4resource counts0. Canonical110events/41artifacts verified. Seven actual Grok
calls inspected state, exact diffs, qualification logs and surrounding module.
Original blocked28 and local29-32 histories remain unchanged. Exact AR-authored
media28 two-file candidate integrated into workspace with verified preimages,
afterhashes and backups: nested compressor/EQ values now immutable, exported
JSON remains independently mutable. Frozen134 focused media checks27pass15.56s
(15.714s qualification), no threads. Direct133 output-limit diagnosis already
qualified99pass3.45s; install both together from132, one normal idle restart.
Qwen coding-worker26 remains qualified. Reviewer32 did not finish its verdict;
4096 output tokens were all reasoning, not a malformed nonempty final. Reviewer,
sub-orchestrator and main roles are not qualified. No more local reviewer trials
this slice. Further evidence/working-memory fit remains OPEN. No new hosted spend.
Evidence: media28-integration.json, batch134.json, linux-preflight134.json,
operation-audit-grok33-final.json in artifacts/qa/harness-readiness-20260907.
Earlier checkpoint entries below are historical, not the current installation state.

<!-- grok33-review-accepted-awaiting-delivery -->
Grok4.6 xhigh fresh33 workflow ACCEPTED reviews_accepted at318.583s within the
existing reviewer/workflow deadline. Main completion delivery still running;
no integration or all-resources-clear claim yet. Native132 remains installed.
Direct133 output-cutoff diagnosis qualified99 Linux checks3.45s/4.569s,threads0.
Await full main delivery/cleanup, verify canonical review/evidence, then integrate
exact media28 bytes into134 and install133+134 together once. No new tests of
old model fixtures, no candidate qualification replay, no hosted spend.

<!-- harness133-output-cutoff-implemented -->
Direct133 reuses existing output_budget_exhausted code when a provider reports
finish_reason:length and required JSON is incomplete/empty, instead of misleading
invalid_json_output. Complete invalid JSON/type and normal-stop validation stay
strict; no content echo, invented verdict, retry or output-budget increase. Applied
consistently to streamed and buffered HTTP response parsing; existing typed failure
receipt preserves exact classification. New focused cases cover real parsing plus
recovery facts; qualifying133 while Grok33 reviews saved candidate on installed132.
133 harness bundle will NOT need a separate restart: if media review passes,
freeze media134 over133 and install combined bundle once from installed132.
Media helper still unexecuted; requires accepted Grok33, released132 residency,
allresources0, exact media candidate approval/qualification/preimages and afterhashes.
Future134 install_changed explicitly includes already-qualified133 adapter patch.

<!-- qwen32-terminal-grok33-prepared -->
Qwen32 BLOCKED; main delivered275.093s; all work/cleanup cleared; owned132 Qwen
unloaded/released. Canonical91events/37artifacts verified. Local first5 calls
succeeded. Turn6 failed invalid_json_output; exact LM final response had
finish_reason:length, empty content/no tool calls,4096 completion tokens ALL
reasoning (10943 prompt tokens,total15039). Thus no final verdict was produced;
not a malformed nonempty JSON verdict. Context132 stayed within16K. No extra
Qwen review trial this slice: retain accepted coding-worker26, reviewer stillOPEN.
New diagnostics gap: reviewer token-limit/empty final classified invalid_json_output;
current provider JSON validation precedes runner empty-response handling. Record
this accurately; do not invent content, raise output budget or claim reviewer
readiness. Further compact reviewer evidence/working-memory effectiveness remains
open; Qwen32 still used several archive pages after real diff delivery.
Fresh Grok xhigh33 read-only saved-candidate review prepared and Run observer
launched: native-grok-review-20260910-33 / grok-review-control-20260910-v33.
No old workflow replay, new candidate/tests, overwrite of existing H4 approval,
route fallback within old run or hosted spend. Source132 stays installed.
Media helper not executed; adjust fresh accepted review identity to33 only after
its truthful result is accepted. Future media133 still reserved.

<!-- qwen32-prepared -->
Native132 accepted Ready135.04s/recovery145.179s, no page errors, all4resources0,
saved Qwen31 failure restored and screenshot viewed. Fresh Qwen32 16K instance
ar-lms-c56169d02cf0444db7f43ed800baa581 verified READY/no settings differences;
mainGpu readback remains unreported. Fixed-role reviewer workflow
native-qwen-review-20260910-32 / qwen-review-control-20260910-v32 created once.
Native Run observer launched; inspect issuance/result before any resumption.
Same saved media28 candidate, no builds/test reruns/new H4 approvals/old replay.
One fresh Qwen reviewer qualification withv9; if it still cannot finish, keep
accepted worker role and finish saved media review with Grok xhigh. Grok33 helpers
are prepared only, NOT issued; no silent workflow retry or changed old verdict.
Media helper remains unexecuted, depends on fresh accepted review/released residency
and exact evidence. Future133 reserved for media integration. No hosted spend.

<!-- harness132-installed -->
Complete132 installed26.619s; full installed verification0. ManifestSHA
3349d54975e1ce94960471ccd9edadad19a86df1548d77d8fd14bf5b7574ac37.
Guardian112 unchanged; native launch PID11696 at2026-09-10T08:56:40.819Z.
Native acceptance observer running; no new live model qualification claimed.
Fresh reviewer32 prepared, not issued. Model131 released normally, all resources
were0 before shutdown. Actual media candidate remains unintegrated/uninstalled.

<!-- harness132-qualified-real-reproduction -->
Frozen13276 affected Linux checks pass26.48s/27.413s qualification, threads0.
Saved actual Qwen31 turn3 reproduced offline against exact saved messages:
v8 hides all fresh answers (19319bytes); v9 delivers module AND test diff unchanged
(27295bytes), under exact30716-byte budget; log stays hash-recallable. No model
calls/canonical writes. qwen31-v9-delivery-reproduction.json. Earlier versions,
exact replay, unchanged source manifests, corruption rejection and latest-reader
protection covered. Normal idle install132 and one fresh reviewer32 next.
No media integration has occurred; helper guarded for fresh32 acceptance/model
release and future media133. Subsequent work uses a reliably completing reviewer;
Qwen advancement stays limited to evidenced roles.

<!-- qwen31-exact-context-cause-132 -->
Canonical98events/38artifacts verified. Qwen31 correctly called review_state then
batched actual module diff, regression-test diff and qualification-log reads.
Contextv8 archived ALL three fresh results before the next model call. Qwen spent
remaining turns re-reading archive pages, including duplicates, then a five-page
batch could not fit protected latest answers plus immutable16K-base instructions
and accumulated receipts. Five local model calls, no provider400; no verdict.
Measured turn3:30716-byte message budget,19319-byte all-reference projection,
32151bytes if ALL three latest answers retained. Thus retaining all does not fit.
Direct132 contextv9 spends remaining capacity on latest answers in call order,
retains each exact answer that fits, archives others. Real assistant/all matched
tool responses and unchanged receipts remain; old groups stay whole. No transcript
rewriting, summarization, altered result numbers or read-result truncation. Saved
v1-v8 run behavior remains version-bound. Latest archive-reader protection unchanged.
This is a general context-delivery fix; no expanded context/time/retry budget.
Media helper remains unexecuted;132 now harness; future media133 reserved.

<!-- qwen31-context-blocked -->
Qwen31 reached actual local inference/tool execution with131 compatibility fix.
Native workflow failed executor_error:context_budget_exhausted while reading
archived tool results; no final reviewer output. Exact canonical audit pending
before assigning the context failure to model strategy vs harness payload design.
No accepted reviewer role claim; successful coding worker26 remains valid.
Source131 installed, original media28 still unintegrated; helper correctly refuses
blocked31. Work processes/cleanup cleared after main failure delivery; owned131
model residency remains. No silent acceptance, retries, or old-run mutation.

<!-- qwen31-prepared -->
Native131 accepted Ready145.998s / recovery153.906s,
no errors/all4resources0/saved Qwen30 blocked result recovered; screenshot viewed.
Qwen31 ready16K instance ar-lms-6053da63f27f4fe58fd88e313a9cda49,
verified-ready receipt confirms settings/no differences (mainGpu not reported).
Read-only wait observer ensured readiness without reloading. New fixed-role
review qualification owner qwen-review-control-20260910-v31 / workflow
native-qwen-review-20260910-31 created once; actual Run observer launched.
No builds/tests/new approvals/old terminal replay/hosted spend. Reviewer role
not qualified until exact live review and main delivery pass.
Read-only current startup timings saved startup131-stages.json: server setup
about55s; master capsule graph initial replay27.07s, model harness12.733s,
operation directory6.821s. Pre-server launcher/startup time remains separate;
do not attribute whole150s recovery to Python or claim a new performance fix.

<!-- harness131-installed -->
Complete131 installed25.07s, full installed verification0. ManifestSHA
cf035e62359c7ad2da47d338bd1e057eb140a01044470c1aef46f6c57b327f75.
Native guardian112 launch PID6412 at2026-09-10T08:34:31.455Z; recovery observer
running. No live131 model claim yet. Fresh31 uses verified-ready load observer
(read-only waits, never reloads) then actual native Process Run and screenshots.
Media candidate remains isolated/unintegrated; original28/29/30 terminal histories
preserved. No hosted spend. Both LM compatibility findings retained above.

<!-- harness131-qualified -->
Frozen13139 affected Linux checks pass9.11s/9.976s qualification, no threads.
Both LM tool-free and tool-enabled finals retain strict object rejection;
normal tool calls pass; non-LM wire unchanged. Owned130 model released; exact
native130 normal shutdown/process exit/WSLStopped confirmed. Installing131.
Fresh31 reviewer setup prepared but not issued; no current model work/spend.

<!-- qwen30-grammar-diagnosed-131 -->
Qwen30 BLOCKED before inference; parent delivered122.264s; process/cleanup0,
only owned130 model residency remains. Canonical59events/15artifacts verified.
LM logs show HTTP400 Failed to initialize samplers: failed to parse grammar,
empty grammar root. Three inert short probes (no tools executed): explicit object
properties:{} / additionalProperties:true succeeds200; adding tools still400;
identical tool request without response_format succeeds200 with real tool call.
Evidence lmstudio131-{schema,tool-schema,tool-only}-diagnostic.json. This is
LM Studio response-grammar/tool compatibility, not model reasoning. Direct131:
only lmstudio uses ordinary inference when tools are available, retaining
require_json_object host validation before strict workflow contract acceptance;
tool-free JSON requests use explicit standard object schema. Other endpoints
unchanged. No auto fallback/retry, semantic rewriting, or validation bypass.
130 remains installed pending affected qualification/normal idle install131.
Media helper remains unexecuted; future fresh reviewer31 required; media132 reserved.

<!-- qwen30-prepared -->
Native130 accepted: Ready146.888s (exact native130-acceptance.json governs), saved
Qwen29 blocked result recovered, empty composer, no page errors/all4resources0.
Fresh Qwen3.8 27B16K instance ar-lms-025f041388b24b58a6271dd24c62d38c now READY,
verified receipt lmstudio130-status2.json; initial load-ready file actually showed
loading and remains unchanged. First preparation safely refused loading before
any mutation; prepare-qwen30-v2 succeeded once after readiness. No repeated load.
Owner qwen-review-control-20260910-v30 / workflow native-qwen-review-20260910-30;
fixed tester-supplied reviewer qualification, same saved media28, no new builds,
no test reruns/no candidate review overwrite. Native Run observer launched once.
New reviewer role not yet qualified; inspect terminal result/evidence before claim.

<!-- harness130-installed -->
Complete130 installed27.446s, installed verification0/680files. ManifestSHA
be3d295c369ad78ddd86e146a8fd039f4eb72601a730eac5da437e36e99d5c55.
Guardian112 unchanged; normal native launch PID20232 at2026-09-10T08:21:25.094Z.
Native readiness/recovery observer running; no live acceptance claimed yet.
Prepared Qwen30 uses the same bounded saved-candidate review with fresh IDs and
16K residency after acceptance. Media helper still unexecuted; requires fresh30
accepted,130 residency released, allresources0, exact saved qualification/approval
and source hashes. Reserved131 for media integration only if those checks pass.

<!-- harness130-qualified -->
Source130 qualified37 affected Linux checks in8.51s; no surviving threads.
129 was NOT installed: test collection exposed a new fixture's absolute import;
corrected to existing relative-test import convention and froze fresh130.
Production format mapping unchanged between129/130. Full provider transport,
object validation, tool calls, exact other-provider wire and context bounds pass.
Owned Qwen128 unloaded/released and native128 normal shutdown confirmed (both
Windows PIDs absent, exact WSL distro Stopped). Installing130 complete bundle now.
No candidate integration, model retry, new qualification run or hosted spend.

<!-- qwen29-format-diagnosed-129 -->
Qwen29 failed before inference: outgoing reviewer request uses response_format
json_object, rejected by this LM Studio server. One inert 0.189s probe confirmed
HTTP400: response_format.type must be json_schema or text. Evidence:
lmstudio129-format-diagnostic.json and canonical audit55events/13artifacts.
Not a Qwen reasoning failure; accepted worker26 remains. Direct source129 maps
only explicit lmstudio provider JSON-object requests to standard json_schema
with object root; other endpoints retain exact existing wire. Host final JSON and
workflow verdict validation remain required; no fallback/replay/retry increase.
Official contract: https://lmstudio.ai/docs/developer/openai-compat/structured-output
129 reassigned to this harness fix; media28 integration helper remains UNEXECUTED
and still deliberately refuses blocked Qwen29. Media candidate source not copied.
Frozen Linux affected checks and a fresh local reviewer30 will test the fix.
Provider status-only diagnostics remain open; no raw response bodies exposed.

<!-- qwen29-terminal-blocked -->
Fresh Qwen reviewer29 ended BLOCKED missing_or_mismatched_output:review. Main result
delivery completed91.618s, all work processes/cleanup0, only owned Qwen128 residency
remains. This is NOT accepted reviewer readiness. Exact cause is not established;
canonical terminal audit requested before attributing model vs harness failure.
No candidate changes, qualification rerun, review overwrite or workflow replay.
The prepared integration helper remains unexecuted and requires fresh accepted
Qwen review plus released residency;129 is reserved for exact AR media integration
only if those gates pass. Current installed source128 remains healthy/unchanged.

<!-- qwen29-prepared -->
Qwen reviewer29 prepared (fixed-role qualification, tester supplied assignment):
owner qwen-review-control-20260910-v29, workflow native-qwen-review-20260910-29.
Codex worker only publishes exact saved media28 candidate evidence; Qwen3.8 27B
independently reads actual diffs/test logs and returns workflow review-v2, then
Codex parent receives result. No builds authorized, no test reruns/new candidate,
no overwrite of existing Grok H4 review, no old-workflow replay, no repairs/fallback.
Fresh instance ar-lms-7cb8783ede1e4eb69f8ebd4b25bf1614 loaded16K via SDK/nativeUI;
context/flash/disabledGPU/offload/strictVRAM confirmed, mainGpu not reported.
Only that owned residency remains before dispatch, all work processes/cleanup0.
Native128 recovered screenshot inspected; diff acceptance retained. Run observer
run_qwen29.py now launched; inspect issued/observed receipts before any resumption.

<!-- harness128-native-diff-accepted -->
Installed128 native acceptance PASSED: Ready160.065s, recovery166.751s,
no page errors, exact saved media28 failure/approval explanation restored, resources0.
Install27.346s; complete installed verification0; manifest
a886f49ab0749801a9a171c27a403afa65b3113dcd87c678bcdf2552ea48a463.
Guardian112 unchanged; launcher8428 started2026-09-10T07:58:50.098Z.
Native new candidate_diff API accepted for media28 exact module:60629 verified input
bytes ->1665 complete diff bytes (97.25% reduction), one page, matching before/after
and diff hashes. Actual call10.099s includes full candidate/source verification;
this is payload reduction, not a claim of97% wall-time improvement. No model calls.
Qwen3.8 27B16K load issued once through native LM Studio SDK controls under128;
configuration/readiness to be verified before one read-only reviewer trial29.
Existing media28 candidate/source remains unintegrated; no old-workflow replay.

<!-- harness128-qualified -->
Frozen128 qualified:79 Linux tests passed62.56s (63.836s qualification), no surviving
threads. Focused Windows47 passed142.65s; separate discovery/legacy-wire29 passed
3.98s. UI code unchanged from native127; reuse its accepted33 checks and real
fault/retry screenshots. No repeated CLI/local coding fixtures. Next normal idle
install128, native exact diff read of saved media28 candidate, then bounded Qwen
reviewer trial at16K to test a step above its accepted worker role. Media28 stays
terminal/blocked despite its saved Grok candidate approval; no workflow replay.
No128 installation or new local model load has occurred yet.

<!-- harness128-diff-implemented -->
Direct128 adds application.self_build.review_diff / candidate_diff API action,
public schema/example and role-scoped read projection. Exact candidate plan and
both full file hashes verified using shared review-file checks. Unified diff is
paged4096chars max, with3 context lines; explicit128KiB/2048-line input limits
bound matching. Oversized inputs fail clearly and retain existing file-read path.
Unicode, CRLF and missing final newline stay visible; no hidden truncation or
model interpretation. Reviewer guidance prefers exact deltas and optional context.
29 focused discovery/version/strict-wire checks passed3.98s. Other targetedWindows
integrity/API/role tests still running; frozen128 Linux qualification starts next.
No model calls or candidate integration. Installed127 remains. Media28 candidate
is qualified and independently approved but its workflow return remains failed.
Prepared integrate_media28.py must not be run as-is:128 is now harness diff batch,
and its accepted-workflow guard intentionally rejects failed28. Future integration
needs a new explicit receipt without rewriting/replaying28's terminal workflow.

<!-- media28-exact-review-diagnosis -->
CORRECTION to earlier timeout checkpoint: Grok DID record independent candidate
approval before its timeout. Verified204 canonical events/77 artifacts, missing0.
Review media-review-e521f2c67bbc594e2e844edd96090c19 approved candidate e521...,
event307893b92526c0878252c9263391e9e0f91e011dd0ffa72a23e7b5c8814be2e5,
artifactdc7a5b9e3049d3e8074216e44a49245d823493db69a023afa4d180f209022fc2.
The seventh model turn failed at the fixed reviewer task deadline BEFORE returning
the required workflow review-v2 response. Parent accurately distinguished saved
candidate approval from blocked workflow; all resources0. Do not replay28 or
manufacture a workflow verdict from the approval. No source integration occurred.
Concrete efficiency cause: Grok read both entire30KiB module versions in16 file
pages, plus2 test pages and5 log pages. Six successful Grok calls used222.967s
provider time; context grew10209->55634 prompt tokens before the final return.
Current review_file guidance requires following pages until complete; no exact
changed-region read exists. Direct harness fix next: bounded hash-verified unified
diff view with existing file-read fallback for oversized inputs, preserving all
source/plan/sealed-file checks and independent review authority. No increased
reviewer time budget, retries, semantic rewriting or test bypass.

<!-- media28-review-timeout -->
Media28 terminal BLOCKED: workload_task_timeout:media-review. Author prepared actual
candidate-plan-e521f2c67bbc594e2e844edd96090c19; all3 required checks passed (6host,
58candidate including7 new media regressions). Exact two-file candidate retrieved
and SHA256 verified; direct code inspection shows simple mapping proxies/tuple
storage and explicit fresh JSON containers, no dependency or harness changes.
Grok4.6/xhigh reviewer timed out; independent approval was NOT obtained. Parent
reported failure automatically by669.686s; all4resources0. No replay, fallback,
quota increase, promotion or shared-source integration. Installed127 remains.
Prepared integrate_media28.py is intentionally NOT run; it requires accepted
workflow and independent approval. Candidate files are only in QA/saved H4.
Canonical final audit requested once; investigate exact review calls before fixing
its cause. New H08/H09 real-module review efficiency/timeout gate remains OPEN.
User asks about Qwen progressing beyond worker: existing16K author qualification
stands; future bounded reviewer/sub-orchestrator trial may test advancement,
without treating worker success as evidence of coordinator/reviewer reliability.

<!-- media28-issued -->
AR real media repair28 issued ONCE via native Chat, request
chat-7d5c089f-f902-4efe-bb58-f4ca3058ba22, owner media-control-20260910-v28,
expected workflow native-media-20260910-28. AR must create its author/reviewer and
workflow; tester created only the conversation owner and scoped user access.
Native observer run_media28.py / run-media28-process.json; no terminal replay.
Two isolated candidates authorized in visible Chat control. Codex main/author,
Grok4.6/xhigh review; no hosted spend or local model residency. Installed127 is
unchanged while this runs. No success/qualification/review claimed until recorded.

<!-- harness127-native-accepted-media28-open -->
Installed127 native acceptance PASSED: Ready162.29s, observer167.344s,
all4resources0, no page errors, hosted27 final conversation restored. Install28.719s,
full source verification0; manifest4f64a8cccc37a1b91e14bd3824454f2c0efe2a7cabed07d375f3c91d4edb7bb1.
Guardian112 unchanged, launcher15216 started2026-09-10T07:23:24.665Z.
Targeted native Process read-failure test PASSED19.376s: one inert child metadata
creation triggered real directory refresh; exactly one GET snapshot was aborted.
Same owner/workflow/evidence DOM and draft survived failure and successful retry200;
original draft restored, no model calls, all4resources0. Both screenshots inspected.
QA first attempt only misselected a nested summary, failed BEFORE any mutation;
corrected direct summary selection passed. No product failure or replay involved.
H10 same-owner background remount/blank Process gap closed for this boundary.
New media28 issue REPRODUCED (non-harness): FinishedMediaPlan only freezes its outer
audio mapping. Nested compressor dict, EQ band dict and EQ list remain mutable.
Post-validation edits change plan_sha256 and compile invalid FFmpeg filters (ratio
and gain1000000), violating the immutable plan contract. No FFmpeg was launched.
Evidence: media28-immutability-reproduction.json. Next AR-owned real repair is scoped
to finished_media_contracts.py plus one packaged executable regression test. Codex
main/author and independent Grok4.6/xhigh review; max2candidates/1repair/600s. No
shared-source edits, promotion, library/model installation or old trial replay.
This tests useful app coding after local26/hosted27 acceptance; it does not close
creative activation, video/UI parity, startup or full portable self-promotion.

<!-- harness127-qualified-hosted27-accepted -->
Hosted27 ACCEPTED end to end on installed126: OpenRouter GPT4.1-mini32K author,
Grok4.6/xhigh independent review, Codex parent final delivery. Reviewing75.975s,
accepted173.14s, delivered217.406s; all4resources0, no page errors.109 canonical
events/35 artifacts verified; no missing operations. Candidate stays unpromoted.
Explicit strict=false resolved the live optional-field failure. Combined with
local26, fresh local/API author->qualification->review->parent smoke gates pass.
Do not repeat these fixtures; this is not universal10/10 or completion of4ports.
Hosted27 cost0.00974160 USD; campaign0.06470370, authorized remaining3.93529630.
H10 confirmed: background directory metadata refresh remounted same-owner Process,
discarded workflow/evidence selection; a following request timeout hid the panel.
Source127 preserves mounted Process for same-owner directory updates and retains
saved details on refresh failure with inline Retry refresh. Owner changes still
remount; no authority broadening or toast.33 focused UI tests pass. Frozen127
qualification passed3.411s with667 exact frozen-equivalent inputs verified before
and after Windows Node tests. Python unchanged; reuse126's66 Linux tests explicitly.
Installed remains126 pending normal idle127 install and targeted native UI proof.
No local residency/model calls are required for this UI acceptance. Startup, safe
provider diagnostics, portable graph export and broader creative/UI gaps remain.

<!-- harness126-native-and-hosted27-review -->
Installed126 native acceptance PASSED; screenshot native126-recovered-chat.png
inspected, recovered accepted local26 conversation, no page errors/empty composer,
all4resources0. Full680files13,957,601bytes verified; install28.164s, manifest
606f77cf7dc750aa83337858d460e8c42ae4c7d591ab01a993bbd2513db145e2.
Guardian112 unchanged; launcher1824 started06:58:04.315Z, saved default routes.
Native Ready146.937s/observer155.772s. No startup improvement claimed.
Fresh hosted27 now runs OpenRouter GPT4.1-mini32K author -> Grok4.6/xhigh reviewer
-> Codex owner under installed126/policy8. Author completed and review started
75.975s; explicit strict=false resolved the repeated forbidden add-field failure.
Final verdict/delivery/resource cleanup are still pending. No local residency,
provider fallback, candidate promotion or old-run replay. Prepared task grant2,
max1repair and600sdeadline remain fixed. Budget after125 probes3.94503790 USD.
Local26 actual author took6 turns with no archive paging after receipt projection;
Grok review took5 turns. Its prose incorrectly said five test methods; saved
candidate source has nine (parent's nine was correct). Checks/edge cases/review
IDs were valid. Record this minor model-reporting accuracy gap; do not build
heuristic count-rewriting into the harness or confuse it with a failed check.
H10 Process disappearance has a concrete code lead: refreshCapsuleDirectory in
ui/app.js rerenders the entire current workspace whenever the directory display
signature changes, including health/capsule metadata. Same-owner Process state
can therefore be discarded even though its own mounted loader preserves state.
No UI code changed yet; preserve owner/authority isolation when addressing it.
Other startup/provider-error/portable/UI/creative gaps remain in the scorecard.

<!-- harness126-local26-accepted -->
Local26 ACCEPTED end to end on installed125: Qwen3.8 27B16K author completed,
three fixed qualification checks passed, actual Grok4.6/xhigh independent reviewer
read sealed files/logs and approved, Codex parent received final report. Candidate
candidate-plan-caf8e13de7cfedb95a4345a3fda342b3 remains unpromoted. No manual
worker output, code change, injected final response, retry or test bypass was
needed. Review phase179.114s, accepted410.986s, parent delivered456.535s.
123 canonical events/41 artifacts verify; no missing operations. Owned Qwen125
instance released normally after completion; work processes/cleanup0. Screenshot
local26-review-selected-inspected.png inspected and shows exact approved review.
This closes the fresh local author->qualification->Grok->Codex smoke, not general
10/10 or all four ports. Do not repeat this accepted fixture for reassurance.
New observed H10 UI gap: during the run the selected agent stayed local26 but
Process returned to page1 with an empty workflow picker, hiding current work.
Saved native125-process-selection.json/png proves the state; root cause not yet
confirmed. First-party workflow and operation reads remained correct. Native
Next-page/View/Inspect recovered the actual review. No guessed UI cache fix.
126 explicit-optional transport policy qualified:66 Linux checks28.10s, no
threads, preserving old1-7 requests and current exact archives/host validation.
Normal idle installation126 next; then fresh hosted27 with no local residency.
Two inert optional-field probes cost0.00078960; total campaign0.05496210 USD,
remaining authorized3.94503790. Balance4.897197168. Provider diagnostics,
startup, workflow visibility, portable graph export and broader ports remain open.

<!-- harness126-explicit-tool-optionals -->
Installed125 native recovery accepted:680files13,956,505bytes verified;
install29.47s, manifest009404254090c4f20f0cac5ebb25711cba6ddb6555f1f2b4cfce90bf7ee46d98.
Ready147.82s from observer, total153.742s; cold startup remains open. Native
launcher12604/runtime19652 started06:34:30.517Z, default saved routes, no page
errors/all4resources0. Screenshot native125-recovered-chat.png inspected.
Actual local24 receipts under125 projections: preparation5032->733bytes,
qualification9410->1316bytes. Full saved H4 records and reviewer reads unchanged.
Fresh Qwen26 is running16K against125; no result yet. Model instance
ar-lms-5cad9bfd7a9b4d7fa668ec7c8ad2ee06 has verified config/no active readback
differences before work. No old terminal run replay.
New hosted compatibility finding: inert GPT4.1-mini probe using the actual AR
proposal schema repeated all forbidden add fields even in a563-token prompt,
with explicit omit instructions. Same request plus function.strict=false returned
only correct path/action/after_content. Both calls have saved exact request and
response receipts, ZERO tool executions. This supports a provider normalization
cause for hosted25; it is not a completed workflow acceptance or proof of where
inside the provider transformation occurs. No model argument is silently removed.
Direct126 adds explicit false to provider-visible tool schemas under durable
context policy8. Policies1-7 keep their exact omitted flag. v8 otherwise keeps
v7 compaction and full host argument/authority checks. Serializer preserves None
by omission and rejects non-boolean coercion. New tests caught and corrected
frozen-schema reconstruction and missing version mappings before install.
25 focused checks passed; corrected compaction/recovery case1passed3s.
Frozen126 Linux checks underway; installed stays125 throughout Qwen26.

<!-- harness125-author-result-efficiency -->
Local24 Qwen3.8 27B16K proves v7 compaction works live: no empty responses;
eight real turns continued through archive recall and H4 qualification. Candidate
candidate-plan-a644bcda7361dd2ca7c11da30f009219 passed all3 fixed checks/native
returncodes0. No independent Grok review or promotion. Workflow still blocked
at8-turn limit; parent delivered243.911s.92 events/39 artifacts verify.
Cause: prepare returned5032bytes, qualify9410bytes. Turn5 retrieved candidate ID,
turn7 read the first qualification page, finalturn8 requested its second page.
No tool failure, invented ID or failed test. New H08 efficiency gap: internal
lease/plan records hide a small verdict behind needless model read turns.
Direct125 narrows only typed author prepare/qualify responses to exact IDs,
statuses/check evidence/log digests. Full H4 journals/files/logs and reviewer
tools stay intact. No budget increase, acceptance shortcut, discarded model
arguments, terminal replay or extra retry. Result views participate in existing
tool implementation hashes.62 frozen Linux checks passed20.12s; no threads.
Three focused summary and role-boundary tests also passed on Windows. An older
discovery fixture assumed all self-build tools fit page1; it now follows pages
while retaining exact status-search priority. No production discovery change.
Qwen124 owned model released normally. Installed124 pending normal125 shutdown
and install. Next fresh Qwen check verifies final handoff with compact receipts,
then actual Grok review. Hosted25 argument discipline and other scorecard gaps
remain open; OpenRouter campaign spend0.05417250 USD, remaining3.94582750.

<!-- harness124-hosted25-terminal -->
Hosted25 GPT4.1-mini at32K reached its bounded8-turn limit after1 assessment
and10 rejected proposals. The model kept including edits and preimage hashes
for add actions despite precise rejection; source used real newlines this time.
The outgoing AR schema requires only path/action for each change and does not
force optional properties. Provider-side normalization is unproven; do not label
this a confirmed provider/schema defect or silently discard model arguments.
No candidate, qualification, independent Grok review or promotion occurred.
Parent delivery completed234.399s; work processes/cleanup0, one intended Qwen
residency remains.105 canonical events/22 artifacts verify; missing operations0.
Additional cost0.03647080 USD; campaign total0.05417250, remaining authorized
3.94582750. OpenRouter account balance4.897986768. Frozen124 is still installed.
Fresh Qwen24 ran at16K and reached qualification (not yet independently audited)
after v7 compaction, then stopped at its8-turn limit. Parent reporting is active.
Do not replay either terminal author; inspect exact saved outcome before deciding
whether the remaining blocker is code quality or an insufficient finishing turn.

<!-- harness124-native-accepted -->
Installed124 native recovery accepted; screenshot native124-recovered-chat.png
inspected, no page errors, empty composer and all4resources0 before new model load.
88 frozen Linux checks pass38.33s. Full680files13,954,055bytes verified; install28.01s.
124 manifest5eb4f9c33f884c5bfcde554a27102831d1755a88569cbc9045b66ee6da90a300.
Guardian112 unchanged. Native guardian20232/runtime12664, default saved routes,
started06:07:21.253Z. Ready153.64s from observer, observer total164.953s;
no whole-app startup speedup claimed. OpenRouter mini32K revision4 is ACTIVE,
verified via the first-party settings read. Qwen12416K load requested once.
Hosted25 will run while the sole model loads, then fresh Qwen24 will exercise
v7 compaction. Neither old workflow nor prepared candidate22 is replayed.
Live v7 coding/review acceptance remains pending. Prior failures and remaining
startup/provider-diagnostics/workflow-paging/portable/creative concerns remain open.

<!-- harness124-qualified -->
Frozen124 qualified:88 focused Linux checks pass38.33s, exit0/no threads,
covering context formats1-7, latest tool-pair preservation, exact archive read,
empty continuation, host-system prefix, schema lifetime, input rejection and
real process-exit recovery. UI unchanged from accepted121. Qwen123 exact owned
instance released through AR,requests0; all model workflows terminal. Install124
pending normal idle shutdown. On that restart saved OpenRouter mini32K revision4
will activate; fresh hosted25 and Qwen24 helpers are prepared, neither issued.
No new local variant until this shared compaction weakness is checked live.

<!-- harness124-local22-compaction-boundary -->
Qwen22 progressed through real API/tool use after123 fixed system placement.
It prepared candidate-plan-df5d2af637b0b0d083729d7efc54ec6e with reasonable actual
is_even implementation and edge-case unittest. No qualification/review/promotion.
The model then returned empty stop/1token twice; the new ONE continuation ran
and stopped as designed. Both empty replies followed v6 context compaction:
turn4 prompt7491tokens ->turn5 5434/turn6 5480, not output/context exhaustion.
The saved compact transcript replaced every finished group with assistant-only
summaries and ended in assistant, losing the tool-result generation boundary.
GPTOSS19 failed at the same transition. This is a concrete prompt-format weakness
and strong causal lead; do not classify these as proven model inability.
Direct124 v7 projection keeps the latest exact assistant call and its paired tool
receipt/archived-result reference. Earlier groups remain compact; full text and
arguments stay content-addressed. Required latest-call schemas remain budgeted.
No fake tool call, role promotion, source rewrite, budget increase or old-run replay.
Versions1-6 retain their exact formats.9 focused Windows checks pass4.94s.
Extended checks retained one outdated header-placement assertion and then an
old invalid-input fixture expecting terminal ValueError; current input rejection
is a durable failed receipt with model feedback. Assertions now verify unchanged
user/base archival content, exact host prefix, rejected read/no handler access and
stable completed replay.58 passed before that fixture; corrected remaining22
passed24.98s, including two actual process exit/reopen cases. Frozen124 pending.
Local22 audit78events/28artifacts verifies; parent delivered199.648s and correctly
reported retained prepared candidate with no qualification. Only own model remains
resident; no active work. Native app123 guardian20556/runtime11708 is idle.
Hosted mini32K is SAVED revision4 but not active until restart. Campaign spend
0.01770170 USD; authorized remaining3.98229830. Next: install qualified124 normally,
activate saved32K on that same restart, hosted25 while Qwen loads, then freshlocal24.
Do not replay20/21/22/23 or blindly try another local variant against this format.

<!-- harness123-hosted23-context -->
Hosted23 GPT4.1-mini transport ran, but its saved8K route FAILED coding acceptance.
First proposal invented an assessment hash; actionable rejection was returned.
The model then repeated successful assessment/discovery calls, context rollover
ran, and exact required instructions/tool receipts exceeded the8K capacity.
No candidate, qualification or review occurred. Parent delivered at131.865s;
work resources cleared while the sole loaded Qwen remained deliberately resident.
109 canonical events/44 artifacts verify; no missing operations. Additional
OpenRouter spend0.01086040,total this campaign0.01770170,remaining authorized
3.98229830. Account balance4.934457568. This is not an overall hosted success.
Do not keep testing this coding task at8K. Through native Connections controls,
mini context was saved8192->32768 at revision4; current running route remains8K
until ordinary restart. No other route/model/credential field changed.
Qwen22 is now running16K on installed123 with the corrected system prompt order,
one possible reviewer repair and a fixed deadline. Owned model
ar-lms-ce8cba4d2f994935b670c1e776cd772e is ready with no readback differences;
SDK mainGpu itself is not reported. New load was faster with warm model files.
No terminal21/23 replay and no blind tool retry. Grok review is configured but
has not run in these fresh API trials because no author completed yet.

<!-- harness123-native-accepted -->
Installed123 native acceptance passed: saved hosted21 report recovered, empty
composer, all4resources0/no page errors; native123-recovered-chat.png inspected.
Install27.548s/full680files13,953,144bytes verified; guardian112 unchanged.
123 manifestf54de2e05d9a63f3e4beefd69384383ad1ebccec35d8b478b061b3e37cf8bf66.
56 Linux system-prefix/recovery/budget checks and38 Linux proposal checks pass;
UI unchanged from accepted121. Native observer96.245s (attached after launch,
not a comparable full cold-start measurement). Current guardian20556/runtime11708,
default saved routes, started2026-09-10T05:36:04.231Z. No hot patching or replay.
Qwen3.8 27B reload123 requested once; hosted23 GPT4.1-mini/8K/2048output will run
while that sole model loads, with exact residency accounted separately from work.
Grok4.6/xhigh remains independent reviewer, Codex coordinator; fixed600s deadline
and max1repair/2candidates. Fresh Qwen22 follows once hosted work settles.
Confirmed live H08 partial-result handoff improvement: hosted21 Codex parent
explicitly reported six failed proposals and one successful assessment from the
new operation metadata. No final output/candidate/test/review was falsely accepted.
Remaining authorized OpenRouter task budget3.99315870; current balance4.945317968.
Still open: live corrected Qwen coding, stronger hosted coding/review, startup,
bounded safe provider errors, owner workflow paging and broader portable/UI/ports.

<!-- harness123-hosted21-diagnostics -->
Hosted21 API transport worked but complete coding FAILED. OpenRouter Flash Lite
made8 model turns,1 successful assessment and6 rejected proposals, then reached
the existing turn limit. Exact source strings contained literal backslash-n
instead of real line breaks; first code also omitted explicit bool rejection.
No candidate/test/review/promotion occurred. Parent returned at99.931s; all4
resources0.91 canonical events/23 artifacts verify. Billing balance changed by
0.00684130 USD (before4.952159268,after4.945317968); under authorized4 total.
New harness feedback defect: AST validation hid the actionable SyntaxError under
generic invalid/excessively deep AST. Direct123 reports bounded parser reason,
path,line,column and source/JSON encoding guidance. It never rewrites/unescapes
model code or echoes source lines.14 focused Windows tests pass2.57s, including
literal-backslash preservation and rejection-before-source-write. Frozen Linux
123 pending; includes already-qualified122 system-prefix fix unchanged.
Installed remains121. Next: one idle normal123 installation, native recovery,
fresh Qwen22, then stronger hosted model if needed. Failed20/21 are never replayed.
Local/template compatibility, hosted coding acceptance and Grok review remain
unaccepted in these fresh trials. Prior accepted CLI author/Grok review evidence
is retained. Cold startup, provider400 diagnostics and workflow-page usability
remain open; no general10/10 or four-distro completion claim.

<!-- harness122-qualified-hosted21-paging -->
Source122 system-prefix correction qualified:56 frozen Linux checks pass14.80s,
exit0/no surviving threads, in addition to6 focused Windows checks3.73s.
No UI changes;121 UI source-identical evidence retained. Install pending idle.
Hosted21 is prepared with OpenRouter Flash Lite32K author, Grok4.6/xhigh reviewer
and Codex coordinator, max1repair/2candidate permission, fixed600s workflow limit.
First UI observer stopped before Run because it assumed the workflow was on
page1. Actual UI showed0workflows and More pages available. Corrected observer
uses the visible Next page control with an eight-page cap; never recreates work.
New H10 usability concern: owner-filtered bounded pages can be empty while a
newly created workflow exists later. Easy discovery of an agent's own fresh work
still needs improvement; current next-page controls work and are being used.
Qwen20 HTTP400 did not test coding aptitude. Fresh22 will test the corrected
system layout after normal122 installation. Owned Qwen instance was unloaded
through AR and confirmed released, requests0; no user-owned model was touched.

<!-- harness122-qwen-system-order -->
New H08 harness defect reproduced by Qwen3.8 27B/local20: provider HTTP400 at
turn1, before any tool call/candidate. LM Studio's exact server log says Jinja
Exception: System message must be at the beginning. AR's transient budget cue
was inserted after the base user task. This is a harness/template compatibility
defect, not evidence against Qwen coding quality.45 canonical events/12 immutable
artifacts verify; Codex parent delivered at77.317s, resources cleared except the
one deliberately resident model; no Grok review or effect ran. No retry of old20.
Direct122 merges host guidance with the leading system prompt for NEW runs,
saved in the durable policy before execution. It leaves user/tool roles/order
unchanged and reconstructs old policies exactly.6 focused Windows tests pass3.73s,
including strict single-system template, empty recovery, effects once and old
request order. Frozen Linux qualification pending; installed121 remains current.
Additional diagnostic limitation: provider HTTP error body is discarded, so AR
reported only400; the exact template cause required reading LM Studio logs.
Do not expose raw arbitrary provider bodies as a shortcut. Track bounded safe
provider diagnostics separately. Qwen load took several minutes, progressed to
ready16K with no error; actual3090 residency ~19GiB and ample free system RAM.
QA setup first tried a status receipt still marked loading and stopped before
creating any work; corrected final ready receipt used for one local20 run.
Next: unload the exact owned Qwen, run hosted21 while122 qualifies, then normal
idle install122 and fresh Qwen trial. Hosted coding remains unaccepted/$0 spent
in this turn; before balance4.952159268, authorized task spending limit remains4.

<!-- harness121-native-accepted -->
Installed121 accepted in the actual native UI: failed local19 now shows four
saved action receipts including candidate-plan-95b46bb8c8d7807eae3dcf22dcb7aa7f.
Screenshot native121-recovered-chat.png inspected. Original failed run unchanged;
candidate remains unqualified/unreviewed/unpromoted. All4 resources0, no page
errors. Install26.654s, full680files/13,951,151bytes verified; guardian112 unchanged.
121 manifest0f69430a8ec8adbd22f71779754444d0234ed68a8b5387ccc7716a8ab88688b7.
67 frozen Linux and92 UI tests passed. Native startup Ready137.085s measured from
observer attachment (not total cold start); original UI helper failed because it
did not open the collapsed Rounds and reviews. Corrected read-only v2 passed9.37s;
first failed receipt remains saved. No model replay and no product repair needed.
Native guardian14344/runtime19128, default saved routes, started05:07:58.190Z.
Saved routes verify Codex default worker, Grok4.6/xhigh reviewer, hosted OpenRouter
mini8K and Flash Lite32K. New Qwen3.8 27B16K native load is being attempted once.
Flash Next Mtp is a draft-head component per publisher documentation and is not
a standalone worker candidate. If needed use Qwen3.6 27B for the second trial.
Reference:https://huggingface.co/unsloth/Qwen3.8-Flash-Next-GGUF/blob/main/MTP/README.md
Still open: local/hosted actual coding acceptance, cold startup, portable whole
graph export limit and broader UI/creative ports. Do not claim overall10/10.

<!-- harness121-qualified -->
Source121 qualified, not yet installed:67 focused frozen Linux checks pass24.60s,
exit0/no surviving threads;92 UI checks pass626.3325ms. New runs save a policy
allowing ONE empty-response continuation within original turn/time/tool limits.
Previous effects remain saved; reconstruction cannot repeat completed tools;
historical policies without this allowance retain their previous behavior.
Authorized operation reads now expose bounded verified metadata for partial
worker actions, including actual self-build candidate IDs. Raw worker bodies and
private history remain protected. Native Process shows expandable Saved actions.
Local19 remains terminal/unqualified; no retry or promotion of that candidate.
Next: normal idle install121, native partial-work inspection, up to two suitable
Qwen16K trials with Codex coordinator/Grok high reasoning review and one repair
round, then a hosted OpenRouter trial within the authorized total $4 budget.
LM Studio inventory includes Qwen3.8 27B and Flash Next labeled Mtp; standalone
eligibility of the latter is not established. No new local trial/OpenRouter spend.
Remaining cold startup and portable large-graph export concerns remain open.
No overall10/10 or four-distro completion claim.

<!-- harness120-native-accepted -->
Installed120 native recovery check PASSED; saved local19 conversation recovered,
empty composer, no page errors, all4 resource counts0. Screenshot
native120-recovered-chat.png inspected. Native app remains running and idle;
guardian10280/runtime10376, default saved routes, started2026-09-10T04:29:09.582Z.
No AR-owned local model remains loaded. No active model trial or QA observer.
Install27.945s, full source/package verification679files/13,942,120bytes,
425 optional bytecode entries; guardian112 unchanged.120 manifest:
ed695979890415d5e7c8eea6ec69df4c53d21c0149bea9eae954bd9d9491dab6.

55 focused tests pass3.91s; exact1822-event projection comparison passes with
event application3.937s ->0.823s (4.78x). Native Ready159.402s from observer
attachment, total164.720s/165.233s wrapper. Previous118 Ready157.364s: NO claim
of whole-app startup speedup. Current serve53.989s vs55.430s; master27.469s vs
30.143s. The remaining cold-start delay is not isolated. Do not repeat broad UI,
archive/concurrency or unchanged model trials to investigate it.

Remaining focused priorities, in order:
1. Preserve/disclose exact partial tool results to an authorized operation owner
   when a worker fails before publishing output. Local19 prepared candidate
   candidate-plan-95b46bb8c8d7807eae3dcf22dcb7aa7f but the parent summary omitted
   this partial effect. Existing history requires explicit capsule read grants;
   do not broaden access to a child's unrelated private history as a shortcut.
2. Define/test bounded continuation after an empty completed provider response,
   preserving prior receipts, candidate limits and deadlines. No blind effect
   replay or retry of historical19. Local coding still lacks a successful run:
   GPT-OSS20B made a placeholder/self-import implementation, then empty stop;
   no qualification/review/promotion. Gemma18 separately failed paths.
3. Isolate remaining cold startup costs; investigate the2MiB whole-graph export
   limit hit by the read-only comparison helper as a separate portable concern.

Prior accepted CLI coding/review, deadline/parent return, nested recovery,
archive search, provider controls, bounded read concurrency and guardian checks
remain scoped accepted. Broader portable release/UI and four creative ports are
still incomplete. No overall10/10 or universal unattended-coding claim.

<!-- harness120-mailbox-qualified -->
Source120 mailbox construction optimization qualified:55 focused contract,
mailbox lifecycle and durable graph tests pass3.91s, no surviving threads.
Exact1822-event canonical replay matches installed118 byte-for-byte projection
hash a7498df883b1a1abe55ea01618afc274df708cfaff3a2e0fdb4538a17f4b319b.
Application of these same events fell3.937s ->0.823s (4.78x). This is a warm
replay comparison, not yet native cold-start improvement. No canonical writes.
New messages and event hashes still validate fully; queue relationships and size
limits remain enforced; public validation rechecks all message bytes independently.

Retained QA corrections:119's new fixture used invalid service_id=ar; corrected
to agent_rocko,3 Windows checks and55 final Linux checks pass. First comparison
attempt hit the existing2MiB graph snapshot serialization limit before producing
a comparison; final QA hashes the bounded full projection without altering any
product limit. Record this large-graph export limitation for H09/portable follow-up:
the current event-backed graph can reconstruct, but its full to_json/sha256 form
exceeds that snapshot limit. No ordinary runtime mutation failure was observed.

Local19 remains failed/unqualified with its exact isolated candidate retained;
partial-candidate parent reporting and bounded empty-response continuation remain
open. No additional model runs. Next: install120 normally and inspect native
startup/conversation recovery. Broader CLI/coding and UI acceptance is reused.

<!-- harness119-local19-and-mailbox-profile -->
Local coding19 is NOT accepted. Downloaded GPT-OSS20B loaded via native controls
at16K, produced five API turns, and then stopped with an empty stop response
(1 completion token,3480 prompt tokens; not context/output exhaustion). No Grok
review ran because its author dependency failed. Parent delivery completed.
Observed134.288s; full observer160.034s. Exact owned model released, requests0.
Canonical audit verified69events/24artifacts with no missing operations.

Correction to the initial stage-only observation: a candidate WAS prepared:
candidate-plan-95b46bb8c8d7807eae3dcf22dcb7aa7f. It remains isolated, unqualified,
unreviewed and unpromoted. Proposed implementation imports itself and contains a
placeholder instead of is_even; no qualification ran. No shared-source changes.
New H08 findings: model empty completion after a prepared candidate; author-side
partial effects are missing from the parent workflow result summary when the
worker fails before publishing its final output. Completion means terminal, not
successful. Do not retry old19 or re-prepare the candidate. This reporting and
safe continuation gap remains open; model coding suitability remains unaccepted.

Startup118 logs: serve55.430s, master initialization30.143s. One warm idle graph
profile4.234s: mailbox events3.806s, graph validation0.126s, reads0.351s,1822events.
Repeated validation/encoding of unchanged immutable mailbox messages dominates
that warm reconstruction. Source119 now in qualification: constructors reuse
already validated, detached/frozen messages while enforcing every queue relation
and size bound. Public validators and raw event/message validation remain full.
No persistent graph cache, skipped canonical hash checks or guessed cold speedup.
Installed version remains118 until exact qualification and measured replay pass.

<!-- harness118-native-accepted -->
Installed118 is NATIVE-UI ACCEPTED for the changed archive path, provider controls
and bounded read pressure. First targeted refresh found the real local18 rejected
review; content was opened and its screenshot inspected. Previously cursor8 hid it.
20 focused118 checks passed; archive/content/path-feedback117 retained52 distinct
backend +5 UI cases.118 manifest:
02cc6289eb4c2134d9a91c1ab4a1266058a6ec4ff9f3d3b9ac10db5ccac2b23b.
Install26.159s; complete installed source/package verified679 files/13,941,128bytes.

Native118 acceptance175.433s/175.971s whole observer; Ready157.364s from attachment
(not a full cold-start measurement).12 reads at concurrency4 all passed in4.680s,
individual0.300-1.657s;93 UI timer samples, maximum delay13.7ms. All4 resources0,
no page errors or horizontal overflow1441x901. No model or config-write calls.
Screenshots native118-saved-content.png and native118-harness-controls.png viewed.
H06 saved model task timeout300s (allowed1-3600), LM Studio saved server URL and
Windows SDK bridge path are exposed/enabled. Old launch-only checklist is closed
for these controls. Broader UI usability is not implied by these selected controls.

Current open gate facts: H08 local coding is not accepted (Gemma18 wrong paths,
no candidate); exact path-feedback repair is installed/tested. H09 cold startup
is still too slow although this bounded UI read-pressure pass is accepted. H04
content search is available; indexing coverage remains explicitly partial, and
unverifiable old receipts remain deferred without hiding later valid records.
Prior CLI coding/review, parent delivery, nested recovery and native guardian
qualification remain scoped accepted evidence. Broader portable release and all4
creative donor completions remain separate incomplete work. No overall10/10 claim.

Native118 guardian7848/runtime17628, default saved routing, started03:59:24.820Z.
The app is running and idle in Models/Connections. No local model remains loaded
by AR. Do not rerun accepted candidate15, deadline17 or historical failed18.

<!-- harness118-index-stall-fixed-qualified -->
Native117 content-search acceptance FAILED, not passed: Ready155.203s from observer,
four explicit targeted refreshes returned no records; pressure/controls had not yet
run. native117-index-diagnostic.json proves the exact existing H04 defect: the stream
cursor stopped at8 of70 on a schema-input rejection at9. That failure has no saved
invocation/preparation binding, and the metadata reader cannot safely reconstruct it.
The old refresh held the whole stream there, hiding later valid results and output.

Direct118 keeps unverifiable records in a durable metadata-only deferred table and
continues later verified records. At most4 deferred records rotate per explicit
refresh using the SAME remaining I/O budget, after new records, with canonical hash
checks before publication. No invented receipt, index-body persistence, automatic
model call, execution replay or global scan. Temporarily missing proof is retried
after restart; existing grants and incomplete-coverage reporting remain.20 focused
Linux tests pass9.72s, no threads. Native UI files are unchanged from qualified117.
Next: normal idle install118 and the same native archive/controls/pressure acceptance.
No new coding trial. H08 remains model-blocked; H09 startup remains slow. No10/10 claim.

<!-- harness117-installed-native-check -->
Combined source117 installed and verified in27.636s; manifest
56846183263c38ea31427548a1bc85c149bc33262603d93f75128bf2e318fd96.
Guardian112 remains unchanged.52 distinct backend cases and5 UI cases pass across
the frozen archive/path-feedback delta. Retained115/116 failures were a too-large
tool fixture, an outdated coverage-schema exclusion, and an old negative test that
treated the newly supported query as invalid. All are corrected; actual failed
receipts remain. qualification117-combined.json lists the distinct passing cases.

Normal native113 shutdown HTTP200, owned guardian16284 exited, exact distroStopped.
Native117 default-profile guardian10520/runtime9964 launched2026-09-10T03:45:54Z;
native-only acceptance6862 is observing search/controls/12 reads at concurrency4.
No model replay, new candidate or configuration write is scheduled in this check.
Local18 final native Chat inspected: accurate blocked answer, empty draft, all4
resource counts0 after exact owned model unload. H08 coding remains unaccepted.

H09 measured113 startup: serve composition55.531s; orchestrator composition35.932s,
including29.971s at master initialization, and model harness10.892s. One later warm,
idle graph reconstruction took3.912s (1818 events,157 capsules;0.307s reads/3.589s
event application). This does not identify the cause of the startup variability;
no speculative cache, reduced verification or graph rewrite was added. Native117
startup/UI acceptance remains pending. Broader harness/creative completion is not
claimed. Current priority is to finish this combined installed acceptance.

<!-- harness115-local18-and-content-search -->
Local16K trial18 finished BLOCKED, parent delivery delivered:380.488s observed,
394.508s observer.99 canonical events/28 artifacts verify. LM Studio loaded Gemma4E4B
through native SDK controls, confirmed16K/flash/full-GPU/strict-VRAM settings; actual
VRAM rose on the reserved RTX3090. SDK mainGpu remains unreported. Owned instance
ar-lms-c17ca76c66d24b74b578d5cd03477d20 was explicitly unloaded and is released.
No candidate, shared-source edit, install, OpenRouter call or fallback occurred.

H08 exact cause: the local author submitted test_acceptance_even_local18.py at the
repository root three times, despite the required direct self_build_tests directory.
Its Python syntax and test methods were valid, so the model and Grok misread the
generic host message as rejection of valid unittest structure. Its proposed import
also addressed the package instead of the newly added module. Grok correctly rejected
the absent candidate; the main reported the blocker. Context admission/HTTP worked;
this is NOT local coding acceptance. Do not replay18 or blame LM Studio for the paths.
Source115 keeps the gate and adds bounded offending-path details/root-relative guidance.

H04 source114 adds explicit literal case-insensitive content search over verified
tool inputs/results/failures and published outputs through existing API/UI history.
No persisted body index, background sweep, model call or canonical mutation. Pages
share existing read budgets, keep ownership verification, advance through nonmatches
and bind the exact query. Index coverage remains partial and UI says so. Five UI
checks passed.114 failed its first new fixture because that fixture's tool result cap
is smaller than20KB;115 moves the long-body case to a real published output fixture.
Product search qualification is pending, not declared passed from that fixture failure.

Ledger reconciliation: H06 model timeout and LM Studio saved connection controls are
already present in source/native113 (harness_settings.py and endpoint-settings.js).
The old batch75 ledger entry calling them launch-only is stale. Verify current native
controls once; do not reimplement them. H09 measured startup/pressure and remaining
portable/UI acceptance still need final evidence. Every creative port remains a
separate incomplete workstream. No overall10/10 claim.

<!-- harness113-live-parent-return-passed -->
The repaired deadline result-return boundary PASSED in the native app. New17 used
the existing read-only CLI team and explicitly enrolled completion delivery. Its30s
workflow blocked at workflow_deadline; main Codex still completed a fresh owned
parent reply. Terminal observation71.972s (whole observer84.235s), all4 resources0,
no page errors. Main accurately reported the saved worker marker, unfinished review
and time limit; no retries or new work.42 canonical events/9 artifacts verify.
Native Chat screenshot native17-parent-reply.png viewed: team notice is collapsed,
plain-language final answer is visible, composer empty, no overflow at1441x901.

This closes the confirmed completed-workflow deadline defect and accepts the compact
Process/header change for the checked native layout. Native15's isolated candidate
authorship, actual tests and Grok independent review stay accepted as scoped evidence;
its historical failed parent delivery stays failed. No candidate or paid code review
was repeated for17. Installed113/guardian112 are healthy and idle. Remaining priority
is the previously unaccepted local16K API coding path, then retained recovery/pressure,
archive and broader UI/portable gaps. The4 creative ports remain a separate incomplete
workstream; this is not an overall10/10 claim.

<!-- harness113-native-deadline17 -->
Installed113 verified26.585s, manifest69965b5c496224a380d4e21811382b69e912023141bad90954ea11254369c37d.
Guardian112 remains healthy; native113 guardian16284/runtime11640, default saved
routing. Native UI acceptance passed: Ready77.667s from observer attachment,
93.470s complete observer (not the entire startup time). Process screenshot viewed;
workflow content now begins at334.866px in1441x901, no horizontal overflow/page errors,
all4 resources0. Repeated decorative headings/spacing are reduced; technical metadata
and controls remain. Broader UI work is still open.

QA16 did not test delivery: manual API preparation omitted notify_owner (opt-in),
so its30s workflow correctly blocked at its deadline with no parent enrollment.
The terminal workflow is untouched. Owned observer20060 was stopped after verifying
no model resources remained; wrapper exit4294967295 retained. This was a QA setup
error, not a failed parent-delivery result. Corrected17 reuses the idle read-only team,
explicitly sets notify_owner=true and verifies waiting_workflow before UI Run.

Native17 run-f887ecbb-92e8-4668-8fae-62bd43b972d0 is active under workflow
native-deadline-return-20260910-17, owner completion-control-20260910-v16.
At38.888s its30s workflow is blocked/workflow_deadline and parent delivery is running,
which is the repaired boundary. Observer97469; do not replay/shutdown/audit live H1.
No old15 candidate, tests or code review repeated. LM Studio responds to a read-only
/v1/models inventory request; no model was loaded or inferred locally in this pass.

<!-- harness113-qualified-parent-deadline -->
Native15: AR independently created its team/workflow, authored exactly one isolated
candidate, executed all three qualification checks and obtained an actual recorded
Grok4.6/xhigh independent approval. Candidate-plan-96b2f471d9dd64ddb8d9940510c06162
is qualified and unpromoted. Actual receipts confirm product/static/contained checks
passed; saved behavior logs report6 host +55 candidate tests. Reviewer read both
actual candidate files and verified qualification logs. No tester wrote the candidate,
steered the roles after dispatch or approved individual effects outside the initial
bounded build grant.165 canonical events and58 referenced artifacts verify.

Full trial15 FAILED: accepted workflow, then failed parent delivery/workflow_deadline.
730.240s observed,738.866s observer process exit1, all4 resource counts0. Canonical
model.execution.failed and mediated failure both record workflow_timeout. The main
had already read the accepted workflow/candidate; its third follow-up model exchange
was stopped by the completed child's600s deadline. Old request IDs are terminal.

H05/H07 deadline-scope fix113: workers still obey their original workflow deadline.
Returning a terminal result uses the original overall task expiry plus every parent
workflow's deadline, without resetting/increasing either. Nonterminal workflows cannot
use this delivery deadline. This also lets a completed nested child report within its
parent's remaining allowance. Cancellation, root limits, turn reservations and no-replay
rules remain enforced.11 frozen Linux checks pass40.689s/no threads, including real
expired-root/no-model, late completed-child return, actual nested restart, ancestor
expiry and shared-turn limits. Preflight failures retain bounded typed codes, not prose.

UI113 explains blocked time limits and compacts repeated Chat/Process framing while
retaining controls and status metadata.32 focused UI checks and app.js syntax pass;
native visual acceptance is pending. Guardian112 remains installed and healthy;
installed Python source111 stays current until normal idle shutdown/install113.
Next live acceptance is limited to the repaired result-delivery boundary. Do not rerun
the already qualified15 candidate or paid independent code review. Small-context API,
remaining recovery/pressure, archive and broader UI/portable gates remain open.

<!-- guardian112-native-and-coding15 -->
Guardian112 native health and transaction completion passed. The real app reopened
on default saved routing, guardian17848/runtime10428. Startup observer Ready164.988s;
172.730s overall. Native screenshot was viewed, no page errors and all4 resources0.
Old14 delivery scanner recovered to terminal blocked/ModelProviderError; it did NOT
deliver a parent answer. Its exact notification audit has zero model events/artifacts,
consistent with rejection before execution. Historical old14 remains failed; no replay.

H05/H10 diagnostic gap: notification failure before a model start saves only the
exception class. Nested notification cancellation includes the original workflow
deadline; that deadline had expired before this restart. Exact historical code was
not retained, so do not rewrite the old reason or call it a proven provider outage.
Direct source113 preserves bounded typed error codes/deadline reasons before a
recorded model start. UI will explain a blocked time limit. Qualification pending.

Native15 issued once: chat-dd3b0d4c-e5f6-467e-a2be-ccb208bb9580; native-coding-20260910-15,
owner coding-control-20260910-v15. Codex main created its own author, Grok4.6/xhigh
reviewer and workflow. Author is running. No model steering, source promotion,
installation or live external SQLite audit. Observer28223. Process tab opened with
actual visible controls; native15-process-active.png viewed. Its repeated headings,
large selector/header framing and technical chips still crowd useful task status.
That existing H10 UI issue remains open. No broader10/10 claim.

<!-- guardian112-installed -->
Guardian112 is installed; source111 remains unchanged. Final compiled qualification
passed in33.910s:11 Rust tests, Clippy, release build, actual replacement/rollback,
handoff, tamper rejection and bounded restart/safe-mode fixtures. Live exact marker
probe succeeded. Blank/malformed marker output also blocks replacement.
Guardian SHA256:4c29f8917e617eada5c7e4ba793ac9ec8fa8a3072df28a0f269387c229321758.
Existing native transaction native-guardian112-20260910 verified/activated all6
envelope files; retained old executable and all existing guardian history. No WSL
replacement occurred. The old manifest declared a different guardian hash than the
actual installed executable; this pre-existing metadata mismatch is corrected.
QA issue retained: PowerShell returned before the GUI executable finished applying,
then read a stale LASTEXITCODE. The durable native journal proves activation; exact
manifest verified afterward, no transaction replay. Helper now explicitly waits.
Native health, old14 parent recovery and new15 coding acceptance remain pending.

<!-- harness112-guardian-identity-failure -->
September 10 emergency H15: native111 never reached the UI. The guardian treated
a nonzero WSL build-marker probe as a missing marker and started distro replacement
despite the installed marker matching build-3658c0f45c104ac3754ceb3ba78fbc1dcf8197230ec99d54f7a1de685904d003.
The owned guardian10152 was stopped before unregister/import. Its exact owned tar
and shell processes14/12 were then terminated. No replacement or state restore
occurred; the zero-byte state-1789004171305071300.tar is retained, not a valid backup.
The existing distro, installed111 source and persistent work remain present.

Direct guardian112 fix distinguishes a failed inspection from successful explicit
marker absence. Failed probes and malformed markers block replacement. Eleven Rust
unit tests pass; release qualification and installation are pending. Native111's
first startup observer failed; no native acceptance or native15 dispatch occurred.
This is an open urgent launcher defect, not ordinary startup latency. Other harness
gates remain open. Do not restart the old launcher or replay old workflow14.

<!-- harness111-installed-recovery-check -->
Installed111 combines the qualified read-scan contention recovery and distinct host
storage failure records. Seven contention/completion checks and21 failure/replay
checks pass, with no leftover threads. Installation26.672s; exact installed package
and source verification passed. Manifest:
7e0ed4ae8289d3d3d4d99d42051aa1d78ceeada5348c272359dd36f0a14c5102.
Native109 shut down normally (HTTP200), guardian17704 exited, and the exact
linbox-Agent_Rocko distro stopped. Native111 guardian10152 launched at
2026-09-10T01:36:00.7004229Z, default profile and existing routing unchanged.
Read-only native observer63120 is checking automatic recovery of old14's pending
completion. No execution replay, new candidate, route fallback or paid coding trial
has been issued. Native14 remains a failed/blocked trial, not an accepted result.
Other scorecard gates remain open; 10/10 is not claimed.

<!-- harness111-storage-diagnostics-source -->
Source110 contention recovery passed7 checks in17.60s, including real SQLite locks,
native error-code classification, nonretryable corruption, and existing completion/
restart/effect-preservation checks. No model calls, no leftover threads. Not installed
yet: source111 adds the related diagnostic correction in the same installation.

Model-turn records now distinguish host SQLite failures from upstream provider
failures, with closed facts for SQLite code and the phase (provider activity, result
validation, artifact storage, or result journal). Saved storage failures reconstruct
as terminal harness errors; they never repeat a provider exchange or tool effect.
Malformed facts remain indeterminate. Existing provider and historical failure
records keep their original interpretation. Focused classification/recovery checks
are running. Native109 remains idle; old14 blocked and parent delivery pending.

<!-- harness110-native14-contention-and-delivery -->
New H14 storage/concurrency findings: native14 did not pass. AR created its own
author/reviewer and workflow, but the author stopped before preparing a candidate.
The canonical failure is sqlite3.OperationalError: database is locked, recorded
under the generic provider_failed code. No Grok review ran. The failed workload
and clear resources were saved, but automatic parent delivery stayed waiting_workflow;
the observer ended at its900s limit (915.042s including setup/overhead).

My live audit contributed a serious QA interference risk: it kept a read transaction
open while opening/verifying artifact files. H1 uses DELETE journal mode, where a
reader can block writers. Its timing overlaps the author failure at01:07:12Z and
the delivery scanner failure at01:07:15Z. The logs confirm OperationalError in the
ar-workflow-delivery thread; source confirms that its outer exception handler exits
the loop. This trial is not evidence of a model coding defect. It is retained as
a blocked/undelivered trial, not replayed or counted as acceptance.

The auditor now commits/closes its database snapshot before reading artifact files.
Source110 adds narrowly scoped recovery to the workflow and parent-delivery directory
scans: only native SQLITE_BUSY is retried, on the existing5s scan interval, preserving
the cursor. No model request, tool effect, completed workload or qualification is
replayed. SQLITE_LOCKED/corruption/other errors remain failures. Real SQLite-lock
tests and existing completion/restart checks are next. Native109 remains installed,
guardian17704, all4 resource counts zero. Observer69128 has ended; no model work active.

Still open: distinguish harness-storage failures from upstream provider failures
in model-turn diagnostics, native confirmation of recovered parent delivery, fresh
mixed coding acceptance without intrusive live auditing, and the previously listed
local/context, restart/cancel/shared-budget, archive, performance and UI gates.

<!-- harness109-native-accepted-coding14 -->
Native109 read-only acceptance passed after automatic startup recovery. The first
observer ended143.923s into startup while the UI was temporarily Unavailable;
the app recovered to Ready without a restart. The continued acceptance passed
in21.284s: saved failed13 test output is readable through qualification_log,
hash verified, no qualification rerun, rejected candidate unchanged, all four
resource counts zero, no page errors or horizontal overflow at1441x901.
Screenshots native109-startup-state.png and native109-chat.png were inspected.
Startup latency remains open; the recovered check does not erase the first failure.

Fresh native-coding-20260910-14 was issued once as chat-4527569a-c0c2-456a-b91a-3580f141a66d.
Owner coding-control-20260910-v14 uses Codex; AR must create its own author and
independent Grok4.6 xhigh reviewer. One candidate, one worker at a time, no repair
rounds,600s workflow budget, no shared-source writes or promotion. Native observer
is69128. No replay, no shutdown or installation while model work is active.
The other scorecard gates remain open. Completion will be judged from saved
qualification/review/delivery receipts, not from the model's claim alone.

<!-- harness109-installed-qualified -->
Installed109: the Codex packaged-test correction, negative candidate review after
failed qualification, and bounded verified qualification-log reader are installed.
Qualification: 30 unaffected checks passed in108; all 11 corrected integration
checks passed in109. The real contained gate also passed (6 host and 51 packaged
checks, zero failures; memory/PID accounting and cleanup clean). No model trial
was needed to diagnose or qualify these direct fixes. Installation24.363s and
exact package/source verification passed. Manifest:
eea763ce18e3f29f5bc9ce6feb67471f26eeacd84bde37420eb75aeeb6c54fbb.
Normal native107 shutdown returned HTTP200; guardian20204 exited and the exact
linbox-Agent_Rocko distro stopped. Native109 launched with guardian17704 at
2026-09-10T00:57:17.3400879Z. Native acceptance is reading the old failed13 log
through the new public service, without rerunning qualification or changing that
candidate. Fresh mixed coding14 is prepared but has not been issued. The other
scorecard gates remain open; this is not a 10/10 or complete-port claim.

<!-- harness109-repair-feedback-qualification -->
The latest coding trial (native-coding-20260909-13) is blocked, with its result
delivered to the parent and all resource counts zero. Its immutable failed
candidate remains unchanged. The saved logs identify an obsolete packaged Codex
argument-position assertion; product and static checks passed.

The next direct harness patch addresses three concrete defects:
- Check Codex sandbox, authentication, transport and reasoning settings by their
  values instead of assuming a fixed argument position.
- Allow an independent rejected review after failed qualification, while keeping
  approval, activation, reviewer independence and revision checks intact.
- Give authors and reviewers a bounded qualification_log tool. It accepts a saved
  candidate ID and log digest, verifies ownership and the whole saved hash, and
  streams a small text page or the failure tail without rerunning tests.

Source108 was held back: 30 checks passed and 11 integration checks failed.
The failures were my new tool schema using unsupported pattern/nullable fields
and a test fixture using the wrong permission-scope spelling. Source109 corrects
those issues; only the 11 affected checks are being rerun. The tool remains a
read-only action under the existing self_build.manage capability. No installed
authorization or qualification rule was bypassed. Frozen evidence108 is retained.

Native107 remains installed. Installation109 requires the affected checks and the
actual contained behavioral gate to pass first. A new mixed coding trial follows
only after installation and native acceptance. Passing that trial will establish
bounded coding readiness, not unrestricted unattended coding or complete four-
distro parity. Local/small-context coding, broader restart/cancel/shared-budget
coverage, archive adoption, startup/context cost and Process UI clutter remain
separate scorecard work. No new creative-model downloads or OpenRouter spending.

<!-- harness108-mixed13-evidence-new-gaps -->
Mixednative13 completed621.963s andreturnedBLOCKED toparent, all4resources0.145H1events/45immutableartifactsverified. ARcreatedownauthor/reviewer/workflow fromtaskdescription, authorpreparedonecandidate candidate-plan-1a3cb7eec1b64d0ff67a81cb634a8af2. Product/staticchecks passed; realcontainedbehavior failedsolelyonpackagedCodexReasoningEffortTests exactcommand[:12] assertion(nowtransportconfigs precedesandbox). Savednative-loghashesverified;6hostchecks0fail,58candidatechecks12subtestfailures, allfailuretracebacks sameobsoleteargvordering. This is my missed packagedfixturedependency, not a model codingfailure. Source108fixture nowcheckssemantic sandbox/config/auth/reasoning invariants withoutfixedpositions; notyetqualified/installed. NewH14repairfeedbackgap: tasktoolsreturnqualification logpath/hash/countbutnoboundedlogreadsurface forauthor/reviewer withself_build.manage; authortruthfullyreportedno testdetails. Newnegative-reviewgap: Grokcalledapplication.self_build.review verdictrejected butauthorityrequiredpassingevaluationandfailedpassing_evaluation_required; workflowreviewstillrejectedandreturnedproperly. AlsoH04completionlookup adoptionremainsopen: Codexparenttriedwrongapplication.artifacts.contentstore once thenrecoveredviahistory; doesnotinvalidate installedexactreadhints. No newtrial/replay/automaticrepair beyondcap. Native107remainsinstalledidle.

<!-- harness107-native-codex-pass-and-coding13-started -->
Native107 Codex acceptance PASSED with exactsavedreceipts: requestchat-774805f3-26fa-4732-ad82-95edea063dd9, operationchat-tools-640a1f5ca8224e9b46840386e2eab327. Mainperformedone application.resources.read directly(no delegation), twomodelcalls, correctfourcounts, all4resources0afterward, no pageerrors.87.960s request,236.467s combinedstartup/observer. Immutabletool/modelartifactsverified. New H09 latencymeasurement: firstmodel62.728s/93,459requestbytes/31,728prompttokens; second13.837s/98,260bytes/35,759prompttokens. Simple task succeeds but large existing context is a performanceconcern; no unsupportedclaimthatcontextalonecausedalllatency. Fresh coding13 nowissuedONCE chat-e49d5950-4acf-4bf7-914f-ab86ca0f440d; ownercoding-control-20260909-v13, workflownative-coding-20260909-13. Testercreatedonlyfreshconversationowner; ARmustcreateitsauthor/reviewer, planandrun, qualifycandidate, getindependentGrokxhighreviewandreturnresult. Codexmain/author,1candidate/0repair/maxworkers1/600sworkflow; UIisolatedbuildgrantenabled1. Currentmodelworkactive; do notshutdown/replay/steerassignments. Nativeobserver44976, evidenceprefixnative-coding-20260909-13. NoOpenRouter/localmodels. Scorecardothergatesopen.

<!-- harness107-installed-native-check-running -->
Installed107source/packageverified25.023s,manifest4e32cd6b7cb628ed1d3f051ff9216b371a2f9bfa09aa1bd2ef69bf6052f03455. Native launcheddefaultguardian20204 at2026-09-09T23:55:52.1050034Z. CLI107realHTTPqualificationpassed10.093s withAR_CODEX_OK, exit0, finalturn.completed, zeroerror events/zero stderr. Earlierdiagnostic10620.674s/10529.178s hadWS503retries; 106alsoprovedsuccessfulanswerthrownawaybyoldARparser. CLIrecoveryworked; ARmisclassifiedsuccessasproviderfailure. Parserfixrequiresfreshpost-erroranswer/finalcompletedturn; effectexecutesonce andsavedreplayverified,32checksplus3changedconfigchecks. Noauth/selectedmodel/ARroutingpolicychange, documentedcustomOpenAIproviderconfigurationonlyinsideephemeralCLIprocess. Native105normalshutdownHTTP200, exactguardianexit/exactdistroStopped/all4counts0 verified. Newnative107Codexresources-readacceptancewillissueonce throughactualChatUI; no coding-workflowreplay. Otherharnessgatesremainopen.

<!-- harness107-http-config-qualified -->
Source106 parser32checks passed3.83s; realHTTP106candidatefailedbeforeinference0.022s becauseCLI0.153.2reservesbuiltinproviderIDopenai anddisallowsitsconfigoverride. Source106wasNOTinstalled. Explicitconfig-onlyCLIprobeconfirmsreserved-IDcause. Supportedcustomproviderconfig ar_codex_http usingresponses/OpenAIauth/supports_websockets=false passesCLIconfigvalidationwithnoinference. Source107 usesonlythat documentedconfig; no alternateendpoint/credential copied/changed. Threeaffectedcommandboundarychecks passed0.69s; inheritedparser/effectreplaychecksunchanged. Source107realHTTPprobeisrunning; native105 remainsinstalled/idle. Transportoptionnotclaimedworkinguntilrealresponse.

<!-- harness106-codex-false-failure-confirmed -->
DefinitiveH14bug: diagnostic106installed105 recoveredfrom4WebSocketHTTP503error events, emittedexpectedAR_CODEX_OK andfinalturn.completed(exit0), butARparserreportedprovider_failed20.674s. This provesfalsefailureforthisnewprobe, notretrospectivecertaintyforraw-discarded09/10. Source106 nowparsescompletionafterrecoverableerrorprefix, requiresfreshcompletedagenttextafterlasterror andfinalsuccessfulturn; terminalturn.failed/post-completionerrors/incompleteoutput remainfailures. FixedCLIinvocationusesdocumented model_providers.openai.supports_websockets=false forARsfreshsingleturnprocesses toavoidrepeatedWSreconnect-before-HTTPfallback. Exactno-toolsHTTPbehaviorqualificationpending; no installuntilverified. Focusedparser/recovery/effectreplaytests running. Officialconfigsource: https://learn.chatgpt.com/docs/config-file/config-reference . Noappretryloop/modelroutingorcredentialschange.

<!-- harness105-codex-diagnostic-and-parser-gap -->
Codex component0.153.2 directinstalledadapterdiagnostic105 (tiny no-tools prompt, configured-default,75s cap) returned AR provider_failed after29.178s. Redacted provider events report reconnecting2/5..5/5 with WebSocketHTTP503 upstreamconnect/disconnectbeforeheaders atchatgpt.com/backend-api/codex/responses. Noauth/quota/localLMStudio causeestablished; donotretroactivelyattributeold09/10errors. New H14 parsergapconfirmedinsource: _codex_result rejectsanyerror eventimmediately; CLI can reportrecoveringtransport errors beforefinalturn.completed, but ARneverexamineslatercompletion. Existingtestincorrectlylumpsnonterminalerrorwithterminalturn.failed. Oneenhanced106diagnostic issuedfor exactcompleteprotocol+expectedanswermarker, noreplayof105/codingtasks, resultpending. Needfixrecoverable-prefixhandlingwhilepreservingterminalfailure/incompleteoutput/effectguards. Official CLIeventcontract: https://learn.chatgpt.com/docs/non-interactive-mode#make-output-machine-readable .

<!-- harness105-native-accepted -->
Installed105 manual-workflow build permission and unused-plan cancellation are NATIVE-UI ACCEPTED. Freshplan native-manual-build-20260909-02 saved,1candidate granted/0reserved, then cancelledbeforeRun. Native UI displays Unused plan cancelled. No agent response needed.; terminal deliveryrecord prevents automaticmodeldispatch. All4resourcecounts0, no pageerrors/horizontaloverflow1441x901, screenshotnative105-cancelled.png inspected. Source103/104 authorization29distinctchecks and99UIchecks inherited; fix105 fivefocusedbackendchecks35.36s and3UIchecks pass. Combined startup/acceptance170.245s remains slow(H09), not an isolated startupbenchmark. No unchanged codingbenchmark rerun. Native105guardian3764 remainsrunning withsavedroutingunchanged. H07 manualgrant gateclosedforthis scope; full nested/mixed/restart/cancel coverage and freeformdelegation remainseparateopengates. Native104 failedreceiptretained; unexpectedGrokcompletionended/resourcesclearedbeforeinstallation. Codexhistoricalfailurescannotbe reconstructed fromdiscardedtext; fresh75second installed-adapter diagnostic105 is separatefromARbroker, tinyinnocuousprompt/no tools, redactedprovidererrorsonly, noreplay.

<!-- harness105-cancel-fix-installed -->
Installed105 verified, setup22.905s, manifest4d35797c2af50ccb921e5be51d62bc66c3555092d849f104c0ca50e77113e6b1. Five backend cases passed35.36s(no leftoverthreads), threeaffected UIcasespassed. Unused newmanual plans cancel with canonical completion/terminal delivery receipt, no continuationreservation or modelwork; exact Runintent/priornotification/childorigin are excluded, actualresultdelivery unchanged. UI explains noagentresponseneeded. Failed104 acceptance retained as failure; original unexpected Grokturn finished and all4resourcecounts0 verified. Normalnative104 shutdownHTTP200, exact guardianabsent and exactlinbox-Agent_RockoStopped confirmed. Native105 launchedguardian3764 at2026-09-09T23:29:11.9454453Z, acceptancefreshmanual02 inprogress. No repeated codingbenchmark.

<!-- harness104-live-manual-cancel-new-gap -->
Native104 Build permission UI works: created freshmanual native-manual-build-20260909-01, granted1candidate/0reserved, changed capdisabled, screenshotnooverflow/pageerrors. Cancelling this never-run manualplan generated owner completionchat workflow-completion-100ddb64684a47ad32be9ee7f6a16b59565f9703d0471754e660a3b0ab26fb27 using Grok4.6xhigh (operationchat-tools-dea2bfa2c89a9ae22ae0b7c311eca130). Native acceptance correctlyfailed resource-idle assertion; do not replaysave/grant/cancel. New H07/H10 resource/flow gap: notify_owner automatically spends a modelturn even for a manually discarded plan withzeroexecutionrounds. Need preserve cancellationevidence/notification without automatic inference for this exact unusedmanual case. Earlier planned no-model statement was invalidated by this discovered automatic effect. No worker/builddispatch; ownerchatcurrentlyactive, inspectterminalbefore shutdown.

<!-- harness104-installed-native-acceptance-pending -->
Installed104:29 distinct focused backend checks pass across103/104,99 UI checks pass; fixture correction qualified. Complete package/source verification passes; setup24.478s, manifest6b1b486f9a0d51b3cf3e1c6b99ce74926d6b0ffcdda3550d1a1bf4db69199f14. Native launched default22488 at2026-09-09T23:16:55.9949812Z; manual-permission UI acceptance in progress, no Run/model dispatch. Shutdown102 HTTP200, exact PIDs absent/all4counts0 beforehand; body lost to normal native close. QA stop-row helper mistakenly matched an older build distro by substring; receipt annotated, not exact distro-stop proof. Installer independently verified service port closed. Future checks must parse exact distro name.

<!-- harness104-manual-build-permission-source -->
H07 manual workflow build authorization now implemented in source103/104, not yet
installed. Explicit local-user authorize_workflow_builds action binds a new manual
workflow's immutable config and continuation root, candidate cap1-8 and expiry.
Driver/journal leases serialize permission against Run. Models/system/remote callers
cannot grant; late/changed grants are rejected; exact retries never extend expiry.
V2 authority records remain distinct from V1 chat grants; children share reservations.
New manual origins carry workflow_id; legacy create replays retain their exact root
and cannot silently gain this permission. Old/unnotified manual plans require a new
manual plan with Return results to agent enabled. No source promotion authority.
UI Build permission disclosure: explicit check and Allow builds, bounded candidate
input, counts/expiry feedback, preserved uncertain request identity and cancellation.
Permission reads occur only on request/acknowledgement; no added workflow polling.
Public API examples/request schema/OpenAPI/manifest updated together.
Qualification103:25 focused authorization checks passed; one real H4 candidate fixture
failed with KeyError proposal because it used the old full-proposal typed response.
Source104 fixture follows propose.proposal_ref -> prepare_saved. Only that H4 case and
changed contract gates rerun; qualification pending.99 UI client/panel checks passed.
This fixture failure was a QA compatibility gap, not a new external provider failure.
Native102 guardian10544/runtime20716 remains running; no model calls or workflow replay
in this pass. Browser surface remains AR native WebView at127.0.0.1:9229; no Chrome.
Other scorecard gates (Codex cause, freeform delegation, local/mixed/context coverage,
restart/cancel/shared-budget/archive coverage, startup/UI polish) remain open.

<!-- harness102-native-pager-installed-accepted -->
Actual native app UI RECONNECTED and source102 INSTALLED/ACCEPTED. User requires
native UI, no separate Chrome substitute. Computer Use helper pipe unavailable;
existing native launch profile default exposes WebView2 on127.0.0.1:9229, attached
through Playwright CDP to AR's own page. No separate browser launched. Saved model
routing unchanged. Native10544/runtime20716 launched2026-09-09T22:40:27Z and remains
open on Process with the saved Grok control12 REVIEWED result, resources clear.
H10 pager fix live: Page1/0 workflows -> Page2/0 workflows -> Page3/1 workflow;
exact saved web-grok-20260909-12 found and reviewed status displayed. Empty pages
now expose page progress and more-page feedback. Loading disables paging and View;
failed reads preserve the prior cursor/page and retry the same target. No automatic
empty-page scan or new background polling. Selection persists across directory reads.
Qualification14 panel checks passed287.9953ms, one frozen served-asset boundary check
passed4.04s;15 focused checks total, no unchanged coding/model trial rerun. Installed
source/package verified; install27.428s. Manifest:
582b0ba807d73dae29f25f6bf355c82183cee5e521b52aef8967b5120354f3ec.
Native startup/pager acceptance152.351s, no observed page errors or horizontal
overflow at1441x901 CSS pixels. All4 resource counts0; no model/workflow dispatch.
Screenshots native102-workflow-page-2.png and native102-reviewed.png inspected.
Evidence: artifacts/qa/harness-readiness-20260907/native102-acceptance.json,
ui102-panel-qualification.json, linux-preflight102.xml and install-preflight102.json.
QA finding: native shutdown closes its own host after application-client success
(app.js shutdown handler). Observer lost response body as target closed; pre-shutdown
all4counts0 and subsequent exact native PIDs absent/distro Stopped were verified.
Request was not replayed; full shutdown participant body was not captured this time.
QA helper now preserves response status before body read and handles only confirmed
native disconnection. Revised shutdown helper not rerun (it has a one-shot receipt).
Earlier native observer setup failures (Welcome vs Chat, ambiguous Open Chat selector)
were corrected by exact navigation before inspection; not product model failures.
Remaining H10 visual follow-up: Process repeats workspace/capsule headings and uses
substantial vertical space before workflow content; captured native screenshot is
readable but does not establish complete UI usability. H09 startup remains slow;
152.351s is combined startup and inspection, not an isolated startup benchmark.
H04 model adoption of read hints, exact Codex failures, manual-workflow build grants,
freeform delegation, local/mixed coding and previous scorecard gates remain open.
No10/10/full-distro-port/unrestricted unattended-coding readiness claim.

<!-- harness102-native-reconnected-source-qualified -->
User explicitly requires the actual native app UI and no separate Chrome fallback.
Computer Use imported but both native list calls failed with missing native pipe.
Existing tests/browser/launch_native_ui_profile.ps1 default profile launched AR
12112/runtime15584 at2026-09-09T22:30:55Z; saved routing unchanged. Native WebView
CDP is confirmed loopback127.0.0.1:9229. Actual native Welcome screenshot captured
native101-reconnected-home.png and inspected; state Ready. No Chrome launched.
QA observer failed because it assumed Chat was open on a fresh Welcome launch.
Then an unscoped Open Chat locator matched navigation and welcome buttons; no click
was issued. Corrected setup uses the existing exact Chat navigation selector.
H10 source102: explicit page number/result count, loading status, disabled paging
while a read is pending; commit cursor/page only on success so errors keep prior
page and retry the same target. Empty pages indicate more pages without auto-scanning.
New focused cases cover empty pages, duplicate clicks, failed reads and selection
preservation. All14 panel checks passed287.9953ms; frozen source102 same-origin
served-asset check passed4.04s. No model/workflow dispatch or coding-trial replay.
Installed101 still running; qualified102 pending normal idle replacement. Prior
read-contract acceptance remains valid. Other master scorecard gaps stay open.

<!-- harness101-output-read-installed -->
Installed101 verified and LIVE READ ACCEPTED. The saved accepted Grok control12 was
read through the normal first-party client: workflow -> exact current_round_read ->
partial page next_read.3 orchestrator reads reconstructed author2478 UTF-8 bytes over
2 pages and reviewer941 bytes over1 page; both immutable SHA256 hashes match. No
history detour, wrong-store lookup, model calls, workflow replay or changed authority.
This proves the installed read contract, not that every model will choose its hints.
Qualification10 distinct affected checks pass across99/100/101, Ruff clean. Two QA
fixture errors were corrected with only affected reruns; details retained below.
Normal shutdown98 reported clean participants/all4 resource counts0. Installed101
package and source hashes verified; install27.124s. Native restarted normally
2026-09-09T22:20:30Z guardian21960/runtime22332. Single separate web/startup/output
acceptance125.708s, all4counts0, empty draft, no observed page errors or horizontal
overflow at1441x901. Screenshot web101-chat.png inspected: dark UI Ready; visible
provider-failed card belongs to the old Codex request, not a new test failure.
Native window was not automated; browser skill discovery reports no available browser.
Manifest daffeddbecb6660d152303f72469ab654fffd1d4cceb5ef4b282e1ac1de28d5e.
Evidence: artifacts/qa/harness-readiness-20260907/{web101-acceptance.json,
web101-chat.png,install-preflight101.json,linux-preflight99/100/101.xml}.
H04 output-read guidance is implemented and installed; live model adoption remains
unmeasured. No new local/OpenRouter/Codex/Grok calls or routing changes in this pass.
H09 slow startup remains open;125.708s is combined startup/read acceptance, not an
isolated startup benchmark. H10 empty filtered pages remain a confirmed UI gap:
Next page advances the scan but can leave identical options and only 'No workflows
on this page.' Feedback should expose page progress while keeping scans bounded.
Next priorities remain exact Codex failure diagnosis, manual-workflow build grants,
efficient freeform delegation, local/mixed coding coverage, and scorecard UI gaps.
No10/10, complete four-distro port, or unrestricted unattended-coding readiness claim.

<!-- harness101-output-read-qualified -->
Direct99/100 product changes qualified in101: workflow responses identify the harness
artifact store and provide a singular current_round_read request; partial output pages
provide exact next_read requests, null at EOF. Metadata uses the validated current
operation after completion-race refresh; no extra projections, model calls, permissions,
background work, or unbounded output lists. Existing authorization and byte limits stay.
Qualification:10 distinct affected checks pass across99/100/101, Ruff clean.99 had one
invalid empty-artifact fixture; corrected to empty page at EOF of valid content.100 had
one fixture passing immutable response mappings directly into the JSON request gate;
corrected serialization and nested operation assertion. Only affected cases rerun.
These were QA defects, not reasons to weaken product validation. No test/model replay.
Installed98 remains running pending normal idle replacement with qualified101. The
browser skill connection was probed and reports no available browsers; installed UI
verification will use the separate headed test browser, not native-window automation.
H04 implementation addresses the observed wrong-store detour, but a new model following
these hints is not yet proven. Existing Codex failure, manual-workflow grant support,
local/mixed coding, startup and UI/navigation gaps remain; no10/10 readiness claim.

<!-- harness99-output-continuation-source -->
H04 follow-up to accepted control12: the existing generic tool description already
explained the correct output service, yet completion still queried the product
artifact store. Direct99 makes output pages self-describing: artifact_store=harness
and an exact next_read capability/request for a partial page, null at EOF. The host
supplies actual operation/workload IDs and the next character offset/limit. This is
read metadata only; owner permission, immutable artifact checks,16K preview budget,
and existing request schemas remain unchanged. No automatic read or added authority.
Focused checks cover real service pagination/access denial, Unicode/empty output and
preview byte/count bounds. Qualification pending. Installed98 remains idle; control12
will not be replayed, and no full coding/model regression will run unchanged.

<!-- harness98-grok12-accepted -->
Control12 LIVE ACCEPTED,393.236s from chat dispatch through automatic final response.
Grok4.6 xhigh coordinator used exact supplied create/queue arguments (2 tools,86s),
Grok sub_orchestrator author independently wrote the is_even implementation/tests,
and a separate Grok reviewer inspected both files and recorded approval. No repair.
Candidate candidate-plan-8444e00239f5eeff130273da465ba728 remained isolated; no shared
source modification, promotion, install, local inference, OpenRouter or Codex calls.
The saved-proposal assess/propose/prepare_saved/qualify path is now LIVE PROVEN in
this bounded control. Product contract, Python static, and behavior qualification all
passed; verified saved logs show6 host/60 candidate checks, including9 new is_even
checks, no failures/skips. Independent review review-acceptance-even-grok12 approved.
Workflow web-grok-20260909-12 accepted; completion delivered automatically; all4
resource counts0. Audit152 events/51 immutable artifacts verified; native log hashes
also verified without rerunning tests/models. Process screenshot team-review.png
shows REVIEWED and team resources clear; separate test browser, not native automation.
Limits: this proves one exact-dispatch coding control, not unrestricted planning,
mixed/local-model coding, repairs, installed promotion, or overall10/10 readiness.
H04 efficiency finding: completion tried a harness sha256 output in the product
artifacts.content store and received Artifact not found. It recovered using
history.read refresh_execution/search_execution and reported the real saved outputs,
without redoing work. Execution archive querying is positively exercised here;
exact output-store guidance remains needed to avoid that unnecessary detour.
H10 UI/QA finding: owner-filtered workflow pages can be empty while cursor/has_more
advance. The old observer waited for option-text changes and timed out. Corrected
QA waits for the actual page response; Process inspection then passed. User-facing
navigation through empty pages remains a usability gap; product pagination unchanged.
Timing:17 completed model exchanges totaled335.412s including adapter overhead;
22 tool calls totaled37.715s. Author/reviewer had no tool failure; completion had the
one wrong-store lookup above. No unchanged rerun, model fallback, source edit or
restart in this pass. Installed98/native guardian9248/runtime17628 remains Ready.
Next bounded priorities: exact completion-output lookup guidance, unresolved Codex
failure diagnosis, manual-workflow grant support; retain earlier scorecard gaps.

<!-- harness98-grok12-dispatched -->
Control12 main chat-3aedf1b9-5566-4604-8fe8-f13d50e0d113 COMPLETED:86s UI duration,
exactly2 tools(create_workflow/run_workflow); no discovery loop or tool failure.
Workflow web-grok-20260909-12 is ACTIVE; operation workflow-c26a2c09a53da306860c02a45bd6534e-r0.
One Grok4.6 xhigh sub_orchestrator author and independent reviewer, one candidate,
zero repairs,600s workflow deadline. Await actual candidate/qualification/review and
owned completion/cleanup. Do not confuse queued workflow with accepted coding.
Saved11 timing audit:251.623s across6 completed CLI exchanges versus8.354s for19
completed/failed tools; final timed-out exchange is additional. Main slowdown was
repeated model decisions, with adapter overhead included, not slow tool execution.
Source/routing unchanged; installed98 native9248/runtime17628. No local/OpenRouter/Codex.

<!-- harness98-grok12-active -->
One bounded exact-dispatch control12 prepared through public API: fresh coordinator
Grok-harness-control-20260909-v3, correctly typed sub_orchestrator author and independent
reviewer, all Grok4.6 xhigh. Setup completed15.754s with zero model calls/errors.
Chat12 is being issued once using the supported explicit one-candidate task grant.
Exact create_workflow/run_workflow arguments supplied; coordinator should queue and
return. Child author/reviewer still perform their own coding/qualification/review.
Limits: one candidate, zero repairs, max_workers1,600s workflow deadline. No local
models/OpenRouter/Codex or promotion. This isolates saved-proposal acceptance; it does
not prove unconstrained natural-language planning. No retry/replay of11 or12.
Installed98 stays running; no source edits or broad regression run in this pass.

<!-- harness98-installed-current -->
Installed98 verified (manifest f93306723a74ac78a959dfcae2da3dc16244af3c09a194705c758353875dc04e).
Includes bounded CLI protocol-label diagnostics, early self-build author-kind admission,
and clearer coordinator/child-tool guidance. No model routing, deadline, approval or
retry relaxation. Qualification108 distinct focused checks pass across96/97/98;
one old expected-tool-set assertion was corrected, and only that case rerun.
Normal shutdown verified all4 resource counts0 and all shutdown participants clean.
Native restarted once21:26:56Z guardian9248/runtime17628. Separate web UI acceptance
PASSED in136.063s: Ready, empty draft, no observed page errors or horizontal overflow,
all4 resource counts0. Screenshot web98-chat.png inspected; native window was not
automated. Startup remains slow (H09). No model/workflow/local model remains active.
No further model calls were made after the user time check.
User time check narrowed this pass to installation, startup and cleanup acceptance.
Remaining: exact Codex failure cause, efficient natural-language delegation, live
saved-proposal author/reviewer acceptance, manual-workflow task-build grant support,
and the existing scorecard gaps. No10/10 or unattended coding readiness claim.

<!-- harness98-focused-qualification -->
Direct97:21 checks passed including real candidate chat qualification and the new
wrong-author-kind preflight; one legacy routing assertion still omitted prepare_saved
from the expected tool set introduced in93. Test expectation corrected;98 reruns only
that affected case. No product change/authority relaxation in98.97 had no leftover
threads. This missing regression update is recorded rather than calling97 fully passed.
96's86 CLI diagnostics/completion checks remain valid; do not repeat them unchanged.
Installed95 remains. Next clean install98 includes both qualified fixes and guidance.

<!-- harness97-grok11-findings -->
Grok control11 TERMINAL FAILED: chat-2387b148-6226-4e07-a437-85bac70bf879,
deadline_exhausted at~302s,19 tools, no workflow/candidate/reviewer execution.
Main audit65 events/24 immutable artifacts verified. Grok created a plain worker
as author, then spent its budget searching for child-phase tools in the coordinator
catalog/source. This is an efficiency/configuration failure, not an LM Studio failure.
H07/H08 direct97: reject plain-worker self-build phase during workflow admission,
before durable plan/model execution. Existing H4 requires an orchestrator author;
new feedback explains capsule_kind=sub_orchestrator versus workload role=worker.
Task authorization context now explicitly explains child-only tools and coordinator
create/queue/return duties. No deadline or authority relaxation. Source qualification pending.
H07 additional manual-path gap: task-scoped isolated-build grants currently bind only
to chat user_message origins; direct manual_workflow API origins do not inherit them.
Do not bypass this by manufacturing task lineage. A direct author/reviewer control
must use the supported chat grant and a short exact dispatch, or add a separately
qualified public manual-workflow grant feature later. No such feature implemented.
96 CLI event diagnostics passed86 checks in6.638s, Ruff passed, no leftover threads.
Installed95 remains; next install97 includes96 after verified clean resource shutdown.

<!-- harness96-protocol-diagnostics-source -->
H02:95 retains CLI failure hashes/status and known provider codes, but web10 had no
known code. Exact failure cause remains unresolved. Direct96 adds bounded exact
public protocol event/finish labels to the same sanitized receipt, preserving order
within each stream. Uses existing16KiB/32-parse limits, caps12 events and4096-byte
receipt; no messages, identifiers or arbitrary strings, no parser/retry changes.
Source qualification pending. Installed95 remains while Grok control11 runs.
This diagnostic improvement does not claim to fix the underlying Codex failure.

<!-- harness95-grok11-running -->
Current installed95. Fresh Grok control11 issued once to grok-harness-control-20260909-v2:
chat-2387b148-6226-4e07-a437-85bac70bf879. Coordinator/author/independent reviewer use Grok4.6 xhigh,
max2 candidates/1 repair, isolated candidate only. No local model or OpenRouter.
The unused initial control capsule is paused. V2 has documented coordinator read/manage
capabilities and scoped user chat visibility. Main Rocko routing is unchanged.
QA setup, before inference: initial missing user visibility and the test driver's assumption
that every capsule had a persisted conversation policy were corrected. Fresh capsules
report uninitialized policy; the driver now explicitly permits that state only when
configured, blocker-free and using the exact expected current policy hash.
No product route policy was relaxed. No model calls were made by those rejected preflights.
Keep the sender browser alive until main terminal. Never replay11/10/09 or earlier trials.
Saved-proposal live coding and exact Codex failure cause remain unproven/open.

<!-- harness95-grok-control -->
Web10 main Codex FAILED before any tool/delegation, as09 did. Audit14events/1artifact
verified.95 LIVE diagnostic receipt log-9377ee9a961d4bcc8b171d6a7f9424e7 is queryable
through the installed log authority: exit0, stdout1956bytes/stderr1372bytes, no
usable structured provider code/status. Exact cause remains unresolved; do not
attribute to LM Studio, quota, auth or network. No further Codex attempt queued.
Owned Gemma normally released; all4resources0 verified before Grok control setup.
First-party browser credentials do not include logs:read: the attempted QA API read
was denied, so sanitized records were read through the installed log authority.
H02 follow-up: bounded typed protocol-event sequence metadata could distinguish
failed/incomplete response structure without retaining private diagnostic text;
no recovered-error reinterpretation is justified by current evidence.
Separate Grok control capsule grok-harness-control-20260909 created from published
API example, route model-route:reviewer (Grok4.6 xhigh), can_create_children=true,
max_descendant_depth2, capabilities orchestrators.manage/self_build.manage. Rocko
routing unchanged. Two QA creation attempts were rejected before creation (wrong
route404, then missing origin400); corrected driver uses complete public contract.
Fresh web-grok-20260909-11 is being sent once to that capsule, with one Grok author
and independent Grok reviewer, max2candidates/1repair, same saved-proposal flow.
No local models or OpenRouter. Keep browser until main terminal; inspect issuance
before any action. Installed95/native guardian22352/runtime7976 remains running.

<!-- harness95-web10-active -->
Installed95 native guardian22352/runtime7976; separate web acceptance passed,
100.773s. All4resources0 before new owned Gemma16K load, now ready instance
ar-lms-c3dccdd36549457c8985d9332c7e6597, receipt lmstudio95-load-state01.json.
Fresh web-mixed-20260909-10 issued once: chat-8d17ab44-81ab-418c-a5c8-b1be53987f81.
Main Codex, Gemma author, independent Grok xhigh reviewer; saved-proposal tool flow,
max2candidates/1repair, unchanged8-turn limit. No OpenRouter calls. Keep test browser
until main terminal and retain exact model until workflow/completion terminal.
Do not replay10/09/08/07/06/05. If main fails again, inspect correlated95 diagnostics
before any further model call;09 never reached delegation and is not a coding result.

<!-- harness95-installed -->
Installed95 verified; native restarted once guardian22352 at20:31:32Z, separate-web
acceptance pending. All task/model resources were clear before clean normal shutdown.
Saved-proposal path remains installed and source-qualified but live coding acceptance
has not reached it:09 failed in main Codex before delegation. A fresh10 is planned
after acceptance/owned model readiness; never replay09.95 now records bounded
sanitized metadata for exit0 semantic/protocol failures on both CLI adapters.
Protocol follow-up: https://learn.chatgpt.com/docs/non-interactive-mode#make-output-machine-readable
was fetched using OpenAI Docs. It documents event names but does not establish that
an error event may be ignored after a later completion. Existing fail-closed parsing
is unchanged; no speculative reconnect classification or new retry policy.

<!-- harness95-qualified -->
Web09 remains terminal FAILED before delegation; Gemma normally unloaded and all4
resource counts verified0. No workflow exists and no local inference/candidate/review
ran. Main native CLI semantic failure had no archived provider cause (H02/H10).
Direct94/95 SOURCE QUALIFIED: zero-exit parse/protocol failures now reuse bounded
sanitized CLI diagnostics with exact process status, hashes and correlated log ID.
Original error codes remain unchanged; diagnostic labels do not trigger retries.
124 checks passed in94; eight legacy message-expectation cases were updated for the
new hash receipt; affected16-case set passed95. Thus132 unique focused cases pass,
Ruff passed and no leftover threads. Installed93 remains until normal shutdown95.
Next step: install95, accept web UI, then one fresh task; never replay09 or reload
Gemma before the next owned trial needs it. Native guardian20732/runtime22236.

<!-- harness94-cli-diagnostic-gap -->
Web09 main chat FAILED before tools/delegation. Codex returned a failed JSON event
with process exit0; AR raised provider_failed without retaining its existing bounded
CLI diagnostic metadata. No workflow/candidate/local inference/reviewer ran. Audit
verified14events/1artifact, none missing. Exact provider cause is not recoverable
from AR's saved evidence for this turn; do not label it an LM Studio fault or infer
quota/network/authentication. The ephemeral CLI stdout was not archived.
H02/H10 direct94 extends the existing sanitized diagnostic receipt to semantic and
protocol failures after exit0, preserving original error code, exit status, hashes,
allowlisted reported labels and log correlation. No raw diagnostic text retained,
no automatic replay or broader retry classification. Qualification underway;
installed93 remains. Owned Gemma is being normally unloaded. Never replay09.

<!-- harness93-web09-active -->
Installed93/native guardian20732/runtime22236; separate web UI accepted with no
page errors or horizontal overflow, empty draft and all4resources0 before load.
Startup acceptance took134.988s: H09 remains open, not a snappy-start acceptance.
Owned Gemma16K ar-lms-7174fe01a42744e8ab1ea5bc0d34639d is ready via AR SDK controls.
Fresh web-mixed-20260909-09 issued ONCE: chat-aa5253ef-69b6-460d-9a3a-7f928c20c675.
Uses explicit prepare_saved instructions, one Gemma author/Grok xhigh reviewer,
max2candidates/1repair, unchanged8-turn harness limit. Keep the test browser alive
through main terminal. Do not unload until workflow and completion are terminal.
Do not replay09/08/07/06/05. No OpenRouter calls or local-model restart requested.

<!-- harness93-installed -->
Installed93 verified (manifest db21a42776dc0db3ccc193a6e20b75814f102e8ddfafa33fecc2efca874bae98).
Qualification:42 checks passed in92 plus corrected integration passed in93, no
leftover threads; Ruff passed.91 narrow input fixes are included. Explicit
application.self_build.prepare_saved resolves exact immutable proposal bytes using
trusted caller/operation/workload ownership, preserving approvals, quota and review.
Manual full prepare remains available. Wrong/missing references produce bounded
feedback; corrupt saved evidence remains a hard failure. Typed propose returns a
small reference/changed-path receipt; full proposal bytes remain durably archived.
Turn-limit diagnostics now carry tool_turn_limit. Saved-case preflight fits16K:
prepare_saved9689 vs legacy prepare10868 estimated tokens with2048 answer reserve;
worst tested path plus4096 response allowance12916. No model calls in that check.
Native restarted normally once, guardian20732 at20:15:30Z; web acceptance pending.
Next fresh09 uses saved-proposal instructions after accepted UI and owned ready
Gemma16K. No model loaded or request issued yet. Never replay08/07/06/05.

<!-- harness92-qualification -->
Direct92:42 focused checks passed; one new integration fixture failed because its
negative test constructed a partially populated mediated identity. ApplicationServiceContext
correctly rejects that malformed context before the service call. Corrected the fixture
to remove all three execution identity fields together; no product weakening.93 reruns
that affected integration check only, retaining92 results. Static checks pass.
The new explicit prepare_saved interface uses H1 ownership and immutable artifacts;
manual full proposals remain available. Expected turn limits now carry tool_turn_limit.
Not yet installed. All4 live resources remain0; no new model trial issued.

<!-- harness92-current -->
Installed90 remains running. Web08 is terminal BLOCKED (8-turn limit); completion
was delivered and the owned Gemma model unloaded normally. Final read confirms all
four resource counts zero. Final audit verified122events/45artifacts, none missing.
Live89/90 invalid-input feedback passed, but no candidate was prepared or reviewed.
Source91 qualified22 checks, no leftover threads; NOT installed separately.
Direct92 now adds an explicit task-scoped saved-proposal reference to reduce copying
and context use. Preserve exact task approval, quota, immutable bytes and independent
review. This feature is not yet qualified or installed. No active model request.
Do not replay08/07/06/05 or repeat the same local task unchanged. UI evidence is from
a separate test browser; native-window visual control remains unavailable.

<!-- harness91-source-web08-active -->
Installed90/native guardian9232/runtime22372, separate web UI accepted. Fresh08
ACTIVE: workflow-84e1024433acd391c53205aaa2a0d359-r0, main request
chat-f3801ee5-f19f-4946-a90e-3fb9f6cf18a6. One ready/owned Gemma16K instance
ar-lms-0623e738aa114b3fb5c5f53b8a57596a; do not unload until workflow/completion
terminal. Web08-team-01 says active/waiting_workflow, no cleanup required.
Direct91 source audit fixes underway: typed malformed candidate-ID input and fresh
prepare-hash mismatch feedback before reservation; saved approvals/corrupt evidence
remain hard failures. Not yet frozen/qualified/installed. Do not replay08/07/06/05.

<!-- harness90-installed -->
Installed90 verified;36 focused checks pass, Ruff pass. Specific missing-candidate
feedback implemented; corrupted journals and saved-approval failures still fail closed.
Web07 complete/blocked, model unloaded, all4resources0; no requests in flight.
Native90 launched once guardian9232/runtime22372. Separate test-browser acceptance
is waiting on normal startup (first read hit connection-refused before port ready).
Current90 context proof fits16K. Next fresh08 only after accepted UI and owned ready
model, with held-open test browser through the main response. Never replay07/06/05.

<!-- harness90-unknown-candidate -->
Web07 terminal BLOCKED, completion delivered once, Gemma normally unloaded.
Assessment and proposal succeeded; model skipped prepare and qualified an unknown
candidate hash. TaskBuildAuthorization leaked raw KeyError before tool feedback.
Direct90 will distinguish a genuinely absent candidate from corrupt evidence and
return bounded durable invalid-input feedback before approval. Installed89 remains.
Audit95events/30artifacts verified. Do not replay07/06/05. No reviewer or prepared
candidate yet; do not call this a passed local coding acceptance.

<!-- harness89-web07 -->
Web06 terminal cancelled on temporary test-browser disconnect, before delegation;
audit14events/2artifacts, no tool effects. Do not replay06. The QA send runner now
keeps its test browser open until main response terminal (bounded600s). Fresh
web-mixed-20260909-07 is being sent using local89-coding07-config.json and the same
ready/owned Gemma instance. Inspect its issued/dispatch before acting. Keep the
owned model until workflow AND completion terminal, then normally unload it.
No model reload or extra candidate budget; separate browser, not native acceptance.

<!-- harness89-installed-web06 -->
Installed89 verified; 26 focused checks passed, Ruff passed. Native AR reopened
normally (guardian3948/runtime22300), HTTP200; native window controls unavailable.
Separate test browser accepted installed UI: web89-acceptance.json, all4resources0
before the next model load. Do not claim native-window visual acceptance.
Gemma4E4B16K ar-lms-4c273c1cbf184f18aaa9dc36e0c04edd ready/owned, receipt
lmstudio89-load-state01.json. Frozen89 schema/context preflight fits16K; fresh
web-mixed-20260909-06 prepared. Check issuance before sending; never replay05.
Unload exact owned model normally after workflow AND completion are terminal.
Full findings and the automation limitation are in the latest scorecard entry.

<!-- harness89-schema-failure -->
September 9: installed88 real LM Studio recovery and Gemma4E4B16K load succeeded.
Native mixed05 TERMINAL BLOCKED: first assess used sentences as opaque IDs and got
durable handler_failed feedback. Second HTTP call supplied requirement_ids=[];
schema minItems validation escaped as raw ValueError before a tool receipt. This is
an AR input-recovery defect (H02/H08), not a demonstrated LM Studio inference failure.
Both HTTP turns completed (~7.8s/7.1s; actual prompts4547/4880 tokens); 16K admission
was not the blocker. Author failed, independent Grok reviewer never ran, no candidate
output/qualification/review. Completion delivered once; workflow ownership clear.
Saved audit mixed05-first verified55events/16artifacts with no missing/canonical writes.
Gemma was normally unloaded through the owned SDK lifecycle after completion.
Direct89 fix: route only schema-validation errors into the existing durable input
rejection path before approval/preparation/effects; retain route/fence/cancel/replay
guards. Give opaque-ID guidance in typed author schemas. Qualification pending.
Do not replay05 or the failed Qwen load. This is not a passed coding acceptance.

<!-- harness88-live05 -->
Installed88/native accepted. Real old-load recovery released all resources before
fresh Gemma4E4B16K load (owned ar-lms-5149ee322f0a44889be2452926c46b1d, ready).
Fresh native-mixed-20260909-05 issued once: chat-0dc147f5-f2c8-46c1-b7f8-781ddac313da.
Gemma author/Grok xhigh review, max2candidates/1repair. Follow actual saved outcomes;
do not replay05 or unload its model until all work/completion is terminal.
See latest scorecard; default LM Studio engine4slots is a resource follow-up.

<!-- harness88-installed-recovery -->
September 9: installed88 verified; normal native launch20472 at18:36:47.503452Z.
User-confirmed LM Studio restart verified: old8336 absent/new15148, no loaded models.
Normal85 shutdown reported incomplete remote ownership; normal native window close
stopped the app/distro without forced termination. Qualified88 lifecycle recovery
saved the operator confirmation, released the exact failed load, all4resources0.
Native acceptance pending. No coding05 or new model load yet. Follow newest scorecard.
New shutdown UI diagnostic gap recorded: generic500 hides the failing participant.

<!-- harness88-recovery-qualified -->
September 9: direct87/88 recovery SOURCE QUALIFIED; installed85 remains running.
New manual release_interrupted authority requires exact owned instance/load command,
explicit remote-stop confirmation, bounded reason and a fresh successful SDK absence
check on the recorded endpoint. It refuses known/live instances, active inference,
changed endpoints, transport failures and missing confirmation. An authenticated local
first-party UI operator is required at the application boundary; model/remote callers
cannot assert this confirmation. This is operator-assisted recovery, not automatic
proof that a timed-out load stopped. Existing absence-only guards remain intact.
The confirmation is saved before fenced broker cleanup, with a distinct release reason.
Partial broker failure can resume idempotently; original failure evidence is retained.
Collapsed UI controls require a reason and explicit checkbox; no toast or automatic
release. The load is never retried/unloaded/replaced by this operation.

87 passed69 checks and failed1 generated-manifest check. New finding H06/packaging:
the manifest still had the pre84 mediated-tool-receipt.schema.json hash. Regenerated
only that inventory entry using frozen87's public generator. 88 passed all8 API
package checks1.18s, no extra threads; retained87 covers62 non-API checks, so70 unique
backend/API checks now pass. Six affected UI checks and Ruff passed. Offline88 browser
preview accepted and screenshot inspected: confirmation/note gating works; zero model
effects/page errors. This is a regression fixture, not an installed UI acceptance.

Real recovery pending: LM Studio desktop PID8336 could not be stopped by its official
`lms daemon down` command; it explicitly requires exiting LM Studio. Computer Use pipe
is unavailable. User was asked to fully exit LM Studio including tray, reopen it, and
confirm. That question remains pending; do not treat elapsed time as confirmation.
No new model loads/inference, lease clearing, AR shutdown or installation occurred.
Failed85 load ar-lms-9d8430a65b4e41cfa195134162c4fa27 remains owned/uncertain.
Fresh coding05 remains prepared/not sent; Grok xhigh reviewer remains saved.

Next after confirmed LM Studio exit/restart: record oldPID8336 absent/new serverPID,
fresh server response/no loaded models in lmstudio88-remote-restart.json; stop AR's
local runtime for offline operator maintenance while preserving the uncertain record;
confirm distro Stopped in native85-stop-confirmed88.json. Ordinary85 shutdown may
truthfully report incomplete remote ownership; preserve that receipt and use a
documented exact local process/distro stop if needed, never process-name kills.
Prepared release_interrupted88.py (not run) uses frozen88 lifecycle + existing broker,
requires both receipts, acquires exclusive owner lock and checks exact ownership.
It does not hand-edit SQLite. Then install batch88 once using install_feedback79.py
(now accepts installed_previous85 separately from frozen previous87), restart normally,
accept native UI/resources, then one fresh16K author + Grok xhigh review/one repair.
Do not replay terminal03/04 or retry the failed Qwen load. Use a smaller downloaded
tool-capable model for the next owned load, after all four resource counts are zero.

<!-- harness86-source-qualified -->
September 9 direct86 SOURCE QUALIFIED, NOT INSTALLED. Installed85 remains running.
The first LM Studio failure is now preserved independently of later reconcile/unload
errors, including restart and legacy records; empty errors have a nonempty fallback.
SDK load timeouts name the configured limit and retained ownership. UI labels pending
options/context as requested, shows original failure on demand, explains reservations,
and disables Unload until a confirmed instance exists. This closes diagnostic/UI
defects; it does NOT add a forced-release or assume a missing model has stopped.
45 focused Linux checks passed2.68s (runner3.843s), no extra threads; Ruff passed.
Five affected existing UI checks passed. Offline browser regression preview accepted:
original failure visible, requested settings correct, unload disabled, zero effects
and page errors. Screenshot inspected. Preview is a fixture, not native acceptance.
Two initial preview runs failed because the QA identity stub prevented rendering;
corrected field-ID stub passed. Native85 failure screenshot also inspected.

Remaining H06 recovery gap: uncertain new load with no instanceReference has no
supported release path after the server's load fails. Current ownership remains
ar-lms-9d8430a65b4e41cfa195134162c4fa27, no inference active. LM Studio logged its
engine health timeout; later Windows snapshot found no llama-server process and
3090 memory usage0MiB. Exact official `lms unload <owned-id>` returned Model Not Found
(despite exit0), so this is NOT an unload acknowledgment. No broker/SQLite ownership
was cleared; no duplicate load, model download, coding05 or Grok review was issued.
Installed85's original error had already been overwritten:86 cannot reconstruct it.

Stop the local trial at this real recovery roadblock. Next design a supported,
auditable recovery after confirmed remote shutdown/cancellation, with exact ownership
and no active inference; do not add process-name kills, absence-only automatic release,
longer timeouts or a guessed success receipt. Installation86 also remains pending
safe shutdown. Save this case as the recovery acceptance test; reuse all passed
qualifications and terminal workflow evidence rather than starting a broad rerun.

<!-- lmstudio85-terminal-failure -->
September 9: installed85/native UI and saved LM Studio settings accepted; 43 affected
Linux checks passed. Qwen3.8-27B's single SDK-owned16K load failed after ten minutes.
LM Studio logs report llama-server health503 (still Loading model) at18:00:14Z.
AR retains the exact instance reservation as uncertain; snapshot is absent and no
coding inference or workflow05 was sent. Do not duplicate the load or manually
clear its lease: an empty loaded-model list does not confirm a pending load stopped.
New H06 gap: periodic reconciliation overwrites the original failure code, and
empty TimeoutError text leaves no useful explanation. Direct86 will preserve the
first failure and explain retained reservations/recovery in UI. Safe cleanup of an
absent, interrupted SDK load remains unqualified; public cancellation/terminal proof
must be established before another local model load or runtime restart.
Evidence: artifacts/qa/harness-readiness-20260907/lmstudio85-load-terminal.json.
Owned instance ar-lms-9d8430a65b4e41cfa195134162c4fa27; command
lmstudio-load-73e7d0e7-43fe-4913-9b05-7f6685c68dff. Grok xhigh reviewer remains saved.

<!-- harness84-installed-final -->
September 9 final batch84 checkpoint: installed and verified (installer25.564s,
exit0, installed verifier0). Manifest b209ed8ddfa5f8383fdad9ceee809732a7ebe2086779590a5c4d117d3e92b611.
29 affected Linux checks passed; no extra threads. Normal app launch13920/runtime13536
at16:56:18Z succeeded. HTTP /health200/ready, harness enabled, Linux instance
distro-1788973020013186018-94. Main routing stays2.10.0; no policy change/rebind in84.
Automatic approval review rejected the combined launch with added debugging and
qualification environment, reason only 'blocked by policy'. A safer normal launch
without those added settings succeeded. No bypass or security change attempted.
Computer Use native pipe unavailable on both connection attempts, and normal launch
has no CDP9229 listener: post-restart screenshots/interactive acceptance NOT claimed.
Do not reuse the standard CDP startup observer for84's normal launch receipt.
Before any new local inference, verify/configure the SDK bridge through supported
startup/configuration paths: the previous qualification environment was NOT added
to this normal launch. LM Studio16K load/inference/unload proof belongs to83.

04 remains terminal failed, main completion delivered, Grok reviewer attempt0,
sealed candidates0. GPT-OSS-20B is not qualified as an author: it proposed incorrect
odd-number tests and malformed legacy JSON. 84 fixes the harness response to that
input, verified offline with interrupted-turn recovery, exact terminal replay and
archive recall. It does not prove a successful fresh live local coding workflow.
Next bounded gate: restore supported UI/test connection, verify local route setup,
then ONE fresh16K coding trial with typed candidate tools and Grok xhigh review.
Keep8K constrained schema guards; do not replay terminal04, reload its released
instance, repeat successful qualification suites, or claim10/10/full port completion.

<!-- harness84-checkpoint -->
September 9 direct batch84: live LM Studio16K author trial04 exposed invalid nested
JSON escaping TaskBuildAuthorization. Fixed with a durable deny/invalid_arguments
receipt before approval/preparation/handler calls; exact replay cannot authorize it.
Model sees corrective feedback within existing turn/deadline budgets. Execution
archive now verifies denied input from its exact approval request and terminal event,
with no invented preparation hash. Old successful/failed/uncertain effect receipts
and permission/candidate/reviewer ceilings remain. Local model proposal had wrong
odd-number assertions and used an abbreviated legacy payload; no sealed candidate,
qualification or review. Grok reviewer attempt0; completion delivered once.
Owned GPT-OSS-20B16K instance unloaded by exact instanceReference; shutdown guard
verified all four resource counts0 and empty Chat draft before normal83 shutdown.
Windows22 affected checks pass7.14s; Linux29 pass9.09s, no extra threads; Ruff passes.
An initial Windows5-test run reached5 passes but pytest global-temp cleanup failed
with AccessDenied; no cleanup of user temp paths attempted. The explicit task temp
run and Linux qualifications passed. One84 installation in progress; no second model
trial issued. Continue with16K as primary coding target,8K boundary checks. Grok
xhigh remains the saved reviewer; GPT-OSS-20B coding capability is unqualified.

Direct82 in qualification: reduce leaf prompt overhead, expire used schema promotions under v6, fix required-schema rejection at optional page target.16K primary /8K constrained; LM Studio allowed, Grok xhigh reviewer retained. Installed81 idle. Follow newest scorecard.

Installed81 byte-verified and native UI accepted; Ready/idle, all4resources0, draft empty. Direct Codex context/prerequisite fixes passed123 Linux checks. No model calls this batch. H08 still blocked for recorded8192 coding envelope: propose/prepare schemas and persistent promotions do not fit. Next reduce role/prompt/schema overhead with exact authority intact; preflight every stage before one fresh trial. Follow batch81 in the scorecard; never replay terminal03.

Direct81 prerequisite/context recovery is in qualification. Installed80 remains active/idle; no live model calls this batch. Saved03 exact-byte preflight passes after v5 exchange archival; follow latest scorecard/checkpoint. Never replay terminal trials.

Installed80 Ready and idle. Native mini8192 typed status task ACCEPTED with Grok review. Coding03 terminal failed: invented proposal receipts rejected, then next-turn context exhausted. No candidate; completion delivered/resources0. Next direct batch: prerequisites and context after failed calls, using saved evidence. Never replay03.

Working-process review September9: [docs/reports/harness/2026-09-09-HARNESS-24H-EXECUTION-REVIEW.md](../harness/2026-09-09-HARNESS-24H-EXECUTION-REVIEW.md). Keep the quality target and all newly found issues; batch related fixes, run cheap affected guards first, reuse unchanged proofs and existing runners. Product remains installed79; this review made no runtime change.

> **Installed75/native33 accepted, September9.** Direct Codex harness work; one combined install/restart, no model calls. Archive scope/setup cleanup and exact local request-owner recovery fixed. Current UI is Ready on Chat with all resources clear. Follow batch75 and the finite acceptance checklist at the top of the readiness scorecard. Older status entries below are historical.

> **September9: cost-conscious batching is authoritative.** Direct Codex harness work; focused tests, reuse unchanged receipts, one concise checkpoint per batch. Read the current batch at the top of the readiness scorecard. Older status notes below are historical.

> **Installed70 cleanup repair verified; native readiness and saved-inspector check pending.**
> 70cleanup repair passed83Linux/77Windows+1skip/contained6+51 and2932installed comparisons; UI519/native69acceptance retained. Windows11420/nativeobserver90593active. No model dispatch/rebind/replay. Follow newestscorecard/checkpoint; performance and broad recovery gates remainopen.

> **Native69 child inspector accepted; confirmed SQLite setup cleanup defect under repair70.**
> 69native child inspector accepted:0.828s, exact saved evidence, wide/narrow screenshots viewed, allresourcesclear. Installed69/Windows21920/Linux95. Startup136.289s/4abortedreads remainsopen.70directly closes confirmed SQLite setup failure leaks; Windows12033running. Follow newest scorecard/checkpoint.

> **Native68 child inspection failed; exact event-reference correction69 in qualification.**
> 68native child inspector failed an event-reference/boolean contract mismatch; failure and actual response retained.69direct correction passes24focused/UI519, Linux88119running. Installed68/Windows572 remains active. Follow newest scorecard/checkpoint; no model replay or10of10 claim.

> **Installed68 verified; normal startup and child-inspector UI acceptance pending.**
> Installed68/native33 passes86Linux/UI511/contained6+51 and2932installed comparisons. Native launcher572/observer21961 running. No model dispatch/rebind/replay. Follow newest scorecard/checkpoint; startup performance and remaining harness gates stay open.

> **Candidate67 API packaging failure retained; corrected68 is in Linux qualification.**
> Installed66 stays active.67failed3API packaging checks/83passed and was not installed.68regenerates the expected contracts;8APIchecks pass, UI511retained, frozenLinux56390running. Follow newestscorecard/checkpoint; use68helpers only and never replay oldwork.

> **Candidate67 frozen; UI511 passes and Linux child-evidence qualification is running.**
> Installed66 remains active. Candidate67 frozen: UI511/Ruff pass, focused Windows nested evidence pass; final Linux suite2157 running. All67deployment/native helpers are prepared only. Follow newest scorecard/checkpoint; no old model/workflow/rebind replay.

> **Candidate67 adds scoped child-work inspection; integration qualification is in progress.**
> Installed66 stays active. Candidate67 adds on-demand parent-published child evidence; UI36focused pass, Python03/session7370 running after correcting an overbroad test spy. No67freeze/install or live dispatch. Follow newest scorecard/checkpoint; no terminal work replay.

> **Installed66 UI accepted; cold telemetry latency isolated; scoped child evidence is next.**
> Installed66 native UI accepted: full readiness142.503s with4abortedreads, saved review inspection1.008s, wide/narrow screenshots viewed and allresourcesclear. Audit stages identify cold lookup/insertion/commit and lock delays; performance remains open. Next scoped parent-published child evidence. No67edits/modeldispatch/rebind. See newest scorecard/checkpoint.

> **Installed66 verified; native readiness and audit-stage observation running.**
> 66 passed78Linux/UI495/contained6+51; normal install and2932byte comparisons passed. Native launcher20996/observer28815 active. No rebind or model request. Follow newest scorecard/checkpoint; actual startup latency remains unqualified.

> **Candidate66 qualifies truthful readiness and precise audit timing; installed65 remains active.**
> Installed65 startup failure retained. Candidate66 truthful Settings readiness and slow append stages pass UI495/Windows27; frozen Linux qualification39869 is running. No deployment yet. Follow newest scorecard/checkpoint; no replay of terminal requests.

> **Installed65 package verification passes; complete startup fails on audit latency.**
> Installed65 is byte-verified; ordinary startup preserves package metadata. Full startup FAILED: Settings remains Unavailable despite global Ready. Existing timing evidence points to synchronous audit delivery consuming request deadlines. No model request or rebind. Follow newest scorecard/checkpoint; preserve failures and never replay old work.

> **Source65 startup correction qualified; explicit installation running.**
> 65 qualified56Linux/contained6+51; old64r1 stopped normally. Explicit install77270 running; next byte verification, before/after package stamps and native startup/UI checks. See newest scorecard/checkpoint. No replay of old requests/rebinds.

> **Candidate65 prevents repeat installation during normal startup; qualification pending.**
> Installed64 remains active. Same-source restart163.307s; repeated package installation during launch confirmed. Candidate65 adds bounded read-only package verification; Windows14pass/1Linux-only skip and real installed64 verification passed. Linux/freeze/install/native acceptance pending. See newest scorecard/checkpoint; do not restart before explicit qualified65 installation.

> **Installed64 directory discovery improved; unchanged-source restart under observation.**
> Installed64 verified/native UI accepted. Directory22.095s to0.378s; first startup169.410s includes suspected index creation cost. Same-source restart observer74853/Windows19840 active. Follow newest scorecard/checkpoint. No old request/rebind replay.

> **Candidate64 index qualified; normal installation running.**
> 64 passed144Linux/contained6+51. Native63 stopped normally; installation64 running55456. Follow newest scorecard/checkpoint for actual exit, byte verification and native startup/UI acceptance. No replay of old requests or rebinds.

> **Installed63 UI accepted; startup costs measured; candidate64 index under qualification.**
> Installed63 native feedback accepted, screenshots viewed, resources clear. Startup182.958s remains open. Candidate64 index is workspace-only; master graph profile confirms repeated mailbox validation cost. Follow newest scorecard/checkpoint. No old requests or rebinds may be replayed.

> **Source63 startup timings and empty-error fix qualified; installation running.**
> 63 qualified(UI490/Linux13/contained6+51); old62stoppednormally, installationrunning. Follow newestscorecard/checkpoint for actualexit, byteverification, startup andvisibleQA. No olddispatch/rebind replay.

> **Installed62 native review inspector accepted; measured startup bottleneck and small visual fix remain.**
> Installed62 native inspector passed wide/narrow and canonical review visibility; allresourcesclear. Startup182.873s remainsopen. Small empty-error source fix pending. See newest scorecard/checkpoint; no olddispatch/rebind replay.

> **Candidate62 packaging correction qualified; normal installation running.**
> 62 qualified after61 import guard caught missing asset registration. Old60 stopped normally; install62running. Follow newest scorecard/checkpoint. No old run/rebind replay; native inspection pending.

> **Candidate61 status and review inspection fix; Linux qualification running.**
> Source61 UI490/focused2 passed; Linux qualification running. Installed60 stays idle. See newest scorecard/checkpoint; no old model/run/rebind replay. Direct Codex work continues.

> **Native05 nested orchestration accepted; canonical join verified.**
> Installed60 nested05 accepted, main completion delivered, all tracked resources clear. Do not replay. See newest scorecard/checkpoint for proof and open UI/API gaps. Direct Codex harness work continues.

> **Native05 parent return and new evidence saved; Grok outer review running.**
> Installed60 live05 is active; parent result/lifecycle bundle saved, outer review running. Never replay. Read newest scorecard/checkpoint; no product edits during the trial.

> **Installed60 verified; fresh native nested05 issued once and running.**
> Installed60 verified. Native05 request chat-88e157f8-41de-4f94-9217-118aa3a02236 active; NEVER replay. No product changes during this live trial. Read current scorecard/checkpoint.

> **Candidate60 qualified; old app stopped; verified installation underway.**
> Linux219/contained6+51 passed. Install60 is running; verify actual exit before proceeding. Old59 launcher exited/distroStopped confirmed. Native05 has not been sent.

> **Candidate60 focused checks passed; Linux running; round-inspection UI gap reproduced.**
> Linux60 qualification is running; installed59 stays current. Read current scorecard/checkpoint. Nested04 terminal; never replay.

> **Nested04 join verified; candidate60 reviewer evidence fix under regression.**
> Installed59 remains current. Candidate60 is not qualified/installed. Read newest scorecard/checkpoint; never replay nested04. Direct Codex harness work continues.

> **Nested04 terminal: return saved, outer review rejected; UI read gaps recorded.**
> Read the newest scorecard entry and active checkpoint. Nested04 is terminal; do not replay. Codex directly fixes the reviewer evidence gap next.

> **Native nested04 issued once on installed59; live outcome pending.**
> Request chat-9f200ac3-14bc-4464-ab63-b75ac4d13388; do not replay. Native59 startup/UI/rebind accepted. Read active-checkpoint and newest scorecard entry before acting.

> **Installed59 verified; native startup and fresh nested04 acceptance are pending.**
> Windows27228; startup observer92015 active. Rebind59 and nested04 are prepared, not issued. See newest scorecard entry and active checkpoint before acting.

> **Source58: no-tool reasoning and route guidance in qualification; native57 remains installed.**
> Source58 remains uninstalled; Linux25148 active with a stale self-model test assertion. Wait for full exit, preserve58, resolve in59. See the newest scorecard entry and active checkpoint.


> **Current checkpoint: installed57 accepted; nested03 blocked by route selection.**
> Nested03 is terminal blocked, not to be replayed. Installed57 accepted; direct route-selection correction is next. See the newest entry in [the scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) and [milestones](../harness/2026-09-08-HARNESS-MILESTONES.md).

> **Checkpoint: installed57 verified, native startup acceptance active; fresh main-driven nested03 test prepared only.**
> Installed57/native33 is byte-verified: setup returned0 in47.219s (session86460), then2923 installed/source comparisons passed with0mismatches (session75172). Source manifest9d9e4e23b718c923635bf8c8997e7f0790d3cdb24f7bb845616d8fb5640997c9,1616files. Full repeated85Linuxchecks passed130.54s/helper130.687, actual external0 wrapper136.987/session60297, no survivingthreads; original85pass/outerQAmetadata1 remainsretained. Contained6host/51candidate passed8.986s;65Windows/Ruff pass. No product changes after freeze.
> 
> Normal56 shutdown clearedall4resources/emptydraft and distroStopped. The first Windowslauncher24084 exit check still found the closing process; the orchestration wrapper incorrectly continued to installation instead of gating on that failed check. Later check confirmed24084 absent. Installation and exactbyteverification completed0, with no observed runtime collision. Retain this QA sequencing mistake; subsequent dependent tool calls explicitly gate on actual prior success. Backupinstalled57-before preserves56baseline.
> 
> Normal57 launch: Windows23640, started2026-09-09T04:07:53.0808982Z, codex-grok EndpointQualification, CDP9229/public10190. Observer41883 is active; page navigation135s, Ready not yet accepted. Next inspect actual observer exit and screenshot, run verify_native_operation_observation57.py57 (compares exact54baseline existing08 operations/output pages), and20second idle thread sample after discovering LinuxserverPID. No shutdown/install while these checks or model work run.
> 
> Prepared only native_nested_main_trial03.py preflight/send/observe and audit_nested_main03.py. New stemnative-nested-20260908-03 is NOT issued; nopreflightorcreations yet. User-authorized bounded liveH07 test: mainRocko creates outer delegate/reviewer/workflow itself, CodexCLI delegate creates own worker andGrokCLI xhighreviewer plusoneattachedchildworkflow; host mustwait/resumeparent andindependentlyreviewfinalanswer beforeoutercompletionreturns. Fournewcapsules/twoworkflows,6*7exact42marker,no repair/tasklist/files/builds/downloads/localorpaidmodels/routechanges. Preserve current hostlimits. Noisolatedbuildgrantcheckbox. Helperassertsexactpolicy2.8/SHA256c5921b107d17e5e0173a3e0ed749428dee8cb5ae4c355a5f20c3e194dcd8e, emptydraft/all4resources0, exclusiveissuance/no automaticretry. After57acceptance: preflightandinspectthenfreshsendonce. VerifyactualmainreceiptIDs beforebuildingnested teamaudit. Never replay07/08/09oroldnested01/02.
> 
> Installed56 native readpressure passed12/concurrency4,218visibleframesp95 16.8ms,controls/selectionpreserved,allresources0; screenshotsviewed. Prior56startup172.591s/idleworkflowdispatcher11.55percentonecore remainopen. Actual57statependingmeasurement. No hardblockeror10/10claim; H06key/budget/CLIUI, archives/context, recovery/nativeC/portable andotherH01-H10gatesstillopen.

> **Checkpoint: native read-pressure passed; source57 original85pass retained, QA-wrapper repair recheck active.**
> Source 57 is frozen (1616 files; manifest 9d9e4e23b718c923635bf8c8997e7f0790d3cdb24f7bb845616d8fb5640997c9) and not installed. The first Linux run passed all 85 tests in 126.19 seconds, with no surviving threads. Its outer QA wrapper then failed while writing the receipt because an overly broad revision substitution changed hashlib.sha256 to hashlib.sha257. Preserve that external exit 1 and the original passing pytest artifacts. Only QA helpers required correction; the product source is unchanged. Corrected capture_directory57_recheck.py is repeating the exact frozen 85 checks, with separate exit-recheck artifacts (session 60297). The original failure is retained in linux-hardening57-original-wrapper-failure.json. Installer57 and installed-verifier57 had the same generated digest typo and were corrected before any invocation. Do not install until the repeated external exit is observed. Future helper generation must replace complete revision-specific strings, never bare numbers.
> 
> Directory benchmark: ten source56 discovery calls read the workflow history20times/60events, median2.560ms; source57 reads10times/30events, median1.923ms, identical results/no model calls/live writes. Contained57 passed6host/51candidate in8.986seconds with full cleanup. Native56 UI pressure PASSED:12reads/concurrency4 in3.6405seconds; no failures, page errors, overflow, control replacement or lost selection. Visible RAF95th percentile16.8ms/max16.9ms across218frames; all4resourcecounts0 before/after. This was a short read-pressure check while Linux qualification ran, not model-load/soak acceptance. End screenshot viewed.
> 
> Installed56/native33 remains running (Windows24084/Linux184), accepted exact native08 two-round state/output/page comparison, startup172.591seconds and idle dispatcher11.55percent of one core remain open. Connection QA alreadycleaned atrevision2; no model tasks active or new trials issued. After57 recheck passes: normal idle shutdown via shutdown_native56_directory.py, confirm launcher/distro exit, guarded install57 from56baseline, byte verification, normal57launch/observer, existing-operation UI comparison and idle measurement. No hard blocker and no10/10claim.

> **Current work: one workflow-directory read per scan, source 57.**
> Source 57 now extracts the existing workflow journal projection and reuses the already H1-verified stream during directory scans. This removes one repeat stream read per workflow scan without skipping completion, resource, configuration, fingerprint, identity, corruption, or paging checks. New approved/repair directory regressions assert identical results, one read, no journal changes, and no provider work. Windows journal/runtime/projection checks are running (session 69413); Ruff passed. Source 57 is not frozen or installed. Installed 56 remains the accepted idle runtime, Windows launcher 24084 / Linux server 184.

> **Milestone: installed56 exact native operation/UI comparison passed; idle dispatcher remains the main measured CPU cost.**
> Installed56/native33 is accepted for the operation/status/output-read efficiency slice. Setup returned0 in49.285s and installed verification returned0 with2923 comparisons/0 mismatches. Normal codex-grok EndpointQualification launch: Windows24084, Linux184, started2026-09-09T03:44:32.0614606Z. Interactive Ready172.591s, no page errors/overflow, same4 aborted startup reads/transient Unavailable. Welcome screenshot viewed. Startup remains slow; no startup improvement claim.
> 
> Native operation comparison v2 passed external0 in6.163s. Exact two-round08 operation states, output receipts and output pages equal installed54 baseline. Actual Process selected08 and showed Reviewed, Resources: clear,2rounds, completion saved inChat; screenshot directly viewed. All4resourcecounts0. First UI helper attempt failed only because it expected Resources clear without the actual colon; its API equality assertions had passed. Original external1/40.542s log retained, corrected read-only v2 succeeded; no model task or effect replay. Live request samples were not faster (workflow959ms,operations335/659ms,resources332ms), so the isolated90percent event-work reduction/66to11ms benchmark is not represented as a demonstrated native UI latency improvement.
> 
> Read-only20second native idle sample completed external0: workflow dispatcher11.55percent of one core,delivery0.95,scheduler0.30; all other stable threads at0.05orless. Previous44 dispatcher sample16.45 was a different sample, not a controlled causal comparison. Isolated56 completed-workflow profile44.838ms,21full-read+30paged events decoded,14artifact reads/17652bytes; no live writes/modelcalls. It shows four workflow journal snapshots per scan/eligibility check. Current directory loader specifically reads the same workflow stream twice; this is the next bounded reduction under review, retaining live ownership/completion validation and adding no background worker or cache. No source57 edits yet.
> 
> Source56manifest60ec7c4abb63b52a9346069e235f23e23cb25e1f367b634d55ec1bc32dedac9a,1616files,63Linuxfollow-up/175inherited55/6host51contained/485unchangedUI pass. Source55neverinstalled. Saved connection QA remains cleaned atrevision2/originalemptyroutes; never repeat save/remove. Trials07/08accepted,09failed beforecandidate; no replay. RemainingH01-H10 gates/providerkey-budget-CLIUI/context/archives/recovery/nativeCportable are open; nohardblocker or10/10claim.

> **Milestone: combined operation/API efficiency qualified and installed56; byte/native acceptance active.**
> Source56 passed63 Linux follow-up checks in48.61s (helper48.756s), external0/session75254 with no surviving threads, inheriting175 passing55 regressions.56 contained6host/51candidate passed10.273s, external0/session39769, complete cleanup/no limits. FullUI485 unchanged from54. Source56 manifest60ec7c4abb63b52a9346069e235f23e23cb25e1f367b634d55ec1bc32dedac9a,1616files.55 was never installed.
> 
> Isolated public operation API benchmark (four real immutable output previews,10 calls):54 used50paged+50full reads,3000event verifications,150agent-graph snapshots, median65.956ms.56 uses10paged/0full reads,300events,20agent-graph snapshots, median10.847ms. Exact status and output content remain equal within each fixture. This is90percent less event verification/about6times faster in the small controlled case, not a whole-app/startup claim. All12 focused56 checks and Ruff passed; preview tests retain real Unicode artifact budgets and no content reads for ungranted readers.
> 
> After all QA processes exited, normal native54 idle shutdown external0 in7.406s verifiedall4counts0/emptydraft. Launcher17700 exited and exact distroStopped confirmed. Guarded normal installation56 returned0 in49.285s/external76151; backupinstalled56-before retains54baseline. Installed verification is now running (await the active tool result); obtain its actual tool return before launch. Next normal launch through tests/browser/launch_native_ui_profile.ps1 -Profile codex-grok -EndpointQualification to native-launch-56.json, observer56, then verify_native_operation_observation.py 56 compares exact installed54 two-round08 operation state/output pages and navigates visible Process to08. No new model trial. Never replay completed07/08 or failed09. Connection QA save/restart/removal alreadycomplete; originalemptyroutes atrevision2.
> 
> Prepared sample_idle56_threads.py PID for20second read-only idle thread measurement after native acceptance, and profile_workflow_idle56.py for isolated remaining poll cost. No further source57 work. H06 remainingkey/budget/CLI UI and broaderH01-H10 gates remainopen; nohardblocker or10/10claim.

> **Checkpoint: operation-read55 qualified; API preview56 closes the remaining duplicate reads before installation.**
> Source55 passed175 Linux tests in350.18s (helper351.186s), external0 wrapper390.637s/session2888, no surviving threads; contained6host/51candidate passed9.057s. Manifest171e570f4938195db2e19025ca1de194805c996ee75ae6d7dfc226a18cfb0fc8,1616files. Source55 is NOT installed. Direct-read benchmark54to55:10 reads went from340 to170 event verifications,20 to10 agent-graph snapshots, median6.603to4.126ms on the small isolated fixture. Existing exact state/receipts matched.
> 
> Further H09 finding: the public operation service added up to8 output previews by calling operation_output for each, causing another operation replay per preview. Source56 extends the same verified observation through the whole API response using the existing immutable artifact reader and exact permission/8page/16000byte/2000character bounds. It adds no persistent cache, worker, timer, or second authority.12focused tests passed20.76s, including Unicode real-artifact limits and no content reads for unauthorized metadata callers. Source56 qualification running; combine before installation to avoid an unnecessary restart. Baseline54 API benchmark with4previews:10calls caused50paged+50full operation reads,3000event verifications and150agent-graph observations, median65.956ms. This is an isolated benchmark, not startup-cause proof.
> 
> Installed54/native33 remains running launcher17700 and accepted; native operation baseline saved existing08 two-round status/output pages exactly with all4resources0 and no model tasks. Process screenshot viewed. Normal54 restart Connections persistence/cleanup is already complete at revision2 withoriginalemptyroutes; never repeat. Native09 remains failed/no candidate;07/08 positive bounded trials unchanged. Next finish56 qualification/contained/API benchmark, idle shutdown and guarded install from54baseline, installed verification, launch56 and compare exact native operation results/screenshots. No hard blocker or10/10 claim.

> **Milestone: Connections installed and restart-persistence/UI acceptance passed; operation-read efficiency work next.**
> Installed54/native33 is accepted for the Connections slice. Normal setup exited0 in46.545s (session32509), then installed verification exited0 with2923 comparisons and0 mismatches (session72093). Manifest744943cc28a43f012d299113f45b46e27746d81eeab84473ea979b8394fe57b0,1615files. Qualification:485 UI tests;46 Linux served/import tests, exact repeated external0 due lost original session receipt;6host/51candidate contained checks passed8.395s, external0 with complete cleanup. The Linux original46pass receipt remains preserved.
> 
> Native54 launcher17700 started2026-09-09T03:19:46.4322888Z. Interactive Ready173.613s, no page errors or horizontal overflow, four aborted startup reads and transient Unavailable still present. Welcome screenshot viewed. Native53 QA connection survived the54 restart exactly; actual visible removal was issued ONCE (expected revision1), succeeded at revision2, and restored saved routes to the exact pretest empty list. All four resource counts zero. Cleanup process external0 in7.145s; top/completed screenshots directly viewed and styles/retained removal feedback accepted. Do NOT repeat save or cleanup. No inference issued.
> 
> H09 confirmed duplicate operation reads: isolated54 deterministic repair fixture,10 status reads caused20 agent-graph snapshots,10 paged operation replays plus10 full replays,340 event verifications. Median6.603ms on this small fixture, not an explanation for173s startup. Source55 under development adds one verified operation-history observation shared by status/output receipts, retaining paging/hash/head/suspension checks, bounded reconstruction, uncached event lifetime and permission checks. Regression tests are running;55 is not frozen or installed.
> 
> H06 remains in progress: general provider-key editing, host provider budgets/CLI settings, and native activation of saved routes without a startup override are not closed by this slice. H03/H04/H05/H07/H08/H09/H10 wider gates remain open; coding07 and controlled08 repair passed but Grok-author09 failed by task timeout with no candidate. No hard blocker and no10/10 claim.

> **Checkpoint: saved Connections UI passed; source54 visual/feedback follow-up qualifying.**
> Installed53 passed native startup and the actual Connections save/reopen test: interactive Ready in181.209s, no page errors or horizontal overflow, all four resource counts zero, one QA-only route saved at revision1. Startup override remains active; no model inference was sent. Save was issued once and must not be repeated. Preserve endpoint:qa-connections-20260908-53 until the next restart, then verify its saved state and remove only that QA row.
> 
> Screenshots revealed unstyled default inputs; successful save feedback also disappeared during automatic refresh, and rejected removal feedback could be hidden. Source54 fixes the two UI files using existing control styles and persistent result/error feedback. All485 UI tests and46 Linux serving/import tests passed. Original Linux external session result was lost in context handoff, so a bounded identical frozen-source recheck is capturing an explicit process exit; the original result is retained. Source54 is not installed. Next: contained qualification, idle shutdown, guarded installation/byte verification, normal54 launch, screenshot/persistence/QA-row cleanup acceptance.
> 
> No hard blocker. Native07 coding and controlled08 rejection/repair passed; Grok-author09 timed out before any candidate and is terminal, not to be replayed. Remaining gates include provider settings, recovery/restart/cancellation, archive/context reliability, small contexts, startup/idle performance and portable/native qualification. No10/10 claim.

> **Current checkpoint: installed53 byte-verified; native startup and connection persistence smoke active.**
> Installed53/native33 now verified: normal setup returned0 in47.873s (external session83166), then isolated installed verification2923comparisons/0mismatches (external53437). Source manifest edb09cdcde43b9ec484b119d3593b48b94600aeae69a38deaaa8bf67084ea7a2,1615files. Previous launcher16672 exited and distroStopped before installation; shutdown had all4counts0 and emptydraft. Backup installed53-before retained. Sources51/52 were never installed;52 failed3stale API metadata/count checks, all corrected53 and repeated48checks passed; unchanged206Linux51/88passing52/484UI and6host51contained evidence remains explicitly linked.
> 
> Native53 launch: launcher26636 started2026-09-09T03:01:37.2950713Z, normal codex-grok with EndpointQualification, CDP9229/public10190. Observer68725 running through run_qa_logged.py; page attached at20.416s, no Ready acceptance yet. Do not edit frozen source, reinstall, or issue a new model trial while startup/UI verification is pending. Native coding09 remains terminal failed Grok-author timeout, completion delivered/resources clear, no candidate; never replay09/08/07/06.
> 
> Prepared verify_native53_connections.py save|cleanup. Save has NOT been issued. It will use visible Models > Connections controls to save exactly one inactive QA route endpoint:qa-connections-20260908-53 (lmstudio provider, loopback URL, no credential, synthetic model label,8192context/1capacity/120stimeout). The existing startup pool override keeps this QA route out of active model routing; no inference is issued. Save/reopen screenshot acceptance comes first; then shutdown_native53_persistence.py onlyidle, verify launcher/distroexit, relaunch sameprofile into native-launch-53-restart.json, observe_launch53_restart.py, then cleanup phase verifies exact saved state survived and removes only the QA route. Each phase records an exclusive issuance marker and must never be rerun if issued. Final configurations must equal pretest values, with truthful revision increments and all4counts0.
> 
> Pending: native UI/persistence acceptance, provider-key editor and host provider-budget/CLI settings, H03/H04/H05/H07/H08/H09/H10 broader gates including startup~169s/idle performance, no overall10/10claim. No hard architectural blocker. Continue direct Codex harness work with frequent milestone updates.

> **Current checkpoint: Connections source53 qualified; native installation and GUI acceptance next.**
> Source53 is frozen and qualified, NOT installed yet; accepted installed runtime remains50/native33, launcher16672. Native09 is terminal author task_timeout; failure completion delivered, all4resources0. Never replay09/08/07/06.
> 
> Connections implementation: typed bounded endpoint configuration, durable SQLite revision CAS, atomic receipts, exact old retries without reverting newer settings, one-route update/removal, credential reference/provider/HTTPS-base-URL checks in both pool and direct API routing, corrupt-state rejection without resets, cancelled-save rollback, configured provider budgets, no inference on save, explicit startup-file precedence, and restart-only application without mutating active executors. Manual Models > Connections and mediated models.fleet actions share the same service. UI preserves drafts/controls across refresh and product updates, retains exact uncertain request for Check save, reports overrides and restart state, exposes context/capacity/timeout plus provider/privacy/credential choices, no toasts or background polling. Added served asset entry to prevent a missing imported module/blank model UI. API examples and model-facing guidance now publish exact status/update/remove request shapes; tests execute the examples through the real authority and keep read-only effects denied.
> 
> Evidence: Windows133passed/1POSIX-onlyskip9.33s; fullUI484passed5.979s; Ruff0. Frozen51 has1615files,19-file delta from50,206Linux passed153.99s/helper154.901, external0/session21542, no surviving threads. Frozen52 adds4discovery/examples files and had88passed/3failed23.29s (stale generated API package and explicit example count). Those failures are retained;52 never installed. Source53 regenerates official OpenAPI/manifest and updates count101to104 with required IDs, exactly3-file delta from52.53 repeats every failed52 file plus real endpoint examples/mediated boundaries:48Linux passed1.70s/helper1.84, external0/session20555, no surviving threads. Manifest edb09cdcde43b9ec484b119d3593b48b94600aeae69a38deaaa8bf67084ea7a2. Fixed contained gate53:6host/51candidate passed8.448s, external0, cleanup complete/no limits/no surviving leaves. UI unchanged since484pass. Initial52 QA helper refused existing51 target before any mutation; target typo corrected and failed52 qualification retained. Development variable shadow bug in the new store was corrected before133pass/freeze; no failed candidate installed.
> 
> All QA processes exited. Next: normal idle shutdown, verify launcher16672 exit and distroStopped, guarded install_hardening53.py from baseline50, verify_installed_hardening53.py 53, normal codex-grok EndpointQualification launcher, save launch metadata to native-launch-53.json, observe_launch53.py, then actual native Connections controls/screenshots/save/reload/remove and resource cleanup. Do not modify frozen product/test source. No new model task is active or planned for installation.
> 
> H06 is improved but not fully accepted: native persistence/GUI smoke pending; a general provider-key editor and user controls for host provider budgets/CLI routing are still not supplied by this Connections slice. Existing encrypted credential references are supported. Live Grok-author09 did not prepare a candidate despite correct schemas and remaining-time feedback; review-role07/08 and controlled repair08 remain bounded positive evidence. Broader H01-H10, archive coverage/small contexts, recovery/restart/cancellation, startup~169s/idle performance, nativeC/portable and full app/distro/creative acceptance remain open. No10/10 claim and no hard architectural blocker.

> **Current checkpoint: live09 author timeout audited; source51 credential destination fix tested, not installed.**
> Live09 is terminal BLOCKED with precise reason workload_task_timeout:author on installed50/native33. Request chat-d61c1295-e464-469f-8a56-6921abe82601; main chat-tools-d69342ea5e1cf3ab276507e389d67887; workflow native-coding-20260908-09; round workflow-3f92a019501e08635bce5003b6928055-r0. Grok4.6/xhigh author made four discovery/read turns (18.992,13.578,16.690,42.113s), then took140.724s to return only assess. It timed out in the next provider exchange at the existing300s task budget. Correct schemas and persisted remaining-time feedback were available. Three avoidable repository errors were two overbroad searches exceeding byte limits and a hash lookup for a nonexistent __init__.py. No proposal, candidate preparation, qualification, review or workflow output was saved. Codex reviewer never ran. No retry or replay was issued. Failure completion workflow-completion-6e4740411e29de97948443343c1f8975e07de05a60cfb394dd2643dcba20c4f0 delivered truthfully to Chat; all4H2counts0. Final team03 and audit03 verified143events/51artifacts with no missing operations; Process screenshot shows precise timeout and resources clear. Coding07 and controlled rejection/repair08 remain positive bounded passes, not general10/10 readiness. Grok author role remains unqualified. Do not invent a harness defect or raise limits solely to pass this trial.
> 
> New confirmed H06 issue: saved endpoint credentials were retrieved only by reference, ignoring the vault's recorded provider/base URL in BOTH EndpointModelPool and direct environment API routing. Offline red test reproduced4 mismatched-provider/host/path/HTTP cases, while correct binding passed. Source51 now adds ProviderCredentialAuthority.get_for_endpoint, validating exact provider and saved HTTPS base URL and reading secret in one locked vault transaction; both dynamic-destination API paths use it. No secret appears in rejection messages. Existing fixed-destination get remains unchanged. Follow-up Windows52passed/1POSIX-onlyskip in7.33s covers encrypted reopen, key rotation/deletion, exact binding, both routing paths, and endpoint inference. Original bootstrap fixture accidentally relied on forwarding an OpenRouter key to a worker loopback endpoint; corrected positive fixture now matches saved binding and old mismatches have negative tests. First default pytest temp cleanup failed at Windows pytest-current access; a new bounded QA basetemp avoided unrelated temp cleanup, no deletion performed.
> 
> Source51 NOT frozen/installed; installed50/native33 idle. H06 typed saved endpoint configuration and guided UI remain next, alongside H03/H04/H05/H07/H08/H09/H10 remaining gates. Main09 archive searches reported incomplete coverage, so retained exact H1 audit remains source of failed-trial evidence. Startup still~169s, no hard architectural blocker. Keep reference file current; continue direct Codex harness work. No paid/local model calls or app feature self-building.

> **Current checkpoint: live09 Grok-author role test running; H06 saved connection setup confirmed open.**
> Live09 issued exactly once on installed50/native33; send process exit 0 in 7.494s. Request chat-d61c1295-e464-469f-8a56-6921abe82601, main operation chat-tools-d69342ea5e1cf3ab276507e389d67887, workflow native-coding-20260908-09, round workflow-3f92a019501e08635bce5003b6928055-r0. Main verified configured routes and assigned Grok CLI grok-4.6/xhigh as author (model-route:reviewer) and Codex CLI as independent reviewer (model-route:worker). One isolated candidate, no repairs or promotion. Main audit01 verifies artifact hashes and 5 successful tool calls; team01 shows active workflow, H2 lease/activity/process counts 2/1/1 and cleanup_required 0. Process screenshot directly viewed; workflow audit01 verifies 97 events/38 artifacts with no missing operations. This is RUNNING, not accepted. Never replay09,08,07,06 or shut down while active.
> 
> Two preceding bounded live milestones remain passed: coding07 and controlled rejection/repair08 with delivered completions and all four resource counts zero. Full harness 10/10 remains unproven. No hard architectural blocker. H06 code audit confirms EndpointModelPool loads only through AR_ENDPOINT_MODEL_POOL at startup; generic Settings is durable but does not provide typed saved endpoint routes. ConnectionAuthority concerns UI transport generation/replay, not model connection configuration. Exact pool occupancy already exists. Continue guided durable endpoint configuration using existing governance, plus remaining recovery/restart, archive/small-context, performance and portable/native qualification gates. No source51 product changes yet. Installed50/native33 stays frozen. Startup remains roughly169s.

> **Milestone: live08 automatic rejection, repair, re-review, completion delivery and resource cleanup passed.**
> Live08 full rejection-and-repair cycle PASSED oninstalled50/native33, nooperatorsteering. Initialcandidate candidate-plan-9f87bef29063e9e98d5cd1fc68b28697 qualified6host/55candidate tests, intentionally retainedduplicate-unitdefect, independently rejectedbyGrok review-native-coding-20260908-08-round0-rejected. AR automatically createdround1; secondcandidate candidate-plan-b1e117f60fb69a11348ec35b22fac1d3 fixedduplicates/addedregressions, qualified6host/57candidate tests and receivedGrok approval review-native-coding-20260908-08-repair-approved. Exactly2candidates/1repair, all6nativequalificationlogs/hash/bytes verified, allchecks0/no errors/skips/remainingleaves/limit hits,no promotion/sharedsourceedits. Workflow native-coding-20260908-08 accepted/reviews_accepted after2rounds; completion workflow-completion-118dd0fd1419c58801713234fca4f4b73f6b5a566b9eb69e6655f8091ea12480 delivered, truthfulreportinRockoChat, all4H2counts0. Finalaudit06verified245events80artifacts,external0; Process screenshotdirectlyviewedReviewed/Resourcesclear/Agentresponsesaved. NEVER replay08or07/06/05/04.
> 
> The schema-name fix is live-proven: Grok's underscore-name lookups succeeded in bothreviews; independent authority/evidence validation remainsintact. Reviewerround0 3turns42.676/33.415/52.081s; round1 5turns22.936/16.682/12.121/55.278/72.573s. Codexauthorround0 5turns17.568/47.897/50.714/12.475/24.969s; repair5turns29.752/48.863/56.960/11.886/26.341s. Main made2deniedrole-specificschemalookups beforedelegating, whichwerecorrectvisibilitydenials,notprovider-name failures. Maincanseeexecutedcheckreceipts butnotfinegrainedunittestcounts; independentQAverifiedcountsfromexactlogs. Full10/10isnotestablished bythesecontrolledtoytrials. H07restart/cancellation remainsunprovenlive, H05recovery/H03-H08smallcontexts/archives/H06persistentendpoints/H09performance/H10portable/operator/nativeCqualification remainopen.
> 
> Next: preparefresh09withGrokCLIcodeauthorusingmodel-route:reviewer andCodexCLIindependentreviewerusingmodel-route:worker (explicit supportedroles; do not change installedrouteconfig or restart). Useoneboundednewcandidate toy task,no paid/localmodels,promotionorappfeaturebuild.09NOTissued. InparallelCodexread-onlyauditpersistenttypedconnections; source51hasNOproduct/testedits. Startup50telemetryprobe confirms399MB/203751events andexistingdedupindexes; priorcoldbackup60/120s failures alreadyrecorded, avoidrepeatingwithoutnewreason. No hardarchitecturalblocker.

> **Milestone: live08 rejected the seeded candidate and started automatic repair; schema-name fix works live.**
> Live08 milestone: Grok4.6xhigh independently read both actualfiles andqualification, recorded rejectedcandidate review review-native-coding-20260908-08-round0-rejected for candidate-plan-9f87bef29063e9e98d5cd1fc68b28697 withqualification-faf97b1e8e9dbe8ce4c6d2cca6b34aac, returned validrepairableworkflowfinding, and AR automatically startedround1 workflow-7e945b7a0bbda887d4e97e8833814f85-r1. No operatorsteering. Authorround0completed5turns; reviewer3provider-facingunderscore schema requestsallSUCCEEDEDunderinstalled50discovery3, thenreview_state/bothfiles/review succeeded. Candidate1qualification passedall3checks0despiteintentionalduplicateunitdefect, and reviewcorrectlydidnotacceptpassing incomplete tests. Latestteam03: workflowactive2rounds; round0authorcompleted/reviewfailed acceptance_failed (expectedrejection), round1authorrunning/reviewpending. Exactaudit03external0verified157events52artifacts/no missingops; Process2rounds screenshotdirectlyviewed. Full08 repair acceptance/completion remainspending; do not shutdown/install/reissue or replay.
> 
> Installed50launcher16672 remainsready; mainrequest chat-38ae4ba3-23a4-4107-89ad-59e2a29b1948, mainop chat-tools-c69a542cf612d66e0f51d7118af938a9. No source51 edits. Startup50trace isolates initialaudit telemetrydelivery~7.8-13.1s and laterdurablelog waits~6-13.6s. Read-onlymetadata probeobservability database399339520bytes,lastsequence203751 below1Mcap; dedupqueryusesMULTI-INDEX OR existinguniqueindexes, so no evidenceforrepeatingoldCOUNTappendfix. Still need profileactualslowstep, not replacewithunverifiedcache/asyncworkaround. operation() also readsoperationgraph andoutputs separately; boundedreadoptimization underaudit, notimplemented. UI follow-up: runningrepaironlysaysRunning2rounds; informativeRepairingstate mayhelp, plusManagecopy/depthlabelpreviouslyrecorded. No10/10claim.

> **Current checkpoint: installed50 native acceptance passed; controlled live repair08 active.**
> Installed50/native33 reachedinteractiveReady168.698s, observerexternal0(32804),no pageerrors/1441x901nooverflow, same4abortedreads/transientUnavailable. Welcome screenshot directlyviewed. Supported visibleManage routingrebindforidleRocko passed24.53s/external0(2558): exactpolicy2.8.0/SHA256c5921b107d17e5e0173a3e0ed749428dee8cb5ae4c355a5f20c3e194dcd8e,all4resources0, no modeldispatch; screenshotdirectlyviewed.08preflight01external0 withallreadsvalid/exactpolicy/resourcesclear. Fresh08issuedONCEvisibleChat, max2isolatedcandidates, actualexternal0(92059),10.436s, requestchat-38ae4ba3-23a4-4107-89ad-59e2a29b1948. It is running. DO NOTshutdown/install/reissue/replay08or07/06/05/04. Mainoperation/workflow/capsuleIDs must be verified from actual08audit receipts before teamobservation. Requestedworkflow native-coding-20260908-08. New08observer01started; inspect tool session result. Only Codexauthor/Grok4.6xhighreviewer, no paid/localmodels.
> 
> Controlled08 is a disclosed seeded repair acceptance: candidate1 deliberately sums repeatedunits and omitsduplicate-rejection unittest; reviewer must readactualfiles/qualification, recordcandidate rejection and strictworkflow repairablefinding; author mustautomaticallycreate/qualify candidate2 withduplicate-unitreject/tests; secondindependentreview thencompletionreturn/resourcesclear. At most2newparser08candidate-onlyfiles/candidate,one repair,no sharedsource changes/promotion. It is notyetpassed orblinddefect-detectionproof. Live07 remains fullsingle-roundpass.
> 
> Read-only startup50trace completedexternal0(43412),177filteredlifecycle rows; settingsdeadline errors~142/148s andproduct-stream cancellation retained. Startup/performancecause stillopen. VisualManage follow-up noted: technical header language remains dense, Child capacity card labels maximumdescendantdepth32, and Capabilities0doesnotclearlydistinguishassignedcapabilities fromeffectivepermissions. Log theseUIclarityissues for follow-up; no source51changes during08. Broaderharness10/10, nativeCqualification, workflowidleCPU/intermittentnestedlatency/testcountprojection/appcreativeacceptance remainopen.

> **Current checkpoint: installed50 verified; normal startup active; fresh repair08 not yet issued.**
> Installed50/native33 is verified. Guarded setup50 actualexternal0(82120),45.82s,backupinstalled50-before; isolatedinstalledverificationactualexternal0(85117),2914comparisons/0mismatches,valid generatedmetadata. Exact frozen50manifestSHA0bdd3da603ebc51302b2268558d904a739666c978c4c2683b940171416a05953. Normal native launch50 via tests/browser/launch_native_ui_profile.ps1 -Profile codex-grok -EndpointQualification: Windowslauncher16672,started2026-09-09T01:41:58.7497566Z,CDP9229/public10190. Startup observer32804 active through run_qa_logged.py. No live model task;08NOTissued. Await Ready, directlyviewstartup screenshot, supported idleRocko routingrebindto2.8/SHA256c5921b107d17e5e0173a3e0ed749428dee8cb5ae4c355a5f20c3e194dcd8e, exactpreflight and fresh08once. Prepared helper native_update_hardening50_routing.py --capsule rocko uses visible reviewedManage form; no rebind yet. Never replay07/06/05/04. Source50 unchanged sincequalification; native33 unchanged.
> 
> 50qualification35passedLinux133.07s/helper133.262s,external0,no threads; every failed49 declaration file repeated plus actualdelegatedqualification/review andself-awareness/defaultmodelteams. Frozen49 had295pass/7metadatafailures391.78s/external1/no threads,wasnotinstalled;50diffonly2metadatafiles. All480UI passed5.022s,Windows27correctedrouting/baseline/teamspassed20.64s,contained50 6host/51candidatepassed9.052scompletecleanup/no limits. Live07 previouslypassedfullsingle-roundunattendedcodequalification,independentGrokreview,completiondelivery/resourcesclear. Next08 is disclosedseededrejection/repair,notblinddefect-detectionclaim. Full10/10, nativeCqualification, startup~169s, workflowidleCPU/intermittentnestedlatency, finegrainedtestsummary andbroaderapp/creativeacceptanceremainopen.

> **Current checkpoint: discovery/timeout update qualified; installing50; controlled repair08 next.**
> Source50 qualified: frozen1610files manifestSHA0bdd3da603ebc51302b2268558d904a739666c978c4c2683b940171416a05953, exact2metadata corrections versus49.35Linux tests passed133.07s/helper133.262s, actualexternal0(85220),no threads; repeats every failed49 test file plus default-model team/self-awareness and four real constrained delegated candidate/reviewer integrations, now using provider-facing schema names. Unchanged49 code retained295passingLinux checks;49 itself failed7metadata tests391.78s/external1/no threads and was never installed. All480UI tests passed5.022s/external0 on identicalUI bytes. Windows129pass/7metadatafailures137.59s corrected by27passingtests20.64s;focused16discovery/replay/visibility tests passed4.16s. Contained50 passed6host/51candidate9.052s/external0 with completecleanup/no remainingleaves or limit hits. Ruff0.
> 
> After ALL QA processes exited and live07 already accepted/delivered/resourcesclear, native idle shutdown checked all4counts0,emptydraft,no dialogs, normal UIshutdownexternal0; launcher27620 exited and linbox-Agent_Rocko Stopped. Guarded installation50 nowrunning session82120 from previousinstalled48, backupinstalled50-before. No model task active. After actualsetup0: isolatedinstalled verification, launch via tests/browser/launch_native_ui_profile.ps1 -Profile codex-grok -EndpointQualification, observeReady and screenshots, update ONLY idleRocko routing through supported UI to policy2.8/SHA256c5921b107d17e5e0173a3e0ed749428dee8cb5ae4c355a5f20c3e194dcd8e, preflight08then sendfresh08ONCE. Helper native_coding_trial_08.py is a disclosed seeded rejection/repair fixture, max2isolatedcandidates, oneautomaticrepair, Codexauthor/Grok4.6xhighreviewer, two new parser08toyfiles only, no promotion.08NOTissued. Native33 unchanged. No10/10claim or hardblocker.

> **Current checkpoint: live07 passed; discovery/timeout fixes under qualification, production metadata corrected.**
> The bounded live coding07 cycle remains accepted and delivered on installed48, with all four resource counts clear. Source49 introduced exact, scoped provider-name schema discovery under policy2.8/discovery3, preserving both old catalog hashes, plus precise initiating task-timeout reasons in the workflow and UI. Focused discovery/promotion/replay tests passed16; all480UI tests passed5.022s, external0; Ruff0. Full Windows regressions found129passed/7failures137.59s (external1): I missed updating two checked-in production-truth declarations when advancing the policy. The self-awareness validator correctly rejected that version/hash mismatch. No failed source was installed. Frozen49 Linux regressions are still running (72317), with the same declaration failures observed; retain all results.
> 
> Source50 corrects only config/product/four-donor-behavior-dispositions.json and config/product/harness-library/recursive-phase-dispositions.json to match current policy2.8.0/SHA256c5921b107d17e5e0173a3e0ed749428dee8cb5ae4c355a5f20c3e194dcd8e. Windows routing/basis/inference rerun35453 active. This is a validation failure in my pending change, not a new installed48 runtime failure. Next: finish49 evidence, qualify corrected50 including every failed declaration gate and real delegated candidate/reviewer discovery; install only after passing exact-source qualification, then update idleRocko routing through supported controls and run fresh controlled repair08 once. Do not replay terminal07/06/05/04. No hard architectural blocker; full10/10 remains open.

> **Milestone: live coding07 unattended build, independent review, completion delivery and cleanup passed.**
> Live coding07 PASSED the bounded unattended cycle on installed48/native33: mainCodex delegated, Codexauthor prepared/qualified exactly one isolated unpromoted candidate, Grok4.6xhigh independently read both actualfiles/evidence and recorded candidate review plus valid workflowv2 approval, coordinator accepted/reviews_accepted, completion returned toRocko and savedinChat, all4H2resourcecounts0. No operator steering/repair/no shared-source edits. Candidate candidate-plan-edc7c6844ed9e8628750b64120176e35; workflow native-coding-20260908-07; round workflow-af914a28b434af581d44ae3ed76f5a87-r0; completion workflow-completion-cdfdf7b1ad682f0377c11272646ace02327c4a8f438b73eb7ce65584f675ced9 delivered. Immutable finalaudit03 verified157events/51artifacts with no missingoperations, external0. Exact3qualificationlogs/hash/bytes independently verified,3processes0,6host+60candidate tests including9newparser tests,0failures/errors/skips,complete containmentcleanup/no remainingleaves/no limit hits. Team03 screenshot directlyviewed Reviewed/Resourcesclear/AgentresponsesavedinChat. Never replay07 or terminal06/05/04.
> 
> Grok completed3turns38.739/65.364/89.131s and recovered independently from3schema errors caused by underscore provider-facing names passed to dotted-ID discovery. Evidence simplification48 has one positive real-trial result, not a reliability guarantee. Next directCodex fix: resolve provider-facing schema names using the same exact catalog projection, remain role-scoped/collision-safe, preserve legacy replay identities and promote returned canonicaltoolID. Also improve precise persisted/UI task_timeout reasons. Continue broader unsupervised repair/rejection/recovery/efficiency acceptance; nativeCqualification/startup169s/idleworkflowpolling/intermittentnestedtiming/finegrainedtestsummary remainopen. Installed48 idle; source49 workstarting, notinstalled. Full10/10notclaimed; nohardarchitecturalblocker.

> **Current checkpoint: installed48 UI accepted; live coding07 running; schema-name mismatch under audit.**
> Installed48/native33 live acceptance update: startup reached Ready in169.397s, observerexternal0(6499); native workspace acceptance external0(98900), no page errors/overflow, same first lazy Process controls and selection survived69 observations over35.192s and3 real background product responses. Screenshots directly viewed. Fresh07 was issued ONCE after exactpolicy/currentresourcepreflight, actualsendexternal0. Request chat-3a8c14d9-9194-4a06-9ad5-aa298b4de08b; mainop chat-tools-d30bdcec854eb3360978973eb7772b4b; workflow native-coding-20260908-07; round0 workflow-af914a28b434af581d44ae3ed76f5a87-r0; author/review workloadIDs and capsule suffixes-author/-reviewer confirmed from immutable main receipts. Main delegated successfully and returned. Observer01 external0; team01 external0; audit01 external0 verified112events/37artifacts, no missingoperations. Author completed5 model turns and prepared/qualified candidate-plan-edc7c6844ed9e8628750b64120176e35 (one unpromoted candidate),3 qualificationcommands return0. Individual executed test counts still need exact log audit. Reviewer is running; no final verdict/completion acceptance yet. DO NOT shutdown/install/reissue or replay07/06/05/04 while active.
> 
> New issue observed07: Grok requested tool_schema with provider-facing underscore names application_self_build_review/review_file/review_state; all3 schema lookups failed with tool-not-visible, while direct visible review_state/file calls use those valid provider-facing names. Inspect exact catalog-name resolution before deciding fix. This is a schema-discovery usability/recovery gap; do not broaden permissions. Existing terminal failure reason still obscures task_timeout as missing_or_mismatched_output:review; concise persisted/UI timeout reason is a follow-up. No source49 edits yet, installed48 remains frozen and unchanged. Latest build/UI checks remain passed; full unattended code-review-completion/resources cycle remains pending. No hard architectural blocker and no10/10 claim.

> **Current checkpoint: revision48 installed and verified; native acceptance and fresh07 next.**
> Revision48 qualified and installed; native33 unchanged. Frozen48:182Linux checks passed359.68s/helper359.865s, actualexternal0(32724), no surviving Python threads. Repeats every failed47 boundary plus real constrained legacy/typed delegated candidate qualification and independent review, task authorization and service tests. Contained48:6host/51candidate passed8.54s,external0,complete cleanup/no limit hits.479UI tests passed5.611s (unchanged47UI bytes).46Windows compatibility passed16.30s/4Linux-only skips plus3projection cases1.33s and45service/projection checks63.52s. Ruff0. Frozen1610files manifestSHA70fa08a6b256fc64bc75d4a0cbdc6d686fa9a241decd226daf24f0fe1b36daa0.
> 
> After all QA processes exited, normal visible idle shutdown checked all4counts0/emptydraft/no dialog; launcher16832 exited and linbox-Agent_Rocko was Stopped. Guarded setup48 returned0 in47.979s,actualexternal0(4899),backupinstalled48-before. Installed48 isolated verification2914comparisons/0mismatches, external0(13586),metadata valid. Normal native launch48:Windowslauncher27620,2026-09-09T01:01:56.1956444Z,codex-grok/EndpointQualification,CDP9229/public10190. Startup observer6499 active through run_qa_logged.py. Fresh07 NOT issued; no live model task. Await Ready/screenshot, run verify_native48_workspace.py first (first lazy Process mount across real background updates), current routing/resources preflight, then fresh07 ONCE. Do not overwrite receipts or replay06.
> 
> Installed48 fixes duplicate completion-journal read and shell remount of self-subscribing orchestrator workspaces. Also narrows review_state to exact plan/evaluations/qualification checks/execution log receipts and explicit review_inputs; saved06 response14460to5636bytes while keeping evidence exact. Reviewer schema distinguishes candidate qualification IDs from workflow evidence hashes. Existing H1/H2/H4 ownership, independent review, task-grant and evidence validators remain unchanged. No higher task budget, fallback approval or fabricated verdict. Grok improvement still requires fresh live acceptance.
> 
> Live06 is terminalblocked/missing_or_mismatched_output:review and completion2612f572...delivered; all4counts0,169events/57artifacts verified,team06 screenshot directly viewed. Build milestone passed:one real candidate candidate-plan-9c6373939988597079c4d022046b7426,3qualification commands exit0,6host/61candidate tests including10newparser tests, exact3loghashes checked,source unchanged/no promotion. Grok4.6xhigh read files/state, then repeated evidence/schema discovery and timed out on turn5 after300s; parent1800s budget not expired, no AR context rollover. Neither review nor full unattended coding accepted. Its task budget is a separate mediated-loop default, not established as the configured provider-call timeout. Never replay06/05/04.
> 
> Failed47 never installed:126passed3old public-read fixture failures,external1,no threads;48 corrected count/injection expectations and preserves409rejection on real conflicting refresh. Runtime completion uses the same full projection on one verified snapshot, no cross-request cache. Isolated48 reading reduced to51events/14artifacts versus46 55/16; timing62.410ms versus55.004ms noisy separate samples, no wallclock improvement claim. Startup169s/aborted reads, workflow idle CPU, intermittent nested pause/shutdown latency from45, current-work UI clarity, native C self-build qualification and broader H01-H10/app/creative acceptance remain open. Main06 completion report truthfully identified task_timeout but individual test counts were not exposed in its receipts; fine-grained test evidence/UI reason clarity remains a follow-up. No10/10 claim or hard architectural roadblock.

> **Current checkpoint: review48 and UI fixes under final qualification; next milestone is live independent review.**
> Current installed app46/native33 is idle after terminal06. All4resource counts0, failed independent review reported back to Rocko and saved in Chat. Never replay06 or older requests. Native06 team06 screenshot directly viewed: Needs attention, resources clear, agent response saved. Exact169events/57immutableartifacts audit05 retained. Live candidate preparation and real qualification passed (6host/61candidate including10newparser tests), but Grok4.6xhigh exhausted its300s reviewer task budget on turn5 after repeated schema/catalog discovery; no review was recorded. Parent1800s budget had time remaining; no AR context rollover occurred. This is the remaining unattended coding milestone, not a successful end-to-end self-build.
> 
> Source48 now adds a narrow read-only review_state projection backed by the existing verified candidate journal. It preserves exact candidate plan, evaluations, qualification acceptance/check results, execution returncodes/log identities, and journal hash; adds review_inputs with exact candidate and qualification evidence IDs. It omits duplicate preparation templates and internal resource receipts. Schema/description explicitly distinguishes candidate evidence IDs from workflow evidence_sha256. Existing review authority still checks exact qualification evidence, task ownership and independent reviewer; no default verdict, extra permissions, higher time/turn budget or automatic retry. Actual saved06 response14460to5636bytes (61percent reduction), same qualification/evaluations/plan/checks. This is a usability/efficiency improvement to test against Grok, not a proven causal explanation or solved model failure.
> 
> 48validation:46Windows authorization/service tests passed16.30s with4expected Linux-only delegated skips;3new projection tests passed1.33s proving pending/failed qualification remains pending/failed and no invented review.45Windows service/projection tests passed63.52s after correcting old read-count mocks. Ruff0. Frozen48 has1610files and an exact4-file delta versus failed47: self_build_task_tools, mediated_application_services, task_build_workflow tests, workflow services tests. Linux session32724 repeats every47 test plus real constrained legacy/typed delegated qualification/review, authorization and mediated service suites; currently final tests, no failures reported so far. Contained48 passed6host/51candidate8.54s,external0,complete cleanup/no limit hits. UI unchanged from47:479full tests passed5.611s; initial unsupported Node directory command retained and corrected with explicit test file list.
> 
> 47is unaccepted and never installed:126passed3failed257.93s/helper258.736s, external1,no surviving threads; failures were old public-read counting/injection assumptions. Source48 corrects these while preserving409conflict rejection and immutable saved-state checks. It retains47 duplicate completion-journal read removal and lazy-mount UI notification fix. Isolated48 idle fixture now51read_stream events/14artifact reads vs46 55/16; walltime62.410ms vs55.004ms in separate noisy samples, so no wall-clock speed improvement claimed. Larger terminal polling cost remains open.
> 
> Prepared install_hardening48/shutdown_for48/verify_installed_hardening48/observe_launch48, verify_native48_workspace (35s controls-identity check across actual product refresh), fresh07 send/preflight/audit/UI helpers. Nothing installed or issued yet. After complete Linux external0: record exact hashes, normal idle shutdown only after ALL QA processes exit, launcher16832 exit/distroStopped, guarded setup from acceptedinstalled46,2914hash comparisons, normal48launch, visual/native mount acceptance, current-route preflight, fresh07 ONCE. Keep failed47/06 evidence. Startup169s, workflow polling CPU, intermittent nested pause/shutdown latency, broader UI/H01-H10/native C/app/creative gates remain open. No10/10 claim or hard architectural roadblock.

> **Current checkpoint: live06 built and tested, review timed out; direct48 follow-up, September8 local.**
> Installed46/native33 remains running. Live06 is now terminal blocked/missing_or_mismatched_output:review, completion workflow-completion-2612f5724d19fb7764751201ab3ba2790d10c932fc141901af7b591b4185801c delivered to Rocko, all four resource counts0 in terminal05 observation. Main request chat-7f4878d0-4201-4ae3-8f8f-d4c84652be88 and workflow native-coding-20260908-06 must never be replayed. Exact final audit05 verifies169events/57immutableartifacts; team06 UI captured for final visual inspection. Full unattended coding has NOT passed.
> 
> Milestone verified live: Codex author used typed assess/propose/prepare/qualify without intervention and created candidate-plan-9c6373939988597079c4d022046b7426, two new parser06 toy files only. Candidate plan073791c741cf51badeed3ce0ac3f2e36acafccf1becdf5adcd7d60a61a46b68d, manifest2d2b566ef40a4d5cec6df1487e78bbec97d7f9bcda4fff18663e0ebc656413bc. Three qualification commands passed; auditor verifies exact3log hashes/bytes/exit0 and no unused provider/GPU reservations. Contained evaluator executed6host+61candidate tests including10new parser tests, no failures/skips/leaves/limit hits. Qualification accepted but candidate independent review absent; no promotion and source unchanged. Qualification audit initially selected repeated qualification_outcome copies from state reads, then correctly filtered the exact qualify tool receipt by prepared_event_hash; QA-only correction, no replay.
> 
> New review blocker: Grok4.6xhigh read actual code files and state, then spent successive turns rediscovering review schema/catalog. Its4completed model turns took33.139/10.439/94.149/131.186s, with repeated review/evidence catalog queries in turns3/4; turn5 stopped at exact300s task deadline. Overall workflow allowance1800s had not expired (parent deadline1788915587409791211, reviewer deadline1788914320804692830). No AR context_rollover events occurred. No candidate review tool was called and no workflow verdict produced. Terminal failure safely delivered; no fabricated success or retry after exhausted task budget. Review state currently exposes the full large H4 journal; investigate a narrow, explicit evidence/qualification projection and clearer exact review inputs without increasing budgets or bypassing independent review. No review-contract fix implemented yet.
> 
> Direct47 reproduced two issues: completion_material read the same journal twice; first lazy-mounted orchestrator workspace was remounted by shell product notifications despite owning an in-place product subscription. Fixes retain full projection checks and acknowledge already-handled UI notifications. Red completion2fail/2pass10.341s then39Windowspass79.928s. Actual lazy-shell integration red12pass1fail then115focusedUIpass and479fullUIpass5.611s. Native team01 screenshot directly showed the transient loading panel; team04 screenshot showed current running workflow. Generic full UI invocation initially passed a directory unsupported by Node; corrected explicit test-file inventory, retained failure, no product defect. Contained47 passed6host/51candidate9.947s clean.
> 
> Frozen47 FAILED and must not be installed:126passed3failed257.93s/helper258.736s, external1 (59193), no remaining Python threads. All3failures are service fixtures coupled to the old extra public read; third injection returned real data at the new second read, so did not inject its intended conflict. Source48 updates only those fixtures to count actual public reads and inject the inconsistent refresh at the second call.45Windows service/projection tests now pass63.52s, external0 (15183), including409conflict rejection and unchanged saved state. Need repeat full frozen47 scope on48 and contain before normal installation. Installed46 remains accepted throughout.47 full manifest1610files; source48 adds one test-file delta so far.
> 
> Open milestones: live independent review+completion accepted without intervention; startup169.173s/transient connection reads; workflow idle CPU and intermittent nested pause/shutdown latency retained from45; UI current-work findability/feedback and native acceptance of47fix; native C self-build qualification; broader H01-H10/app/creative gates. No10/10 claim, no architectural roadblock or precarious workaround. Codex directly builds the harness; AR only runs bounded isolated acceptance trials.

> **Current checkpoint: native46 running; fresh06 active; direct47 under test, September8 local.**
> Installed46/native33 is running. Startup observer48554 exited0: interactive Ready169.173s, no page exceptions,1441x901/no horizontal overflow. Welcome screenshot directly viewed. Four aborted settings/product-state reads and transient Unavailable remain; startup is not fixed. Launcher16832. Independent installed verification2914comparisons/0mismatches, Linux212passed and contained6host/51passed remain accepted.
> 
> Fresh06 issued ONCE through visible native Chat: request chat-7f4878d0-4201-4ae3-8f8f-d4c84652be88, main operation chat-tools-5f132177b23e145dce7317fb0cd060a5, workflow native-coding-20260908-06. Exact main audit01 verifies current Codex author native-coding-20260908-06-author, Grok reviewer native-coding-20260908-06-reviewer, workload IDs author/review, existing workflow time allowance, max1repair/max2isolated candidates and no task list. Only two new parser06 toy files, unpromoted. No paid/local models or application construction. Current task is active: do not shutdown, install, issue a duplicate or replay terminal05/04. Follow exact receipts through author preparation/qualification, actual code review, verdict, completion delivery and cleanup.
> 
> Preflight01 JSON was fully saved and current with all4ownership counts0, but PowerShell stderr redirection reported a Node deprecation warning as NativeCommandError/outer1. New QA-only run_qa_logged.py preserves the actual child exit in an exclusive receipt and merges child output outside PowerShell. Read-only preflight02 and send both external0; exact current policy bf4e8ecf94420c5de9aeaec6056ee6a007ebe9b1924553b9f0bbedbe608756c8 and no read errors. Do not treat the QA stderr issue as a product failure.
> 
> New47 efficiency finding: _completion_material loaded journal.snapshot solely for workflow_id, then controller.read loaded and verified the same journal again. New deterministic tests reproduce2duplicate-read failures/2cleanup guards pass10.341s. Windows pytest also emitted an unrelated old pytest-current temporary-directory cleanup permission error; green run uses a unique explicit QA basetemp. Direct47 change calls the existing complete controller projection on the already verified snapshot; all original operation/output/descendant/resource checks remain, with no cross-request cache or timeout increase. Ruff0, broader Windows workflow/runtime/pre-run-cancel qualification35426 active. Source47 is not installed or qualified yet; live06 runs exact installed46.
> 
> Remaining open: full live unattended coding acceptance, startup/audit contention, workflow idle CPU, intermittent nested waiting_parent/shutdown latency retained from failed45, UI current-work findability/remount/feedback, native C self-build qualification and broader H01-H10/app/creative gates. No10/10 claim and no architectural roadblock. All new issues continue in the master scorecard.

> **Current checkpoint: revision46 installed and verified; fresh06 pending, September8 local.**
> Revision46 qualified: 212 frozen Linux checks passed435.00s (helper435.232s), actual external0, no surviving Python threads; 6host/51contained checks passed9.698s, external0 and clean. Windows CLI/resource33passed5.26s and Ruff0. Frozen1610files manifest4f4a4e7900ef6188a7281c9a1a66a3071dd2a101ffff3cfb5bb3cefea6d57862. This repeats the full failed45 scope, including the nested waiting_parent timing case. Failed45 was never installed; its intermittent latency remains open despite isolated and full46 passing reruns.
> 
> Normal idle shutdown confirmed all four ownership counts0, empty draft, launcher24028 exited and distroStopped. Install46 receipt records setup returncode0 in46.907s; original outer session44124 no longer available after compaction, so do not invent its external result. Independent post-install verification returned external0 (52777), 2914 comparisons, zero mismatches, isolated installed imports and valid generated metadata. Native host33 unchanged. Normal launch46 started2026-09-09T00:23:32.5712155Z, Windows launcher16832, codex-grok/EndpointQualification, CDP9229/public10190. Startup observer48554 active; fresh06 NOT issued yet. No live model task. Await interactive Ready, inspect screenshot, verify current routes/resources and issue06 once.
> 
> The actual production serve path now derives offline H4 resources through the same host_self_build_resources helper as the fabric fallback, preserving CPU/RAM/process/disk and explicit custom vectors while omitting unused inference capacity. This corrects the override missed by44. Live05 remains terminal blocked/review_blocked:harness, completion delivered,143events/46artifacts verified and all four resource counts0. Never replay05 or earlier trials. No candidate or executed qualification resulted from05. Grok4.6xhigh correctly rejected missing evidence.
> 
> Remaining open: complete live unsupervised coding acceptance, startup around170s, workflow idle CPU (installed44 measured16.45percent of one core), intermittent workflow/child shutdown latency, current-work UI findability/remount/feedback, native C self-build qualification and broader H01-H10/app/creative gates. Scheduler improvement measured0.30percent versus earlier34.8percent in separate samples. Revision46 also removes duplicate latest-round projection reads without a cross-request cache. No10/10 claim or hard architectural roadblock. Codex directly builds the harness; AR trials use isolated unpromoted toy candidates only.

> **Current checkpoint: installed44 idle; serve46 qualifying;05 terminal, September 8.**
> Installed44/native33 remains running and idle; no live model task. Historical05 is terminalblocked/review_blocked:harness and completion delivered; all four H2 counts0. Exact final05 audit143events/46immutable artifacts verified. Author failed preparation without candidate/tests; Grok4.6xhigh correctly rejected,3turns36.148/30.340/58.569s, including one nonexistent candidate-list schema lookup. Never replay05,04 or older terminal tasks.
> 
> Direct46 fixes the missed production serve resource override: production_self_build.host_self_build_resources retains CPU/RAM/process/disk and omits unused inference provider/GPU/network allocations; both cli.py serve and the fabric fallback now call it. Caller-supplied custom qualification vectors remain unchanged. Actual main(serve) wiring regression initially encountered incoherent old mocks when enabling H2; retained red throughv7 as QA setup failures. Finalv8 stops intentionally at the fabric construction boundary and reproduces the actual wrong vector. Entire CLI+resource suite33passed5.26s,external0,ruff0 after fix. Frozen46 has1610files, four-file delta vs45 (cli,production_self_build,orchestrator_fabric,test_cli), source manifestcandidate-source-46.json. Qualification session9815 repeats every45 test plus CLI/resource/delegated/H4/cancellation,15files. Contained46 session2376 pending.
> 
> Failed45 was never installed:171passed1failed355.11s/helper358.987s,actualexternal1,no threads at pytest return. Retained nested45-failure-audit.json verifies55 fixtureevents: child model completed3.438s, verifying18.968s, completed35.032s, reviewer admitted45.836s/started52.262s, cancellation52.581s; child completed cancellation54.37s. Failure occurred waiting for waiting_parent before the intended missing-prompt mutation. Isolated exact frozen45 recheck passed8.78s/helper8.994s,external0,no threads; no test timeout increase or waiver. Long pause/shutdown delay remains an open stress/performance concern; full46 repeats this boundary.
> 
> UI05 inspection corrected a QA assumption: new workflow was on the second page; bounded visible Next page navigation succeeds, screenshot team-03 directly viewed, Needs attention/resources clear/Chat result delivered. The earlier empty/detached selector timeout is retained; current-work findability, slow refresh and remount follow-ups remain. Source46 includes uninstalled45 single-read workflow projection (55Windows checks passed), no cross-request cache. Installed44 scheduler CPU improvement verified0.3percent one core vs earlier34.8percent; workflow idle16.45percent and startup169.796s remain open. Prepared install_hardening46/shutdown_for46/verify_installed_hardening46/observe_launch46 and fresh06 helpers; NO46install or06dispatch yet. Qualify fully, then normal idle shutdown/launcher24028exit/distroStopped, setup from installed44, installed hashes, normal launch/profile/current routing preflight, and fresh06 once. No10/10claim or hard architectural roadblock; broader H01-H10/native C/app/creative gates remain open.

> **Latest blockers, live05 and qualification45:** Live05 again failed H4 preparation with insufficient_resources. Exact rejection log-823a1aaa28914581b665602e85805446 still requests a Codex slot. Source audit found cli.py serve explicitly passes composition.resource_configuration.phase_resources[worker], bypassing the fallback fixed44. My previous change missed this second production composition path; the live issue is OPEN. Unify auto-derived host resource conversion and test actual serve wiring. Live05 terminal blocked/review_blocked:harness, completion delivered, all four counts0; never replay. Grok reviewer correctly rejected absent candidate/tests. No candidate qualification passed. Native Process selector failed30s while empty/detached; later snapshot shows first page populated with15 older workflows and Next page, so05 was not on the first page. QA must navigate pagination; slow/replaced selector and missing current-work navigation remain UI follow-ups. Frozen45 FAILED:171passed/1failed355.11s/helper358.987s, external1, no Python threads at pytest return. Failure in test_missing_saved_prompt_blocks_delivery_without_replaying_launch occurs earlier in _pause_after_launch waiting for child waiting_parent10s, then stop saw1thread after10s; retain fixture and diagnose, do not install45. Contained45 passed6host/51candidate9.469s clean. New actual serve regression fixture is being made coherent with enabled broker/containment/component composition; intermediate QA setup failures retained.

> **Current checkpoint: installed44 accepted; fresh05 live; projection45 qualifying, September 8.**
> Installed44/native33 is accepted for the offline-build resource allocation and scheduler idle fixes: 127 frozen Linux checks passed366.29s (helper367.881s), actual external0, no Python threads; 6host/51contained passed39.05s, clean/no limits. Normal setup47.94s external0, backupinstalled44-before, frozen1609files manifestSHA c8a7f37b001f431d32885a8d42fa43a40ae01e44f73b9dc7f70e22f03577ab4d; isolated installed verification2914comparisons0mismatch. Native host33 unchanged. Launch44 PID24028 at2026-09-08T23:38:53.4228847Z, LinuxPID182, codex-grok/EndpointQualification, CDP9229/public10190. Ready169.796s, no page exceptions, four aborted reads and transientUnavailable; startup remains open. Welcome screenshot directly viewed,1441x901/nooverflow.
> 
> Measured native44 idle thread sample20.002s: scheduler0.30percent of one core (previous native41 sample34.8percent); workflowdispatcher16.45percent, completiondelivery0.65percent. Samples are separate windows; native44 included read-only preflight. This verifies a major scheduler improvement, not a zero-idle-CPU claim. Remaining workflow poll work is confirmed by isolated profile45: at least85 old read_stream events,17 artifact rereads, latest operation reconstructed twice per projection.
> 
> Fresh trial05 issued ONCE: request chat-6785eb1f-0e4d-4b32-af38-17bd3aaf1036, main operation chat-tools-24cb9d4cddad6b19f7e32c7b749ab25e, workflow native-coding-20260908-05/run native-coding-20260908-05-run. Main chose native-coding-20260908-05-author (Codex default) and native-coding-20260908-05-reviewer (Grok4.6 xhigh), workload IDs author/review, existing1800s default and max2isolatedcandidates. Separate parser05 toy files only. Exact main audit confirms five successful tools/five model turns. No promotion or application construction. Currently live; never duplicate send or shutdown/install during active ownership. Historical04 remains blocked, delivered and never replayed.
> 
> Uninstalled45 direct fix: reuse the latest operation already read in a workflow projection; retain the same explicit owner/operation identity validation. No cross-request cache. Red2failed/2passed25.02s, then55passed127.94s, actualexternal0, ruff0. Broader frozen45 workflow/runtime/API/review/nesting/completion qualification is active. New issues and evidence remain recorded: resource double reservation fixed44, repeated scheduler history fixed44, duplicate projection under qualification45; startup/audit contention, terminal polling, periodic composer disappearance/ongoing-work feedback, reviewer unnecessary discovery, native C self-build gate and broader H01-H10 remain open. No10/10 claim and no hard architectural roadblock.

> **Current checkpoint: coding04 stopped cleanly; direct resource and idle fixes qualifying, September 8.**
> Installed Python/UI43/native33 remains the accepted app. Fresh coding04 is terminal blocked (`review_blocked:harness`), completion delivered to main Chat, all four resource/process counts zero. Request chat-2a9e517c-caac-40c2-bd79-ba4e9cba6e0b and workflow native-coding-20260908-04 must never be replayed. Exact audit verified 145 events and 46 immutable artifacts. Codex author correctly used typed assess/propose/prepare and task approval, then truthfully reported preparation failure/no candidate/no tests. Grok4.6 xhigh independently rejected missing candidate/qualification evidence; three reviewer turns, including two unavailable guessed candidate-list schema lookups. This is failed coding acceptance, not model fabrication or a completed self-build. Process screenshot team-03 directly viewed: Needs attention, resources clear, saved Chat response; raw reason text remains a usability issue.
> 
> New H02/H07 issue CONFIRMED: default H4 qualification_resources inherited the inference worker vector. Exact rejection log-56b00c6fe9bd48138ba4502a90a9acea requested an extra openai.codex-cli slot for an offline build while author held the only batch slot (total2, interactive reserve1). Host capacity was available. resource44-red reproduced insufficient_resources (1 failed/1 passed,7.82s,external1). Direct fix derives host-only default allocations while retaining CPU/RAM/process/disk limits and explicit custom qualification vectors. resource44-green:18 passed9.15s,external0. Real delegated integration fixtures now exercise constrained provider/GPU capacity and the production default instead of overriding qualification resources; Linux execution pending.
> 
> Uninstalled candidate44 also retains an incremental verified scheduler projection across idle ticks. idle44 initial2 red12.14s, then16 green9.05s. New multi-owner/head-change/partial-tail regressions pending. It no longer repeatedly decodes unchanged shared event history; no installed CPU improvement claimed. Workflow dispatcher still repeatedly reconstructs terminal history (previous measured25.85percent one core); scheduler measured34.8percent. Startup169.668s, transient aborted reads, duplicate graph refresh, periodic composer disappearance, ongoing-work feedback, reviewer unnecessary discovery, native C self-build qualification and broader H01-H10 acceptance remain open. No10/10 claim; no hard architectural roadblock. No paid/local model calls, promotion or old request replay.

> **Current checkpoint: installed43 accepted; fresh coding04 is live, September 8.**
> Installed43/native33 accepted for typed author fix. 143 frozen Linuxpassed298.82s(helper299.012s),actualexternal0,no threads;17Windows authorizationpassed52.86s and6host/51containedpassed10.652s clean. Inherits exact unchanged42/41/full40 coverage;failed42 was never installed. Normal visible idle shutdown checked all4resources0/emptydraft and launcher20124 exit/distroStopped before setup;setup61.744s external0,backupinstalled43-before,manifestSHA4a645423187eb5ec21a8629e8bd838510915064f6eac6a4fe7e4ce08902b8634. Isolated installed verification2914comparisons0mismatch,external0;nativehost33 unchanged. Launch43 profilecodex-grok/EndpointQualification PID7496 at2026-09-08T22:59:55.2230029Z,CDP9229/public10190. Ready169.668s,no pageerrors,4abortedreads,transientUnavailable;Welcome screenshot directly viewed,1441x901/nooverflow/62capsulesreported. Mainrocko checked idle rebind from7f0f84b3a7c4c7b0de80b031a4d652b643a096e6be98275f3cb2fd43fb198442 to policy2.7.0 SHA bf4e8ecf94420c5de9aeaec6056ee6a007ebe9b1924553b9f0bbedbe608756c8;rebindexternal0. Fresh04 preflight all4counts0/currentexactrouting/no readerrors. Issued04 ONCE chat-2a9e517c-caac-40c2-bd79-ba4e9cba6e0b operation chat-tools-537abc5546f952b0e687498b4ce203a3 withmax2isolatedcandidates,typedactions,existingdefaultworkflowtimeallowance,Codexauthor/Grokxhighreviewer;separateparser04toyfiles,unpromoted. Currently live;observer01session52964 maystillrun. Do not shutdown or duplicate send;audit exact04 IDs/receipts and follow dynamically chosen workflow ID from actual tool output. No04 candidate/test/review pass claim yet. Source repo has one new unqualified CPU regression file test_schedule_idle_efficiency.py,2expectedfailures12.14s(external1):stable dispatcher rereads verified history and fabric recreatesprojectionperidle tick. No CPUproductfix implemented yet. Measured native41 schedule34.8percent/workflow25.85percent onecore atidle;source scan paths confirmed. Need ordinary bounded incremental verified projection/reuse,retainrestart/ambiguouseffect handling. Startup170s,CPU,duplicategraph/ongoing-workUI,selectpolish,nativeC qualification/broader readiness remainopen. Continue directCodexharnesswork;no10/10claim. Setup regenerates egg-info metadata;nextfreeze accountforgeneratedSOURCEchanges explicitly.

> **Current checkpoint: typed43 repair qualifying; native41 remains installed, September 8.**
> Installed41/native33 remains the accepted running app;43 is qualifying and is not installed. Frozen42 finished455passed/1failed552.92s(helper553.71s),1607files,no Python threads at pytest return;actual external1 observedsession88055 after delayed process exit. Failure was the new typed/granted delegated build: immutable nested MappingProxy proposal rejected by dict-only task authorization before preparation. Retained typed42-failure-audit.json; a frozen nested mapping regression also failed on Windows before the fix.43 uses the existing mediated-tool canonical JSON conversion at the typed task boundary, exactly like the service bridge; no ownership/budget/approval relaxation. Windows17authorizationpassed52.86s,actual0,ruff0.43 frozen two-file delta vs42 (task_build_authorization.py plus its regression),1607files,8affected Linux files running session86587. The four real delegated legacy/typed granted/denied cases passed early, including typed author6/reviewer5turns, actual fixed qualification and independent code review; await full process completion.43contained6host/51candidate passed10.652s,1044files,actual external0/session35137, clean/no limits. Inherits42 exact unchanged455passing coverage and accepted41/full40; failed42 never installed. New precise idle CPU evidence: /proc named-thread sample20.002s on native41 attributed34.8percent onecore to schedule dispatch,25.85percent to workflow dispatch,1.1percent completion delivery; main thread0. Earlier30sprocess sample50.33percent,RSS192106496 stable. Snapshot samples differ in time and should not be summed. Source confirms schedule dispatcher is recreated each tick and reconstructs full shared dispatch event history; workflow recovery repeatedly reads terminal journals/configs. Preserve integrity/restart/recovery while reducing repeated work; changes not implemented yet. Observer-only profiling module unavailable, no package installed; /proc reads provided attribution. Native03 remains terminalblocked with failed workflow_deadline completion, all4resourcesclear; no candidate/models retried. Prepared install_hardening43.py guarded by final43external0/frozenmanifest/contained and installed41preimages, shutdown_for43, verify_installed_hardening43, observe_launch43, rebind_native43. Prepared fresh04 helpers, not issued; separate parser04toyfiles, typedactions, existing default workflow deadline, max2candidates, Codexauthor/Grokxhighreviewer, no promotion. After43qualification: normal idle visible shutdown, wait launcher20124 exit AND distroStopped to avoid shutdown/setup race, setup, hashverification, normal codex-grok launch/CDP9229/public10190, observeReady/screenshot, idle policy2.7rebind, then fresh04once/read-onlyaudit. Startup140s, idle CPU, duplicate graph refresh/ongoing-work UI, native C gate and broader readiness remainopen. No10/10 claim or hard architectural blocker.

> Installed31/launch31 accepted for this scoped change: host-computed candidate proposal content hashes before the approval seal, early preimage validation, distinct durable workflow deadlines in mediated/direct notifications and clear UI explanation. No retry, authority or budget increase.604 frozen Linux checks passed320.01s, actual process exit0/no threads;94 final Windows deadline/fabric/runtime checks passed48.47s and4 recovery checks passed11.52s.478 UI checks across45files passed;6host/51contained passed9.595s;2837 installed comparisons match1556 frozen files. Native contract read equals the generated schema, Rocko Chat is Ready with empty composer, no dialog/overflow and all4resource counts0; screenshot native31-idle.png directly viewed. Historical coding02 cancellation remains unchanged and is never replayed. Native31 startup is still slow: interactive182.618s, backend listener116.448s/guardian-ready117.650s, fabric33.725s. Browser repeatedly failed before listener readiness and recovered about57s after backend ready; no page exceptions. This is an open startup readiness issue. Actual coding02 deadline evidence is now independently verified:159 canonical events/47 immutable artifacts; round0 plus600s expired259.078ms before the failed model event. Candidate save/test execution and full unattended coding remain open. No10/10 claim.

> **Typed author42 qualifying; measured idle CPU follow-up, September 8.**
> Candidate42 typed author update is frozen and qualifying, not installed. New typed assess/propose/prepare projections retain the legacy author tool; the host fixes typed propose to its calling capsule, grant checks independently verify ownership and reject overrides, and exact proposal preparation remains hash-bound. Reuses the real closed H4 plan schema; nested schema depth is explicitly bounded at7 to include the existing5-level plan inside proposal/arguments (depth8 still rejects), arrays retain64-item model limit. Default routing2.7.0 SHA bf4e8ecf94420c5de9aeaec6056ee6a007ebe9b1924553b9f0bbedbe608756c8; existing sessions need checked idle rebind after installation. Role/skill instructions prefer exact typed contracts and batched disclosure. Retained tests: initial6red/1pass missing typed tools; firstimplementation13fails at unsupported512 array bound, corrected to existing64;13passed; compatibility61passed/2stale version assertions, followed by corrected27passed. Ruff passed. Frozen42 manifest1607files and17-file delta;23 affected Linux files run via qualify_author42.py, exec session88055; at least1failure observed so DO NOT INSTALL. Both legacy/typed delegated real candidate paths included. Contained42 6host/51candidate passed11.053s,1044files,actual external0/session58445, no limit hits or leftovers. Live03 is terminal blocked; notification delivery also terminalfailed/workflow_deadline under model-selected200s; all4broker counts0. No candidate/qualification/Grok review from live03, never replay it. Final team audit120events/42immutable artifacts verified, Process screenshot directly viewed and chat failure visible. New measured efficiency concern: native41 idle process PID175 used50.33percent of one CPU core over30s, RSS192106496 unchanged; separate QA ran concurrently. Passive browser sample saw5chat_activity and3each product/state and supplemental responses. This does not yet prove CPU causation; trace before changing polling/caches. Existing startup140.175s/4aborts, ongoing-work feedback ambiguity, duplicate graph refresh, grey candidate select polish, native C qualification and broader readiness remain open. Next diagnose42 failure, correct and qualify coherent successor, then install/rebind and fresh isolated CLI trial; continue direct Codex harness construction. No10/10 claim.


> **Installed41 accepted; live03 exposed author interface gaps, September 8.**
> Installed Python/UI41 accepted: 2914 hash comparisons match, native host33 unchanged; Ready in 140.175s with 4 aborted reads and no page exceptions. Main rocko explicitly rebound while idle to policy2.6.0 SHA7f0f84b3a7c4c7b0de80b031a4d652b643a096e6be98275f3cb2fd43fb198442. Native build controls passed: default off, choices1..8, unsent draft and selected limit survive navigation, no overflow; expanded/restored screenshots directly viewed. Live coding03 issued ONCE request chat-55b34dfb-ef73-4fa1-a1b5-13951cdbe5b1, chat operation chat-tools-c4301b4e3547d2ca743d1dfba3d46521, grant max2. Main created Codex author and Grok reviewer, workflow native-coding-20260908-03/run native-coding-20260908-03-run, round workflow-084aaa133cf68485ebe6421e6862a1c3-r0. Workflow terminal blocked, author executor_error:MediatedToolPermissionDenied; no candidate created or qualification/review executed. Main assignment incorrectly instructed proposer rocko instead of calling sub-orchestrator. Author opaque payload_json schema forced five initial discovery/source-inspection turns before assess/propose. Author proposal names rocko and was rejected before effect preparation; exact immutable evidence confirms this. 120 events/42 referenced artifacts verified at first team audit; completion delivery workflow-completion-1d972e69290fcd9ead8643228f4c498f73f92ac253d90047398d7ab298990007 still delivering at snapshot01. Never replay03 or historical tasks. New42 priority: expose exact typed author action fields and unambiguous host-bound calling identity, preserve ownership/grant/independent review checks; add regressions before next live trial. UI response-complete after delegation can look idle while workflow runs; verify/link ongoing work feedback. Candidate select native grey styling is minor polish. Startup140s/aborts, duplicate graph refresh, native C qualification and broader readiness remain open. No10/10 or full unattended coding pass claim. Continue directly with harness fixes, no app-feature build.


> **Qualified41 installed; native startup under observation, September 8.**
> Candidate41 qualified and installed through normal setup.92 affected Linux tests passed177.65s (helper177.85s),actual external0,no threads,1606 frozen files;inherits exact unchanged full40 1266passed/1optional OpenAI-client skip.41contained6host/51candidate passed10.001s,cleanup complete. First install invocation exited1 during backup when normal native shutdown was still terminating WSL:no setup log/receipt existed,so setup had not begun. Preserved installed41-before and install41-attempt1-interrupted.json. Confirmed launcher23744 exited and distroStopped before retry. install_hardening41_v2.py retained all frozen/qualification/accepted34preimage guards; normal setup completed44.268s,actual external0,backup installed41-v2-before. Post-install isolated verification completed2914 comparisons,0mismatches,normal generated-metadata checks passed. Frozen41 manifestSHA03138381ba7e87a1f15f7a3e37a29d3f9a50982fd4cc2259f109b9959489e8b3. Native host remains accepted33; Python/UI41 installed but native acceptance pending. App launched profilecodex-grok/EndpointQualification via normal launcher20124 at2026-09-08T22:12:06Z; CDP9229/public10190; observe_launch41.py is running. No coding03 request issued. Next:observe Ready/external completion, view screenshot, run rebind_native41.py (main idle policy2.6), qualify_native_build_controls41.py (actual choices/defaultoff/draft retained across navigation then cleared, screenshots), then native_coding_trial_03.py preflight/send once/observe and read-only audit. Keep previous terminal tasks closed. No autonomous AR promotion claim and no10/10 claim. Startup/duplicate refresh/native C and broader live readiness gates remain open.


> **Full40 passed; final41 affected qualification running, September 8.**
> Frozen40 fully qualified:1266 Linux passed/1 optional missing OpenAI-client skip,760.23s (helper760.381s),actual external0,no surviving Python threads,1605 files. All three39 failures closed; real delegated candidate, code reads, fixed tests, independent review, no-grant denial, exact terminal replay and clean resources passed. Early40 focused26 passed76.62s and 40contained6host/51candidate passed8.942s. Candidate41 final seven-file delta now frozen1606 files at /tmp/ar-harness-hardening-20260907-41:three review path interfaces aligned4096, generated schema/manifest, correct host-only self-build scope spelling, and new three-surface regressions.40 affected Windows checks passed9.79s;ruff passed.41 affected Linux suite is running against verified40 baseline, deliberately inheriting unchanged full40 coverage. 41contained6host/51candidate passed10.001s,1044files,actual external0,complete cleanup,no limits hit. No native install yet;installed34/native33 remains accepted. Prepared guarded install_hardening41.py/shutdown_for41.py/observe_launch41.py plus rebind_native41.py and qualify_native_build_controls41.py; all not executed. Fresh native_coding_trial_03.py and auditor are prepared, not issued; requires installed41 verification. Planned grant max2, one Codex author/sub-orchestrator, separate configured Grok reviewer, real toy duration parser and tests only in candidate; no promotion or historical replay. Next:wait41 external0, record receipt, normal idle shutdown/setup, installed-hash verification, launch/profilecodex-grok, idle main policy rebind2.6.0, native UI controls/screenshots, fresh liveCLI trial. Do not use superseded39/40 installers. No hard roadblock or10/10 claim. Broader readiness gates remain.


> **40 focused recovery passed;41 review-path alignment, September 8.**
> Frozen40 full Linux run remains active; no failures observed so far. Early exact frozen40 26 focused checks passed76.62s(helper76.789s,actual external0,no threads), covering all39 failures, bounded journal reads and the real delegated candidate with batched source reads and independent review.40contained6host/51candidate passed8.942s,1044files,complete cleanup and no limits hit. During final interface audit, new41 mismatch confirmed:preparation accepts 4096-character paths but review_file, public API and generated candidate_file schema limited them to512. Red-v2 retained3 actual failures across model/schema/API; initial red API fixture had an incorrect scope spelling and was corrected first. All three bounds now match4096; normal generated contract package updated.40 affected Windows checks passed9.79s. The same scope spelling was corrected in task-authority host-only lineage context to self-build:manage; that context is not dispatched to the public API, and ownership checks remain unchanged. 41 working follow-up is not frozen/qualified/installed. Plan:after40 full external0, freeze 41 exact small delta and qualify affected contracts, grant boundaries, real chat/delegated builds and containment against verified40 baseline; do not needlessly rerun unrelated tests. Installation40 helpers are superseded by upcoming41 helpers because working source changed. No native shutdown/install or live model request this continuation. Installed34/native33 remains accepted; coding03 still only prepared, never issued. Finish native controls/policy rebind and fresh liveCLI acceptance after41. No hard roadblock or10/10 claim; broad readiness items remain as recorded.


> **Frozen39 caught three gaps; corrected40 running, September 8.**
> Frozen39 completed1255passed/3failed/1 optional missing OpenAI-client skip in710.88s(helper711.038s), actual external1, no surviving Python threads,1605 frozen files. Do not install39. Its real delegated candidate tests passed, including batched code reads:author7/reviewer5 model turns, real tests and independent review,5 exact task approvals, no-grant denial, unchanged source, exact replay and resource cleanup.6host/51contained39 passed8.641s,1044 files,no limits hit. Three failures:1 real policy2.6 discovery selector incorrectly returned legacy1 (only2.5 was explicitly enrolled);2 stale self-model phase count/list expected28 despite new29th phase; 3 real Linux opaque candidate ID used raw in tempfile prefix, despite hashed final paths. Direct40 fixes explicitly enroll2.5/2.6 only, keep2.4/custom/future2.7 legacy; update exact phase/team-policy assertions; use existing filesystem token in staging prefix. Also close new39 audit follow-up by using existing bounded reader before4MB journal allocation; real oversize test forbids unbounded Path.read_bytes.22 focused Windows passed7.86s,2 routing/H2 checks passed5.54s,30 team/routing/discovery passed2.20s,ruff passed. Frozen40 seven-file delta vsfailed39 now undergoing full regression including added inference-team suite; early frozen focused failures/delegated trial and40contained gate also running. No source promotion or native install yet;installed34/native33 remains accepted,latest screenshotnative39-before directly viewed Ready/emptydraft/nooverflow. Native install40, policy rebind, UI build-control acceptance and fresh liveCLI coding03 are being prepared; no request issued. Prepared39 installer cannot pass its failed qualification guards and must not be used. Full unattended live coding/startup/duplicate refresh/native C/broader gates remain open;no hard roadblock or10/10 claim. Prior terminal trials remain closed.


> **Delegated real code review passed; frozen39 running, September 8.**
> Candidate39 final23-file delta vs38 is undergoing full frozen Linux qualification; not installed. Delegated workflow v1 passed2 tests54.59s(external0/no threads):real isolated preparation, actual fixed qualification, separate reviewer verdict,5 task approvals, exact replay/no model rerun, unchanged source and cleared resources; ungranted case blocked before effects. A follow-up audit found reviewer state exposed identities/test receipts but not changed code text. Added narrow read-only review_file tool and same public candidate_file action, with exact changed-path/plan binding, sealed manifest hashes, verified before hashes, bounded UTF-8 character pages, no ambient paths. It reuses the existing bounded no-follow/fstat/file-hash reader. v2 delegated trial now reads both actual changed files before review and passed2 tests54.79s(helper54.923s,external0, no threads). Final test additionally batches independent schema/file reads to reduce reviewer turns from8 to5; this exact version is in the running full39 qualification, not yet counted passed. 66 earlier compatibility tests passed28.36s;34 final file/schema/role-boundary checks passed7.92s; 37 reader/service compatibility tests passed2.06s;ruff passed. Retained transient failures:tiny test fixture had empty declared roots that are absent after file-only assembly (fixture fixed), generated schema initially stale, new API example lacked required metadata (fixed using full existing example shape and normal package generator), old example-count assertion100 updated to101. No validators weakened. Normal contract/schema/examples/manifests now regenerated. New audit follow-up:H4 journal reads currently check4MB only after read_bytes; change to existing bounded-reader utility in a later verified slice to prevent corrupt oversized journals allocating unbounded memory. Installed34/native33 remains accepted; no live models/native install this continuation. Need full39 and contained exit0, install/idle policy rebind2.6.0, visual acceptance of request-scoped controls and fresh live CLI unattended coding. Prior terminal tasks stay closed. Startup/duplicate refresh/native C and broader gates remain open; no hard roadblock or10/10 claim.


> **Authority38 qualified; delegated coding39 under test, September 8.**
> Candidate38 fully qualified, not installed:1208 Linux passed/1 optional missing OpenAI-client skip in673.29s(helper673.459s), actual external0, no surviving Python threads;1600 frozen files. 166 expanded Windows checks and479 full UI checks passed;6host/51contained passed8.841s. Real scoped chat prepared and qualified an isolated candidate without manual approval, with exact terminal replay and source unchanged. Candidate39 delegated tool/policy updates are now implemented in working source, not qualified or installed. Production routing2.6.0 enables the existing isolated coding phase/skills. Narrow author, fixed qualification, candidate-state and independent-review tools share existing H4 and require exact task-grant authorization for effects; generic recursive effect tools remain rejected. Initial39 tests retained2 expected red failures (missing production phase/reviewer tools), then2 construction failures:dataclass replacement reused frozen schema tuples where strict JSON arrays are required. Fixed by reconstructing the public JSON schema and binding the projection description/schema/typed defaults into its implementation hash. Routing39-v2 now 2passed70.13s, external0. Compatibility and actual delegated Linux build/qualification/independent review trials are running, including no-grant denial. Metadata updated to current policy; checked idle-session policy rebind still required at installation. No native installation or live model calls this continuation; installed34/native33 remains accepted. Full unattended live coding, native visual acceptance, startup/duplicate refresh/native C and broader gates remain open. No hard architectural roadblock or10/10 claim. Continue directly without AR modifying the harness.


> **Real scoped chat qualification passed; recursive39 gap confirmed, September 8.**
> Candidate38 frozen combined Linux qualification is running; not installed. 166 expanded Windows checks passed in 221.18s; 479 full UI checks passed. Real scoped chat preparation passed on Windows in 71.48s: 5 scripted model turns, 3 exact task approvals, sealed candidate bytes correct, source unchanged, no pause, exact terminal replay/no rerun, broker count 0. Early frozen Linux real chat qualification passed in 43.48s (helper43.662s, external0): 6 scripted model turns, 4 exact approvals, actual fixed H4 tests accepted, source unchanged and cleanup complete.6host/51contained passed8.841s with1043 files. Not a live CLI trial or independent-model review yet. End-to-end tests found grant-before-session initialization broke canonical system policy; fixed by using existing session initialization under its execution lease before task metadata. The next test failure was a scripted provider calling a hidden tool before schema discovery; fixture corrected to use the real tool_schema path, no catalog guard weakened. Actual installed34 native screenshot native38-before-install.png directly viewed:Ready,1441x901 viewport,empty draft, no open dialog or horizontal overflow. Computer Use native pipe remains unavailable; existing AR WebView CDP used for read-only inspection. New39 priority confirmed in source:recursive tool manifest rejects all approval-bearing effects, and repository.self-build/command-test skills are disabled. Task grants alone cannot make delegated candidate build/review work. Need narrow candidate author/test tools on the existing isolated coding role, candidate-state and review tools on the existing independent workflow-review role, and an explicit eligible-tool exception that still requires a live task grant before execution. Keep arbitrary effects rejected. Use sub-orchestrator capsules as candidate authors, preserving production proposer ownership. Enabling the existing coding skills needs a versioned default policy and checked idle-session rebind at install; do not rewrite historic bindings or resume terminal work. No policy/tool changes for39 implemented yet. Finish qualification, install one coherent update after the delegated path is tested, then run native UI/live unattended coding. Installed34/native33 remains last accepted. Startup/duplicate refresh/native C and broader gates remain open. No hard architectural roadblock or10/10 claim.


> **Deadline37 qualified; scoped authority38 in progress, September 8.**
> Candidate37 qualified, not installed: 1189 frozen Linux tests passed, 1 optional OpenAI-client dependency skip in 604.93s (helper 605.097s), actual external exit 0, no surviving Python threads; 1597 source files. 134 focused Windows checks passed in 76.71s, ruff passed, and 6 host/51 contained checks passed in 8.691s with complete cleanup and no limits hit. Model time feedback uses saved host timestamps and original task/enclosing allowances, preserves exact version-1 request bytes, accounts for approval wait, and never replays completed effects. Explicit clock domains prevent confusing service monotonic and workflow Unix deadlines. A red service-to-workflow case caught timeout becoming caller_cancelled; fixed without changing existing workflow budgets. Candidate38 scoped isolated-build authorization is implemented in working source and undergoing boundary tests, not frozen/installed. User opt-in is request-bound and defaults off; candidate limit 1..8, H1 grant/reservations, existing exact mediated approvals, H2 live ownership, H4 qualification and independent review; promotion/other effects excluded. UI checkbox/limit retained in draft and cleared after send. 132 compatibility tests passed in 72.87s. Initial new tests:13 passed/1 failed; task-origin lookup incorrectly used chat-only capsule resolution for reviewers. Added an explicit read-only worker-origin option with unchanged H1/H2 ownership checks, existing workflow-create behavior unchanged; retest pending. Client18 checks now pass; initial client fixture used dispose without its handle, corrected, evidence retained. New grant expiry, concurrency, stale-authority, API and full native UI/candidate smoke remain to qualify. Installed34/native33 remains last accepted runtime. No live model calls or old terminal replay. Full unattended coding remains open; startup, duplicate refresh, native C qualification and broader readiness gates remain. No hard architectural roadblock or 10/10 claim.


> **Cancellation36 qualified; deadline37 in progress, September 8.**
> Candidate36 cancellation qualification complete, not installed: 1175 frozen Linux tests passed and 1 skipped in 554.18s (helper 554.351s), actual external exit 0, no live Python threads. The skip is the optional official OpenAI client integration because that Python package is absent; do not count it as validated. 1595 frozen files, 68 focused and 107 service/H4/VME Windows checks, 6 host/51 contained checks in 8.086s with complete cleanup. Candidate35 requirements remains qualified, also not installed. Candidate37 direct service deadline propagation is implemented in working source: 49 focused checks passed in 10.62s; final source qualification pending. Explicit Stop retains precedence over expired deadline, cooperative services receive their own time limit, and completed effect receipts are preserved. Model time visibility and explicit task-scoped isolated-build authorization remain next, then installation and a fresh unattended coding trial. Installed34/native33 remains the last accepted runtime; no model requests since the terminal accepted native-budget trial. Startup, duplicate workspace refresh, native C self-build qualification and the broader readiness gates remain open. No hard architectural roadblock, no 10/10 claim, no app-feature construction.


> **Requirements35 qualified; cancellation36 qualifying, September8.**
> Candidate35 requirements qualification complete, NOT installed:950 frozen Linux tests passed 538.52s (helper539.578s), actual external exit0 and no live Python threads;97 Windows/1 skip, 10 final new requirement checks,6host/51contained8.372s.1593 frozen source files. Candidate36 cancellation in combined Linux qualification, not installed. Confirmed bridge baseline1failure is fixed:ApplicationServiceContext retains a read-only cancel_signal separately from transport-owned Event; downstream harness/orchestrator/video consumers use effective cancellation. Native isolated qualification now propagates the signal, fails unadmitted remaining checks on stop, preserves completed receipts, and persists coherent final journal fields. 68 focused Windows checks passed5.25s, including a real child stopped before its10s timeout, no dependent admission, exact cancelled terminal replay and resource counts0.107 service/H4/VME checks passed54.10s;ruff passed.6host/51contained passed8.086s with1042 source/config/contract files, complete cleanup/no limit hits. No model calls since the accepted native-budget trial. Installed34/native33 PID23744 remains idle. New remaining gap found during cancellation audit: per-service deadline_monotonic_ns is checked before handler entry but is not included in the effective signal passed to long-running harness/self-build calls. Existing video request wrappers already combine their own deadline. Preserve explicit stop vs deadline classification and exact effect receipts when fixing this; do not discard a completed effect merely for returning late. Budget cue34 covers model turns/tool calls only; inherited wall/workflow time visibility remains open. Next:complete combined36, then close service-deadline propagation and model time visibility, add explicit task-scoped isolated-build permission with independent review/promotion boundaries, and rerun full unattended coding. Startup/duplicate refresh and native C qualification remain. No10/10 claim or app-feature/creative construction.


> **Requirements35 qualifying; cancellation36 confirmed, September8.**
> Installed34/native33 remains Ready and idle; its fresh Codex budget trial is terminal accepted. Candidate35 original requirements:97 Windows checks passed/1 platform skip in445.93s; final10 new requirement checks passed20.08s and ruff passed. A missing-artifact fixture exposed raw FileNotFoundError; now saves blocked before worker execution without recreating missing evidence. 6 host/51 contained checks passed8.372s,1042 source/config/contract files, complete cleanup and no limit hits. Frozen35 Linux qualification is running, not installed. New candidate36 priority:confirmed composed cancellation loss at mediated application-service boundary. cancellation36-red.xml has1 failing baseline:service sees False after its live host signal is set because bridge retains only literal threading.Event. ApplicationServiceContext also rejects read-only signals; several downstream services forward only cancel_event. Self-build qualification has no cancellation parameter despite native runner support. Fix signal propagation and bounded qualification stop before enabling unattended candidate authorization. Preserve transport-owned mutable Events, exact terminal replay and cleanup. No helper watcher thread, timing workaround or budget increase.35 is frozen separately; batch the next installed update after these interacting changes pass, avoiding an unnecessary startup cycle. Pending scoped candidate authority, workflow time visibility, startup/duplicate workspace refresh, native C qualification and unattended coding. No10/10 claim.


> **Live34 budget acceptance passed; requirements35 in progress, September8.**
> Installed34 live native Codex budget acceptance passed:43.065s,2 model turns, exactly1 resources.read call, no approval or extra discovery. Model-reported turn2/8 and63 remaining calls match immutable receipts and the preexisting app cap64. Displayed answer equals immutable final output and actual resource receipt; all four resource counts0 afterward. Final-v2 screenshot directly viewed Ready. Initial auditor assumed fixture cap32 and observer used a message-count increase in a bounded history window; corrected v2 inspects the same terminal result, no replay. Request chat-7afac370-a3e0-4c0d-b1cb-5597188ab6da is terminal completed. Candidate35 in progress, not installed:two deterministic baseline failures reproduce the original-requirement gap in repair/reconstruction and inherited follow-up workflows. Workers/reviewers receive model assignments but lose root ValueError requirements. Direct fix will bind canonical user input through an immutable shared artifact, preserve legacy request bytes, and include relevant original constraints without enlarging worker scope or tool permissions. No AR harness authoring or paid/local model call. Startup/duplicate workspace refresh, scoped candidate/test authorization, inherited time visibility, native C qualification and unattended coding remain open. No10/10 claim.


> **Installed34 accepted; live budget trial in progress, September8.**
> Installed34/native33 accepted for finite run caps and model budget cues:711 frozen Linux checks, 6 host/51 contained checks passed;478 unchanged UI checks inherited, including exact source/test identity;2905 installed comparisons match1591 frozen files. Normal setup44.477s. First install helper stopped before setup because it compared accepted native33 packaging against older32 preimages; corrected v2 validates the combined accepted baseline. Native launch134.490s, no page exceptions, three aborted background reads; startup remains slow. First Process inspection observed two whole workspace reads around a product-state refresh (no redundant capsule read); retained failure/screenshot and track duplicate refresh as open. Settled v3 Process2.311s, one graph read; Chat Ready, empty composer, no overflow and four resource counts0; both screenshots directly viewed. Historical coding02 unchanged. Fresh read-only native Codex budget trial native-budget-20260908-01 is running; never replay. Original requirements propagation, scoped candidate/test authority, workflow time visibility, native C self-build qualification and unattended coding acceptance remain open. No10/10 claim.


> **Candidate34 qualification; native source boundary gap, September8.**
> Candidate34 qualified, installation pending:711 frozen Linux tests passed in359.35s (helper360.607s), actual external exit0 observed and no live Python threads at pytest return. 6 host/51 contained checks passed in11.609s with complete cleanup. All UI source/test bytes match accepted32;478 UI checks inherited. Context recheck66passed/2 old envelope-expectation failures and Windows215passed/1 legacy-test attribute typo are retained; corrected new8 checks and ruff passed before the final Linux freeze. Model budget cues remain outside canonical archive, reserve request bytes, and preserve exact legacy requests; caps survive approval pauses. No model calls or terminal request replay. Installed native33/PythonUI32 is idle before normal shutdown and setup. New remaining boundary gap:owned native/windows_host sources are present in installed source but excluded from ProductionSelfBuild candidate scope. Adding them requires explicit C build/test qualification; extending the path allowlist alone would not establish safe native self-building. Original requirement propagation, scoped candidate/test authorization, wall/workflow budget visibility and unattended save/test/review acceptance remain open. No10/10 claim.


> **Candidate34 run limits and feedback in progress, September8.**
> Candidate34 IN PROGRESS, not installed. Reproduced two real run-limit regressions: after an approval pause, a reconstructed runner could enlarge the original model-turn or tool-call cap. The model also received no remaining-limit cue. Three failing baseline cases retained in limits34-red-v2.xml. The first baseline run hit unrelated global pytest temporary-directory cleanup permissions; subsequent tests use fresh confined QA roots. New AR-owned run policy stores exact finite caps before work and validates them on reconstruction; existing markers without caps retain their historical request bytes. New host cues state remaining turns/calls without granting authority or changing deadlines. Boolean limits are now rejected as invalid integers. Initial focused result:177passed/34failed in92.36s. The failures caught host instructions entering the archived transcript tail; the strict archival guard was not weakened. Corrected placement adds the cue only to the provider envelope, reserves its bytes and keeps canonical transcript and tool exchanges unchanged. An earlier three-case green attempt retained one QA assertion error (completed replay correctly sets replayed=True). Final context/limit suite and broader qualification are pending. No model calls, old request replay, runtime update or creative work. Installed native33 on Python/UI32 remains Ready with idle resources. The coding gate is still open: original requirement propagation, scoped candidate/test authorization, wall/workflow budget visibility and a fresh unattended save/test/review trial remain to be completed. No10/10 claim.


> **Native33 accepted on installed32; September8.**
> Native33 launcher accepted on installed Python/UI32. Codex directly owns and builds the imported C host; external template unchanged. Six readiness regressions fixed;11 service cases pass on Windows/Linux. AddressSanitizer reproduced a1585-byte read from a512-byte status buffer; bounded JSON formatting and allocation checks fix it. Both Windows CTests and24 packaging checks pass. Guardian qualification applied64.145s and rolled back23.926s in an isolated installation; live exact six-file replacement passed64.390s, retained rollback native-host33-20260908, and completed its real health/acknowledgment transaction. Runtime SHA256 6816c4ec029d20cd266b7ebfb55ae6804744e834505cf3775be695b59749f7e9. Linux generation/build ID and installed Python/UI32 remain unchanged. Initial v1 generation used a host-derived build ID; inspection caught that this would trigger WSL generation replacement, so it was never launched or promoted. Corrected v2 uses the existing rootfs-derived ID; its six envelope files match the isolated qualification exactly. Two malformed PowerShell source-list receipts were rejected before candidate preparation; retained and corrected by using direct source records. Launch33 interactive139.846s versus176.382s for32; no connection-refused navigation or page exceptions in this sample. Three aborted background reads remain open; startup is still too slow. Final Chat/Process screenshots directly viewed, Chat Ready, empty composer, no overflow and all four resource counts zero. Process listing6.919s in this cold sample; no general workspace speed claim. Launcher PID25000/runtime25064. No model calls or old terminal replay. Full unattended coding remains open. Next direct harness work: persist finite turn/tool limits through reconstruction and make remaining limits visible, then original requirements propagation and scoped candidate/test authorization. No10/10 claim; application-feature and creative work remain held.


> **Installed32 accepted; native33 in progress, September8.**
> Installed32 final native acceptance passed. One graph read supplies workspace identity; the redundant capsule fetch is gone. 478 UI,85 Linux,6 host/51 contained checks passed; 604 unchanged harness checks inherited from31;2837 installed comparisons match1556 source files. Final v2 screenshots directly viewed after nested workflow listing and Chat reconciliation settled: workflow directory populated, Chat Ready, empty composer, no overflow, all four resource counts zero. Process settled in1.930s in this warm sample; no causal speed claim from a single sample. Retain intermediate native32 screenshots. Startup176.382s remains open; native33 source/build fixes are qualified at the C fixture level only, not installed. Historical coding02 remains unchanged, unattended save/test cycle is open, and no model call or terminal replay occurred.


> **September8 native33 progress; installed32, visual acceptance pending.**
> Candidate32 UI is installed: 478 UI checks,85 Linux checks (604 prior unchanged harness checks inherited), 6 host/51 contained checks and2837 installed comparisons passed. Native Process uses one graph response with no second capsule read. Launch32 is Ready after176.382s; launcher PID26700. All four resource counts zero; no model requests or terminal replay. Native32 screenshots were taken before the nested workflow list and chat reconciliation fully settled, so retain them as intermediate evidence; final visual acceptance remains pending. Native33 source/build is in progress, not installed. The app now owns a provenance-recorded copy of the existing C runtime host under native/windows_host; the external template is unchanged. A source fixture reproduced six readiness failures: start/process liveness or a Linux port could be reported ready before Windows HTTP readiness, and HTTP500 counted as ready. Corrected service readiness passes11 cases on Linux and Windows. An intermediate wrong-branch edit produced4 failures, was corrected, and its evidence is retained. A separate AddressSanitizer fixture confirmed svc_status_json read1585bytes from a512byte stack buffer for long escaped errors. The bounded buffer now accounts for worst-case JSON expansion, checks formatting/allocations, and handles failure. The same sanitizer fixture and Windows status test pass. Native CMake Release build and both CTest executables pass; Windows SDK C5105 warning remains in SDK headers. Native33 still requires a maintained build entrypoint, coherent guarded-envelope qualification, promotion and measured launch. No startup speed improvement is claimed yet. Full unattended coding remains open: trial02 reviewed/repaired drafts but saved no candidate and executed no tests before its verified600s workflow deadline. Continue scoped coding authority, complete task requirements, useful output handoff and budget visibility after the launcher correction; no10/10 claim or application-feature work.

>
> Candidate32 direct UI fix is in progress: derive selected identity and workspace from one validated durable graph response. Removes a redundant read and false crossed-identity failure when revisions change between independent responses; all existing identity/session/schema checks remain in the shared projector. Red fixture reproduced the extra request with differing agent revisions;17 focused and478 full UI checks pass. No model calls or writes from inspection. Candidate32 Linux/containment/install/native acceptance pending. No native launcher edits yet; source investigation found service readiness falls back to process liveness and may cause early navigation. The external template binary matches AR runtime; examine a properly qualified app-owned source/build correction rather than patching binaries or adding a second supervisor. Earlier helper errors (startup audit attempted an already existing29 output, refused and corrected; deadline QA payload required nested artifact field) did not change old evidence or AR state.

> Candidate30 was NOT installed: frozen Linux returned1 with603 passing checks and one concurrent fixture failure (316.15s), no surviving threads, external exit1 observed. Saved test events prove recursive.model.failed stale_resource_lease followed by blocked missing reviewer output. The foreign-lease monkeypatch affected the real background execution monitor as well as the intended inspection thread. Candidate31 preserves exact candidate30 product bytes and restricts that synthetic corruption to the test inspection thread; the real foreign-lease rejection assertion and final accepted/clear assertions remain. No product validation is weakened. Full31 Linux qualification and installation are pending. Keep linux-hardening-30.*, qualification30-failure-events.json, and the first QA inspector serialization failure (SQLite payload bytes; corrected v2). Candidate30 UI478/45files and contained6+51 passed;31 will bind that unchanged product evidence to its own manifest. Installed29/copy29 remain unchanged:1745 comparisons,0mismatches after coding02. No model/effect replay.

> September8 candidate30 IN QUALIFICATION. Candidate30 is in qualification; installed29/launch30 remains running and idle. Codex directly added host-computed proposal after-content hashes before sealing the exact approval request, and early stale-preimage/add-over-existing rejection. Workflow deadlines now preserve workflow_timeout through combined cancellation, native mediated and plain notification execution, saved failure receipts and result delivery. Explicit cancellations preserve the original exception and remain distinct. Historical terminal cancellations are not rewritten or retried. UI explains the time limit and availability of saved results. No cap, routing, retry, permission or execution-authority increases.
>
> Windows deadline/provider/fabric regression:94 passed48.47s; earlier deadline/delivery25 passed173.64s and proposal73 passed/2 Windows skips8.82s. Full UI:478 passed across45 actual files4.706s, Ruff passed. Contained gate:6 host/51 candidate passed8.606s with complete cleanup. Frozen Linux30 is running; no shutdown/install yet. Retain deadline30-red.xml (3 failures/5 passes), focused03.xml (one explicit-cancel exception identity regression and one fixture quota expectation error; both corrected in focused04), and the earlier missing UI test filename invocation which ran only12 saved-activity tests. Full45-file UI run covers the correct workflow panel.
>
> H09/H10 native Process failed to load with a read timeout while the service badge stayed Ready. First-party read snapshot08 had already saved reviewed workflow, failed/cancelled delivery and clear resource state. Visible Try again recovered the workspace in1.913s. Screenshots native-coding-20260908-02-ui08-failure.png and native-coding-20260908-02-final-process.png were directly viewed. No workflow/model request was restarted. Keep this transport/read reliability issue open. Coding02 still failed complete coding acceptance: reviewed drafts only, no saved candidate or executed tests. No10/10 claim; scoped coding authorization, exact task constraints, useful progress/budget visibility, cancellation/restart and broader H01-H10 remain open.

> **September 8: coding02 draft repair passed; full coding acceptance failed.**
> Coding02 improved over trial01 but FAILED full coding acceptance. Main Rocko selected and created two Codex authors and one Grok reviewer, then created/ran its own bounded draft workflow. No Codex steering of model prompts or implementation occurred. Codex approved one exact assessment through the existing UI under the already authorized trial; this was operator intervention, so the trial is not unsupervised. Grok4.6/xhigh rejected broad Exception assertions instead of required ValueError. AR repaired only the tests, retained the exact parser artifact, and obtained a fresh independent approved review. Two rounds completed and resources cleared. The main automatically resumed and made nine read/discovery calls in four valid model exchanges; its fifth exchange stopped as cancelled when the inherited workflow deadline expired. No user cancel occurred. No candidate save or test execution was reached. Original and notification IDs are terminal; never replay them. All154 captured canonical events and44 referenced immutable artifacts verify. Full coding, cancellation/restart after writes and all broader readiness gates remain open. Installed29 stays current while Codex directly edits candidate30.
> Evidence: `artifacts/qa/harness-readiness-20260907/native-coding-20260908-02-result.json`.

> **September 8: candidate29 discovery repair qualified; live acceptance pending.**
> Candidate29 publishes 12 working discovery examples and three exact closed request schemas through the existing contracts.read API, including isolated self-build preparation and current workflow/review/repair controls. Tool-limit feedback now explains the unfinished request and saved results. No permission, provider retry, eight-turn cap, routing identity or replay rule changed. Frozen Linux: 364 passed, external exit0 and no surviving threads; Windows:85 passed,2 platform skips; UI:476 passed; contained gate:6 hosts/51 contained passed. The idle native app was normally shut down with all four resource counts0 before installation. Fresh coding trial02 remains pending. This does not qualify unattended coding; delegated candidate execution, bounded useful progress, cancellation/restart and the other H01-H10 gates remain open.
> Evidence: `artifacts/qa/harness-readiness-20260907/linux-hardening-29.json`, `ui-hardening29.json`, and candidate-source-29.json.

> **Latest live acceptance: native-coding-20260908-01 FAILED before coding, September8.**
> Controlled coding trial01 FAILED before implementation on installed28/launch29. Rocko received one fresh native Chat request to choose its own CLI team, create an isolated unpromoted two-file duration parser candidate, test it, and obtain independent review/repair. Codex did not select or create its team, write the requested implementation, or steer another model turn. All 8 Codex CLI exchanges returned valid tool calls, but 15 executed discovery/read calls exhausted the fixed 8-turn harness limit; UI elapsed2m31s. There was no provider failure. No worker/reviewer creation, workflow, candidate write, test execution, approval request, Grok call or completion answer occurred. Four recommended contract-example queries returned empty examples. The last three proposed repository searches were saved in the final response but were not executed after the limit. Cumulative prompt332013/completion1200 tokens expose costly discovery overhead; this is not a billing or uncached-token figure. All53 canonical events and23 immutable model/tool artifacts verify. The native saved-failure inspector survives a browser reload; the inspected first page hashes match canonical events, and an after-reload audit is identical without replay. Final native screenshots were viewed: Ready on Rocko Chat, empty composer, no dialog/overflow, and all four H2 counts0. All2822 source/copy/install comparisons still match installed28, and neither requested toy file exists in the shared or installed source. No product source changed. The full coding/review/repair cycle, cancellation, process restart and failure-after-write recovery were NOT reached or qualified. Full unattended coding remains blocked; no10/10 or self-building-readiness claim.
> Next: exact self-build/workflow contract discovery, bounded useful-progress/continuation semantics, and a supported delegated candidate/test path. Codex implements harness fixes directly. Retain all prior H01-H10 gates; application/creative completion remains held.
> Evidence: `artifacts/qa/harness-readiness-20260907/native-coding-20260908-01-result.json`. Earlier installed28 qualification remains valid only for its tested slices.

> **Latest accepted scoped checkpoint: installed28/launch29, September8.**
> Installed28/launch29 is Ready on Rocko Chat with empty composer, no dialog or horizontal overflow and all four H2 counts zero. Codex directly closed the stopped-provider feedback gap: unexpected and historical untyped failures now leave the running state, and prepared-only or unverifiable outcomes explicitly report Unconfirmed. A completed step requires its exact request-bound immutable response to verify; a task failure after that verified observation remains distinct from a failed exchange. Failure-journal, receipt-read, diagnostic-log and terminal-feedback failures preserve the original exception, including unconfirmed cleanup, with static safe notes. If failure recording fails, the surviving preparation blocks provider replay after reconstruction. UI accepts the explicit Unconfirmed state and does not promote it to completed when a later answer succeeds. Existing warning styling and Issues filtering apply. Receipt verification is confined to failed steps; successful provider execution gets no additional lookup, retry, worker or timer. 365 frozen Linux checks passed in 91.693s with external exit0 and no surviving threads. 70 focused Windows checks passed in 21.782s;475 full UI checks passed;6host/51contained checks passed in 9.056s with clean containment. 2822 installed comparisons match1548 frozen files. Fresh native saved-Grok03 metrics still match its canonical final-call artifact; actual saved-activity and idle screenshots were viewed. No new model calls, paid endpoint calls, local loads, terminal request replay, AR-authored harness code or unrelated application features occurred. Startup remains open: interactive125.132s, backend106.294s, fabric29.286s. The startup observer retained 6 browser transport failures; no connectivity repair or causal speed improvement is claimed. The launch/follow-up audit retains three capability deadline rejections. Warm UI connectivity dropped during the first idle read: its Ready assertion preceded an Unavailable screenshot, so that first receipt does not qualify final Ready. Retain native28-idle-visual-failure.json and the original screenshot. The corrected v2 helper checks Ready after the resource read and immediately after the screenshot; the new screenshot was directly inspected. Retain feedback28-red.xml (8 reproduced regressions), ui-feedback28-red.txt (one initial fixture did not detect rejected progress because transcript reconciliation succeeded), and ui-feedback28-red-v2.txt (2 reproduced protocol regressions after fixing that assertion). Retain checkpoint28-encoding-failure.json: the QA reporter initially assumed UTF8 for PowerShell UTF16 output; BOM-aware reading corrected it before any final acceptance receipt was written. All final required checks passed. Automatic continuation admission is unchanged; H05 and full unattended coding remain open, with no10/10 claim.
> Next: Continue direct H05 cause-specific continuation after verified effects, with exact prior receipts, distinct attempt identity, original budgets and confirmed cleanup. Native built-in tool isolation remains unproven; ambiguous CLI failures and historical untyped failures cannot be blindly replayed. Qualify main-selected ordinary coding through independent review, repair, verification, restart and cancellation without manual steering. Keep telemetry I/O, cold startup and connection reliability, small-context recall, archive coverage, persistent endpoint controls, prompt/graph scale and portable/UI acceptance open. All application-feature and creative-port completion remains held; Codex implements the harness directly.
> Evidence: `artifacts/qa/harness-readiness-20260907/candidate28-final-acceptance.json`. Earlier entries below are historical.

> Candidate28 visual QA caught a final-status race: native28-verified-idle.json says Ready from before the resource read, but native28-verified-idle.png visibly shows Unavailable. That pair is NOT final Ready acceptance. Retain native28-idle-visual-failure.json; strengthen the QA helper to check Ready after the read and after the screenshot. H09/H10 warm live-update connection failure remains open. Product tests/install passed; final native acceptance pending. No request replay.

> Candidate28 IN QUALIFICATION, September8; installed27/launch28 remains the accepted runtime. H05/H10: untyped and indeterminate provider failures could leave model steps running, and secondary journal/read/log/feedback errors could replace the primary cleanup failure. New stopped-step feedback verifies receipts before claiming completion, reports unconfirmed outcomes explicitly, and preserves the primary exception if secondary reporting fails. A surviving prepared event still blocks replay after a failure-journal write fails. UI accepts explicit unconfirmed activity and retains it when the overall response later completes. Retain feedback28-red.xml (8 reproduced failures), ui-feedback28-red.txt (initial1failure/1pass; reconciliation hid event rejection in one fixture), and ui-feedback28-red-v2.txt (2 reproduced failures after correcting that QA assertion). 70 focused Windows checks and17 conversation-client UI checks pass; lint passes. Full frozen Linux/UI/contained/install/native acceptance pending. No additional retry admission, new model calls, terminal replay or application-feature work. Full unattended coding remains open.

> **Latest accepted scoped checkpoint: installed27/launch28, September8.**
> Installed27/launch28 is Ready on Rocko Chat, empty composer, no dialog or horizontal overflow and all four H2 counts zero. Codex directly repaired failure reconstruction: new durable receipts retain typed timeout, cancellation, HTTP status, CLI exit and nested cleanup causes. Exact prior preparation, ordering, request hash and failed-event fields are validated before restoring a cause. The supervisor uses the same closed code set. Diagnostics cannot supply executable exception types or retry instructions; untyped/unknown failures stay generic. Historic failures without structured facts remain terminal and are not retroactively classified. Tests preserve a completed approved file write and its exact receipt across a later failure/reconstruction with one write and no provider retry. Downtime cannot turn a recorded cancellation into a new task timeout or replenish the original budget. Metadata has fixed fields, exact integer checks and at most four nested provider causes; diagnostic text remains separately redacted. 480 frozen Linux checks passed in 206.888s with external exit0 and no surviving threads. 137 focused Windows checks passed in 21.944s; a subsequent fixture-import alias correction was linted and tested in the final Linux run. 6host/51contained checks passed in 9.205s with clean containment; 2822 installed comparisons match1547 frozen files. UI source is unchanged and inherits473 UI19 checks. Fresh native saved-Grok03 metrics and idle screenshots were inspected; final-call metrics still match the independent canonical artifact audit. This acceptance made no new model calls, paid endpoint calls, local model loads, terminal request replays or AR-authored harness changes. Startup remains slow: interactive154.638s, backend115.888s, fabric31.549s. Startup observed three connection refusals and four browser abort notifications, with a temporary Unavailable state. The bounded launch/reload audit also retains four capability deadline rejections; exact browser-to-server failure correlation remains unproven. Retain failure27-red.xml (5 real regressions plus4 fixture hash-construction errors), failure27-red-v2.xml (8 reproduced failures/1pass), failure27-green2.xml (101pass/1 misplaced-assertion QA NameError), and the fixture-import lint finding corrected before freezing. Retain native27-saved-view-failure.json, native27-saved-view-selector-failure.json and the initial screenshot: the saved-view helper assumed Chat while the fresh launch was correctly on Welcome, then its unscoped Open Chat locator matched both navigation and content buttons. The corrected helper scopes the visible navigation control before inspecting saved records. All final required checks passed. This is typed terminal-failure recovery, not automatic continuation admission. H05 and full unattended coding remain open; no10/10 claim.
> Next: Continue direct H05 cause-specific continuation after verified effects, with exact prior receipts, distinct attempt identity, original budgets and confirmed cleanup. Native built-in tool isolation remains unproven, so ambiguous CLI failures cannot be blindly replayed. Historical untyped failures cannot be automatically reclassified. Generic untyped/indeterminate model failures also need explicit per-step terminal feedback; typed failures are covered here. Then qualify main-selected ordinary coding through independent review, repair, verification, restart and cancellation without manual steering. Keep telemetry I/O, cold startup and connection reliability, small-context recall, archives, endpoint persistence, prompt/graph scale and portable/UI acceptance open. All application-feature and creative-port completion stays held; Codex builds the harness directly.
> Evidence: `artifacts/qa/harness-readiness-20260907/candidate27-final-acceptance.json`. Earlier entries below are historical.

> Candidate27 IN QUALIFICATION, September8; installed26/launch27 remains the accepted runtime. H05: reconstructed provider failures discarded their saved cause and failed request bindings were not fully checked. New structured bounded failure facts preserve timeout, cancellation, HTTP status, CLI exit and nested cleanup classification after reconstruction, without parsing diagnostics or repeating effects. Exact preparation and failed-request binding are checked; historical untyped failures remain terminal. Shared closed failure codes keep supervisor projections consistent. Original budgets and no-retry admission remain unchanged. Retain failure27-red.xml (5 real failures plus4 fixture hash-construction errors), failure27-red-v2.xml (8 reproduced failures/1pass), and failure27-green2.xml (101pass/1QA NameError from misplaced assertions, corrected). The initial22-case focused run passed. Full final focused/Linux/contained/install/native acceptance pending; no model calls, application-feature work or10/10 claim.

> **Latest accepted scoped checkpoint: installed26/launch27, September8.**
> Installed26/launch27 is Ready on Rocko Chat, empty composer, no dialog/overflow and all four H2 counts zero. Codex directly made live application-audit storage atomic: event and collector health/accounting commit in one transaction. Missing collector or failed accounting cannot leave an orphan audit event; exact same-event replay increments acceptance once. Secondary failure reporting preserves the original storage error. Successful audit uses1durable commit instead of2. FULL sync, DELETE journaling, existing event/storage bounds and application deadlines remain unchanged; historical rows were not rewritten. Regression includes actual child exit between event insertion and collector update; reopening recovers neither half. Concurrent separate authorities respect capacity and exact acceptance/rejection counts. 284 frozen Linux checks passed50.54s with external exit0/no threads;30 distinct Windows checks passed across the29-case8.25s run and1-case1.19s crash run; 6host/51contained passed8.572s with clean cleanup.2819 installed comparisons match1544 frozen files. UI bytes unchanged, inheriting473 UI19 cases and25 native acceptance. Fresh native Grok03 passed: 2 model exchanges, exactly1resources.read, exact four-value answer in51.062s. Observed service states during this trial: ['Ready']; Chromium reported6aborted requests despite completed work. These transport observations are unresolved, not proof of failed application operations or repaired connectivity. Independent immutable artifact audit passed; saved final-call metrics match after reload and explicit QA capsule reselection. Grok used the preexisting restricted QA capsule and configured xhigh route; this is not proof of autonomous main-team selection or unattended coding. Startup remains unqualified for speed: interactive126.745s, backend108.039s, fabric30.648s. The prior Codex02 status read spent4084.311ms in telemetry and4693.470ms total; browser exception was not captured, so exact disconnect causation remains unproven. The offline full-store copy hit120s after156237824 of345006080bytes; retain audit26-profile-failure.json and do not use the partial copy. No completed full-store profile or measured storage-latency speedup is claimed. Retain5 failing baseline regressions in audit26-red.xml; all final checks above passed. H10 visual follow-up: the QA capsule dropdown shows a technical ID while the chat header uses its friendly name; keep label consistency in the remaining UI work. No OpenRouter/local calls, terminal request replay or application-feature coding. H05 and full unattended coding remain open; no10/10 claim.
> Next: Continue direct H05 cause-specific model continuation after verified tool effects, retaining exact receipts, original budgets, distinct attempts and confirmed cleanup; native built-in tool isolation remains unproven, so ambiguous CLI failures cannot be blindly replayed. Qualify main-selected ordinary coding through independent review/repair/verification and restart/cancellation without manual steering. Keep telemetry I/O and cold bootstrap, small-context recall, archive coverage, endpoint persistence, prompt/graph scale and portable/UI acceptance open. All application-feature and creative-port completion remains held; Codex implements the harness directly.
> Evidence: `artifacts/qa/harness-readiness-20260907/candidate26-final-acceptance.json`. Earlier pending/accepted entries below are historical.

> **Latest accepted scoped checkpoint: installed25/launch26, September8.**
> Installed25/launch26 is Ready on Rocko Chat, empty composer, no dialog, no horizontal overflow and all four H2 counts zero. Codex directly fixed native completion validation. Codex now requires completed agent-message text and a completed turn; it rejects explicit failures/cancellation and work after terminal completion. Reasoning/tool output cannot replace the answer. A command failure remains normal visible activity when the CLI ultimately supplies a valid completed answer. Host-mediated Codex/Grok output limits now retain the original partial content and length status without executable calls, including valid, malformed and empty partial JSON. The durable budget guard rejects before effects and reconstructed runners neither repeat the exchange nor dispatch tools. Unknown unsuccessful structured finish states reject. No retry admission changed. 402 frozen Linux checks passed50.44s with external exit0 and no surviving threads;188 focused Windows checks passed36.49s; 6host/51contained passed8.728s with clean containment.2819 installed comparisons match1543 frozen files. UI bytes are unchanged from19, inheriting its473 UI checks; these were not rerun. Fresh native UI acceptance passed (codex: 2 model exchanges/1 tool calls/51.717s; grok: 2 model exchanges/1 tool calls/38.058s); both returned exactly the current resource values from one saved resources.read receipt. Independent canonical artifact reads verified the answers and resource retirement. These are new read-only fixtures; no old requests were replayed. Grok uses the previously created restricted QA capsule on configured xhigh; this does not prove main-selected autonomous teams. Codex observed model is configured-default, not identified as Astra. Actual running/final native screenshots were reviewed. Codex live UI temporarily showed Unavailable/reconnecting while its turn continued; it recovered Ready. H09/H10 live-connection reliability remains open, cause unproven. The original Codex observer missed the visible answer by assuming message-count growth despite bounded history; exact request-ID recheck and canonical audit passed without replay. Retain native25-saved-view-qa-failure.json: saved-view QA first expected a network read from live Activity, and the idle checker ran before that helper exited. The corrected sequential reload/reselection check matches saved Grok metrics to its immutable final-call receipt. Startup still fails the speed goal: interactive115.650s, backend97.316s, fabric27.047s. Startup browser failures are retained in the launch receipt. Keep native-completion25-red.xml (21 reproduced failures), the initial9 fixture route/schema failures, and the shared pytest temp-cleanup WinError5. Fixtures were corrected without weakening validation. No OpenRouter/local calls or application feature coding. Full unattended coding remains unqualified; no10/10 claim.
> Next: Continue H05 durable cause-specific continuation after verified tool effects with exact receipts, the original shared budget, distinct attempt identity and confirmed cleanup. Native built-in tool isolation remains unproven; MCP disabling and CLI help alone do not justify retrying an ambiguous exchange. Qualify a main-selected ordinary coding task through independent review/repair/verification and restart/cancellation without manual steering. Keep H01-H10 small-context recall, broader archives, persistent endpoints, startup/storage, prompt/graph scale and portable UI acceptance open. Codex builds the harness directly; all application feature completion and creative ports stay held.
> Evidence: `artifacts/qa/harness-readiness-20260907/candidate25-final-acceptance.json`. Earlier pending and accepted entries below are historical.

> **Latest accepted scoped checkpoint: installed24/launch25, September8.**
> Installed24/launch25 is Ready on Rocko Chat, with an empty composer, no dialog, no horizontal overflow and all four H2 ownership counts zero. Codex directly fixed two H05 recovery prerequisites. Simultaneous model and cleanup failure now reports cli_cleanup_failed/resource_release_failed while preserving the original cause in bounded redacted saved details; broker errors no longer copy raw cleanup diagnostics into notes. Supervisor failure projection retains resource_release_failed. Process/thread retirement and terminal replay guards remain intact. A controlled real-child before/after probe confirmed22 hid the cleanup failure and23/24 preserves it; it used no CLI or model. A regression performs one approved exclusive file write, fails the following provider exchange, reconstructs the runner and confirms the successful receipt/file are preserved with exactly one write and no retry. HTTP429 backoff now terminalizes its waiting activity on cancellation, deadline, connection setup failure or callback error while preserving the original cause and sending no next request. Retry admission, timeouts and normal-path concurrency are unchanged. Final Codex audit caught one23 logger-boundary issue: mutable cleanup metadata bypassed recursive sanitization. 24 applies the existing sanitizer; synthetic before/after projection proves redaction and bounds. No actual sensitive exposure was observed. Keep candidate23-retained-audit-finding.json and both probe receipts. Qualification:456 Linux23 checks passed175.10s;132 affected Linux24 checks passed14.39s, both external exit0 with no surviving threads. Final Windows30passed/1platform skip; fresh6host/51contained24 passed8.135s with clean containment. 2819 installed comparisons match1542 frozen files. UI bytes remain unchanged, inheriting473 UI19 checks through exact lineage. Fresh native saved-activity opening, reload, explicit capsule reselection, metrics and final idle screenshots passed; all6saved event hashes and full projections match the prior independent canonical acceptance. The reload selection-reset gap remains. No model/provider calls, OpenRouter spend, local model loads or application feature work occurred in this continuation. Launch25 interactive readiness took110.557s, backend94.172s, orchestrator fabric28.324s; initial capability rejections:0. Startup speed and initial connection/recovery failures remain open; no performance improvement is claimed. The unattended gate still covers ANY coding task and remains open. Cleanup diagnostics and controlled no-repeat tests do not prove general CLI continuation or a full autonomous coding/review/repair/restart cycle. No10/10 claim.
> Next: Continue direct H05 work: establish actual native-tool effect boundaries, then durable cause-specific continuation with exact prior receipts, confirmed cleanup, distinct attempt identity and the original shared budget. No blind CLI-exit retry or replay of protected terminal IDs. Then qualify main-selected teams and a normal isolated coding task through independent review, repair and verification, including cancellation/restart and opt-in tasklist semantics. Keep H01-H10 context/recall, archive coverage, persistent endpoint controls, startup/storage/prompt/graph scale and portable operator acceptance visible. Application completion remains held; Codex builds the harness directly.
> Evidence: `artifacts/qa/harness-readiness-20260907/candidate24-final-acceptance.json`. Earlier pending and accepted entries below are historical.

> Candidate24 IN QUALIFICATION, September8. Final Codex audit of installed23 found a logger boundary issue: the new cleanup code field bypassed recursive sanitization even though exception fields are mutable. No sensitive exposure was observed.24 applies the existing bounded redactor and adds a modified-exception regression;30 Windows checks pass with1 platform skip.23 passed456 Linux/6host+51contained checks,2819 installed comparisons and real saved/idle UI checks, but this final audit correction requires fresh24 qualification. Retain candidate23-retained-audit-finding.json. Startup24 remains125.169s with one initial settings deadline rejection. No model dispatch, effect replay or app-feature work. All unattended coding gates and the general safe CLI continuation gap remain open.

> Candidate23 IN QUALIFICATION, September8; installed22/launch23 remains the accepted runtime. New H05 finding: simultaneous provider and cleanup failure kept only the provider error in durable activity; the cleanup problem survived as an exception note that projections omit. Broker cleanup notes could also copy raw diagnostics. Direct fix makes CLI/activity cleanup failure explicit, retains the original cause in bounded redacted saved details, and preserves system interrupt control flow. Supervisor projection retains resource_release_failed. Existing retry admission and terminal replay guards remain unchanged. H05/H10 second finding: an HTTP429 retry cancelled or failed while waiting left its activity row waiting indefinitely; the row now receives cancelled/failed feedback without starting another request or masking the original failure. Tests include an approved write followed by failure and reconstruction with no repeated write. Broader safe CLI continuation, uncertain native effects, autonomous coding/review/repair/restart and the full unattended gate remain open. No model calls, paid endpoint usage or app feature work in this candidate. Linux, contained and installed/native qualification pending.

# Agent Rocko current user directives

## Unattended coding gate - September8 user clarification

The readiness gate covers ANY coding task, not just Agent Rocko modifying itself.
Do not resume completing application features or creative ports until AR can carry
coding work through execution, review, repair, verification and recovery without
manual steering. Codex implements the harness fixes directly. Isolated qualification
fixtures may exercise AR; they are evidence gathering, not permission to resume the
application backlog. Preserve this distinction in readiness reports.

Candidate20 in qualification, installed19 normally stopped after empty-draft/all-H2-zero checks. All coding/application completion remains gated pending unattended acceptance. H09 confirmed cause: first COUNT of168410 telemetry events took16.986394s, matching prior17-22s audit stalls. The offline120s backup attempt also failed before profiling; status sampling shows successful page progress, not lock contention. Direct fix uses indexed positive sequence bounds inside the existing BEGIN IMMEDIATE append transaction. Unique positive integer IDs prove row_count<=highest_id; below capacity no full count is needed. Near the ceiling, exact COUNT remains so sparse/deleted IDs cannot reject valid capacity. Nonpositive IDs fail closed. No schema migration, durability reduction, timeout increase, background worker, or in-memory authoritative counter. 17 focused Windows observability checks passed, including6-concurrent-authority capacity races, sparse IDs, duplicate replay and rollback. H05 new boundary finding: Codex started the AR MCP bridge even for explicitly host-mediated tool requests. Candidate20 disables that bridge for those requests; nonmediated calls retain it. This is not yet a guarantee that all native tools are unavailable, and it does not authorize blind CLI retry. Grok project MCP/tool isolation and a durable separately admitted continuation still need work. Full Linux/contained, installed source, native cold startup and a fresh bounded CLI tool-turn acceptance remain required. Documentation: https://developers.openai.com/codex/config-reference (MCP enabled/required); installed CLI help checked. No model calls or effects replayed at this checkpoint.

Candidate20 NOT installed:302 Linux checks passed32.57s/external exit0, but contained20 failed one stale fixture passing None to a ModelRequest parameter. Candidate21 changes only that fixture and requires fresh contained acceptance; no product guard is weakened. QA installer20 also had an accidental10190->10200 port substitution, caught before execution. Installer21 uses exact artifact names and asserts10190; baseline remains installed19. Keep both failed receipts. All coding remains gated; native fresh CLI fixture has not yet been dispatched.

Candidate22 IN PROGRESS; installed21/launch22 remains accepted and running. Direct Grok parity repair gives host-mediated calls a separate fixed workspace with AR MCP disabled, while plain calls retain their existing workspace. No shared configuration is toggled between siblings. Both CLI --cwd and the process cwd select the same workspace. Absent/changed/linked disable configuration fails before launch; no prompt file remains. Grok1.0.13 inspect confirmed enabled=false removes the AR MCP server without inference; original config was unchanged. The default reviewer discovery still includes24skills/3agents; this is configuration discovery, not proof they were used by a model, and built-in tool isolation/safe CLI recovery remain open. Initial Windows qualification caught7fixture failures (the new synthetic tool schema omitted required/additionalProperties); the fixture was corrected without weakening validation. All78 focused Windows checks now pass4.15s. Frozen Linux, contained, installed and native Grok acceptance still required. No new model call beyond candidate21s recorded2Codex calls; all coding/application completion remains gated.

## Latest accepted direct hardening checkpoint - installed22, September8

Installed22/launch23 is Ready on Rockos Chat, conversation no longer busy, empty composer, no dialog and all four H2 ownership counts zero. Codex directly repaired the Grok duplicate AR tool path: plain calls use their existing MCP-enabled workspace, host-mediated calls use a separate fixed MCP-disabled workspace, and both CLI/Popen cwd agree. Concurrent calls never toggle shared configuration. Missing, changed or linked boundary configuration rejects before launch, with prompt cleanup preserved. MCP executable names resolve consistently before writing the exact owned config. Installed Grok1.0.13 discovery confirms1AR bridge for plain calls and0for mediated calls, without changing either config. The fresh restricted QA sub-orchestrator used actual grok-4.6 on the configured xhigh route:2model exchanges, exactly 1resources.read, exact four-value answer and completion in37.033s. All H2 work retired; independent snapshots found no installed Grok process before or after. The during sampler ran too late to observe a child, so xhigh is configured reasoning, not a separately captured process argument. No comparison of model speed is valid against Codex21: Grok used a new conversation and different input. Grok consumed38258 cumulative prompt tokens; prompt/CLI overhead remains open. Its6saved model/tool event hashes and final-call metrics match independent canonical reads after browser reload and explicit capsule reselection. Saved metrics show grok-4.6,20034 input/45 output tokens and5.1s final-call latency. Screenshot inspection accepted the summary and final idle Chat. A first saved-view QA failure assumed selection survived reload; AR reset to Rocko and correctly displayed Rockos records. Keep the failure and the H10 selected-conversation restoration gap. No model request was replayed to inspect history. Qualification:78 focused Windows checks passed4.15s;273 Linux checks passed36.00s with external exit0 and no surviving threads;6host/51contained checks passed7.867s with clean containment.2819 installed comparisons match1541 frozen files. UI bytes are unchanged from accepted21/19, inheriting473 passing UI19 cases. Candidate21 telemetry and Codex fixes remain accepted through exact source lineage, including its2Codex/1tool fresh check and46saved-event native regression. Startup23 still fails the speed goal: interactive120.276s, backend103.514s, fabric28.313s. Initial audit waits reached 4.206-8.033s and one settings request expired before its handler; recovery succeeded. One rejection-log write also took 2.493s. The indexed capacity fix reduced the earlier full scan but did not solve all cold storage delays. Retain the7initial fixture failures, the install preflight that safely refused while shutdown was unfinished, and the saved-selector QA failure. No OpenRouter/local model calls or app-feature coding occurred. The unattended gate covers ANY coding task and remains open: these are tool-boundary acceptances, not proof of an autonomous coding/review/repair/restart cycle. No10/10 claim.

Active launcher2836/runtime7580/Linux179; ingress10190/CDP9229. No QA or model process remains. Earlier in-progress notes above are historical.

Continue direct harness work, with application completion held. H05 still needs durable, cause-specific model continuation after verified tool effects using exact receipts, original shared budgets and confirmed cleanup; disabling duplicate AR MCP does not establish complete native-tool isolation or justify blind CLI retry. Then qualify a main-selected ordinary coding task through execution, independent review, repair and verification without manual steering, including cancellation/restart and opt-in tasklist semantics. Keep H01-H10 remaining small-context recall, archive coverage, persistent endpoints, cold storage/bootstrap, graph/prompt scale and portable operator acceptance visible. Restore selected conversation after reload as an H10 usability gap. Preserve all terminal IDs.

## Latest direct hardening checkpoint (September 8 UTC)

Installed13 is on launch16 (launcher21592/runtime20516/Linux176),2813 matching
source/copy/install comparisons. Source is frozen. Qualification:386 passing12 Linux
cases inherited by exact hashes plus all3failed cases rerun/passed31.87s; production
bytes identical12/13. Fixed6host/51contained pass7.743s. FocusedWindows16pass39.81s.
Failed12 and QA-helper evidence are retained; no test guard was weakened.

Rocko's eligible idle session updated through Manage to routing2.5.0. New discovery
v2 prioritizes actual IDs and history1.1.0 gives execution archive guidance; v1 catalogs
remain exact for old/custom bindings. Frozen11 legacy hashes match independently.
Native model03 PASSED:4Codex turns/4history calls, both exact saved output bodies,
accurate three-sentence answer,124.224s,144972 cumulative prompt tokens. Model02
failed at8turns/203.140s/315582tokens; retain that failure. No catalog calls were needed
in03. Observed model is configured-default; do not infer Astra. All4H2counts zero.

Terminal request chat-19e00d84-2996-4fab-bf78-4be190feb346; tool operation
chat-tools-6b0279886e98c4764e0ddfe4633b6333. Never replay these or model01/02 and all
prior context/nested/SDK effects. context05 remains failed;03 only qualified reading it.
See native-archive-model-20260908-03-accepted.json and native13-final-ui.json under
artifacts/qa/harness-readiness-20260907. App left Ready on Chat, no dialog/draft.

Launch16 global Ready145.150s/Settings+inventory145.156s; initial connection failures
and request aborts remain. UI screenshots and Activity expansion/filter/close passed;
the upper Activity strip retaining an old routing message is a recorded UI issue.
Next: remaining H01-H10 requirements, especially startup/performance and competing
status feedback, safe CLI continuation, persistent endpoints, reliable small-context
recall, broader archive/specialist access, autonomous initial teams and restart/pressure.
No OpenRouter calls or local model loads in this continuation. Codex builds directly;
AR self-building and unrelated creative work stay held. All4ports remain incomplete.
The master scorecard and hardening acceptance file remain authoritative.

## September 7 evening: current direct-hardening checkpoint

Candidate07 is installed on native launch11 (launcher16680/runtime22872). Nested02
passed dynamic child-team wait/release/return, independent Grok review and correct
main42 result. This does not yet qualify autonomous initial main team choice.
Context05 failed: local model repeated a successful source read and reported it;
Grok rejected, with no context-budget failure. All QA models released and H2 counts
zero. Never replay context01-05, nested01-02 or earlier terminal SDK effects.
V4 compact recall references and guarded manual coordination choices are installed,
plus process/HTTP diagnostic separation and absolute socket deadlines for CLI update
checks.263 affected06 Linux checks and63 affected07 checks pass with exact baseline
inheritance; final6host+51contained pass. Source/copy/install2801 comparisons match;
UI controls/screenshots checked. Startup214.575s remains open; update check measured
14.041s including unresolved DNS/catalog/cache work. H04 archive coverage, H05
continuation, H06 settings and H07 initial main-team choice remain open.
H01-H10 acceptance and master scorecard remain authoritative;
self-building and unrelated creative port work stay held. No paid calls in this pass.

## September 7: harden the harness before any further self-building

Chris explicitly requires the harness to reach dependable full readiness before
self-building work resumes elsewhere in the app. Direct Codex hardening is active;
AR self-authoring and unrelated creative port work are on hold. Implement and
qualify the current audit priorities, preserving exact ownership and replay guards.
Track evidence in docs/reports/harness/2026-09-07-HARNESS-HARDENING-ACCEPTANCE.md and the master scorecard.
A numeric 10/10 label does not substitute for closed gaps, live failure/recovery
tests, context-pressure and nested-team acceptance, resource cleanup and performance.

## September 7: harness completeness assessment

Latest user asked for a current harness rating and gap check. The read-only audit
rates complete harness capability7/10, core coordination8/10, unattended readiness
5/10. Two new P1 defects reproduced: HTTP streaming can exceed total timeout and
selective repair drops unaffected reviewers' advisory tasks. No product fixes or
model calls in this assessment. Detailed evidence and priorities are in
docs/reports/harness/2026-09-07-HARNESS-COMPLETENESS-AUDIT.md and the master readiness scorecard.
Next fixes should address those defects, then context rollover/recall, continuation
recovery, persistent endpoint settings and instrumentation. Launch06 remains Ready;
all4 H2 counts0 and both QA LM instances released. Preserve all terminal IDs.

## September 7: guided GPU options and current-workflow completion accepted

Latest user request is fulfilled in the installed native LM Studio controls:
CPU only / Full GPU / Automatic / Custom percentage, readable boolean/enum choices,
range/default help and compact advanced/history sections. Direct Codex fixes for
ordered status reads, main notification focus and legacy delivery lock exclusion
are installed too. Fresh CLI worker/Grok reviewer/main workflow returned the correct
saved42 result with two exact evidence read tools, despite old SDK chat history.
The earlier wrong mixed-workflow reply remains a retained failure, never replayed.

Launch06 launcher13768/runtime26860/Linux191, Ready234.98745s; all4 H2 counts0,
both QA LM instances released.159 Linux/454 UI/6host+51contained checks pass;
1770 independent installed/copied comparisons and actual served UI SHA match.
App left at Models/LM Studio; native screenshots and final Chat reply reviewed.
See endpoint-harness-20260907/native-ui-final-audit-02 and the active checkpoint.
OpenRouter observed campaign delta0.001274500; conservative reservation0.7528416
retained against4.00 total authorization. No paid calls in the fresh CLI focus trial.

Continue persistent connection/route settings, context/archive pressure, guided
model tools, portable SDK bundling and startup feedback under the endpoint plan.
All four donor ports and creative activation remain incomplete. Preserve terminal
IDs in the checkpoint; no replay of completed SDK effects or workflow notifications.

## September 7: guided LM controls accepted; endpoint campaign continues

Latest steering: UI controls need valid choices and explanations; raw GPU offload
input is insufficient. Installed LM Studio UI now provides CPU only/Full GPU/
Automatic/Custom, custom0–100% layers, enum/boolean choices, default/range help,
guided empty picker, and collapsed history.453 UI tests pass; native resize and
screenshots pass at three real window sizes. Launch05PID26088/runtime27520/Linux185,
Ready225.737s; no active QA models or H2 ownership.1770 independent copied/installed
checks and actual served UI hash match. Startup now isolates installed Python imports.
See the master scorecard and endpoint-harness-20260907 receipts for corrected prior
QA import/timing claims and the successful SDK unload followed by failed CLI
continuation. Do not replay native-sdk-unload-20260907-01 or the saved Playground
request. Mixed native CLI/API/LM trials, context/archive, persistent connections,
portable SDK bundling and four-donor creative coverage remain open. User's direct
Codex authoring and local LM endpoint authorization below supersede older entries.

## September 7: endpoint testing and LM Studio authorized

Chris explicitly authorizes local models served by the running LM Studio at
http://127.0.0.1:1234 and up to USD 4 total OpenRouter spend for this campaign.
This supersedes the earlier no-local-agent-model restriction for these tests.
Use the SDK for model load/unload management and the endpoint API for inference.
Expose supported load controls, respect each loaded instance's actual context
and GPU capacity, and compare against TQ without importing private SDK patches.
Codex directly implements the harness repairs. Donors remain read-only; maintain
the master scorecard with new issues and measured acceptance evidence.

## September 7: direct implementation authorized

Chris explicitly changed the authoring requirement: Codex is to implement and test
the remaining AR harness directly, without asking AR to build its own harness.
Earlier native-author-only requirements below are historical and superseded for
this work. Finish dependable main/worker/reviewer coordination and improve on TQ
with simple, bounded designs, efficient resource use, and demonstrated recovery.
Reassess the readiness scorecard after this foundation is integrated and tested;
continue recording newly found issues there. Resume AR self-build trials later.
No local agent models; donor applications remain read-only.

Current September7 checkpoint: qualified reviewer v2 routing, mailbox large-prompt
artifacts, policy preflight, completion-notice contract and Process polish are installed.
Normal codex-grok PID7064/runtime16276 started2026-09-07T10:51:15Z.1009 product files
match3650 comparisons;616 Linux tests pass259.09s,26 focusedWindows30.725s,
448UI5.132s,6host/51contained7.49s with clean cleanup. First workflow API145.04s;
Welcome still showed Unavailable then; later Process is Ready with no horizontal
overflow at1441x901. Startup/global health remains open.

Native workflow-native-review-v2-20260907-03 passed107.645s: two overlapping
Codex/Grok workers, Grok rejected41, only its worker repaired to42, Grok approved
fresh review. Supporting output preserved; task_list null; allH2ownership counts0.
Both reviewers selected evidence.review.workflow under policy2.3.0, no legacy
review skill. Worker overlap37.658s. This proves the scoped repair loop, not main
completion consumption or autonomous promotion. All four ports remain incomplete;
creative offers34/35 blocked. AR authors all production code/tests.

Current work: native notification runtime and its adversarial acceptance tests,
then shared pre-start admission and owned return-to-main consumer. Context/archive
and pending-only resource projection foundations are tested but not installed.
Shared chat lifecycle extraction passes119 Windows tests plus2 Linux-only skips;
all121 Linux cases pass after correcting the external QA interpreter path (119 in
first run,2 targeted rechecks). Notification runtime remains an uninstalled
candidate with a confirmed cross-kind request replay guard under native repair.
Read exact active requests in artifacts/qa/diagnostics-accounting-20260906/
active-checkpoint.json; never replay retained IDs. Do not restart normally until
new workspace product changes are fully qualified, because startup copies them.

Earlier installed checkpoints follow as historical evidence.

Latest continuation: [Live UI feedback and creative runtime](../creative/2026-09-06-LIVE-CHAT-FEEDBACK-AND-CREATIVE-RUNTIME.md).
AR-authored chat activity feedback and managed-content Install projection are now
installed and visibly accepted. Actual native Grok work shows Working and returns
to Ready with automatic saved-result refresh; route-away activity polling stops.
The reopened Install catalog renders all43 offers in1.617s; no new creative
library/model was installed. Creative offers remain34/35 blocked and all4 ports
incomplete. Final345UI tests pass; fixed evaluator6host/40candidate passes8.197s.
C01 mixed-runtime tests pass274Windows+6symlink skips/280Linux; its source/catalog
was copied into the development install by startup, not promoted or activated as
a creative runtime generation. The complete final source matches3614 comparisons
for1000 files. Normal codex-grok PID22988, static UI204.271s;
the original startup observation expired. Later automatic Settings/Video readiness
was observed by327.417s (upper bound), then Install accepted at native1441x901.
Broker1072 all ownership/cleanup0.
All native requests in this pass are terminal; do not replay their retained IDs.
Next: C01 owned Windows builder and manual/main-Rocko activation, then the library
matrix and remaining Install/Video controls. Keep visible UI/screenshot testing
alongside backend work. The scorecard records slow startup, the global Unavailable
header also occurring while idle, remaining Process feedback, and unqualified
development-startup synchronization. Whole-UI health is not accepted.


## Installed diagnostics/accounting/shutdown checkpoint, September 6

Read the master scorecard's latest installed acceptance and evidence under
artifacts/qa/diagnostics-accounting-20260906/. AR authored remote-provider accounting,
scoped Linux owned-child reaping, structural CLI diagnostic records and explicit
partial/correlated log reads. Exact external bootstrap installed the source; this
is not autonomous portable promotion. The combined 16 source/data files match at
all 48 locations; first batch500 Windows/513 Linux checks pass, followup92 on each
platform and92 actual installed-module checks pass, contained6 host/36 candidate
checks pass with old-source negative controls. Normal PID21904, Video dark/Ready;
startup146.858s remains slow. All four ports incomplete,34/35 creative offers still
blocked. Next: creative runtime/content composition and actual manual/chat build
entrypoint, plus compact Video/Install UI. Do not replay native IDs in the QA
receipts. Current native request video-density-author-20260906-01 is an AR Codex
UI proposal; check its saved reply/canonical state before any followup.


## Master reference directive, 2026-09-06

Chris designated [2026-09-06-OVERALL-READINESS-SCORECARD.md](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md)
as the authoritative, growing reference for everything to handle. Add every new
issue there immediately with evidence, status and acceptance requirements; update
resolved entries without deleting history. Other plans are supporting notes.
Continue AR-authored repairs toward demonstrated full readiness with simple,
bounded code and clean resource ownership. Never infer a 10/10 score from a small
passing test batch. Consult the latest scorecard acceptance before choosing the next repair; preserve
exact receipts and cancellation, and keep creative activation on the delivery track.

## Installed task deadline and catalog repairs, 2026-09-06

Read the master scorecard's latest installed acceptance and
docs/reports/harness/2026-09-06-TASK-DEADLINE-AND-CATALOG-REPAIRS.md. AR Codex/Grok authored the persisted
cooperative task deadline, pre-dispatch cancellation guard, timeout feedback and
typed orchestration catalog repair. This was exact-reply external bootstrap, not
autonomous portable promotion. 287 selected tests pass on each Windows/Linux;
52 installed-runtime tests and 6 host/29 contained candidate checks pass. The new
packaged catalog test catches the old bug. Actual main Codex and scoped Grok child
each complete one verified read/two model rounds with persisted 300s budget.
Normal codex-grok PID 21220, started 22:38:37.2110329Z, Video Editor dark/Ready,
broker 786 with zero task/process/activity/cleanup ownership. Startup 150.861s.
All four ports remain incomplete; creative offers 34/35 blocked unchanged. No local agent
models, creative installs or CLI/default changes. H07 broader controls/attachment
and H11 remain open; H13/H16 repaired boundaries accepted. Next H14 retrievable CLI
diagnostics, H15 alternate-provider accounting (live Grok slot omitted), H08 context
and H09/H10/H12 typed recovery, while continuing C01 mixed creative activation.
Do not replay any completed/rejected native identities in the checkpoint or QA
receipts, especially main-orchestration-catalog-smoke-20260906-01 and
grok-child-catalog-smoke-20260906-01. No active tasks remain.

## Prior checkpoint: Grok roles and creative activation, 2026-09-06

Read [CURRENT-ACCEPTANCE-PLAN.md](../../../CURRENT-ACCEPTANCE-PLAN.md) for every open user outcome
and [docs/reports/creative/2026-09-06-GROK-ROLES-AND-CREATIVE-ACTIVATION.md](../creative/2026-09-06-GROK-ROLES-AND-CREATIVE-ACTIVATION.md)
for the installed route API/tool/UI repair and actual native trials. AR authored
all production/test edits; external exact-reply bootstrap is not autonomous promotion.
71 backend/16 UI checks pass; manual child route creation and actual Grok child tools
pass. Grok's source-review timeout, stale-reference plan error and cancelled 24-read
UI-author overrun remain evidence. H07/H08 task budgets and source/test context need work.
All four ports remain incomplete; creative offers remain 34/35 blocked live.
Final normal codex-grok PID 22080, broker revision 714, zero task ownership;
Video Editor restored. No local models, new creative installs or CLI/default changes.
Do not replay any completed/cancelled identities listed in that checkpoint. Continue
bounded harness repairs and mixed creative runtime/content activation, then the
remaining library/model/UI/video acceptance in the plan.

## Installed Settings recovery and creative-tool continuation, 2026-09-06

Read docs/reports/creative/2026-09-06-SETTINGS-RECOVERY-AND-CREATIVE-TOOLS.md and artifacts/qa/startup-settings-20260906/.
AR authored one automatic startup Settings read after timeout/healthy Product State,
inline reconnect feedback and epoch/disposal/navigation guards. Installed app.js SHA
f31048a5c69e74d3e848354291a73e28e6703a58261921539c69e97356798f06 matches all three locations.
93 focused UI, 43 served-UI and separate 6 host/28 candidate checks pass. Native delayed
GET tests prove bounded automatic recovery/manual fallback with no mutation/replay.
Both Codex audits accepted; both Grok 4.6 xhigh reviews timed out 300s with no verdict.
Installation was tested external AR-reply bootstrap, not autonomous promotion.
Do not replay settings-startup-author/correction, settings-navigation-correction,
settings-startup-review01/02 or main-creative-readiness-20260906-01 identities.
Main Rocko completed 4 actual component tools; saved artifacts verify Whisper blocked
and the existing SoundFont's 3 files intact. Authoring-role missing tools do not imply
main tools missing. No creative install/model execution, CLI update or default change.
Final normal codex-grok PID 20868 started 2026-09-06T19:46:51.1432189Z; Chat dark/Ready/empty, broker revision
634, zero active ownership. Clean observation:static 104.447s, Welcome Settings
ready 122.158s, Chat 127.014s including explicit navigation 4.447s. Startup remains
slow. Earlier installation timing had a QA monitoring gap; do not use it as clean.
Continue managed creative activation (built-in/shared Python/native composition),
library/model acceptance, denser Install/Process views/results, measured startup and
Grok effort/deadline fit. All four ports remain incomplete. Read full report for QA limits.

## Installed replay/index efficiency continuation, 2026-09-06

Read docs/reports/harness/2026-09-06-REPLAY-AND-SOURCE-INDEX-EFFICIENCY.md and
artifacts/qa/startup-efficiency-20260906/. AR authored same-call mailbox size
reuse and exact workspace-relative artifacts/qa source-index pruning. Installed
hashes match both production modules at all three locations. Fixed real graph
replay improved from median 3.483s to installed 2.427s with identical full graph
hashes; no context/history reduction. Two full-workspace source refresh tests
previously timed out at 120s; now pass around 25s. Final relevant suites: 155 passed,
2 Windows platform skips; separate fixed evaluator: 6 host/28 contained checks pass.
Both actual native Codex/Grok reviews approved supplied source with exact hashes.
All source/test edits were exact AR-reply external bootstrap, not portable promotion.
Do not repeat completed mailbox-efficiency/index-qa-boundary author/review IDs.
Final normal codex-grok PID 18396 started 18:53:29 UTC, main Chat dark/Ready/empty,
broker revision 588 and zero active ownership. Retained review is visible in native
Process; original archive search events/hashes survive. Startup remains slow:
installation static 93.544s, unchanged restart 86.982s. Both passive interactivity
probes had QA navigation assumptions/errors; do not claim clean total Chat-ready
timings or reuse wait-ready.py without repair. Explicit later Chat navigation: 3.562s.
Welcome showed a real initial Settings timeout; manual Retry Settings restored
Ready in 0.275s, but automatic startup-read recovery remains open. Continue measured
startup/context work, then managed creative activation and broader donor/UI/video
acceptance; tall job cards and missing saved-result links remain. No new creative
install/model execution, CLI update, main Chat Send or default-model change.

## Installed Process-truth continuation, 2026-09-06

Chris authorized the next priorities. Evidence: artifacts/qa/process-truth-20260906/.
AR authored backend lifecycle/cleanup truth and Process job-first disclosures.
85 focused Python and final 27 UI tests plus 6 host/28 contained candidate checks
pass. These changes are installed; all six source/package hashes match.
Read docs/reports/harness/2026-09-06-PROCESS-TRUTH-AND-LATENCY.md. Codex and Grok4.6 xhigh review01
accepted the backend scope but rejected an asynchronous toggle/redraw race.
AR request process-ui-correction-20260906-01 repaired it and added a regression;
process-ui-fixture-20260906-01 completed the strict test client interfaces.
The race reproduced before repair and passes after; review02 accepted the
corrected boundary. Actual native disclosures, keyboard access, same/different
run behavior and retained revision 11/unknown-stage truth pass. Do not repeat
completed author/review IDs. Normal codex-grok PID 19664 started 18:09:50 UTC;
final Chat is Ready/dark/empty with zero active resource ownership. Static UI
took 94.834 seconds; initial selector hydration exceeded a further 30-second check.
Read-only performance traces confirm the prior tiny Chat sent 115,402 context
bytes/150,497 request bytes, with 49,424 native-CLI cumulative input tokens.
The six read probes were idle despite the helper's during-author filename;
their retained conditions correction records broker evidence. Do not report
these as concurrency tests. Context selection and startup profiling remain next;
do not lower global context caps or remove full searchable history blindly.
This bounded pass is complete. No creative install, CLI update, main Chat Send
or model-default change occurred; broader retries/recovery, tested updates and
promotion, managed creative activation and donor/UI acceptance remain open.

## Installed retry/recovery repair, 2026-09-06

Chris authorized continuation of the expanded priorities. Current pass:
docs/reports/harness/2026-09-06-RETRY-AND-RECOVERY-REPAIRS.md and
artifacts/qa/retry-recovery-20260906/. AR authored cancelled-child reconciliation,
bounded pre-launch EAGAIN retries, stdin deadline/cancellation handling and
terminal retry feedback. These changes are installed; all six source/package
hashes match. Normal codex-grok PID 8664 started at 17:22:09 UTC.
First native Codex/Grok4.6 xhigh review blocked installation on two remaining
lifecycle defects. AR request native-lifecycle-author-20260906-01 repaired both;
138 Windows tests plus 24 subtests pass, with the Linux-only case separately
passing on Linux. Real reproductions now close pipes and stop the descendant.
Round02 Codex accepted; Grok timed out without a verdict (typed durable event).
Round03 accepted the revised lifecycle scope with verified output hashes.
Native retained-operation recovery changed the cancelled review child from
cancel_requested to cancelled (revision 10 to 11) without executing work; a
repeat leaves revision 11 and saved outputs unchanged. Actual main Chat Send
completed, and final UI is dark/Ready/empty with zero active resource ownership.
Do not replay completed author/review/chat IDs. Evidence capture is complete.
Next: correct misleading Process lifecycle/cleanup projection, improve measured
context/startup/transport latency and extend only provably safe provider retries.
One retained-context tiny chat used 49,424 input tokens and showed 37.7 seconds;
normal static UI startup took 96.701 seconds. Neither is a performance pass.
Broader upstream retries, startup recovery, updates, promotion and creative/UI
acceptance remain open. Production changes must continue to be AR-authored.

## TQ baseline and reliable-model continuation, 2026-09-06

Chris authorized continuation of the reported priorities and clarified that TQ
is a baseline: AR must become a substantial improvement. Explicitly establish
which useful behaviors are retained, replaced with tested AR improvements, or
still missing/unverified. Retry/recovery/model-update work alone does not close
baseline, creative or UI completeness. Read TQ-BASELINE-AND-AR-ACCEPTANCE.md.
Current evidence is artifacts/qa/harness-baseline-20260906/.
AR authored the explicit Codex reasoning repair; it is installed and its focused
checks pass. Actual Astra medium selection and two small native trials passed,
including a self-build status tool call. Read
docs/reports/harness/2026-09-06-BASELINE-AND-CODEX-REASONING.md for evidence and review limitations.
Normal codex-grok is restored, PID 12388 at 15:53:48 UTC, on dark main Chat
with an empty composer and zero active resource ownership. Astra was a temporary
trial, not a change to normal defaults. No CLI update or creative install occurred.
Continue AR-authored production changes and external verification. Bounded model
retries, exact restart reconciliation, tested CLI updates and portable promotion
remain in scope alongside desired TQ breadth and creative/UI acceptance.
Do not claim 10/10 or whole-port completion from a bounded repair or ledger.

## Power-restart and stability continuation, 2026-09-06

Chris reported a power outage/system restart and authorized restoration and
continuation of the existing campaign. Do not investigate the power failure.
Read FOUR-DISTRO-STATUS.md and
docs/reports/harness/2026-09-06-STABILITY-AND-ACTIVATION-CONTINUATION.md for the current checkpoint.
Rocko-authored guardian diagnostics, connection feedback and disconnected chat
controls are installed and verified by an actual backend pause/resume. Final
native Codex/Grok4.6 xhigh review approved the supplied code. Exact source and
guardian installation were external bootstrap, not portable promotion.
Normal codex-grok launch PID6380 at15:09:40 UTC is open on main Rocko Chat,
dark1441 x901, empty composer and zero active resource ownership.
Creative managed activation, broader UI/video parity, unattended recovery and
promotion remain open. No new creative install/model run occurred in this pass.
Retain the AR authorship, no-local-agent-model and bounded resource requirements.

## Resumed four-distro/UI/library/self-build campaign, 2026-09-06

Chris requested an honest current completion assessment and continuation of
native UI testing, creative-library completeness/installation testing, and AR
self-building through the latest harness fixes. This resumes the broader
campaign beyond the previous two priority repairs. Read `FOUR-DISTRO-STATUS.md`
as the current status entry point. Never report a bounded repair, source
inventory, isolated install/import, or static gate as whole-port completion.
AR continues to author production/library changes; external QA diagnoses,
checks outputs, reviews exact requests and records any required bootstrap.
No local agent models; creative candidate installs and selected model tests
remain authorized. Evidence: `artifacts/qa/port-continuation-20260906/`.
The continued pass is recorded in `docs/reports/audits/2026-09-06-FOUR-PORT-CONTINUATION.md`:
18 native tabs and 19 speech control sets checked; 34 of 35 live creative
offers still blocked; isolated nano-vllm install/CPU probe passed; AR's real
patch/test proposal and preparation passed all three native candidate checks.
Two unexplained backend stoppages, recovery UX, creative activation and broader
donor/UI parity remain open. Exact AR transport/mailbox repairs use recorded
external bootstrap; no unattended portable promotion is claimed.

## Priority harness repairs, 2026-09-06

Chris authorized the priority fixes identified by the double-back audit. This
bounded pass covers automatic chat context checkpoints and mandatory behavioral
self-build qualification, including failure recovery, independent review,
resource limits and native verification. AR authors production changes; external
Codex diagnoses, tests, reviews and applies exact AR replies as recorded bootstrap.
Keep historical receipts and source policy intact. Creative activation, broader
UI parity and unattended portable promotion remain separate campaign work.
Current evidence: `artifacts/qa/harness-priorities-20260906/`.
The bounded pass is complete and installed; read
`docs/reports/harness/2026-09-06-HARNESS-PRIORITY-REPAIRS.md` for native results, authorship and limits.

## Latest-code double-back audit, 2026-09-06

Chris requested a double-back audit and bug fixes for the latest code written by
Rocko. Review the recorded recent changes and compatibility forks, reproduce
material regressions, have AR author production repairs, and verify the final
installed behavior. Keep this pass within the latest-code audit; broader UI,
creative and autonomy work remains the ongoing campaign. The completed bounded
pass and remaining limits are recorded in
`docs/reports/audits/2026-09-06-ROCKO-DOUBLE-BACK-AUDIT.md`.

## Harness autonomy and explicit Grok reasoning, 2026-09-05

Chris resumed implementation after the questions-only discussion. Diagnose the
causes limiting unsupervised self-construction, have Rocko author harness
repairs, explicitly select and verify higher Grok reasoning, and continue the
creative installation/runtime and four-donor UI campaign. Record actual model
and reasoning settings rather than assuming configured defaults mean low or
high effort. Preserve resource bounds, cancellation, candidate qualification,
review, recovery, and Rocko-led authorship. No new platform goal is requested.

## Hugging Face access and download transport, 2026-09-05

Chris requested saving a Hugging Face token for models that require one and
using "het". The assistant asked whether this means Hugging Face Xet; absent
clarification, Xet is the working interpretation. Keep this within the creative
library/model campaign. Use AR's existing encrypted credential authority and
provide local UI setup; never expose the saved token in model context, ordinary
UI metadata, logs, download arguments or redirects to other origins. An
orchestrator must be able to use the configured access for authorized model
discovery/downloads without reading the raw token. Token setup and actual Xet
transfer support require separate evidence; the current raw HTTPS worker does
not establish Xet support.

Continuation evidence is in `docs/reports/creative/2026-09-05-HF-ACCESS-XET-CHECKPOINT.md`.
Rocko authored encrypted local token setup and optional Xet transport. Native
synthetic-token checks and a real small Xet transfer pass; SDK activation in the
live shared graph remains separate from candidate qualification.

The subsequent continuation is `docs/reports/creative/2026-09-05-F5-AND-WORK-PAGING-CHECKPOINT.md`.
The F5 compatibility candidate now passes data-loading and basic computation;
Work inventory paging and focus repairs are tracked there. The overall library
and UI campaign remains open, with the same Rocko-led authorship requirements.

## Library installation and UI completion follow-through, 2026-09-05

Chris renewed the instruction to finish hands-on UI testing and check every
creative library's installation before testing a small selection of creative
models. This authorizes creative package and selected creative-model downloads
and execution; agent inference remains Grok CLI, Codex CLI, or OpenRouter.
Compare user-adjustable controls and workflows against all four Linux donors,
use actual controls and screenshots, and keep resource cleanup and interactive
responsiveness part of acceptance. Stay within this campaign; use simple,
maintainable fixes. Chris explicitly repeated that AR must work on itself:
Rocko authors product changes, while the external assistant diagnoses, reviews,
and verifies them. Report self-build limitations and externally applied
Rocko-authored bootstrap changes accurately.

## Creative-library campaign and Linux video editor, 2026-09-05

Chris requested broader UI and general-task diagnosis, actual testing of all
creative libraries, and Rocko-authored repairs/additions to exercise its own
self-awareness and building features. The campaign includes manual and
conversational setup, model discovery, actual outputs, and resource behavior.
Chris specifically asked whether the Linux Video Maker Editor has been fully
ported and requested attention to it now. Verify editing, preview, timeline,
and export against the Linux donor; preserved source and backend contracts do
not establish UI parity or a fully working port. Keep Grok CLI involved in
review and additional suitable roles. No local agent models, no toasts, no
persistent goal without explicit request. Current campaign evidence is under
`artifacts/qa/creative-campaign-20260905/`; the work is still in progress.

The continued pass installed Rocko-authored video trim/title/preview repairs,
read recovery and clearer creative result feedback. Real manual video export
and repeat beat analysis pass. Grok authored the content-reuse repair; the
complete beat/attachment batch passes 67 tests. Read the campaign report for
the remaining partial video port, blocked optional engines, context limits,
and the UI-session ownership problem hiding older beat jobs after restart.
The continuation repair gives new jobs a durable local owner and verifies
native saved-beat lookup after restart; older session-owned jobs still need
recovery handling. The app remains open and idle; no full-library qualification or
promoted portable is claimed.

## Rocko-led self-build and expanded Grok roles, 2026-09-04

Chris directed that Agent Rocko perform the self-build work itself while the
external coding assistant monitors, verifies, and debugs the product. Exercise
the actual product orchestration and candidate workflow instead of silently
implementing the next feature outside Rocko. Give Grok CLI more main, worker,
and review roles to observe its behavior. Codex CLI and OpenRouter remain
authorized; local model execution remains excluded. Preserve exact candidate,
qualification, review, and guardian promotion boundaries and report failures
honestly. Existing authorization to repair and debug still applies.
Current evidence and the first installed Rocko-authored bootstrap repair:
`docs/reports/harness/2026-09-05-ROCKO-LED-SELF-BUILD.md`. The user subsequently authorized restoring
processes after a power outage and explicitly excluded investigating the outage.

## Optional Canvas beside chat, 2026-09-04

Chris authorized addressing the remaining audit concerns and requested an
optional, resizable Canvas immediately to the right of chat, comparable to TQ.
Keep chat spacious when closed; keep the full Canvas workspace for larger work.
The companion should show active content and useful browser feedback without
squeezing the full editor into a narrow column. Preserve readable layouts on
small windows. Browser automation is an intended future use of this Canvas.
Continue the no-local-model and no-toast requirements above older guidance.
Current implementation and evidence: `docs/reports/ui/2026-09-04-CHAT-CANVAS-REPAIRS.md`.

Chris also requested that contents expand with the whole app window when it is
resized. Use the available workspace width and height; avoid fixed outer width
caps while retaining readable text and usable minimum pane sizes.
The supplied wide-window screenshot clarified that the inner message column
also must expand. Remove its centered 980-pixel column and 780-pixel bubble
caps; keep assistant replies left aligned and user messages right aligned.

## Connected orchestration smoke and requested restart, 2026-09-04

The user authorized checking manual and conversational creative installation,
model search, main/sub-orchestrator planning and execution, completion return,
and searchable history beside working context. Use Grok CLI, OpenRouter, and
Codex CLI only for model execution; no local models in this pass. The user then
requested a pause to restart after updating Codex CLI, then explicitly resumed
the smoke checkpoint. Read `docs/reports/harness/2026-09-04-ORCHESTRATION-SMOKE-REPAIRS.md` for current
results; the restart checkpoint is historical. The resumed pass installed and
verified history search and manual/conversational SoundFont installation.
Manual and conversational two-worker runs now pass independent review, actual output return and measured concurrency. Final UI/restart checks pass, including narrow expanded layouts and saved-result retrieval. AR remains open and idle on the OpenRouter qualification profile; broader gaps are recorded in the repair report.

While watching the native UI, Chris specifically reported clutter and panels
shrinking other areas until they became confusing. Expanded activity and exact
approval details must preserve the conversation's usable space. Check actual
expanded layouts, narrow widths, closing controls and keyboard behavior, not
only static labels. The resumed pass introduced native dialog side panels and
collapsed Process/Team/Manage forms; live layout evidence is in the repair report.

## UI feedback and audit repairs authorized, 2026-09-04

The user has now authorized fixing the initial reconnaissance findings and
improving the full UI. The interface must clearly explain current activity,
progress, tool calls, failures, and recovery, with expandable detail comparable
to the useful TQ chat feedback. Prefer contextual and retained feedback; avoid
toast pop-ups. Tasteful animation is authorized when it communicates state or
progress, with reduced-motion support and no invented progress or distracting
decoration. This supersedes the preceding audit-only boundary, while retaining
optional heavy-component choice, process ownership, exact evidence, and the
prohibition on creating a persistent goal without an explicit request.

Implementation and verification for this directive are recorded in
`docs/reports/ui/2026-09-04-FEEDBACK-AND-EFFICIENCY-REPAIRS.md`. Do not infer that the four donor
qualification programs or a new promoted portable are complete from these
source/runtime repairs.

Last updated: 2026-08-30

This file is the durable, current record of the user's corrections,
requirements, and architectural intent for the full Agent Rocko build. Read it
immediately after `START-HERE-FULL-BUILD.md` and before relying on older plans,
inventories, assessments, or ADRs.

When this file conflicts with an older project document, this file records the
newer direction and takes precedence. The current user's latest instruction
always remains the highest authority.

## Final product

Agent Rocko is to become one unified Linux distro. It is not intended to be a
Windows wrapper around several WSL applications, four products placed beside
one another, or a permanent federation of the donor systems.

The final distro combines the applicable capabilities of four donor distros:

1. TQ Server: agent harness behavior, model/provider use, coding, research,
   browsing, orchestration, and chat capabilities.
2. Omni Studio: image, video, audio, music, multimodal, ComfyUI, model, and GPU
   capabilities.
3. TTS Server: speech synthesis, voices, speech recognition, audio processing,
   jobs, and project capabilities.
4. Video Maker Editor (VME) distro: media projects, library, canvas, timeline,
   editing, audio generation, quality processing, and rendering capabilities.

The separate VME Windows build is out of scope and must be ignored. Do not
inspect, modify, migrate from, depend on, or treat it as the supported VME
source unless the user explicitly changes this instruction.

The unified product is expected to provide one coherent Agent Rocko experience,
including one interface and chat, one architectural contract, shared projects
and artifacts, shared capability/model discovery, coordinated scheduling and
resource management, supervision and recovery, updates and installation, and
shared settings, storage, credentials, models, and workflows where applicable.

The donor distros are sources of proven capabilities and implementation
knowledge. Temporary migration scaffolding does not define the endpoint. The
completed Agent Rocko distro should not require the four donor products to
remain installed and operating as separate products.

## Unified bridge and API ingress

Agent Rocko must present one unified user-facing bridge/API ingress rather than
requiring the user to expose, remember, configure, or secure separate TQ,
Omni, TTS, and VME API ports.

This is not a newly introduced requirement. It reaffirms the existing plan in
`docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` section 24 ("Unified external ingress and
managed internal service ports"), the approved and implemented transport-neutral
foundation in `docs/decisions/0007-local-first-shared-ingress.md`, and the
shared-ingress build status in
`docs/research/design/AGENT-ROCKO-MENTOR-ASSESSMENT-AND-BUILD-PLAN.md`. Those sources already call
for one stable Rocko address/door and reject making users remember every
backend port. Current AR shared-ingress code is the foundation of this final
product behavior; the remaining socket proxy, authentication, streaming, and
publication layers must complete it without creating competing ingress
authority.

The Agent Rocko UI, chat, automation clients, and approved external callers
should connect through one configurable AR endpoint. HTTP, streaming, and
real-time/WebSocket behavior should share that ingress where practical. The
ingress owns authentication, capability discovery, request routing, operation
identity, progress/events, artifact access, cancellation, and error projection
for the capabilities behind it.

Internal implementation boundaries must not become additional public API
surfaces. Use direct in-process calls when components share the main runtime.
If a narrowly isolated compatibility component is unavoidable, prefer private
Linux IPC such as a Unix-domain socket. A loopback-only internal port is
acceptable only when an upstream component genuinely requires it; it must be
AR-managed, undiscoverable as a user-facing API, and not exposed outside the
distro. The default installed product should therefore require only the single
AR ingress port, not a range of donor-service ports.

## Python and dependency doctrine

The target is one Agent Rocko-owned Python installation in the Linux distro.
Agent Rocko is built into that Python installation directly; a virtual
environment is not the default or expected deployment.

Dependencies brought from TQ, Omni, TTS, and VME must be reconciled and shared
whenever applicable rather than automatically preserving the historical
distros' duplicate Python installations, environments, or dependency sets.
This is especially important for the large, overlapping TTS and Omni library
stacks.

The required order of approach is:

1. Establish the common Agent Rocko Python and dependency baseline.
2. Share compatible libraries, compiled dependencies, model infrastructure,
   caches, and system tools.
3. Update, adapt, or patch migrated components to use that baseline.
4. Prove an incompatibility before adding isolation for it.

A small separate venv or alternate compatibility environment is permissible
only if a dependency conflict is genuinely irreconcilable. The user hopes this
will not be necessary. Any such environment must be a narrow, documented,
Agent Rocko-owned exception for the affected component, not a recreation of an
entire donor distro environment and not the default architecture.

The AR Python is not selected by inheriting the version bundled in an older
donor distro or the Linbox Ubuntu bootstrap. Because AR is a new distro, choose
the newest stable CPython maintenance line that the unified dependency graph
can actually qualify. Prerelease Python versions are not eligible for the
production baseline. Qualify newest-first, including native/CUDA wheels and
real imports and execution—not package metadata alone—and fall back one stable
line only when a required dependency provides concrete evidence that it cannot
run on the newer line.

As of 2026-08-27, the newest stable CPython release is 3.14.7 (released
2026-08-05 and in bugfix/maintenance status). Python 3.15 is still prerelease.
The AR primary qualification target is therefore 3.14.7. Python 3.13.15 is the
first compatibility fallback, not a coequal default. Python 3.12 from Ubuntu
24.04 is bootstrap history and must not become the AR runtime accidentally.
Sources: `https://www.python.org/downloads/release/python-3147/` and
`https://devguide.python.org/versions/`.

## Consolidation, not distro stacking

Agent Rocko is not constructed by appending, layering, mounting, or launching
the four donor distro installations on top of one another. It is a new,
AR-owned Linux distro assembled once from a deliberate common baseline.

TQ, Omni, TTS, and the VME distro are capability and implementation donors.
Their applicable source, setup knowledge, system packages, models, tools, and
workflows must be reviewed and migrated into the one AR filesystem and runtime
architecture. Historical donor launchers, duplicate operating-system payloads,
duplicate Python installations, duplicate environments, duplicate libraries,
and donor-specific public ports are not inherited merely because they existed
in the source distro.

The convergence process must determine the union of genuinely required
capabilities, remove redundant packages and services, reconcile compatible
versions, and install each shared dependency only once where practical. The
result should be lean relative to four combined distro installations while
remaining complete as one product. Any retained isolation must be the smallest
proven technical exception and remain private and AR-owned.

Because AR is a fresh distro, donor package versions, pins, base images,
directory layouts, setup scripts, and compatibility workarounds are historical
evidence rather than automatic requirements. Start from currently supported,
stable upstream releases and a clean AR-owned dependency graph. Prefer modern
security-maintained packages and APIs, adapt migrated source when reasonable,
and carry an older donor pin forward only when a required AR capability fails
with the current shared baseline and the incompatibility is reproduced and
documented.

Do not clone donor root filesystems or copy donor venvs into AR as a shortcut.
Extract the capability, source, models, configuration knowledge, native-system
requirements, and proven behavioral tests that remain applicable, then build
them into AR once. This fresh-start freedom applies to the Linux base, Python,
CUDA/user-space libraries, Torch, Transformers, media/audio packages, web
frameworks, and supporting tools. "Latest" means the newest stable combination
that passes the complete AR qualification, not prerelease churn or blind
upgrades without working wheels and representative execution.

The Linbox child mechanism is used to package and persist this single AR Linux
distro. It must not be used to package four donor children inside an Agent
Rocko shell.

## Self-contained distro and lifecycle ownership

The portable Agent Rocko package must be completely self-contained for AR's
application and runtime dependencies except for obvious host-provided
primitives that cannot reasonably be embedded, such as the compatible Windows
and WSL platform used by the Linbox host. A destination machine must not need
the TQ, Omni, TTS, or VME donor distros, their venvs, their live VHDX files, or
unrecorded software from the development machine.

Self-contained means the AR package carries either an initialized Linux rootfs
or the deterministic offline-capable materials needed to create it, plus AR's
code, system libraries, direct AR-owned Python installation, Python packages,
native tools, UI/static assets, configuration defaults, and required runtime
support. Large optional models and user-created data may use an explicit
managed acquisition or external-storage policy, but missing optional content
must not be confused with an undeclared runtime dependency.

Agent Rocko must own its complete runtime lifecycle. Its UI/host must provide a
clear shutdown control comparable to the existing child applications. Stop
must terminate the AR supervisor and all processes, workers, model servers,
media jobs, subprocesses, and private compatibility services belonging to the
AR Linux distro. The shutdown path must be bounded, attempt graceful
termination first where appropriate, escalate when processes do not exit, stop
or terminate the AR WSL distro as the final containment boundary, and prove
that no AR-owned process remains. Closing only the UI or the public listener is
not a successful shutdown.

Startup and shutdown must be repeatable without stale PID files, listeners,
locks, orphaned GPU work, or processes from an earlier run. AR shutdown must
target only the AR-owned distro/process tree and must not terminate unrelated
Linbox or WSL distros.

## Legacy-directory policy

The current repository `.venv`, historical build outputs, caches, migration
material, and other older directories are not automatically part of the new
distro. Each must be classified as source-of-truth, development-only,
historical/recovery evidence, generated output, or obsolete before packaging.

The former repository `.venv` was development/test tooling only and has now
been retired from the top level into ignored recovery state after its package
set and recovery path were recorded. It is not the target runtime, is not
copied into the portable distro, and does not determine the canonical distro
dependency graph. The target Linux runtime installs into the AR-owned system
Python directly unless a narrowly scoped incompatibility exception is proven
and documented. No legacy directory may be deleted merely because its name
looks old; ownership, references, and a replacement or recovery path must be
established first.

## Where the build happens

Continue the full build directly in `E:\AgentRocko`.

TQ was previously used as the place to work out the AR build, find bugs, and
improve the harness. That phase is sufficiently mature to proceed with the
actual AR project. Do not continue building AR inside or through TQ. TQ remains
a donor/reference for the harness and other proven capabilities that must be
brought into the Agent Rocko architecture.

## Scope-comprehension gate before further implementation

The full build is large, and completing a reading list is not sufficient proof
that the builder understands the endpoint. Before further implementation, the
builder must reconcile the complete final-product scope against the maintained
plans and this current directive record. Do not substitute an interim migration
topology for the intended finished product.

The 2026-08-27 discussion exposed four comprehension failures that must not be
repeated:

1. Treating the separate VME Windows build as the donor instead of ignoring it
   and using the VME distro.
2. Treating historical or transitional runtime isolation as the desired final
   architecture instead of unifying Python and dependencies wherever possible.
3. Assuming a conventional application venv even though the intended distro
   build installs into its Agent Rocko-owned Python directly.
4. Presenting unified bridge/API ingress as a newly added requirement even
   though it was already explicit in the design concepts, build plan, and
   approved shared-ingress ADR.

These errors demonstrate that older migration guidance, inventories, and
preservation-stage decisions can obscure the final target even after they have
been read. The builder must identify such conflicts explicitly, distinguish
temporary construction boundaries from endpoint requirements, and trace each
major scope conclusion to its governing source or newer user correction before
starting the next build phase.

## Documentation protocol

All future substantive project discussions must be written to a durable file
for easy reference. Record requirements, corrections, decisions, assumptions,
scope changes, and important implementation conclusions as they arise. Update
this file for governing product/build directives and use an appropriate ADR or
focused project document when implementation detail needs a more specific
home. Link any such record from here when it changes or qualifies these
directives.

Do not rely on chat memory alone for a material decision.

## Linked current audits

- `docs/reports/audits/2026-08-27-AR-CODEBASE-AND-PLAN-ALIGNMENT-AUDIT.md` records the verified
  current implementation, plan lineage, defects, drift, reusable foundations,
  and recommended correction order. It found that the code closely followed
  the original F0/ADR program but allowed transitional donor topology to become
  executable constraints and advanced too far into contract-only TTS work
  before proving one real unified Agent Rocko path.
- `docs/reports/audits/2026-08-27-AR-PRE-BUILD-REPAIR-REPORT.md` records the completed correction
  gate, exact product/port/package changes, local verification evidence, Linux
  lane status, and the full-build work that remains.
- `docs/reports/runtime/2026-08-27-LINBOX-CHILD-TEMPLATE-BUILD-PATTERN.md` records the verified
  mechanism used to generate the existing portable Linbox child applications:
  a child host folder, `app.json`, Linux bootstrap or initialized snapshot, and
  a child-local persistent WSL distro. Agent Rocko must use that packaging
  mechanism for one unified AR Linux distro, not preserve four donor children.
- `docs/reports/runtime/2026-08-27-AR-PORTABLE-DISTRO-BUILD-STATUS.md` records the current portable
  package foundation, Python 3.14.7 target, shutdown implementation,
  legacy-directory classifications, incomplete staging outputs, and the exact
  qualification and assembly gates still open.

## Audit-derived pre-build repair gate

The 2026-08-27 codebase audit concludes that a bounded repair phase is needed
before broad full-build feature work resumes. This is not a rewrite and must
not discard the strong existing contract, authority, checkpoint, ingress, or
TTS foundations.

Status: completed for the corrected foundation on 2026-08-27. See
`docs/reports/audits/2026-08-27-AR-PRE-BUILD-REPAIR-REPORT.md` for implementation and verification
evidence. The full-build work listed after the gate remains open.

The pre-build repairs are:

1. Preserve a reviewed, recoverable snapshot of the current verified dirty
   implementation without resetting or losing any work.
2. Reconcile the active documentation and ADR statuses so historical F0
   isolation and VME Windows assumptions cannot continue directing new code.
3. Repair the service-identity spine so Agent Rocko can identify itself and the
   architecture is not permanently limited to the four donor service IDs.
   Version or migrate affected schemas and durable projections deliberately.
4. Separate historical donor inventory from the installed Agent Rocko product
   registry. Remove the VME Windows product and mandatory `preserve_runtime`
   topology from active AR configuration and tests.
5. Make supervision authority state genuinely immutable and make its public
   reconstruction fail closed like the newer authorities.
6. Unify the public operation CLI, repository vertical slice, checkpoint, and
   served UI around one semantic state path rather than incompatible checkpoint
   families.
7. Re-run the complete Windows gates and add at least a basic target-Linux
   qualification lane for the repaired foundation.

Concrete model/provider execution, the TQ-derived harness, the real unified
HTTP/WebSocket ingress, OS supervision, hardware observation, creator
capabilities, dependency convergence, and Linux distro assembly are not
pre-build repairs. They are the first dependency-ordered parts of the full AR
build after this repair gate passes.

## Clarifications recorded on 2026-08-27

- The work has moved from using TQ to work out the build to finishing Agent
  Rocko directly.
- TQ, Omni, TTS, and VME are all donor distros being brought together as one.
- VME's separate Windows build is ignored; the VME distro is the source.
- The final deliverable is itself a unified Linux distro.
- Dependency sharing is a product requirement, not merely a packaging
  optimization.
- The intended default is one distro Python, installed into directly, with no
  venv.
- A narrowly scoped venv remains an undesirable last-resort exception for a
  dependency set that is proven unable to coexist, particularly while
  reconciling the large TTS and Omni stacks.
- The bridge and API are unified behind one user-facing Agent Rocko ingress so
  the user does not have to keep many donor-service API ports open. Any
  unavoidable internal endpoint remains private and AR-managed. This was
  already explicit in the design plan and ADR 0007; the discussion reaffirmed
  it rather than originating it.
- Earlier language implying four permanent runtime islands, several default
  Python environments, or the VME Windows product does not describe the
  corrected final target.
- AR is built as a new lean Linux distro from the reconciled requirements of
  all four donors. It does not append or layer the four already-built donor
  distros. Shared Python, libraries, system dependencies, models, storage, and
  services are installed once where compatible, and redundant donor packaging
  is left behind.
- The portable AR package must carry its application/runtime dependencies and
  must not rely on donor distro installations or accidental development-machine
  state. Host Windows/WSL primitives and explicitly managed optional models or
  user data are the only expected external categories.
- AR requires a visible shutdown action that ends the entire AR process tree
  and then uses its own WSL distro as the containment boundary, without
  disturbing other distros.
- The retired Windows development `.venv` is not copied into or used as the
  architecture of the distro. Its recorded recovery copy is ignored and
  excluded. Other older directories must be audited and classified before
  retention or removal.
- The new distro is not bound to donor-era Python versions. Qualification
  starts with current stable CPython 3.14.7 and may move to 3.13.15 only for a
  proven required-dependency incompatibility; prerelease 3.15 and incidental
  Ubuntu 3.12 are not production choices.
- The same fresh-start rule applies beyond Python: donor pins and distro-era
  workarounds are not copied forward by default. AR selects a current stable
  shared stack and retains an older version or isolation boundary only after a
  real required capability demonstrates the need.
- The fresh-distro policy is now active in the build recipe: AR's first
  qualified shared foundation uses one direct CPython 3.14.7 interpreter and
  an AR-owned current-version constraints lock. The lock is qualification
  evidence and may advance as donor engines are migrated; it is not an
  obligation to preserve older donor versions.
- No venv or second Python has been needed by the combined TQ core,
  browser/data, Torch/vLLM, or common audio/TTS substrates. A future isolation
  exception remains prohibited unless a required concrete donor engine
  reproduces an irreconcilable conflict.
- The user is concerned that the builder does not yet hold the complete scope
  reliably. Reading completion alone does not clear that concern; a reconciled,
  source-traceable final-scope understanding is required before further
  implementation.

## Pre-build repair implementation decisions recorded on 2026-08-27

- A recoverable pre-repair archive was created at
  `.recovery/agent-rocko-pre-repair-2026-08-27.tar.gz`; its SHA-256 is
  `DA20285BC3AAEC52CF2B6FAB880BFBF40B4B76183204086516A782406AA8DE58`.
  It contains 728 source/configuration/document entries and excludes `.git`,
  `.venv`, build output, caches, and `.recovery` itself.
- Port `10190` was checked against current Windows TCP listeners and was free.
  It is now the dedicated default Agent Rocko ingress port on loopback.
- ADR 0010 records the installed product identity `agent_rocko`, the Linux
  distro target, the direct/no-default-venv Python doctrine, the single-ingress
  contract, and the explicit non-claim that unimplemented WebSocket,
  authentication, dependency convergence, or distro assembly is complete.
- `config/product/agent-rocko.json` is the active product manifest at schema
  version `2.0.0`. The initial portable foundation targets AR-owned CPython
  `3.14.7`, currently the newest stable maintenance release. Its status remains
  `dependency_qualification_required` until the four donor dependency graphs,
  native wheels, imports, and representative execution pass together. The
  Ubuntu base's Python version is not the AR Python authority.
- The former F0 donor service registry and schema were preserved verbatim as
  `config/migration/f0-donor-service-registry.json` and
  `contracts/migration/f0-donor-service-registry.schema.json`. They are
  historical migration evidence and no longer installed runtime
  configuration.
- The public `operation run` and `operation resume` commands now use
  `RepositoryVerticalSliceOperation`, the same atomic checkpoint family read by
  `operation status` and the served UI. The legacy single-assignment runner is
  retained only as an internal compatibility/foundation surface, not the
  public execution path.
- `agent-rocko serve --checkpoint <path>` is the canonical ingress command.
  It binds `127.0.0.1:10190` by default and serves the UI, health, product,
  state, and event reads on one listener. Non-loopback binding is rejected
  until authentication is implemented. The unauthenticated local projection
  update endpoint is disabled by default.
- The product manifest and 43 active foundation/product/spine schemas are now
  included in wheel data. Historical migration registry/schema files are not
  installed.
- `.github/workflows/linux-foundation.yml` adds Python 3.10 and 3.13 Linux
  qualification for product validation, lint, the complete deterministic test
  suite, and wheel construction. This tests the currently declared supported
  range; it does not select the final canonical distro Python, which remains
  pending donor dependency qualification.

## Historical portable Linux artifact status clarification

At the earlier checkpoint on 2026-08-27, no bootable, installable, or exportable
portable Agent Rocko Linux distro artifact existed in the workspace. This is a
historical statement and is superseded by the proof-rootfs and qualification
record below.

Do not describe Agent Rocko as already having a portable Linux build until an
actual root filesystem/image/archive has been assembled and qualified through
install, boot/start, ingress, persistence, restart, and portability tests.

## Fresh distro implementation record, 2026-08-27

- A proof rootfs now exists, but it predates the corrected dependency lock and
  current donor-engine source. It is a qualification environment, not a final
  release artifact.
- The clean imported proof runtime uses `/usr/local/bin/python3.14` version
  3.14.7 directly. `sys.prefix == sys.base_prefix`; no venv or second Python is
  used.
- The combined TQ, ML/vLLM, shared audio, transferred TTS gateway, and first
  SpeechT5 engine dependencies pass `pip check` in that one interpreter.
- TTS runtime source was imported through a recorded allowlist into
  `engines/tts_server`. Donor setup/install scripts, public-port assumptions,
  venv/override environments, runtime data, models, outputs, caches, secrets,
  launchers, and VHDX content were excluded.
- AR now owns the TTS process lifecycle. The private engine uses loopback port
  18190 as an implementation detail; TTS model/schema/job/artifact/voice/audio
  and worker APIs are served publicly only through the unified AR ingress at
  127.0.0.1:10190. The private bearer token is injected server-side.
- The actual `agent_rocko.cli serve` lifecycle starts the private engine,
  health-checks it, serves the AR page and unified API, and wires the visible
  shutdown action to graceful engine/worker cleanup plus bounded exact-source
  fallback termination. Qualification proved exit code 0, both listeners
  closed, and no AR TTS process survived.
- SpeechT5 is the first real local synthesis engine qualified on the unified
  Python. It adds current PyArrow 25.0.1; all other imports are shared. Pinned
  managed model/vocoder/xvector content produced and served a valid mono 16 kHz
  WAV through port 10190 (4.744 seconds in the latest cold-worker run), then
  unloaded to zero workers and shut down cleanly.
- Optional model content remains AR-managed state outside the immutable base
  rootfs. `packaging/linux/prepare_speecht5_content.py` records exact content
  revisions and verifies the speaker-vector shape.
- Current official `kokoro` 0.9.4 declares Python `<3.13`; AR will not silently
  downgrade it or create a venv. It remains a separate forward-port review and
  does not displace the canonical CPython 3.14.7 runtime.
- VME Linux provenance is resolved to `E:\video-maker-editor`. The separate
  `E:\video-maker-editor-windows` packaging/staging tree remains excluded.
- Active donor migration proceeds capability-by-capability under the same
  shared runtime, unified-ingress, managed-content, and exact-cleanup rules.
- Omni migration has begun capability-by-capability rather than as a copied
  distro. Its workload limit control is now AR-owned and already applied to
  TTS workers: the Linux file-descriptor floor, optional cgroup v1/v2
  placement, fail-closed placement errors, empty-only cache reclaim, and
  unavailable-cgroup degraded mode are preserved. Real SpeechT5 was rerun after
  this transfer and still passed synthesis, unload, and zero-survivor cleanup.
- Omni no-weight placement is now a separate AR authority. It intentionally
  preserves three different execution families: dedicated audio workers are
  single-device, standalone models may use HF layer sharding, and Comfy-style
  workflows use physical component placement rather than an HF layer map. The
  live CPython 3.14.7/Torch 2.13/CUDA 13 proof used stable GPU UUIDs because
  CUDA logical order and `nvidia-smi` physical index order differ on this
  machine. This planner does not claim any concrete Omni model has executed;
  each engine still needs load/run/unload/exact-cleanup evidence.
- The first concrete Omni engine has now cleared that separate gate. MiniMax
  Music 3 runs in one dedicated RTX 3090 worker on the same direct CPython
  3.14.7 runtime. Stable Diffusers 0.40.0 replaces the donor's development
  override; no venv or second Python was added. AR owns the pinned
  Diffusers-only model subset as optional managed state, keeps the worker
  offline and private, and presents the model license before use.
- Real MiniMax generation passed twice: first at the private worker boundary,
  then entirely through the unified public ingress at 127.0.0.1:10190. The
  public API returned only an AR artifact URL, not its private state path. A
  stereo 44.1 kHz PCM-24 WAV was retrieved, the model unloaded, the visible UI
  shutdown route ran, ports 10190/18190/18291 closed, and no owned process
  survived.
- VME migration has now begun from `E:\video-maker-editor` without using the
  separate Windows build. The first AR-owned slice preserves `vme.project`
  version 1 current/named persistence, revision/change-token concurrency,
  atomic backups/recovery, bounded managed state, and guarded deletion behind
  public `/api/project/*` routes on port 10190. It adds no dependency, venv,
  interpreter, or VME listener.
- Direct CPython 3.14.7 Linux proof passed save, deliberate conflict, restart
  persistence, path redaction, guarded deletion, UI shutdown, and port closure.
  The public schema deliberately reports that full timeline semantics are not
  yet qualified; media ownership, canvas/editor UI, render preflight, FFmpeg
  jobs, artifacts, and preview/export parity remain upcoming VME gates. See
  ADR 0012 and
  `docs/qualification/2026-08-27-vme-project-public-ingress-cp314.json`.

## Fresh portable rootfs qualification record, 2026-08-27

- The first current-source portable baseline was emitted as generation
  `AgentRocko-0.1.0-20260827-114104` and is now canonical at the project root.
  Its `linux/rootfs.tar.gz` is
  11,093,053,440 bytes with SHA-256
  `99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`.
  This supersedes the earlier instruction not to describe AR as having any
  portable Linux build. It does not supersede the instruction to avoid calling
  the unfinished full Agent Rocko product complete.
- The rootfs contains one direct `/usr/local/bin/python3.14` version 3.14.7.
  `sys.prefix == sys.base_prefix`, no `VIRTUAL_ENV` is used, and the single
  installed dependency graph passes `pip check`.
- The artifact was independently rehashed and imported under an exact temporary
  qualification identity. Its installed `start.sh` ran twice and its installed
  `stop.sh` was idempotent. Health, product, and VME persistence were exercised
  only through 127.0.0.1:10190; 18190 and 18291 remained private lifecycle
  boundaries. Two UI shutdowns left all three ports closed and no AR-owned
  process alive.
- The TTS distro guard remained enabled. Qualification set its documented
  expected identity to the exact temporary name; production continues to
  default to `linbox-Agent_Rocko`.
- The temporary qualification distro and VHD were removed after the pass. The
  production name is intentionally unregistered so the portable host can import
  its own distro on first use. The empty qualification directory may remain
  because the local destructive-action guard refused its removal; it contains
  no VHD or runtime state.
- Durable evidence is
  `docs/qualification/2026-08-27-fresh-portable-rootfs-cp314.json`.
- The closing source-tree verification after the builder repair and external
  relocated qualifier reported 1,087 passed tests and 1 skipped test in 43.79
  seconds. The focused portable-contract gate reported 8 passed; Ruff and both
  PowerShell/Linux lifecycle syntax gates passed.
- The build exposed and repaired a bytecode-pruning bug: PowerShell `-Include`
  matched all staged files in this environment. The builder now filters only
  `.pyc`/`.pyo` extensions explicitly and requires critical staged files before
  any WSL build begins.
- This portable baseline is the platform for continued AR capability work. Full
  VME timeline/media/render/editor behavior, Omni Comfy and standalone sharded
  models, other Omni engines, remaining TTS engines, controlled vLLM execution,
  and TorchCodec model decoding remain real future gates.

## Root-level portable application correction, 2026-08-27

- A generated candidate under `build/portable` alone is not the user-visible
  Linbox child layout. The runnable envelope must be visible directly at
  `E:\AgentRocko`.
- The qualified host/runtime files are now promoted to the project root:
  `AgentRocko.exe`, `app.json`, `webview.dll`, `artifact-manifest.json`,
  `linux/rootfs.tar.gz`, and `linux/rootfs.setup_hash`.
- The root-level rootfs is the same qualified 11,093,053,440-byte file with
  SHA-256
  `99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`.
  It was initially an NTFS hard link to the qualified build record, avoiding a
  second 10.33 GiB allocation. The generated build-path link was later removed
  during authorized cleanup; the root-level filename remains the sole link.
- The old top-level `.venv` was not active and contained only Windows
  development/test tooling. Its exact package set is recorded at
  `docs/legacy/2026-08-27-retired-windows-development-venv.md`. It is retired
  into ignored recovery state and is not part of the portable app or Linux
  runtime.

## Directory-cleanup boundary, 2026-08-27

- A read-only directory audit found that the AR source/product layout should
  be retained, while old generated state under `build` should be cleaned in a
  separately authorized transaction. The user then explicitly authorized that
  cleanup, and it was completed on 2026-08-27.
- The largest obsolete item is the stopped AR-only proof distro
  `linbox-Agent_Rocko-qualify-20260827`, whose registry base path is
  `E:\AgentRocko\build\portable-work\qualify-20260827` and whose VHD occupies
  41,286,631,424 bytes. It is not the production distro or the fresh qualified
  distro. It must be unregistered before its directory is removed.
- The promoted `linux/rootfs.tar.gz` must remain. Its build-candidate name is a
  second hard link, so deleting the latter does not reclaim or endanger the
  root-level runtime when performed correctly.
- The obsolete proof distro was terminated and unregistered; `build`, 16
  checkout cache/metadata directories, the empty `.agents` directory, and the
  retired 56.47 MiB Windows development venv were removed. The unique repair
  smoke record was first preserved under `docs/qualification`.
- Observed E-drive free space increased by 42,880,733,184 bytes (39.94 GiB).
  The rootfs survived at its exact size and now has one canonical hard-link
  name. Neither the production AR distro nor any donor distro was registered,
  unregistered, or otherwise changed by the directory deletion phase.
- Exact audit and completion evidence is recorded in
  `docs/reports/audits/2026-08-27-AR-DIRECTORY-CLEANUP-AUDIT.md`.

## Optional heavy components and first-run installation, 2026-08-27

- Keep the base Agent Rocko distro lean. Do not preinstall every TTS engine,
  Omni/ComfyUI capability, inference engine, model backend, or external agent
  CLI merely because AR can support it.
- TTS and Omni/ComfyUI dependencies must be installed on demand through an
  AR-owned component manager, while sharing the canonical Python dependency
  graph whenever compatible. Optional installation must not create needless
  duplicate libraries or environments.
- TQ-derived inference choices—including vLLM, vanilla llama.cpp, and the
  required llama.cpp forks—must remain individually selectable optional
  components. A user may install none, one, several, or all of them.
- Codex CLI and Grok CLI must also be optional components rather than mandatory
  base-distro dependencies.
- First launch must show the user which expensive components, native builds,
  downloads, and updates are available or required for the capabilities they
  select. Expensive work must begin only after an explicit user choice, with
  size/cost/time expectations and visible progress.
- AR must track installed component versions and compatibility. When an AR
  build update requires an inference engine, fork, CLI, or heavy library update,
  the user must see that requirement and its reason before the update runs.
- Installing every optional component must not slow normal AR startup or load
  all engines into memory. Installed components remain dormant until selected;
  AR starts, supervises, and stops only the runtime needed for the active job.
- Preserve and adapt TQ's proven optional-install/update behavior rather than
  copying TQ's complete installed footprint into the base AR distro.

## Comprehensive operation and debug logging, 2026-08-27

- Every newly implemented AR operation and component must participate in one
  AR-owned, comprehensive logging system. Logging is a required foundation
  behavior, not an optional afterthought added only when a failure occurs.
- The durable debug record must make an operation reconstructable: timestamp,
  operation/session/job/component identity, selected capability and route,
  lifecycle and state transitions, inputs and resolved configuration, dependency
  and component versions, process/command launch, bounded stdout and stderr,
  return status, timing, retries/cancellation, resource placement and observed
  usage, artifacts and hashes, cleanup, warnings, exceptions, and stack traces.
- Logs must correlate public-ingress requests, internal listeners, supervisors,
  workers, installers/builders, inference engines, TTS, Omni/ComfyUI, VME, and
  external CLIs through stable identifiers so one job can be followed end to
  end across processes and restarts.
- Component installation, expensive native builds, updates, migrations, model
  acquisition, compatibility decisions, and shutdown must emit especially
  detailed step-by-step evidence, including exact versions and final outcomes.
- Provide a human-readable current log plus structured machine-readable records
  suitable for filtering and a user-exportable diagnostic bundle. The UI must
  expose relevant live progress and make the detailed log/debug location easy
  to find.
- “Tell-all” does not mean leaking credentials or unrestricted private payloads.
  Tokens, passwords, authentication headers, secrets, and explicitly protected
  user data must be deterministically redacted while recording that redaction
  occurred. Logs must not silently omit operational failures.
- Logging must remain bounded and reliable: rotate, compress, retain by policy,
  impose per-record/output limits, flush critical lifecycle/failure records,
  and survive restart without allowing logs to consume the distro indefinitely
  or materially slow normal operation.
- Future coding slices must add and test their logging events at the same time
  as their functional behavior. A capability is not complete if its important
  execution, failure, cancellation, and cleanup paths cannot be diagnosed from
  the AR log.

## TQ isolated side-work dashboard donors, 2026-08-27

- The directory
  `E:\linux\template\app\apps\TQ_Server\isolated_side_work` is explicitly in
  scope as a read-only capability/design donor for AR.
- It contains six future shadow prototypes: Model Meter, Model Training
  Workbench, Operations Governance Console, Incident Command Center,
  Evaluation and Regression Lab, and Context and Memory Observatory.
- The user states that these extras were never implemented or debugged as real
  TQ product features. Their own source describes them as local-only,
  representative, fixture-backed, and disconnected. Test/build scaffolding is
  not evidence of live integration.
- Do not forget these surfaces, but do not copy six separate Node applications,
  servers, ports, or dependency trees into AR. Transfer their qualified UX,
  contracts, and operational ideas into AR's one shell, shared frontend
  dependencies, one ingress, and AR-owned authorities.
- The detailed read-only inventory and transfer boundary is
  `docs/reports/harness/2026-08-27-TQ-ISOLATED-SIDE-WORK-DASHBOARD-INVENTORY.md`.

## Structured operation-log implementation checkpoint, 2026-08-27

- The first non-UI foundation slice after directory cleanup implements
  `src/agent_rocko/operation_debug_log.py` and the strict
  `contracts/product/operation-debug-event.schema.json` contract.
- The canonical Linux record is `/var/log/agent-rocko/operations.jsonl`, with
  cross-process locking, bounded durable JSONL writes, gzip rotation/retention,
  restart-safe filtered reads, correlation identities, timing, results,
  failures, stack traces, deterministic redaction, binary hashes, and explicit
  truncation evidence.
- MiniMax Music 3 load/generate/unload is the first real runtime integration.
  This does not mean every older operation is already instrumented; every new
  slice and later migration must add execution, failure, cancellation, and
  cleanup logging before it is considered complete.
- No UI work began in this slice. The user must be told before any UI coding or
  visual implementation starts.
- ADR 0013 records the design and boundaries. The complete source suite after
  the slice reports 1,100 passed tests, 2 skipped tests, and 399 passed
  subtests; the focused log/runtime set reports 14 passed and 1 skipped.
- The full packaging gate recreated a 1.09 MiB `build` tree and a small
  `src/agent_rocko.egg-info` directory. Both generated byproducts were removed
  after verification so the earlier clean-directory requirement remains true.
- The promoted portable rootfs predates this source slice. The logger will not
  be described as installed in that immutable artifact until a later deliberate
  rootfs rebuild and relocated qualification.

## Optional-component authority implementation checkpoint, 2026-08-27

- The next non-UI foundation slice implements the strict AR-owned optional
  component catalog, side-effect-free install/update planner, and durable
  installed-state authority in `src/agent_rocko/optional_components.py`.
- `config/product/optional-components.json` records vLLM, vanilla/Buun/Rotor/
  Prism llama.cpp, Codex CLI, Grok CLI, Omni core/ComfyUI/Audio Lab/ACE-Step,
  TTS core, and all 20 TTS donor engine choices. Every component is explicitly
  `default_installed: false`.
- Shared dependency groups are planned once across compatible selections. The
  planner expands dependencies, reports known and unknown download/install/
  build costs, requires confirmation for expensive work, shows exact update
  requirements, and blocks targets or dependency groups that have not passed
  AR CPython 3.14.7 qualification. It runs no install commands.
- Installed component and shared-group versions/refs persist beneath
  `/var/lib/agent-rocko/components` with bounded strict JSON, atomic replacement,
  cross-process locking, revision CAS, restart continuity, and a catalog
  fingerprint. Planning and mutations use the structured operation log.
- No venv, second Python, donor installer, component download, build, update,
  model acquisition, runtime process, port, or UI was added by this slice.
- The existing immutable rootfs still contains vLLM 0.28.0 and broader candidate
  dependencies in its qualified base lock. The future lean-base rebuild must
  relocate optional payloads into qualified component transactions; the current
  artifact must not be misdescribed as already using the new opt-in layout.
- ADR 0014 and the catalog/state product schemas own this decision. The focused
  implementation gate initially reports 33 passed tests and 1 skipped test with
  Ruff clean. The closing complete repository suite reports 1,112 passed tests,
  2 skipped tests, and 399 passed subtests in 97.07 seconds; the expanded focused
  gate reports 43 passed and 1 skipped.
- The user must still be notified before any UI work begins. This checkpoint is
  backend foundation only.

## Compatibility-Python exception clarification, 2026-08-27

- The expected and required default remains one AR-owned direct CPython 3.14.7
  installation with no venv. No current component has justified a second
  Python or isolated Python environment.
- A library declaring older Python support is not, by itself, permission to
  create another Python or venv. AR must first try a current release, a safe
  source forward-port, dependency reconciliation, or deferring that optional
  component until it becomes compatible.
- A separate compatibility Python or isolated environment is permitted only if
  an important optional capability has a reproduced, irreconcilable conflict
  with the shared AR Python graph and the exception is explicitly reviewed and
  recorded. It must never be created silently by an installer.
- If such an exception becomes unavoidable, it must be the narrowest possible
  optional compatibility runtime, shared by every component with the same
  proven conflict where safe, version-locked, independently updated and
  removable, dormant until used, fully supervised/logged, and terminated by AR
  shutdown. It must not become a second general-purpose AR Python or a return to
  one donor venv per application or model.

## Transactional component-executor checkpoint, 2026-08-27

- The next backend-only foundation slice implements deterministic reviewed-plan
  digests, atomic multi-target installed-state commits, staged/verified driver
  execution, reverse rollback, bounded restart-recovery journals, and detailed
  operation logging in `src/agent_rocko/component_transaction.py`.
- Before mutation, AR reacquires one component-execution lock, recovers earlier
  incomplete transactions, reloads current installed state, replans, and
  requires exact plan-digest equality. Tampered, stale, blocked, unconfirmed,
  duplicate-operation, or driverless plans fail before installation work.
- All selected shared groups and components are staged and verified before
  commit. Exact qualified versions/refs publish together through one atomic
  state revision only after every live target verifies. Any state-CAS race
  forces filesystem rollback.
- A process interruption before the state commit is rolled back on restart. If
  the atomic state commit already matches the transaction, restart recovery
  keeps the authoritative installation, verifies it, and finishes cleanup.
  Missing recovery authority or failed rollback remains visibly blocked.
- The initial managed-tree driver is command-free and proves bounded copying,
  hashes, symlink refusal, canonical path binding, atomic backups, restoration,
  and cleanup. There is intentionally no generic shell escape hatch.
- This checkpoint does not yet provide production Python-package, native-build,
  CLI/archive-download, or model-content drivers. It ran no donor installer,
  package install, native build, component download, model acquisition, process,
  port, venv, or UI. Every real unqualified catalog target remains refused.
- ADR 0015 and
  `contracts/product/optional-component-transaction.schema.json` own the
  transaction/recovery contract. The focused implementation gate reports 36
  passed tests and 1 skipped test with Ruff clean. The closing complete suite
  reports 1,127 passed tests, 3 skipped tests, and 399 passed subtests in 72.28
  seconds.
- The user must still be notified before any UI work begins.

## Foundation-versus-capability-transfer clarification, 2026-08-27

- AR is not still entirely before donor capability transfer. Functional donor
  behavior has already been selectively transferred into AR-owned code,
  including TQ-derived orchestration foundations, the TTS gateway and qualified
  SpeechT5 path, Omni placement and MiniMax Music 3, and VME project
  persistence. These are adapted AR capabilities, not four donor applications
  stacked together.
- The optional catalog and transactional executor are foundation work needed
  before safely transferring the remaining large, dependency-heavy optional
  capabilities such as other TTS engines, ComfyUI/Omni packs, vLLM relocation,
  llama.cpp variants, and external CLIs.
- Capability transfer and shared foundation now advance together in bounded
  vertical slices: add only the authority required by the next real capability,
  transfer/adapt that capability into AR ownership, prove it through the one
  Python/ingress/lifecycle, and then continue. Do not postpone all functional
  donor transfer until an imagined complete foundation exists.

## TQ-harness completion clarification, 2026-08-27

- Do not describe the complete TQ orchestration harness as already transferred.
  AR currently has a substantial foundation-level transfer: typed authorities
  for operation, assignment, evidence, verification, review, steering,
  cancellation, retained-agent/mailbox state, checkpoints, and one proven
  repository-operation vertical slice.
- Complete production harness parity is still unfinished. Real model/provider
  execution, the complete ordinary-chat-versus-durable-operation flow, broader
  multi-agent orchestration and continuation, and all remaining TQ runtime
  behavior still have to be adapted and proven inside AR.
- Therefore the honest completion label is **partially complete, with the core
  authority/state skeleton in place**, not complete TQ orchestration parity.

## Agent-harness competitive set clarification, 2026-08-27

- The 15-project table in `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` is the original
  broad discovery watchlist, not the later narrowed serious benchmark set.
- The later planning evidence narrows AR's principal outside harness targets to
  **Hermes Agent, pi, and Prime Agent**. Hermes and pi are repeatedly named as
  the rival class; pi received the detailed context/compaction assimilation;
  Prime Agent received the later architecture review and concrete near-term
  assimilation requirements.
- The other projects in the original table remain a feature-discovery pool and
  may contribute isolated good ideas, but they must not be presented as equal
  primary architecture targets. Roo Code and Trae Agent remain
  secondary/historical references. LangGraph, AutoGen, and CrewAI remain
  implementation-framework references rather than end-user harness rivals.
- TQ Server is AR's donor/baseline harness, not an outside competitor. Codex and
  Grok are optional execution routes; they are not members of the narrowed
  principal outside harness set.
- The goal is not feature-count copying. Extract each finalist's strongest user
  behavior, express it through AR-owned contracts, and beat it through common
  reproducible benchmarks for usefulness, speed, quality, control, recovery,
  resource behavior, and scale.

## `eleurent/rl-agents` research provenance recovery, 2026-08-27

- The user states that `https://github.com/eleurent/rl-agents` was added later
  during the mentor phase while TQ was building itself and Agent Rocko.
- No explicit surviving attribution to `eleurent`, `rl-agents`, or that URL was
  found in the current AR planning documents, TQ source and managed-operation
  records, TQ canonical conversation databases and available backups, or the
  recovered Codex/Grok session records searched on 2026-08-27.
- Section 32 of `docs/research/design/AGENT-ROCKO-DESIGN-CONCEPTS.md` does retain the related general
  direction of archive-backed experience replay and qualified learned skills,
  but it does not attribute that direction to `rl-agents` and must not be
  represented as proof of the missing original note.
- Restore `eleurent/rl-agents` to AR's research provenance ledger. It is an MIT-
  licensed reinforcement-learning and planning algorithm library—not a direct
  end-user harness peer to Hermes Agent, pi, or Prime Agent. Its relevant study
  areas include reproducible agent/environment evaluation, parallel benchmark
  runs, Value Iteration, Cross-Entropy Method, Monte-Carlo Tree Search, robust
  and budget-constrained planning, DQN, Fitted-Q, and Budgeted Fitted-Q. Any AR
  adoption must translate useful ideas into AR-owned evidence, evaluation,
  resource, safety, and rollback contracts rather than adding the repository as
  an assumed core runtime dependency.

## TQ-to-AR superior-harness doctrine, 2026-08-27

- TQ is the mature donor and behavioral baseline for the AR harness, but it is
  not the final architecture and must not remain the place where AR is built.
- TQ currently contains two overlapping harness generations: the large live
  legacy product under `agent`, `remote_api`, and `tools`, and the stricter
  event-sourced `tq_kernel`/`tq_runtime`/`tq_coding` candidate. AR must preserve
  proven behavior and strict semantics while consolidating them into one AR
  authority. Do not copy both generations into AR.
- Agent Rocko's competitive target is the best ideas from the principal outside
  harnesses--Hermes Agent, pi, and Prime Agent--plus qualified ideas from the
  broader watchlist, improved and expressed through AR-owned contracts. No
  feature-count or unbenchmarked “best harness” claim is acceptable.
- “Speed is King; Quality is God” means optimizing verified accepted completion
  time. AR requires a dependency-ready DAG scheduler and one global broker for
  CPU, RAM, GPU, VRAM, processes, disk I/O, network, model slots, provider rate,
  token/cost budgets, foreground priority, and recovery capacity. Concurrency
  that causes contention or skips verification is a regression, not speed.
- The TQ donor has many local pools, semaphores, endpoint slots, fleet admission
  checks, and budget records, but no single admission authority across all AR
  workload types. AR must consolidate these controls and protect interactive,
  cancellation, shutdown, and recovery capacity from background work.
- AR requires one context projection/compaction authority for ordinary chat,
  managed operations, restore, fork, handoff, and recursive agents. Do not carry
  forward TQ's separate manual compaction, automatic overflow, and restore-time
  in-memory trimming policies.
- Agent Rocko is self-aware when it can query the exact running build,
  capabilities, implementation graph, dependencies, models, processes,
  operations, agents, artifacts, qualification evidence, and last healthy
  rollback target.
- Agent Rocko is self-building when a user can request a genuinely absent
  feature and AR can diagnose the gap, draft a bounded contract, build it in an
  isolated candidate, capture all effects, test and review it independently,
  assemble an immutable candidate, promote it transactionally through an
  independent guardian, verify the restarted build, roll back on failure, and
  resume the user's original objective. Direct mutation of the running trusted
  build is not the normal self-build path.
- TQ's runtime toolmaker, learned-skill infrastructure, PRM/LoRA pipeline,
  improvement scheduler, and documented self-development process are useful
  research and transfer donors, but none alone satisfies the AR self-building
  requirement.
- The next harness implementation should be a non-UI vertical slice that puts
  one real model/provider behind AR's existing authorities and proves ordinary
  chat plus explicitly started durable work on one canonical event, session,
  context, evidence, logging, and recovery path. The user must still be told
  before any UI work begins.
- The complete evidence, competitor comparison, gap analysis, target
  architecture, self-build transaction, benchmark doctrine, and
  dependency-ordered roadmap are recorded in
  `docs/research/design/TQ-TO-AGENT-ROCKO-HARNESS-GRAND-DEEP-DIVE.md`.
- The post-audit calibration rates current understanding of the example
  harness set at 9/10 and TQ at approximately 62/100 of the intended final AR
  harness. TQ is much closer in feature breadth (approximately 82/100) than in
  unified architecture, global scheduling/resources, safe self-building, and
  reproducible maintainability. These numbers are planning calibration, not a
  marketing benchmark result; the detailed dimensional basis is recorded in
  the grand deep-dive file.

## Recommended next harness action, 2026-08-27

- Stop broadening the paper design and begin one bounded, backend-only H0/H1
  vertical slice. Do not bulk-copy the TQ harness and do not begin UI work.
- First freeze the canonical AR event, identity, causality, projection, lease,
  evidence, artifact, completion, and context-loss invariants, together with a
  small reproducible benchmark/golden-behavior set drawn from TQ.
- Adapt only the minimum strict semantics needed from TQ's kernel/runtime/coding
  generation into AR's existing operation, assignment, evidence, verification,
  review, steering, cancellation, checkpoint, ingress, and logging authorities.
- Implement one provider-neutral real model execution adapter. Its first API
  shape should support OpenAI-compatible endpoints so one contract can later
  serve qualified vLLM, llama.cpp, LM Studio, or hosted-compatible routes
  without making any inference engine mandatory in the lean base.
- Prove two user paths through the same canonical session and context
  projection: lightweight ordinary chat and an explicitly started durable
  repository operation.
- The slice is not complete until it proves exact route/model attribution,
  streaming events, evidence-bound writes, independent verification/review,
  pause/steer/cancel behavior, process-restart continuation, late-result
  rejection, structured debug logging, and baseline latency/resource metrics.
- After this spine passes, build the global dependency-ready scheduler and
  multi-resource broker before expanding into broad multi-agent or creator
  concurrency. This order prevents AR from inheriting TQ's split authorities
  and scattered local pools.

## First H0/H1 harness implementation status, 2026-08-27

The first bounded backend-only H0/H1 slice is now implemented in current AR
source under ADR 0016. It does not bulk-copy TQ and it does not add UI. The
implemented composition includes the canonical hash-linked SQLite event store,
one bounded loss-audited context projector, a strict provider-neutral
OpenAI-compatible adapter, ordinary chat, and one explicitly started read-only
repository-analysis operation. The durable operation binds bounded inspection,
immutable output, actual artifact hash verification, evidence/receipt identity,
separately routed model review, and completion authority.

Streaming callbacks, the shared-port HTTP/SSE backend, idempotent completed
replay, fail-closed ambiguous worker/reviewer restart detection, pause/resume,
steering reprojection, cancellation, runtime-wide shutdown cancellation,
late-result rejection, exact route/model attribution, usage/timing evidence,
and comprehensive structural debug records are covered by focused production
composition tests. The HTTP caller cannot select an arbitrary repository root;
the server fixes it at bootstrap. The existing UI page was not changed.

A per-stream cross-process execution lease now prevents duplicate session or
operation provider dispatch without holding a SQLite transaction over the
network wait. Canonical model results also carry request/response bytes,
observed process CPU, and peak RSS when the platform supplies it, alongside
latency, time to first token, usage, and exact route/model attribution. The
initial golden corpus and the still-required representative real-model
benchmark record are maintained in
`docs/foundation/model-harness-golden-behaviors.md`.

The live harness is explicitly opt-in and uses environment-configured worker
and reviewer routes. It adds no model, inference engine, provider SDK, venv,
second Python, or public port. Worker and reviewer must differ by endpoint or
model. Credentials are supplied only through a named environment variable and
are excluded from canonical results and logs.

This is an initial H0/H1 composition, not completion of the whole harness
roadmap. The representative real-model latency/resource/quality baseline,
broader common competitor benchmark corpus, evidence-bound repository mutation,
self-build candidate transaction, global dependency-ready scheduler, and atomic
multi-resource broker remain open. The next harness architecture dependency is
H2 scheduling/resource admission; a portable rebuild is also required before
claiming this source slice is installed in the promoted rootfs.

The closing deterministic gate reports 123 passed focused tests and 2 platform
skips, 1,170 passed repository-wide tests and 5 platform skips, and clean broad
Ruff. The focused set includes an unpatched local production composition using
real HTTP/SSE worker and reviewer adapters through the shared ingress, followed
by runtime reconstruction and replay without another upstream request.

## Current inference-qualification boundary, 2026-08-27

- Do not load local models or run GPU-backed inference qualification for the
  current harness work. The user's GPUs are occupied by another build.
- TQ's thoroughly tested model-loading and local-inference behavior may be used
  as donor evidence for this phase without repeating local model-load tests in
  AR. This permits deferring those expensive tests; it does not make TQ runtime
  state, donor environments, or donor packaging part of AR.
- Add provider-neutral native CLI routes for both Codex and Grok so AR can use
  them for current inference and harness qualification where credentials and
  installed CLIs are available.
- Codex and Grok remain optional components. Neither CLI, its credentials, nor
  its provider becomes mandatory in the lean distro or bundled into the shared
  Python dependency graph.
- CLI-backed tests must still prove AR's own canonical event, context,
  streaming/progress, cancellation, attribution, evidence, review, logging,
  failure, and restart contracts. TQ evidence substitutes only for repeated
  local model loading, not for AR composition evidence.
- Do not claim a local-GPU performance baseline from this phase. Record CLI
  provider/model, timing, usage when exposed, request/result size, failure, and
  review evidence; defer VRAM and local-engine throughput qualification until
  the GPUs are released and that gate is deliberately resumed.

## Expanded harness-routing qualification, 2026-08-27

- When qualifying orchestrators and workers, test the complete instruction and
  routing chain rather than treating model invocation as the whole operation.
- Qualification must cover canonical system-instruction assembly, role and
  authority boundaries, skill discovery/selection/injection, orchestrator-to-
  worker assignment, reviewer routing, and the attribution retained for replay.
- Tests must make it possible to prove which system instructions, role, skills,
  worker route, reviewer route, and provider/model route governed an operation,
  without leaking secrets or copying uncontrolled provider state into canonical
  records.
- Include deterministic tests for correct routing, unavailable or incompatible
  skills, rejected authority escalation, cancellation and failure during routed
  work, restart/replay, and concurrent operations whose roles or skills differ.
- Codex and Grok CLI-backed qualification may exercise this full path, but the
  routing contract must remain provider-neutral and must also be testable
  without network, credentials, local models, or available GPUs.

## Immediate next harness move, 2026-08-27

1. Build the missing provider-neutral canonical routing authority: immutable
   system-policy identity, versioned role profiles, bounded qualified-skill
   metadata, progressive skill-instruction loading, authority/compatibility
   checks, and exact durable routing receipts.
2. Integrate it through ordinary chat, orchestrator/worker dispatch, and the
   independent reviewer path so all use the same event and context spine.
3. Qualify correct and rejected routing deterministically, including restart,
   replay, cancellation, steering, failure, reviewer isolation, and concurrent
   role/skill differences. This phase requires no credentials, local model,
   network provider, or GPU.
4. Add optional native Codex and Grok CLI adapters and run credential-gated
   real-inference qualification through the already proven routing contract.
5. Only after that gate closes, continue to H2 global scheduling and atomic
   CPU/RAM/GPU/I/O/provider admission. Do not start UI work without first
   telling the user.

## Harness routing and optional CLI implementation status, 2026-08-27

- The first provider-neutral canonical routing authority is implemented. It
  binds the immutable core policy, versioned role profile, authority ceiling,
  bounded qualified-skill directory, phase-selected skill instructions,
  provider/model route, exact prompt hash, and context receipt before dispatch.
- Current executable phases are primary-orchestrator chat, read-only repository
  analysis worker, and independent reviewer. Worker-only instructions and
  skills do not enter reviewer context. Changed policy fails closed on restart.
- Deterministic qualification covers disabled/unqualified/missing/incompatible
  skills, authority escalation, progressive disclosure, exact receipts,
  cancellation/restart paths, concurrent chat/operation role isolation, and a
  complete Codex-worker/Grok-reviewer operation with no network or credentials.
- Optional dependency-free Codex and Grok CLI adapters are implemented behind
  the same executor contract and environment bootstrap. They add no port,
  Python, venv, SDK, engine, or model to the lean base.
- Native CLI calls are bounded, cancellable, process-tree terminated on
  cancellation/timeout/overflow, read-only, and secret-safe. The default child
  environment contains only needed operating paths/settings; a credential is
  included only through an explicitly named `*_CREDENTIAL_ENV` variable.
- Live Codex CLI 0.150.1 routing qualification passed twice, including after
  environment minimization, without local models or GPUs. The latest call
  returned the exact response in 6.690 seconds with 5.396 seconds to the
  assistant-message event, a 1,900-byte AR request, 13,405 native input tokens,
  and 9 output tokens.
- Native CLI usage is cumulative native-turn consumption, not AR outer-prompt
  size or observed native peak context. Codex did not expose the selected model
  in the JSONL result, so `configured-default` remains deliberately unverified.
- Grok CLI 1.0.5 is installed and advertises grok-4.6 as default, but reports
  that it is not authenticated. Its live inference gate is recorded as blocked,
  not passed. Do not initiate or alter user authentication automatically.
- H2 scheduling/resource admission remains next after closing source-wide
  verification for this slice. A credential-backed Grok chat and real
  Codex-worker/Grok-reviewer run remain deferred until Grok is authenticated.

## Harness routing slice closing record, 2026-08-27

- The expanded focused harness gate is closed at 145 passed and 2 platform
  skips in 24.04 seconds.
- Broad Ruff over `src`, `tests`, `agent_rocko`, and the native-CLI
  qualification script is clean.
- The complete repository suite is closed at 1,192 passed and 5 platform skips
  in 96.01 seconds on the Windows development CPython 3.13.11 with pytest
  9.1.1.
- The implementation, limits, live evidence, portable boundary, and next H2
  move are preserved in
  `docs/reports/runtime/2026-08-27-AR-HARNESS-ROUTING-AND-NATIVE-CLI-REPORT.md` and ADR 0017.
- The `START-HERE-FULL-BUILD.md` new-chat authority and portable distro status
  now include this verified source state. The promoted rootfs was not rebuilt
  and no UI work was performed.

## Historical post-H2 harness completeness rating, 2026-08-27

- Current qualified-product estimate: approximately 52% of desired TQ donor
  harness behavior is transferred into AR.
- Progress toward the narrowed principal competitor goal is approximately 26%
  built, but measured superiority remains 0% until the common controlled
  competitor benchmark is actually run and won.
- The complete planned AR harness across H0-H6 is approximately 39% complete.
- These percentages rate executable product behavior rather than copied files,
  architecture documents, or test count. Use an uncertainty band of about five
  percentage points.
- The evidence and per-horizon breakdown are maintained in
  `docs/reports/harness/2026-08-27-AR-HARNESS-COMPLETENESS-RATING.md`.
- This section is superseded by the H3 closure below and
  `docs/reports/harness/2026-08-28-AR-HARNESS-COMPLETENESS-RATING.md`.

## Why H2 CPU/GPU resource work precedes broader harness expansion, 2026-08-27

- The resource work is an architectural dependency, not a requirement to run
  GPU models before continuing the harness.
- Adding recursive agents, parallel workers, inference engines, TTS, Omni,
  VME, builders, and reviewers before one global scheduler would reproduce a
  major TQ defect: separate local queues, semaphores, and resource pools that
  can overcommit the machine, starve interactive chat, leak processes, or need
  later architectural replacement.
- H2 should first establish deterministic atomic admission and leases for CPU,
  RAM, process count, and I/O; dependency-ready scheduling, fairness,
  backpressure, cancellation cleanup, and exact operation/process attribution;
  and dynamic GPU identity/reservation contracts using test inventories.
- The user's occupied GPUs do not need to be used for that foundation. Local
  model loading, VRAM stress, real placement, throughput, and mixed GPU
  qualification remain deferred until the GPUs are deliberately available.
- This work does not mean AR's harness is paused in favor of an unrelated GPU
  subsystem. It is the next harness layer needed so later agents and creator
  workloads share one safe, fast resource authority instead of accumulating
  duplicated concurrency mechanisms.

## Long harness-completion campaign and no-voodoo rule, 2026-08-27

- Work through the documented H2-H6 harness recommendations toward a genuinely
  qualified 10/10 AR harness where possible. Ratings must follow executable
  evidence and controlled comparisons; do not inflate them from plans or
  feature names.
- At a genuine roadblock, stop cleanly, preserve exact state and evidence, and
  report the blocker. Do not spin, retry indefinitely, invent a pass, or wander
  into unrelated work.
- **No fancy precarious voodoo code.** Production behavior must not depend on
  task-string guesses, model-specific patches, runtime code injection,
  monkeypatches, reflection-heavy wiring, shell-string tricks, implicit global
  state, retry mazes, silent fallback success, or brittle environment
  coincidences.
- Prefer small explicit modules, typed bounded contracts, deterministic state
  machines, ordinary dependency injection, visible fail-closed outcomes, and
  direct tests of the public production composition.
- “Speed is King; Quality is God” remains paired with this rule: parallelize
  only independent resource-safe work, measure accepted-result latency, and
  never trade away verification, evidence, recovery, or maintainability for an
  apparently fast clever path.
- Begin in dependency order with H2 global scheduling/resource admission. Do
  not use the occupied GPUs for current qualification and do not begin UI work
  without advance notice.

## H2 global-resource foundation closure, 2026-08-27

- H2 now has one AR-owned durable global broker for atomic CPU, RAM, stable
  GPU/VRAM identity, disk/network I/O, process, provider-slot, provider-token,
  provider-cost, and exclusive-workspace admission. It retains protected
  interactive/recovery capacity and never partially admits a request.
- Exact PID/start-token or external-activity bindings fence live work. Lease
  expiry does not silently free capacity while attributed work may remain, and
  a result arriving after lease expiry is rejected as stale.
- The ready-frontier scheduler uses explicit dependencies, admission class,
  user priority, fair operation rotation, and iterative critical-path
  estimates. It does not infer scheduling semantics from task prose.
- Cooperative preemption is revision/fencing bound, considers only explicitly
  preemptible lower-priority batch leases, and asks the owning operation to
  cancel. It does not force-kill work or bypass provider quota limits.
- The no-shell native-process path uses explicit argv, a minimal environment,
  exact process-tree cleanup, bounded logs, hashes, and visible timeout,
  cancellation, overflow, and stale-lease outcomes.
- Provider quota reservations are durable and atomic with machine-resource
  admission. Observed usage settles idempotently; absent usage keeps the
  conservative reservation rather than inventing a cheaper call.
- CPU-only cold/warm mixed lifecycle qualification at concurrency 1, 2, 4,
  and 8 completed 256 workloads, left no live resource bindings, and selected
  qualified concurrency 2. It loaded no model and used no GPU.
- H2 foundation completeness is currently rated 85%. Remaining work is real
  served-engine integration, H3 owner cancellation delivery, H4 containment,
  mixed GPU/engine qualification when hardware is available, and portable
  rebuild/relocated qualification. This rating is not a claim of a finished
  10/10 harness.
- Continue next with H3's durable operation/retained-agent graph on the H2
  scheduler and broker. Do not introduce a second queue, resource authority,
  Python, venv, public port, or UI. Tell the user before any UI work begins.
- ADR 0018, the H2 report, and
  `docs/qualification/2026-08-27-h2-global-resource-concurrency.json` are the
  maintained decision and evidence records.

## H3 durable recursive-harness closure, 2026-08-28

- AR now has one canonical event-backed capsule graph for explicit recursive
  agent identities, visibility, mailboxes, direct messages, teams, goals,
  schedules, passivation, and wake. Team, goal, and schedule changes are
  complete typed CAS replacements rather than implicit dictionary merges.
- One immutable-artifact-backed durable operation DAG consumes the H2 ready
  frontier and broker. It records attempts, exact leases/fencing, acceptance,
  dependency failure, pause/resume/cancel, steering, checkpoints, detach, and
  reattach without creating another scheduler or lifecycle owner.
- H2 preemption cancellation is durably delivered through the exact capsule
  mailbox to the matching operation/workload/lease/fencing token.
- Context compaction retains exact required middle constraints, groups related
  messages, records every omission, labels summaries non-authoritative, commits
  immutable checkpoints, verifies canonical source ranges on restore, and
  requires exact `read_content` grants for fork/handoff.
- AR self-awareness now includes a bounded incremental workspace symbol/
  relation/capability graph and a rebuildable historical archive. History
  indexes only declared event payload paths and filters reads by both capsule
  and stream authority; exact recall rechecks the canonical event and receipt.
- A transport-neutral bounded JSON API/SDK exposes agent, operation,
  implementation, history, and event authorities with explicit dispatch. It
  opens no listener and starts no process.
- The integrated CPU-only qualification crosses detach, H2 admission/release,
  compaction, permissioned handoff, passivation, fresh reconstruction, verified
  restore, private history, wake, steer, reattach, independent acceptance, and
  clean close. The focused H3 gate reports 66 passed and 1 platform skip; Ruff
  is clean. No model, GPU, credential, new port, Python, venv, or UI was used.
- H3 is honestly rated 84%, TQ-to-AR transfer 68%, competitive behavior 36%
  built and 0% proven superior, and the full planned harness about 50%. Use
  `docs/reports/harness/2026-08-28-AR-HARNESS-COMPLETENESS-RATING.md`; the 2026-08-27 rating is
  historical.
- H4 is next: isolated transactional self-building, independent guardian
  promotion/rollback/resume, and Linux process containment/whole-distro
  shutdown. It must consume H1-H3 authorities and must not begin UI work
  without advance notice.
- ADR 0019, `docs/reports/harness/2026-08-28-AR-H3-DURABLE-RECURSIVE-HARNESS-REPORT.md`, and
  `docs/qualification/2026-08-28-h3-durable-recursive-harness.json` are the
  maintained H3 decision and evidence records.

## H4 transactional self-build and containment closure, 2026-08-28

- ADR 0020 is the current H4 authority. AR now has exact gap diagnosis, an
  isolated candidate workspace, declared effect/source bounds, content-
  addressed immutable builds and SBOM, and H2-scheduled qualification with
  bounded exact native-process/log evidence.
- Proposer, evaluator, reviewer, and guardian identities must remain separate.
  Promotion requires exact qualified build/check identity, runtime stop/start,
  bounded health, reversible external-state migrations, rollback, and resume
  of the checkpoint-bound original operation. Active release code is read-only
  and is never patched in place.
- One distro lifecycle composition now owns the instance ID, operation log,
  exact process registry, cgroup-v2 leaf, and shutdown receipt. TTS, Omni,
  optional Codex/Grok native CLI children, and native build/verification checks
  join it while H2 remains the sole resource scheduler.
- The portable launcher explicitly supports standard unified cgroup v2 and
  WSL's `/sys/fs/cgroup/unified` hybrid layout. Shutdown uses logical
  participants, exact PID/start identity, and atomic `cgroup.kill`, and is
  clean only with zero registry and cgroup survivors. Do not restore process-
  name scans or guessed process-group kills to the packaged path.
- The focused H4 gate reports 90 passed in 20.27 seconds with Ruff clean. The
  live WSL cgroup qualifier attached and killed one real child with zero
  survivors. No GPU, model, credential, new port, second Python, venv, optional
  install, or UI was used.
- H4 foundation completeness is honestly 82%. The compiled Windows guardian,
  its safe-mode/retry behavior, a fresh portable rebuild, installed full self-
  replacement, and representative provider-authored self-builds remain open.
  Do not call the future Windows guardian present or H4 10/10.
- Continue next with backend-only H5 trajectory normalization, frozen held-out
  evaluation, explicit statistical policy gates, shadow/canary/provenance/
  rollback authority, and historical-failure curriculum. A controlled offline
  simulation proves mechanics only, not semantic superiority.
- ADR 0020, `docs/reports/harness/2026-08-28-AR-H4-TRANSACTIONAL-SELF-BUILD-REPORT.md`, and
  `docs/qualification/2026-08-28-h4-transactional-self-build.json` are the
  maintained H4 decision and evidence records.

## H5 benchmarked learning and policy-promotion closure, 2026-08-28

- ADR 0021 is the current H5 authority. AR now has content-free normalized
  trajectories with step-local evidence, reviews, repairs/failures, resource
  usage, exact provider cost, user acceptance, immutable replay, and tamper
  checks.
- Held-out promotion freezes at least 20 paired cases and the exact fixture,
  separates proposer/evaluator/reviewer identities, and binds independent
  review to both exact result manifests. Acceptance and quality are checked
  before speed/cost; faster failure is never a win.
- The offline planner simulator uses explicit acyclic tasks and fixed time,
  memory, and concurrency budgets. Policies are strict JSON data, not imported
  code. It launches no model, provider, process, listener, or GPU work.
- Historical failures are immutable content-addressed fixtures with frozen
  development/held-out splits. Held-out content cannot train a candidate,
  candidate provenance cannot contain held-out hashes, and replay requires the
  same evaluator that retrieved the fixture.
- Learned artifacts are content-addressed shadows. Only exact canary
  assignments can see a candidate; every canary must pass and the active
  baseline must remain unchanged. Evidence, lifecycle, active/prior identity,
  restart, content/path tamper checks, and exact rollback are durable.
- The controlled 20-case gate reports 20 wins, zero acceptance/quality
  regressions, mean simulated elapsed 790 us to 395 us, exact sign-test p of
  one millionth, three historical replays, three canaries, restart, and
  rollback. This proves mechanism, not semantic or competitor superiority.
- Focused H5: 22 passed in 2.21 seconds; broad backend: 1,290 passed, 5 skips,
  353 subtests in 84.60 seconds; Ruff clean. No GPU, model, credential, port,
  second Python, venv, optional install, or UI was used.
- H5 foundation completeness is honestly 78%. Live semantic trajectories,
  real promoted skill/routing/context/model policies, ordinary live harness
  consumption, production-metric automatic rollback, larger failure corpus,
  and neutral competitor measurement remain open.
- Continue next with H6 backend-only ecosystem/product surfaces. Do not start
  visual UI work without first telling the user. Do not use the occupied GPUs
  or add another public port, scheduler, Python, venv, or lifecycle authority.
- ADR 0021, `docs/reports/harness/2026-08-28-AR-H5-BENCHMARKED-LEARNING-REPORT.md`, and
  `docs/qualification/2026-08-28-h5-benchmarked-learning.json` are the
  maintained H5 decision and evidence records.

## H6 ecosystem and product backend checkpoint, 2026-08-28

- ADR 0022 is the current H6 authority. AR now has bounded Agent Skills-
  compatible import into immutable content-addressed storage and H5-qualified,
  independently reviewed `HarnessSkill` publication. Imported scripts/assets
  remain inert and publication never mutates live routing implicitly.
- MCP stable-version negotiation/list/call projects the H3 headless authority.
  ACP v1 new/load/prompt/cancel projects the canonical model runtime with
  bounded streaming updates and only a durable external-session binding. They
  create no listener, port, scheduler, lifecycle owner, or conversation store.
- Remote nodes now have explicit pairing, transport-supplied proof, short-lived
  capability/capacity attestation, role/data/health/TTL checks, H2 provider-slot
  admission, remote plus H2 fencing, signed terminal receipts, disconnect
  cleanup ownership, restart, and revocation. This is a trust/admission
  authority, not a claim of live federation.
- Product backend commands now include read-only `product doctor`, `product
  updates`, and redacted deterministic `product diagnostics`. An absent
  optional-component state is stable and truly read-only; merely viewing a
  first-install plan creates no state or lock file.
- The Linux setup path now installs AR plus only PyYAML 6.0.3 and setuptools
  80.9.0 from `qualified-core-cp314.lock`. It no longer eagerly installs TQ,
  vLLM, Torch, TTS, Omni, ComfyUI, browser, or CLI graphs.
- Codex CLI 0.150.1 is the first exact optional native component for the
  x86_64 Linux distro. Its official archive and sole binary payload are locked
  by URL, tag, bytes, SHA-256, mode, and exact `--version` output. The safe
  archive driver rejects extra members, links, traversal, drift, and failed
  proof; it uses the existing transactional rollback authority and requires an
  H2-governed no-shell binary probe. It has no downloader or generic shell
  driver.
- The official 103 MB qualification archive matched its published SHA-256,
  returned `codex-cli 0.150.1` in Ubuntu without login/inference, and was
  removed. The isolated built-wheel target was also removed after its public
  exports and nested lock/contract data passed.
- Focused H6/product evidence is 96 passed and 2 expected skips in 10.59
  seconds. Broad backend evidence is 1,323 passed, 6 expected skips, and 353
  passed subtests in 90.93 seconds. Broad Ruff is clean. No model, GPU,
  provider credential/inference, public listener/port, optional product
  install, second Python, venv, or UI was used.
- Historical pre-ADR-0023 ratings were: TQ behavior transferred **84%**; competitive
  behavior built **57%**, proven superior **0%**; complete planned AR harness
  **72% (7.2/10)**; H6 backend **64%**.
- This is not 10/10. Live authenticated MCP/ACP and A2A where useful, live
  remote federation, broad tools/providers, user-approved acquisition/install
  execution, update discovery, whole-product release promotion, final-rootfs
  build-toolchain removal, fresh CPython 3.14.7 portable rebuild, donor runtime
  breadth, semantic/competitor evidence, and unified UI remain.
- The historical next action was user-approved acquisition plus execution composition for
  the exact Codex component under H2, then rebuild and relocate-qualify the lean
  portable distro. Do not pipe downloads into a shell, copy credentials,
  create a venv/second Python/port, or start UI work without telling the user.
- The standing rules remain **No fancy precarious voodoo code** and **Speed is
  King; Quality is God**. Explicit contracts, bounded deterministic state,
  exact evidence, ordinary dependency injection, fail-closed outcomes, and
  maintainability outrank clever shortcuts.
- ADR 0022, `docs/reports/harness/2026-08-28-AR-H6-ECOSYSTEM-PRODUCT-REPORT.md`, and
  `docs/qualification/2026-08-28-h6-ecosystem-product.json` are the maintained
  H6 decision and evidence records.

## H6 native lifecycle and lean portable closure, 2026-08-28

- This section supersedes the H6 next-action and ratings immediately above.
  ADR 0023 is the current native lifecycle/portable authority.
- AR now owns exact bounded HTTPS acquisition, a strict saved review bundle,
  explicit confirmation, transactional native installation, and exact native
  release. Release shares the component execution lock, verifies target/source
  trees, stages atomically, commits installed state by revision CAS, emits
  bounded fsync-backed journals, rolls back before state commit, and completes
  cleanup after a post-commit restart. Production lifecycle code uses no shell.
- H2 owns `component_download`, `component_probe`, and `component_release`.
  Native product composition takes one appropriate lease and emits
  comprehensive structured operation evidence.
- The focused native lifecycle/product gate reports 90 passed and 1 expected
  skip in 10.72 seconds. The broad backend gate reports 1,362 passed, 6 skips,
  and 353 passed subtests in 154.30 seconds. Broad Ruff is clean. A plain
  `--target` wheel qualification used no venv and passed installed exports,
  lifecycle contracts, exact lock resolution, and source-leak checks.
- The historical ADR 0023 lean portable artifact was generation
  `AgentRocko-0.1.0-20260828-054840`, 1,240,401,920 bytes with SHA-256
  `D8F52255AB2BB633DE50E2CD373829556D4CE105994A36D28F5843ED46272DD0`.
  It was promoted at that checkpoint, then superseded by the ADR 0024 artifact
  recorded below; its generated build directory has been removed.
- Independent relocation proved direct `/usr/local/bin/python3.14` version
  3.14.7, `sys.prefix == sys.base_prefix`, no venv, installed AR imports,
  required native modules/product data, first-start H2 configuration, a clean
  broker, exact Codex review planning, no build toolchain, and a passing doctor.
  The temporary WSL distro/VHD was removed.
- Relocation caught a stale list-index assertion in its own helper. The helper
  now uses an explicit lock-path constant; packaging tests passed, the clean
  rootfs was re-exported, and the exact final hash above passed a new import.
  The obsolete 11,093,053,440-byte root-level rootfs, failed interim export,
  pre-fix duplicate, and all temporary qualifier/amendment distros were removed.
- No GPU, local model, provider credential/inference, listener, UI, optional
  component install, donor runtime, second Python, or venv was used. Heavy TTS,
  Omni/ComfyUI, inference-engine, llama.cpp, vLLM, and native CLI graphs remain
  opt-in and must share compatible dependencies through the one distro Python.
- Current honest ratings are: TQ behavior transferred **86%**; competitive
  behavior built **60%**, proven superior **0%**; complete planned AR harness
  **75% (7.5/10)**; H6 backend **72%**.
- Continue directly with the remaining TQ-to-AR harness gap: qualified live
  tool/catalog execution through the canonical permission, system/role/skill
  routing, H2 resource, and H3 retained-operation authorities, then a
  representative CPU/Codex-CLI recursive supervisor/worker operation. Do not
  resume building TQ itself. GPU/local-model gates stay deferred while the
  user's GPUs are occupied. Tell the user before beginning any visual UI work.
- Maintained evidence is
  `docs/qualification/2026-08-28-h6-native-component-lifecycle.json` and
  `docs/qualification/2026-08-28-h6-native-lifecycle-relocated-portable-backend.json`.

## Canonical mediated tools and live Codex checkpoint, 2026-08-28

- This section supersedes the “remaining TQ-to-AR harness gap” next action and
  ratings immediately above. ADR 0024 is the current tool/provider authority.
- AR now owns one explicit seal-once mediated tool registry and provider-
  neutral tool contracts. The first built-in tool is the bounded read-only
  `repository.file_hash`; providers receive only role-visible projections.
- Every dispatch must match the exact H1 routing receipt, role, selected skill,
  authority ceiling, active H2 lease/owner/expiry/fencing token, active H3
  operation/workload/attempt, sealed catalog version, closed argument schema,
  and exact approval where an effect requires one.
- Durable approval-required/approved, prepared, succeeded/failed/indeterminate
  events and immutable result artifacts are mandatory. Terminal calls replay
  their receipt without rerunning. Prepared effects without terminal evidence
  are indeterminate and must never be guessed or blindly rerun.
- Provider turns are prepared before inference and stored as immutable observed
  results before tool dispatch. An observed turn resumes after approval without
  repeating inference. Default bounds are eight provider turns and 64 total
  tool calls.
- Headless and MCP control now expose catalog, pending approval, invocation
  status/receipt, and exact approval with read/control scopes kept separate. No
  second listener or lifecycle authority was introduced.
- A live CPU-only `codex-cli 0.150.1` qualification completed two provider
  turns and exactly one AR-mediated `README.md` hash call. H1/H2/H3 receipts,
  immutable artifacts, event chains, native child containment, and tell-all
  logs were observed. Final active leases, processes, activities, cleanup
  requirements, and contained children were all zero.
- The run used no GPU, local model, Grok, product listener, UI, second Python,
  or venv. Grok remains unqualified because no authenticated Grok CLI was
  available; do not represent it as tested.
- The standing rules remain **No fancy precarious voodoo code** and **Speed is
  King; Quality is God**. This slice uses ordinary dataclasses, explicit
  dependency injection/dispatch, bounded schemas/state, durable receipts, and
  fail-closed ambiguity—no decorator discovery, hidden singleton, dynamic
  import, task-string authority, shell tool, or second scheduler.
- Current honest estimates are TQ behavior transferred **91%**; competitive
  behavior built **68%**, neutrally proven superior **0%**; complete planned AR
  harness **80% (8.0/10)**; H6/backend **80%**. This is not a 10/10 claim.
- Material remaining harness work is a broader bounded tool catalog, H4-guarded
  repository mutation, safe concurrent tools and resource envelopes, broader
  providers/restart journeys, recursive supervisor/repair/schedule execution,
  semantic learning proof, and the neutral competitor benchmark.
- Fresh wheel
  `build/wheel-mediated-20260828-075937/agent_rocko-0.1.0-py3-none-any.whl`
  passed isolated no-venv target qualification. Fresh portable generation
  `AgentRocko-0.1.0-20260828-080134` passed independent relocation and is now
  promoted at `linux/rootfs.tar.gz`. It is 1,241,047,040 bytes with SHA-256
  `21874EE0C03D58E89171737F2E65FD620B9F2A2D461443D18E2926858B706025`.
- The first relocation attempt omitted `PYTHONNOUSERSITE=1`; the second omitted
  non-UI first-start H2 configuration. Both failures are preserved. The same
  exact artifact passed with complete product preconditions, and the temporary
  qualifier distro plus superseded generated portable directories were
  removed. Do not start visual UI work without telling the user first.
- Maintained records are ADR 0024,
  `docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`, and
  `docs/qualification/2026-08-28-mediated-tools-codex-cli.json`,
  `docs/qualification/2026-08-28-mediated-tools-relocated-portable-backend.json`,
  and `docs/qualification/2026-08-28-mediated-tools-portable-release.json`.

## Mediated repository self-build and portable checkpoint, 2026-08-28

- This section supersedes the file-hash-only scope, next action, ratings, and
  promoted artifact immediately above. Do not resume building TQ itself.
- AR now owns bounded `repository.file_hash`, `repository.manifest`,
  `repository.read_range`, and `repository.search`. All reject traversal,
  links/reparse points, escapes, unstable identity, and excessive applicable
  file/line/directory/entry/byte/result bounds; content-reading operations also
  fail closed on invalid UTF-8 where required.
- Self-build status and `repository.prepare_candidate_file` are registered only
  when an explicit H4 preparer is injected. The write tool requires exact
  durable approval and accepts one bounded add/replace/delete action. It uses
  the existing content-addressed H4 assembler and never edits or promotes live
  source.
- The self-build role/skill is separate from ordinary repository-read routing.
  A read worker cannot see the effectful tool.
- One `MediatedHarnessOperationComposition` now supplies the registry,
  executor, provider runner, and headless approval control for an exact
  operation. It validates identities and adds no broker, scheduler, lifecycle,
  global, Python, venv, or port.
- A live CPU-only Codex repository qualification completed three turns and two
  calls: search, then range read. A second live qualification completed four
  turns and three calls: self-build status, file hash, then exact-approval
  candidate preparation. Approval resumed the observed turn without repeating
  inference or the effect.
- The live self-build run produced and reloaded one sealed candidate, left
  running source unchanged, emitted 44 comprehensive log records, and ended
  with zero resource or containment residue. It did **not** qualify, review,
  or promote that candidate; do not claim otherwise.
- The final source gate is Ruff clean with 1,487 passed, 6 expected skips, and
  399 subtests in 106.74 seconds. A short-lived native-child containment race
  was corrected by reusing the caller's exact typed process observation. The
  focused containment/resource gate reports 31 passed.
- Fresh wheel
  `build/wheel-self-build-20260828-092001/agent_rocko-0.1.0-py3-none-any.whl`
  is 744,854 bytes, SHA-256
  `C05B47270A4C82D73DC9DE32CCCD114223D7391B4C2899AFAFCD5BC580D3027F`,
  and passed the updated isolated no-venv target qualifier twice.
- Fresh portable generation `AgentRocko-0.1.0-20260828-092152` passed
  independent relocation on the first attempt and is promoted at
  `linux/rootfs.tar.gz`. It is 1,241,180,160 bytes with SHA-256
  `A23556EC463B478A2016974A1152809FC5CD057E01DFD0A607525F629BC53518`.
  It contains direct AR-owned CPython 3.14.7, no venv, no build toolchain, and
  no donor runtime dependency.
- No GPU, local model, Grok, product listener, UI, second Python, or optional
  component was used. Grok remains unqualified because no authenticated CLI
  was available.
- The host command guard rejected deletion of the confined isolated wheel
  target and the qualifier's empty Windows temporary directory. Neither is
  packaged runtime state; no bypass was used. The prior portable generation is
  retained as a recoverable rollback record.
- Current honest ratings are TQ behavior transferred **93%**; competitive
  behavior built **71%**, neutrally proven superiority **0%**; complete planned
  harness **82% (8.2/10)**; H4 **88%**; H6/backend **83%**.
- The next dependency-ready non-UI work is multi-file candidate planning and
  model-authored bounded qualification specifications, followed by one
  independent reviewer/guardian-controlled promotion journey. Candidate
  preparation is not qualification or promotion. Do not add a generic shell.
- Continue to obey **No fancy precarious voodoo code** and **Speed is King;
  Quality is God**. Tell the user before any visual UI work begins.
- Maintained evidence is ADR 0024,
  `docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`,
  `docs/qualification/2026-08-28-mediated-repository-read-tools-codex-cli.json`,
  `docs/qualification/2026-08-28-mediated-self-build-codex-cli.json`,
  `docs/qualification/2026-08-28-mediated-self-build-relocated-portable-backend.json`,
  and `docs/qualification/2026-08-28-mediated-self-build-portable-release.json`.

## Superseding multi-file harness checkpoint, 2026-08-28

- Continue building Agent Rocko, not TQ. The previously requested multi-file
  candidate/independent qualification/guardian promotion slice is complete and
  must not be repeated.
- `repository.prepare_candidate_plan` accepts one exact-approved bounded plan:
  at most 8 unique file changes, 32 KiB aggregate content, 16 check specs, and
  an acyclic dependency graph. Nested tool schemas are closed, recursively
  checked, at most four levels deep, and arrays are capped at 64 items.
- "Model-authored qualification" means only that the provider selects reviewed
  check IDs and dependencies. Host-owned templates retain executable, argv,
  resource, timeout, evaluation, review, guardian, and promotion authority.
  Never expose a generic shell or let the provider approve itself.
- Live CPU-only `codex-cli 0.150.1` evidence completed 4 turns and 3 calls,
  changed 2 candidate paths, passed 2 H2 checks and 3 guardian health checks,
  completed promotion, resumed the objective, stopped the runtime, and left
  zero active leases or contained processes. The provider had no qualification,
  review, or guardian authority.
- The superseding source gate is Ruff clean: 1,496 passed, 6 expected skips,
  and 399 subtests in 420.32 seconds. Focused H4/mediated, new-plan, and
  packaging gates passed 57, 8, and 16 tests.
- Fresh wheel
  `build/wheel-self-build-plan-20260828-1145/agent_rocko-0.1.0-py3-none-any.whl`
  is 751,759 bytes, SHA-256
  `FCFA258BEE51D9E56A0EBFF9CC188FB859764661BD54F114A5CE78C82B57D9A4`,
  and passed a direct isolated no-venv target qualification.
- Fresh portable generation `AgentRocko-0.1.0-20260828-104735` is promoted at
  `linux/rootfs.tar.gz`: 1,241,384,960 bytes, SHA-256
  `4B3E25E311A314F976BD586308EE875C3142B5854CC2CB7E578A944CC5CC5890`.
  It uses one direct AR-owned CPython 3.14.7, no venv, no build toolchain, and
  no donor runtime dependency. All six visible envelope files match it.
- Relocation passed on the second qualifier attempt after the expected no-UI
  first-start resource initializer. Preserve the first missing-prerequisite
  failure; do not rewrite it as a first-attempt pass. The temporary WSL distro
  was unregistered. Empty host directories remain only where the command guard
  rejected removal; no bypass was used.
- No UI, product listener, GPU, local model, Grok, optional component, donor
  runtime, second Python, or venv was used.
- Current honest ratings are TQ transfer **94%**; competitive behavior built
  **74%**, neutrally proven superiority **0%**; complete planned harness **84%
  (8.4/10)**; H4 **94%**; H6/backend **85%**. Keep a five-point uncertainty
  band and do not call the harness 10/10.
- Next non-UI priorities are installed whole-product self-replacement,
  compiled Windows guardian/safe mode, bounded command/test and browser/web/
  creator tools, broader recursive supervisor/repair/schedule journeys,
  semantic evidence, neutral competitor benchmarks, and integrated donor
  product journeys. Tell the user before any visual UI work.
- Continue to obey **No fancy precarious voodoo code** and **Speed is King;
  Quality is God**.
- Current evidence is ADRs 0020/0024,
  `docs/reports/harness/2026-08-28-AR-MEDIATED-TOOLS-AND-CODEX-LIVE-REPORT.md`,
  `docs/qualification/2026-08-28-mediated-self-build-plan-codex-cli.json`,
  `docs/qualification/2026-08-28-mediated-self-build-plan-relocated-portable-backend-attempt-1-failed.json`,
  `docs/qualification/2026-08-28-mediated-self-build-plan-relocated-portable-backend.json`,
  and `docs/qualification/2026-08-28-mediated-self-build-plan-portable-release.json`.

## Superseding native guardian and installed replacement checkpoint, 2026-08-28

- Continue building Agent Rocko, not TQ. The installed whole-product
  replacement and compiled Windows guardian/safe-mode slice is complete and
  must not be repeated.
- Root `AgentRocko.exe` is the stable native guardian;
  `AgentRockoRuntime.exe` is the replaceable portable host. The guardian is
  Rust-standard-library-only, has no crates, and owns no model, agent,
  scheduler, shell, optional installer, or UI logic.
- The guardian owns one named mutex, strict bounded native state, exact
  SHA-256, one six-file transaction, per-file journal, recovery handoff/ack,
  loopback build identity, exact child monitoring, exact WSL distro stop,
  rollback/restart recovery, bounded retry, safe mode, exact-build clear, and
  `guardian-state/operations.jsonl`.
- The exact replaceable paths are `AgentRockoRuntime.exe`, `app.json`,
  `artifact-manifest.json`, `linux/rootfs.setup_hash`,
  `linux/rootfs.tar.gz`, and `webview.dll`. Exact active-build CAS and exact
  request-hash approval precede arming. Preparation never promotes.
- The stable guardian executable itself is outside the six-file envelope and
  requires a separate independently qualified bootstrap update. Do not add a
  precarious self-overwrite trick.
- Fresh visible generation `AgentRocko-0.1.0-20260828-124856` has a
  1,241,681,920-byte rootfs with SHA-256
  `47B4A4ECF86B26EE6304893AAF1729295B56C2EA1467E3B78E801226241E6CF4`,
  one direct AR-owned CPython 3.14.7, no venv/user site/build toolchain, and no
  donor runtime dependency.
- PGO passed 43/43 files, 9,910 tests run, 273 skipped, `SUCCESS` in 3m51s;
  both 114-module checks had zero missing/failed modules; `pip check` passed;
  93 build/development packages were purged.
- Independent relocation, native fixture replacement/rollback/tamper/safe-
  mode, real 1.24 GB envelope apply/rollback, and visible promotion all passed.
  The final visible guardian status has the new build active, safe mode off,
  no pending/recovery state, no crash count, and no running AR process/distro.
- The prior visible launcher/envelope is retained at
  `build/portable/visible-envelope-pre-native-guardian-20260828-135401`.
- Preserve the explicitly recorded native-fixture, real-envelope evidence-
  reader, and visible-evidence-publication failed attempts. Corrections do not
  turn them into first-attempt passes.
- Final gates are Ruff clean, 1,502 passed and 6 expected skips in 120.39
  seconds, four Rust tests passed, Rust format clean, and Clippy clean with
  warnings denied.
- No UI, product listener, model, GPU, optional component, venv, second product
  Python, or donor runtime was used by qualification. The portable build used
  network only for expected Ubuntu/Python/package acquisition.
- Current honest ratings are TQ transfer **95%**; competitive behavior built
  **77%**, neutrally proven superiority **0%**; complete planned harness **87%
  (8.7/10)**; H4 **98%**; H6/backend **88%**. Keep a five-point uncertainty
  band and do not call the harness 10/10.
- Next non-UI priorities are safe bounded command/test and browser/web/
  computer/creator/publication tools, broader recursive supervisor/repair/
  schedule journeys, semantic learning evidence, neutral competitor
  benchmarks, and integrated TTS/Omni/ComfyUI/VME/optional-engine journeys.
  Tell the user before visual UI work.
- Continue to obey **No fancy precarious voodoo code** and **Speed is King;
  Quality is God**.
- Current authority/evidence is ADR 0025,
  `docs/reports/runtime/2026-08-28-AR-NATIVE-GUARDIAN-INSTALLED-REPLACEMENT-REPORT.md`, and
  `docs/qualification/2026-08-28-native-guardian-portable-release.json`.

## Superseding reviewed candidate command/test checkpoint, 2026-08-28

- Continue building Agent Rocko, not TQ. The closed candidate command/test
  slice is complete in source, wheel, and the fresh installed portable product
  and must not be repeated.
- ADR 0026 is authoritative. The model selects only exact candidate/build/
  command IDs from a host-reviewed bounded catalog. It has no generic shell,
  executable/argv/cwd/timeout/environment/resource selection, qualification,
  review, guardian, or promotion authority.
- Exact repository-self-build role, command-test skill, candidate-execute
  authority, H3 operation/workload/attempt, H2 lease/fence/owner, and exact
  durable approval are required. Native commands borrow the existing H2 lease
  without double reservation or premature release.
- Corrected generation `AgentRocko-0.1.0-20260828-153013` has a
  1,241,784,320-byte rootfs with SHA-256
  `1EEB680D75B6DDD049D57F9E2803B7F74E2E6768B6EA048399E07B875798A94B`,
  direct CPython 3.14.7, no venv/user site/build toolchain, and no donor runtime
  dependency.
- Its PGO run passed 43/43 files, 9,910 tests run, 273 skipped in 5m44s; both
  114-module checks had zero missing/failed imports; 93 build/development
  packages were purged.
- Installed qualification passed baseline relocation plus completed, non-zero,
  timeout, cancellation, exact approval/routing, replay, bad-build rejection,
  post-native crash ambiguity, unchanged source/candidate, and zero active H2
  residue. All five process bindings stopped.
- The canonical operation log is 68 lines and 71,071 bytes, SHA-256
  `CD8932F6F97E9E37A66A456FB331A8FFF3C32300492561556FFB9658C58F19D0`.
- Preserve every failed attempt: early cancellation before approval, early
  cancellation before native binding, omitted explicit parent H2 release,
  omitted installed `source/` path segment, and omitted
  `PYTHONNOUSERSITE=1`. Corrected runs do not become first-attempt successes.
  Every temporary WSL distro was unregistered. Do not bypass the host command
  guard to recursively delete retained import directories.
- Broad source evidence is 1,509 passed, 6 expected skips, and 399 subtests in
  123.14 seconds. The final focused gate is 62 passed in 13.56 seconds. Ruff is
  clean over `src`, `tests`, and `packaging`.
- A whole-repository Ruff audit separately found 43 existing E402 findings in
  the donor-derived TTS server/worker. Record and address that debt in its own
  runtime slice; do not silently rewrite it during harness work.
- No UI, listener, model, GPU, optional component, venv, second Python, public
  port, second scheduler, review, qualification, or promotion action was
  performed by the command-tool qualification.
- Current honest ratings are TQ transfer **96%**; competitive behavior built
  **80%**, neutrally proven superiority **0%**; complete planned harness **89%
  (8.9/10)**; H4 **99%**; H6/backend **89%**. Keep a five-point uncertainty
  band and do not call the harness 10/10.
- Next non-UI priorities are closed web/browser/computer/creator/publication
  backends under the canonical mediator, then broader recursive supervisor/
  repair/schedule and semantic evidence. Neutral benchmarks, donor product
  integration, and unified UI remain. Tell the user before visual UI work.
- Continue to obey **No fancy precarious voodoo code** and **Speed is King;
  Quality is God**.
- Current authority/evidence is ADR 0026,
  `docs/reports/harness/2026-08-28-AR-REVIEWED-CANDIDATE-COMMAND-TOOLS-REPORT.md`, and
  `docs/qualification/2026-08-28-reviewed-candidate-commands-portable-release.json`.

## Persistent-goal authorization rule, 2026-08-28

- **Never create, activate, or infer a persistent goal unless the user explicitly
  asks for a goal.**
- Requests to continue, finish a build, work through recommendations, avoid
  stopping, or pursue a quality target such as 10/10 are not authorization to
  create a persistent goal.
- Ordinary work remains ordinary turn-scoped work unless the user directly says
  to create or start a goal.

## Superseding recursive-supervisor and schedule checkpoint, 2026-08-28

- The user's request to "finish it now" was handled as ordinary turn-scoped
  harness work. It did not authorize creation of a persistent goal.
- ADR 0027 closes the locally executable general supervisor and schedule-driver
  source gaps. `RecursiveOperationSupervisor` runs exact dependency-ready H3
  workloads concurrently through the one existing H2 scheduler/broker;
  `DurableScheduleDispatcher` drives the schedules already owned by the agent
  graph. Neither creates another scheduler or lifecycle owner.
- Running effects are persisted before dispatch and never automatically
  replayed after ambiguous restart. Complete persisted acceptance can resume
  without repeating an effect. Terminal H2 leases are reconciled only after
  exact process/activity cleanup is proved.
- Schedule advance and the prepared effect barrier are atomic. One exact
  cross-process occurrence lease prevents false crash recovery while a handler
  is live. A true prepared-without-terminal restart is marked indeterminate and
  not rerun. Missing handlers leave schedules unchanged.
- The focused gate passed 106 tests with two expected skips. The broad gate
  passed 1,556 tests with six expected skips and 399 subtests. Ruff,
  compilation, active JSON parsing, and an isolated no-venv wheel qualification
  pass.
- Fresh wheel
  `build/wheel-h3-supervisor-20260828-175646/agent_rocko-0.1.0-py3-none-any.whl`
  is 812,012 bytes with SHA-256
  `8FBC11392C41FF780698D3B887489572A4C607779177129D24ABF96E9F93AC64`.
- Honest superseding ratings are TQ transfer **97%**, competitive behavior
  built **82%**, neutrally proven superiority **0%**, and complete planned
  harness **90% (9.0/10)**. Do not call this 10/10.
- External/model/product evidence remains: autonomous repair/stagnation,
  semantic learned-policy use, neutral competitor benchmarks, integrated donor
  journeys, guardian bootstrap qualification, and unified UI. GPU/local-model
  work remains deferred and visual UI work still requires advance notice.
- The source and wheel are newer than portable generation
  `AgentRocko-0.1.0-20260828-153013`. Do not claim ADR 0027 is installed in its
  rootfs until a fresh deliberate build and relocation gate pass.
- Read ADR 0027,
  `docs/reports/harness/2026-08-28-AR-H3-RECURSIVE-SUPERVISOR-SCHEDULE-REPORT.md`, and
  `docs/qualification/2026-08-28-h3-recursive-supervisor-schedule-dispatch.json`.

## Unified remote API preservation, 2026-08-28

- TTS Server, Omni Studio, and ComfyUI currently provide substantial APIs for
  remote applications. Migrating their capabilities into Agent Rocko must not
  reduce them to UI-only or private internal features.
- TQ's model-serving intent also applies: models loaded and managed by Agent
  Rocko must be available to authorized remote applications, not only to AR's
  own chat or harness.
- The final product still exposes one Agent Rocko bridge/ingress. Complete
  externally useful TTS, Omni/Comfy workflow, artifact/job, model-management,
  and model-inference surfaces are routed through that ingress under coherent
  AR authentication, discovery, operation identity, progress/events,
  cancellation, quotas, resource scheduling, and error contracts.
- Donor public ports do not remain public. Where compatibility matters, AR may
  provide versioned compatibility routes or protocol adapters through its one
  ingress while the underlying worker/server remains private and AR-owned.
- ComfyUI is not treated merely as an internal library with its remote API
  discarded. AR should preserve workflow submission, queue/history, progress,
  artifact, model/capability discovery, and other required remote automation
  behavior, while integrating it into AR's authority and security boundaries.
- Model endpoints should support the appropriate standard/provider-compatible
  protocols, including OpenAI-compatible inference where applicable, so a
  loaded model can serve both AR and authorized external clients without being
  loaded twice.

## Internal capability calls versus public API, 2026-08-28

- Agent Rocko's own harness, chat, workflows, and UI should not normally call
  back through AR's public HTTP API. In-process capabilities should be invoked
  through shared typed application-service interfaces to avoid loopback
  serialization, socket overhead, duplicated authentication work, and another
  failure boundary.
- Public API handlers and AR's internal callers must converge on those same
  application services. Neither path may bypass operation identity,
  authorization, H2 scheduling/resource leases, lifecycle state, progress,
  cancellation, artifacts, logging, or error contracts.
- The canonical flow is: authorized internal call or public ingress request ->
  one AR capability service -> operation/scheduler/resource authorities ->
  in-process engine or private worker -> canonical result/artifact/events.
- A capability that must run in another process for GPU isolation, native
  dependencies, crash containment, or upstream architecture should use a
  private AR-owned IPC boundary. Prefer Unix-domain sockets inside the Linux
  distro; use a private loopback port only when the upstream engine requires
  it. This transport remains hidden behind the same typed capability service.
- Donor compatibility APIs are projections/adapters over AR capability
  services, not separate implementations. Internal AR code should use a donor
  HTTP API only when the donor engine is necessarily an isolated unmodified
  service and no stable direct/IPC adapter exists.
- This structure gives internal work the speed of direct calls and remote apps
  the complete API surface without maintaining two behavioral code paths or
  loading models twice.

## Current TQ internal/API call-path finding, 2026-08-28

- Current TQ is a hybrid rather than a uniformly direct-call or uniformly
  API-driven application.
- TQ's browser/WebView UI uses the authenticated HTTP bridge and SSE routes.
  The bridge then dispatches those requests to registered Python handler
  functions inside the same bridge process.
- The agent-chat handler directly constructs and runs TQ's Python `Agent` or
  `Orchestrator`; tool routing, session/memory handling, service lifecycle,
  fleet bookkeeping, and most harness control are ordinary in-process Python
  calls once the request has crossed the UI/API boundary.
- Local llama.cpp and vLLM inference deliberately remain separate serving
  processes. TQ's in-process `ModelClient` calls their OpenAI-compatible
  `/v1/models`, `/v1/chat/completions`, and related endpoints over HTTP on the
  engine port. This is a real process boundary, so a transport is appropriate.
- Hosted model routes use virtual fleet ports. TQ's `ModelClient` makes a
  loopback HTTP call to
  `/api/remote/proxy/<virtual-port>/...` on TQ's own bridge; that proxy injects
  saved credentials, normalizes provider differences, and sends the upstream
  HTTP request.
- Codex SDK and Grok Build are represented through the same virtual
  OpenAI-compatible route. TQ's `ModelClient` loops back through the remote
  proxy, whose Python handler directly invokes the native-runtime adapter;
  the adapter then owns the isolated SDK/CLI subprocess boundary.
- Therefore TQ already gets direct calls for the core harness and HTTP only at
  the UI, model-server, hosted-provider, and native-runtime adapter boundaries,
  but its remote/native model abstraction adds an internal bridge self-call.
  Agent Rocko should preserve TQ's useful normalized routing and compatibility
  behavior while converging internal and public callers on one typed AR
  capability service; private HTTP/IPC should remain only where a separate
  process or external provider genuinely requires it.

## Total remote flexibility and creator-suite status, 2026-08-28

- Agent Rocko is both its own AI harness and a general server for independent
  authorized clients. Every major capability must have a documented remote API
  projection even when AR's own harness uses a faster direct application-
  service call.
- A client must be able to use AR without entering the AR harness. For example,
  a separately opened Codex session may discover AR's capabilities and invoke
  its model, TTS, Omni, ComfyUI, VME, artifact, job, event, and other authorized
  APIs directly.
- Remote availability does not mean exposing every private worker port. One AR
  ingress provides authentication, authorization, discovery, versioning,
  operation/job identity, progress/events, cancellation, quotas, resource
  scheduling, artifacts, logging, and compatibility routes; AR-owned workers
  stay private.
- ComfyUI is expected to remain an isolated private service and to be driven
  through its API where that is the practical stable boundary. Do not force
  ComfyUI into fragile direct-function integration. Preserve the useful Comfy
  workflow, queue, history, progress, artifact, discovery, and compatible API
  behaviors through AR's unified ingress.
- Current creator-suite implementation is partial. TTS is the strongest slice:
  AR owns a private TTS gateway behind 10190, projects the donor TTS route
  families through the one listener, and has qualified real SpeechT5 synthesis
  and managed artifact production on the one direct Python. The remaining TTS
  engines are cataloged but require individual dependency/runtime qualification.
- Current Omni implementation includes AR-owned workload/placement authority
  and one real MiniMax Music 3 load/generate/artifact/unload path through 10190.
  Broad Omni workers, Audio Lab, ACE-Step, standalone sharded models, and ComfyUI
  execution are not yet integrated or qualified.
- Current VME implementation is the AR-owned Linux `vme.project` v1 persistence
  and `/api/project/*` surface. Media ownership, library, timeline, editing,
  FFmpeg/render, preview, and export remain to transfer. The separate VME
  Windows build remains excluded.
- The current product HTTP listener binds loopback only. Authenticated remote
  publication, TLS, quotas, and the full socket/data-plane ingress are still
  unfinished; therefore do not yet claim that the existing creator APIs are
  safely available to network-remote clients.
- The six TQ `isolated_side_work` dashboard donors remain inventoried design-
  rich shadow prototypes. No visual dashboard implementation has started, and
  the user must still be told before UI work begins.

## Pre-UI whole-product convergence, 2026-08-28

- Before implementing the complete GUI or choosing its final frontend
  technology, make Agent Rocko UI-ready through frontend-neutral backend work.
  This work is not authorization to begin visual UI implementation; the user
  still wants advance notice and an explicit exploration of UI options first.
- Establish one versioned capability catalog and API namespace covering the AR
  harness, model inference/management, TTS, Omni, ComfyUI, VME, artifacts,
  operations, components, resources, logs, settings, and shutdown. Preserve
  donor compatibility routes as adapters where useful, not as separate servers.
- Converge public API handlers, CLI/MCP/ACP projections, future GUI callers,
  automation, and direct harness calls on shared typed application services.
  A client may bypass the AR harness but may not bypass authorization,
  scheduling, lifecycle, operation identity, logging, or cleanup authority.
- Complete the authenticated remote-server boundary before claiming total
  flexibility: explicit bind policy, TLS or a deliberate trusted reverse-proxy
  contract, scoped credentials, capability permissions, quotas/rate limits,
  request/body/time bounds, audit attribution, revocation, and safe discovery.
- Normalize long-running work across every capability into common operation and
  job semantics: submit, validate/dry-run, admit, start, progress, result,
  artifact, cancel, retry/recover, fail, unload, and shutdown. Keep donor-native
  identifiers as provenance while returning stable AR identities and errors.
- Build one authoritative event and observability plane before dashboards:
  versioned events, snapshots, cursors/replay, health, resource/queue pressure,
  routing/fallback receipts, costs/tokens, context/memory measures, incidents,
  evaluations, training lineage, governance/audit state, and redacted tell-all
  logs. The future dashboards must consume these contracts rather than scrape
  logs or invent their own state.
- Finish the private worker boundaries. ComfyUI, model servers, dependency-
  incompatible engines, and crash-sensitive GPU workers may remain isolated
  behind private Unix sockets or loopback listeners. AR owns discovery,
  readiness, process identity, resource leases, cancellation, shutdown, and
  zero-survivor cleanup for every worker.
- Continue the optional-component system with exact dependency locks, shared
  caches/libraries where proven compatible, narrow compatibility environments
  only for reproduced conflicts, visible download/build/update estimates, and
  transactional install/update/rollback. The lean base stays fast when every
  optional capability is installed.
- Transfer remaining creator behavior in bounded vertical slices rather than
  copying donor applications wholesale: Comfy workflow/queue/history/artifact
  API, broader Omni engines, remaining TTS engine families, then VME media,
  timeline, render, preview, and export. Each slice must work headlessly through
  the public API before receiving a GUI surface.
- Provide a generated OpenAPI/schema package, documented examples, and a small
  reference client/CLI so independent Codex sessions and other applications can
  exercise the complete server without the AR harness or GUI.
- Qualify the headless product with restart, relocation, concurrency, mixed
  workloads, cancellation, remote authorization, quota, failure, update, and
  complete-shutdown journeys. A mock/headless control console may be used for
  tests, but no visual dashboard should become lifecycle authority.
- Once these foundations are coherent, explore GUI architecture and interaction
  options with the user using the real capability/event contracts. Then choose
  one shared frontend shell and dependency graph for chat, Canvas, creator
  workspaces, Operations Center, and the six dashboard-donor concepts.

## Consecutive pre-UI execution rule, 2026-08-28

- The assistant can execute the recorded pre-UI convergence areas
  consecutively, one bounded area at a time, when the user authorizes work to
  begin.
- Do not create or pursue a persistent goal. Do not interpret a request for
  near-10/10 quality as permission for open-ended expansion, repeated audits,
  speculative perfection work, or spinning on an unavailable external gate.
- Before each area, freeze its concrete deliverables and acceptance evidence.
  Implement the area, run proportionate focused and broad verification, record
  remaining external or deliberately deferred evidence honestly, give the user
  a concise checkpoint, and continue to the next recorded area.
- “Close to 10/10” means production-quality implementation against the agreed
  current scope: complete sibling paths, failure/cancellation/restart/cleanup,
  durable logging, documentation, and tests. It does not mean pretending that
  unavailable GPUs, credentials, remote hosts, certificates, third-party
  services, or every optional model were live-qualified.
- If an external gate is unavailable, finish all safe local work, preserve an
  exact bounded qualification procedure, label the evidence gap, and move on.
  Do not loop, silently weaken the gate, or block unrelated subsequent work.
- This conversation is planning/confirmation only and does not itself start
  the consecutive implementation campaign.

## Pre-UI campaign authorization and requirements-reread, 2026-08-28

- The user subsequently authorized the consecutive pre-UI implementation with
  “ok go for it.” That authorization supersedes the final planning-only line in
  the preceding section; it still does not authorize a persistent goal or
  visual UI work.
- Before continuing implementation, the user explicitly required a reread of
  the reference concepts and build-planning files because omitting concepts is
  a material risk in this large build.
- The resulting durable requirements crosswalk is
  `docs/foundation/pre-ui-convergence-requirements.md`. It maps the full design
  concept families into the nine backend convergence areas and is an acceptance
  aid, not a new lifecycle authority or an invitation to pull later-horizon
  work into an unbounded campaign.
- Implementation must check each bounded area against that crosswalk, current
  user directives, source, tests, accepted ADRs, and exact donor inventories.
  Deferred concepts remain visible and explicitly classified rather than being
  silently forgotten.

## Application-service convergence checkpoint, 2026-08-28

- Pre-UI Area 1 is qualified in source and isolated wheel under ADR 0028.
  Agent Rocko now declares 29 versioned capabilities and composes explicit
  runtime bindings through one frontend-neutral service registry.
- Static catalog definitions must never become a second availability or
  lifecycle authority. Runtime state is projected from the existing owners;
  missing, invalid, mismatched, or stale evidence fails closed.
- Authenticated discovery may show remote-enabled installable capabilities but
  reports invocation authorization separately. Never expose private listener
  addresses, credentials, private capsule/project state, or user contents.
- Direct AR calls and HTTP/WebSocket/CLI/MCP/ACP adapters must converge on the
  same service handler and semantic result/error path. A transport may not fork
  business behavior or bypass H1/H2/H3, operation, artifact, log, or cleanup
  authority.
- The verified source gate is 1,571 passed and six skipped. The isolated no-venv
  wheel passes. Public authenticated transport and the portable-rootfs rebuild
  remain deferred; no visual UI work has begun.
- Continue with Area 2 in
  `docs/foundation/pre-ui-convergence-requirements.md`. Read ADR 0028 and its
  qualification record before changing the service contract or its claims.

## Authenticated remote-ingress implementation direction, 2026-08-28

- Native `/api/v1` requests now use the same AR listener and typed application
  services as direct callers. Public/TLS modes do not expose the old local
  projection or donor paths anonymously.
- Remote credentials are explicit, scoped, revocable, optionally expiring, and
  rate/byte/concurrency limited. A one-time 256-bit bearer token is returned at
  issue time; only its digest is persisted. Tokens and request contents stay
  out of logs.
- Request ID, timestamp, method, path, and body digest are durably fenced.
  Replays and conflicting reuse fail after restart; client timeout does not
  authorize automatic effect duplication.
- Direct non-loopback service requires TLS. A trusted reverse proxy may
  terminate TLS only while AR remains loopback-bound and the proxy supplies its
  independently authenticated boundary header. The proxy must publish only
  native v1 routes.
- HTTPS plus ordered SSE is the base streaming contract. It supplies flush-
  based backpressure and disconnect cancellation without precarious handwritten
  WebSocket code. A standards-library same-port WebSocket upgrade remains
  optional only if a demonstrated bidirectional workflow requires it.
- Core health and exact-confirmation whole-product shutdown are real remote
  service bindings. The shutdown path calls the existing distro cleanup owner,
  returns its receipt, and closes the same listener.
- OpenAI/donor compatibility translators must wait for the corresponding real
  model/creator service binding and fixtures. Do not advertise compatibility
  merely because a similarly named route can be created.
- Operational instructions are in
  `docs/foundation/remote-ingress-operations.md`. No visual UI work began.

## Normalized product-state and media checkpoint, 2026-08-28

- ADR 0030 completes pre-UI Area 3 at the common-contract and storage layer.
  Current source has a full operation lifecycle vocabulary, safe error/job
  snapshots, an H3 read-only projection directory, monotonic generation-aware
  event replay/replacement, a large-file SHA-256 artifact/lineage/reference
  authority with verified byte ranges, and separate durable/transient
  job-document stores with CAS, command idempotency, full revision history,
  explicit migration, last-known-good recovery, and tombstones.
- The full source gate is 1,612 passed, six expected skips, and 399 passed
  subtests in 229.23 seconds. Ruff, compilation, 116 active JSON files, diff
  check, and an isolated no-venv wheel passed. The wheel is
  `build/wheel-product-state-20260828-201500/agent_rocko-0.1.0-py3-none-any.whl`,
  876,984 bytes, SHA-256
  `7E151550B95DF5F3D6A7A61E5DAF367AEC659417CC23E7EAE4567647CB44607D`.
- Specialized authorities still own transitions. Only H3 has a normalized
  source adapter so far; TTS/model/component/Omni/ComfyUI/VME adapters follow
  their real runtime transfers. In-process verified artifact ranges exist, but
  raw remote content is not advertised until the data-plane route is
  implemented. The VME file-backed foundation has not yet been cut over to the
  generic document owner.
- Continue with Area 4 in
  `docs/foundation/pre-ui-convergence-requirements.md`: private worker
  lifecycle and complete shutdown. Do not add a second lifecycle owner,
  listener, Python, or venv; do not start visual UI; and do not claim this
  wheel is installed in the retained portable rootfs. Read ADR 0030,
  `docs/foundation/product-state-media-and-documents.md`, and its qualification
  record before changing these contracts.

## Private-worker lifecycle and complete-shutdown checkpoint, 2026-08-28

- ADR 0031 completes pre-UI Area 4 in current source. One durable worker
  registry composes the existing listener state machine, exact distro process
  containment, current TTS/MiniMax supervisors, and H2 resource cleanup; none
  of those singular authorities was replaced.
- Port reservation now precedes spawn, exact process identity precedes ready
  commit, and a five-second heartbeat renews 30-second listener leases only
  while the one exact component process and current readiness probe pass.
  Restart demotes readiness, exact healthy TTS may be adopted, ambiguous or
  secret-lost workers are quarantined and reaped, and a new distro instance
  cleans the previous exact worker identity before rebinding.
- MiniMax reserves CPU, selected CPU-offload RAM, process/I/O and 22 GiB on its
  stable GPU UUID through H2 before spawn, binds the exact process, renews that
  fenced lease, and releases it only after cleanup confirmation. Fresh product
  resource policy includes observed stable GPU capacity with 512 MiB per-device
  safety headroom. No GPU/model was loaded for this slice.
- Whole-product composition always includes private-worker cleanup and, when
  H2 is enabled, a resource finalizer. Unconfirmed non-process activities make
  shutdown incomplete; they are never silently cleared. The existing distro
  shutdown receipt remains final truth.
- The full source gate is 1,627 passed, six expected skips, and 399 passed
  subtests. Ruff, compilation, 119 active JSON files, diff check, focused real
  child/local-HTTP/H2 tests, and an isolated no-venv wheel pass. Evidence is
  `docs/qualification/2026-08-28-private-workers-and-complete-shutdown.json`.
- ComfyUI, remaining Omni/TTS workers, inference servers, and any proven narrow
  compatibility environment follow through the same boundary during Area 5;
  they are not advertised as current workers. No visual UI work began.
- Continue with Area 5 in
  `docs/foundation/pre-ui-convergence-requirements.md`: headless creator
  capability transfers, beginning with the real ComfyUI workflow/API slice.
  Read ADR 0031 and
  `docs/foundation/private-worker-lifecycle-and-shutdown.md` first.

## Headless ComfyUI control-plane checkpoint, 2026-08-28

- ADR 0032 transfers the first Area 5 slice into the one product authority. The
  `comfy.manage` and `comfy.workflows` bindings use the authenticated v1 ingress
  and the same direct handlers used by Rocko; there is no donor public proxy or
  additional public port.
- Accept only bounded API-format graphs. Validate live node availability before
  submit when executing; do not guess a UI-workflow conversion and do not load
  weights during analysis.
- Reserve the durable operation before `/prompt`. Exact replay returns existing
  truth. A crash, timeout or malformed success before durable prompt identity
  is `indeterminate` and is never automatically submitted again; an explicit
  4xx is a known rejection.
- Pending cancellation uses exact queue deletion. Prefer exact running-job
  cancellation. Global interrupt is permitted only for a dedicated instance
  whose sole running prompt is the requested target.
- Stream outputs into the shared artifact authority with bounds, hashing,
  signature checks, provenance and deterministic operation references. Record
  technical validation separately from perceptual review; do not expose donor
  filesystem paths.
- Managed Comfy launch uses the active direct AR Python, no venv, managed
  loopback ports 18388-18399 and AR-owned data/cache/log roots. H1 reserves
  before spawn; GPU starts require stable-UUID H2 budgets and cleanup-before-
  release. Reconciliation is filtered so it cannot disturb TTS/Omni workers.
- The full source gate is 1,652 passed, six expected skips, and 399 passed
  subtests. The isolated wheel is 931,637 bytes with SHA-256
  `6513E383585F64105064E276FC987CCDC6D7BC9ED7BAA373FBE0BFAD730AE1C8`.
- Honest limit: this is the qualified Comfy control plane, not full Area 5.
  Comfy/source/models are not installed by this slice; no model/GPU/perceptual
  run occurred; remote raw artifact delivery and Linux portable proof remain.
  Continue Area 5 with broader Omni workers/placement and the shared CPU-first
  finishing substrate. No visual UI work may begin without telling the user.

## Omni catalog and shared native media checkpoint, 2026-08-28

- ADR 0033 records twelve current Omni engine families and preserves dedicated
  single-device, compatible sharding, component split, staged execution,
  replicas, and explicit CPU offload as different plans. Catalog discovery is
  weight-free; analysis observes trusted current hardware and distinguishes a
  valid plan from an installed/ready adapter. Catalog rows never imply model
  availability.
- ADR 0034 binds one `media.finish` runtime and the `vme.render` compatibility
  identity to the same service. Remote and direct callers submit only immutable
  artifact IDs and reviewed typed transforms—never paths, commands, arbitrary
  FFmpeg arguments, filters, shell, or environment input.
- FFprobe/FFmpeg stages use H2, exact distro containment, bounded logs,
  timeouts, explicit CPU threads, durable operations, cancellation, explicit
  restart recovery, CAS lineage, technical validation, and readable processing
  manifests. Real CPU WAV and MP4 fixtures pass with zero active leases.
- Broader Omni engine execution, remaining TTS, advanced native composition,
  learned enhancement, full VME timeline rendering, remote raw artifact bytes,
  perceptual review, Linux wheel/rootfs evidence, and all visual UI remain later
  gates. Do not begin visual UI without telling the user first.

## Typed TTS application-service checkpoint, 2026-08-28

- The requirements reread confirmed that the old TTS proxy was not sufficient
  for the current `/api/v1` architecture. `tts.manage`, `tts.synthesize`, and
  `tts.transcribe` are now real typed application-service bindings to the
  private AR-owned gateway.
- Preserve the gateway's current engine-specific schema and controls. Do not
  flatten every TTS family to a small universal request and do not let a caller
  supply private paths, donor routes, headers, output directories, or raw
  reference-audio fields.
- Synthesis submission reserves an AR operation before dispatch. Exact replay
  returns the stored result; ambiguous dispatch never automatically repeats.
  Chunk edit/rerun and SRT generation use separate durable command identities.
- Voice imports accept immutable audio artifacts only and require an explicit
  consent receipt. Transcription inputs also use immutable artifacts. These
  bytes stream over the private listener without base64 expansion.
- Audio, SRT, timing, and transcription documents enter the common CAS with
  lineage. Public results redact private paths, listener ports, tokens, and
  private URLs. Technical validation and perceptual review stay separate.
- Optional components remain the install/update/removal authority for heavy
  model packs, and coordinated AR shutdown remains the only public shutdown
  authority. No model, GPU, second Python, venv, public port, or UI was added.
- The complete TTS-named regression gate passes 404 tests, one expected skip,
  and 46 subtests. Individual engine execution/perceptual proof and portable
  Linux installation remain later evidence gates. Read ADR 0035 and
  `docs/foundation/headless-tts-application-services.md`.

## Typed VME project/timeline checkpoint, 2026-08-28

- ADR 0036 and the VME concept reread supersede the envelope-only assumption.
  `vme.projects` and `vme.timeline` now use typed authenticated application
  services; the donor 159-route bridge and separate Windows build stay out.
- One `media_bin` maps stable media IDs to verified immutable artifacts across
  library, timeline, creator output, rendering, and remote clients. Never add
  caller filesystem source paths or expose the artifact store's relative path.
- Timeline preview is non-mutating. Apply requires exact revision/token plus
  command/idempotency identity, emits ordered events and inverse descriptions,
  and creates reference-aware artifact retention. Recovery must never repeat
  an already-written command.
- `vme.render` continues to share `media.finish`; do not create another FFmpeg,
  job, resource, artifact, ingress, or shutdown authority.
- Core media/track/clip/transition semantics are locally qualified. Advanced
  effect/animation/composition parity, real perceptual rendering, portable
  Linux and final wheel evidence remain later gates.
- This slice added no Python, venv, public port, GPU/model load, or UI. Read
  `docs/foundation/headless-vme-project-and-timeline.md`. Tell the user before
  visual UI work.

## Content-free observability/resource checkpoint, 2026-08-28

- ADR 0037 implements the single pre-UI observability authority behind
  `observability.read` and `resources.read` on the authenticated 10190 ingress.
  It is read-only and cannot become a second control or lifecycle owner.
- Durable normalized events use exact source/event replay fences, generation
  and sequence cursors, stable correlations, confidence/redaction declaration,
  bounded queries/storage, and explicit fail-closed capacity. Streams are
  hints over durable history.
- Measures preserve delta, cumulative, distribution, and gauge semantics;
  known, estimated, included, local-hardware, and unknown cost/data states are
  distinct. Unknown is null, never a healthy zero. Distribution summaries
  retain raw events and expose minimum/p50/p95/p99/maximum.
- The application-service audit feed and optional harness model-meter feed are
  live and content-free. Native Codex/Grok CLI token usage remains cumulative;
  request-shaped provider usage is delta. Telemetry failure cannot alter the
  actual application/model result.
- Host counters and the H2 broker are projected read-only. The future
  context/memory, training, governance/incident/update, and evaluation/
  regression feeds are registered but remain explicitly unavailable until
  connected to real authorities.
- The six `isolated_side_work` dashboards donate concepts, schemas, reducers,
  fixtures, tests, and later UI components only. Their fixture workers are not
  production truth, and no visual UI work has begun.
- This slice added no new Python, venv, public port, model/GPU work, donor
  runtime, scheduler, or state-transition owner. Read
  `docs/foundation/content-free-observability-and-resources.md`.

## Lean optional-component checkpoint, 2026-08-29

- ADR 0038 binds the optional catalog/state authority to `components.read` and
  `components.manage` through the same direct and authenticated remote service
  registry. No separate installer server or port is permitted.
- First run must remain lean and fully opt-in. Unselected components download,
  build, start, warm, reserve, and load nothing. Exact estimates are shown when
  known; missing size/time/cost/license/hardware facts remain unknown.
- Preserve one direct CPython 3.14.7 and no venv by default. A compatibility
  exception needs reproduced irreconcilable-conflict evidence, named owners,
  exact locks and budgets, independent lifecycle, and removal proof.
- Planning must execute nothing, deduplicate exact-compatible shared groups,
  reject unqualified targets/conflicts, and require confirmation for expensive
  work. Update discovery must not mutate credentials or begin work.
- The current production executor is limited to separately qualified native
  locks, presently Codex. Do not represent generic transaction machinery as
  qualification of pending Python/source/model/content packs.
- Remaining pack gates include resumable/cooperatively cancelled acquisition,
  full SBOM/license handling, shared-blob reference accounting, repair/disable,
  driver-specific verification, and portable wheel/rootfs evidence.
- This checkpoint added no Python, venv, public port, model/GPU work, donor
  runtime, automatic expensive work, or UI. Read
  `docs/foundation/lean-optional-components.md` before extending it.

## Generated native API/reference-client checkpoint, 2026-08-29

- ADR 0039 generates OpenAPI and the public-schema hash manifest from the same
  strict application-service catalog used by direct and ingress calls. Never
  maintain an unrelated route description.
- `contracts.read` serves manifest, OpenAPI, examples, and exact allowlisted
  schemas through authenticated 10190. Dynamic discovery remains readiness and
  authorization truth.
- The independent standard-library client/CLI supports native invocation, SSE
  terminal receipts, durable generation/cursor replay, final operation reads,
  capability-native cancellation, and resumed verified artifact downloads.
- Unsupported or lossy OpenAI/MCP/ACP/donor mappings must reject or direct the
  caller to the native contract. They may not silently drop native fields.
- Remote artifact ranges use the common CAS, exact range receipts, and final
  SHA-256 before publication. Base64 JSON overhead is a declared current limit;
  a binary projection may optimize it later without adding an authority/port.
- Harness chat and model-inference examples remain marked as requiring a
  qualified production binding. Route declaration is not availability.
- Continue with Area 9 headless/wheel/rootfs qualification. This checkpoint
  added no Python, venv, public port, model/GPU workload, or visual UI. Read
  `docs/foundation/native-api-and-reference-client.md`.

## Area 9 headless/portable checkpoint, 2026-08-29

- ADR 0040 is the current qualification authority. The implemented nine-area
  pre-UI foundation passes source, isolated no-venv wheel, relocated rootfs,
  and separate fresh-rootfs lifecycle profiles.
- Final generated portable artifact:
  `build/portable/AgentRocko-0.1.0-20260829-014249`. Its rootfs is
  1,247,385,600 bytes, SHA-256
  `4571CAFC3310A5343B8610F162CE019DD782DA757A070684C8C652D17584B90C`.
  It has one direct AR-owned CPython 3.14.7, no venv, one public ingress at
  10190, no build toolchain, and lean embedded-engine defaults.
- The root-level visible portable envelope remains the older guarded
  generation until a separate promotion action is authorized/performed. Never
  describe it as the `20260829-014249` generation merely because that build is
  retained under `build/portable`.
- The full source suite passes 1,710 tests, 6 skips, and 399 subtests; the
  maintained product source/tests/Linux-qualifier Ruff scope is clean. The
  separately recorded whole-repository audit still has 43 existing E402
  findings in transplanted TTS engine files. The corrected 1,059,316-byte
  universal wheel passes plain-target qualification without a venv.
- The fresh portable test performs two real starts and proves persistent native
  credentials/state, authenticated API access, typed query parameters,
  discovery/contracts, 16 concurrent health calls, SSE terminal delivery,
  ranged/resumed artifact retrieval, current VME semantics, clean native and
  legacy shutdown, idempotent stop, closed checked ports, and no owned process
  survivor.
- Production harness/model application-service bindings now exist, but lean
  first start correctly reports them `not_installed` until the model harness is
  enabled. Do not convert route presence into a readiness or model-load claim.
- The first fresh attempt exposed a real GET query decoding defect. Keep query
  type conversion explicit and contract-owned; do not replace it with
  reflective/name-guessing voodoo. The clean rebuilt artifact contains the
  tested correction.
- Local model loading and GPU profiles remain deferred by user direction while
  the GPUs are busy. Non-loopback TLS is source-qualified but not rootfs-run.
  Optional-pack live breadth, donor parity, perceptual output, mixed/rack
  performance, and neutral competitor benchmarks remain later gates.
- This checkpoint closes the current headless foundation boundary, not the
  whole Agent Rocko product and not a 10/10 superiority claim. No UI was
  implemented. Before any visual UI work, first discuss the unified UI and
  dashboard options with the user, including the six TQ `isolated_side_work`
  dashboard concepts.
- Evidence is in
  `docs/qualification/2026-08-29-area9-source-wheel.json`,
  `docs/qualification/2026-08-29-area9-final-relocated-portable.json`, and
  `docs/qualification/2026-08-29-area9-final-fresh-portable.json`. Read
  `docs/foundation/pre-ui-headless-integration-and-qualification.md` before the
  next implementation phase.

## Self-awareness, self-build, and orchestrator truth audit, 2026-08-29

- The complete planning/code audit is recorded in
  `docs/reports/harness/2026-08-29-AR-SELF-AWARENESS-SELF-BUILD-AND-ORCHESTRATOR-AUDIT.md`.
- "Self-aware" continues to mean operational self-knowledge of exact build,
  source/capability implementation, dependencies, runtime ownership, durable
  agents/operations, evidence, qualification, and the last healthy rollback
  target. It is not a consciousness claim.
- The repository contains qualified implementation/capability graph, durable
  master/sub-capsule graph, operation DAG, recursive supervisor, schedules,
  verified context/history, bounded candidate assembly, independent
  qualification/review, guardian promotion/rollback/resume, native Windows
  recovery, and controlled learning-policy foundations.
- Do not describe those libraries and qualification journeys as an already
  finished live self-building product. The normal `agent-rocko serve`
  composition does not yet instantiate the H3 graph/history/implementation
  authorities or the H4 self-build authority chain. The current 32-capability
  product catalog has no agent-graph, implementation/history, or self-build
  service route. The opt-in production harness remains the narrower H1
  worker/reviewer chat and repository-analysis runtime.
- `config/product/agent-rocko.json` is stale: it still reports `preassembly`
  and dependency qualification required despite the separately qualified
  `AgentRocko-0.1.0-20260829-014249` direct-Python portable. Future self-model
  reconciliation must surface conflicts among declared config, build
  manifests, qualification evidence, guardian state, and live observation.
- At audit time no process listened on AR port 10190. The visible root envelope
  retained rootfs hash `47B4A4EC...E6CF4`; the newer qualified retained artifact
  has rootfs hash `4571CAFC...B90C` and remains unpromoted. Never confuse newest
  retained/qualified with active/installed.
- A focused current regression audit passed 107 tests in 25.58 seconds on the
  local Python 3.13.11 development interpreter. The retained portable has
  separate direct CPython 3.14.7 qualification evidence.
- The next implementation boundary, when requested, is convergence: boot one
  persistent master capsule/fabric, expose capsule and self-knowledge services
  through the existing authenticated single ingress, bind H3 supervision to
  H1/H2 execution, then compose the already-qualified H4 transaction behind
  explicit user authority. Add no second scheduler, queue, Python, venv, port,
  or lifecycle owner.
- No product or visual UI code was changed during this audit. Continue to tell
  the user before any visual UI work begins.

## Self-aware/master-orchestrator completion direction, 2026-08-29

- Bring AR's self-awareness, guarded self-building, and CEO/master plus
  sub-orchestrator product composition as close to 10/10 as honestly possible.
- Do not create a persistent goal. Do not spin out or broaden the campaign into
  unrelated research. Preserve **No fancy precarious voodoo code** and
  **Speed is King; Quality is God**.
- Work in bounded dependency-ready slices: production capsule/fabric bootstrap;
  reconciled implementation/runtime/build self-model; capsule/history/self-build
  application services on the existing ingress; H3-to-H1/H2 execution binding;
  ordinary-chat guarded self-build; scoped restart/recovery reconciliation; then
  representative failure, privacy, restart, and installed-product journeys.
- Reuse the existing event kernel, H2 broker, H3 graph/supervisor, H4 candidate
  and guardian chain, single Python, single ingress, containment, logs, and
  lifecycle authority. Add no duplicate scheduler, queue, persistence owner,
  Python, venv, port, or broad shell.
- Treat "close to 10/10" as completion of the accepted local/product scope with
  direct evidence. Do not manufacture GPU, long-duration, neutral-competitor,
  or unavailable external proof. Record such evidence gaps once and continue
  useful in-scope work.
- Visual UI remains later and requires advance discussion with the user before
  implementation.

## Production self-aware CEO fabric checkpoint, 2026-08-29

- The accepted bounded self-awareness/self-build/master-orchestrator campaign
  is implemented and qualified. The normal product composition now owns one
  durable `rocko` master capsule, bounded sub-orchestrators, teams, product-domain
  goals, schedules, mailboxes, H3 recursive operations, implementation/history
  self-knowledge, and the H4 candidate chain. No Codex persistent goal was
  created or used.
- The services are available directly and remotely through the existing
  authenticated application-service registry and port 10190. Preserve one H1
  harness, one H2 broker/configuration, H3 graph/supervisor family, H4
  qualification/review chain, artifact authority, operation log, Python, and
  shutdown owner.
- Capsule role/skill/provider/authority context must be placed in the actual
  model system message and bound to the routing receipt. Cross-subtree
  authority is rejected, durable replay cannot execute a model twice, and
  restart reconciliation fails stale ambiguous work closed.
- Self-build remains explicit, typed, assessment/approval bound, sealed,
  independently qualified and independently reviewed. Production Python may
  report native-guardian promotion readiness but may not replace its own
  installed product. The native Windows guardian remains the only installed
  promotion/rollback/recovery authority.
- Do not claim ordinary natural-language chat automatically executes mediated
  tools or self-build. Do not claim every recursive workload includes the
  general mediated-tool runner. Do not claim schedule assignment means hidden
  automatic code execution. Those are later bounded composition gates.
- Final source evidence is 1,718 passed, 6 skipped, and 399 passed subtests;
  the exact changed source/test Ruff scope passes. Whole-repository Ruff still
  has only the 43 already-known transplanted-TTS E402 findings.
- Latest fully qualified portable artifact:
  `build/portable/AgentRocko-0.1.0-20260829-061857`, 1,248,235,520 bytes,
  SHA-256
  `F983749C52B601632D3DDEE0B2425A53D0EFAC30AC00007A69756E8CD06A2789`.
  It has direct PGO/LTO CPython 3.14.7, no venv, no build toolchain, one ingress,
  and a lean default. Relocated and fresh two-start qualification pass with 38
  capabilities/OpenAPI paths and no checked listener/process survivor.
- The root-level visible guardian envelope was not promoted. Never call the
  retained `20260829-061857` generation active or installed until an explicit
  guardian promotion transaction proves it.
- Read
  `docs/reports/harness/2026-08-29-AR-PRODUCTION-SELF-AWARENESS-SELF-BUILD-AND-CEO-FABRIC-REPORT.md`
  and the two `docs/qualification/2026-08-29-production-self-aware-final-*`
  records before continuing.
- No UI work occurred. Tell the user and discuss the unified UI/dashboard
  options before making any visual UI change.

## Unified harness completion campaign, 2026-08-29

- The user directed AR to bring the harness and all locally implementable
  non-UI concepts as close to 10/10 as possible. Trust the extensively tested
  TQ harness architecture and use focused adaptation tests plus one
  proportional integration gate; do not spin into unnecessary model, GPU,
  stress, soak, or repeated full-suite testing.
- No persistent Codex goal may be created. Continue to obey **No fancy
  precarious voodoo code** and **Speed is King; Quality is God**. Robustness
  means explicit contracts, bounded inputs/results, exact identities/hashes,
  fail-closed effects, durable replay, and honest unavailable states.
- TQ/harness, TTS, Omni, ComfyUI, and the Linux VME capability set are one AR
  system. Self-awareness and self-building must cover all of them plus the
  shared foundation; they are not separate embedded applications or competing
  bridges.
- Ordinary master and sub-orchestrator chat now projects the same frozen
  application-service registry used by authenticated remote clients into
  capsule-scoped mediated tools. Direct in-process execution avoids loopback
  HTTP. The one remote API remains fully available for independent clients.
- Read-only service tools execute under exact capsule/service scopes. All
  other capabilities require exact durable approval before their handler runs.
  `harness.chat` and `orchestrators.chat` are never exposed recursively as
  model tools. Resumption reuses the same durable request without repeating
  the first provider turn.
- Recursive repository/application workers now use the mediated runner when
  their selected role/skill route exposes tools. The application-service
  worker is observational only; do not invent implicit recursive effect
  approval or hidden task-text execution.
- The canonical routing policy is version 1.7.0 with 11 roles, 12 skills, and
  11 exact phase routes. Master chat selects both unified services and bounded
  repository inspection so self-awareness/self-build planning can inspect
  exact source without broad shell access. The operational self-model reports this policy and
  divides every registered capability exactly once across Agent/TQ harness,
  TTS, Omni, ComfyUI, VME, and shared-foundation views.
- The authenticated `orchestrators.chat` service supports `send`, `pending`,
  `status`, and `approve`. The authenticated principal is always the approver;
  a caller cannot impersonate one. The generated public examples document the
  paused-approval sequence.
- Whole-repository Ruff is now clean. The 43 TTS E402 findings were all caused
  by intentional engine-local path bootstrap and optional feature-local
  imports; narrow documented file-level E402 exceptions preserve that required
  behavior rather than reordering the transplanted engine.
- Provider tool calls are reconstructed during durable chat replay, preventing
  loss of normalized tool-call state in older/general replay paths.
- ADR 0041 and
  `docs/foundation/unified-mediated-application-services.md` govern this
  composition. No second Python, venv, scheduler, resource broker, public port,
  API authority, donor runtime, model/GPU workload, or visual UI was added.
- Final proportional verification passed 1,727 tests, 6 expected skips, and
  399 subtests in 408.08 seconds. Whole-repository Ruff and maintained Python
  compilation pass. The current outcome and honest multi-scope ratings are in
  `docs/reports/harness/2026-08-29-AR-UNIFIED-HARNESS-COMPLETION-REPORT.md`.

## Creative distro port and flattening audit, 2026-08-29

- The user identifies TTS Server, Omni Studio (including ComfyUI), and Video
  Maker Editor as extensively tested donor codebases. Trust their maintained
  donor behavior and focus effort on complete, faithful transfer and AR
  adaptation rather than repeatedly retesting the donors themselves.
- Current audit result: the common one-Python/one-ingress/resource/artifact/
  shutdown foundation is strong, but the complete creative port is only about
  4.5/10. TTS source preservation is high; most TTS optional engine packs,
  most Omni engines, and much of VME's advanced editor/render/Audiogen behavior
  remain untransferred or unqualified.
- Do not describe the Omni/TTS libraries as fully flattened yet. One large
  direct-CPython union and SpeechT5/MiniMax have qualification evidence, but all
  five shared dependency groups and every creator component remain pending in
  the production optional-component catalog, and general Python/source/model
  install drivers are not qualified.
- Preserve the sophisticated donor behavior explicitly: TTS chunking,
  processing, verification, job recovery and worker isolation; Omni
  ACE-Step/Audio Lab/standalone/Comfy semantics; and VME Audiogen, render,
  effects, animation, beats, subtitles, media analysis, and orchestrator tools.
  Do not replace them with shallow facades.
- Immediate truth gaps to remember: native `omni.generate` is declared but
  unbound; MiniMax output is not in the common artifact store; VME render is
  shared media finishing rather than a project timeline compiler; full secure
  remote donor parity and real cross-suite creator journeys are incomplete.
- Full evidence and ordered recommendations are in
  `docs/reports/creative/2026-08-29-AR-CREATIVE-DISTRO-PORT-AND-FLATTENING-AUDIT.md`.
- This was an audit only. No UI, model/GPU workload, donor mutation,
  production-code repair, optional install, or portable rebuild occurred.

## Superseding creative distro convergence checkpoint, 2026-08-29

- The audit-only 4.5/10 snapshot above is historical. Its bounded repairs and
  source transfers are implemented in current source. Read
  `docs/reports/creative/2026-08-29-AR-CREATIVE-DISTRO-CONVERGENCE-REPORT.md` for current truth.
- Preserve one direct AR CPython 3.14.7, no qualified venv, one authenticated
  10190 ingress, one H1/H2/resource/operation/artifact/optional-component/
  shutdown authority, and private workers only behind typed adapters. The
  creative systems are one AR product, not three embedded public apps.
- TTS now has typed bounded job/project/voice/archive parity and shared-CAS
  imports. The 21-effect donor editor is AR-owned `media.audio`; do not restore
  a duplicate audio authority or expose donor paths.
- MiniMax is bound through durable `omni.generate` and common CAS. All twelve
  Omni families have source-transfer truth; only MiniMax has weighted runtime
  verification. The generic worker's real authenticated idle-child proof is
  control-plane evidence only. Keep remote model code opt-in and fail closed.
- VME now contains the 82-file Linux Audiogen transfer, 51 recipes, durable
  `vme.audio`, and the exact 22-transition render preflight. Do not import the
  separate Windows build. Do not call preflight a completed advanced FFmpeg
  compiler.
- Shared `python.media-core` and `python.accelerated-inference` locks are
  qualified. `python.comfy-stack`, native/content packs, creator components,
  weighted engines, and most perceptual evidence remain explicit later gates.
  Do not call the dependency flattening fully installed until those gates pass.
- Current source has 40 capabilities/OpenAPI paths and a proven Omni-CAS-to-VME
  journey. Proportional evidence is recorded in the convergence report. No
  model/GPU work was run and no visual UI work occurred.
- Retained portable `20260829-061857` predates current source. Do not call it
  current, active, or promoted. Rebuild only for an intentional next installed
  checkpoint.
- The next bounded implementation work is shared Comfy lock/real workflow,
  one generic Omni weighted adapter at a time, the VME project-to-FFmpeg
  compiler, and individual TTS packs. No persistent Codex goal, no spinning,
  no broad donor retesting, and no visual UI before telling the user and
  discussing options.

## Full codebase robustness audit, 2026-08-29

- The user requested a complete AR source, planning, donor, resource,
  performance, memory, archaic-code, and no-voodoo audit. Suspected stubs must
  be reported before removal. No suspected stub or legacy surface was removed.
- The audit and exact remaining gates are durable in
  `docs/reports/audits/2026-08-29-AR-FULL-CODEBASE-ROBUSTNESS-AUDIT.md`; machine evidence is
  `docs/qualification/2026-08-29-full-codebase-robustness-audit.json`.
- Repaired defects: globally bounded ingress handler threads and idle/TLS
  sockets; bounded Comfy in-memory artifacts and MiniMax JSON; streamed log
  rotation/tailing; guardian and Comfy child-handle reaping; explicit SQLite
  commit/close in tamper fixtures; runtime invariants that survive `python -O`;
  visible double audit-sink failure; and ordinary VME `re` import.
- Setuptools 80.9.0 was vulnerable to CVE-2026-59890. Live pins now use
  84.0.0. Foundation-lock SHA-256 is
  `ba953b3ea5f690161e0daf31f79a91630bfb55787f968baa99560ec17e3c7444`;
  core-lock SHA-256 is
  `41ec80537fd462a23ada05a6602234f225c6a8345f5f7d58d0379407ea0002dd`.
  Both audited locks report no known vulnerabilities.
- Broad CPU-only regression passed 1,756 tests, 10 skips, and 399 subtests in
  496.74 seconds. It surfaced 14 resource warnings; after repair, the exact
  affected suite passed 34 with 1 skip while resource/unraisable warnings were
  errors. Packaging/shared-graph tests passed 27. Ruff, compilation,
  optimized-mode import, `pip check`, and wheel build/install/import pass.
- Current wheel: `agent_rocko-0.1.0-py3-none-any.whl`, 1,326,460 bytes,
  SHA-256 `6acb7857112eaa895daa196c2ff838bfa1fb7cae432cb7704f240398fa43a6ab`.
- Do not delete `build/` yet. It contains about 20.07 GB: 14.97 GB portable
  generations and 5.02 GB qualification envelopes. The build pipeline has no
  retention policy. Ask the user to choose rollback depth before any exact
  cleanup. The directory name also shadows the optional Python `build` package.
- Incomplete/legacy notice: ACE-Step upstream API/mode/LoRA guards, abstract
  native CLI adapter methods, the Audiogen granular-resynthesis roadmap note,
  route-specific unsupported-modality guards, source-checkout `sys.modules`
  shims, legacy checkpoint/TTS/VME readers, and the loopback projection were
  reviewed and retained. They cannot be removed mechanically.
- `agent_rocko.__init__` remains an explicit startup bottleneck: 3,383 lines,
  around 1,545 exports, 418 modules loaded, and about 1.18 seconds per fresh
  import on the audit host. Do not replace it with a dynamic lazy-import map;
  use a future staged explicit API split if startup optimization is prioritized.
- Donor state: TTS has no Git commit identity; Omni is clean at
  `0d03820f443e74b34fae5b604a1924157ba80505`; VME is pinned to
  `189789d69f07392d7876077d41658c2a35747a5d` while the present donor has 88
  dirty entries. Freeze the intended VME state before transferring newer work.
- Current source is still newer than the retained Linux rootfs. No GPU/model,
  visual UI, second Python, or venv was used or created. Remaining planned
  breadth is explicitly listed in the audit and must not be called complete.
- Clarification requested by the user: “unresolved” in the robustness audit
  does not mean a reproduced bounded defect was knowingly left unfixed. It
  means either user authority is required (retained-build deletion or stub
  removal), external/deferred proof is required (GPU/model/Grok), donor source
  authority is ambiguous (88 dirty VME entries), or the item is a substantial
  planned implementation body rather than an audit repair. Rebuild the
  portable only after the selected source checkpoint is stable so another
  immediately stale 1.24 GB generation is not created.

## 2026-08-29 intuitive donor-convergence directive

- Resolve the audit's remaining local issues rationally instead of treating dirty
  donor trees as unusable. The four donors are extensively worked development
  trees and may contain valuable coherent work beyond their last clean commit.
- Inspect plans, implementation, tests, and dependency shape together. Transfer
  useful, tested, directionally consistent behavior into AR; adapt it to AR's one
  Python, one ingress, common resource/artifact/operation/shutdown planes instead
  of stacking donor applications or copying their public runtimes.
- Complete genuine stubs when the intended behavior is sufficiently supported by
  donor code and tests. Retain explicit fail-closed incompatibility guards when a
  safe implementation cannot be proven; do not guess around upstream APIs.
- Remove verified regenerable caches, duplicate qualification debris, and obsolete
  build artifacts when the exact resolved target is safely inside the AR workspace.
  Preserve useful rollback evidence and all user source work.
- No UI work in this operation. Continue to avoid model/GPU loading, a second
  Python, venv creation, persistent goals, precarious metaprogramming, and
  disproportionate test campaigns.
- Applied result: TQ's symbolic Comfy compiler and the dirty-tree VME
  full-production document assembler are now bounded AR-owned actions on the
  existing unified services/API. Exact donor and adapted hashes, behavior,
  tests, and remaining real gates are in
  `docs/reports/audits/2026-08-29-AR-INTUITIVE-DONOR-CONVERGENCE-AND-CLEANUP-REPORT.md`.
- Current qualified and visible portable generation is `20260829-123904`:
  1,248,808,960 bytes, SHA-256
  `6FA378BA2BEC153981899A757002682C428B58871B94979A7BDDA9DC71ACFDF1`,
  one direct PGO/LTO CPython 3.14.7, no venv, and one 10190 ingress. Fresh and
  relocated qualification pass; the prior generation and one exact visible
  rollback remain.
- Safe retention now keeps two portable generations and one visible rollback.
  The two cleanup passes removed 18,819,391,294 logical bytes of generated
  material. Source, donor, planning, and qualification evidence were retained.
- Final developer-cache cleanup removed another 59,906,306 logical bytes from
  31 Python/test cache directories and the exact regenerable Rust guardian
  `target` directory. Total cleanup for this operation is 18,879,297,600
  logical bytes across 95 generated directories.

## Pre-UI foundation completion directive, 2026-08-29

- Complete all locally finishable foundations now. Do not run GPU-dependent
  qualification while the GPUs are occupied. The extensively tested TQ,
  Omni/Comfy, TTS, and VME donor GPU/model paths may be adapted without
  repeating donor validation; exact AR integration GPU proof follows later.
- GPU deferral is an evidence boundary, not permission to leave deterministic
  lifecycle, API, resource, artifact, compiler, self-build, observability,
  import, documentation, or portable packaging foundations unfinished.
- Implemented source result is ADR 0047: qualified shared-blob component packs,
  authenticated binary artifact ranges, the pure VME FFmpeg compiler, real
  content-free observability adapters, durable reviewed-candidate promotion
  handoff, an explicit lightweight package root, and one cross-creative CPU
  journey.
- The natural-language self-build entry is the existing mediated model-tool
  catalog. Do not add regex intent guessing. The final handoff cannot promote
  the serving process; portable building and native-guardian replacement stay
  separate exact authorities.
- `agent_rocko.__init__` is no longer the startup bottleneck recorded in the
  robustness audit. The broad compatibility surface is explicit at
  `agent_rocko.legacy_api`; new code imports its owning module.
- No visual UI work is part of this foundation completion. Before any UI code,
  tell the user and discuss how the unified chat, creator workspaces, and
  planned operations dashboards should come together.
- Applied portable result: generation `20260829-145430` is built, relocated,
  fresh-lifecycle qualified, and visibly promoted. Rootfs size is
  1,249,505,280 bytes and SHA-256 is
  `90452810A9BF70308518F605F91445D90986F46AD7783973EEEE44D2E7092772`.
  It has one direct PGO/LTO CPython 3.14.7, no venv/build toolchain/donor
  runtime dependency, one 10190 ingress, clean two-path shutdown, and no
  checked survivor. GPU/model/perceptual work remains explicitly deferred.
- The first fresh run found only a stale external qualifier assumption after
  binary streaming reduced the fixture from several JSON chunks to one binary
  range. Preserve its evidence. The corrected gate passed on a new untouched
  import; it changes no runtime code and will enter the next normal image.
- Visible retention keeps the new generation, prior `20260829-123904`, and one
  rollback envelope. The final retention pass removed 2,502,908,329 bytes of
  superseded generated material and did not remove source, plans, donor files,
  or qualification evidence.

## UI research and planning directive, 2026-08-29

- UI planning has begun; visual UI implementation has not. Continue discussion
  and visual option review before writing UI code.
- Reuse the strongest elements from the four donor interfaces, but recompose
  them as one task-oriented AR shell rather than four appended applications.
- The donor colors and fonts are acceptable and already form a coherent
  blue-black, blue-accent, sans-plus-mono family. Preserve that familiarity
  while exploring more polished selectable theme styles.
- Repositories such as `43PR/dotfiles`, end-4, Caelestia, Grafana, Netdata,
  Langfuse, n8n, Open WebUI, and OpenHands are idea and interaction donors only.
  Do not install, track, or add their product/package stacks for theming.
- AR should own one versioned semantic token/theme schema. Themes are bounded
  data and static assets, never arbitrary CSS/script/commands. They add no
  service, daemon, Python, venv, public port, or runtime package manager.
- Theme dimensions should separate palette, density, shape, elevation,
  transparency, motion, visualization palette, and saved workspace layout.
- Candidate visual presets are Rocko Midnight, Rocko Mono, Material Dynamic,
  Obsidian Glass, Studio Neon, Daylight Paper, High Contrast, and a temporary
  donor Classic compatibility preset. These remain options pending discussion.
- Visualizations must match the question and preserve exact table/text views.
  Unknown, stale, partial, estimated, and missing data must never look like a
  healthy zero. Large live views must downsample, virtualize, coalesce, and stop
  detailed hidden subscriptions.
- Full research, donor findings, dashboard visualization mapping, no-bloat
  policy, and proposed design sequence are in
  `docs/reports/ui/2026-08-29-AR-UI-THEME-VISUALIZATION-RESEARCH-AND-DIRECTION.md`.

## Unified UI shell foundation directive, 2026-08-29

- The user has now explicitly authorized UI foundation implementation. The
  earlier planning-only/no-UI boundary is superseded for this clean shell
  operation.
- Start with an AR-owned shell, not one donor interface and not four appended
  applications. Keep startup calm and non-overwhelming while allowing direct
  access to many specialist dashboards through scalable navigation.
- Primary navigation is grouped as Start, Create, and System. Stable workspaces
  are Home, Chat, Canvas, Work, Create, Media, Projects, Models, Operations,
  API, and Settings. Contextual secondary tabs reveal only the selected area's
  depth.
- Preserve explicit future homes for all six TQ shadow-dashboard concepts.
  They belong under Operations/Observe, Evaluate, Training, Respond, Govern,
  and Investigate and must remain labeled unmounted until backed by real AR
  collectors and authorities.
- Implement the shared shell, mount identities, theme tokens, accessibility,
  responsive behavior, package boundary, and safe placeholder states before
  transferring donor UI components.
- Applied result is ADR 0048 and
  `docs/reports/ui/2026-08-29-AR-UNIFIED-UI-SHELL-FOUNDATION-REPORT.md`. Home, Operations
  Overview, appearance preferences, and guarded shutdown are live foundation
  surfaces; all donor/specialist mounts remain truthful reserved slots.
- The shell adds no frontend framework, package manager, daemon, public port,
  Python, venv, GPU/model work, or external theme dependency. At the ADR 0048
  checkpoint it shipped as three small static assets on the existing loopback
  projection and one AR ingress; ADR 0050 later added the packaged application
  client without changing that runtime topology.
- Do not claim visual finality. Automated browser attachment failed in the host
  tooling before page interaction, so desktop/mobile visual review remains a
  specific later gate. Source contracts and package inclusion are verified.
- The visible portable still predates the shell. Rebuild it at a stable UI
  checkpoint rather than emitting a new 1.24 GB generation for every early
  visual iteration.

## Four-donor UI convergence and performance directive, 2026-08-29

- Audit the current TQ, Omni, TTS, and authoritative Linux VME interfaces
  independently before transferring their controls. The separate Windows VME
  remains excluded.
- Recompose all donor behavior around user intent rather than donor identity.
  Preserve the mature controls and engine-specific parameter depth, but expose
  ordinary choices first and expert controls through progressive disclosure.
- Provide one conditional first-use Welcome workspace. It appears for a user
  who has not dismissed it, can hide itself, and can be restored from
  Settings > General. Its detailed, live readiness guide will grow as the
  underlying workspaces are connected.
- Use one unified Settings workspace. Preserve the scope of each value (app,
  user, project, orchestrator, engine/profile, or session); never silently turn
  differently scoped donor settings into one global value.
- Every durable master or sub-orchestrator needs its own independently
  switchable chat, Canvas, process/work, team, memory/history, artifact,
  evidence, and control context. A profile is configuration, not a workspace
  identity. Transient workers and reviewers remain children of their owning
  orchestrator unless deliberately promoted.
- The general AR Models workspace owns model discovery/download, optional
  installation/update, configuration, loading/placement, loaded instances,
  routes, engines, and direct model testing. Provider secrets belong in
  Settings. Models, engines, or loaded instances do not become global app tabs.
- Converge Omni and TTS under outcome-oriented Create workspaces. Omni chat
  surfaces must not become hidden independent agents: direct inference testing
  belongs in a clearly labeled Model Playground, while creator assistance is
  an explicit AR creator sub-orchestrator with bounded contextual handoff.
- Recompose the six fixture-backed TQ shadow dashboards under one Operations
  Center. They remain visibly simulated/unmounted until backed by real AR
  collectors and command authorities.
- The Linux VME editor must support embedded and detached views of the same
  canonical, versioned project/job document. Closing a detached view never
  cancels work, and opening one must not duplicate jobs, media, or mutable
  state.
- Before a donor UI slice mounts, maintain an exact migration ledger from each
  source selector/control and request/response field to its AR view contract,
  scope, application-service capability, progress/error/cancel states, and
  test evidence. Missing, renamed, unsupported, or silently dropped parameters
  fail the transfer gate.
- Robustness and speed are acceptance requirements: no duplicate live data
  planes, polling storms, orphan listeners, anonymous infinite spinners,
  unbounded workspace caches, unbounded event queues, leaked object URLs/media
  buffers, hidden-view rendering, or copied detached-window state. Virtualize
  large lists, page history/logs/media, coalesce high-rate events, suspend
  detailed hidden subscriptions, clean up listeners/timers/streams/object URLs,
  and use bounded keyed caches with explicit eviction.
- Speed is King; Quality is God. Prefer explicit typed adapters, versioned
  documents, simple ownership, and measurable budgets over fragile UI magic or
  clever implicit synchronization.
- Applied result: all four source UIs now have independent audit files under
  `docs/migrations`; their dispositions and honest not-mount-ready state are
  validated by `config/migration/ui-control-transfer-ledger.json`. The settled
  ownership/navigation plan and ordered transfer path are in
  `docs/reports/ui/2026-08-29-AR-FOUR-DISTRO-UI-INTEGRATION-BLUEPRINT.md` and ADR 0049.
- The source shell now implements conditional Welcome and its Settings restore,
  contextual per-orchestrator Chat/Canvas/Process destinations, the expanded
  Work and Models map, and the six-area Settings map. Specialist donor controls
  remain visibly unmounted.
- The small live shell refresh is single-flight and timeout-bounded, owns one
  polling timer, stops/aborts background reads while hidden, resumes safely,
  and caps transient toast nodes/timers. Donor pollers, caches, streams, media
  buffers, and controllers have not been mounted.

## First-party UI session and pre-donor authority directive, 2026-08-29

- The browser shell now invokes the same typed application-service registry as
  direct and authorized remote callers. `/api/ui/v1/...` is a local transport
  prefix over canonical `/api/v1/...` capabilities, not another business API,
  server, or public port.
- Retire the old page-injected shutdown token and `/api/shutdown` AR route.
  Never place a reusable remote bearer credential, session cookie, shutdown
  secret, or CSRF value in HTML metadata, DOM state, browser storage, logs, or
  query strings.
- The first-party browser boundary uses a host-only `HttpOnly`,
  `SameSite=Strict` session cookie plus a separate module-memory CSRF token.
  Enforce loopback/exact Host/same-origin Fetch Metadata, exact unsafe Origin,
  duplicate-header rejection, request identity, deadlines, replay protection,
  rate/byte/concurrency bounds, and rejection/revocation audit records.
- Current first-party scope is intentionally limited to capability discovery,
  bounded product-state read, system read, and whole-product shutdown. Add
  artifact/media or later workspace scopes deliberately when that live slice
  is mounted; never grant the complete registry merely because the page is
  local.
- Session expiry, Stop, listener close, timeout, and disconnect must cancel
  admitted UI work and streams. Server close revokes all UI sessions and closes
  active sockets. Shutdown cleanup still has zero-survivor authority even if
  the browser disconnects while receiving its response.
- The browser application client owns bounded JSON encoding/decoding, exact
  response length, strict UTF-8/envelopes, at most eight active requests,
  per-call abort/deadline handling, and GET-only reauthentication. It must not
  automatically replay a mutation after authorization failure.
- The native media response path is wired through the same artifact authority,
  including range and integrity behavior, but the production UI does not yet
  receive `artifacts:read`; activate and qualify that scope with the Media
  workspace rather than prematurely.
- Markerless native media gets an explicit 15-minute deadline, clamped by the
  session's earlier absolute expiry. Artifact verification and range reads
  observe cooperative cancellation. Full SHA-256 verification still occurs on
  every delivery request, including every Range request, so a safe bounded
  cross-request integrity design is a required Media activation/performance
  gate; do not hide that cost with an unbounded or stale cache.
- Remaining loopback legacy routes are transitional only. They now require an
  exact loopback peer and Host, same-origin/none Fetch-Site, exact Origin when
  present, duplicate-security-header rejection, and no Transfer-Encoding.
  Unsafe compatibility requests additionally require the nonsecret
  `X-Agent-Rocko-Legacy-Request: 1` anti-CSRF marker, and selected JSON
  mutations require `application/json`. TTS proxy prefixes match path-segment
  boundaries. Migrate these callers to typed v1 services and retire the
  compatibility routes; the marker is not a new authentication scheme.
- Product artifact imports now prevalidate before CAS installation and roll
  failed transactions back without leaving unindexed blobs. Interrupted
  tombstoned deletion remains retryable across restart, and reimport clears a
  stale deletion tombstone. Preserve these transactional and cancellation
  guarantees when Media is mounted.
- The 2026-08-29 audit found that the old `/api/state` repository projection
  and ten-second `/api/product` polling are not the final unified product/job
  plane. Before mounting donor controllers, enumerate all current state/job
  providers, compose one generation-aware `ProductStateProjectionAuthority`
  with a bounded cursor/event stream, and replace shell polling with one
  disposable selector-based browser client and one bounded fallback poller.
- Durable Settings follows the shared state plane. Use one bounded revisioned
  SQLite authority with explicit scope, provenance, optimistic conflicts,
  idempotency, search, and migration of the current local appearance/Welcome
  preferences.
- Durable Canvas follows Settings. Use a separate bounded revisioned SQLite
  authority keyed by capsule plus optional session/operation/project identity.
  Store references and presentation state, never artifact bytes, transcripts,
  or project documents; coalesce interaction and do not persist pointer motion.
- Only after product state/jobs, Settings, Canvas, and the keyed workspace
  lifecycle pass their foundation gates should specialist donor UI controls be
  mounted. No donor UI was transferred in the first-party session operation.
- ADR 0050 and
  `docs/reports/ui/2026-08-29-AR-FIRST-PARTY-UI-SESSION-AND-CLIENT-REPORT.md` are the applied
  source and verification record. The current promoted portable remains
  intentionally unchanged until a stable UI checkpoint.

## Superseding product-state and backend-convergence directive, 2026-08-29

- The product-state/source inventory and backend composition are now source-
  implemented. Do not restart the obsolete work of inventing a generic mutable
  jobs owner or one fictional total cursor.
- `product.state` is one read-only capability on the existing application-
  service registry and port 10190. It provides bounded direct, authenticated
  HTTP, first-party, and finite SSE replacement-snapshot delivery under the
  single `product-state:read` scope.
- Current first-party scopes are exactly `capabilities:read`,
  `product-state:read`, `system:read`, and `system:shutdown`. Media remains
  ungranted; there is still no browser `ProductStateClient` or donor UI mount.
- The snapshot explicitly composes normalized operations, immutable artifact
  summaries, orchestrator capsules/goals/schedules/teams, optional components,
  private workers, global resources, privacy-reduced VME project inventory,
  bounded self-build status, content-free telemetry counts, and privacy-
  reduced model routes. Domain authorities retain every transition and
  lifecycle decision.
- Every provider reports its own generation, revision, sequence, or change
  token in a vector watermark. Operation-directory pages pair their rows with
  a process-opaque directory generation and monotonic revision read with one
  page from a capped in-memory SQLite B-tree. Restart deliberately creates a
  new generation; do not claim a restart-stable full-membership hash. Artifact
  pages use an atomic durable inventory revision. Collection across independent
  providers is explicitly non-atomic. SSE emits one finite replacement
  snapshot; no aggregate durable delta log or total cursor is claimed.
- Supplemental reads use bounded keyset paging. Supplying a provider alone on
  the aggregate route reads its first page; `supplemental_after` requires that
  provider. Preferred continuation uses the narrow authenticated
  `product.state.supplemental` capability at
  `GET /api/v1/product/state/supplemental`, which reads exactly that provider
  and does not recollect operation or artifact sections. Provider failures are
  isolated into safe health codes. The broad debug sink records provider ID,
  exception type, message SHA-256, and message byte length best-effort; it does
  not return or log raw exception text through this projection boundary.
- Product-state artifact summaries omit relative paths, arbitrary provenance,
  arbitrary metadata, and bytes. VME names are not returned. Model routes omit
  endpoints and credentials and expose only role, provider/model identity,
  privacy policy, and a remote-endpoint boolean. Telemetry is explicitly not
  lifecycle truth.
- Product-state operation inventory is a least-privilege summary, not the full
  `ProductOperationSnapshot`. It returns safe identities/coordinates,
  mode/state/phase, timestamps, counts, and a stable failure code only. Caller
  idempotency text, resource requests, provenance, final receipts, and failure
  messages/details stay behind the separately authorized `operations.read`
  capability.
- Global-resource counts and only the requested native lease page are read with
  their broker revision in one SQLite snapshot. An opaque app-lifetime provider
  generation scopes that revision across provider reconstruction. Private
  workers return a
  durable collection revision with one native bounded keyset page and decode
  only the selected snapshots after releasing the read transaction.
  Orchestrator summaries materialize only the requested page. Intentionally
  unconfigured resource/model providers are healthy known-empty state.
  Resource summaries omit the private budget and budget hash, owner instance,
  fencing token, and arbitrary request detail. Model-route tokens never hash
  hidden endpoint text. Native global-resource pages use broker revision as
  their page-invariant collection coordinate and omit a redundant change token;
  the compatibility full-snapshot fallback may retain a safe-summary hash.
- Global-resource storage schema v3 maintains the cap-guarded singleton
  `global_provider_quota_meta.reservation_count`. V0/v1/v2 backfill is
  transactional, admissions update it atomically, hot snapshot/page reads
  point-read it instead of scanning up to 100,000 quota rows, and integrity
  audit cross-checks it with all audit rows inside one read transaction.
  Preserve that counter/index/snapshot invariant and do not reintroduce a hot
  count scan.
- VME uses a durable metadata inventory with install-local private HMAC
  namespace material. Product-state IDs/tokens reveal no names, paths,
  recovery sources, raw content, or raw-content equality. Normal polling
  rereads only bounded changed/recovery candidates; inventory tokens cover
  off-page membership and truncation. Product-state collection checks
  cancellation/deadline before work, between operation items, and between
  providers.
- The artifact store is schema v3 and has an atomic durable manifest-inventory
  revision, a normalized composite-key `WITHOUT ROWID` lineage table with a
  reverse child index, and an artifact-first covering reference index. Related
  reads and deletion guards therefore avoid full manifest/reference scans. The
  inventory revision advances exactly once for visible manifest insert/delete,
  not for exact reimport, references, or tombstone cleanup; transactional v1/v2
  migration and future-schema rejection are covered.
- All six creative operation authorities (TTS, Omni, VME audio, shared media
  audio, Comfy, and finished media) now use one printable-Unicode,
  control/surrogate-free, 256-UTF-8-byte idempotency contract at ingress,
  reserve, replay, projection, and durable-schema boundaries. Collision
  tombstones and exact restart replay remain deterministic.
- Operation directories use bounded batch registration and an atomic keyset
  identity page from a capped in-memory SQLite B-tree. Their public coordinate
  is the process-opaque generation plus monotonic revision; source-map/index
  agreement is preserved across rollback and the post-commit exception edge.
  Durable operation/agent graphs use explicit lock-protected incremental
  verification caches. Comfy submission fencing is process-wide per operation,
  restart-nonterminal creative work remains indeterminate until exact
  reconciliation, and fatal process exceptions are never converted into
  ordinary failed jobs.
- Operation registration explicitly reconciles the rare case where SQLite
  COMMIT succeeds but interruption occurs while returning from COMMIT. It
  verifies committed index membership before retaining the source map and
  advancing revision once; pre-COMMIT failure rolls index, map, and revision
  back together. Preserve the pre/post-COMMIT fault-injection coverage.
- Remote ingress/session hardening retains request authority through response
  completion, propagates cancellation across authority instances sharing the
  same database, rejects ambiguous/oversized security headers, rolls failed
  revocation back, records exact native status, and cancels active work on
  server close. Preserve these properties when adding later clients.
- Remaining honest backend/UI boundaries are the disposable browser
  `ProductStateClient`, durable scoped Settings, durable per-capsule Canvas,
  keyed workspace lifecycle, and the Media integrity-cache decision. The
  self-build status deliberately says candidate inventory is unavailable
  rather than scanning an unbounded or unsafe workspace.
- No GPU/model execution, donor/browser UI implementation, new Python, venv,
  daemon, listener, or portable rebuild occurred in this convergence tranche.
  Tell the user before any donor or browser UI work. The visible promoted
  portable still predates these source changes.
- The exact post-hardening integrated operation-directory, native-page,
  VME-inventory, artifact-index, supplemental-route, application-service,
  schema, and production-composition run passed **288 tests in 20.33 seconds**.
  Its first attempt found one stale catalog-size assertion after the new
  capability raised the catalog from 41 to 42; the other 286 tests passed, and
  the corrected assertion now names `product.state.supplemental` explicitly.
  The final count includes the concurrent integrity-audit snapshot regression.

## GPU and model qualification authorization, 2026-08-29

- The user has released both system GPUs for Agent Rocko work and explicitly
  authorizes GPU qualification, required library installation, and purpose-
  bound model downloads, including GGUF and safetensors, when the build reaches
  those gates. This supersedes the earlier temporary GPU-busy deferral.
- Initial read-only inventory at 23:15 local time found NVIDIA driver 596.36
  with CUDA driver capability 13.2: GPU 0 is an RTX 3060 with 12,288 MiB VRAM
  and about 2,115 MiB used by display/desktop applications; GPU 1 is an RTX
  3090 with 24,576 MiB VRAM and about 6 MiB used. Prefer the 3090 for primary
  qualification and treat the display-attached 3060 as secondary capacity.
- Large models, build caches, and test artifacts must use the AR workspace,
  shared content-addressed storage, or another explicitly managed E:/D: path;
  C: had only about 15.6 GB free while E: and D: each had more than 500 GB.
- Authorization to install and download does not revoke the lean product rules:
  preserve one direct AR Python, deduplicate compatible dependencies, keep
  engines/models optional, use H2 resource admission and exact cleanup, record
  licenses/hashes/provenance, and do not create an ad-hoc venv or duplicate
  donor runtime. Expensive validation should be staged and evidence-producing.
- Continue the remaining pre-UI backend order: durable scoped Settings, then
  durable per-capsule Canvas and keyed workspace lifecycle. GPU/model tests may
  run when their corresponding backend/engine gate is reached. Tell the user
  before any visual or donor UI implementation begins.

## Later browser and UI qualification path, 2026-08-29

- When visual UI qualification begins, CLI-side Playwright automation is the
  approved path for launching the served AR application, exercising real
  controls and element state, capturing screenshots, and running end-to-end
  browser checks. Inspect and reuse the existing AR Playwright support first;
  install a compatible Playwright package/browser only if that support is
  absent or incomplete.
- This is advance authorization and context, not a request to begin UI work
  now. Continue the backend foundations and tell the user before starting any
  browser-driven or donor-UI implementation/qualification tranche.
- Read-only discovery found Node.js 24.11.1 and a callable CLI-side Playwright
  1.58.2 through `npx`. TQ also has prior Python Playwright 1.60.0 evidence,
  but AR does not yet have a dedicated browser test harness. Treat these as
  available qualification paths, not as permission to copy TQ browser state or
  add a second public listener.

## Settings and Canvas backend completion, 2026-08-30

- Durable scoped Settings and durable per-capsule Canvas are now implemented,
  production-composed, remotely available through the existing typed
  application-service/API plane, and bounded at their storage and response
  boundaries. Read ADR 0052, ADR 0053, and
  `docs/reports/ui/2026-08-30-AR-SETTINGS-AND-CANVAS-FOUNDATION-COMPLETION-REPORT.md` before
  changing them.
- Settings owns only the currently proven Welcome/appearance preferences. It
  uses explicit app/user scope authority, revision compare-and-swap, exact
  idempotency, dry-run, provenance, definition drift, a four-key local-device
  migration, raw-secret rejection, scope-private event retention, and hard
  capacity limits.
- Canvas is keyed by capsule/session with optional operation/project identity.
  It stores bounded presentation/reference state only, uses revision plus
  opaque-token conflicts, exact command replay, authorized row-by-row directory
  reads, generation-aware event resync, explicit changed-ID truncation, bounded
  tombstones, and a recoverable artifact-reference outbox. It never duplicates
  artifact bytes, conversations, logs, projects, or model/worker state.
- The final root integration selection passed 214 tests; Settings focused is 14
  passed, Canvas focused is 16 passed, Canvas/API/artifact regression is 92
  passed, and independent review found no concrete backend blocker. Ruff,
  format verification, and bytecode compilation pass.
- First-party UI scopes remain deliberately unchanged. Do not expose Settings
  or Canvas to the browser piecemeal. The next separately announced UI tranche
  must add the disposable `ProductStateClient`, bounded Settings/Canvas clients,
  least-privilege scopes, explicit legacy-preference migration, and keyed
  capsule/session/operation/project workspace lifecycle with coalesced writes,
  resync, hidden-view suspension, and deterministic disposal.
- Tell the user immediately before beginning that browser/UI tranche. Use the
  AR-owned Playwright path against the real served application for interaction,
  element-value, screenshot, repeated-switching, and resource-lifetime tests.
  This completion involved no GPU/model work, new Python, venv, port, donor UI,
  or portable rebuild.

## Browser-state and keyed-workspace completion, 2026-08-30

- This section supersedes only the preceding claims that first-party scopes,
  browser clients, preference migration, keyed workspace cutover, and real
  Playwright qualification were still pending. Preserve all Settings/Canvas
  backend authority, durability, reference-only, and bounding rules.
- Read ADR 0054 and
  `docs/reports/harness/2026-08-30-AR-BROWSER-STATE-AND-KEYED-WORKSPACE-COMPLETION-REPORT.md` before
  changing this browser foundation. The exact real-browser evidence is in both
  JSON files and both PNG files under `docs/qualification/` whose names begin
  `2026-08-30-browser-state-and-keyed-workspaces`. The persisted replay scripts
  and exact isolated procedure are under `tests/browser/`; use that procedure
  rather than reconstructing an ad hoc browser run.
- Keep one shared AR-owned first-party application client set and one recursive,
  non-overlapping Product State scheduler. Finite SSE is a bounded replacement
  delivery, not persistent push; JSON fallback, retry/backoff, suspend/resume,
  stale epochs, and deterministic disposal stay bounded. No route, dashboard,
  or donor slice may add its own product poller.
- Durable Settings is truth for Welcome visibility, theme, density, and motion.
  The four legacy local-storage values are provisional recovery input only,
  migrate only at user revision zero, lose to existing durable state, and are
  removed only after verified migration/precedence. Keep serialized writes,
  stable retry identity, conflict reread, and mutation-epoch protection.
- The canonical workspace key is exact capsule ID, the authoritative session
  returned by `orchestrators.read?action=capsule`, nullable operation ID, and
  nullable project ID. Never derive the session or substitute the
  `first-party-ui:*` authentication session. Canvas directory, explicit
  Canvas, and snapshot results must match all four fields.
- Preserve the exact limits of 256 lightweight workspace handles and four hot
  controllers. Lazy default creation remains deterministic, SHA-256 keyed, and
  deleted-tombstone-aware. Stale completions fail by epoch. Failed switching
  preserves the prior active workspace. Eviction/suspension/disposal is local
  cleanup only and may not archive/delete Canvas, cancel durable work, unload
  an engine, or invent product state.
- External Canvas capsule/session/operation/project identifiers retain the
  shared 256-character product bound. Canvas-local Canvas/node/edge/group/
  command identifiers remain within their smaller 96-character identity
  class. Runtime, schemas, generated OpenAPI, and clients must continue to
  distinguish them. The API manifest hashes the 88,410-byte canonical OpenAPI
  JSON payload (`80c151efc5b9a7c0a64b42c6c7c3db5ab7b2e1cd91e4a57de611e7d3369cf740`),
  while the stored file deliberately adds a terminal LF and therefore has the
  whole-file digest
  `30ad87ed6ede0c5d6031084186a6499c17c6f236b23a9106df7c0e500ac9fc80`.
- The exact first-party service scopes are `capabilities:read`,
  `product-state:read`, `settings:read`, `settings:manage`,
  `orchestrators:read`, `canvases:read`, `canvases:manage`, `system:read`, and
  `system:shutdown`. Service scope never substitutes for object visibility.
- A `first-party-ui:*` principal maps to visibility grantee kind `user` and ID
  `user`. An authorized child Canvas needs an explicit grant whose subject and
  scope are that child capsule and whose permissions are exactly
  `read_content` plus `publish_content`; `control_lifecycle` is not needed for
  the connected Canvas foundation. The browser correctly lacks
  `orchestrators:manage` and may not self-grant. Never blanket-auto-grant or
  inherit Rocko's grant into private/delegated children. Any creator-declared
  initial grant is future contract work and must be explicit and atomic.
- All browser-client Node tests pass 49/49; served UI passes 42/42; served-UI
  plus portable-contract assertions pass 59/59; and the final focused
  current-tree Python selection passes 89/89 with no skips. Real production-
  browser phase one and phase two both pass on port 10190 with maximum Product
  State concurrency one and empty unexpected console/page/request/HTTP error
  sets. Phase one covers migration, master/child isolation, focus, route churn,
  resume, screenshots, and Stop. Phase two uses a new browser/server process and
  distinct distro-instance identity over the same durable state, and covers
  exact persistence, mobile drawer inert/focus/Tab/Escape behavior, screenshot,
  and a distinct fresh Stop receipt. Retain expected owned finite-stream/stale-
  read cancellations visibly in evidence rather than treating them as
  unexpected failures.
- The evidence binds both script hashes and all 11 served runtime source files
  at phase start/completion, links phase two to the exact phase-one SHA-256,
  stores full Canvas IDs and 43-character tokens, matches both screenshot
  hashes, and records canonical shutdown receipt hashes with exact empty
  survivor/cgroup arrays and closed listeners. Only Canvas generation changes
  across the process restart. The six-cycle Chromium `usedJSHeapSize` result is
  a bounded smoke only, never leak/soak proof.
- Settings uncertain-transport retry and Product State retained-error/recovery
  remain deterministic client/unit and static integration coverage; do not
  mislabel them as dynamically fault-injected browser proof.
- The in-app browser connector failed to initialize because its runtime
  rejected `node:process`; Python Playwright 1.58.0 with bundled Chromium was
  the bounded approved fallback. Do not spin retrying the broken connector or
  ship Playwright as a product dependency.
- The host power outage before this continuation was external. It was not
  investigated, per the user's direction; work resumed from the verified
  source/state checkpoint.
- This completion does not mount TTS, Omni, ComfyUI, VME, or shadow-dashboard
  specialist controls. Canvas pointer/layout/viewport gesture coalescing,
  conflict-draft UX, and the specialist visual editor remain donor/control-
  transfer work. No GPU/model run, new Python, venv, donor framework, port, or
  portable promotion occurred. Tell the user immediately before beginning the
  first specialist donor UI vertical slice.

## Selected-orchestrator Conversation and Work completion, 2026-08-30

- The user authorized continuation of the already announced UI tranche after
  the external power outage. The outage was not investigated. No goal was
  created. The completed scope stayed limited to selected-orchestrator
  Conversation plus the read-only Work baseline; Operations and Models were not
  started.
- Read ADR 0055 and
  `docs/reports/harness/2026-08-30-AR-CONVERSATION-AND-WORK-BASELINE-COMPLETION-REPORT.md`. Chat is
  keyed by exact capsule and canonical orchestrator session, uses the durable
  H1 transcript as truth, and is exposed through both direct application
  services and the authenticated remote API on the one port 10190.
- First-party capability scopes are not object authorization. Transcript reads
  require exact capsule `read_content`; Send/Stop/approval mutations require
  exact `publish_content`. The logical first-party grantee remains `user/user`,
  child access is explicit, and a bare principal string equal to a capsule ID
  has no intrinsic authority.
- Explicit Stop covers active and approval-paused/restart-orphaned turns. It is
  registered before mailbox setup, survives current-revision graph/mailbox
  races, reconciles canonical truth, and cleans mediated H2 leases. Closing or
  switching a route/orchestrator only unsubscribes the view and does not cancel
  the turn.
- Preserve the explicit bounds: 49,152 UTF-8 bytes for prompt/canonical output,
  65,536 bytes for one complete H1 event, 65,536 browser SSE events, 8 MiB total
  response, 2 MiB per event, 200 retained browser messages, 256 lightweight and
  four hot Conversation handles, 256 Chat correlation events, 10,000 transcript
  scan events, and 10,000 general correlation events. Multi-statement harness
  reads use one SQLite snapshot and over-bound correlation fails closed.
- `Work > Active` and `Work > Orchestrators` are truthful read-only mounts over
  the shared Product State client. Counts are page-only; omissions,
  continuation, partial health, and missing parents remain visible. These views
  add no poller, command store, operation authority, or lifecycle control.
- The TQ `chat-agent-workspace` transfer ledger has seven exact and seven
  qualified mappings against 74 primary controls. The overall donor surface
  remains `mount_ready: false`; approval execution, routes, profiles,
  attachments, tools, peers, memory, artifacts, sessions, managed operation
  writes, and duplicate remaining donor control pairs stay open.
- Verification is **180 passed, one expected Windows symlink skip** for the
  combined backend/integration gate and **67/67** for all UI Node tests. The
  real served Playwright gate also passes: 150 provider events, 130 visibly
  observed before terminal reconciliation, canonical completed plus cancelled
  turns, both Work mounts, restart without provider replay, zero unexpected
  browser/HTTP errors, two clean Stop receipts, empty survivor/cgroup arrays,
  closed port 10190, and no remaining qualification Python process.
- The evidence records are the JSON and two PNG files under
  `docs/qualification/` whose names begin
  `2026-08-30-conversation-and-read-only-work`. Four failed qualification
  attempts were harness-only selector/lifecycle/mobile-drawer assertions and
  produced no official pass artifacts; the fifth bounded replay passed. Keep
  expected owned finite-stream/stale-read aborts visible rather than hiding
  them as generic success.
- No GPU/model download, engine run, second Python, venv, npm product runtime,
  new public listener, donor controller, or portable rebuild occurred. The next
  visual UI slice is **Operations core**, followed by Models. Tell the user
  immediately before starting Operations UI work.

## Read-only Operations core qualified checkpoint, 2026-08-30

- The previously announced Operations UI tranche is implemented and served-
  browser-qualified. Read ADR 0056 and
  `docs/reports/harness/2026-08-30-AR-READ-ONLY-OPERATIONS-CORE-COMPLETION-REPORT.md` before changing
  its read contracts, route lifecycle, mobile tab rail, or capability boundary.
- Keep one AR-owned operational information architecture. `Work > Active` is
  the shared read-only Job Center, `Work > Inbox` is the exact selected-capsule
  mailbox, `Operations > Observe` is bounded worker/component/model-route/
  resource truth, and `Operations > Investigate` is the sanitized structured-
  log index. No donor controller or iframe owns these routes.
- Job Center may read at most 100 operation events and only accepts browser
  detail for at most 100 jobs. Counts from Product State remain page-only. More
  jobs require future bounded server paging; never issue an unbounded fallback
  or silently truncate them. No Cancel, Retry, Delete, Approve, or model
  lifecycle action exists in this read tranche.
- Inbox requires exact capsule `read_content`, requests 50 messages from the
  contract's 100-message maximum, uses an exclusive `before_sequence` cursor,
  and is not a global approval directory. Do not infer approval permission from
  mailbox visibility or first-party service scope.
- Observe reads 25 items from each of four existing supplemental providers and
  one narrow host snapshot, with at most five parallel requests. Preserve each
  source's availability, freshness, completeness, omissions, continuation,
  generation, and revision. Missing VRAM observation is unavailable truth, not
  evidence of zero GPUs.
- Investigate reads no more than 50 sanitized, content-free log records and an
  optional exact event type. It does not expose prompts, transcripts, media,
  secrets, or arbitrary exception content. Clear view is local presentation
  only and must never delete the durable log. The tail reader may fill from the
  active file plus newest retained archives but remains under existing record,
  file, query, and archive caps.
- Preserve the single shared recursive Product State scheduler. The new mount
  lifecycle's dispose/suspend/resume/Product-State hooks exist to prevent route
  remounts, duplicate pollers, stale completions, and hidden finite reads.
  Investigate stays manual after its initial read; no Operations route may add
  a private scheduler or frontend truth store.
- The only missing first-party scopes added for Operations are
  `observability:read`, `operations:read`, and `resources:read`. Do not add
  `logs:read`, `operations:control`, `resources:control`, donor process control,
  or broad history authority. Existing exact object grants remain mandatory.
- The donor UI/control-transfer ledger remains authoritative. Whole donor
  surfaces are not mount-ready, untransferred controls are not retired, and no
  donor Approve, Reject, Cancel, Recover, Delete, Clear Pending, Cancel All,
  Unload, Spawn, or Kill button becomes AR authority by visual resemblance.
  The separate Windows VME remains excluded.
- Source evidence is 30 focused backend passes with one environment-dependent
  skip, 81/81 UI Node passes, 27 focused served/session passes, and 8/8 focused
  UI transfer-ledger passes. A final combined backend/contract/ledger/served
  regression passes 66 tests with the same single environment-dependent skip.
  Do not sum overlapping gates into a fabricated grand total.
- The served evidence is
  `docs/qualification/2026-08-30-operations-core-live.json`, with matching
  desktop/mobile PNGs. Direct Python 3.13.11, Playwright 1.58.0, and Chromium
  145.0.7632.6 covered all five mounted desktop routes and three responsive
  specialist routes. There were zero unexpected console/page/request/HTTP
  failures, no horizontal document overflow, no donor command controls, and
  selected trailing mobile tabs remained visible. Expected owned finite-read
  cancellations stay recorded. Whole-product Stop returned a clean receipt
  with empty survivor/cgroup arrays; port 10190 closed and no matching Python
  process remained. ADR 0056 carries exact script, JSON, PNG, and receipt
  hashes.
- The supported in-app browser connection was attempted first but its bootstrap
  rejected its own `node:process` import in this CLI runtime. The established
  repository Playwright path was used as a qualification-only fallback for
  that UI tranche. It found and drove repairs for the current Chromium
  HTML-pattern hyphen rule and mobile selected-tab visibility. This describes
  the existing test runner only; it does not remove the separate product
  requirement for an optional, Rocko-callable, mediated Playwright/browser
  capability.
- This tranche uses one direct AR Python, no default venv, no new product
  dependency, and the existing single public port 10190. It performed no model
  or GPU workload, model download, engine execution, ComfyUI/TTS/Omni/VME job,
  donor-daemon start, or portable rebuild.
- Proceed next to the **Models** UI tranche. Model/engine discovery, downloads,
  builds, updates, loading, and
  routing must be optional, user-visible, resource-admitted, dependency-shared
  where compatible, and must not create a second Python, routine venv, competing
  scheduler, or extra public port. Creator controls follow later exact transfer
  slices.

## Sweeping foundation truth correction, 2026-08-30

- The user identified that Playwright was intended as a product tool and that
  TQ tools, skills, and profiles did not appear fully transferred. The
  code-first audit confirmed both concerns. Read
  `docs/reports/harness/2026-08-30-AR-TOOLS-SKILLS-PROFILES-PORT-AUDIT.md`,
  `docs/reports/audits/2026-08-30-AR-SWEEPING-FOUNDATION-FUNCTION-TRUTH-AUDIT.md`, and ADR 0057.
- Supersede blanket claims that the AR foundation, complete TQ breadth, all
  non-UI functions, or current portable Linux product are complete. AR has a
  strong tested kernel and substantial real services, but the whole foundation
  remains partial.
- Playwright/Camoufox browser automation is an intended optional first-class AR
  product tool. The existing `tests/browser` runner remains qualification
  tooling and does not satisfy the product binding. The product browser must
  use the one mediated/H2/artifact/logging/cancellation/process plane, one
  direct Python where compatible, and no additional public port.
- Current AR routing retains 11 roles and 12 inline skills but exposes only six
  production phase routes. Browser observation is real and limited to exact
  owner-scoped `status` and `session.list`; recursive self-build, web,
  computer, creator, and publication execution routes are absent and their
  effect-only skills are disabled until durable recursive approval resume
  exists. Retained dormant vocabulary and skill-package import machinery are
  not production execution or transferred built-in catalog parity. TQ retains
  59 profiles, 18 maintained skills, and 33 curated executable skills.
- The 44 application contracts currently include three never-bound services:
  `logs.read`, `operations.control`, and `resources.control`. A default source
  live run reported 26 available/request-ready, 6 degraded/request-accepting,
  8 unavailable, and 4 degraded/non-request-accepting services. Treat
  declaration, binding, readiness, installation, and portable qualification as
  separate states.
- The ordinary current-tree gate passes 2,166 tests, 10 skips, and 399 subtests;
  Ruff passes. This proves consistency of implemented mechanisms, not donor or
  runtime parity. Some passing tests explicitly preserve unavailable bindings,
  catalog-only behavior, dirty shutdown replay, and non-mount-ready surfaces.
- The retained Linux rootfs is a real direct-CPython-3.14.7/no-venv artifact,
  but it differs from current source by 87 files and predates the current
  44-capability/UI/settings/Canvas source. Do not describe it as the current
  build. Already-registered WSL replacement also needs source/rootfs/build-ID
  binding before release.
- Only Codex has a real qualified product component installer. vLLM has a
  dependency proof but no product installer/private-worker lifecycle; Grok,
  llama.cpp variants, TTS/Omni/Comfy packs, model hub, and most creative
  components remain catalog-only or partial. Shared media and accelerated
  locks are build-time foundations; the full immutable selected-component
  image transaction is absent.
- TTS is the strongest creative transfer but is disabled by default and lacks
  product install drivers/H2 composition. Omni production generation is
  MiniMax-only; Comfy is not shipped with its bridge/custom nodes; VME's full
  project compiler is not connected to `vme.render`. Do not infer full creative
  parity from adapter or catalog counts.
- Critical repairs before renewed completion claims include canonical
  self-build reviewer identity, retryable incomplete shutdown, truthful health
  and implementation status, H2 provider activation, installed-rootfs identity,
  and current Linux rebuild/qualification.
- Pause the previously named Models UI next step. Return to non-UI foundation
  closure first. Tell the user before any future UI work, as already required.

## Donor feature-preservation correction, 2026-08-30

- The user explicitly requires a sweeping production audit because TQ tools,
  skills, and profiles were not fully ported despite earlier foundation claims.
  The same preservation requirement applies to sophisticated, proven,
  non-voodoo code in all four donor distros. Silently dropping that behavior
  would make Agent Rocko lose required product features.
- Treat donor behavior in three distinct states: **source-preserved**,
  **AR-adapted and qualified**, and **production-enabled**. Never report one
  state as another. Preserve exact bounded donor source and provenance while
  an AR-owned adaptation is incomplete; do not import or execute dirty donor
  code merely because it has been retained.
- The retained TQ harness evidence now covers 59 profiles, 18 maintained
  skills, 33 curated skills, and 239 unique statically registered tools in 42
  source files. These exact inventories are loss-prevention evidence and an
  adaptation backlog, not a claim that all entries are production-routable.
- The 239-file-tool inventory is not TQ's entire registration surface. The 21
  additional tool IDs required by retained profiles/skills are now traced to
  29 real registrations across the agent registry, request-local orchestrator
  registry, and native MCP surface. Their 31 directly coupled source files are
  exact-hash preserved and visible to AR self-awareness, but remain
  non-importable and non-executable pending AR-owned semantic adaptations.
- Continue fixing the non-UI foundation, production bindings, lifecycle,
  authority, resource, logging, packaging, and donor-parity gaps. Do not begin
  another UI tranche without first telling the user. Do not create a product
  goal unless the user explicitly asks for one.

## Creative preservation implementation correction, 2026-08-30

- The statement above that the VME compiler is not connected to `vme.render`
  is superseded. Production now uses a dedicated persisted-project render
  authority through the existing compiler, H2-contained native runner, CAS,
  durable operations, one Python, and one port. Generic `media.finish` remains
  separate. Deferred donor effects and native portable/GPU/perceptual proof
  remain honest later gates.
- MiniMax load/status/confirmed unload and durable owned-operation cancel are
  now unified under `omni.manage`/`omni.generate`. Exact active-job tracking
  prevents a stale cancellation from killing an unrelated current job. Eleven
  other Omni engines remain preserved but not production-supervised.
- The complete 13-file donor Comfy `omni_bridge` package is now exact-hash
  preserved with a portable, atomic, no-shell/no-network staging driver. It is
  intentionally not activated until exact Comfy/shared-Python locks and the
  retired gateway-dependent nodes are adapted together.
- TTS H2 composition remains unresolved by design: the older helper owns a
  competing SharedIngress/job lifecycle and cannot truthfully bind the current
  application operation to an exact donor worker PID by being plugged in
  directly. Preserve it; do not create duplicate lifecycle authority.
- The authoritative code-level status is
  `config/product/creative-donor-transfer.json`; the full rationale and exact
  test evidence are in
  `docs/foundation/creative-donor-preservation-tranche-2026-08-30.md`.

## Creative backend source completeness correction, 2026-08-30

- Do not infer that selected adapted files represent the complete Omni, TTS,
  or VME backend. The exact non-UI preservation manifest is
  `config/product/donor-source/source-manifests.json`, with 56 Omni backend
  files, 73 VME backend files, 17 TTS backend Python files, and the two TTS
  installer programs.
- AR self-awareness must expose this inventory without importing or executing
  it. Each preserved family must later be adapted, unified, kept optional,
  retired, or rejected with explicit evidence. Presence in this archive is
  never production enablement.

## Harness event durability correction, 2026-08-30

- The sweeping audit's 10,000-event poisoned-stream finding is resolved in the
  current source. An omitted replay limit now reads and verifies the complete
  stream through bounded SQLite fetches; an explicit caller limit still fails
  closed instead of returning a misleading prefix.
- Use `read_stream_page` for bounded incremental consumers. Pages verify exact
  sequence and hash-chain continuity against one SQLite snapshot and report the
  captured stream head, next cursor, and remaining-page truth.
- Generic storage must never invent domain snapshots. Retention is therefore
  explicit whole-terminal-stream removal, protected by the stream's execution
  lease and revalidated in the delete transaction. Active or changed streams
  are retained.
- Stale execution-lock cleanup is age-bounded, batch-bounded, guarded against
  inode races, and proves an OS lock is currently acquirable before unlinking.
  It never removes a live conforming executor lease.
- Focused evidence: 22 event-store tests passed with one expected platform
  symlink skip; Ruff passed. This closes the poisoned lifetime/readability and
  lock-file accumulation defect. It does not claim that every domain has a
  snapshot/compaction policy or that every legacy full-replay caller is a
  bounded-memory projection.

## Creative donor exactly-once disposition correction, 2026-08-30

- The exact creative source archive alone is not sufficient evidence that
  sophisticated donor behavior will survive. Read
  `docs/foundation/creative-donor-feature-disposition-ledger-2026-08-30.md`
  and `config/product/donor-source/feature-dispositions.json`.
- All 148 retained Omni, VME, TTS-backend, and TTS-installer files must have exactly one
  disposition. AR now fails closed if a file is unaccounted for, assigned to
  multiple groups, references an unknown archive path, or an unresolved group
  claims production enablement.
- Current truthful file counts are 3 adapted-and-bound, 79 partially adapted,
  57 preserved-unbound, and 9 installer-evidence-only. The unresolved count is
  145 because a broad replacement claim is not allowed to hide donor details.
- `bridge_beats.py` now has one standalone `adapted_partial` disposition. Its
  deterministic numeric `manual_bpm` transform/text/opacity reactor subset is
  production-bound through AR-owned VME code, while audio analysis,
  audio/generated/mix sources, effect/background targets, cache/jobs/process
  behavior, metrics, and global lifecycle remain unresolved. The whole-file
  `production_enabled` flag stays false; a bound subset is not full-file parity.
- The ledger is visible in production self-awareness and through the bounded
  authenticated `implementation.read` action `donor_feature_dispositions`.
  It never imports/executes donor source or creates another Python, venv,
  daemon, port, model load, download, GPU job, or UI surface.

## Required TQ tool semantic-truth exposure, 2026-08-30

- Exact source retention is not tool parity. The 21 required retained TQ tool
  IDs now also have one validated semantic disposition each: 10 adapt, 6
  unify, 3 optional, 1 reject, and 1 retire.
- Six currently have a production-composed semantic equivalent; 15 have an
  explicit production gap. The newly composed
  `conversation_control_overview` is an owner-authorized, content-free
  `orchestrators.read?action=overview` projection over one explicit capsule ID
  and up to 64 explicit operation IDs; it never guesses ambient work or returns
  prompts, outputs, transcript text, objectives, or mailbox payloads. In
  `search_skills` is also production-composed through bounded
  `implementation.read?action=qualified_skills`, but only for active,
  independently reviewed H5-qualified immutable AR skill publications. It
  exposes no instructions or generic executor and does not qualify the 51
  retained donor skills merely because they are preserved. In particular,
  implementation-only publication bindings must not be reported as production
  composition.
- This ledger is now part of Agent Rocko's production self-model and is
  page-readable through authenticated `implementation.read` action
  `donor_required_tool_dispositions`. The read surface is bounded and cannot
  import donor code, register aliases, or change production composition.
- The exact ledger and rationale remain in
  `config/product/harness-library/required-tool-semantic-dispositions.json`
  and `docs/reports/harness/2026-08-30-AR-TQ-REQUIRED-TOOL-SEMANTIC-DISPOSITION-LEDGER.md`.

## Exact TTS donor preservation correction, 2026-08-30

- A direct donor-to-engine comparison found 28 donor server files: nine static
  assets, 17 Python files, and two installer programs. AR's engine copy had
  the nine static assets plus eight byte-identical Python modules and six
  adapted Python modules. Three donor regression tests and both installers
  were intentionally absent from the executable engine tree.
- The two installers were already retained as inert evidence. All 17 original
  donor Python files are now also exact-hash preserved under
  `config/product/donor-source/tts-backend`, including the three previously
  absent tests. This preserves the pre-adaptation behavior without reverting
  AR's reviewed engine changes or executing donor test/installer code.
- The creative archive now contains four payloads, 148 files, and 4,739,588
  bytes. Exactly-once disposition truth is 3 adapted-bound, 79
  adapted-partial, 57 preserved-unbound, and 9 installer-evidence-only; 145
  remain deliberately unresolved at file-group granularity.

## Retained TQ behavior discovery correction, 2026-08-30

- The 59 retained profiles, 18 maintained skills, and 33 curated skills are now
  remotely searchable through the bounded authenticated donor-behavior read
  surface. Filters cover entry kind and declared donor-tool requirement state.
- Search results remain explicitly `preserved_unqualified` and never enable
  production routing. This is loss-prevention and transfer discovery, not a
  substitute for per-entry AR qualification and role/tool composition.

## Direct Omni donor-to-engine comparison, 2026-08-30

- The donor Omni server has 74 files after generated caches are excluded: 56
  non-UI backend files and 18 static UI files. The executable
  `engines/omni/server` tree has nine files. Seven relative paths overlap (two
  byte-identical, five adapted); 49 non-UI donor files and all 18 UI files are
  absent from that executable engine directory. This proves that the small
  engine tree alone is not full-transfer evidence.
- All 56 non-UI files remain exact-hash preserved in the inert donor archive
  and exactly-once disposition ledger. The eleven non-MiniMax engine families
  now also have an AR-owned private-worker foundation with exact identities,
  private token-authenticated protocols, H1/H2, containment, abort/unload, and
  process-first shutdown. Do not describe that no-weight foundation as
  weighted-runtime qualification or full gateway parity.
- Read
  `docs/foundation/omni-donor-to-engine-direct-comparison-2026-08-30.md`
  before changing Omni preservation or making completeness claims. The 18 UI
  files were not copied or modified; the advance UI notice gate remains.

## Creative H2 exact job ownership, 2026-08-30

- Production now uses one `CreativeResourceLeaseAuthority` and one bounded
  monitor over the sole `GlobalResourceBroker`. TTS job attempts use
  `tts_job`, Comfy prompts use `comfy_workflow`, and in-process VME generation
  attempts use `media_job` activity leases.
- TTS records exact reusable-worker PID-incarnation assignment history without
  falsely granting one job ownership of a shared worker process. Comfy's
  process lease and per-workflow lease remain distinct. VME's in-process work
  reserves no process/provider slot. Restart, cancel, terminal status, monitor,
  and whole-product shutdown converge on exact fenced cleanup.
- Preserve one broker, zero invented process ownership, bounded reconciliation,
  no output import in the lifecycle monitor, and shutdown order that stops the
  monitor before workers and releases logical activities before the resource
  finalizer. See
  `docs/reports/creative/2026-08-30-AR-CREATIVE-H2-JOB-OWNERSHIP-COMPLETION-REPORT.md`.

## VME deterministic manual-BPM reactors, 2026-08-30

- The AR-owned render compiler now adapts the numeric `manual_bpm` subset of
  retained `bridge_beats.py`: bounded project/track/clip context, explicit
  inheritance, fixed transform/text/opacity targets, supported presets, and
  compiler-generated FFmpeg expressions. Audio analysis, generated/mix
  sources, effect/background targets, donor caches/jobs/process behavior, and
  global side effects remain unbound.
- This is feature-subset parity, not whole-file parity. Read
  `docs/reports/creative/2026-08-30-AR-VME-MANUAL-BPM-REACTOR-TRANSFER-REPORT.md` before extending or
  reclassifying the source.

## Generic Omni production lifecycle composition, 2026-08-30

- The eleven non-MiniMax Omni families now have one production-composed
  no-weight manager over the existing distro containment, H1 private-worker
  authority, sole H2 broker, direct active AR Python, and bounded private port
  pool `18400..18463`. No donor gateway, second authority, venv, or public port
  was introduced.
- Authenticated `omni.manage` exposes closed `worker_start`, `worker_list`,
  `worker_status`, `worker_load`, `worker_unload`, `worker_abort`, and
  `worker_stop` actions. Start recomputes live placement and optional-component
  state; callers cannot assert a `valid=true` plan. Expensive load and release
  controls require exact worker-bound confirmation, and trusted remote code
  requires exact engine/instance confirmation.
- Source transfer, manager availability, start readiness, loaded state, and
  weighted qualification remain separate facts. These eleven families are
  still `weighted_runtime_qualified=false`; typed generic `omni.generate`
  requests, artifact mediation, optional packs, and representative inference
  remain explicit next gates.
- API examples, OpenAPI, API manifest, donor source truth, and the exactly-once
  donor feature ledger have been reconciled to this lifecycle state. Read
  `docs/foundation/generic-omni-private-workers.md` before changing it.

## Truthful readiness and autonomous schedule composition, 2026-08-30

- Production `system.health` now projects the actual frozen application-service
  registry. Shared-listener liveness and exact capability completeness are
  reported independently, so an optional component may be absent without
  either falsely taking the core listener down or making the full surface look
  complete.
- One bounded schedule clock now calls the CEO fabric's existing durable due
  schedule dispatcher after application-service composition. It owns no graph,
  mailbox, or persistence authority, performs non-overlapping bounded passes,
  and retries pass failures with bounded backoff.
- The schedule clock stops before workers and resource finalizers. If its thread
  survives the bounded join, the shutdown participant raises an incomplete
  shutdown instead of allowing a false clean receipt; the existing retryable
  shutdown path can run exact cleanup again.

## Authorization and installed-distro P0 closure, 2026-08-30

- Read
  `docs/reports/audits/2026-08-30-AR-AUTHORIZATION-AND-INSTALLED-DISTRO-P0-CLOSURE-REPORT.md`
  before changing Product State supplemental authorization or native WSL
  replacement.
- `product-state:read` is not an omnibus administrative scope. Untargeted
  aggregate reads include only supplemental providers whose exact domain scope
  the principal holds; targeted aggregate and narrow reads fail closed without
  that provider scope.
- Portable guardian bootstrap explicitly grants replacement authority only for
  `linbox-Agent_Rocko`. A stale registered distro is backed up in full, its
  three AR persistent state roots are archived separately, and nothing is
  unregistered until both files are fsynced. Candidate failure reimports the
  exact prior distro; unrecoverable failure retains its host backup.
- This is current-source evidence. No live WSL replacement, portable rebuild,
  GPU/model work, second Python, venv, donor daemon, new port, or UI work was
  performed in this tranche.

## Generic Omni production application boundary, 2026-08-30

- Read
  `docs/reports/creative/2026-08-30-AR-GENERIC-OMNI-APPLICATION-BOUNDARY-CLOSURE-REPORT.md` and
  `docs/foundation/generic-omni-private-workers.md` before changing generic
  Omni inference or artifact mediation.
- The existing `omni.generate` production binding now receives the singular
  generic private-worker manager already owned by `omni.manage`. It does not
  add a gateway, listener, Python, venv, artifact authority, or operation
  authority.
- Twenty-nine supported modes across ten transferred engines have closed
  public request schemas. Public media uses immutable AR artifact IDs; raw
  base64, routes, hosts, ports, URLs, paths, and tokens are rejected. Private
  binary output is bounded, validated, imported into common CAS with input
  lineage, and removed from durable/public responses.
- Generic generation is caller-owned, durable, idempotent, replay-safe, and
  exactly cancellable through persisted worker/invocation identity. Ambiguous
  attempts are not repeated. Generic workers retain no recoverable private
  output file, so recovery reports that truth instead of rerunning inference.
- Moshi remains unsupported because no qualified full-duplex worker route
  exists. Audio Lab `generate_ranked` remains unsupported because its retired
  donor gateway owned cross-worker fan-out/CLAP orchestration.
- Do not confuse application-path completion with weighted proof. All generic
  engine/variant records remain `weighted_runtime_qualified=false` until their
  optional packs and representative inference are qualified individually.
- Current generated contract truth is 45 capabilities, 45 OpenAPI paths, and
  40 examples. The focused adjacent verification set is 101 passing tests with
  Ruff clean. No UI, model/GPU execution, download, second Python, venv, donor
  daemon, new public port, portable rebuild, or promotion occurred.

## TQ planning and inference-fleet discovery closure, 2026-08-30

- Continue from
  `docs/reports/harness/2026-08-30-AR-TQ-PLANNING-AND-FLEET-DISCOVERY-CLOSURE-REPORT.md` and the
  machine-readable semantic ledger. These supersede the 45-capability count
  above for current source.
- Current generated truth is 47 application capabilities/paths, 42 examples,
  and 104 schemas on the same authenticated public port 10190.
- `orchestrators.plan?action=allocation_preview` reuses exact operation
  validation, role/skill/tool routing, DAG, and H2 requests without creating an
  operation, lease, model request, or artifact.
- `models.fleet` is read-only. It contains five versioned optional-engine
  presets for vLLM, stock llama.cpp, Buun, Rotor, and Prism. Models remain
  caller-selected and all engines remain opt-in.
- Preset selection is deterministic, algorithm-versioned, score-explained, and
  state-neutral. It returns a no-effect component plan and explicit
  qualification blockers. It never confirms expensive work, persists a
  choice, downloads, installs, binds a route, reserves resources, or starts a
  worker.
- `fleet_load_preset` remains honestly missing until one reviewed transaction
  binds an exact preset and caller-selected model to qualified component
  installation, private-worker generations, H2 leases, routes, rollback, and a
  durable adoption receipt. Aggregate fleet status and inference-team
  catalog/plan/apply/status/release remain partial.
- The remote conversation-overview contract now includes the existing
  `overview` action and repeated bounded `operation_ids` query semantics.
- No UI work occurred. Continue the non-UI foundation and tell the user before
  any UI work. Do not create a goal unless the user explicitly asks for one.

## Inference-team catalog and no-effect planner closure, 2026-08-30

- Read
  `docs/reports/runtime/2026-08-30-AR-INFERENCE-TEAM-CATALOG-AND-PLAN-CLOSURE-REPORT.md` before
  changing inference-team metadata or planning. It supersedes the prior
  example/schema and semantic-ledger counts.
- The reusable team catalog is not the live CEO graph. General, coding,
  research/browser, and unified creator specifications contain bounded
  topology, completion ownership, independent review, engine requirements,
  and exact AR capability references.
- `models.fleet?action=team_plan` is a deterministic no-effect projection.
  Never make it silently persist a choice, install an engine, load a model,
  reserve resources, create capsules, or infer missing runtime facts.
- Existing-route plans must enforce aggregate declared capacity. New-route
  plans require a caller-supplied model identity and exact resource vector;
  H2 evaluation uses a copied snapshot and must be atomically rechecked by a
  later apply transaction.
- Current generated truth is 47 capabilities/paths, 43 examples, and 105
  schemas on port 10190. The ledger has 11 composed equivalents and 10 gaps.
- Aggregate fleet status is the next bounded read-only foundation target.
  Apply/status/release must later share one exact adopted team-generation
  identity and consume the reviewed plan hash.
- No UI, GPU/model execution, download, second Python, venv, donor daemon, or
  new port occurred in this tranche. Tell the user before UI work and never
  create a goal unless the user explicitly asks for one.

## Aggregate inference-fleet status checkpoint, 2026-08-30

- Read `docs/reports/runtime/2026-08-30-AR-AGGREGATE-INFERENCE-FLEET-STATUS-REPORT.md` before
  changing aggregate fleet status or its source owners. It supersedes the
  prior 43-example count and the statement that aggregate status is next.
- `models.fleet?action=status` is one deterministic read-only join over engine
  component truth, sanitized harness routes, a bounded durable private-worker
  page, and H2 resource truth. It owns none of those lifecycles.
- Never expose private model/worker endpoints or process identities through
  aggregate status. Exact `operation_id` lease matches are matches, not proof
  of exclusive lifecycle ownership.
- Production status must use private-worker keyset paging. The response may
  return only the first 100 H2 leases, but pressure and operation matching must
  use every active lease in the broker's already-bounded snapshot so
  pagination cannot understate pressure.
- Configuration is not live readiness. Active configured-route health and
  live route/private-worker/global waiting-queue pressure remain explicit
  unavailable dimensions until their singular owners expose bounded reads.
- Current generated truth is 47 capabilities/paths, 44 examples, and 105
  schemas on port 10190. The semantic ledger remains 11 composed equivalents
  and 10 gaps; `fleet_status` remains partial for only the unavailable live
  health/queue facts above.
- No UI, model/GPU execution, download, second Python, venv, donor daemon, new
  public port, portable rebuild, or promotion occurred. Continue foundation
  work, tell the user before UI work, and never create a goal unless the user
  explicitly asks for one.

## Existing-route inference-team lifecycle checkpoint, 2026-08-30

- Read
  `docs/reports/runtime/2026-08-30-AR-INFERENCE-TEAM-EXISTING-ROUTE-LIFECYCLE-CLOSURE-REPORT.md`
  before changing inference-team apply/status/release or logical-team deletion.
- `models.fleet?action=team_apply` is conditionally composed for an exact
  review-ready plan whose roles all adopt sufficient configured routes. It
  recomputes current planning truth, checks the reviewed SHA-256, rechecks
  required capability readiness, and durably creates only deterministic role
  capsules and one logical team.
- The adoption owns no configured route, model process, or H2 lease. Never
  unload or stop adopted routes during rollback or release.
- `team_status` joins expected adoption state to the current graph, sanitized
  configured routes, and capability evidence. Missing active health or queue
  facts remain unobserved; do not probe or invent them.
- `team_release` idempotently cancels every owned capsule and deletes the
  current logical-team projection while durable graph history remains.
- Harness worker/reviewer capacity is explicitly declared, bounded to `1..64`,
  and defaults to one. Do not infer concurrency from model or transport names.
- Current generated truth is 47 capabilities/paths, 47 examples, and 106
  schemas. The semantic ledger has 14 composed equivalents and seven gaps.
- The next bounded foundation gap is `fleet_load_preset` / new-local
  model-worker ownership: exact optional components, caller-selected model,
  private-worker generations, H2 leases, route publication, rollback, and
  release under one reviewed transaction.
- No UI, model/GPU execution, download, second Python, venv, donor daemon, new
  port, portable rebuild, or promotion occurred. Continue without a goal or
  repetitive broad sweeps; tell the user before any UI work.

## 2026-08-30 critical process-ownership directive

- A serious stale-process incident occurred: an earlier TQ/llama helper used a
  self-matching `pgrep -f` loop, kept `linbox-TQ_Server` alive, and caused
  `vmmem` to retain roughly 24.6 GB. A separate stale Codex qualification tree
  could restart it after shutdown.
- Treat every process started by development, tests, qualification, browser
  automation, model work, or WSL as explicitly owned until it has been reaped.
- Every owned launch requires an exact process handle/PID, a bounded wait, and
  unconditional `finally`/finalizer cleanup. After kill, wait and reap it.
- Never use broad command-text matching (`pgrep -f`, name-only killing, or
  similar) to decide that an owned job is complete. Observe the captured
  process and, where relevant, its process-start identity.
- WSL work requires recording the exact distro and Windows parent. On
  completion, failure, cancellation, interruption, or supersession, stop the
  owned tree, terminate the exact owned/disposable distro when applicable, and
  verify no owned `vmmem`, listener, process, H1 generation, or H2 lease remains.
- Before `wsl --shutdown`, prove no unrelated distro is running. Never disrupt
  another user's distro or build.
- A green test is not sufficient when it launches processes: perform an owned
  survivor check. Assertion failures must not bypass cleanup.
- Before expensive work, inspect for superseded Agent Rocko/TQ execution trees.
  Do not permit stale Codex or qualification processes to compete for system
  resources.
- If an owned leak is found, stop long enough to remove its exact ownership tree
  and strengthen the regression. This is mandatory under **Speed is King;
  Quality is God** and **No fancy precarious voodoo code**.
- Full incident record:
  `docs/reports/runtime/2026-08-30-AR-PROCESS-LEAK-INCIDENT-AND-PREVENTION.md`.
- This is a shared workstation with other resource-intensive processes. Treat
  observed free CPU/RAM/GPU as a shared budget, not a target to consume. Check
  live capacity before process-bearing work; avoid WSL, models, compilation,
  broad parallel suites, and GPU work while the system is occupied unless they
  are specifically necessary and safely bounded.
- The sustained 99% CPU event came from an orphaned development qualification
  workload, not from evidence of normal AR runtime behavior. Keep that
  distinction explicit in incident analysis.
- Prefer static inspection, single-target lint, and fake/in-memory tests during
  integration. Bound concurrency and duration, own exact child processes, clean
  them unconditionally, and verify no survivors. If pressure rises, terminate
  the exact owned workload promptly.
- As of 2026-08-30, the user gave this Agent Rocko build priority access to all
  GPUs and told the separate `research_llama` qualification to pause. GPU access
  is authorized when a focused AR qualification actually needs it; this does
  not waive H2 admission, bounded concurrency/timeouts, exact process ownership,
  unconditional cleanup, or post-run survivor checks. Do not consume GPU merely
  because it is available.

## Unified local inference and OpenAI gateway checkpoint, 2026-08-30

- Read
  `docs/reports/runtime/2026-08-30-AR-UNIFIED-LOCAL-INFERENCE-AND-OPENAI-GATEWAY-COMPLETION-REPORT.md`
  before changing model discovery, compatibility ingress, inference identity,
  stream transport, or model-route publication.
- Agent Rocko owns one public listener on port `10190`. `GET /v1/models` and
  `POST /v1/chat/completions` are strict projections over `models.catalog` and
  `models.inference`; they are not another API server or model authority.
- Fixed model ID `agent-rocko.default` selects the canonical harness. Every
  dynamic model ID is an exact configured private `route_ref`; unknown IDs are
  `404` with no fallback and no private endpoint exposure.
- Compatibility requests use the same Bearer credentials, `models:invoke`
  scope, quotas, deadlines, cancellation, durable idempotency, safe errors, and
  audit. Transport request identity remains separate from durable model
  identity and is published in streamed headers.
- The request body and exact normalized downstream provider wire are bounded
  to `1 MiB` before inference dispatch. Do not raise that limit without changing
  and qualifying the singular provider bound.
- Disconnects must cancel, release both capability and ingress admission,
  audit `capability.stream_disconnected` plus ingress `499/disconnected`, and
  close quietly. Finish reasons and usage must remain truthful.
- The currently claimed OpenAI-compatible surface is Chat Completions plus
  model listing only. Do not claim Responses API or other `/v1` resources until
  separately implemented and qualified.
- Focused evidence is 44 passing compatibility/application/harness/API tests,
  5 passing inference-fleet/product projection tests, Ruff clean, manifest
  regeneration, and a clean owned-process survivor audit. No GPU/model/WSL work
  was needed for this checkpoint.
- The installed official OpenAI Python client also passed model-list,
  non-stream chat, and streamed chat calls against the same owned in-process
  listener, followed by explicit client/listener teardown.
- This checkpoint changed source/contracts only. No portable Linux artifact or
  Windows launch envelope was rebuilt or promoted; existing portable artifacts
  are older until the normal bounded package/promotion cycle is run.
- The user has given AR full GPU priority, but every GPU proof still requires
  H2 admission, bounded execution, exact ownership, unconditional cleanup, and
  a survivor audit. No UI work occurred.
- The 2026-08-30 live check found the RTX 3090 idle, but source-mode doctor had
  no attached optional-component state or global resource configuration and
  was running the development Python 3.13.11 rather than the distro's target
  Python 3.14.7. Do not bypass those singular installed authorities merely to
  spend available GPU; the real-model proof must exercise the intended
  installed/direct-Python path.

## 2026-08-30 donor-parity continuation directive

- Continue building the unified Agent Rocko Linux distro by transferring the
  proven production behavior of all four Linux donors: TQ, Omni, TTS, and the
  Linux VME/video editor. Continue to ignore VME's separate Windows build.
- The donors have already been developed and tested extensively. Do not spend
  the build repeatedly requalifying donor behavior in isolation. Preserve that
  evidence, inspect the exact behavior being adapted, and run focused tests of
  AR's contracts, composition, dependency sharing, lifecycle, and shutdown.
- A retained source file, catalog row, role, skill, profile, schema, or test
  fixture is not a completed port. Production-ready donor behavior must be
  connected to AR's real public factories and singular authorities before it
  can be counted as transferred.
- Keep one coherent product rather than four stacked applications: one direct
  product Python, shared dependencies where compatible, optional qualified
  packs for heavyweight/conflicting components, one public ingress on port
  10190, private contained workers where needed, and one owned shutdown path.
- Foundation donor parity remains the current priority. Do not drift into
  broad GPU/model qualification, portable promotion, or further UI work while
  useful proven donor tools, skills, profiles, services, engines, workflows, or
  lifecycle behavior remain merely preserved or unbound. Tell the user before
  any further UI implementation begins.
- Resolve the maintained transfer ledgers against current source before acting;
  several dated audit statements are older than later source tranches. Port
  concrete missing behavior in bounded dependency-ready slices, update the
  truth ledgers as each slice becomes production-composed, and report stubs or
  intentionally deferred behavior honestly rather than deleting it silently.

## Donor adaptation-seam checkpoint, 2026-08-30

- Read the superseding continuation section in
  `docs/reports/audits/2026-08-30-AR-DONOR-PARITY-INTEGRATION-TRANCHE.md` before changing VME
  rendering/media retention, component packs/acquisition, or TTS donor
  regression dispositions.
- VME now has bounded SRT/cue import, provisional-reference rollback, durable
  recovery-attempt fencing, stale active-ownership rejection, an explicit
  output-CAS point of no return, typed analysis cancellation, and cleanup that
  cannot mask primary results.
- Component packs now support their reviewed large/file-count bounds with
  compact journals, strict current manifest/reference validation, neutral
  cross-donor CAS adoption, mode-safe shared projections, truthful copy/disk
  reporting, interruptible HTTPS reads, and owned stale-partial cleanup.
- Preserve the separation between acquisition cache, global CAS, and
  mode-isolated projection. It is a deliberate safety/lifecycle boundary; do
  not claim a single inode or silently add one view copy per installed pack.
- The three retained TTS donor regression files are now exactly superseded by
  seven AR-owned behavior tests. This does not make every TTS engine/model or
  the broad TTS runtime fully qualified.
- Current generated API truth is 48 capabilities/paths, 56 examples, and 107
  schemas on the one public port 10190. The combined seam suite is 247 passed,
  one skipped; the formatted high-risk subset is 50 passed; API validation is
  eight passed.
- Exact creative pack locks and representative weighted execution remain the
  next installability gate. Continue proven donor transfer without UI work or
  broad donor requalification. No goal may be created unless the user asks.
- After the clean AR-owned survivor check, a separate `research_llama
  qualify-dspark-lifecycle` job started against `linbox-TQ_Server`/port 18181
  and accounted for the observed ~6.2 GB `vmmem`. It is not AR-owned; do not
  stop it through broad cleanup or misreport it as an AR process leak.

## GPU ownership supersession, 2026-08-30

- The user has now explicitly assigned the GPUs to the separate
  `research_llama` llama-fork build. This supersedes the earlier statement that
  Agent Rocko currently has full GPU priority.
- Continue the Agent Rocko build from the four trusted Linux donors using
  static, in-memory, and CPU-only adaptation tests. Do not load models, start
  WSL/GPU qualifications, or compete with the llama-fork workload merely to
  reprove donor behavior that is already trusted.
- `research_llama`, its TQ target, and its associated `vmmem` allocation are
  external to the AR build. Do not stop, signal, inspect destructively, or
  include them in AR-owned survivor cleanup. Cleanup must remain exact-handle
  and AR-owned only.

## Deterministic VME color-effect checkpoint, 2026-08-30

- Continue treating Linux VME as one donor inside AR; do not use its Windows
  build, public bridge, process owners, or listener.
- The AR-owned manual-BPM reactor compiler now production-binds four additional
  deterministic targets: brightness/contrast, exposure, saturation, and hue
  shift. `soft_pulse`, `kick_flash`, and `kick_punch_zoom` are accepted only as
  whole qualified presets.
- Repeated color targets use the existing override/add/multiply semantics in
  deterministic context order. Caller expressions remain forbidden; all
  FFmpeg grammar is compiler-owned and bounded.
- The configuration persists through the existing `vme.timeline` revision,
  idempotency, inverse, and ordered-event authority. No second operation or
  lifecycle owner was added.
- Audio-derived/generated/mix beat sources, temporal or synthetic donor
  effects, remaining effect/background targets, and patterned/animated
  backgrounds still fail closed.
- Focused evidence: 54 pure compiler tests passed with one native CPU render
  intentionally deselected, one timeline-authority seam passed, and 11 exact
  donor-ledger tests passed. No process, FFmpeg run, GPU, model, network, WSL,
  dependency, port, venv, or UI work occurred.

## Reusable Comfy workflow checkpoint, 2026-08-30

- The existing authenticated `comfy.workflows` capability now owns a reusable
  path-free API-graph catalog. Its actions are `catalog_list`, `catalog_get`,
  `catalog_save`, `catalog_events`, and `catalog_delete`; do not add a donor
  gateway, workflow directory, or private public port around them.
- Immutable canonical graph bytes use the one product CAS. A separate durable
  job-document database owns catalog names/tags, exact optimistic revisions,
  idempotency, events, and artifact references. Catalog mutation cleanup may
  not mask a committed revision.
- A derived FULL-synchronous SQLite recovery journal is durable before each new
  catalog reference. Its exact hashed intent and writer fence serialize
  recovery with save/delete mutation. Current/history truth preserves or
  restores a committed exact-owner reference; only a journaled
  `comfy-workflow:` reference proven uncommitted is removed. Recovery is
  idempotent and never scans by prefix or deletes graph bytes.
- The same intent carries nullable exact new and prior/release references.
  Update resolves only after prior release; delete is journaled before its
  tombstone and resolves only after release. Recovery covers both the
  new-reference/document-commit and post-commit update/delete release windows,
  while never removing the current active document's reference.
- Static catalog analysis reports node classes and recognized safe model
  references only. It does not claim a model is installed and does not contact
  Comfy, scan directories, load weights, or start a worker.
- Donor truth moved only `routers/assets.py` and `routers/workflows.py` into a
  narrow `adapted_partial` group. UI-format conversion, template/package
  crawling, installed-model scans, download/install/delete, placement,
  parameterized runs, and `routers/previews.py` remain unresolved.
- Nineteen focused catalog/recovery tests pass, including eight deterministic
  crash/replay, exact-owner, concurrency, and post-commit release cases. The
  bounded catalog/Comfy/donor-ledger/API/CLI/product-CAS aggregate passes 139
  tests; Ruff/compile checks are clean. Generated API truth is now 57 examples
  while capabilities/paths remain 48 and schemas remain 107. No GPU, model,
  Comfy process, network, WSL, port, venv, UI, or external `research_llama`
  resource was touched.

## Four-donor CPU-only integration checkpoint, 2026-08-30

- Continue treating TQ, Omni, TTS, and Linux VME as donor inputs to one AR
  product, not as stacked applications. Continue ignoring VME's Windows build.
- TQ fixed worker/reviewer routes now publish H1-owned live active/available
  capacity, explicit zero-queue truth, and shutdown acceptance. All ordinary,
  recursive, and mediated execution paths release counts in `finally`; route
  identity is pinned and ambiguous duplicate observation identities are
  rejected. Private-worker internal queues and the global scheduler waiting
  queue remain honest fleet-status gaps.
- TTS dry-run and live submit now use the same AR-owned plan for all 19 models
  before reservation or private HTTP. The plan preserves donor chunk/prefix
  semantics, rejects private path/raw fields and path-like public voice values,
  and shares the live 100,000-character/500-chunk ceilings.
- Linux VME's four deterministic color-effect targets and three fully
  qualified manual-BPM presets remain bound through its existing AR timeline
  and compiler authorities. No Windows VME behavior is included.
- Omni/Comfy reusable workflows use the existing `comfy.workflows` capability,
  product CAS, durable metadata, and one exact FULL-synchronous lifecycle
  journal. Recovery covers create/update/delete and prior-reference release,
  consults current/history truth, and never performs prefix/broad cleanup.
- Current self-awareness truth is 15/21 production-composed TQ required-tool
  semantics and 15 exact creative disposition groups covering all 148 retained
  source files. Unresolved donor behavior remains visible.
- The combined CPU/static seam gate passed 285 tests; the one native CPU render
  was deliberately deselected. The post-format affected subset passed 20 tests.
  Ruff lint is clean. Generated truth is 48 capabilities, 48 paths, 57
  examples, and 107 schemas on port 10190.
- No UI, GPU/model work, WSL, network, donor daemon, second Python, venv, or new
  listener was used. Do not touch the separate `research_llama` llama-fork
  workload or its GPU/`vmmem` resources.
- Continue next with exact flattened TTS/Omni/ACE-Step/Audio-Lab/Comfy locks and
  the shared Python graph, then the remaining bounded TQ approval/publication/
  skill-routing/queue projections and creative donor semantics. Tell the user
  before any UI work. Never create a goal unless the user explicitly asks.

## Omni/Comfy static dependency-lock inventory, 2026-08-30

- `config/product/omni-comfy-lock-inventory.json` is the strict current record
  of locally provable Omni/Comfy lock evidence. Read it with
  `docs/foundation/omni-comfy-static-lock-evidence-2026-08-30.md` before
  changing these packs.
- Exact evidence now covers Comfy core and Manager commits, the 13-file bridge
  payload, seven exact/adapted Omni transfer files, ACE-Step source, Audio Lab
  integration identity, all twelve live engine families and variants, the
  ACE-Step/Audio Lab auxiliary registries, and MiniMax's immutable snapshot.
- This evidence creates zero installable component-pack locks. Seven candidate
  units remain `pending_non_installable` because complete file hashes,
  licenses, SBOMs, and/or exact CPython 3.14.7 dependency roots are absent.
  `python.comfy-stack` and all affected catalog targets remain pending.
- Seven retained donor ranges conflict with current qualified foundation pins:
  Torch, TorchVision, TorchAudio, Transformers, Librosa, Hugging Face Hub, and
  Diffusers. Treat these as clean-image solver inputs, not proof that a second
  Python, donor venv, or compatibility environment is needed. No compatibility
  environment is approved.
- `omni.core` is the exact FastAPI/Pydantic/Uvicorn service-root consumer;
  ACE-Step and Audio Lab inherit it. AR Comfy control code is standard-library
  based, and missing upstream Comfy/Manager requirement trees may not be
  guessed.
- Seven focused tests and 22 bounded inventory/ledger/bridge/source-transfer
  tests pass; Ruff is clean. No effect-bearing activity or UI occurred.

## Linux VME optional-dependency inventory, 2026-08-30

- Read `docs/reports/creative/2026-08-30-AR-VME-OPTIONAL-DEPENDENCY-TRANCHE.md` and
  `config/product/vme-optional-dependencies.json` before changing VME media,
  audio-generation, MIDI, SoundFont, or transcription dependencies. Continue
  to ignore the separate Windows VME build.
- FFmpeg/FFprobe are one common base-image media suite. Do not create a VME
  duplicate optional pack. Their distribution version/final binary digests are
  not locally exact-pinned, so production readiness remains runtime identity
  probe based.
- The 36 NumPy/SFX recipes use the exact shared `python.media-core` CPython
  3.14.7 graph. This is immutable candidate-rootfs composition, not permission
  to mutate the live Python or create a venv.
- `python.vme-midi`, `vme.audio.fluidsynth`, and
  `vme.audio.soundfont` remain non-installable. Windows mido/pyFluidSynth
  versions and a truncated SoundFont digest are evidence only, not Linux
  locks.
- VME transcription must reuse the existing `tts.transcribe` capability and
  `tts.whisper` component. Shared transcription Python roots are exact, but
  Whisper model identities and the VME transcript-to-subtitle adapter remain
  pending. Do not duplicate its worker, model assets, dependency graph, or
  port.
- This static tranche used no network, download, install, media process, GPU,
  WSL, model, venv, second Python, UI, or donor bridge.

## VME shared transcription adapter, 2026-08-31

- Read `docs/reports/creative/2026-08-31-AR-VME-TRANSCRIPTION-TO-SUBTITLE-ADAPTER.md`,
  `docs/reports/harness/2026-08-30-AR-OPTIONAL-COMPONENT-LOCK-AND-INSTALLABILITY-TRUTH.md`, and
  `docs/reports/runtime/2026-08-30-AR-OPTIONAL-ROOTFS-LIFECYCLE-GAP-AUDIT.md` together.
- `vme.transcription` is now a core in-process application capability requiring
  both `tts:invoke` and `vme:timeline`. It reuses the existing durable
  `tts.transcribe` operation, verifies its immutable transcript artifact, and
  sends strict cues through the existing revision/idempotency/event-owning VME
  timeline authority.
- The adapter adds no model/runtime copy, worker, listener, port, Python, venv,
  donor bridge, path, command, or FFmpeg process. Its prior fake optional
  component row was removed; `tts.whisper` is its sole optional runtime/model
  gate and remains pending exact model-pack qualification.
- Exact replay, cancellation between the two existing authorities, strict
  segment/word timing conversion, invalid-lineage rejection, and both-scope
  authorization are covered by focused CPU/static tests. Public truth is 49
  capabilities/paths, 58 examples, and 110 schemas; the independent focused set
  passes 37 tests with Ruff clean.
- Do not describe the separate immutable rootfs build-to-guardian lifecycle as
  implemented. No GPU, model, network, download, install, WSL, media process,
  second Python, venv, or UI work occurred in this adapter tranche.

## Active four-donor continuation, 2026-08-31

- Continue building rather than re-running broad donor qualification. Use
  bounded CPU/static/fake-client seam tests; do not use the GPUs or start model
  runtimes while the separate llama-fork build owns them.
- Recent completed foundation slices are the exact vLLM CPython 3.14.7 root
  lock (still non-installable), scheduler-aware `models.fleet` status, strict
  no-effect Comfy catalog materialization, the gateway-independent 19-engine
  TTS request catalog, and artifact-native Linux VME audio beat analysis.
- The VME beat operation has one whole-operation 360-second monotonic deadline,
  public fencing-token redaction, exact terminal-document-derived temporary
  cleanup, H2/native-process ownership, durable recovery, CAS lineage, and an
  exact shutdown participant. Its independently repeated focused suite passes
  17 tests and targeted Ruff. It created no GPU/model/network/daemon/port/venv
  effect and left no decoder survivor.
- Active Omni work is a principal-scoped metadata overlay in the singular
  product-artifact store: tags, collections, notes, and true indefinite pin
  references. It must use schema v4, support exact v1/v2/v3 migration, keep
  manifests/global inventory immutable, provide atomic batches of at most 64,
  and expose no principal-derived correlator through ordinary artifact
  reference reads.
- Active TTS work preserves VibeVoice's ordered one-to-four speaker-reference
  semantics using CAS artifact identities and one job-owned private staging
  seam. Raw paths/base64 may not enter the public API or durable public job
  documents. Reuse existing `tts.synthesize`, H2, job, cancellation, recovery,
  cleanup, Python, and port authorities.
- The next VME beat delta is only fixed private frequency focus: full/no
  filter, low/220 Hz low-pass, mid/200 Hz high-pass plus 2500 Hz low-pass, and
  high/2500 Hz high-pass. Keep invalid values fail-closed and caller FFmpeg
  grammar forbidden. Defer project-track/mix resolution and render attachment
  until an exact CAS stem/beat-map lineage design exists.
- Shared generated API and donor-ledger files are serialized between these
  tranches. Re-read the current files before regeneration; never overwrite a
  concurrent donor's changes. Tell the user before any UI work. Never create a
  goal unless the user explicitly asks.

## Superseding four-donor continuation checkpoint, 2026-08-31

- The three work items described as active immediately above are complete:
  principal-scoped artifact curation, fixed VME frequency focus, and ordered
  VibeVoice CAS speaker references. Continue from their verified state; do not
  rebuild or broadly requalify the already tested donor runtimes.
- Artifact curation is schema-v4, atomic from v1/v2/v3, principal-scoped, CAS-
  preserving, bounded to 64 per batch, optimistic/idempotent, and backed by
  real indefinite artifact references. Curation content remains absent from
  product-state projections and logs.
- `vme.beats` accepts only `full`, `low`, `mid`, or `high`; the corresponding
  private filters are none, `lowpass=f=220`,
  `highpass=f=200,lowpass=f=2500`, and `highpass=f=2500`. Focus participates in
  immutable planning, request identity, beat maps, receipts, and results.
  Continue to defer track/mix resolution and render attachment.
- VibeVoice accepts one-to-four ordered CAS artifact IDs, preserves duplicate
  positions, requires explicit consent, and privately stages only verified
  WAV/FLAC into the exact TTS job. Prepared audio and verification caches are
  bounded and cleaned with worker/job lifecycle. Raw paths/base64 never enter
  the public request or durable public operation.
- Malformed or semantically mismatched successful VibeVoice responses remain
  indeterminate; exact pins and H2 are retained. The sole explicit residual is
  a 202 committed by the private gateway whose response is lost: never retry
  it automatically or improvise a submission registry. Use only the bounded,
  confirmed 72-hour/404 cleanup rule until an atomic lookup design is built.
- Current generated public truth is 50 capability paths, 65 examples, and 113
  product schemas on the same authenticated port 10190. No UI, GPU/model load,
  download, install, listener, second Python, or venv was added in this slice.
- Read `docs/reports/audits/2026-08-31-AR-FOUR-DONOR-CONTINUATION-REPORT.md` for exact code and
  verification evidence. Tell the user before any UI work. Never create a goal
  unless the user explicitly asks.

## Superseding direct-port seam checkpoint, 2026-08-31

- Continue porting tested donor behavior directly into existing AR authorities.
  Before each slice, check whether it is necessary and whether a smaller direct
  adaptation exists. Do not add a generalized framework merely because more
  donor work remains.
- Manual-BPM `strobe.strength` and the complete `club_flash` preset are now
  production-bound through the existing VME compiler. The fixed brightness
  expression is `min(0.95,0.65*value)`. `vignette.strength` is also bound with
  the fixed dark/forward centered `max(0.35,1.05-value*0.250)` expression and
  0.025 enable threshold. `vignette.radius`, `club_strobe`, raw expressions,
  unsupported sources/targets, and unsafe transition pre-roll remain closed.
- The gateway-independent TTS synthesis catalog is version `1.5.0` and includes
  46 safe public fields, exactly ten safe donor text examples, and five
  validated default voice IDs. It also projects nine editable audio-profile
  defaults plus read-only `sample_rate` for every engine. The complete profile
  table is one AR-owned authority shared with the private engine compatibility
  export; Bark-private `history_reset_every`, donor free-form notes, and
  raw/private fields remain excluded publicly.
- `tts.synthesize` accepts optional bounded single-component `project_name` and
  `output_stem` fields; the stem requires the project. Static planning rejects
  empty, path-like, traversal/dot, control-bearing, overlong, nonportable, and
  Windows-reserved forms before reservation/private HTTP. Live resolution is
  explicitly contained beneath the private `PROJECTS_OUTPUT` root. Public
  dry-run is filesystem-free and no public result exposes a resolved path. The
  donor directory is only a compatibility grouping/view; AR operation and CAS
  artifact authorities are unchanged. Ordered VibeVoice CAS references fail
  closed with project assignment and retain the exact `JOBS_DIR` staging,
  recovery, cleanup, and identity contract.
- Exact completed evidence for this TTS seam is 65 static/private-wiring tests,
  31 application-service tests, and 14 donor-ledger tests. Targeted Ruff, both
  machine-ledger JSON parses, diff/contradiction checks, and final zero-survivor
  inspection are clean. No model, GPU, service, port, dependency, UI, second
  Python, or venv was added or started.
- `comfy.manage?action=node_search` searches one exact already-ready instance
  with one bounded `object_info` read. Sorting precedes limiting and optional
  schema is bounded/path-safe. It adds no start, model load, prompt, artifact,
  H2, route, port, process, dependency, or framework.
- `comfy.manage?action=model_search` makes one bounded `/models/<folder>` read
  for one exact ready instance and safe relative folder. Names sort before
  limiting with honest counts. It exposes no host path, size, hash,
  compatibility, qualification, loadability, or readiness claim and adds no
  model/process/workflow/artifact/H2/framework effect.
- Generated public truth is 50 capability paths, 67 examples, and 113 schemas.
  The combined API/Comfy/TTS/VME/donor-ledger gate passes 167 tests with only
  the intentional native FFmpeg render deselected; targeted Ruff is clean. No
  UI, GPU/model load, install, download, network, WSL, second Python, or venv
  was used.
- Post-gate cleanup removed exactly 31 validated generated cache directories
  and 699 `.pyc` files under `E:\AgentRocko`; zero remain. Only
  `__pycache__`, `.pytest_cache`, and `.ruff_cache` were removed, and no source,
  contract, artifact, model, dependency, or user data was touched. No Python,
  FFmpeg, or FFprobe process survives.
- The next donor slice must remain bounded and direct. Tell the user before any
  UI work. Never create a goal unless the user explicitly asks.

## Superseding analyzed-beat render checkpoint, 2026-08-31

- The explicit `vme.beats` CAS map-to-`vme.render` seam is complete. A bound
  analyzed source is timeline-level and selects either one concrete
  `audio_clip` or an `audio_track` containing exactly one concrete audio clip.
  Generated, mix, and ambiguous tracks remain fail-closed.
- The project stores only source selectors plus exact beat-map and processing-
  receipt artifact IDs. It retains the two control artifacts and prevents
  removal of their selected clip/media while bound. Legacy unbound donor
  documents remain loadable but do not become executable by implication.
- Render analysis and execution independently verify the complete current
  source -> map -> receipt CAS chain. Only exact ordered finite nontruncated
  events enter the pure compiler. Missing, stale, malformed, filtered-empty,
  overbound, or mismatched evidence fails; there is no silent zero envelope or
  BPM-grid fallback.
- Event timing uses source placement/in-time plus the explicit source offset
  and reactor phase. No more than 48 selected events may affect one target
  clip, and the existing 4,096-character expression bound remains.
- FFmpeg positional inputs remain real media only. Deduplicated source/map/
  receipt dependencies join immutable replay, request/plan hashes, output
  parents, and the render receipt without becoming `-i` entries.
- This reused existing project, CAS, reactor, compiler, render, H2, operation,
  API, and shutdown authorities. It added no route, listener, worker, cache,
  dependency, process, Python, venv, model, GPU work, network, or UI.
- Generated public truth is now 50 capabilities across 51 OpenAPI paths, 67
  examples, and 115 schemas. The final focused adaptation/API/ledger gate
  passed 220 tests with only the intentional real native FFmpeg render
  deselected; targeted Ruff is clean.
- Within each render stage, reuse the exact source manifest already verified by
  that stage; do not hash the same large audio artifact again in the beat-map
  consumer. Analysis and execution remain independent verification stages, and
  maps/receipts still reverify. No cross-stage or global cache exists.
- Capability truth must keep manual-grid fixed controls/period clamping
  separate from analyzed 0..1 minimum strength and exact unclamped event
  response windows.
- Final cleanup removed only the two regenerable workspace roots
  `.pytest_cache` and `.ruff_cache`; zero cache directories and zero `.pyc`
  files remain. No source, artifact, dependency, model, or user data was
  removed.
- Continue direct donor porting from this verified state. Before each slice,
  prefer the smallest proven behavior with an obvious existing AR destination.
  Tell the user before any UI work. Never create a goal unless explicitly
  requested.

## Canonical VME vignette-radius checkpoint, 2026-08-31

- Continue direct donor porting without architectural expansion. The next
  completed seam is the donor-smoke-proven `vignette.radius` beat target through
  the existing pure reactor and FFmpeg compiler only.
- Both `manual_bpm` and exact attached analyzed events are accepted, but the
  target is fixed to base 0, amount 1, min 0, max 2, override mixing, and
  response intensity 1. This keeps its value identical to its enable envelope
  and exactly supports the fixed dark/forward centered donor expression.
- Noncanonical radius controls, caller expressions, `drop_flash`, and all other
  unqualified targets remain fail-closed. No route, service, worker, cache,
  dependency, process, Python, venv, model, GPU/network work, UI, or framework
  was added.
- Focused evidence is 82 passing compiler/reactor tests with the one real native
  FFmpeg render intentionally deselected; targeted Ruff is clean.

## Generic Omni WAV-import checkpoint, 2026-08-31

- The existing generic Omni CAS boundary now adapts the donor's smallest proven
  output-probe behavior. Already-decoded audio is bounded first, parsed in
  memory with standard-library `wave`, and only then imported.
- Immutable metadata derives finite `duration_seconds`, `channels`,
  `sample_rate_hz`, and `sample_width_bytes` from the WAV bytes. Never trust the
  private worker's parallel response fields for these facts.
- Malformed or unsupported WAVE headers fail without adding that output's CAS
  manifest/reference. Keep filesystem/path probing, FFmpeg, non-WAV probes, and
  the broader donor output router unresolved.
- The focused application seam passes 21 tests and Ruff. No service, port,
  process, dependency, model, GPU/network work, cache, UI, Python, venv, or
  framework was added.

## TQ same-turn mediated-tool dedup checkpoint, 2026-08-31

- AR now preserves TQ's tested duplicate-effect guard inside the existing
  mediated model-tool runner. Validate all raw provider call IDs first, then
  keep the first same-turn call for each exact resolved tool ID/version and
  canonical finite JSON arguments.
- Use only that effective tuple for call counts, assistant transcript,
  approvals, invocations, receipts, and tool-result messages. Keep the raw
  provider result immutable so replay derives the same tuple without another
  provider effect.
- Do not deduplicate different arguments, different tools, or identical calls
  on separate turns. Do not create a fake receipt for a dropped duplicate.
- Focused evidence is 29 passing mediated-tool tests and clean Ruff. No schema,
  service, port, process, dependency, model/GPU work, cache, UI, Python, venv,
  or framework was added.

## Canonical VME light-flash checkpoint, 2026-08-31

- The eighth qualified expression-safe VME effect is canonical
  `light_flash.strength`, bound through the existing pure reactor and FFmpeg
  compiler for both `manual_bpm` and exact CAS-attached analyzed events.
- Accept only base 0, amount 1, min 0, max 1.5, override mixing, response
  intensity 1, and at most one applicable binding per target clip. Value and
  envelope are therefore identical, and the compiler emits only the fixed
  white brightness `0.450*value` when that value/envelope exceeds 0.025.
- Noncanonical or repeated bindings, color/black/invert/cyclic modes, and all
  donor presets containing light flash remain fail-closed. This added no route,
  service, process, dependency, model/GPU work, UI, or framework.
- The bounded VME gate passes 87 tests with one native render intentionally
  deselected; targeted Ruff is clean. The cross-feature TQ/Omni/VME adaptation
  gate passes 137 tests with the same native exclusion, and no AR-owned Python,
  FFmpeg, or FFprobe process remains after it.
- Keep porting without stopping merely to report. Periodically check against
  over-engineering, prefer direct bounded donor adaptations, and avoid
  speculative layers or repetitive testing where existing donor evidence and
  focused adaptation checks already establish the needed truth.

## Saved Comfy workflow catalog-search checkpoint, 2026-08-31

- The existing authenticated `comfy.workflows` action on the shared public port
  now provides read-only `catalog_search` over saved AR API-format graphs
  already retained in the singular CAS. It does not search live instances,
  templates, packages, caches, or the filesystem.
- Query matching is case-insensitive and tags use all-of semantics. Stored
  name, description, tags, node classes, model references, bounded node titles,
  and bounded Note text may match only after CAS verification.
- One deterministic keyset page is capped at 100 rows, 16 MiB graph bytes,
  2 MiB searchable text, 64 KiB per entry, 4 KiB per value, depth 24, and
  10,000 visited items. Return metadata, matched field/class names, and honest
  cursor/count/budget/truncation truth only—never graphs, snippets, paths, Note
  text, or secrets. Corrupt CAS fails closed.
- Root adversarial review made every advertised resource bound operational:
  nested traversal stops at its item cap, large values are sliced before
  normalization, stored graph sizes over 8 MiB fail before pagination,
  composite sensitive keys are excluded, and row/CAS/text work cooperatively
  rechecks request cancellation and deadlines.
- Templates, filesystem crawling, caches, package workflows, and an index
  daemon remain closed. This added no schema, migration, service, process,
  dependency, model/GPU work, or UI. The accepted focused gate passes 24 tests
  plus Ruff; the combined catalog/API/two-ledger gate passes 46 tests with
  clean targeted Ruff.
- The direct example is `comfy-workflow-catalog-search`. Generated truth remains
  50 capabilities across 51 paths and 115 schemas, with 68 examples. OpenAPI
  SHA-256 is `44c5be41adbd68dea8f99a19ca721bb011c453789a9cb9e3e733ba27283a9d7c`;
  examples SHA-256 is
  `0fc9a4b9d2feb21f1a54b51df77cebcc06d35df90065e10502ed8d8bc4646e8e`.

## TQ direct workspace-manifest port, 2026-08-31

- `repository.manifest` is an always-present read-only mediated tool under the
  existing `repository.read`/`tool.invoke` authorities and
  `repository.tool-inspect` skill. Do not add a second dispatcher, service,
  route, role, skill, or public port for it.
- It returns content-free stable counts, bounded extension statistics, sample
  paths, largest-file metadata, skip counters, and honest coverage/projection
  truncation. Hidden entries default off and require explicit opt-in; `.git`,
  `.hg`, `node_modules`, `.venv`, and cache/bytecode directories stay excluded.
- The shared manifest/search walker must retain its 8,192-entry pre-sort cap,
  cancellation checks, Windows reparse-point rejection, and containment plus
  identity revalidation before any queued directory or file is opened.
- Manifest fields and search matches must remain under aggregate JSON byte
  budgets below the existing 60-KiB executor result ceilings. A large valid
  result truncates with explicit truth; it must not become `handler_failed`.
- Accepted evidence is 37 passing tests in
  `tests/foundation/test_mediated_tool_execution.py` plus clean targeted Ruff.
  This checkpoint used no UI, GPU/model, network, install, native process,
  additional Python/venv, or new framework.

## Current GPU and test direction, 2026-08-31

- The separate llama research project is paused and the system GPUs are
  available to Agent Rocko work.
- Availability is not a reason to start broad model downloads, stress runs, or
  repetitive donor requalification. Continue direct porting from the four
  already-tested donor distros.
- Use GPU execution only for a sensible must-have adaptation check when the
  specific GPU-dependent seam reaches acceptance. Keep every such run bounded,
  resource-owned, logged, and fully stopped afterward.

## TQ restricted repository search port, 2026-08-31

- `repository.search` is now version `1.1.0`. Literal mode remains the default;
  the only added mode is the donor-proven `safe_regex_v1` subset. Do not add a
  general regex engine, indexer, parser, dispatcher, or repository-map layer as
  part of this seam.
- Safe regex permits fixed-width literal characters, `.`, character classes,
  and `^`/`$` only at pattern boundaries. Quantifiers, groups/lookarounds,
  alternation, alphanumeric escape aliases, nested/incomplete classes,
  malformed expressions, and unknown modes fail before workspace traversal.
- Every searched line checks cancellation. Safe-regex lines are limited to
  64 KiB and elapsed regex work to nine seconds, bounding the interval in which
  the standard-library engine cannot observe cancellation.
- Case-insensitive literal search retains Unicode `casefold` matching and maps
  folded offsets back to original-text positions before creating a preview.
  Do not replace it with `re.IGNORECASE`, which loses `Straße`/`STRASSE`
  equivalence.
- All repository file tools require one regular single-link file; traversal
  skips multi-link entries so a workspace hard link cannot expose external
  content. Existing traversal, reparse, identity, file/byte/result, receipt,
  authority, and skill controls remain unchanged.
- Accepted evidence is 55 passing mediated-tool tests, two passing exact
  headless/self-awareness integration checks, and clean targeted Ruff. No UI,
  GPU/model, network, install, process, dependency, port, schema, role, skill,
  router, or framework was added.

## TQ local-reference audit direct port, 2026-08-31

- `repository.local_ref_audit` is now an always-present read-only mediated tool
  under the existing `repository.read`/`tool.invoke` authorities and
  `repository.tool-inspect` skill. Do not add another dispatcher, service,
  index, role, skill, route, port, or parser framework for this behavior.
- Its declared scope is exact HTML `href`/`src`, CSS `url()`, and complete
  unescaped static-string JavaScript `fetch`/`import` forms. It must continue
  to expose `full_language_coverage=false` and fail closed for dynamic,
  escaped, template, concatenated, or otherwise ambiguous syntax.
- Entity/percent normalization and query/fragment removal precede portable
  containment. Absolute/drive paths, traversal, links/reparse points,
  multi-link files, unstable identities, Windows ADS/device names, and all
  traversal/content/reference/token/result overages remain bounded. Results
  contain neither source contents nor absolute host paths.
- Accepted evidence is 63 passing mediated-tool and exact headless-catalog
  tests plus clean targeted Ruff. No UI, GPU/model, network, install, process,
  dependency, Python/venv, or new framework was added.

## Completed: Comfy PNG output admission and durable cleanup

The existing Comfy history-to-CAS path now directly retains the useful donor
PNG shape probe without restoring the donor filesystem output router. AR
captures the exact 33-byte signature/IHDR prefix and 12-byte tail from the
authoritative stream, validates the IHDR fields and CRC, then sequentially
walks and hashes the same receipt-bound staged bytes. A parsed zero-length IEND
must end the file exactly, and the observed size and SHA-256 must match the
stream receipt before metadata is usable. Dimensions, channels, alpha-channel
presence, and color type become immutable facts. It does not decode IDAT or
claim `tRNS` transparency.

Within fixed encoded-byte and 4,096-chunk budgets, AR recognizes at most one
Comfy `prompt` and one `workflow` tEXt, zTXt, or iTXt chunk. Recognized chunks
require valid CRC and supported bounded encoding/compression. Duplicate-key-
free finite UTF-8 JSON is capped at 8 MiB, depth 64, and 250,000 values; a
token-content-free lexical pass enforces depth and item limits before
`json.loads`, and post-parse traversal cannot enqueue beyond the remaining
budget. Immutable metadata retains only canonical identity/count facts. Raw or
parsed JSON is not separately copied into metadata, receipts, or logs.

The at-most-256 output batch is aggregate-byte-bounded, completely staged, and
structurally validated before publication. Every CAS import is bound to the
stream's exact size and SHA-256. Duplicate content reuses verified bytes while
each output keeps its own bounded descriptor and operation-reference receipt.
Definite failure removes only state created by that attempt; exact save
replay/read resolves response loss, and ambiguous commit outcomes retain
possibly committed output.

Core completion becomes durable before H2 release. If release or its follow-up
save is interrupted, terminal refresh and resource reconciliation replay one
deterministic cleanup command until known/released truth is durable. Root
adversarial review found no residual cleanup race after that repair.

Final CPU/static acceptance is the complete runtime file at 45 passing tests,
two exact donor-ledger checks, and clean targeted Ruff. This seam used no UI,
GPU/model, download, network, service, process, new dependency, second
Python/venv, public route, port, or framework.

## VME static pixelate direct port, 2026-08-31

- The donor-proven static `pixelate` effect is now bound through the existing
  VME FFmpeg compiler and capability projection. It adds no renderer, route,
  worker, lifecycle owner, or dynamic expression plane.
- Preserve finite/defaulted `strength` clamped to 0..2, `pixel_size` clamped
  to 1..128, and `mix` clamped to 0..1. Effective size remains exactly
  `1 + round((pixel_size - 1) * strength * mix)`.
- Only `avg`, `min`, and `max` may enter the fixed `pixelize` grammar; invalid
  modes fall back to `avg`. Strength at or below 0.001 and effective size at
  or below 1 remain inert. Do not treat this as beat-reactive/keyframed effect
  support or broader donor-effect parity.
- Accepted evidence is 79 passing full compiler tests, 14 passing exact donor-
  ledger tests, clean targeted Ruff, one bounded CPU FFmpeg check, and zero
  AR-owned Python/FFmpeg/FFprobe survivors. No UI, GPU/model, network,
  dependency, service, route, port, Python/venv, or framework was added.

## VME static posterize direct port, 2026-08-31

- The donor-proven static `posterize` effect is bound through the same existing
  VME compiler and capability projection. It preserves ordered track-before-
  clip filters and does not import the donor renderer.
- Preserve finite/defaulted strength clamped to 0..2 and mix clamped to 0..1;
  either at or below 0.001 is inert. Requested levels default to 32 and
  clamp/round to 2..256 before exact effective codebook calculation
  `max(2, min(256, round(256 - (256 - requested) * strength * mix)))`.
  Steps default to 2 and clamp/round to 1..8; seed defaults to 0 and
  clamp/rounds to 0..999999.
- Only `color` and `luma` are accepted; every other mode falls back to color.
  Luma emits fixed `hue=s=0` before fixed compiler-owned `elbg` grammar. Never
  interpolate caller expressions, and do not treat this static seam as a beat
  target, keyframe, preset, or broader donor-effect parity.
- Accepted evidence is 87 passing full compiler tests, 14 passing exact donor-
  ledger tests, and clean targeted Ruff. No extra native smoke was added or
  run, and the final command-line-filtered inventory found zero AR-owned
  Python, FFmpeg, or FFprobe survivors. No UI, GPU/model, network, dependency,
  service, route, process, port, cache, Python/venv, or framework was added.

## VME static edge-detect direct port, 2026-08-31

- The donor-proven static `edge_detect` effect is now bound through the same
  ordered VME compiler and capability projection. It adds no alternate
  renderer, expression plane, or lifecycle owner.
- Preserve finite/defaulted strength clamped to 0..2 and inert at or below
  0.01. Omitted low/high thresholds use the donor runtime formulas
  `clamp(0.04 + strength * 0.04, 0.01, 0.30)` and
  `clamp(0.18 + strength * 0.12, 0.05, 0.80)`; explicit values clamp to
  0.01..0.5 and 0.05..1.0, then high is raised to at least low.
- Only `wires`, `color`, and `canny` are accepted; invalid modes fall back to
  `wires`, and color maps to fixed `colormix`. Mix clamps to 0..1 and, below
  0.999, retains the donor's exact post-edge contrast/brightness adjustment.
  Do not reinterpret this adjustment as true compositing or expose caller,
  beat, or keyframe expressions.
- Accepted evidence is 96 passing full compiler tests, 14 passing exact donor-
  ledger tests, clean targeted Ruff, no additional native smoke, and zero
  AR-owned Python/FFmpeg/FFprobe survivors. No UI, GPU/model, network,
  dependency, service, route, process, port, cache, Python/venv, or framework
  was added.

## Current four-distro port estimate, 2026-08-31

These are honest working bands against the non-UI donor port, not a claim of
complete installed optional-engine qualification:

- TQ harness: approximately 90-95%. Core orchestration, role/skill routing,
  self-awareness/building, mediated tools, resources, recovery, and unified API
  are present. Remaining work is chiefly breadth and a few production bindings,
  including reviewed managed Git publication.
- TTS: approximately 75-85% of backend/control/API source behavior. The major
  remaining work is packaging and qualifying every optional model/voice engine
  for explicit on-demand installation rather than bloating the base distro.
- Omni/Comfy: approximately 65-75%. The unified worker/control plane, engine
  catalog, Comfy workflows/search, operations, artifacts, resources, and
  shutdown are present. Broader engine qualification, optional packs, and some
  output/management behavior remain.
- VME: approximately 70-80% and actively advancing. Project/timeline authority,
  render compilation/execution, beats, subtitles, Audiogen, transitions,
  keyframes, and bounded effects are present. More advanced effects,
  generated/mix inputs, and AI-production workflows remain.
- Overall four-distro non-UI port: approximately 75-85%. The singular shared
  one-Python, one-ingress, one-resource/lifecycle/artifact foundation is above
  90%; most remaining work is exact donor breadth and optional live-engine
  qualification, not another foundation rebuild. Visual UI remains intentionally
  unstarted, and the separate VME Windows build remains excluded.

## VME static lens-distortion direct port, 2026-08-31

- The donor-proven static `lens_distortion` effect is now bound through the same
  ordered VME compiler and capability projection. It adds no alternate renderer,
  expression plane, or lifecycle owner.
- Preserve finite/defaulted strength clamped to 0..2 and inert at or below
  0.001. Distortion defaults to 0.25 and clamps to 0..1; edge stretch defaults
  to 0 and clamps to -1..1. Multiply both by strength and remain inert when
  effective distortion is at or below 0.001 and absolute effective edge stretch
  is at or below 0.001.
- Only `barrel` and `pincushion` are accepted; invalid or missing modes fall back
  to barrel. Preserve fixed -1/+1 signs, center defaults 0.5 clamped to 0..1,
  the exact 0.65/0.35 coefficient factors and -1..1 clamps, and fixed
  three-decimal `lenscorrection` with `i=bilinear:fc=black@0`.
- Do not add caller-selectable interpolation, fill, presets, beat/keyframe
  behavior, or expression grammar to this static seam. Accepted evidence is
  103 passing full compiler tests, 14 passing exact donor-ledger tests, clean
  targeted Ruff, and no additional native smoke. No UI, GPU/model, network,
  dependency, service, route, process, port, cache, Python/venv, or framework
  was added. The final command-line-filtered inventory found zero AR-owned
  Python, FFmpeg, or FFprobe survivors.

## VME qualified transparent key-color direct port, 2026-08-31

- Bind only the donor-proven static transparent subset through the existing
  VME compiler/capability authority; do not build a general chroma-key system.
- Preserve track-before-clip ordering, and require `key_color` to be the final
  enabled effect. Require normal blend, cut endpoints, and no transition
  participation so keyed alpha reaches the qualified overlay path.
- Color is omitted/default `#00ff00` or exact `#RRGGBB`. Similarity defaults to
  0.25 and clamps to 0.01..1; blend defaults to 0.05 and clamps to 0..1. Emit
  only fixed `format=rgba,colorkey=0xRRGGBB:S:B` grammar.
- Strength is omitted or finite canonical 1 because the donor ignores it;
  spill suppression is absent or zero. Reject matte/inverse/invert, caller
  fields, keyframes, beat expressions, later effects, and unqualified
  composition rather than claiming unsupported behavior.
- Accepted evidence is the full 120-case compiler file, including exactly one
  tiny two-layer CPU pixel render proving keyed green reveals the background
  while a non-key foreground control survives; both exact donor-ledger files
  pass 14 tests and targeted Ruff is clean. No UI, GPU/model, network, service,
  process, dependency, port, cache, second Python/venv, or framework was added.

## VME bounded static mirror direct port, 2026-08-31

- Bind the donor-proven static `mirror` effect through the existing ordered VME
  compiler/capability authority only; do not add a second renderer or effect
  framework.
- Preserve finite/defaulted strength clamped to 0..2 and inert at or below
  0.001. Above that threshold strength only gates emission and must not alter
  geometry. Split center defaults to 0.5 and clamps to 0..1.
- Accept only horizontal, vertical, and quadrant, with invalid or missing modes
  falling back to horizontal. Emit exact fixed `format=rgba` plus donor
  per-channel GEQ sampling; alpha must use the same mirrored coordinates.
- Do not accept caller coordinate/channel expressions, keyframes, beat reactors,
  or presets as filter grammar. Accepted evidence is 129 passing full compiler
  tests, 14 passing exact donor-ledger tests, clean targeted Ruff and diff
  checks, and the retained donor native all-mode proof; no extra native smoke
  was added. No UI, GPU/model, network, dependency, service, route, process,
  port, cache, Python/venv, or framework was added. The final command-line-
  filtered inventory found zero AR-owned Python, FFmpeg, or FFprobe survivors.

## VME bounded static emboss direct port, 2026-08-31

- Bind only the donor's ordered static clip/track `emboss` behavior through the
  existing compiler/capability authority. Do not reinterpret it as directional
  convolution or add another effect framework.
- Strength defaults to 1, clamps to 0..2, and is inert at or below 0.01.
  Low/high default to 0.08/0.36, clamp to 0.01..0.5/0.05..1, and high is raised
  to low. Contrast defaults to 1.12 and clamps to 0.1..3; mix defaults to 1 and
  clamps to 0..1.
- Accept only wires, color, and canny with color fallback and fixed `colormix`.
  Emit fixed `edgedetect` followed by contrast equal to
  `contrast * max(0.1, mix)`. Never interpolate caller mode/numeric fields or
  add beat/keyframe/dynamic behavior.
- Accepted evidence is 138 passing full compiler tests, 14 passing exact donor-
  ledger tests, clean targeted Ruff/diff checks, and no additional native
  smoke. No UI, GPU/model, network, service, process, dependency, port, cache,
  Python/venv, or framework was added.

## VME bounded static glow direct port, 2026-08-31

- Bind only the donor's ordered static clip/track `glow` through the existing
  compiler/capability authority; do not add another renderer or effect plane.
- Strength defaults to 1, clamps to 0..2, and is inert at or below 0.001.
  Radius defaults to 10, clamps to 0..32, and strength-scales; emit fixed
  two-step blur only above effective radius 0.05. Intensity defaults to 0.65,
  clamps to 0..2, and scales by `min(1,strength)`; emit the fixed bounded tonal
  adjustment only above 0.001.
- Color mix defaults to 0, clamps to 0..1, and scales by `min(1,strength)`.
  Above 0.001, accept exact `#RRGGBB` only, use white fallback, and emit the
  donor-exact HSL colorize grammar. Disabled effects and inactive gates emit
  nothing.
- Never interpolate caller enable/expression/keyframe/beat/preset fields. The
  accepted focused gate is 147 compiler tests and 14 exact donor-ledger tests;
  no extra native smoke or UI/GPU/model/network/service/process/port/dependency/
  cache/Python/venv/framework was added.

## VME static grain fine-control upgrade, 2026-08-31

- Upgrade only the existing ordered static `grain` compiler branch and
  capability; do not add another effect type, framework, or runtime authority.
- Strength defaults to 1, clamps to 0..2, and is used only for missing/invalid
  noise default `strength*10`. Explicit bounded noise may emit at strength zero.
  Round noise first, then scale by blend opacity clamped to 0..1 and round
  again; nonpositive final amount is inert.
- Temporal/uniform default to 1 and use >=0.5 thresholds in fixed t-then-u
  order; both false falls back to `u`. Seed defaults to 0, clamp/rounds to
  0..999999, and appends only when positive.
- Never accept direct flags, caller enable expressions, beat/keyframe fields,
  or presets as noise grammar. Accepted evidence is 158 compiler tests and 14
  exact donor-ledger tests; no extra native smoke or UI/GPU/model/network/
  service/process/port/dependency/cache/Python/venv/framework was added.

## Truthful recursive read-plane routing, 2026-08-31

- Treat `agent-rocko.default` routing policy `1.9.0` as current. It exposes
  only chat, application-service observation, browser observation, repository
  analysis, repository read tools, and independent review.
- Do not re-advertise recursive self-build, web-research, computer-control,
  creator, or publication execution until durable recursive exact-approval
  resume exists. Their effect-only skills stay dormant and disabled; do not
  disable `repository.tool-inspect`.
- Browser recursive work is observation-only: exact `status` and
  `session.list`. Browser mutation stays on the existing master/API approval
  path. Do not widen role authority, add fallback routing, or duplicate the
  application-service owner.
- Low-level effect tests and qualification runners may use explicit
  non-production policies; never place those former phase names back in the
  production policy merely to simplify a test. Preserve historical
  qualification evidence.
- Machine truth is
  `config/product/harness-library/recursive-phase-dispositions.json`. Accepted
  gates are 21 routing/application/backend tests, three candidate/self-build
  contract tests, three fabric tests, clean targeted Ruff, and validated
  qualification-only policy construction. No service/model/GPU/browser
  process was started.

## VME static sharpen fine-control upgrade, 2026-08-31

- Upgrade only the existing ordered `sharpen` branch and capability; add no
  effect type, framework, renderer, or runtime authority.
- Omitted sharpness uses strength clamped to 0.1..3. Present invalid/nonfinite
  sharpness defaults to 1; strength zero remains active. Kernel defaults to 5
  and clamp/rounds to odd 3..11; chroma clamps to 0..3 and threshold to 0..1.
- Above 0.001, threshold attenuates sharpness by `1-0.45*threshold` and chroma
  by `1-0.70*threshold`. Emit only fixed three-decimal `unsharp`; never accept
  dynamic/keyframe/beat/caller grammar.
- Accepted evidence is 165 compiler tests, 14 exact ledger tests, clean
  Ruff/diff/JSON, and zero survivors. No native smoke or new UI/GPU/model/
  service/process/port/dependency/cache/Python/venv/runtime surface was added.

## VME static cinematic grade parity, 2026-08-31

- Correct only the existing ordered `cinematic` branch/capability.
- Omitted fields use donor formulas `1+.16*strength`,
  `1-.14*strength`, and `-.025*strength`; present invalid/nonfinite
  fields use constants 1.16/0.86/-0.025. Valid overrides remain unscaled and
  strength zero emits neutral grade.
- Emit fixed three-decimal contrast/saturation/brightness grammar. Preserve the
  `.62` production look proof
  `eq=contrast=1.099:saturation=0.913:brightness=-0.015`.
- Keep film-warm/cool, matte, and dynamic/keyframe/beat/caller grammar excluded.
  Accepted evidence is 173 compiler tests and 14 exact ledger tests; no native
  smoke, production rewrite, or runtime surface was added.

## Browser-control portable packaging truth, 2026-08-31

- Keep `tools.browser-control` optional, expensive, default-off, and
  `pending_ar_qualification`; the implemented runtime and local Playwright 1.58
  check do not qualify a portable Linux payload.
- Prefer stock `playwright==1.60.0` with Chromium headless shell only. Camoufox
  is not justified by the current deterministic generic Playwright surface.
  Never invent a revision, URL, tree hash, license record, or executable path.
- Complete only three bounded seams: exact offline CPython 3.14 wheelhouse plus
  optional Ubuntu system lock; exact 1.60 headless-shell tree/license plus
  component-state-owned executable selection; then an AR-owned worker with
  inherited cgroup containment and fresh-rootfs install/update/rollback/
  shutdown qualification.
- Current blockers are missing transitive wheel hashes and 1.60 payload facts,
  no optional Ubuntu system-group activation, cache/range-based backend
  selection, no inherited-cgroup worker, native archive format/member limits,
  and incomplete review-to-builder/guardian/state reconciliation. Do not ship
  or mark the component qualified until every boundary is closed.

## VME static scanlines fine-control parity, 2026-08-31

- Change only the existing ordered `scanlines` compiler branch/capability.
- Strength supplies only the omitted/invalid opacity default. Explicit opacity
  remains unscaled and may emit at strength zero; zero opacity is inert.
- Preserve donor bounds/rounding for spacing, thickness, scroll speed, flicker,
  and RGB split, with fixed three-decimal drawgrid and optional RGBA rgbashift
  sharing the same fixed flicker enable.
- Never accept caller, beat, keyframe, preset, or enable expressions. Accepted
  evidence is 181 compiler tests and 14 exact ledger tests; no native smoke or
  new runtime surface was added.

## VME static blur fine-control parity, 2026-08-31

- Change only the existing ordered `blur` compiler branch/capability.
- Radius defaults to 5, clamps, strength-scales, rounds, and clamps again; zero
  effective radius is inert. Passes clamp/round to 1..3. Preserve fixed donor
  box, Gaussian, and directional grammar.
- Keep zoom/radial explicitly as donor `dblur` aliases: centered values retain
  bounded angle and offsets beyond 0.001 derive a normalized angle.
- Never accept caller, beat, keyframe, preset, or enable grammar; keep separate
  `zoom_blur` and genuine radial/zoom claims excluded. Accepted evidence is 194
  compiler tests and 14 exact ledger tests; no native smoke or runtime surface
  was added.

## Current four-distro port estimate, 2026-08-31 (latest)

- Scope of this estimate is the agreed non-UI Linux AR port: one shared Python,
  one authenticated ingress/API, shared dependencies where qualified, and
  optional expensive engines/packs. It does not count the deliberately
  unstarted visual UI as missing donor backend work.
- TQ harness/server: approximately **92-95%**. Durable orchestration, workers,
  routing, tools, remote services, self-awareness/self-build authorities, and
  truthful recursive read planes are present. Remaining work is chiefly
  optional browser packaging, independently published skill/profile
  activation, and a few owner/approval-dependent tool compositions.
- TTS: approximately **85-90%**. Static planning, all cataloged safe controls,
  jobs, CAS outputs/references, project grouping, postprocessing, API,
  cancellation/recovery/shutdown, and shared resource ownership are bound.
  Remaining breadth is mostly optional engine/weight qualification and the
  features that depend on those packs.
- Omni/Comfy: approximately **78-84%**. Managed instances, workflows,
  submission/status/cancel/recovery, CAS output admission and PNG provenance
  are bound. CAS-native `LoadImage` PNG staging is accepted after 27 API tests,
  52 runtime tests, 2 passing non-launch supervisor tests, 14 exact ledger
  tests, JSON validation, and targeted Ruff; 1 host-symlink-privilege case was
  skipped and 4 unrelated supervisor cases were deselected. Category-aware,
  model-free workflow requirement readiness is also bound; broader optional
  engine/model-pack qualification remains.
- VME: approximately **88-92%**. Project/timeline commands, 22 transitions,
  audio mix/generation, subtitles, persistence, CPU render/export, API,
  cancellation/recovery, and the current direct static-effect tranche are
  bound. Bounded asynchronous render jobs and explicit shutdown ownership are
  now bound as recorded below; remaining non-effect work includes recovery
  drafts and atomic patching.
- Overall four-donor non-UI port: approximately **86-89%**. The shared product
  foundation/API/lifecycle is above 90%; the remaining percentage is real
  donor parity, optional portable-Linux packaging/qualification, and final
  cross-distro integration—not four separate runtimes being stacked together.

## CAS-native Comfy PNG-input acceptance, 2026-08-31

- `comfy.workflows` submission may bind only path-free immutable product-CAS
  PNG artifacts to exact `LoadImage.image` selectors. Hash, size, media type,
  bounded PNG structure, graph target, and live generation are verified before
  pins and atomic digest-named per-operation staging beneath the exact real
  input root. No caller path or private path is accepted or returned.
- Exact replay neither stages nor submits twice. Definite rejection cleans only
  operation-owned staging and pins; ambiguous submit retains both. Existing
  durable terminal/restart cleanup covers completion, failure, cancellation,
  and generation change without deleting shared/CAS data.
- Accepted gates are 27 API tests, 52 runtime tests, 2 passing non-launch
  supervisor tests with 1 host-symlink-privilege skip and 4 deselections, and
  14 exact ledger tests; JSON validation and targeted Ruff are clean. No Comfy
  process, model/GPU work, network, service, port, dependency, or UI was added.

## Category-aware Comfy requirement readiness, 2026-08-31

- Preserve the existing flat `model_references` field. Add only a bounded
  canonical projection over direct inputs of an already validated API graph,
  using the donor's 19 fixed category mappings, numeric-suffix handling, and
  explicit class-sensitive exceptions. Do not restore recursive generic
  walking or live-schema category inference.
- Static analysis is effect-free. Report only safe relative category/name and
  selector facts plus explicit unclassified weight-looking inputs; unknown
  non-weight custom fields remain outside claims.
- Live analysis uses one selected ready instance, one `object_info` read, and
  one `models(category)` read per distinct recognized category. Compare safe
  relative names case-insensitively while retaining exact bounded display
  names. Missing, ambiguous, unclassified, or missing-node truth must keep
  `execution_ready` false.
- Accepted evidence is 83 focused API/runtime tests, 2 exact Comfy ledger
  checks, JSON validation, and targeted Ruff. No path/URL exposure, filesystem
  scan, installer, model load, process, service, port, dependency, GPU work, or
  UI was added.

## Mandatory pre-UI conversation checkpoint, 2026-08-31

- Continue non-UI donor porting, packaging, lifecycle, API, resource, and
  integration work.
- Before changing any UI code, HTML/CSS/JavaScript, visual asset, layout,
  navigation, dashboard, or donor UI integration, stop and talk with the user.
- Do not interpret backend readiness as permission to begin UI work. The user
  must have the requested planning conversation first.

## Donor-control preservation and humane UI reconstruction, 2026-08-31

- Treat the four donor interfaces as rigorously exercised sources of control
  completeness and practical organization. They are not assumed perfect, but
  their elements, inputs, defaults, conditional behavior, and workflows have
  high user confidence and must not be casually removed, shortened, merged
  beyond recognition, or declared unnecessary during AR reconstruction.
- The donor layouts are not immutable. Agent Rocko must break down and
  redistribute their dense pages into the cleaner task-oriented AR navigation
  when that improves comprehension. "Flatten" means remove historical app
  seams and duplicate authorities; it does not mean flatten specialist depth
  into a shallow generic form.
- Preserve every qualified control through an exact transfer record. Ordinary
  users see the smallest understandable task path first; relevant controls
  appear contextually; Advanced and Expert layers retain the complete engine-
  specific surface. Search, clear grouping, readable summaries, sensible
  defaults, and direct navigation must make the full depth discoverable without
  confronting a new user with every field at startup.
- Put explicit UI-design judgment into the reconstruction. The acceptance bar
  is not merely that every field exists somewhere: users must understand what
  it does, why it is currently relevant, where its result goes, and how to
  return to it. Do not preserve donor page boundaries when a clearer AR task
  flow is possible, and do not lose donor behavior while changing those
  boundaries.
- Omni's unused direct Chat page must not become another hidden singleton chat
  authority. If the user deliberately opens/starts that agentic experience, AR
  creates or resumes an explicit creator sub-orchestrator capsule with the
  normal Chat/Canvas/Process/Team/Context/Artifacts/Evidence/Manage ownership,
  permissions, lifecycle, and cleanup. Pure direct-model testing remains in
  Models Playground.
- Every media artifact must resolve through one stable AR artifact identity and
  be reachable, subject to permission and supported rendering, from the owning
  orchestrator Canvas, the global Media Library, and the Linux Video Editor.
  Those views must not create competing copies or ownership records.
- Canvas is intended as a universal work surface. It must support safe renderers
  for every qualified media type, ordinary files and documents, code/text and
  structured records, plus real interactive webpages/browser sessions used for
  browser and web-automation work. Interactive web content must use an AR-owned,
  permission-scoped browser/session boundary with explicit identity, lifecycle,
  navigation, automation, evidence, and cleanup rather than an unsafe arbitrary
  iframe or a second browser authority. Unknown file types retain a safe,
  understandable fallback instead of disappearing.
- Visual quality is a product requirement. AR should feel beautiful, calm, and
  inviting while remaining information-dense on demand. Text must be comfortably
  readable; important labels and controls may not rely on tiny type, low
  contrast, hidden hover-only treatment, or color alone. Theme, typography,
  spacing, hierarchy, responsive behavior, focus, motion, and visualization
  choices require deliberate visual review rather than inheriting donor values
  without examination.
- The current donor-like theme is a good baseline, not the final ceiling. Keep
  the planned selectable semantic themes and improve the shared visual system
  from the AR foundation rather than layering cosmetic patches over four donor
  styles.
- Before implementation, use the four source audits and exact migration ledger
  to make a control-to-workspace reconstruction map and review high-risk
  wireframes. The mandatory pre-UI conversation remains active until the user
  explicitly authorizes the resulting UI tranche.

## Expanded themes and AR-owned Playwright UI qualification, 2026-08-31

- Agent Rocko may ship many more visual themes than the initial Midnight, Mono,
  Daylight, and High Contrast proof set. Additional themes must remain bounded
  data over the one semantic token/component system, not separate CSS
  architectures, dependency graphs, services, update daemons, ports, Python
  environments, or copies of the UI.
- Organize a large theme catalog so it remains easy to preview and choose.
  Every shipped or imported theme must pass readability, contrast, focus,
  semantic-state, chart-palette, reduced-effects, responsive, and fallback
  validation. A visually ambitious theme may change palette, typography from
  approved bundled families, density, shape, elevation, transparency, motion,
  and data palette without hiding controls or changing capability semantics.
- Use Agent Rocko's product browser-control capability while implementing later
  authorized UI tranches. It should open the real served app, navigate routes,
  inspect semantic elements and current values, click/fill/select controls,
  exercise keyboard and responsive behavior, capture screenshots as product
  artifacts, and verify cleanup/Stop. Do not rely only on static source checks
  for visual or interaction acceptance.
- Current source contains the production-composed `browser.control` application
  service with bounded `status`, session open/list/close, navigation, semantic
  snapshot, confirmed interaction, and screenshot actions. The current Windows
  development host truth check detects Playwright 1.58.0 and a verified Chromium
  executable without launching a browser.
- Preserve the distinction between local development availability and shipped
  portable-product qualification. `tools.browser-control` remains optional,
  expensive, default-off, and pending exact Playwright 1.60 Linux wheel/browser
  payload, component-owned executable, inherited-cgroup worker, and fresh-rootfs
  lifecycle qualification. Do not claim the portable distro already contains
  that final payload merely because the local AR adapter is callable.
- Product browser control is the preferred AR-owned interaction path for UI
  build verification. The retained `tests/browser` Playwright runners remain
  useful qualification drivers, but they do not replace the product capability
  or justify a second browser authority.

## VME static vignette fine-control parity, 2026-08-31

- Change only the existing ordered static `vignette` compiler branch.
- Preserve donor mode/center/intensity bounds, omitted-angle formulas, the
  distinct 0.8 invalid-angle fallback, unscaled valid angle, and exact
  three-decimal vignette grammar.
- Keep color mix strength-independent with exact-hex/black-fallback HSL;
  strength zero may emit colorize alone and both inactive gates emit nothing.
- Never accept caller, beat, keyframe, preset, or enable grammar; leave the
  fixed manual-beat path unchanged. Accepted evidence is 206 compiler tests
  and 14 exact ledger tests; no native smoke or runtime surface was added.

## VME static saturate parity, 2026-08-31

- Omitted saturation uses bounded `1 + strength`; present invalid/nonfinite
  uses constant 2; valid 0..4 values remain unscaled. Strength zero is active.
- Emit only fixed three-decimal static grammar; reject caller dynamics and
  leave manual-beat saturation unchanged. Accepted evidence is 216 compiler
  and 14 ledger tests; no native smoke or runtime surface was added.

## VME static temperature parity, 2026-08-31

- Omitted `temperature_shift` uses bounded `strength - 1`; present invalid/
  nonfinite shift and tint use zero; valid -1..1 values remain unscaled.
  Strength zero is active.
- Emit only the donor's fixed three-decimal four-channel `colorbalance`
  grammar. Reject caller dynamics and preserve all existing manual-beat paths.
  Accepted evidence is 226 compiler and 14 exact ledger tests; no native
  smoke, process, service, dependency, GPU/model, or UI work was added.
- The mandatory pre-UI conversation checkpoint above remains in force.

## VME static brightness/contrast parity, 2026-08-31

- Omitted brightness/contrast use the donor's bounded strength formulas;
  present invalid/nonfinite fields use 0/1; valid bounded values stay unscaled.
  Strength zero remains active.
- Emit only fixed three-decimal static `eq` grammar. Reject caller dynamics and
  leave the separately qualified manual-beat path unchanged. Accepted evidence
  is 236 compiler and 14 exact ledger tests; no native smoke, process, service,
  dependency, GPU/model, or UI work was added.
- The mandatory pre-UI conversation checkpoint remains in force.

## Omni Audio Lab ranked-generation acceptance, 2026-08-31

- Keep `generate_ranked` application-composed through existing `generate` and
  `clap_score` calls; direct private `generate_ranked` remains rejected.
- One bounded exclusive worker session owns state, one-to-sixteen serial
  generations, immediate CAS import, and serial scoring. One decreasing
  deadline includes session acquisition, state, cancel-clear, and all rounds.
- Commit ranked cancellation durably before abort, publish exact active
  invocation identity before cancel-clear, and recheck cancellation before the
  private effect. Late progress may preserve new partial artifacts but must
  retain `stage=cancelled` and `cancelled=true`.
- Replay/recovery never reruns an uncertain call. Public results, durable
  documents, SQLite bytes, and debug logs remain prompt/path/base64/URL free.
  Accepted combined evidence includes 161 Omni/TTS/ledger tests plus the
  focused ranked/private gates and targeted Ruff. No model/GPU/UI work ran.

## TTS saved-voice transcription acceptance, 2026-08-31

- Bind the retained saved-voice transcription behavior only as
  `tts.manage` action `voice_transcribe` over the existing shared ingress and
  fixed private gateway route.
- Validate one safe filename segment and canonical Whisper size/task controls
  before reservation. Exact replay calls once; input drift conflicts; 4xx is
  rejected; timeout/5xx is indeterminate and never automatically retried.
- Sanitize the returned transcript projection and expose no private path.
  Reuse the existing optional Whisper worker/model qualification; add no port,
  service, queue, dependency, Python/venv, GPU test, or UI.

## Dormant reviewed-Git publication hardening, 2026-08-31

- Keep publication production-disabled and recursively unrouted.
- The dormant exact-plan executor now owns one bounded cross-process
  repository transaction lock and writes a bounded atomic verified-commit
  receipt before push. Push must reject absent, malformed, tampered,
  wrong-context, or wrong-HEAD receipts before native push.
- A cancellation observed only after a backend handler returned must preserve
  completed-effect truth; cancellation before start remains fail-closed.
- Do not activate publication until the user/operator explicitly decides the
  outbound network-send budget, credential owner, independent-review identity
  rule, and production catalog/routing injection. No network or push occurred.
- The mandatory pre-UI conversation checkpoint remains in force.

## Bounded asynchronous VME render ownership, 2026-08-31

- Keep `vme.render` on one fixed CPU worker with exactly three queued slots and
  four admitted operations total. Reserve durably before enqueue and return the
  queued projection immediately. Do not add another service, port, framework,
  history store, GPU owner, Python, or environment.
- Keep schema version 1 and the existing durable state vocabulary. The only
  additive execution phases are `admitting`, `queued`, `running`,
  `recovery_required`, `recovery_queued`, `recovering`, and terminal phases.
  Exact replay must not enqueue twice; fresh over-capacity work must be durably
  failed and exposed as HTTP 429.
- Do not retain request cancellation or its deadline after successful
  admission. Queued cancellation must remove the queue item without native/CAS
  work; running cancellation must signal only the exact owned event.
- Never rerender automatically during restart. Cancel abandoned pre-execution
  work, move interrupted work to `recovery_required`, and recover only from a
  preserved temporary output.
- The VME render shutdown participant must close admission, durably close
  queued work, signal running work, join within its fixed bound, execute before
  creative-resource/final containment, and fail closed unless there are zero
  survivors across the deque, queued map, active map, and worker.
- Accepted evidence is 19 focused runtime tests, 2 canonical CLI composition
  tests, 1 exact API-manifest/schema test, clean targeted Ruff, successful
  Python compilation and JSON parsing, and zero test-owned worker survivors.
  No native FFmpeg, service, browser, model/GPU, dependency, port, or UI work
  was launched or added. The mandatory pre-UI conversation checkpoint remains
  in force.

## VME bounded static chromatic-aberration transfer, 2026-08-31

- Preserve donor offset/strength rounding, angle and per-channel scale bounds,
  wrap/smear edge selection, fixed integer RGBA `rgbashift`, and bounded
  compiler-owned jitter gating. Zero effective shift remains inert.
- Do not accept GEQ/keyframe/beat/preset/caller-expression or other dynamic
  controls, and do not claim any broader preset. Accepted evidence is 13
  focused compiler and 14 exact ledger tests; no native smoke, process,
  service, dependency, GPU/model, port, or UI work was added.
- The mandatory pre-UI conversation checkpoint remains in force.

## VME generated/mixed beat-source truth checkpoint, 2026-08-31

- Donor `generated` has no render resolver. Donor `mix` and multi-clip
  `audio_track` select only the first clip in timeline list order, while an
  empty source silently becomes a zero envelope. Do not directly port or claim
  those behaviors.
- Keep `generated`, `mix`, and zero- or multi-clip `audio_track` fail-closed.
  Generated TTS, Omni, and VME audio already works through qualified
  `audio_clip` or an exactly-one-concrete-clip `audio_track` in the shared CAS.
- A real mix analyzer is later staged audio-only CAS materialization with exact
  lineage, H2 admission, cancellation, recovery, shutdown, and cleanup
  ownership. It is not required before UI, and the mandatory pre-UI
  conversation checkpoint remains in force.

## VME static matte grade parity, 2026-08-31

- Preserve donor strength-derived omitted contrast/saturation/brightness
  formulas, present-invalid constants 0.9/0.92/0.04, unscaled bounded
  overrides, and fixed three-decimal `eq` grammar. Strength zero is active
  and neutral.
- Named preset values are only a test vector. Do not add film-warm/cool,
  dynamics, keyframes, beats, preset registries, or caller grammar. Accepted
  evidence is 7 focused compiler and 15 exact ledger tests; no native smoke,
  process, service, dependency, GPU/model, port, UI, or runtime surface was
  added.
- The mandatory pre-UI conversation checkpoint remains in force.

## Four-distro behavioral completeness and UI-readiness correction, 2026-08-31

- Read `docs/reports/ui/2026-08-31-AR-FOUR-DISTRO-BEHAVIORAL-COMPLETENESS-AND-PRE-UI-AUDIT.md`
  before making any donor-completeness or UI-readiness claim.
- Broad UI implementation is frozen. Existing shell/foundation views remain;
  design discussion, inventories, and wire mapping may continue.
- Do not treat the current TQ 92--95%, TTS 85--90%, Omni/Comfy 78--84%, VME
  88--92%, or overall 86--89% source/control estimates as whole behavioral,
  installed-engine, prompt/skill, or current-portable completion.
- TQ preservation is exact but inactive: 59 profile prompts, 18 maintained
  skills, 33 curated skills, and 239 tool sources are not bulk production-
  routed. The 2026-08-31 production specialist closure advanced the current
  policy to 16 roles, 19 skills, and 13 deterministic phases, with 34 exact
  read-only specialist projections. This does not make the full donor corpus
  executable or routed.
- The 2026-08-31 bounded preservation tranche closed the named creative-asset
  loss gap: the TTS six-file skill package, Omni six skill packages / 22 files,
  and Linux VME nine AI prompt files are byte-exact in the singular donor
  archive with exactly-once `preserved_unbound` dispositions. Skill import,
  helper execution, prompt activation, and production routing remain disabled;
  this is preservation, not adapted behavior. Continue to exclude Windows VME.
- Current optional installability is not donor-runtime parity: TTS is 0/20
  installable lock entries, Omni/Comfy is 0/7 qualified installable units, and
  VME has one of six dependency entries qualified exact.
- The current source API is 50 capabilities / 51 paths, while the latest
  qualified portable is still the August 29 40/40 generation. Current source
  needs a new independently qualified portable envelope.
- The focused audit gate passed 55 tests and failed the strict VME optional-
  dependency evidence test. Two records are stale after source advancement:
  `vme_render_runtime.py` and `tts_application_services.py`. Review and
  regenerate them; do not update hashes blindly.
- Before UI authorization, close the remaining bounded exit gate in the audit:
  complete four-donor behavior dispositions, bind
  required specialist behavior, settle recursive effect approval ownership,
  connect immutable skills/memory/required external protocols, complete honest
  optional-rootfs lifecycle contracts, repair evidence, qualify current Linux,
  and make only the first exact control-transfer slice `mount_ready`.

## UI discussion compaction-preservation correction, 2026-08-31

- Read `docs/reports/history/2026-08-31-AR-UI-DISCUSSION-COMPACTION-HANDOFF.md` completely before
  discussing, designing, or changing future UI work. It preserves the current
  design conversation but does not authorize UI implementation.
- Preserve the six-depth presentation model from ambient state through a
  detached live view, together with global search, command palette,
  breadcrumbs, predictable back behavior, keyboard navigation, and obvious
  close/collapse/expand/detach actions. Saved layouts rearrange one product;
  they never change capability or permission.
- The canonical browser workspace key is exact capsule ID, canonical
  orchestrator session ID, nullable operation ID, and nullable project ID.
- Current transfer-ledger truth is 37 donor surfaces and 15 narrow control
  records: eight `implemented`, seven `qualified`, and zero whole surfaces
  `mount_ready`.
- Keep the current mounted Work and Operations routes explicitly read-only;
  visual resemblance never grants donor mutation authority. Current durable
  Settings owns only Welcome visibility, theme, density, and motion, not full
  donor-settings parity.
- Before Media mounts, deliberately grant and qualify `artifacts:read` and
  close the current full-blob-verification-per-Range-request performance gate
  with a bounded integrity-reuse design or an equally explicit safe
  alternative.
- Rocko Midnight is the current source default, not a final visual decision.
  Preserve the open dynamic-palette, font, per-workspace/global density,
  transparency/blur/gradient, motion, and theme-catalog choices. Final fonts
  must be small licensed bundled assets with safe fallbacks.
- For later authorized UI qualification, preserve the distinction between
  development-host Playwright 1.58.0 and the pending exact Linux Playwright
  1.60/browser payload. Exercise desktop/mobile, keyboard/assistive behavior,
  focus, reduced motion/high contrast, repeated switching, long sessions,
  large libraries, multi-window behavior, Stop, cleanup, and zero survivors.
- Preserve the current lean browser-native packaged HTML/CSS/JavaScript
  topology. Any later shared UI/visualization build dependency must be pinned,
  licensed, justified, broadly reused, and compiled to static assets rather
  than becoming a portable Node runtime or one library stack per dashboard.

## UI conversation compaction preservation, 2026-08-31

- Read `docs/reports/history/2026-08-31-AR-UI-DISCUSSION-COMPACTION-HANDOFF.md` completely after
  any context compaction or in any new chat before discussing or changing UI.
- That handoff preserves the complete settled conversation: one-product
  framing, navigation, Welcome, master/sub-orchestrator workspaces, donor
  control redistribution, Models/Create/Media/Projects/Operations/Settings,
  universal Canvas, embedded/detached Linux VME, Omni creator-chat ownership,
  shadow dashboards, themes, visualizations, accessibility, client resource
  rules, Playwright qualification, mounted/unmounted truth, resume gates, and
  open design choices.
- Saving the design does not authorize implementation. Continue the non-UI
  readiness work first, then stop and talk to the user before the first UI
  tranche.
# 2026-08-31 protocol and memory composition correction

- MCP and ACP must be normal installed AR stdio entrypoints over canonical
  authorities, not extra public listeners or separate application stacks.
- ACP provider children must be exact bridge-owned processes and must be
  stopped and verified on every exit without shutting down unrelated AR work.
- Verified context checkpoints must be a normal authorized orchestrator
  action, use the canonical event/artifact authorities, expose content-free
  receipts, and replay or conflict deterministically.
- The default model runtime must restore only hash-verified checkpoint context
  plus its canonical tail.

# 2026-08-31 routing-policy upgrade correction

- Never silently rewrite a persisted capsule session when the installed
  system/role/skill routing policy changes.
- `orchestrators.read?action=routing` must report the exact persisted/current
  policy hashes and any paused or receipt-indeterminate blockers without
  changing state.
- `orchestrators.manage?action=routing_rebind` is the explicit migration
  boundary. It must hold the session execution lease, require the exact prior
  policy hash and command identity, preserve the complete event history, and
  refuse active, paused, indeterminate, stale, or system-policy-mismatched
  sessions.
- Exact replay returns the original rebind receipt. A changed or stale command
  conflicts. Automatic startup migration remains forbidden.

## Post-specialist integration closure, 2026-08-31

- Read `docs/reports/harness/2026-08-31-AR-POST-SPECIALIST-INTEGRATION-CLOSURE.md` before changing
  specialist routing, inference-team planning/adoption, ACP/MCP harness
  composition, or persisted-session routing status/rebind.
- Current rebind truth includes exact-session operation-stream discovery,
  sorted multi-stream lease acquisition, stream-identified blockers,
  monotonic session/operation observations, reverse-order cleanup, and exact
  replay before operation-lease contention. Historical inference-team routing
  receipts report drift but remain loadable and releasable; new applies must
  still match the exact active composed policy.
- This closure does not authorize UI work, generic `run_skill`, specialist
  mutation authority, automatic session migration, donor-skill bulk
  activation, or a whole-product readiness claim.

# 2026-08-31 optional immutable-rootfs lifecycle correction

- Read `docs/reports/runtime/2026-08-31-AR-OPTIONAL-ROOTFS-LIFECYCLE-CLOSURE.md` before changing
  optional Python-component installation or portable replacement behavior.
- Optional Python components are installed only through an approved exact
  immutable-rootfs request, the fixed portable builder, independent
  qualification, a distinct installed-product replacement approval, and the
  native guardian. Never mutate the running shared Python or accept caller
  command text.
- Keep build request and graph receipt evidence under
  `/usr/local/share/agent-rocko`; preserved `/var/lib` state is not immutable
  generation evidence.
- Do not reconcile optional-component state until native/running build IDs,
  the build-keyed qualified record, exact immutable file hashes, current
  locks, direct CPython 3.14.7/no venv, and the exact runtime package graph all
  agree. A lifecycle marker with missing evidence must fail closed; no marker
  must preserve legacy/base behavior.
- A qualified empty-group rebuild is the lean reversal. Guardian rollback to a
  previous qualified build restores that build's exact projection through the
  same proof path. The native guardian remains the sole switch, health,
  rollback, restart-limit, and safe-mode owner.

## Final pre-UI creative-donor integration audit, 2026-08-31

- Read `docs/reports/creative/2026-08-31-AR-FINAL-CREATIVE-DONOR-INTEGRATION-AUDIT.md` before making
  a creative-donor completeness, installability, or UI-readiness claim.
- All 185 selected authoritative Linux TTS, Omni/Comfy, and VME donor files
  currently match the inert archive exactly; Windows VME remains excluded.
  Every retained file has exactly one non-executing disposition.
- The current production composition has 13 authenticated creative
  capabilities under the single AR application registry and public ingress.
  The final focused audit found no missing creative binding, duplicate public
  listener, ownership leak, or shutdown-order defect.
- Do not confuse control/source reachability with installed runtime parity.
  TTS remains 0/20 installable engine locks, Omni/Comfy remains zero qualified
  installable locks with seven pending candidates, and VME has only one of six
  optional dependency records qualified exact. The Comfy custom-node payload
  and broader VME behavior remain preserved-unbound.
- The earlier note that strict creative evidence was still failing is
  superseded: the legitimate `packaging/linux/setup.sh` rootfs-seam change is
  now exact in the VME dependency ledger, all repository-relative transfer
  references resolve to real archived files, and the focused audit passed 71
  tests plus targeted Ruff.
- This does not qualify a fresh current-source portable, activate donor
  installers/skills/prompts, authorize UI work, or establish whole-product
  `10/10` completeness. Stop for the required user conversation before any
  further UI implementation.

## No premature clean-room rebuilds and UI authorization, 2026-08-31

- Never begin a full portable clean-room rebuild merely because ordinary AR
  source changed, especially immediately before a major UI implementation
  phase that will make the image stale again. This is the second explicit user
  correction after costly overengineering; treat it as a permanent operating
  rule.
- Recompile CPython, reinstall the complete dependency graph, and reconstruct
  from the Ubuntu base only when the base image, Python, system packages,
  dependency locks, or an actual stable release milestone requires that proof.
  Do not confuse exact current-source identity with a requirement to rebuild
  every unchanged runtime byte from zero.
- During active UI development, keep the existing qualified portable as the
  working recovery baseline and work against current source. Package and
  qualify a new immutable generation after a stable UI milestone. If a small
  source-only release is explicitly needed sooner, derive it from a qualified
  immutable base through a bounded, provenance-recorded update rather than an
  automatic clean-room CPython rebuild.
- The user explicitly authorized UI implementation with the instruction to
  pull all UI records and start it. The earlier UI freeze and portable-first
  resume requirement are superseded. Continue to preserve exact donor controls,
  one AR authority per concern, resource ownership, and the mandatory
  no-overengineering/no-voodoo rules.
- Do not create a goal unless the user explicitly requests one.

## Native live UI and model/creative qualification checkpoint, 2026-09-03

- Read `docs/qualification/2026-09-03-native-live-ui-qualification.md` before
  repeating or reporting live UI, Grok-role, exact Qwen, creative-flow, or
  resource qualification.
- Current UI source passes 225/225 tests. Actual native WebView2 coverage passed
  53/53 routes, all nine themes, 42 safe representative controls, rapid route
  churn, and 109 requests with no bad response or unexpected diagnostic.
- Grok is the only external CLI used in this qualification: chat/master/sub and
  worker use `grok-4.6`; reviewer uses `grok-4.5`. Codex was not used and no
  goal was created.
- Exact Qwen3.8 27B Q4 was downloaded, reviewed, loaded at capacity five, and
  directly inferred through the native product. The currently qualified
  llama.cpp b10621 component is CPU-only. The user has cleared both detected
  GPUs, but GPU authorization does not qualify the stale donor CUDA build.
  Qualify an exact current GPU llama.cpp component before claiming GPU Qwen.
- Interactive route release now recovers a large worker that crosses the first
  stop-verification window by using the existing exact shutdown fallback. The
  reconciled Qwen route is stopped, unpublished, has zero processes and no
  private listener, and carries no failure code. The focused fleet gate is
  11/11 with Ruff and Python compile clean.
- Unified development-distro media dependencies enabled the real native VME
  path without a venv. All 51 styles and exact numeric ranges were checked; one
  exact WAV flowed through Library, Player, Canvas preview, and Video Editor.
  Content-addressed artifact reuse and cold catalog initialization races were
  repaired; focused VME UI tests pass 11/11.
- TTS, Omni/Comfy engines, and their model packs remain pending exact AR
  optional-component qualification. Their UI contracts are covered, but do not
  describe them as installed or execute unqualified donor payloads.
- For live native development testing, launch `AgentRocko.exe --gui`. Pass the
  already-Linux Grok paths through `WSLENV` without `/p`. Do not probe the GUI
  host with generic `--help` or `--status`; those are forwarded product
  arguments and can create another instance.
- Continue tracking exact AR PIDs, listeners, leases, process bindings, and
  cgroup membership. Native Stop Everything must finish with no survivors.
- The final 2026-09-03 native Stop Everything check completed HTTP 200 across
  13 participants with zero leases, bindings, workers, processes, and cgroup
  survivors. Guardian exit was clean. Final cleanup left no AR process, no
  10190/9229/18500 listener, no running WSL distro, and no `vmmem`.

## Provider, context, compaction, and tool-budget qualification, 2026-09-03

- The user authorized Codex CLI and OpenRouter for the remaining live UI and
  orchestrator qualification. TQ's saved OpenRouter credential may be migrated
  into AR, but its value must never appear in source, commands, logs, evidence,
  screenshots, UI responses, or documentation. AR must own its encrypted
  provider credential state and routes must resolve only a bounded credential
  reference.
- Provider qualification must account for real differences in context windows,
  output limits, compaction, and tool ownership. Codex and Grok CLI transports
  retain their native tools and native compaction; AR does not emulate or
  duplicate those internals.
- AR-owned OpenAI-compatible and local-model routes use AR's tool catalog,
  context projection, compaction, and paging. A local model configured at 32K
  or 64K context may be replicated for concurrent sequences on limited VRAM;
  tool schemas must therefore be selected or paged dynamically so all tools
  remain discoverable without injecting the full catalog into every prompt.
- Tool floors required for the active role/skill and enough reserved final
  response space must survive context reduction. Qualification must cover the
  selected route's declared context, concurrent sequence capacity, prompt/tool
  budget, compaction behavior, and recovery without assuming hosted-model
  context sizes.
- Verify that TQ's already-developed behavior was transferred before adding a
  replacement. Keep the work bounded to required port/fix/test gaps; do not
  launch an open-ended model matrix or redesign the harness during UI testing.
- During this provider pass, verify the Codex and Grok CLI update lifecycle as
  well as inference. Startup must perform a bounded current-version check and
  make available updates visible in AR. Never silently replace an app-local
  executable during ordinary startup: installation/update remains an explicit,
  observable, cancellable component operation so an interrupted update cannot
  corrupt the portable distro.

## Harness core closure directive, 2026-09-04

- The user directed: **bring the AR harness check to 10/10**. Treat this as a
  bounded implementation instruction to close real native harness gaps, not as
  permission to inflate scores, restore unsafe donor aliases, run a neutral
  competitor campaign, install unrelated optional creator packs, or return to
  UI work.
- The 21 critical TQ semantic requirements now have zero unresolved decisions:
  19 are production-composed or conditionally composed, `run_skill` remains an
  intentional rejection, and generic `workspace_branch` remains intentionally
  retired in favor of immutable AR workspace experiments. Rejection and
  retirement are reviewed design outcomes, not missing implementation.
- Fleet status must name the global scheduler as the only queue owner. H2 is
  immediate admission and the private-worker registry is occupancy/lifecycle
  state; neither may be described as a hidden queue.
- Managed workspace checkpoints, exact comparisons, promotion candidates, and
  independent reviews are first-party AR application services. They never apply
  a reviewed candidate implicitly.
- Managed Git publication is production-composed only in a real Git worktree
  with an available Git executable, a credential-free configured remote, an
  independently approved exact workspace candidate, a separately reviewed
  publication plan, and exact mediated approval for commit/push/verify.
- Qualified Agent Skills activation is now a durable reviewed route authority.
  Only prompt-only H5 publications are accepted in this tranche; the preparer
  cannot review the route, changes take effect on the next harness start,
  rollback makes the route ineffective, retries return the original receipt,
  and generic skill execution remains unavailable.
- AR-owned/local/OpenAI-compatible providers retain dynamic context-sized tool
  paging and final-answer reservation. Codex and Grok CLI routes retain their
  own native tool and compaction behavior. Do not build another paging or
  compaction system.
- The 10/10 result applies to the reviewed AR production harness core and
  critical-semantic closure. It does not claim exact execution of all 349 donor
  aliases, installed optional connector/creator breadth, GPU qualification, or
  measured superiority over changing outside projects.
- No goal was created. No model, GPU, optional engine, browser, portable rebuild,
  or UI work was started for this closure. Validation remains targeted and all
  test processes must be gone at handoff.

## Creative donor audit remediation directive, 2026-09-04

- The user directed Agent Rocko to address the TTS, Omni, and VME side-audit
  findings fully by the primary builder's recommendations.
- Correct factual defects immediately, then give every remaining donor family
  an explicit composed, conditionally composed, superseded, rejected, retired,
  or qualification-pending outcome. Do not inflate preservation into runtime
  completion.
- Keep every retained model engine optional. A first install may offer the user
  expensive builds and downloads, but must not start them automatically.
- Share the one direct CPython 3.14 dependency graph wherever exact
  compatibility permits. Never create a venv or compatibility environment
  silently; an unavoidable exception requires an explicit reviewed reason and
  remains optional.
- Do not fake component locks, licenses, SBOMs, model hashes, weighted results,
  or compatibility. A truthful pending optional runtime is preferable to a
  precarious install that mutates the live product.
- The clean donor sources remain read-only evidence. Do not restore their
  ports, launchers, schedulers, Python installations, or shutdown owners.
- The Windows VME product remains out of scope; only the useful Linux VME
  donor behavior is adapted into AR.
- Keep testing narrow and adaptation-focused. Do not launch an all-engine test
  marathon merely to improve a score.
- Current remediation truth is recorded in
  `docs/reports/creative/2026-09-04-AR-CREATIVE-DONOR-AUDIT-REMEDIATION.md`.

## Competitive harness scope clarification, 2026-09-04

- The narrowed principal outside harnesses Agent Rocko is intended to study,
  adapt, and improve upon are:
  - Hermes Agent: `NousResearch/hermes-agent`;
  - pi: `earendil-works/pi`, with `badlogic/pi-mono` as its documented lineage;
  - Prime Agent: `PrimeIntellect-ai/prime-agent`.
- TQ is AR's local donor baseline, not an outside competitor.
- OpenHands, OpenCode, goose, Cline, Aider, Agent Zero, Qwen Code, Continue,
  and Open Interpreter are secondary idea and workflow donors.
- `eleurent/rl-agents` is an offline planning, search, and budget-policy research
  input. It is not an end-user harness or a production runtime dependency.
- The broader maintained watchlist also includes projects such as OpenClaw,
  Codex CLI, and Gemini CLI, but it must not be confused with the narrowed
  three-project principal architecture target.
- “Beat” requires neutral equivalent-task evidence. Feature assimilation alone
  is not proof of superiority.

## Harness intelligence 10/10 qualification directive, 2026-09-04

- Bring the reviewed self-awareness/self-building, benchmarked-learning, and
  native conversation-compaction/dynamic-tool-visibility systems as close to
  production 10/10 as can be truthfully implemented and demonstrated.
- Exercise multiple real conversations across every AI source that is actually
  configured and available to Agent Rocko. An unavailable or uncredentialed
  route must be reported honestly rather than simulated.
- Provider qualification must cover route identity, system/role/skill
  selection, tool visibility and paging, context/compaction behavior, durable
  conversation continuity, cancellation/recovery where applicable, and
  secret-safe evidence.
- Codex and Grok CLI retain their native tools and native compaction. AR must
  not inject or emulate its own tool protocol inside those CLI harnesses.
- AR-owned, local, and OpenAI-compatible routes use AR's context authority,
  final-answer reservation, role/skill tool floors, and dynamic tool paging.
- Keep the pass bounded: no neutral outside-competitor marathon, no creator
  engine installation, no unrelated UI work, and no repeated test loops merely
  to inflate a score.
- Cap concurrency and observe CPU, RAM, GPU, worker, and process ownership.
  Stop every qualification process AR starts, without touching unrelated work.
- Do not create a goal for this work.

## llama.cpp CPU and accelerator choice clarification, 2026-09-04

- Retain the optional CPU-only upstream llama.cpp package. It is a valid and
  necessary choice for users without a supported GPU; do not replace it merely
  because the development system has NVIDIA GPUs.
- GPU-capable llama.cpp packages must be additional explicit choices. Hardware
  detection may recommend a compatible choice, but must not silently remove or
  overwrite the CPU fallback.
- Keep upstream stock, Buun/TurboQuant/TCQ, Rotor/RotorQuant, and Prism/Bonsai
  runtimes separately selectable because their model-format capabilities are
  not interchangeable.
- Product UI and reports must distinguish cataloged, installed, qualified, and
  accelerator-capable status. A recorded donor pin is not an installed or
  qualified AR runtime.
- Add and qualify the separate CUDA-capable upstream/vanilla llama.cpp option
  now, then test vanilla llama.cpp inference through the native Agent Rocko UI.
- Exercise AR's self-awareness and managed self-building system through that UI
  and have AR perform the change to its own codebase. Inspect and verify the
  exact resulting candidate before promotion. Defer Buun, Rotor, and Prism fork
  work until the vanilla CUDA path has been reviewed.

## Concurrent sub-orchestrator clarification, 2026-09-04

- Either the user or the main/CEO orchestrator may start sub-orchestrators while
  another build or operation is in progress.
- User-started and main-orchestrator-started workers use the same durable,
  scoped model: explicit role, authorities, context, mailbox/work state,
  operation identity, and keyed canvas.
- Concurrency is never permission for unbounded process creation. The global
  resource broker admits, queues, or throttles CPU-, RAM-, GPU-, and
  provider-heavy assignments so parallel work cannot collapse the machine.
- A main orchestrator may delegate only within its current authority and the
  accepted operation plan; it cannot silently expand product or publication
  authority.

## Primary-assistant retirement and succession directive, 2026-09-04

- The completed long-session knowledge transfer is recorded in
  `docs/reports/history/2026-09-04-SENOR-SOL-RETIREMENT-HANDOFF.md`. A successor must read
  `START-HERE-FULL-BUILD.md`, this directives file, and that retirement
  handoff completely before planning or editing.
- The handoff is an orientation and truth-reconciliation authority, not
  permission to start every listed open program. The successor must first
  report comprehension and wait for the user's next scope unless the user also
  explicitly instructs continuation.
- Preserve all standing rules: no goal without an explicit user request, no
  donor mutation, no TQ-led build, no dirty-tree cleanup, no overengineering,
  no precarious voodoo, no implicit expensive work, and exact process/resource
  cleanup.
- The next technical boundary remains user review of the separately qualified
  stock CUDA result and the source-only self-build timestamp/UI truth repair.
  Buun, Rotor, and Prism work must not begin automatically.

> September8 candidate16 IN PROGRESS: Codex directly implements the H04/H10
> saved per-turn activity path. It verifies the exact chat correlation and immutable
> operation/request/owner binding, reads at most16 source events per page, reuses
> canonical tool receipt validation and bounded redaction, and never dispatches,
> indexes history, polls saved turns or downloads result bodies. Preparation remains
> explicitly preparation; CLI-internal actions may lack individual AR receipts.
> The UI uses retained transcript metadata to expose old turns and reads only when
> opened. Closing/switching/disposal abort reads and ignore late responses; errors
> require explicit retry. A caught implementation edge (rerender could retry a
> failed read repeatedly) is fixed and covered. Initial QA retained two test-fixture
> errors, then an outdated API enum expectation; corrected focused14 Windows tests
> pass. Full UI470 passed before the final selection refinement; final frozen UI,
> Linux, contained and native acceptance remain pending. Installed15 stays current.

> September8 native17 FAILED: saved activity used /api/v1/orchestrators with the
> first-party client, producing /api/ui/v1/api/v1/orchestrators and a404. Mock-client
> unit checks missed this integration error; native17-saved-activity.json and
> native17-saved-failure.png retain the failure. No model/tool replay occurred.
> Candidate18 corrects the route to /orchestrators and adds a test through the real
> FirstPartyApplicationClient, including session bootstrap, exact wire path and
> bounded envelope. Native acceptance remains pending. The final Issues only filter
> mismatch was already fixed in17 with a dedicated saved-row test. Startup19 also
> retained transient Unavailable/refused/aborted reads: backend108.886s and interactive
> Ready152.564s, including27.615s orchestration composition. Startup remains open.
