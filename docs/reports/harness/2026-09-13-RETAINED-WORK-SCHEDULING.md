# Retained work: delayed starts and usable child handles

Direct harness work for HOV-01/11/13 in [the master overview](../../../HARNESS-MASTER-OVERVIEW.md).
The [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) remains authoritative.
This report does not certify complete TQ porting or unattended readiness.

## Bounded inbox workflows accepted in source329

Installed **source329 / native197 / guardian171 / routing2.27.0 / discovery19**.
Codex authored the harness directly. This advances A261-02 from one named signal
to consuming successive queued inputs from an explicitly selected sender. It uses
the existing finite workflow series, independent review and original task budget.

- `repeat.inbox` exposes `sender_capsule_id`, distinct `message_types` and
  `after_sequence`. Count is1–8 inputs; interval remains1–21,600 seconds and must
  fit the original time limit. Sequence0 includes eligible queued backlog. Control
  messages, expired inputs, other senders and already consumed inputs do not run.
- Existing sender `send_messages` and owner `read_content` permissions are
  required. Save and Run remain separate. Message content supplies input within
  the immutable assignment; it grants no tool permissions or new task authority.
- Selection is captured in verified immutable workflow evidence before graph
  delivery/acknowledgement. One mailbox execution lease serializes consumers;
  deterministic graph command receipts recover interruption after capture,
  delivery or acknowledgement. Acknowledgement means accepted input, not success.
- Each occurrence carries its exact captured input through worker/reviewer
  context, review and repair reconstruction. Deterministic child IDs and the
  original continuation root retain shared limits. A failed occurrence stops
  further dispatch. Context admission still rejects impossible requests before
  a provider call; captured input remains inspectable if that happens.
- Waiting holds no model/worker lease. The existing bounded dispatcher handles
  arrival, restart, pause and cancellation; no new scheduler or polling thread.
  A paused/passivated owner is not automatically woken. Concurrent graph changes
  retry through existing CAS; changed/consumed input or lost authority blocks
  visibly rather than silently substituting another message.
- Native **Process → New workflow → Repeat → Process inbox messages** exposes
  sender, all8 supported types, sequence, count and interval. Status distinguishes
  waiting, received inputs and reviewed runs, with links to individual results.
  Wide/1000px controls retain selections without horizontal overflow. No toast.

Closed **A324-01**: the operation builder initially omitted inbox context when
reconstructing the canonical plan; it blocked before provider dispatch. The
corrected builder preserves schema3 input through the same integrity checks.
Closed **A328-01**: native screenshots exposed tall stacked checkbox labels and
an unstyled nested fieldset.329 aligns checkbox labels beside their controls,
groups repeat limits into responsive columns and styles/names the inbox group.
Closed **A326-01**: the new catalog initially used unsupported `uniqueItems`.
Supported bounds/descriptions now compile while the strict runtime validator
still rejects duplicates. Two QA-only errors were corrected: worker prompts
intentionally omit the reviewer-only whole-plan field, and an older UI test
assumed exactly one fieldset. Neither required loosening product validation.

Qualification: **51 distinct backend checks,45 UI/client checks,54 unchanged
historical catalogs (discovery1–18)** and compilation of every current capability.
The real H1/H2 worker/reviewer pipeline processed two distinct inputs, preserved
assignments and one shared root, and returned zero residual resources. Checks
cover each capture/ack interruption, competing consumers, pause/restart/cancel,
revoked grants, context rejection, strict API filters and legacy recurrence.
326's42 passing checks were reused;327 ran the remaining9.328 corrected a UI
test locator.329 changes presentation only and reruns45 UI checks. No unrelated provider/cold-start trial repeated.

Installation verified1,176 source and35 native files in30.037s.
Startup/self-model accepted in76.81s; these operational timings are
not a controlled cold-start comparison.328 native control acceptance took
47.345s;329's read-only layout follow-up took13.258s. Main was explicitly rebound once to the installed policy.
One unused QA series was saved and cancelled without dispatch, its sole sender
grant revoked, and two QA handles archived. Other retained bindings/history were
preserved.329 performed no rebind or record mutation; the saved unused328 workflow
was verified unchanged. Checkbox rows are aligned and at most40px at both widths. App ends Ready on Chat, empty draft, no page errors and four resource/
cleanup counts zero. Screenshots were inspected and viewport restored.
The first329 observer compared the complete response, including its intentionally
changing read-time timestamp. Its failed receipt is preserved; the final observer
verified unchanged durable workflow/completion/delivery records and reused the
passed layout proof. This QA correction required no app change or restart.

Evidence: `artifacts/qa/harness-readiness-20260907/checks329-summary.json`,
`linux-preflight324/325/326/327/328/329`, `discovery-delta327.json`,
`install-preflight329.json`, `native329-acceptance.json`, `native328-series.json`, `native329-layout.json`, `native329-final.json`,
`native329-inbox-wide.png` and `native329-inbox-narrow.png`.

**Limits and open work:** this is a finite authorized consumer, not a perpetual
inbox daemon or automatic wake of paused agents. Legacy goal schedules remain
assignment notifications unless an explicitly run inbox workflow consumes them.
Automatic background memory cleanup, semantic ranking, reference-safe reclamation,
retained capsule/stream lifecycle, remaining specialist/project/browser/tool
breadth, current installed build/health/rollback/original-task resume and349-record
behavioral reconciliation remain open. Runtime backup remains separately blocked.
Ratings remain8/10 capability and7/10 unattended; no full-port or10/10 claim.

## Finite recurring workflows accepted in source319

Installed source319 / native197 / guardian171 / routing2.25.0 / discovery17.
A261-02 now includes finite recurring execution; generic inbox consumption remains
open. Codex wrote these harness changes directly. No AR harness self-authoring,
hosted model spending or local model load was used for this slice.

`create_workflow` accepts optional `repeat` with `count` (2–8) and
`interval_seconds` (1–21,600). The native Process editor exposes these under
**New workflow → Repeat**;1 run retains the original single-run request.
The series creates fresh occurrence workflows sequentially, waits for independent
review and verified ownership release, and shares the original task root, budgets
and deadline. The series itself also consumes one workflow reservation. It holds
no model/coordinator resource lease between occurrences and adds no timer thread
or scheduling database. Existing durable dispatch handles restart and capacity.

The delay starts at the previous saved completion. It is an earliest start,
observed through the existing bounded scan (normally five seconds), not a precise
real-time timer or catch-up burst. The total series deadline starts at creation;
delays alone must fit within it. Capacity, work duration, remaining root budget
and the original ancestor deadline can still block completion. There is no fresh
budget per occurrence. Individual results are linked from the series; nested
returns preserve every occurrence's evidence and return to the parent once.

Pause/resume is controlled through the series. Cancellation during work waits for
cleanup; a failed/cancelled occurrence blocks subsequent work. Uncertain dispatch
reuses the same deterministic child and reservation. Existing start-time/inbox
signals can gate the first run without becoming new instructions or permissions.

Closed integration findings: **A314-01** immutable service input normalization;
**A315-01** parent wake after child job retirement/ownership release;
**A317-01** strict UI request contract and bounded response identities/counts;
**A318-01** series-owned pause/resume and terminal task-list summaries.
The initial UI diagnosis as an incomplete fixture was insufficient: the recorded
failure identified the real governance-client contract gap, which318 repaired.

Qualification: **38 distinct backend checks**,116 UI/client
checks and48 unchanged legacy catalog identities across discovery1–16. Checks use
the real H1/H2/workflow/independent-review authorities with deterministic provider
fixtures, including nested return, restart, interruption, active cancellation,
budget exhaustion and original deadline. The retained failing314–317 campaign
receipts are superseded only by the corresponding passing paths, not deleted.
No unrelated provider/coding trial was repeated.319's final two backend and27
panel checks passed;318's remaining89 client checks are unchanged.

Native319 checked the actual app's wide and1000px layouts, saved the exact
two-run/30-second series with two fresh bounded QA handles, and cancelled that
unused plan. No run or owner model turn was dispatched; the saved terminal receipt
says `unused_manual_workflow`. Both QA handles were then cancelled and archived.
The first native attempt correctly rejected older retained routing bindings before
saving a workflow; the retry left those agents unchanged. Main was explicitly rebound to the current routing
with conversation history preserved. Native control acceptance took
26.677s; screenshots were inspected and the viewport restored.
AR is Ready on Chat, empty draft, no page errors, four resource/cleanup counts zero.

Installation verified1,173 source and35 native files in28.721s.
Startup accepted in69.32s, Ready at57.446s.
These are operational observations, not controlled cold benchmarks.318 had already
passed install/startup before the final control review found A318-01;319 applied
that correction with one further normal shutdown/install/start. Automatic CLI
startup updates and portable paths remain intact.

Evidence lives in `artifacts/qa/harness-readiness-20260907`: `checks319-summary.json`,
`linux-preflight313` through319, `discovery-delta318.json`, `install-preflight319.json`,
`native319-acceptance.json`, `native319b-series.json` and `native319*-repeat-*.png`.

This closes finite recurrence, not general mailbox consumption, perpetual/cron
automation or the complete donor programme. Semantic memory ranking/usage/pruning,
remaining profiles, general project/preview/browser/tool breadth, the current
installed build/health/rollback/original-task-resume chain, reference-safe retained
storage and349-record behavioral reconciliation remain open. Ratings stay8/10
capability and7/10 unattended; no full-port or10/10 claim.

## Earlier delayed-start implementation

An explicitly prepared workflow can run now or start at a chosen later time.
`run_workflow` accepts optional integer `not_before_at_ms` (Unix milliseconds).
The native Process editor uses a local date/time picker and displays the interpreted
time. This queues real authorized work through the existing workflow journal and
bounded runtime. It creates no second scheduler, background timer or model owner.

The saved start is immutable. Exact run-ID/timestamp retries reuse the original
intent, including after completion. A conflicting timestamp is rejected; changing
the schedule requires cancelling and creating another workflow. Restart discovers
the durable request. Waiting holds no worker/model lease. Pause/resume retains the
start, cancellation can complete without model execution, and a backward clock
adjustment after admission releases the coordinator instead of sleeping with it.
Due work is observed through the existing bounded discovery scan, subject to
capacity and ordinary authority checks; the timestamp is an earliest start, not a
hard real-time guarantee. AR must be running to dispatch it.

The parent/root deadline is unchanged. Starts beyond that deadline are rejected
before recording intent. This is one delayed execution of an immutable workflow,
not arbitrary recurring execution or a new unlimited continuation root. Existing
goal schedules still deliver mailbox assignments; their dispatch receipts are not
evidence that a model began or completed work. Generic mailbox wake-up and full
retained-child interaction acceptance remain under A261-02.

Native testing found that ordinary child creation supplied no visibility grant,
so a newly created handle could be absent from the user's editor and unreadable.
Source267 adds explicit `share_with_creator`: create the capsule and its initial
grants in one canonical event-store transaction using existing event types.
Sharing includes the caller and parent; the local operator is included only when
already allowed to read the parent. It grants discovery, content/summary/resource
reads and messaging. It does not grant editing, new tools or authority changes.
All grants remain revocable. Retries preserve subsequent revocation, and changed
creation content under the same command ID is rejected. A failed initial grant
leaves neither a partial capsule nor partial grants.

The Team creation form exposes sharing as a checked option. Public API omission
retains private creation. Discovery10 supplies an explicit true default for new
typed model creation; discovery1–9 retains its exact previous catalog identities.
Private creation remains available and needs separate visibility grants before
others can inspect it. Existing private capsules are not silently migrated.

Manage now shows concise routing state and keeps the exact JSON in collapsed
Technical details. Native265 verified both current/update-available presentation
and the original hash when expanded. A261-01 is closed for this specific panel;
this is not a whole-UI completion claim.

## Qualification and compatibility

The source263 checks covered scheduling, real runtime restart, pause/resume,
exactly one fixture execution, cancellation with no model calls, parent deadlines,
caller authority, legacy discovery and the existing immediate repair/restart path.
Thirty-two checks passed before the generated-schema assertion stopped that bundle.
Source264 regenerated the published API schema:17 backend and40 UI checks passed.
Source265 added the post-admission clock check and client response validation:
10 backend and112 workflow/client UI checks passed. These counts overlap and must
not be summed as independent coverage. Fixture adapters are not model qualifications.

Native265 then identified A265-01 (missing creation visibility) and A265-02
(GovernanceClient still rejecting the panel's new scheduling field). Source267
qualifies both repairs:35 backend and16 UI checks passed in21.592s including
preparation, with no leftover test threads. Source265's unchanged scheduling
runtime evidence is reused. Actual GovernanceClient input validation is now
covered, rather than relying only on the panel's fake transport.

Separate process comparisons confirm discovery1–8 catalogs are identical across
261/265, and1–9 across265/267. New routing2.18 selects discovery10;2.17 retains9,
2.16 retains8, and historical2.15 retains1. No automatic session migration was added.
The new scheduling event payload has an additional exact field. Readers predating
265 reject that run event instead of accidentally running it early. Preserve a
reader that understands scheduled intent when moving or restoring this state.
Shared creation uses the existing capsule-created and visibility-granted events.

Failed qualifications remain preserved:262 used an inconsistent fixture clock
and failed before model dispatch; the replacement uses a single five-second real
deadline.263 caught the stale generated API schema.266 caught an incorrect keyword
in the new revocation fixture. None of those failed bundles was installed.

## Installed/native acceptance

Source265 installation verified1,171 source files and35 native files. Native startup
passed with zero resource/cleanup counts and no page errors; Ready43.346s from
launch. Native routing acceptance passed. The scheduling attempt stopped before
workflow creation because the private QA handles were not visible. Its follow-up
read confirmed the permission denial, rather than treating it as a stale list.

Source267 installation verified1,171 source files and35 native files in131.795s,
including58.106s preparation. Its native launch passed with Ready210.817s from
launch, no page errors and zero resource/cleanup counts. This slow observation
remains under the existing startup-performance issue; it is not a controlled
regression measurement. Native267 proved shared handles readable/selectable and
saved a workflow. The first script then missed the start selector's label and
cancelled that unused workflow. The corrected selector reused the same agents:
native267-scheduling-recovery.json passed scheduling, exact persisted milliseconds,
pause/resume/cancel and cleanup in21.087s. No rounds or model calls occurred. Four
owned test handles were archived; their history remains available.

The native screenshots exposed A267-01: the large editor remained open after a
successful save and hid status below it; checkboxes inherited text-input styling.
Source269 closes the editor only after acknowledged creation and its matching read,
retains drafts, uses18px checkbox styling and gives fields explicit accessible
names. All32 focused UI checks passed in1.381s including preparation. No backend
tests or model trials were repeated for this UI-only change. Source268 passed its
checks but was superseded before installation when CSS inspection distinguished
the checkbox class from the label class.

Source269 installation verified the same1,171/35 files in41.739s. Native launch
passed, Ready61.210s from launch, with no page errors and zero resource/cleanup
counts. These operational timings are not controlled cold comparisons. The final
native save/field/sharing check passed in23.389s: confirmed creation collapsed the
editor; the exact Start label and date picker were usable; both checked controls
measured18x18; the sharing option toggled without submitting another creation.
The unused workflow was cancelled and its two handles archived. All six handles
created in this slice are archived, with history retained. AR is Ready on Chat,
Rocko selected, empty draft, four active-resource/cleanup counts zero.

The native screenshot still shows a legacy "Schedules" summary tile, which counts
mailbox reminder schedules and can show0 beside a scheduled workflow. A269-01
tracks that remaining naming/count distinction for the next UI batch; it does not
mean the workflow failed to retain its start time. No additional install was made
for that wording issue.

Current installed routing digest:
`72c15558d7dde1a25a348c5d34846f8b9b12517480719f81a336f0511aac6717`.

Evidence: `artifacts/qa/harness-readiness-20260907/` contains batch262–269,
linux-preflight262–269, install-preflight265/267/269, native acceptance and partial
scheduling receipts, discovery-delta265/267, native267-scheduling-recovery.json,
and native269-save-clarity.json. Screenshots native265-routing.png,
native267-scheduled.png, native269-save-clarity.png and the failure screenshot
showing the oversized editor were inspected. Checkbox/sharing screenshots and
dimensions are retained too.
No paid, hosted or local model calls were needed for these changes. Native work
uses AR's own application window and Playwright connection, not Chrome.

## Retained control and parent-return follow-up, source273

A270-01 reproduced an HTTP409 on an exact repeat of a native lifecycle request:
the fabric rebuilt its host timestamp and CAS revisions instead of reusing the
recorded command. The repair compares the requested capsule, state and checkpoint
with the saved lifecycle event, then asks H1 to verify the original complete
command. An old pause retry after a newer wake reports current state without
pausing again. Changed capsule/state/checkpoint under that command ID is rejected.
No ambient permission, automatic wake or new authority was introduced.

An exact passivation replay also avoids checking resources acquired after a
later wake. It has no new effect; H1 still validates its exact original command.
New passivation still requires the broker's clear-resource check and a checkpoint.
Fixtures verify this distinction across graph reconstruction with new work active.

One combined production-authority fixture runs independent work/review, returns
to the main agent, retains the same team in waiting state, prepares a delayed
successor under the same task root, restarts the runtime, and returns once after
the successor completes. The capsule set is unchanged, each assignment runs twice
across the two workflows, exact late retries add no work, the original task-root
deadline remains, no task list is invented, and all owned resources/threads exit.
The parent adapters are deterministic; this is integration evidence using actual
H1/H2/workflow/delivery authorities, not a new provider qualification.

Source270 preserves the actual failing lifecycle retry.271 passed both new retry
checks, then the new parent fixture incorrectly compared a completed workflow's
per-round deadline with the parent task-root deadline.272 corrected that fixture
to the existing delivery-deadline semantics: all5 backend and15 UI checks passed
in15.024s including preparation. Failed qualifications were not installed.

The native workflow editor was also found to exclude waiting agents even though
the authority accepts them (A272-01).273 includes active and waiting descendants
while retaining role/ancestry checks and excluding paused/passivated/terminal
agents. All32 affected UI checks passed; no backend rerun was needed. Qualification
took33.778s, including24.388s checking the frozen source while272 was starting.
Those preparation costs are retained separately from test counts and timings.
A269-01's Process tile now says Reminders and explains that it counts inbox
reminders, separately from workflow start times.

272 installation verified1,171 source and35 native files in35.346s. Its launch
passed with Ready63.232s after launch, no page errors and zero resource/cleanup
counts.273 is the cumulative UI follow-up, verified at the same1,171/35 files in
33.270s. No routing/discovery update or session rebind is required by these changes.
Native273 control acceptance is recorded below. Native272's unused
control-script draft made no calls; controls are checked once on the final bundle.

Native273 passed in22.562s: the operator selected a newly shared QA sub-orchestrator,
reviewed/applied pause and wake in Manage, repeated those exact saved requests
without repeating the controls, and confirmed a changed request was rejected.
The same handle was placed in waiting state and selected in the native workflow
editor. No workflow was saved or run. It was then cancelled/archived; all seven
handles created in this retained-work slice are archived. AR is Ready on Rocko
Chat with an empty draft, no page errors and four zero resource/cleanup counts.
The273 launch reached Ready60.216s after launch, with acceptance in71.203s. These
are operational observations, not controlled cold measurements.

Screenshots native273-reminders.png and native273-waiting-choice.png were inspected;
native273-retained-control.png is retained too. The Reminders heading removes the
count ambiguity, but the secondary hint is clipped and says below although the
workflow panel appears above. A269-01 remains partial for this wording: use
"Inbox reminders only" in the next functional UI batch, avoiding another standalone
install. Native273's full result is native273-retained-control.json. No model or
provider calls were needed; unchanged routing2.18/discovery10 remains installed.

## Still open

The composed retained-team follow-up/restart/parent-return fixture passes. Generic
mailbox-triggered wake and recurring authorized execution still need implementation
and acceptance; no automatic transition out of paused/passivated state is inferred.
TQ memory temporal/confidence/block/recall
semantics, remaining profiles/procedures, broader workspace/preview/browser/tool
support, and the current full install/health/rollback/original-task-resume chain
remain explicit. So do reference-safe retained-state lifetime, further startup I/O
work and the separately blocked full runtime backup. The historical349-row donor
ledger is not made current by this slice. Ratings remain8/10 capability and7/10
dependable unattended operation until the broader acceptance changes.

## Named inbox starts and integration closure, source303

Current accepted follow-up: **source303 / native197 / guardian171 / routing2.22.0**.
Prepared workflows may now wait for one exact sender/message in their owner's inbox.
This explicit start condition holds no model/worker while waiting, keeps saved tasks
and limits unchanged, records the signal once, survives restart and preserves
pause/resume/cancel. Message bodies confer no new instruction or authority.
Wrong-sender, inactive and expired signals block visibly. Time and inbox conditions
can be combined through the API; the UI offers Now, Later or On inbox message.
Generic inbox consumption and recurring authorized execution remain open.

Native303 startup/self-model passed in71.167s, Ready at58.98s
from the acceptance observer (operational, not controlled cold). Native controls
passed in25.307s: exact condition, pause/resume/cancel, no rounds/model calls,
two reused QA handles archived, empty Chat draft and four resource/cleanup counts
zero. Screenshots inspected. Main was explicitly rebound on300;303 retains the
same exact2.22/discovery14 routing. No further rebind or provider trial was needed.

`run_workflow` accepts optional `wait_for_message` with exactly `message_id` and
`sender_capsule_id`, each1–128 visible ASCII characters. An uncertain retry must
repeat the same run ID and condition. A changed condition is rejected even with a
different run ID. The existing bounded dispatcher looks only in the workflow owner's
inbox. It neither executes arbitrary mailbox contents nor wakes paused/passivated
agents. Existing parent/root deadlines and resource admission remain authoritative.

The journal captures one content-free identity/hash/time receipt before the first
round. Validation occurs before append. Restart after this boundary uses the saved
receipt without reinterpreting changed mailbox state. The existing worker/reviewer
execution and repair path then proceeds. No new scheduler, polling thread, schema
parser, dependency, quota or timeout increase was added. One idle dispatcher pass
can take up to the existing scan interval and capacity; no hard real-time claim.

Qualification caught and repaired integration faults:

| Receipt | Finding and disposition |
|---|---|
|296|Test fixture lacked a sender grant; add only its scoped send_messages grant. Product permissions unchanged.|
|297 / A297-01|Nested API values are immutable mappings, not plain dictionaries. Accept Mapping and persist a plain validated copy. Three lifecycle/retry/sender checks already passed.|
|298|56 backend and40 UI checks passed; final UI helper selected Start time instead of Start. Use its exact accessible label.|
|299 / A299-01|Native Ready reached, but self-model catalog compilation rejected the new schema's unsupported pattern field. Remove it; retain backend ID checks.|
|300 / A300-01|Startup/self-model passed; actual GovernanceClient rejected the new optional field. Add it and run every workflow-panel test through that real client. No model execution; failed QA workflow cancelled.|
|301|Negative real-client regression reproduced the rejection before a previously rejected patch was applied.302 applied the client fix and passed36 checks.|
|303 / A303-01|Follow-through caught form/response using narrower workflow-ID rules for message IDs. A shared message validator now preserves slash IDs and rejects controls/oversize/malformed values.124 affected UI/client checks pass.|

300's6 focused checks include compilation of **every declared capability** under
the current discovery version and actual management-tool argument validation. The
older discovery fixture omitted management. This new check covers that broader
catalog blind spot without model or runtime work. Discovery1–13 retains39 identical
catalog hashes against295; the UI-only303 changes reuse that comparison.

Native300 explicitly rebound idle Rocko to2.22/discovery14 before the form failure.
Native303 reused those exact bindings and the same two QA handles; it created one
fresh workflow, waited on a message never sent, exercised pause/resume/cancel and
archived both handles. All failed receipts remain. No new local model, provider
trial, paid inference or AR self-build was requested. Source303 preserves the
unchanged295 memory, provider and coding qualifications.

Installation303 verified1,171 source and35 native files. Evidence is in
`artifacts/qa/harness-readiness-20260907`: batch296–303, linux-preflight296–303,
discovery-delta299/300, install-preflight303, native303-acceptance and
native303-inbox-start JSON receipts. Native images: native303-inbox-controls.png
and native303-inbox-waiting.png. Remaining A261-02 work is generic retained inbox
consumption and explicitly bounded recurrence; goal schedules are still reminders.
The broad memory/profile/workspace/browser/tool/install/resume/storage and donor
reconciliation gaps remain in the scorecard and gate.
