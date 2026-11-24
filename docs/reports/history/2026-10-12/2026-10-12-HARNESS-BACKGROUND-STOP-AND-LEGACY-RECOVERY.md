# C993: background Stop and older cancellation recovery

The larger harness operation continues. These are source fixes; no distribution
build or activation took place. The H2i live trial ran the earlier C989 source.

## Changes and boundaries

- Chat can cancel the single working request reported by its existing activity
  watcher even when its transcript notification is missing. It uses the same
  authenticated cancellation API and exact capsule, session and request IDs.
  Multiple remote requests are not guessed. A requested stop is shown as pending,
  never as completed; drafts are preserved and failed requests remain actionable.
- A durable workflow stop can be settled after restart even if an older version
  prematurely saved a completion receipt. Cleanup follows the existing exact
  operation and its authority. The immutable receipt is not rewritten or trusted
  as authorization; a foreign/conflicting receipt remains rejected afterward.
- Permanent mutation contention still reaches the existing bounded cleanup-failure
  state, without claiming cancellation or starting another worker. The 30-second
  drain allowance is per driver invocation, not a durable cross-restart deadline.

## Verification and self-audit

The legacy regression failed in both before-fix cases. On final source, 35 tests
passed in 41.70 seconds across legacy cancellation, pending cancellation and the
workflow runtime. The tests hold the real mutation lease, restart the coordinator,
verify no model calls, compare immutable receipt contents, and check both eventual
settlement and permanent contention.

UI validation covers 127 distinct cases across the selected suites: 125 passed
in the initial final-production run; two test expectations were corrected, then
the affected 40-case file passed. These runs overlap and must not be added. The
first new test forgot to advance its fake watch timer; the other expected the
old missing-Stop behavior. Production bytes did not change between those runs.

Self-audit checked cancellation response identity, retained drafts, duplicate
clicks, failed requests, ambiguity, absence of authority widening, and the
historical receipt remaining immutable. Routing/catalog versions are unchanged
from C992. Unchanged-line endings are checked by the sealing script.

Live qualification of the new controls remains pending. H2i was stopped through
the supported user cancellation API because its old UI lacked the button. No
operator stop is described as an autonomous completion.

## References

- `artifacts/maintenance/harness-swarms-20261012/checkpoint-C993/manifest.json`
- `artifacts/maintenance/harness-swarms-20261012/background-stop-fix/`
- `artifacts/maintenance/harness-swarms-20261012/legacy-cancel-recovery-fix/`
- `artifacts/maintenance/harness-swarms-20261012/legacy-cancel-final.txt`
- `artifacts/maintenance/harness-swarms-20261012/background-stop-corrected.txt`
- `artifacts/maintenance/harness-swarms-20261012/shadow-C82-ack.json`
- `2026-10-12-HARNESS-EFFICIENCY-AND-SWARMS.md`
