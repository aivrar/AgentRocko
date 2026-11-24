# Telemetry rollover and retained search

Source240 is installed, identity-verified and accepted through the native Windows app.
Codex implemented this directly; no AR self-build or model calls were used.

The A237-02 implementation retains the original telemetry event table and writes
new events into bounded SQLite segment files. It does not copy or delete the old
history. Generation, global sequence, event identities and source cursors continue
across files. Search, trace, pagination, summary and duplicate detection cover the
registered segments. An indexed capacity endpoint avoids scanning event payloads.

Production rollover targets are 100,000 events or 128 MiB per segment, with at most
eight files including the original coordinator. The 128 MiB value is a rollover
target checked before append; an individual transaction can pass that target.
The existing **2 GiB aggregate database budget is enforced before commit** across
all registered files. No automatic deletion or unlimited retention is promised.
SQLite journals are separate, transient storage with an 8 MiB retained-journal
limit per file; that retained limit does not bound an in-progress rollback journal.
Existing larger legacy event tables remain intact and roll forward into a new file.

## Atomicity, recovery and compatibility

The coordinator, active segment, segment index and collector accounting participate
in one SQLite transaction. Main storage uses EXTRA durability and attached files
require at least FULL; every database uses rollback journaling. SQLite documents
atomic commits across attached databases under these conditions. No separate custom
transaction log or asynchronous write queue was added.
[SQLite ATTACH](https://www.sqlite.org/lang_attach.html),
[SQLite atomic commit](https://www.sqlite.org/atomiccommit.html).

On first rollover the coordinator becomes store format2. Older releases must refuse
that store instead of silently reporting only the original file as complete history.
Event/public API schema remains1. Code rollback therefore needs a reader supporting
store format2; reverting to source237 is not a supported way to read new segments.

Segment filenames are relative to the coordinator's directory. A closed backup or
portable move must include the **complete telemetry directory**, not just the original
sqlite3 file. This does not implement a full live-runtime backup orchestrator.
Interrupted creation can leave an empty unregistered file; it is recovered through
SQLite and reused only if empty. A populated unregistered file, missing registered
file, mismatched generation or inconsistent sequence boundary causes an explicit
failure. Such files are never overwritten or silently omitted from a successful read.

## Capacity feedback

Settings/System has a compact telemetry storage panel showing database bytes,
aggregate budget, segment count and rollover targets. It distinguishes normal,
near-capacity, exhausted and unavailable observations. At capacity, existing history
remains queryable while new collection fails explicitly. A failed storage observation
does not hide the rest of Settings. Capacity reads run on view entry/refresh; no new
continuous background poller is introduced.

## Qualification

The final frozen bundle passed 101 Python checks and 14 JavaScript UI checks. Coverage
includes cross-segment queries and filters, unchanged generation, pagination,
idempotent duplicate replay, conflicting identities, concurrent writers, retained
summaries, byte-triggered legacy rollover without COUNT, aggregate-budget rollback,
capacity warnings without history scans, missing/wrong files and directory relocation.

Controlled child processes exit before or after commit. Tiny SQLite cache/spill
settings force actual segment pages to disk before the pre-commit exit; recovery
keeps registration, event and collector accounting together. These are interruption
fixtures, not simulated hardware failure during every internal SQLite commit phase.

Preliminary qualification238 stopped because the first spill fixture had not forced
pages to disk. Qualification239 stopped on an old diagnostic test's unqualified SQL
prefix after the implementation began using explicit schema names. The fixtures
were corrected; final240 passed. UI checks also corrected response-error wrapping
and the Settings diagnostic callback signature before installation. Only240 was
installed; no repeated model trials or production data rewrite were used.

Final qualification took 12.927s including source preparation. Installation plus
source/runtime identity verification took 30.073s, checking 1,163 installed source
files and the 35-file accepted native source inventory. Narrow undefined-name static
checks passed. Native197, guardian171, routing 2.14.0 and portable E: remain.

Before activation, the original database was 945,471,488 bytes with last sequence
518640. Its generation and indexed first/last event identities and hashes were
recorded without a full history scan. After activation, the original database kept
that same byte length, generation and first/last event hashes. Its event high watermark
remains 518640; the new segment starts at 518641. This is indexed boundary evidence,
not a claim that the entire live database was rehashed or copied.

Native acceptance passed with no page errors, an empty Chat draft, Ready, and all
four resource/cleanup counts zero. Launch-to-Ready was 49.739s after installation;
this was not a cache-controlled cold benchmark. The focused Settings/search check
took 6.317s. One real API query returned sequences **518640, 518641, 518642**, crossing
the original/new file boundary under the unchanged generation. Settings showed
901.8 MiB of 2,048 MiB, two of eight segments and normal capacity. The native screenshot
was inspected, and the app was returned to Chat/Ready. No further model or broad
provider trials were necessary for this storage change.

Evidence directory: `artifacts/qa/harness-readiness-20260907/`. Current receipts:
`linux-preflight240.json`, `linux-preflight240.xml`, `install-preflight240.json`,
`install-preflight240-run.json`, `telemetry240-before.json`, `telemetry240-after.json`,
`native240-acceptance.json`, `native240-telemetry.json`, `native240-chat.png`, and
`native240-telemetry.png`.

Current issues and readiness ratings remain in
[the scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md). This storage change does
not close graph/capsule lifecycle, aggregate artifact lifecycle, full runtime backup
or stale-cache startup discovery isolation, and it does not establish 10/10 readiness.
