# C781: reconcile editor-control and skill evidence

R22's established import/relink, draft recovery, live revision and undo checks were missing direct links in the remaining-work table. Eight current source/test fingerprints were traced to their existing receipts. This is evidence reconciliation and code inspection, with no source behavior change, model, new browser, test replay, build or installed-app claim.

| Control | Existing evidence and current scope |
| --- | --- |
| Donor JSON import, exact review, missing media and relink | C059 RESULTS.md plus current import source and Python/UI tests. Existing native isolated UI imported three clips/two sources and relinked an actual PNG. Original JSON retained; opaque donor host paths are not opened. Same basenames retain distinct identities; unknown durations stay unresolved and block rendering; stale revision refuses atomically. |
| Structural JSON review, incomplete drafts and recovery | C044 RESULTS.md and unchanged vme-json-studio test. Exact text/base revision retained, bounded eight drafts/2 MiB without eviction, corrupt/quota refusal, explicit restoration/re-review. Existing native source UI exercised recovery after external revision. Browser drafts are convenience storage, not guaranteed crash-durable canonical edits. |
| Two views, focused controls, dirty JSON, cursor replacement | C436 packet and unchanged project-workspaces.js/live-revision tests. Existing two visible source views followed API commits, retained dirty JSON and refused stale undo. Current tests also cover focus/hidden/busy deferral, stale response disposal, abort and replacement-snapshot cursor recovery. |
| Unsaved inspector draft against external revision | Current source inspection: transform/effect/fade/keyframe/background/beat panels retain dirty drafts; their base-revision mismatch refuses preparation and offers reload. This is inspected source, not a new live claim for every inspector combination. |
| Selection, playhead and zoom across refresh | Current source inspection: reload filters selection against remaining clips; shared playhead/zoom state persists. No new live combination proof is invented. |
| Exact transition inverse and fresh resume review | C531 existing source/test receipt: ID-based transition inverse restores optional-field absence; changed project requires fresh current review. Later native project repair/re-render evidence remains C753/C776. |

The historical source test results remain their original counts and dates; they are not added to this batch's totals. Original C059/C044 real UI was isolated source/native WebView, C436 used source editor views; installed/native delivery and other OS still require separate acceptance. The map does not claim every possible control interleaving or every donor feature combination was executed. No reason was found to replay stable controls simply to clear a stale checklist label.

R23: C744's matched held-out skill experiment completed with a tie, not a demonstrated improvement. The candidate correctly stays inactive. Qualification/publication barriers remain; do not rerun until it wins. Original P10 nature-fact scenario is not retroactively replaced by that repair experiment and remains separately listed under R21.

The top checklist now reflects sealed C771-C780 results for engine/placement/campaign/cleanup paths without marking the active long story or untested engine families complete. The full creative operation continues.

Evidence: artifacts/maintenance/creative-control-evidence-map-20261008/manifest.json.

