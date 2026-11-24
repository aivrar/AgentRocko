# Workspace candidate controls

Accepted source342 / native197 / guardian171 / routing2.29.0 / discovery21.
Codex directly authored these harness controls. **A337-03 closed** for manual
preparation, comparison and independent-review access through the existing service.
This does not close general project roots, previews, editing/debugging breadth or
installed self-build/rollback/resume.

Operations → Govern → AR source checkpoints now offers:

- **Prepare candidate**: capture the current installed source paths selected by
  an existing checkpoint into an immutable candidate. The comparison is tied to
  that exact checkpoint/candidate. No source change or installation is performed.
- **Compare candidate**: load a retained candidate and its immutable comparison;
  show added/deleted/modified/permission-changed paths, the author and exact review
  identities. This is a path/change summary, not a full source-content diff viewer.
- **Approve candidate / Reject candidate** with a required reason. The service
  still requires an independent author/reviewer and exact candidate/comparison
  hashes. The operator must inspect code and validation before approving; this
  UI does not manufacture review evidence or implement general qualification.
- **Find saved review**: read a retained review by ID, including its decision,
  reason and reviewer. Successful saves expose the ID for later lookup.

Uncertain review writes retain one exact review ID, decision, reason and both
hashes. Retry confirms that request; a different decision cannot silently replace
it. Unfinished or uncertain reviews block panel navigation until finished or
discarded. Suspension aborts observation and preserves the draft; no automatic
write retry. Preparation failures advise checking saved state before retrying.

Ten UI checks and16 workspace backend checks pass, including exact uncertain retry, foreign-comparison rejection,
dirty navigation protection, independent-review failure, suspension, saved-review
lookup, paging and duplicate-click admission. The existing composed application-
service test also passes: separate worker/reviewer principals successfully save
and read an immutable review; a principal without manage scope is denied.
Memory backend and routing bytes are unchanged from338; reuse its69 memory checks,
14 memory UI checks,60 historical catalogs and native episode proof.

Native acceptance took22.359s. The original311 checkpoint remains byte-for-byte intact. One fresh checkpoint
and candidate captured the repaired workspace file, exercising the same bytes
under two snapshot owners; comparison showed no changes. The candidate was
browsed and reopened.
The same author was correctly denied approval, no review was recorded and the
draft was discarded. Successful independent review remains covered by the real
service fixture; no live second-principal/model review was run for this UI wiring.
Wide1600px/narrow1000px screenshots were inspected without horizontal overflow.
AR returned to Ready Chat with empty draft, no page errors and four zero resource
counts. No model calls, source edits, new agents, grants, automatic jobs or rebinds.
One immutable QA checkpoint and candidate remain; existing checkpoints/history are preserved.

Installation verified1,177 source and35 native
files in28.489s. Ready was60.03s from
launch. The first startup observation at66.049s still saw one active
process, with no cleanup needed. The subsequent resources342 read and native
workflow both confirmed zero resources. The failed initial receipt is preserved;
native342-acceptance-followup.json binds final acceptance to those later reads.
No process was forced closed and no restart repeated. These are operational
timings, not a controlled cold-start benchmark.

Evidence: `artifacts/qa/harness-readiness-20260907/linux-preflight340.json`,
`linux-preflight342.json`, `install-preflight342.json`, `native342-acceptance.json`,
`native342-workspace.json`, and `native342-workspace-wide.png` / `native342-workspace-narrow.png`.

**A340-01 closed:** native340 exposed an unchanged-content collision before any
candidate commit. Snapshot-specific owner/path values had been written into an
immutable shared-blob manifest.342 reuses only verified identical content and
keeps each path/owner in its snapshot and reference records. Existing provenance
is preserved, including imports from other authorities. A concurrent same-content
import is re-read and verified; corruption still blocks capture.

Exact retry now completes missing artifact references after a committed snapshot,
using its original timestamp. Cooperative scan/artifact cancellation and artifact
conflict/integrity errors retain typed service responses instead of an opaque
internal failure. Checks cover repeated/aliased content, older metadata, a racing
import, corruption and interruption between snapshot commit and reference writes.
This improves reference recovery; it is not full cross-store atomic publication
or reclamation, which remains A237-05. Native340's failed receipt and read-only
workspace340-state.json are retained. No candidate/review was committed by it.

The [scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md) retains A337-01 for
retained-data format admission before automatic rollback, A250-01 for semantic
memory/reclamation, A246-02 for specialist equivalence, A237-04/05 for retained
state and the broader A246-01/A258-01 program. General workspace registration,
preview process ownership and a full content/validation review flow remain open.
Ratings remain8/10 capability and7/10 dependable unattended operation.
