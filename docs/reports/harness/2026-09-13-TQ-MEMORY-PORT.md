# TQ reusable memory adaptation

## Typed episodes and recent order accepted in source338

Installed **source338 / native197 / guardian171 / routing2.29.0 / discovery21**.
Codex directly authored the harness. **A336-01 closed** for dedicated typed fields
and recent ordering; broader A250-01 remains partial.

- Episodes now store quality score (0–1 or unknown), learnings (4 KiB UTF-8), and
  an optional known session ID. Quality is distinct from knowledge confidence.
  No random identity is substituted for an unknown origin; supplied session IDs
  are references, not verified ownership or permission. Outcome remains explicit.
- The UI exposes these fields only for episodes, beside the existing note editor.
  Manual/API/model writes share validation, read/publish permission, lock checks,
  immutable revisions, quota admission and exact command retry handling.
- Omitting episode data on an older request preserves it while the kind remains
  episode. Supplied metadata replaces it with explicit/default values. Changing
  kind removes typed episode metadata from the new revision; old history remains.
  Archival, restore and uncertain retries retain exact prior identities.
- Search indexes learning text with the existing FTS index. Results expose a
  bounded learning excerpt and truncation flag; memory_get returns the full record.
  Enabled recall includes outcome/quality/origin/lessons in the existing bounded
  excerpt. Limits remain8 candidates,4 KiB total and1 KiB per excerpt; no model,
  embedding engine, background thread or automatic recall setting was added.
- Recently saved orders committed revisions newest first, including edits, without
  relying on the wall clock. Filters and all-word matching remain available. It
  returns one bounded page with truncation indicated; ID order still pages all
  records. This adapts donor recent listing and clearly labels AR's edit ordering.

Compatibility is explicit: new typed episodes use document format5. Current code
reads formats1–5 without rewriting old revision hashes. Actual336 still reads old
records but rejects format5 without modifying it. **A337-01 remains open** under
the installed build/rollback gate: qualify retained-data formats before automatic
rollback or retain a compatible recovery bundle. No downgrade compatibility claim.

Validation: **69 backend/14 UI checks** pass; **60 historical discovery1–20 catalog
comparisons** match336, and current capability catalogs compile. Coverage includes
permissions, locks, invalid/nonfinite/oversized fields, prior revision/retry identity,
archival/restore, limited recall and search, recent filtering and explicit paging.
Existing Team navigation, maintenance clock and mixed-provider trials are reused.

Native337 controls passed in40.534s using an existing archived QA
worker. One episode was saved then archived; its original revision is unchanged,
recall stays off and the temporary write grant was revoked. No new agent or model
call. **A337-02 closed:** screenshot review found undefined creator-grid;338 uses
the established creator-form-grid. Its14 UI checks and read-only native layout
check (5.14s) pass at1600/1000px without overflow. Screenshots inspected;
draft discarded and app returned to Ready Chat, empty draft, zero resource counts.

Installation verified1,177 source/35 native
files in29.566s. Startup acceptance took62.17s;
Ready was63.931s from launch (operational timing,
not controlled cold evidence). Main was rebound once on337;338 adds no rebind.

Evidence in `artifacts/qa/harness-readiness-20260907/`: `linux-preflight337.json`,
`linux-preflight338.json`, `discovery-delta337.json`, `compatibility-memory337.json`,
`install-preflight338.json`, `native338-acceptance.json`, `native337-memory.json`,
`native338-layout.json`, and `native338-episode-wide.png` / `native338-episode-narrow.png`.

The earlier source336 donor table below is historical. Its episode/listing gaps
are superseded here; semantic/embedding ranking and reference-safe reclamation
remain open. Block-specific description/limit shapes, verified automatic origin
capture and other donor response differences remain part of the behavioral review.

Broader review also confirmed **A337-03**: `workspace_experiment_application_services.py`
already exposes promotion_prepare, promotion_compare and independent exact-hash
promotion_review, while `ui/workspace-checkpoints.js` exposes capture/list/checkpoint
comparison only. Candidate rows have no corresponding operator actions. Connect
those existing authorities before adding general project roots and preview lifecycle;
workspace review must not imply installation or remove independent-review checks.

## Team memory controls accepted in source336

Installed **source336 / native197 / guardian171 / routing2.28.0 / discovery20**.
Codex directly authored the harness. **A333-01 closed:** Chat → Team now exposes
Memory on each direct report, including workers and reviewers. It opens the
existing notes, usage, archival and policy controls for that exact child, while
the selected main/sub-orchestrator and its conversation stay unchanged.

- Search direct reports by name or ID and page12 cards at a time. The former
  truncated ownership list could hide later children; navigation now covers the
  retained, permission-filtered child list without rendering every card at once.
- One child-memory panel is created lazily. Opening it grants no permission and
  performs no memory request; Search notes/Load policy are explicit reads. Every
  read/write retains the existing target-agent authority checks.
- Unfinished note edits, policy edits, active requests and uncertain writes block
  switching the panel to another child. Inline feedback tells the operator to
  finish or discard the current change. Same-child selection preserves its state.
  Suspension/disposal cancels owned reads; resume preserves the selected child
  without automatically searching its memory. No timer or background model added.
- **A335-01 closed:** screenshots caught an unstyled narrow search input.336 uses
  the established creator-input class, shortens the heading to Direct reports and
  removes a redundant nested border. No new CSS framework or layout workaround.

Validation: **28 distinct UI checks** pass.335 covers paging/search, unrelated
agents excluded, exact worker/reviewer scopes, permission denial without writes,
draft protection, uncertain policy changes and mount lifecycle.336 reruns the15
workspace checks for the presentation change and reuses the13 memory-panel checks.
334's expanded test graph initially omitted the required child mailboxes; that
fixture was corrected without weakening graph validation. Its failed receipt stays.
Source333's38 backend checks,57 historical catalogs, rollback-reader compatibility
and live automatic-archival pass are reused: frozen manifests verify every backend,
routing and public-contract file unchanged. No repeated provider or archival trial.

Native335 behavioral acceptance took11.488s using two existing
archived QA handles. No new agent, grant or record was created. Both policies
remain byte-for-byte equivalent as decoded objects; typed drafts were discarded.
Native336 presentation took7.056s, with styled, readable search input
and no horizontal overflow at1600px/1000px. Screenshots were inspected. Main routing
already matched and was not rebound. Ready Chat, empty draft, no page errors and
four resource/cleanup counts zero; no model calls.

Installation verified1,177 source and35
native files in27.213s. Startup/self-model acceptance took
70.79s; Ready was59.233s from launch.
These are operational timings, not controlled cold-start benchmarks.

Evidence: `artifacts/qa/harness-readiness-20260907/linux-preflight335.json`,
`linux-preflight336.json`, `install-preflight335.json`, `install-preflight336.json`,
`native335-team-memory.json`, `native336-acceptance.json`, `native336-team-layout.json`,
`native336-team-layout-final.json`
and the `native336-team-search-*` / `native336-team-memory-*` screenshots.

The first336 presentation observer incorrectly imposed a40px minimum on the
existing creator-input style. Its failed receipt remains; the corrected read-only
observer validates the established font/padding/border height and retained width.
No app edit, installation or behavioral mutation was repeated for that QA correction.

This closes child-memory UI access, not the full harness. Semantic ranking,
reference-safe reclamation, donor episode metadata/knowledge ordering, remaining
specialist/workspace/browser/tool coverage, installed build/resume and the broader
donor reconciliation remain open. Ratings remain8/10 capability,7/10 unattended.

## Memory donor review refreshed in source336

The14 memory-tool records were checked against the preserved
[TQ tool definitions](../../../config/product/harness-library/tq-tool-source/tools/memory_tools.py),
[AR memory tool contracts](../../../src/agent_rocko/mediated_orchestrator_tools.py),
[record store](../../../src/agent_rocko/capsule_memory.py) and accepted295/323/333/336 evidence.
The overlay retains all historical source hashes, gaps and dispositions. These
records remain current_partial; this review does not count them as full parity.

| Donor records | Current AR adaptation | Remaining or deliberate difference |
|---|---|---|
| memory_block_read, memory_block_get_by_id, memory_block_list, memory_block_write | memory_get/search/save with kind=block, explicit owner/ID, immutable revisions, locks and permission-checked named-block inheritance. | Recall is opt-in data, and models cannot force-unlock. Donor UUID/description/per-block-limit response shapes are not aliases; metadata equivalence remains part of A250-01. |
| memory_shared_write, memory_shared_read, memory_shared_summary | kind=shared records, explicit readable owner and paged typed results; writes require exact authority. | No globally readable namespace or unbounded all-agent Markdown dump. Cross-agent reading requires grants; callers compose summaries from permitted pages. |
| memory_archival_save, memory_archival_search | Long-term note storage with tags, immutable revisions and scoped keyword search. | Donor meaning-based ranking remains missing. AR's archived flag is a later lifecycle state, not the name for all long-term storage. |
| memory_episode_save, memory_episode_search | kind=episode, title/content, explicit outcome and scoped search. | Donor quality score, learnings and session identity lack dedicated typed fields. Knowledge confidence must not be substituted for episode quality. A336-01 tracks this gap. |
| knowledge_add, knowledge_search, knowledge_list | kind=knowledge, categories/confidence, validity, scoped keyword ranking, accepted-input usage and optional automatic archival. | Recent-first donor listing is not exposed by the current ID/relevance order. Semantic ranking remains open. Usage means accepted context capture, not each tentative search. |

The earlier overlay's statements that usage accounting and automatic archival were
still missing are superseded for these14 records by accepted323/333. Cleanup is
bounded archival preserving history; confidence decay and physical deletion are
not silently reproduced. Remaining details are tracked under A250-01/A336-01.

## Automatic memory archival accepted in source333

Installed **source333 / native197 / guardian171 / routing2.28.0 / discovery20**.
Codex directly authored the harness. This advances A250-01: users or authorized
agents can enable a scoped policy, and the existing app clock runs it without
a model call. The adaptation preserves immutable history instead of deleting
TQ-style expired/low-confidence records or silently decaying their confidence.

- Policies default **Off**. Native **Context → Saved memory → Automatic archival**
  exposes enabled state, expired/invalidated/low-confidence criteria, optional
  confidence ceiling, interval60–86,400 seconds and batch1–8 notes. The first pass
  waits one interval. The app must be running and the owner active or waiting.
- One due policy runs per existing clock tick. There is no new thread, provider,
  catch-up burst or in-memory queue. Indexed due selection avoids taking a writer
  lock when no policy is due. Eligible notes are scoped and locked notes skipped.
  Recheck read/write authority before mutation and commit; revoked grants, owner
  state changes, conflicts and capacity exhaustion stop changes and back off visibly.
- Policy state, note revisions, quota accounting and changed-pass evidence commit
  in one SQLite transaction. Concurrent ticks cannot repeat a pass. Exact command
  retries preserve their original receipt and cannot re-enable a later-disabled
  policy. No physical deletion, confidence decay or semantic-search claim.
- **A330-01 closed:** additive private tables preserve base memory schema2. An
  actual source329 reader loaded both original and archived revisions and the
  same capacity counters from a new database. This checks memory-reader rollback
  compatibility; it is not a whole-runtime downgrade or restore rehearsal.
- **A331-01 closed:** each pass that changes notes retains immutable policy-bound
  evidence, paged8 passes at a time. Idle checks overwrite only the bounded latest
  status. UI shows next due time, last result, blocked reason and archived passes.
- **A332-01 closed:** reserve one2,048-byte revision for every enabled policy's
  disable action. All note, policy and receipt writes respect the reserve inside
  existing16MiB/32,768-revision limits. Two-policy byte/revision exhaustion checks
  prove both policies can be turned off. Capacity UI explains reserved space.
  At most128 policy owners are retained; reclamation remains separate work.

Validation: **38 backend checks,13 UI checks,57 unchanged historical catalogs**
(discovery1–19) and all current tool schemas compiled. Checks include concurrent
clocks, restart, exact retry, stale policy revisions, corruption, revoked authority,
atomic capacity rollback, scoped/locked notes, stop reserves and the composed
fabric/service clock route. Final focused qualification took5.891s. Earlier330–332
candidate receipts are retained; none of those candidates was installed. Existing
provider, recall and inbox evidence was reused without another model trial.

One installation verified1,177 source files
and35 native files in29.312s. Native startup/self-model accepted in
72.762s; Ready was65.01s from launch.
These are operational timings, not controlled cold-start evidence. Native controls
took75.16s including the required60-second interval. Wide/1000px
screenshots show no horizontal overflow and preserve entered controls. The existing
clock archived only one note on a fresh QA agent; revision1 and the pass receipt
remain readable. Policy was disabled and both QA handles archived. The first
observer selected a worker, which is intentionally absent from the orchestrator
selector; it failed before note/policy creation. Its receipt is retained. The
corrected observer used a sub-orchestrator without another install or rebind.
Its first save correctly lacked publish authority and was rejected before writing;
the preserved request succeeded after an explicit QA-only publish grant. That
grant was revoked after disabling the policy. Both failed observer receipts remain.
Main was explicitly
rebound once; other retained bindings were preserved. App ends Ready on Chat,
empty draft, no page errors and four resource/cleanup counts zero. No model calls.

Evidence: `artifacts/qa/harness-readiness-20260907/linux-preflight333.json`,
`linux-preflight333.xml`, `discovery-delta333.json`, `rollback-memory333.json`,
`install-preflight333.json`, `native333-acceptance.json`, `native333-memory.json`,
`native333-memory-recovery.json`, `native333-memory-final.json`
and `native333-memory-wide.png`, `native333-memory-narrow.png`,
`native333-memory-completed.png`. Failed intermediate candidate findings remain
documented above and in their frozen receipts; no failed installation was hidden.

**Still open:** semantic/embedding ranking, reference-safe physical reclamation,
retained capsule/stream lifecycle, remaining specialist/project/browser/tool
coverage, installed build/health/rollback/original-task resume and349-record donor
reconciliation. Legacy reminders need an authorized workflow to execute. Runtime
backup remains separately blocked. Ratings stay8/10 capability,7/10 unattended;
this milestone does not certify the full harness or the other three donor ports.

## Memory usage and policy cleanup accepted in source323

Installed **source323 / native197 / guardian171 / routing2.26.0 / discovery18**.
Codex authored the harness directly. This advances A250-01; semantic ranking,
automatic background policy execution and reference-safe physical reclamation
remain open. No provider call, model load, AR self-authoring, new scheduler,
counter database or database schema migration was added.

- **Accepted-input usage:** `memory_usage` derives exact captures from verified H1
  `chat.user.message` and `recursive.model.accepted` records for one readable
  agent. It counts all captured revisions of one local note, once per accepted
  chat turn or worker/reviewer attempt. Tentative recall, searches and replaying
  the same acceptance do not increment counters. Capture is not proof of
  inference success, model attention or usefulness. Inherited source details
  are not disclosed through this report after source permissions change.
- **Bounded reads:** each explicit page visits at most8 scoped streams containing accepted inputs and64
  accepted inputs. Continue `next_cursor` for retained-history coverage; refresh
  from the beginning to include new inputs in earlier streams. Reports are
  read-only and add no work to inference. Concurrent appends cannot make a
  continuation recount events already returned. A matching session/stream index
  removes the measured full-directory temporary sort; sparse events retain
  existing hash/predecessor checks. This does not solve all shared-stream limits.
- **Policy cleanup:** `memory_cleanup_preview` reviews up to32 notes per page
  under exact expiry, invalidation or confidence criteria. It excludes locked
  notes and returns exact IDs/revisions/hashes. `memory_cleanup` archives the
  inspected selection atomically under existing effect approval and read/publish
  permissions. Stale, locked, ineligible, over-quota or late-revoked batches roll
  back revisions, search index, capacity and receipts. An exact completed retry
  returns its original result even after later restoration. Receipt identity
  uses existing immutable revision rows; no separate persistence authority.
- **Native UI:** Context → Saved memory exposes Check usage, explicit continuation,
  capture evidence, shared app capacity and policy preview/archival. Drafts survive
  usage reads; cleanup is disabled while a note is being edited. Search text/type/
  category do not restrict policy cleanup, and the UI states that scope explicitly.
  Preview lists exact notes before applying. Feedback is inline; no toasts.

New findings resolved before installation: **A321-01**, the new cleanup schema
used `pattern`, which the bounded mediated-tool dialect does not admit. It now
uses supported string bounds while the service retains strict digest validation;
the actual current write catalog compiles. **A321-02**, EXPLAIN showed a temporary
sort despite a bounded page size; the session/stream index now supports keyset
reads without sorting the full scoped directory. **A322-01**, native usage could
show empty pages through old operation streams. Source323 filters on indexed
accepted event types before paging, preserves cursor bounds and uses compact
button rows and corrected singular labels. The failed catalog probe and
earlier test-helper kwargs error are retained as superseded QA evidence.

Qualification: **48 distinct backend checks**,12 affected UI checks,
and **51 unchanged historical catalogs** across discovery1–17. Source322's
final12 backend checks cover current read/write catalog compilation, service
permissions, paging/restart/concurrent append, corruption and atomic cleanup.
Prior recall, inherited-block, revision and native/provider evidence is reused.
No unrelated model or broad startup benchmark was repeated.

Normal shutdown/install/startup verified1,175 source and35 native files.
Final323 install took28.419s; final startup accepted in71.274s.
These are operational timings, not a controlled cold-start comparison. The first
322 observation reached Ready, then encountered a UTF-16 QA launch receipt;
converting that receipt and re-observing required no application restart. Its
later ready-from-launch value includes the observer repair and is not latency
evidence. The unsuccessful observer receipt is retained.

Native322 took36.106s and archived only `qa-memory-322` after
verifying it was the sole candidate. Original revision1 remains byte-for-byte
readable. Main was explicitly rebound once; other retained agents keep their
exact bindings. Native323's read-only follow-up took16.349s,
confirmed useful accepted-input pages, continuation and draft preservation,
checked compact controls at wide/1000px widths, and verified the archived note
was unchanged. No rebind, memory mutation or model call was repeated.
The app ends Ready on Chat, with an empty draft, no page errors and four zero
resource/cleanup counts. Screenshots were inspected and viewport restored.

Evidence: `artifacts/qa/harness-readiness-20260907/` — `checks323-summary.json`,
`linux-preflight320/321/322/323`, `discovery-delta322.json`,
`usage-query-plan321.json`, `install-preflight323.json`,
`native323-acceptance.json`, `native322-memory.json` and
`native322-memory-*.png`, `native323-layout.json` and `native323-memory-*.png`.

**Limits:** policy archival retains every revision and consumes storage; it is
not physical pruning or automatic confidence decay. Background policy scheduling
and semantic/embedding ranking are not implemented by this change. Usage covers
retained accepted inputs of the selected agent, not global cross-agent success
or a guarantee that an earlier prompt remained in every later model context.
Generic inbox consumption, remaining profile/tool/project/browser breadth,
installed build/health/rollback/original-task resume, retained-state lifecycle,
the349-record behavioral reconciliation and runtime backup remain open.
Ratings remain8/10 capability and7/10 unattended; no full-port or10/10 claim.


Updated through installed309, September 14, 2026 local time. Codex implements the harness directly. This is one
part of TQ-HARNESS-PORT, not a complete TQ or four-distro port claim.

## Implemented outcomes

| TQ donor behavior | AR adaptation and limits |
|---|---|
| `agent_memory.py` shared_write/read/list | Capsule-owned shared notes through existing explicit read_content/publish_content grants. Kind `shared` does not confer access. Exact revision checks replace unconditional overwrites. Read-only collaborators cannot publish; revoked access denies reads and writes. |
| archival_save/search/list | Editable notes and knowledge with matching-word Unicode search, bounded keyset pages, active/archived filters, stable IDs and retained revisions. This is separate from the existing immutable conversation and execution archives. |
| episode_save/search/rate | Kind `episode`, editable outcome unknown/succeeded/failed/mixed, source, tags and revision history. Ratings are author claims, not verified execution receipts. |
| knowledge_add/get/search | Kind `knowledge`, title/content/source/tags, explicit edits and archival.279 adds category, optional confidence, inclusive valid-from/exclusive valid-until, invalidation and explicit as-of/confidence/category search. Confidence remains an author estimate. Usage-based ranking and pruning remain open. |
| memory_block_read/write/list/get_by_id |279 adds stable named `block` records and operator-controlled locks.286 adds explicit off/pinned/relevant inclusion in main/sub-chat.292 adds explicit named-block inheritance across permitted agent scopes, local overrides and exact source provenance. Immutable snapshots survive restart/replay. Models cannot unlock locked records. 295 adds scoped worker/reviewer capture and exact nested continuation. The wider profile catalogue remains open. |
| Manual and model access | Chat → Context → Saved memory uses the same services as typed memory_search/memory_get/memory_save tools. Reads are observational; mediated writes retain effect approval. The context-observer's existing read projection can query memory but cannot write it. |

No saved content is promoted into system instructions. There is no implicit model
load, embedding process, summarizer or background memory scan. Automatic recall is
explicitly enabled per note and runs only when a new chat turn or eligible worker
attempt is accepted.
Working context and canonical searchable history retain their existing ownership.

## Durable behavior and bounds

One lazy SQLite store at `<state_root>/harness/memory.sqlite3`; construction performs
no I/O. Each write transaction owns the current record, full-text index, immutable
revision, capacity accounting and retry receipt. Connections close per request.
Permission and cancellation checks run before access and again before commit.
SQLite serializes writers; expected revisions prevent lost updates. An identical
command retry returns the original receipt even after a later edit; changed content
with the same command ID fails. Quota/revocation failures retain existing records.

Content is at most16KiB UTF-8, title256bytes, source512bytes and16tags of64bytes.
Search accepts at most16 matching words and returns at most50 records per page.
Retained canonical revisions are limited to16MiB,4,096 records and32,768 revisions;
SQLite pages are capped at64MiB and the retained rollback journal at1MiB. These are
store limits, not a promise that all disk usage is already aggregated into the
cross-authority accounting tracked by A237-05. Search/get verify revision hashes
and identity; returned memory remains ordinary data. Archiving retains all versions
and is not privacy erasure or capacity reclamation.

The UI opens collapsed and reads only on explicit action. It preserves an editor
draft through errors and same-panel suspension, reuses the save command on an
uncertain retry, disables conflicting navigation while dirty, and exposes old
revisions read only. Changing the selected capsule resets this panel's editor;
unsaved memory drafts are not a durable cross-session storage feature.

## Qualification and installation

Source252 passed206 affected memory, mediated-tool and workflow-service checks.
Source253 passed13 memory checks including shared permissions and revocation.
Source256 passed19 API/discovery checks and19 affected UI checks; no leftover
threads. Unchanged coding64/65 and existing provider/recovery evidence are reused.

Before installation, tests caught a cancellation-status expectation differing from
the existing409 contract, an outdated approval-required tool count, a UI test
selecting the first form instead of the conversation-search form, and the new
write control/example using `/orchestrators` instead of `/orchestrators/actions`.
GET examples were corrected to string query values and object payloads. The normal
API generator updated OpenAPI, manifest and discoverable memory request schemas;
the filtered-example assertion now includes the new action. Failed250–255 receipts
remain intact; none of those candidates was installed.

Installation256 verified1,171 source files and35 native files in29.762s. Native
acceptance passed in39.049s, reaching Ready30.150s after launch, with no page errors
and all four active/cleanup counts zero. This is an operational launch, not a
controlled cold-start comparison. Native197, guardian171 and routing2.15.0 remain.

Native256's changed-control check found the new module missing from the explicit
served UI asset list; Context could not load. Source257 registers the module and
adds a real HTTP test for both importer and module. Source257 installation verified
the same1,171 source/35 native files in31.159s; native acceptance66.696s, Ready55.298s.
The failure receipt/screenshot is retained as A256-01; native257 closes this defect.

Native257 memory testing passed in17.238s: create, edit, read previous revision,
search active/archived records, archive, restore and archive again. The inspected
screenshots show the collapsible panel and read-only historical editor. One QA
note remains archived with five revisions, consuming2,072 canonical bytes. No page
errors and all four resource/cleanup counts zero.

One main-agent request then searched active and archived notes and read the exact
current record. All three typed calls succeeded without approval, delegation,
edits, model-task replay or external steering. The reply contained revision5 and
the exact saved Unicode content. Complete paged activity was inspected, not only
the final answer. Observation finished in57.490s; the native turn display reports
44.5s. Those timings have different observation boundaries. The retained model
receipt reports configured-default, so this result does not qualify a named model
or claim new Grok/local/OpenRouter coverage. Its final-call prompt count is35,162;
that is not total multi-call usage. No new model-write trial was sent: typed write
approval and service mutation/permission paths have focused test evidence, while
the live model check proves recall only.

AR is left Ready on Chat with an empty draft, isolated-build permission unchecked,
and all four active/cleanup counts zero. Evidence directory:
artifacts/qa/harness-readiness-20260907. Receipts: batch250–257.json,
linux-preflight250–257.*, install-preflight256/257.json, native257-acceptance.json,
native257-memory.json, native257-memory-model.json and native257-memory-evidence.json.
Inspected images: native257-memory-revision.png, native257-memory-search.png and
native257-memory-model.png. No unchanged coding/provider trial was repeated.

## Source279: metadata, locks, relevance and model-write acceptance

The local TQ donor `E:/linux/template/app/apps/TQ_Server/agent/agent_memory.py`
provides the temporal/confidence/category, named-block and lock comparison; the
retained memory_tools source provides tool contracts. AR keeps data separate from
instruction authority, rather than copying donor block system-prompt insertion or
cross-profile read bypasses.

The store upgrades lazily to SQLite user_version2. The migration adds the current
metadata projection without rewriting any v1 canonical document, hash or command
receipt. Old clients can still edit new records without clearing metadata.
Omitting attributes preserves them; supplying attributes replaces them with the
provided values and documented defaults. Exact retry lookup precedes lock checks,
so a prior save retry does not overwrite or re-lock a newer revision. Only the
local operator can explicitly unlock; model approval alone does not grant unlock.
The existing16KiB content/16MiB revisions/4096-record/32768-revision bounds remain.

Search preserves the old all-word/ID/keyset behavior. Optional relevance uses
SQLite FTS5/BM25 over matching words, deterministic ID tie-breaking and one bounded
page, with explicit truncation and no misleading cursor. It is not semantic search.
Date filters exclude invalidated, future and expired records; ending is exclusive.
Minimum confidence excludes unknown values. Leaving filters blank allows inspection
and editing of expired/invalidated/unknown records. The UI exposes those choices
under collapsed details; dates use local time and retain exact milliseconds.

Routing2.19.0 selects discovery11. Earlier discovery1–10 retain their descriptors;
the separate-process277 comparison checked20 legacy catalog hashes across the two
affected capabilities. Public APIs accept nullable metadata values, while strict
model-tool schemas use optional scalar fields. No new capability or effect bypass
was introduced. The native operator explicitly rebound idle Rocko to the installed
policy, digest b84c3d2b6f1ccacc85ff8646d89e3273264c67bd236ef354b820c5f181727803;
other retained agents were not silently migrated.

Qualification evidence is cumulative, not repeatedly rerun:274's13 existing memory
checks and two new checks passed before a fixture-scope failure;276 passed all13
new metadata checks before detecting stale generated API files.277 passed31
remaining backend and21 UI checks. Native277 then exposed unsupported nullable
types/missing nested required fields in the actual tool registry (A277-01).
279 repairs that boundary and passes14 focused registry/API checks in2.80s,
3.534s including freeze/verification.278 collected no tests because its QA list
contained a nonexistent filename; its failed receipt remains intact.

Installation279 verified1171 source files and35 native files in35.760s, manifest
1f19c6e820a501701923426f69905cf15b9874929f9cd6bb761de12ab826e50d.
Native279 acceptance passed68.915s; the receipt's ready_seconds is57.596s.
This is an operational launch, not a controlled cold benchmark. No page errors;
all four active/cleanup counts zero. Native metadata control acceptance passed
42.698s: named locked block creation, operator unlock/edit, immutable locked old
revision, category/confidence/relevance/as-of filtering, exclusive expiry and
QA archive. The Reminders hint fits, closing A269-01. Screenshots were inspected.

One model-write request was submitted through native Chat. The model first checked
the exact new ID and received a not-found tool result, then requested the exact
save. The tester initially stopped because it expected an approval event in the
saved-activity projection; no effect was approved or replayed at that point.
The actual native dialog showed the requested tool and exact arguments. After one
operator approval, the same retained turn saved revision1 as actor `capsule/rocko`,
read it back and reported the exact ID/content/confidence0.75. The post-approval
observation completed32.729s. The tester archived only the verified QA record as
revision2. This proves model-authored writes through the approval/resume path;
it does not prove approval-free autonomous writes. No build or delegation occurred.
The model receipt reports `configured-default`; it does not qualify a named Grok,
Codex, local or OpenRouter model. Final-call usage37,950 input/50 output tokens is
not total multi-call usage. No additional provider comparison was run.

Evidence remains under artifacts/qa/harness-readiness-20260907:
batch274–280.json, linux-preflight274–280.*, candidate-source-279.json,
install-preflight277/279.json, native277/279-acceptance.json,
native279-memory.json, native279-memory-model-issued.json,
native279-memory-model.json (tester interruption), native279-memory-pending.json
and native279-memory-model-continued.json (same-turn acceptance). Images include
native279-memory-locked/search/model/model-approval.png. Source280 is a small
follow-up for checkbox spacing and the confidence copy, with six UI checks passed.

Installation280 verified1171 source and35 native files in35.836s, manifest
805ec67a0f3a34e0f1cfd9468e9efd8b454915a33e9f3b6d334f23c1fc4be120.
Native startup/self-model acceptance passed74.205s; ready_seconds60.415s is an
operational observation. The first read-only layout check rejected a computed
7.999985px gap against exact8px; the same open editor passed with0.01px numeric
tolerance in2.180s. No runtime code change, repeated model trial or CRUD mutation
was needed. Native280-memory-layout-confirmed.json and native280-memory-layout.png
record the corrected labels/gap and inspected screenshot. The initial failed
geometry receipt remains intact. No page errors and four zero resource counts;
AR is Ready on Chat with an empty draft. A279-01 is closed.

## Opt-in recall: source286 qualification

This extends the TQ block/recall baseline with explicit per-note control and an
immutable record of the context actually selected. New metadata `recall_mode`
supports off, pinned and relevant. Existing v1/v2 revisions stay byte-identical;
only records explicitly saved with this field use document schema3. Omitting the
whole attributes object preserves existing metadata. Supplying replacement
attributes without recall_mode disables recall, as documented. A block's kind alone
does not enable recall. Locked-note and exact-approval boundaries remain unchanged.

At acceptance of a new main/sub-orchestrator chat, the existing H1 execution lease
protects selection and acceptance. One bounded SQLite read transaction selects
active, currently valid, non-invalidated opted-in notes from that agent only.
Pinned records precede keyword-ranked relevant records. Selection inspects at most
nine candidates, includes at most eight records and bounds the JSON snapshot to
4096 UTF-8 bytes. Content excerpts are at most1024 UTF-8 bytes, explicitly marked
when truncated; omitted candidates are reported. These bounds exclude the fixed
context label, which is included by the existing model context accounting.
No embedding model, background process or startup scan is introduced. Existing
memory-less installations do not create a database just because chat was opened.

The snapshot is committed with the original user event; the original prompt field
and system authority hash remain unchanged. Context projection and checkpoints
carry it as labeled untrusted data. Paused/restarted/exact replay requests reuse
the saved snapshot even after notes change, expire or are archived. Subsequent
new turns select current eligible revisions. Snapshot memory is historical data;
old turns are not rewritten or erased by later memory edits. Byte accounting and
existing pressure/compaction boundaries remain in force. No unlimited context
insertion or bypass of approval/retry checks was added.

The master inherits the application's existing catalog; descendants need explicit
history.read. Existing own-capsule permission and cancellation checks surround the
read. No parent/shared/profile inheritance or arbitrary cross-agent automatic
lookup is implied. Recursive worker assignments retain their existing supplied
context; this change targets main/sub-orchestrator chats. The Context editor
exposes the mode. Chat renders a collapsed per-turn Memory disclosure containing
the selected titles, revision IDs, excerpts and omission notice. It grants no new
tool authority and keeps saved notes separate from the visible original message.

Qualification is cumulative:282 passed four new store/validity/ranking/bounds/
permission/pause-restart/checkpoint tests.283 passed55 affected backend checks,
including the corrected master scope, actual v12 registry construction, existing
memory behavior, public schemas and routing.284 passed25 discovery/stage checks.
285 passed the corrected packaged authority test plus two chat recovery checks
and seven memory UI checks.286 passed23 conversation-client checks. Counts overlap
and are not a unique coverage total. The same edit/approval/provider trials were
not repeated to qualify unchanged behavior.

Recorded failures and repairs:

- **281:** the new test helper incorrectly combined duplicate keyword arguments;
  corrected before further qualification.
- **282 / A282-01:** recall incorrectly excluded the master's inherited catalog.
  Aligned with the existing chat catalog rule; actual fabric check passed283.
- **283:** candidate11 catalog-hash expectations were stale. Independent processes
  compared source280 and283 and proved all33 tested v1–11 catalogs equal,
  including the discovery fixture and both affected service catalogs. Expectations
  now identify that measured baseline; this is not a lifetime-compatibility claim
  back to candidate11. Receipt: discovery-delta283.json.
- **284 / A284-01:** a real staged fixture reached contained qualification, passing six
  host and90 of91 candidate checks. The packaged orchestration test still expected
  three approval-required tools instead of four including memory_save. Corrected
  that stale count and explicitly asserted memory_save's external-effect/approval
  boundary; the packaged test passed285. The failed candidate remains rejected.
  This does not claim a new complete staged promotion/resume trial passed.
- **285:** the new UI test disposed a ConversationClient without its opened handle;
  corrected fixture cleanup, then23 client tests passed286.

Routing2.20.0 selects discovery12; prior versions retain their measured catalogs.
Policy digest0c65b1900a7cd0b90b80200f202deb497d6b3746d4ddb9087b91b77c5425c5d0.
The new UI/API can read v1/v2/v3 memory; source280 cannot read v3 records, so old
source must not be used as a memory reader after opting in. Canonical prior bytes
remain preserved. Installation and native acceptance passed as recorded below.
Evidence: batch281–286.json, linux-preflight281–286.*, discovery-delta283.json;
native286c_recall.py is the completed, single-submission native acceptance procedure.

Installation verified1,171 source and35 native files in85.019s; manifest
4c7182187890ea4786177b82d5a50b6d3e1b3f0e023bb2fd1fd14690f5ca12a0.
Native startup/self-model acceptance passed198.667s. Ready177.740s is an
operational observation; it does not close startup variability or establish a cold
regression. Main Rocko was explicitly rebound to2.20/discovery12; no other retained
session was migrated. Native286c acceptance passed104.004s with no page errors.

The native editor defaulted to Off, then saved one QA block with Always include
as schema3/revision1. A single main-chat request, which did not contain the answer,
returned JUNIPER-84 from automatically captured memory. Saved activity contains no
mediated tool calls; no delegation, edits or AR harness self-authoring occurred.
The model observation took60.195s (the UI's turn timing has a different boundary).
This is one configured-route check, not a new all-provider qualification.
The per-turn Memory disclosure starts collapsed and shows the exact note title,
ID, revision and excerpt when expanded. Both settings and Chat screenshots were
visually inspected. The QA block was archived as revision2 after verification.
AR is Ready on Chat, empty draft and all four active/cleanup counts zero.

Two observer failures preceded the submission:286's5s assertion stopped while
Manage was loading;286b looked for a composer while Manage was mounted. Neither
mutated state or sent a prompt.286c selected Chat first and awaited the real routing
projection. No failed prompt was replayed. All failed receipts/screenshots remain.
Receipts: native286-acceptance.json, native286-recall.json, native286b-recall.json,
native286c-recall.json and native286c-recall-issued.json. Inspected images:
native286c-recall-settings.png and native286c-recalled-memory.png.

One additional integration check against the unchanged frozen286 source verifies
real sub-orchestrator chat through its selected route: its own opted-in note is
delivered as user data, the parent's private note is absent, and an exact replay
after a later note edit makes no second adapter call. All four broker counts return
to zero. The deterministic check passed in46.124s; no provider or native model
submission was added. Receipt: recall-subchat286b.json. The first invocation missed
the existing QA dependency path before collecting tests; the first collected test
then reused its parent's command ID for a different note and was correctly rejected
by the store. Corrected the fixture identity; the failed receipt remains. No
product idempotency rule was weakened.

## Explicit block inheritance: source290, UI follow-up292

TQ's `compile_blocks(profile_name, inherit_core_blocks)` selects named default-scope
blocks and lets local profile text override them. AR adapts this through explicit
block references in existing agent scopes. This closes selected named-block
inheritance for main/sub-orchestrator chat; it does not complete the remaining
specialist-profile catalogue or enable automatic memory in recursive workers.

A block may contain `attributes.source_block` with one exact `capsule_id` and
`memory_id`. This produces document schema4, preserving every earlier revision,
hash and retry receipt. The same lazy SQLite database, schema2 tables, retention
budget and8-record/4KiB context envelope are used. There is no new store, scheduler,
startup scan or model load. Source IDs are bounded and validated. Only direct blocks
are accepted; self-references and inherited-block chains are rejected. Linked
blocks expose Off/Always include; ordinary notes retain keyword-relevant recall.

Creating or changing a link requires both the caller and receiving agent to have
source `read_content` permission. Checks run before source access and before commit.
The source record and its current projection are integrity-checked. Existing exact
save retries retain their original result. Removing/disabling/archiving an owned
link remains possible after source access is revoked. No visibility grant is
created implicitly, and a `shared` kind alone still grants no authority.

Blank local content inherits the source's latest active, valid, non-invalidated
revision at new-chat acceptance. Nonblank local text overrides it without reading
the source. Source content is ordinary context data; it cannot alter the system
policy hash or tool permissions. The receiving agent's permission is rechecked
for each new capture and again before acceptance. Missing, inactive, denied or
indirect sources contribute bounded unavailable notices instead of private text.
Concurrent revocation after a read prevents acceptance of that capture.

The accepted snapshot records both the local reference revision and the exact
source agent/ID/revision/hash. Snapshot schema2 carries inherited provenance and
unavailable reasons; old schema1 snapshots remain readable. Pause/restart/exact
replay use the captured snapshot even after source edits, expiry or revocation.
Source changes affect subsequent new turns. Source286 and older cannot read the
new schema4 records/schema2 snapshots; they must not be used as rollback readers
of this newer state. Full installed promotion/health/rollback/resume remains its
separate acceptance item.

The native Context editor offers This agent/Another saved block, source IDs with
guidance, and optional local text. Chat exposes source provenance in its per-turn
Memory disclosure. Source292 shortens the inherited override field to three rows,
removes irrelevant keyword-mode help for links and shows unavailable-source counts
while the disclosure is closed. Ordinary note editors remain unchanged.

Qualification is cumulative, with overlapping counts:

- **287:** passed four new source-update/override/validity/revocation/integrity/restart
  checks before the API fixture used the wrong ApplicationPrincipal constructor.
- **288:** passed the actual source-grant/revocation API check, then the real v13 registry
  rejected `minLength=0` (A288-01). The descriptor now omits that lower-bound keyword;
  the existing server still requires content for ordinary notes.
- **289:** passed67 affected backend checks, including the actual registry, memory,
  API/context and routing. An old unknown-version fixture still listed newly valid13;
  it now rejects14 instead. Independent processes prove36 v1–12 catalogs unchanged
  from installed286. No saved-session catalogue was silently upgraded.
- **290:** passed seven remaining backend checks and32 affected UI checks.291 adds the
  complementary actor-denial case: the receiving agent may read the source while
  the publishing collaborator may not; the API correctly denies linking. That
  single fixture passed2.54s (13.761s including freeze/verification).
- **292:** passed eight memory-panel checks for the small UI follow-up. Backend, model
  and conversation-client evidence are reused; no repeated coding/provider sweep.

Routing2.21.0 selects discovery13, policy digest
a3f168c5c51b93ebc0102a571c975c0417052b7e2d3193bcb4fe98e5cda3740a.
Source290 installation verified1,171 source and35 native files in31.516s, manifest
f7f6a0e38f4c11960c543736448d9f5f70a72cce19ef75ec7023d69b2958e1bd.
Native startup/self-model acceptance passed58.983s, Ready47.402s; this is an
operational observation, not a controlled cold measurement. Main was explicitly
rebound once, preserving history and other retained bindings.

Native inheritance acceptance passed72.274s. The editor created an explicit
schema4 reference with blank local text and default Off before enabling it. The
QA source was then updated to revision2. One main-chat submission answered
HARBOR-29, which was absent from the user prompt, from that inherited revision.
No tools, delegation, edits or AR harness self-authoring were requested/executed.
Model observation took30.110s; the UI's24.1s turn timing uses a different boundary.
The source revision is visible in Chat and both screenshots were inspected.
The QA reference and source are archived as revisions2 and3. No page errors,
empty Chat draft and all four active/cleanup counts zero.

The first launch command stopped after starting the app because a PowerShell
LASTEXITCODE guard tested a script that sets no native exit code. Acceptance
continued against that same running app; no duplicate launch or model request.
Source292 installation verified the same1,171/35 identities in34.326s, manifest
5e5454b443ebdad552ca2c10e01c06e5778764350ca5bfcce17f7cc26ece380b.
Native292 startup/self-model acceptance passed73.915s, Ready62.147s (operational,
not controlled cold). The first read-only layout observer expected one search hit;
the matching-word search correctly returned both QA notes. Selecting the exact
note heading on the same running UI passed7.702s, with an80.14px three-row override
field and the corrected help. No mutation or model submission was repeated.
The screenshot was inspected. Routing remains current, Chat is empty, no page
errors and all four active/cleanup counts are zero. A290-01 is closed.

Evidence: batch287–292.json, linux-preflight287–292.*, discovery-delta289.json,
install-preflight290/292.json, native290-acceptance.json, native290-inheritance.json,
native290-inheritance-issued.json, native292-acceptance.json and
native292b-layout.json. The failed native292-layout.json remains intact. Inspected
images: native290-inheritance-controls.png, native290-inherited-context.png and
native292-inheritance-layout.png.

## Worker/reviewer composition: source295

New operation plans use version2 and reserve the bounded memory input envelope
in the existing H2 provider quota projection. Version1 plans keep their original
no-recall behavior. Capture occurs only when an eligible worker/reviewer attempt
is accepted under its existing session lease, using the same store, scope and
source-permission checks as chat. Descendants need history.read. Neither parent
nor sibling notes are injected automatically. Selection uses the assigned task's
words, never another worker's output. There is no startup scan or extra model call.

The recursive.model.accepted event stores the exact bounded memory snapshot along
with the existing request hash and routing/resource receipts. Same-attempt replay
reuses it, including old receipts without memory; it cannot reread changed notes.
A later attempt or repair round captures current valid memory. The original user
assignment, reviewer evidence and fixed system policy keep their existing authority.
Permission or snapshot-limit failures occur before accepting or dispatching input.

Nested parents reconstruct the same original request and pass the same snapshot
through WorkflowTaskContinuation. Raw assignment bounds stay unchanged; the
optional snapshot retains its separate4KiB limit. Continuations without memory
keep their exact previous hash. Editing a note while a child works does not change
the resumed parent's accepted context. The existing owner, cleanup and exact-child
return checks remain in force. No new queue, scheduler, model or persistence store.

The editor label is now **Use in context**, with explicit worker/reviewer scope and
per-attempt capture guidance. There is no new memory setting or discovery contract;
routing2.21/discovery13 and earlier versioned catalogue identities remain unchanged.
Recursive receipts retain the captured data for inspection; dedicated per-worker
memory cards are not claimed by this slice.

Qualification is cumulative, with overlapping counts:

- **293:** passed four new tests covering exact dispatch/restart/replay, denied/oversized
  context with no provider start, and real workflow worker/reviewer scope isolation.
  The nested test caught A293-01: initial request verification included memory,
  but continuation message construction still omitted it.
- **294:** repaired that omission with an optional immutable continuation snapshot,
  preserving legacy hashes. Its existing20s fixture wait expired during progressing
  I/O: the child delivered22.754s after the first event, with no product error event.
  The fixture stopped cleanly. Timing and failed receipts are retained; no product
  deadline, quota or test timeout was increased.
- **295:** retried that unresolved integration once and passed18 outstanding backend
  checks in10.40s plus8 UI checks. The full freeze/verification took14.279s with no
  leftover threads. The nested parent receives the same original memory before
  and after a source edit; one parent start and one continuation occur. Older
  no-memory continuation hashes and accepted-attempt replay remain exact.

Installation295 verified1,171 source and35 native files in35.134s. Manifest:
a4fa73956704f96a22dbf12522f7288ea1060fc47a3266e3892199fd3a89d97f.
Native startup/self-model acceptance passed66.185s, Ready55.700s (operational,
not controlled cold). Native changed-control inspection passed17.303s: Use in
context, per-worker scope guidance, the three-row override and exact routing.
Screenshot native295-inheritance-layout.png inspected. Chat is empty, no page
errors and all four active/cleanup counts are zero. No models or writes were issued
by this native observer. Deterministic workflow adapters issue no external model
calls;290's native inheritance and earlier provider/coding evidence are reused.

Older builds without this recursive-context support must not resume new memory-
bearing recursive attempts or nested continuations. Keep their snapshots and
receipts together; the complete installed promotion/rollback/resume chain remains
its separate open acceptance item.

Evidence: batch293?295.json, linux-preflight293?295.*, install-preflight295.json,
native295-acceptance.json, native295-layout.json, inspect294timing.py and the
preserved failed fixture event database. No failed
candidate was installed.

## Source309: native controls layout

Source309 accepts the native-observed A308-01 layout repair. Search options now
span the available width with a responsive grid, retain open/closed disclosure
state across requests and show Maximum confidence only when applicable. The date
field is read only while a review filter replaces it. Ten affected UI checks pass.
Native wide and 1000px viewport checks passed in13.219s: no option-field
overlap or horizontal overflow, disclosure state retained, archived QA note still
searchable and no record/model mutations. Screenshots inspected; native viewport
restored. Installation verified1,171 source/35 native files in69.900s; startup/self-
model accepted in134.046s, Ready at121.132s (operational,
not controlled cold). Routing2.24/discovery16 remains exact without another rebind.
Reuse308 backend, catalog, CRUD and archival evidence; remaining broader gaps and
ratings are unchanged. AR is Ready on Chat with empty draft and four zero resource
counts. Evidence: linux-preflight309, install-preflight309, native309-acceptance,
native309-layout and native309-memory-wide/narrow.png in the existing QA directory.

## Source308: explicit memory review and archival

Current installed/accepted baseline: **source308 / native197 / guardian171 /
routing2.24.0 / discovery16**. Memory review can find expired, invalidated or
low-confidence records through the same scoped manual and model-facing API.
An explicit archive action names one inspected revision. The existing save
transaction keeps locks, permission rechecks, quota admission and exact retry
identity; retrying after a later restore returns the original receipt and cannot
re-archive the restored note. History, content and old revisions remain searchable.

61 distinct affected backend checks and 10 UI checks pass. All 45 discovery1–15
catalog comparisons match305. Native expiry/confidence/archive controls passed in
54.269s with screenshots inspected; original revision and archived search
verified. One QA note remains archived. Main was explicitly rebound once; other
agents retain their bindings. No model calls or AR harness self-authoring.

Installation verified 1,171 source and 35 native files in63.742s. Native startup/
self-model accepted in129.297s, Ready at113.153s from its
observer. These are operational timings, not a controlled cold comparison. AR is
Ready on Chat, empty draft, no page errors and four zero resource/cleanup counts.

This completes explicit review-and-archive controls, not automatic confidence
decay, usage accounting, semantic ranking or physical reclamation. Those remain
open. Recurring workflow execution, remaining donor/profile/workspace/browser/tool
coverage, current installed self-build/resume acceptance and retained-storage
lifetime also remain open. Ratings remain8/10 capability,7/10 unattended.

Review requires an exact cutoff timestamp for expired notes (inclusive ending)
or an explicit upper confidence bound for low-confidence notes. Unknown confidence
is excluded. Paged requests retain the same cutoff; filters never mutate records.
The UI offers Archive only after a review search, keeps locked notes visible and
preserves uncertain archive command identity. An open editor prevents competing
list archival. Models use the compact approval-bearing memory_archive tool through
existing read/publish permissions; no new background job or data store exists.

Archive uses the original immutable revision to reconstruct an identical ordinary
save request. It creates a new canonical archived revision and retains all prior
ones. This controls the active recall set; it does not reclaim capacity or erase
private data. A full store still rejects new revisions without modifying old notes.
TQ's automatic confidence decay/hard deletion are not silently adopted.

Evidence: batch306–308, linux-preflight306–308, discovery-delta308,
install-preflight308, native308-acceptance, native308-cleanup and inspected images
native308-memory-review.png / native308-memory-archived.png, under the existing QA
directory.306 and307 failures are preserved with their QA corrections in the scorecard.

## Still open

Native main-chat acceptance and the real sub-chat scope/replay integration check pass.
Worker/reviewer memory composition and exact nested continuation pass on295.
Semantic ranking and usage/pruning semantics still require implementation or
explicit accepted equivalents. The current
implementation does not silently substitute transcript search for those outcomes.
Profiles, workspace preview/lifecycle, browser/tool extensibility, installed coding
promotion and the scorecard's other retained issues remain separate open work.
