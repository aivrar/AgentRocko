# Bounded graph export and startup follow-up — September 13, 2026

Source223 is installed, identity-verified and accepted in the native app. Codex directly authored the harness change;
AR did not repair its harness. No model calls, paid endpoint spending, or live
coding trial replay occurred. The runtime remains portable on E:.

GRAPH-SNAPSHOT-SIZE-203 is partially closed: valid large graphs now support
canonical streaming export and their normal SHA256 method. Previously sha256()
called to_json(), so the small-document 2 MiB limit also prevented hashing the
valid 3,794,416-byte captured graph. The new iter_json() uses Python's standard
JSON encoder and emits coalesced byte chunks of at most 64 KiB. sha256() consumes
those chunks without allocating a complete encoded document. Canonical key order,
UTF-8, escaping and digest identity are preserved.

The graph's existing validation and to_json()/from_json() 2 MiB limits remain.
An export consumer owns its destination and cumulative byte budget. The iterator
does not open files, acquire processes or own background work; closing it early
does not change the immutable snapshot. It still constructs the graph's ordinary
dictionary projection and encodes individual JSON tokens, so this is not a claim
of constant total memory independent of graph size. Byte chunks can split UTF-8
characters and are documented for binary writing or incremental decoding.

No full-document API limit, model context limit or persistence event bound was
raised. This adds a contract-level streaming primitive; a user-facing archive
download, bounded streaming import and verified durable checkpoint design remain
separate open work. No startup improvement is attributed to this change.

Qualification: 27 focused tests passed in 2.00s (3.553s including runner overhead),
with no surviving threads. Coverage includes exact compatibility with existing
canonical documents, Unicode, escapes exceeding a chunk, a valid graph above
2 MiB, retained small-document rejection, changed-revision digest identity, early
iterator closure, and existing durable graph and scheduler behavior.

The previously captured isolated graph fixture was reused without reading or
writing canonical live history. Its 252 capsules and 2,009 graph revisions export
as 58 chunks, maximum 65,536 bytes. The 3,794,416-byte export took 0.134s and its
normal SHA256 exactly matches the prior independent reference:
`af5ef497ac4a68fcdc39a937277bdb65beb2e97e0cc1bc4864e4c11d37814a80`.
An explicitly size-bounded trusted-fixture round trip preserved the exact snapshot.
Replay, export, hashing and round-trip verification together took 3.804s. This
does not modify the public from_json() input limit or prove cold-start speed.

Startup follow-up on installed source222: a warm native 25-row Product State read
spent 17.719ms collecting operations, 2.908ms collecting artifacts and 0.642ms
collecting graph state; total collection 21.271ms within a 1.550s request. Existing
response timestamps provided the measurement without production instrumentation.
The earlier initial request took 13.099s. These different cache conditions do not
establish a cold-start cause or justify a broad collection rewrite. Storage/audit
latency and cold graph restoration remain open.

QA observer limitations are retained: passive SSE body retrieval was unavailable
through CDP; the first explicit JSON observer expected the wrong collection key.
The corrected observer used the documented nested collection fields and saved the
response before analyzing it. Two explicit product reads were issued in total.
These were helper issues and no production failure was inferred from them.

Normal native shutdown confirmed zero resources and exact app/distro exit.
Installation took 75.524s; installed identity verification passed.
Manifest SHA256: `c2c812ce81a2366b437525d1a292dac8c6024c113dca0fb7ec3292143d3335b1`.

Native acceptance passed in 158.101s, Ready observed after
135.403s. Policy2.14.0, native197 and guardian171 remain.
Idle Chat has an empty draft, no page errors and all four tracked resource counts
zero. The native screenshot was visually inspected. Source222's unchanged
repair-round UI evidence was reused; no repeat of trial64/65 or the provider suite.
Startup remains slow; differences between launches are not a proven speedup.

Remaining harness work: startup/storage latency; complete bounded graph archive
and restore/checkpoint integration; unsupported legacy/out-of-containment recovery;
the unexplained historical interpreter crash; and broader unattended model
reliability. Ratings remain 8/10 capability and 7/10 dependable unattended use,
not completion percentages. Full TQ or four-distro completion is not established.

Evidence is under `artifacts/qa/harness-readiness-20260907`:
`product223-single-read.json`, `product223-single-read-snapshot.json`,
`linux-preflight223.*`, `graph223-qualified-export.json`, `graph223-export.json`,
and the preserved `graph203-before.json` reference.

Installed receipts: `install-preflight223.json`, `native223-acceptance.json`,
`native223-chat.png`, and `startup223-saved-trace.json`.

COLD-STATE-AUDIT-DEADLINE-223 OPEN: native acceptance succeeded after the existing
startup recovery path, not on the first state refresh. That first browser request
ran 15.009s, reaching its configured 15-second limit. Saved server logs identify
the same first product-state stream completing collection/emission at 13.085s,
then spending a further 3.871s on completion-audit delivery (including 3.058s in
SQLite commit). Its start audit also took 2.401s. The later browser refresh took
1.839s and restored Ready. This is concrete evidence that terminal audit latency
can exceed the remaining client budget despite an already-produced snapshot.
It is retained as a startup/audit issue; the successful acceptance does not close
it. No increased deadline, early success publication or weaker audit commit was
introduced. Next storage work should address commit cost and preserve recovery,
backup and portable-file behavior; do not repeat broad model trials for this.
Evidence: `startup223-cold-product.json` and `native223-acceptance.json`.
