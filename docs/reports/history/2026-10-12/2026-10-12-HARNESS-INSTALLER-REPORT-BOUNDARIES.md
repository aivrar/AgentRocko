# C1000: completed installs and empty-plan reporting

C87 was read, hash-acknowledged and archived. Two small source corrections close
its report-boundary findings without changing resource admission or effects.

An empty no-change plan performs no storage reads, so it no longer obtains an
unnecessary report lease. Cancellation or occupied I/O after the no-change result
cannot replace that result with a misleading completed-install error. No new
transaction journal is invented; installation status for that no-op stays unknown.

For a real completed transaction, broker errors during report headroom validation
or lease release now retain the existing completed-install diagnostic and chained
cause. The installed state and completed journal stay authoritative. A failed
release is not hidden or falsely reported as clean: its lease remains until proper
recovery. This is diagnostic handling, not a new automatic UI success response.

All four new regression cases failed on the prior source at their intended paths.
The final four cases plus the seven related manager cases pass together: 11 tests
in 12.87 seconds. Real temporary stores/brokers are used with a fake installer
child; no dependency install, download, model call or app build was run by these
tests. Earlier successful suites were not repeated. Self-review checked no-op
journal semantics, exception causes, exact live lease counts and unchanged line
endings. No routing, tools, permission or API contract changed.

References:
- `src/agent_rocko/component_packs.py`
- `tests/foundation/test_python_install_report_boundaries.py`
- `tests/foundation/test_python_install_outer_io.py`
- `artifacts/maintenance/harness-swarms-20261012/report-boundaries/`
- `artifacts/maintenance/harness-swarms-20261012/report-boundaries-before.txt`
- `artifacts/maintenance/harness-swarms-20261012/report-boundaries-final.txt`
- `artifacts/maintenance/harness-swarms-20261012/shadow-C87-ack.json`

The source UI is currently running C999 for the saved-note local reviewer retry.
This installer follow-up does not require interrupting that unrelated trial.
The larger harness operation continues; no autonomy pass is inferred from unit tests.
