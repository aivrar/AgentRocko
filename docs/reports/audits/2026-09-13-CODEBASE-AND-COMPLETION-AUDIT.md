# Agent Rocko codebase and completion-process audit

Date: 2026-09-13. Installed baseline: source236, native197, guardian171,
routing 2.14.0. Codex performed this audit directly. No AR self-build, model calls,
application restart, production-code change, or live database scan/rewrite occurred.

## Conclusion

Yes: a structural audit was warranted before more incremental harness changes.
The main risks are inconsistent source provenance, retained-state growth without
a complete lifecycle, and a costly integration/evidence process. The inspected
concurrency and ownership mechanisms have real substance and should be preserved.
There is no evidence here that another broad scheduler rewrite is necessary.

The recent fragmentation repair was real and materially helpful, but it was a
one-time repair of retained files. It did not establish that a growing installation
will maintain the same startup performance indefinitely. The observed 52.118-second
cold launch is a useful measured baseline, not a universal 10/10 latency guarantee.

## What was checked

- Inventoried 392 Python/JavaScript files under src/agent_rocko, totaling 290,357
  lines. Reviewed the critical startup, storage, audit delivery, graph restoration,
  scheduler, provider, context, self-build and UI polling paths. This is a targeted
  codebase audit, not a claim to have manually reviewed every line or all four donors.
- Compared all 1,719 qualified-manifest entries against the workspace and the
  installed Python/UI/config/contract/packaging source projection. No mismatches
  were found in that installed projection. Compared 35 native197 build-receipt
  source files separately; the current native workspace matches all 35.
- Read the existing time review, current checkpoints and available receipts for
  batches 199-236. Reused accepted native/coding evidence instead of replaying it.
- Read only indexed first/last telemetry metadata and page/free-space metadata.
  No production COUNT, integrity scan, mutation, or archive-content export.
- Ran Ruff 0.15.21 for F821/F822/F823 against src/agent_rocko and packaging/linux:
  zero undefined/export/local-before-assignment findings. This is a narrow static
  check, not a full functional qualification or lint-clean claim.
- Used a disposable SQLite fixture to reject one suspected false positive:
  PERSIST is connection-local here; the next maintenance connection reports DELETE.
  The apparent journal-mode mismatch is not an open defect.

## Ranked findings and closure checks

### A237-01: Incomplete source/provenance synchronization (P1, confirmed)

The Linux installed source contains 11 native-host files that differ from the
native197 build receipt, including HTTP bridge/readiness code and tests. The current
workspace matches the receipt. The frozen source236 manifest also differs from the
workspace on 11 entries, partly overlapping this set; these are distinct comparisons.
Two newer native probe files are absent from the old manifest, which is why manifest
verification alone did not report them.

`qualify_bundle.py:19` inherits a previous source tree and overlays only declared
changes. Native host publication follows a separate path. `setup.sh:185` subsequently
copies the frozen native source into the installed source tree. These independently
correct checks do not establish one coherent product source baseline.

The default self-build source list also includes the guardian but omits the Windows
host (`production_self_build.py:123`). Thus ordinary Python/UI build evidence must
not be generalized to native-host self-building. The installed source intentionally
does not contain artifact-manifest.json; do not claim that absence alone is a bug.

Fix: reconcile the accepted component source snapshots and record their identities
in one release/source inventory. Check added and removed files, not only hashes of
old entries. Make native self-build support/omission explicit. Closure: installed
source, build receipts and published binaries map to the same accepted components;
a stale native-source fixture must fail the coherence check. This does not require
rebuilding or expanding native-host self-building merely to qualify Python/UI coding.

### A237-02: Telemetry capacity has no complete preservation/rollover path (P1, confirmed)

The retained telemetry file is 945,471,488 bytes, with latest sequence 517,971 and
first sequence 1. This is a sequence watermark, not a fresh exact row count. There
are 12,009 free4 KiB pages. Defaults stop telemetry appends at 1,000,000 events or a
2 GiB physical-file bound (`observability.py:40`, `:698`, `:774`). No telemetry
rotation/export-and-query continuation path was found in the inspected product.

Application-service audit failures do not fail the application invocation:
`application_services.py:1325` catches them, and the combined sink tries independent
logging/collector-failure reporting (`cli.py:779`, `observability.py:1120`). Thus the
future failure is loss of continued telemetry collection and degraded evidence,
not a proven immediate total application outage. The existing bound is valuable;
simply enlarging it or silently deleting history is not a repair.

Fix: define a bounded archival/rollover path that keeps search continuity and exposes
capacity pressure before the limit. Closure: a small fixture crosses a segment limit,
still retrieves old and new records, survives interruption, and rejects incomplete
archival without losing the original. Verify warning behavior separately. Avoid
rewriting the live945MB database merely to qualify this behavior.

### A237-03: Routine reads still generate permanent synchronous audit traffic (P1, measured)

UI status is a finite stream polled on an ordinary 10-second scheduler; a normal
source236 poll also issued an orchestrator read. Each invocation emits start and
terminal audit events. At that cadence, two reads generate approximately34,560
audit records per day of continuously active use, before other work. This is a
calculation, not a forecast of normal usage; hidden views suspend polling.

Source236 still recorded a 1.47s Settings start audit and 1.68s orchestrator completion
audit, including writer-lock waits. The first status request took5.51s while a warm
poll later took0.35s. This couples UI responsiveness, retained telemetry growth and
storage latency (`cli.py:764`, `observability.py:749`, `product-state-client.js:243`).

Fix: explicitly distinguish routine read observations from effect/authority audit
requirements, preserve required durable evidence, and reduce repeated collection or
batch only semantically compatible records. First determine the required semantics;
do not add an unbounded background queue or silently weaken audits. Closure: one
bounded slow-storage fixture proves request behavior, durable failure reporting and
bounded memory; compare writes per unchanged poll before/after.

### A237-04: Retained graph/history growth remains a startup and lifetime limit (P1/P2)

Checkpoint restore still verifies every journal event (`durable_agent_graph.py:688`)
and refuses streams above 1,000,000 events. The graph retains at most 2,048 capsules
(`agent_graph_contracts.py:20`); the current recorded graph has 258. No capsule
archive/removal lifecycle was found. These are good fail-safe bounds but are not
unlimited unattended-lifetime support. The generic terminal-stream deletion method
does not provide searchable archival continuity and is not an acceptable substitute.

Fix: document the supported retained-state envelope and provide safe archive/segment
boundaries when required. Keep whole-session search available. Closure: one representative
large retained-state fixture exercises restore, capacity warning and archive lookup.
Preserve full validation; do not promise constant-time full-history verification.

### A237-05: Artifact and self-build evidence have per-item bounds but incomplete total lifecycle (P2)

`harness_artifacts.py:16` bounds each blob at 2 MiB; graph archives can span multiple
blobs. Content-addressed reuse is sound, but this store has no aggregate byte quota
or reference-aware reclamation interface. Repeated checkpoints/candidates can grow
retained disk usage. This audit did not recursively measure all artifact trees or
prove an existing leak. Deleting files based on age alone risks breaking evidence.

Fix: account for retained evidence and ownership, expose disk pressure, and add only
reference-aware archival/reclamation. Closure: referenced evidence always remains
retrievable and a deliberately exhausted storage budget produces a bounded, useful
failure before a task strands ownership.

### A237-06: CLI release discovery unnecessarily remains in the startup critical path (P2)

`cli.py:1445` calls native_cli_updates.refresh synchronously before model/fabric
construction. `refresh` checks both official authorities concurrently, but its local
cache is fallback data rather than a freshness gate. Every startup calls it; previous
phrasing "when due" was too strong. The source236 stage took1.24s; an earlier stage
took15.38s. The code correctly documents that synchronous OS DNS is not preemptible.

Fix: give this read-only discovery an explicit freshness policy or a bounded owned
lifecycle outside initial readiness. Retain visible version/check-age/error state
and explicit installation behavior. Closure: fresh, stale and unavailable authority
fixtures demonstrate that ordinary startup is not held hostage by update discovery.

### A237-07: Declared Python compatibility differs from actual imports (P2, confirmed)

`pyproject.toml:10` advertises Python>=3.10, while mandatory paths use tomllib,
datetime.UTC and BaseException.add_note (3.11+ facilities). The deployed product is
qualified on its own3.14.7 interpreter, so this is a packaging/support-contract gap,
not evidence of a current deployed-interpreter failure.

Fix: state and enforce the actual supported interpreter boundary. Do not install
older interpreters just for this audit. Closure: package metadata, installer and
documented/tested runtimes agree; unsupported environments fail early and clearly.

### A237-08: Qualification/evidence workflow creates avoidable integration cost (P1 process)

The QA directory has 7,461 top-level files: 1,394 Python helpers and 1,088 PNGs.
Those are cumulative counts, not proof each file was waste. The previous9.5-hour
review already recommended reusable helpers and one final install per bounded slice.

Available primary receipts for batches 199-236 show:

| Receipt category | Count | Sum of recorded minutes | Failed primary receipts |
|---|---:|---:|---:|
| linux-preflight | 38 | 6.14 | 11 |
| install-preflight | 23 | 11.68 | 0 |
| native | 22 | 68.69 | 8 |

These totals overlap and exclude some retries/alternate observers; they are not an
elapsed-time accounting. In particular, `qualify_bundle.py:21-36` copies and hashes
the source BEFORE its timer starts. Qualified-test seconds therefore omit part of
the build/validation workflow. Existing native acceptance did not always measure
launch-to-ready from the launch timestamp; source236 now does.

Own execution mistakes also contributed: guessed filenames, shell quoting/path
errors, copied observer assumptions, early failure attribution without reading
existing stage markers, and repeated creation of nearly identical helpers. These
are process defects to correct, not model failures or reasons for product rewrites.

Fix: use the existing generic helpers, separate cold launch from warm-view/fault
acceptance, time preparation through completion, batch related fixes into one
qualified install, and run a fresh coding trial only when a changed execution path
requires it. Closure: one slice has one objective, one integrated install by default,
one scoped acceptance receipt and a concise, complete time account.

### A237-09: Reference-file growth and encoding obscure current truth (P1 process/P2 tooling)

The scorecard is 1,025,538 bytes/11,472 lines; directives 892,195 bytes/11,119 lines;
remaining-gaps 125,321 bytes/1,765 lines. They repeat historical current-state blocks.
The cold-start report has two actual mojibake markers from a Windows helper using
read_text() without explicit UTF-8. Some console-only odd text was merely PowerShell
decoding, which is not the same defect.

Fix: keep the requested scorecard authoritative, with a short current open-issue
index and links to immutable reports. Preserve existing history. Use explicit UTF-8
in every reference reader/writer. Closure: one current issue inventory, no contradictory
status claims, old evidence still accessible, and round-trip Unicode verification.

## Healthy mechanisms to keep

- Source236 Python/UI installation matches the qualified snapshot; current native
  source matches its separate native197 build receipt. The issue is cross-component
  baseline composition, not arbitrary unexplained Python edits.
- Recursive supervision uses a bounded thread pool, checks actual available worker
  capacity, commits completed outcomes promptly and enables dependent work before
  unrelated workers finish (`recursive_operation_supervisor.py:744`, `:999`, `:1048`).
  Global provider/resource limits intentionally cap concurrency; raising every limit
  would not establish faster or safer execution.
- UI polls do not overlap, back off on failure and suspend with hidden views.
  Source236's unchanged directory uses the existing verified change token and does
  not repeat pagination. No new DOM leak was demonstrated by this audit.
- Native launch retries are bounded and shared with the request deadline. Historical
  accepted recovery/context/ownership cases remain evidence; no model-role retests
  or arbitrary retry expansion were needed for this audit.
- Hash validation, fences, immutable evidence and explicit unknown ownership are
  valuable. Do not replace them with guessed recovery or cached unverified truth.

Large modules (app.js 9,458 lines, orchestrator_fabric.py 6,926, model_harness_runtime.py
4,790) make review and changes more expensive. Extract a responsibility only where
a concrete fix needs that boundary; a broad cosmetic refactor is not a readiness gate.

## Recommended sequence before resuming general self-building

1. Repair source/provenance synchronization and make the current open-issue/evidence
   index concise. These prevent work against the wrong baseline and repeated diagnosis.
2. Address telemetry capacity and routine audit/write pressure together, with small
   offline fixtures and preservation guarantees. Define storage/replay limits openly.
3. Group the startup freshness and runtime-metadata corrections into the same release
   if their focused checks are independent. Record longer-term artifact/capsule lifecycle
   work explicitly rather than silently adding it to every coding smoke.
4. Run one installed native acceptance and one representative coding workflow only
   after the integrated fixes are ready. Reuse accepted provider/containment evidence.

Use supported-lane acceptance rather than a vague perfect score: a task completes or
reports a truthful bounded failure; review/repair follows saved authority; interruption
does not duplicate effects; resources settle; history remains queryable; the UI stays
usable; and source/evidence identities match. Novel failures are tracked with a concrete
closure condition. No claim of universal 10/10 or full four-distro completion is made.

Evidence is in artifacts/qa/harness-readiness-20260907:
codebase-audit237-inventory.json, codebase-audit237-probes.json,
codebase-audit237-ruff.json and codebase-audit237-summary.json. Earlier cold-start
evidence and docs/reports/harness/2026-09-10-NINE-HOUR-SLICE-TIME-REVIEW.md are reused, not rerun.
