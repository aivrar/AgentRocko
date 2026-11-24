# Retained-data admission at the source handoff

Accepted **source346 / native197 / guardian171 / routing2.29.0 / discovery21**.
Source345 supplies the accepted backend;346 corrects presentation only.
Codex directly authored the harness changes. A337-01 is **partially addressed**;
automatic installed rollback is still open. A344-01 is closed before installation; A345-01 is closed in346.

The existing source readiness and handoff actions now inspect an explicit,
bounded declaration in the sealed candidate. No candidate Python is executed for
this check. The declaration currently covers capsule-memory database formats1–2
and document formats1–5; it is not a complete inventory of every retained store.

- Candidate readers must retain every format the active reader supports,
  including historical revisions that the current writer no longer produces.
- Every candidate write format must be readable by the active recovery build.
  This supports a reader-first update followed by new-format writes; it never
  authorizes dropping metadata or restoring an older, stale data snapshot.
- Missing, malformed, duplicate-key, oversized or changed sealed declarations
  cannot pass. Format and version lists are explicitly bounded. New or omitted
  stores require compatibility work instead of guessed admission.
- Independent qualification/review remain required. A handoff is refused when
  admission fails, and no journal handoff is saved on that rejection. Accepted
  handoffs retain both declaration hashes and the compatibility report.

Operations → Govern → Readiness and guardian handoff now shows pending checks,
source review, specific compatibility blockers and the remaining installation
boundary in ordinary text. Technical evidence is folded by default; exact handoff
review opens it. Buttons are shorter and completion feedback is inline.

## Evidence

- **25 backend checks**:24 retained passing compatibility/episode checks from344
  plus one composed source preparation/qualification/review/handoff/restart check
  from345. That composed check includes the existing three qualification gates
  (6 host and91 candidate behavioral regressions). No provider or model calls.
- **11 UI checks** pass, including pending/blocked feedback, declared-format
  limitations and ordinary self-awareness/governance controls.
- Source343 initially exposed an incomplete temporary test fixture: declared
  empty source directories did not survive real sealing. The fixture was fixed.
- Source344's real behavioral gate caught an unregistered JavaScript import in
  the new readiness UI. Source345 adds the explicit served route. The failed
  receipt is retained; this never reached the installed UI (A344-01).
- Installation verifies1,180 source files and35 native source files. Native
  startup acceptance passed. The read-only native check used the previously
  approved coding65 candidate, confirmed its missing declaration blocks a new
  handoff, opened exact evidence and inspected1600/1000-pixel layouts.
- Native controls took 19.13s. Final Chat has an empty draft,
  no page errors and zero active/process/activity/cleanup counts. No candidate,
  review, grant, routing binding, model invocation or memory record was created.
- Reuse338's historical catalogue and bounded-memory evidence and342's workspace
  controls; no full provider trial or repeated cold-start benchmark was run.

Receipts: artifacts/qa/harness-readiness-20260907/linux-preflight343.json,
linux-preflight344.json, linux-preflight345.json, install-preflight345.json,
native345-acceptance.json and native345-readiness.json. Screenshots:
native345-readiness-wide.png and native345-readiness-narrow.png in that directory.

## Remaining boundary

This is declaration-based admission at **source handoff**, not proof that every
future candidate implementation obeys its declaration. Actual reader/writer tests
and independent review remain necessary. Current runtime memory version admission
uses the same supported-version constants; real formats1–5 are saved/reopened in
the new regression test without rewriting historical hashes.

The installed native guardian must enforce compatibility for the exact active,
candidate and recovery bundle before switching files. The portable builder must
carry and independently qualify that evidence. Other retained-store declarations,
reversible migration where required, and the current model-led installed
build/health/rollback/original-task-resume chain remain A337-01/A246-01/HOV-09.
No automatic downgrade, migration execution, native guardian replacement, or
full-port/10/10 claim is made by this slice.

## Source346 visual correction

Screenshot inspection of345 found collapsed status line breaks: its inline style
was blocked by the existing style-src self policy.346 moves that style into
app.css. The policy is unchanged.11 UI checks pass; no backend check was repeated.
Native346 verifies computed white-space pre-line without an inline style, exact
legacy-candidate denial, folded evidence and1600/1000-pixel layouts in 19.786s.
Both screenshots were inspected. Final Chat remains Ready with an empty draft,
zero resource counts and no page errors. Source345's25 backend checks remain valid.

Additional receipts: linux-preflight346.json, install-preflight346.json,
native346-acceptance.json, native346-readiness.json, checks346-summary.json and
admission346-retained-qualification.json. The latter records six persisted
qualification logs for344's rejected build and345's corrected build.
