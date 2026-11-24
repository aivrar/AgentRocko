# Audit writer lifecycle - September 13, 2026

WITHDRAWN EXPERIMENT. Source203 was installed and verified, but full native
acceptance failed and no startup gain was demonstrated. The exact source202
backend was restored as source204, verified by hash without rerunning its tests.
Source205 subsequently changes only UI startup ordering. Source203 installation
took 42.262s; source204 restoration took 36.807s, both verified successfully.

OBS-WRITER-CACHE-203: telemetry opened and closed SQLite on every append. Each
connection discarded its page cache, requiring repeated B-tree page reads.
Source202 diagnostics recorded several-second lock waits and durable commits.
The server now owns one lazily opened writer connection under the existing append
lock. It requests an 8 MiB SQLite page cache, keeps FULL sync and DELETE journaling,
and never retains a transaction between appends. Independent reads remain short.

Explicit ownership is opt-in for other ObservabilityAuthority callers; existing
short-lived uses retain their behavior. The server closes its writer after normal
shutdown or handled startup failure. Failure/interruption closes and discards the
writer, rolling back unfinished work without replaying an uncertain write. Future
explicit appends can open a new connection; a closed authority refuses appends.

GRAPH-REPLAY-203: a read-only capture of the live graph's exact stream was inserted
into an isolated replay fixture using the normal event-store schema. No canonical
events or command records were changed. Its 2,009 revisions / 252 capsules replay
in 2.733s with cProfile enabled. Earlier message-size caching optimizations are
already present. This corrects the initial inference from an older profile: the
current 35.434s master-capsule startup delay cannot be explained by the measured
CPU replay cost alone. The isolated copy and live cold store have different I/O
and cache conditions; no cold-start improvement is inferred from this profile.

GRAPH-SNAPSHOT-SIZE-203 OPEN: profiling exposed a valid full graph JSON size of
3,794,416 bytes, above the 2 MiB AgentGraphSnapshot.to_json()/sha256() limit. The
first helper run stopped at that hash call after successfully capturing the
stream; it did not change live state. The helper then reused the captured fixture
and computed a streaming comparison hash. Directory/paged views remain usable.
No production failure has been attributed to this export contract gap. Preserve
the finding for bounded export/checkpoint design without inflating model context.

Qualification: 48 focused tests passed in 8.604s including runner overhead, with
no surviving threads. New checks exercise one lazy writer across multiple threads,
no transaction between appends, FULL sync and cache settings, idempotent closure,
close waiting for an active append, original-error preservation and failed writer
discard, interruption rollback, and external writer/capacity visibility. Existing
atomicity, capacity, incident and timing checks remain passing. Controlled abrupt
process exit was checked with both short-lived and reused connections.

Native source203 acceptance FAILED: Ready took 180.511s, then the self-model read
timed out; the full check ended at 210.525s without a policy/resource acceptance.
Settings rejection audit delivery reached 18.336s, and selected append lock waits
reached 11.008-12.563s. Fabric initialization was 28.570s including master-capsule
22.201s, so uncontrolled storage/cache variation remains material. No startup
performance improvement is claimed and the extra writer lifecycle was withdrawn.

The failure screenshot was visually inspected. A later ordinary shutdown confirmed
all four tracked resource counts zero and exact native/distro exit. The shutdown
helper initially assumed Chat was already selected while the failed acceptance
had left Welcome visible; the helper now explicitly navigates to Chat before its
preflight. That helper failure issued no shutdown or model request. Source204
reused the exact source202 manifest and its 53 passing checks; no tests were run
for that identical rollback. The app remained stopped for source205 installation.

Evidence lives under
artifacts/qa/harness-readiness-20260907: graph203-before.json,
linux-preflight203.*, install-preflight203.*, native203-acceptance.json and
startup203-after.json. The baseline source202 Ready time is 178.825s and full
acceptance 230.052s. No model calls or unrelated application repairs are planned.
