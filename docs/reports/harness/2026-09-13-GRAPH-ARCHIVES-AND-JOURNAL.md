# Graph archives, startup recovery and durable audit storage — source227

Codex authored these harness changes directly. No AR self-build, new model trial,
local inference or hosted spend. Portable E: runtime retained. Sources224–226 are
one combined installation over223. Source226 installed/identity-verified in35.440s
and native-accepted in 204.932s, Ready 180.671s, no page errors, empty Chat, all four
resource counts zero. Source227 follows a concrete native finding; installed and
identity-verified in 22.807s, native-accepted in 135.605s, Ready 112.643s.
The app is back in idle Chat with an empty draft, no page errors and all four
tracked active/uncleared resource counts zero.

## Completed implementation

- Observability uses SQLite's standard retained rollback journal (`PERSIST`),
  `synchronous=EXTRA`, short-lived connections, and an 8 MiB retained-journal cap
  after commit. Atomic audit event and collector accounting remain one transaction.
  No WAL, persistent writer thread, database migration or request deadline change.
- Whole graph snapshots can exceed the existing 2 MiB single-document interface.
  `AgentGraphArchive` streams canonical JSON into existing immutable artifacts of
  at most 2 MiB each. A manifest anchors their order, sizes, graph identity, revision
  and canonical SHA-256. The complete archive including manifest is capped at
  64 MiB. Restoration verifies every artifact, total size, canonical digest and
  graph validation. Memory is bounded by this document budget and Python graph
  objects; this is not a constant-memory restoration claim.
- Explicit `orchestrators.manage` action `archive_graph` saves one fully authorized
  graph snapshot. It shares the full graph read's visibility checks; directory-only
  access does not permit exporting hidden mailbox content. Cancellation/deadlines
  are checked during serialization and before publishing the manifest. An
  interrupted save may leave reusable immutable chunks, never a partial manifest.
- Native Chat → Evidence → **Save graph** reports saving, failure or the saved
  revision inline, with a collapsible archive reference. No toast, background timer,
  auto-save, process launch or workflow dispatch was added.
- Native226 exposed an availability mismatch: this account cannot read every
  historical private agent, so the API correctly returned403. Source227 includes
  a permission-derived directory flag and disables Save with an explanation before
  a futile request. Server authorization still rechecks the actual captured graph.
  No grants were changed and no private content was exposed. Authorized archive
  save/restore passed on isolated graph fixtures; successful whole-graph save from
  this restricted live UI is not claimed.
- `STARTUP-DUPLICATE-TIMEOUT-227`: native226 showed two immediate initial settings
  timeouts contending with the first Product State refresh. Rejection audit delivery
  took11.912s and14.620s, including5.927s/7.934s lock waits in the telemetry writer.
  Source227 does not immediately repeat a timed-out initial settings read. Existing
  one-shot recovery waits for Product State readiness. Other migration errors keep
  their read-only fallback; abort, disposal and mutation-epoch guards remain.
- Native227's archive availability check passed in 9.463s. Save was disabled with
  its permission explanation, no archive POST was issued, no page errors occurred,
  and the screenshot was visually inspected. The app returned to Chat. The earlier
  403 receipt is preserved as the reason for the change, not relabeled as success.
- Offline `save`, `verify` and `restore` commands publish only complete new files.
  Existing outputs are never overwritten. Restoration produces graph data for
  inspection; it does not replace a running authority or restart work.

## Qualification

- Source224: 34 journal, atomic audit, abrupt-exit and closed-copy checks passed;
  3.44s pytest / 4.120s runner. No surviving threads.
- Source225: 14 archive/API checks and 15 existing workspace UI checks passed;
  5.031s combined runner. Source226 adds cancellation and canonical-byte checking:
  15 affected archive/API checks passed in 2.70s / 2.854s runner. Unchanged UI
  evidence225 is reused.
- Saved isolated 252-agent / 2,009-revision snapshot: 3,794,416 bytes archived,
  verified and restored byte-for-byte in 2.156s total on E:. Canonical digest:
  `af5ef497ac4a68fcdc39a937277bdb65beb2e97e0cc1bc4864e4c11d37814a80`.
  No live graph or task history mutation.
- Private fresh-database journal comparison (16 atomic audits per run, alternating
  DELETE/PERSIST/PERSIST/DELETE): median 6.383/5.672/5.433/6.294ms. This modest
  fixture gain is not proof of cold startup or live disk performance improvement.
- Receipts: `artifacts/qa/harness-readiness-20260907/`:
  `linux-preflight224.json`, `linux-preflight225.json`, `linux-preflight226.json`,
  `journal224-comparison.json`, `graph226-qualified-archive.json`.
- Source227: one focused permission/API regression and58 workspace/settings UI
  checks passed,7.079s combined runner. The checks cover the removed premature
  timeout retry, existing one-shot recovery, cancellation, stale results and disposal.

## Manual use

Save from the native Evidence panel or invoke the existing authenticated API:

```json
{"action":"archive_graph","max_bytes":67108864}
```

POST this body to `/api/v1/orchestrators/actions`. The response contains an `archive`
reference. Save that object as JSON to use the offline commands. Do not expose
authentication credentials in scripts or logs. All page files must be retained
alongside the manifest; the small reference file alone is not a backup.

With the installed AR Python environment and the actual managed artifact root:

```text
python -m agent_rocko.agent_graph_archive verify --archive-root ARCHIVE_ROOT --input reference.json
python -m agent_rocko.agent_graph_archive restore --archive-root ARCHIVE_ROOT --input reference.json --output new-graph.json
python -m agent_rocko.agent_graph_archive save --archive-root ARCHIVE_ROOT --input graph.json --output new-reference.json
```

`ARCHIVE_ROOT` is the chosen managed artifact directory, not a hard-coded machine
path. Existing context checkpoint artifacts, transcripts, workflow event journals
and searchable history remain separate authorities. A graph snapshot preserves
checkpoint references; it does not bundle their referenced contents or constitute
a complete runtime backup.

## Remaining boundaries

`GRAPH-SNAPSHOT-SIZE-203`: bounded hashing/export/save/verify/offline data restoration
implemented; full runtime backup and automatic graph-checkpoint startup restoration
are not implemented. Such restoration requires event-chain and resource-ownership
reconciliation, not loading an old snapshot and continuing its work.

`COLD-STATE-AUDIT-DEADLINE-223`: source226's first state read again hit its15s limit
(15.020s browser); the later9.076s request recovered. The first settings audit alone
spent3.264s on duplicate lookup and1.224s inserting, plus0.912s commit. The first
Product State start audit took 5.339s. These costs include cold index/data access and
writer contention, not just journal deletion. No startup gain is attributed to the
journal change. Source227's first settings read succeeded in 4.309s; first Product
State refresh succeeded in 14.119s. The matching server completion was 12.706s,
followed by 1.103s completion audit; its start audit took 2.406s. There is only
0.881s browser deadline headroom, so the wider startup issue remains OPEN.
The initial settings request succeeded on this launch: the removed timeout retry
branch was verified in regression, not exercised here. Different cold starts also
had different graph restoration times (19.594s latest); the observed launch time
improvement is not an isolated attribution to one code change. No forced migration,
large database copy, deadline inflation or unverified storage tuning.

Final receipts additionally include `install-preflight227.json`,
`native227-acceptance.json`, `native227-archive-ui.json`,
`native227-archive-restricted.png`, `startup227-cold-product.json` and
`startup227-saved-trace.json`. No additional restart/model replay was run simply
to seek a more favorable timing.

Legacy records lacking durable ownership and arbitrary external Windows processes
remain outside automatic Linux CLI-tree recovery. Do not kill or replay them based
on a guessed PID. Existing source170 containment qualification remains evidence for
supported Linux CLI recovery.

The historical Python interpreter crash has no established root cause. Fault stack
capture and bounded private log retention are already installed. Controlled recovery
checks do not prove that an unreproduced interpreter failure is fixed.

Full runtime backup is a separate capability boundary, not a new harness acceptance
requirement introduced by these archive changes. Automatic graph checkpoint
activation remains unimplemented; normal event replay is still the verified
authority. Replacing it would require its own reconciliation design and evidence.

Unattended coding reliability remains bounded evidence from accepted trials64/65,
not a universal model guarantee. No rerun of those trials or provider222 checks.
Ratings remain 8/10 capability and 7/10 dependable unattended.
