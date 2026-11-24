# C1008: research preflight and default worker resources

The first ordinary research request did not reach Qwen or the web. AR's default
worker phase reserved zero network capacity even though the global budget had
capacity. The new preview correctly refused. Grok created the intended local
research worker and different-model reviewer, then searched for a remedy and
paused at approval for a broader `harness.operations` call. That call did not run.

This is a blocked setup result, not a local-model quality failure or research pass.
There were ten Grok calls, 351.793 seconds from request to pause, 33 prepared tools
(23 schema/catalog lookups), and 541,279 reported prompt tokens. No workflow was
created and the explicit research permission remained unused at 0/8. The helper's
`terminal_at_ns` records the observation endpoint at waiting_approval, not task
completion. The operator then cancelled through the UI and revoked that grant.
Normal source shutdown completed with exit 0. History is retained.

## Corrections

New default worker allocations reserve 1 MiB/s receive and 128 KiB/s send within
the existing global ceiling. This is resource admission accounting, not a network
permission or an OS bandwidth limiter. Foreground and reviewer defaults are
unchanged. Existing saved configurations are not migrated; an existing zero
worker-network policy still needs an explicit configuration update. The ordinary
startup configuration file's `phase_resources.worker` holds those two fields;
changing an existing configuration requires a stopped/idle app and its normal
startup validation. A source test launcher regenerates defaults explicitly and
is not evidence of installed migration or a new resource-settings UI.

Research preview/creation now checks the canonical original message's grant
before worker inference: explicit opt-in, prompt identity, expiry, revocation and
remaining shared actions. It creates no approval and consumes no attempt. The
real tool still checks everything again. A preview without an original request
reports `original_request_required` rather than pretending to authorize work.
Exact create replays retain their existing configuration even after revocation;
new effects remain forbidden. The routing policy and tool catalogs did not change.

## Verification and next run

Seven new cases failed before. The main targeted run passed 37 cases and failed
one new assertion because the test selected the reviewer at row zero instead of
the worker by ID. Correcting that assertion and running the affected case plus
three existing context-preview cases gave four passes: 41 distinct passing
cases in total, not a full-suite run. Production source was final before both
runs. The other cases in the newly edited test file were not rerun solely for a
whole-file fingerprint claim. Tests cover absent/off/revoked/expired grants,
read-only preview, exact replay, revocation after creation with no HTTP, defaults
on minimum and large hosts, and preservation of saved zero-network configurations.

Self-review checked canonical event lookup, grant-before-request ordering,
remaining-count calculation, dependent assignments, advisory race semantics and
effect-time checks. A preview can become stale; it never reserves permission.
All unchanged lines retain their original endings. No distro build occurred.

Shadow C94 and its full report were read, hash-acknowledged and the letter archived.
The preflight implements its late-refusal finding. Search scope includes the
existing explicitly selected providers/fallbacks and bounded news article reads;
one action can make several network requests. This is not general browser approval.

One fresh S5c retry keeps the prompt and hidden oracle unchanged. It uses the new
defaults and also corrects the operator's earlier omission of the ordinary
`contracts.read` capability. These are disclosed setup differences. No operator
facts, model answer or workflow plan are supplied. A finite helper waits for the
normal managed load, then sends once in the visible UI. Its outcome is separate
from this source receipt. No claim of live research, independent review or final
delivery is made in this report.

References: `artifacts/maintenance/harness-swarms-20261012/`, especially
`checkpoint-C1008/manifest.json`, `research-preflight/source-changes-final.json`,
`s5b-qualification.json`, `s5b-export/receipt.json`, `shadow-C94-ack.json`, and
`s5c-research-criteria.json`. The original 4,699 events are preserved exactly;
S5b's consistent export adds 116 events and 40 rehashed bodies, with no missing
artifact references. Post-export cancellation/revocation will be covered by the
next incremental export rather than rewriting this one.
