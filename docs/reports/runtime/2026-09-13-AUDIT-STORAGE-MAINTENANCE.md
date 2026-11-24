# Audit storage maintenance — September 13, 2026

Direct Codex harness work. No application repair or model task is assigned to AR.

OBS-LEGACY-INDEXES-202: the installed telemetry store still has all 17 full identity
indexes, despite new stores using indexes that omit NULL identities. Read-only
metadata measured 944,361,472 bytes, last sequence 481,034 and no free pages.
Every sparse event therefore updates indexes for absent identities. Source201's
saved startup trace includes audit deliveries of 8–13 seconds, with both lock
waiting and disk writes contributing. Fabric initialization separately took
42.608s, including 28.515s at master-capsule initialization. Index maintenance
cannot be assumed to eliminate that separate startup work.

Source202 adds an explicit maintenance module, invoked while the app is stopped:
`python -m agent_rocko.observability_maintenance --database PATH --timeout-seconds 120`.
It requires an existing regular SQLite database, validates the schema and all
known index definitions, and replaces only legacy identity indexes in one FULL
synchronous, DELETE-journal transaction. Event rows, generation, collector state,
uniqueness constraints and pagination remain unchanged. SQL work and lock waits
have a time budget; filesystem synchronization can take longer. The page cache
is limited to 8 MiB and temporary sorting uses files. The change is explicit and
idempotent; application startup continues to avoid index rebuilding. Freed pages
are reusable; the database file is not compacted or vacuumed.

OBS-INCIDENT-ACCOUNTING-202: the operation-log observation adapter previously
committed an incident and its collector accounting in separate transactions.
This adds a durable write and can leave the accepted count incomplete after an
interruption. It now uses the same atomic append/accounting path as application
audits. Exact event replay does not increase accepted counts. Multi-domain partial
delivery counts committed events once, marks partial failure once per collector,
and preserves the original error if failure reporting also fails. The collector
watermark now identifies the exact committed domain event rather than only the
parent operation-log record. No new background queue or durability reduction.

Qualification: 53 focused checks passed in 19.929s including runner overhead,
no surviving threads. Checks cover unchanged rows/generation/collectors, index
query plans and pagination, reopen/idempotence, failed CREATE rollback, time-budget
rollback, unknown-schema-index refusal, bounded busy-reader waits, atomic incident
commit counts, failed collector updates, partial multi-domain delivery, and existing
audit/capacity/timing tests including the controlled process-exit transaction test.

Source202 is installed and verified (22.963s). Offline maintenance completed in
25.359s after a byte-verified portable backup (585.252s). All 481,600 event sequence
IDs and stored hashes match before/after, as do collector records and generation.
All 17 identity indexes now omit NULL entries. Maintenance freed 28,501 pages
(111.33 MiB) for reuse without deleting events or shrinking the file. The complete
helper took 612.577s. No model calls were made.

Native startup was measured once after maintenance. The idle distro was
terminated normally before launch to avoid leaving the maintenance scan in its
Linux page cache. Host/device caches were not controlled, so this is an operational
comparison, not a controlled benchmark.

Native acceptance PASSED automatically: Ready 178.825s, full acceptance 230.052s,
policy 2.14.0, no page errors, empty draft, and all four work/process/cleanup counts
zero. Screenshot native202-chat.png was visually inspected: native Chat is rendered,
Ready and empty. No assisted Settings retry or model call was needed. Compared with
source201 (173.490s / 220.452s), this run demonstrates NO startup speed gain.

STARTUP-AUDIT-LATENCY remains OPEN. The saved startup202-after.json trace contains
a Settings rejection audit taking 16.394s (operation-log delivery 11.198s plus
application observation 5.196s). An incident append spent 7.662s waiting for its
lock and 2.224s committing; the Settings start append waited 7.103s for its lock.
Fabric startup took 42.211s, including 35.434s at master-capsule initialization.
The incident sink fix is verified atomic and avoids one commit per event, but
these results do not establish acceptable total audit latency. These are selected
slow diagnostics, not the latency distribution of every application request.

Next performance work should isolate the remaining serialized audit writes and
master graph initialization using these saved diagnostics before another model
trial. Preserve durable records, existing time bounds and canonical ownership.
Do not repeat this migration or backup, rerun the same 53 checks, or claim broad
unattended readiness from a successful native launch. The known stale delivery
prose is still visible in the historical chat and remains separately tracked.

Baseline evidence: startup202-before.json, observability202-metadata.json and
native201-acceptance.json. Prior startup: Ready 173.490s / full acceptance 220.452s.
Other harness gaps remain in the authoritative readiness scorecard. No 10/10 claim.

STORAGE-READS-202: the source database has 20,048 filesystem extents. During backup,
Windows reported about 1.9 MB/s reads on E:, with roughly 47 GiB free host RAM and
50 GiB available in WSL. The first copy across the Windows/WSL boundary was stopped
before migration; its partial file is explicitly incomplete and must not be used
for restoration. A same-volume copy was also slow, correcting the initial guess
that the transfer boundary alone explained the delay. Fragmentation is consistent
with poor read performance, not proof of a sole hardware cause. No storage-driver,
global WSL, memory, antivirus or disk configuration changes are being made.

The replacement backup is inside /var/lib/agent-rocko/backups. Windows registration
confirms this distro's BasePath is E:\AgentRocko, so the backup remains portable.
Current migration receipt: observability202-maintenance-portable.json. The original
interrupted receipt is retained separately and does not represent a migration.
