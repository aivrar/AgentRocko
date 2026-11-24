# Media Gallery code audit

Follow-up: the user requested Codex to repair these issues directly. The repairs are
installed396; see [the repair and prevention report](2026-09-15-MEDIA-GALLERY-REPAIRS.md)
and the current scorecard for acceptance. Findings below preserve the original audit.

Audit date: September 14 local / September 15 UTC, 2026.
Installed baseline: source393 / native197 / guardian171 / routing2.32 / discovery24.
Authoritative issue index: [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).

## Scope and result

Reviewed the recent Media Library page-filter, Escape, and copy changes from
sources356/375/393; their enclosing gallery lifecycle, organization client/backend,
batch and preview paths; and source392's new reviewer-provenance reader.
The gallery behavior primarily adapts Omni concepts into AR's shared artifact store.
TQ is an orchestration baseline, not the primary donor for this gallery change.
The August31 Media Library tranche and four-donor continuation reports establish
that distinction. This was not another full four-distro completeness audit.

At audit time: seven gallery issues were open; one harness performance defect
is fixed and tested in the workspace, pending a controlled installation. The
installed application remains393. No live artifact edits/deletes, model calls, model
loads, new AR build operation, installation, or restart were performed by this audit.

The recent five copy replacements and isolated Enter/Escape/clear transitions did
not reveal a new defect in those exact changes. Their surrounding integration has
bugs that the existing narrow callback/copy tests did not cover. Passing those tests
was valid evidence for their scope, not evidence that the complete gallery was sound.

## Findings

### A393-M1 — Shared async generation leaves gallery loading indefinitely (P2, open)

`ui/app.js`: renderMediaLibrary's shared `epoch`, `startPreview`, `selectArtifact`,
and `readPage` (approximately5034,5402,5999,6037).

Refresh leaves existing cards clickable. Clicking another card increments the same
epoch used by the outstanding page read. When that successful page response arrives,
it is discarded, but `pageState.status` stays `loading`. Refresh and paging then
refuse further work. Native reproduction held a real completed page response,
selected another real artifact, released the response, and observed the stuck state.
Switching away and back recovered it. No server or transport failure was needed.

The same counter is incremented by a text preview while detail can still be loading;
the detail response can therefore be discarded too. That second path was identified
in code, not separately exercised with a live text artifact.

Fix with independent page/detail/content request identities or their existing abort
controllers. Every cancelled/discarded request must leave a recoverable UI state.
Acceptance: delayed refresh plus selection, and delayed detail plus text preview,
must settle normally; an obsolete response must never overwrite a newer selection.

### A393-M2 — Redraw loses unfinished filters and disclosure state (P2, open)

`ui/app.js`: `draw`, organization inputs and apply handler (5688,5795-5827).

Exact tag/collection/pin input lives only in current DOM nodes until Apply. Every
gallery redraw replaces those nodes from the last committed values. Native test:
type an Exact tag, click List, and the typed value disappears. Detail completion
and inventory-change redraws use the same path. The page-search draft has the same
DOM-only interval before change/Enter; do not assume focus restoration preserves it.
`batch.open = selected.size > 0` also replaces the user's open/closed choice on redraw.

Keep draft state separately from applied filters, update drafts on input, and retain
disclosure/focus state across redraws. Applying filters should remain explicit.
Acceptance: one redraw during editing preserves draft, caret/focus where applicable,
and open/closed batch state without triggering an unintended server query.

### A393-M3 — Unicode tag canonicalization disagrees across languages (P2, open)

`ui/artifact-client.js`: `normalizeCurationLabels` and `responseDesiredForRequest`
(approximately135-146,277-281); `artifact_curation.py`: `_normalized_label` (63-75).

JavaScript uses locale-dependent lowercase; Python uses NFC plus Unicode casefold.
Real backend previews collapse `["Straße", "STRASSE"]` into `["STRASSE"]` and
`["σ", "ς"]` into `["ς"]`. The actual JS client rejects both legitimate responses
as “desired differs from the request.” Preview fails before saving these inputs.

Define a single canonicalization authority and test the client against backend
Unicode fixtures. Preserve the reviewed canonical desired state and exact revision
checks; do not solve this by accepting arbitrary response drift or an improvised
partial Unicode casefold implementation.

### A393-M4 — Existing comma-containing labels are not round-trip safe (P2, open)

`ui/app.js`: `curationTerms`, `initializeCuration` (5141,5170).

The backend accepts a label such as `Warm, cinematic`. Loading it into the editor
and reading the desired state through the actual callbacks returns two labels,
`Warm` and `cinematic`. Editing only a note and reviewing the full replacement can
therefore change existing tags/collections unintentionally.

Use a lossless label editor/representation. One label per line with clear labeling
is a simple option because backend labels already disallow newline controls. Cover
tags and collections, single-item and batch inputs, without a custom CSV framework.

### A393-M5 — Save retries discard the idempotency identity (P2, open)

`ui/app.js`: `applyCuration` and `applyBatchCuration` (5229-5233,5327-5331).

Each click creates a fresh command ID. If the server commits but its response is
lost, clicking Apply again sends the old revision with a new ID and conflicts.
The backend correctly replays the success when given the original ID. Actual UI
handlers produced different IDs on retry; disposable-store tests established both
the successful same-ID replay and the different-ID stale-revision rejection.

Keep a stable ID for the exact reviewed submission until its outcome is known or
the desired submission changes. Reconcile uncertain outcomes. Preserve optimistic
concurrency protection. This is a recovery/feedback defect, not proof of duplicate
database writes or a broken backend transaction.

### A393-M6 — Batch preparation still performs serial per-item reads (P2, open)

`ui/app.js`: `previewBatchCuration` (5291-5301).

Before the one atomic batch preview, the UI awaits one detail read per artifact,
sequentially, up to64. The real callback with eight deferred fixture responses made
eight reads with maximum concurrency1. Each detail request has its own5s timeout;
there is no overall preparation deadline or per-item progress here. We did not run
a320s test and do not claim a measured maximum latency.

This falls short of the August31 donation report's stated improvement over serial
bulk requests, even though the final write is correctly batched. Use a small bounded
read pool compatible with the existing application client's four-read limit, shared
cancellation/deadline, and inline progress. Avoid unbounded Promise.all or64 workers.

### A393-M7 — Disabled buttons imply work is running (P3, open)

`ui/app.css`: `.button:disabled` (974); gallery Save/Apply controls.

Native inspection confirms Apply reviewed batch is disabled at zero selection;
there is no bypass of its review gate. It retains the bright primary background at
0.6 opacity and uses `cursor: wait` simply because it is disabled. This makes an
unavailable action look active/busy. The selector affects other app buttons too.

Distinguish unavailable from busy styling and reserve a waiting indicator for actual
work. Keep disabled semantics and the existing explicit reviewed-preview gate.

### A393-H1 — Provenance page scans the whole candidate tree twice (P2, fixed locally)

`self_build_provenance.py`: `candidate_provenance`; `production_self_build.py`:
`candidate` and `_review_plan`; `self_build_workspace.py`: `load_candidate`/`verify_build`.

The new reader called `candidate()` and then `_review_plan()`. Both loaded and
verified the candidate; verification inventories/hashes the entire sealed tree.
This duplicated expensive work for every small evidence page.

Codex changed only the initial read to `_read_journal()`, retaining its hash check
and the subsequent full sealed-tree verification in `_review_plan()`. No caching,
stale-trust assumption, authority change, or skipped integrity verification.

Four focused checks reproduced two tree verifications per page before the change.
All17 provenance checks pass afterward, including one verification per document,
tampered evidence, pagination/bounds, legacy evidence, and discovery compatibility.
Final suite7.38s. This proves removal of the duplicate scan; it is not an end-to-end
model latency benchmark. Workspace SHA:
`b6725c47d833620eb4a418285cc8463355fb74e73d5fd0b712489dc1f222bb03`.
Not installed yet; source393 remains the served baseline. Include this repair in
the next controlled harness bundle before asking AR to prepare a new app candidate.

## Patterns and boundaries

- Full-view redraws restore committed values but lose transient state. Audit other
  forms that lack input-backed drafts when their code is next touched.
- Independent requests share invalidation state, while cancellation and loading
  state are updated separately. Check identity and cleanup as one lifecycle.
- The UI duplicates server normalization/retry behavior incompletely. Cross-language
  fixtures and lost-response cases provide more value than more copy-string tests.
- Bounded payload size does not bound total work: N serial requests and duplicate
  full-tree verification remain expensive despite small response pages.
- The backend paths reviewed preserve principal scoping, expected revision/change
  tokens, atomic all-or-none curation, real retention pins and replay receipts.
  These controls should remain intact during the UI fixes. This was code review
  plus focused probes, not a rerun of the entire backend regression suite.

## Evidence and next work

All receipts/scripts are under `artifacts/qa/harness-readiness-20260907`:

- `audit-media-native-20260915.json`: native draft loss, page/selection race,
  disabled styles, no page errors and four resource counts0 after recovery.
- `audit-media-draft-redraw.png`, `audit-media-page-selection-race.png`:
  native screenshots. The page/selection screenshot was visually inspected.
- `audit-media-backend-fixtures.json`, `audit-media-contracts-20260915.json`:
  disposable real backend fixtures and actual client/callback reproductions.
- `audit-provenance-before.json/txt`, `audit-provenance-after.json/txt`:
  four expected failures before repair;17 passing checks afterward.

QA setup corrections: the batch button is inside collapsed details and needs a
hidden-inclusive locator; the first page has no ordinary text artifact; a string
poll conflicts with native CSP. The final probe uses a held real page response and
awaits that request directly. These helper errors are not product findings.
Existing cached QA dependencies were used after the bare runtime lacked pytest.

Original proposed next work (superseded by the user's direct-repair instruction):
AR fixes lifecycle/draft behavior first, then label and
retry contracts, then bounded batch preparation/feedback and disabled styling.
Codex owns the harness repair. Give AR this evidence and exact acceptance cases;
do not ask it to repair the harness or rerun broad model/library qualification.
