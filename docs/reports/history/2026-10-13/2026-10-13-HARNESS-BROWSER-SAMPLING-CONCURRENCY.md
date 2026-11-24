# C1050: fresh resource admission under browser concurrency

Two simultaneous browser owners now wait briefly for a busy resource sampler
instead of immediately failing a research fetch. Waiting retries only the exact
`host_pressure_sampling` refusal with no issued receipt. Every attempt rechecks
fresh headroom using the same immutable request. Unknown/stale observations,
CPU/RAM pressure, loading, capacity and other refusals still fail immediately.

Waiting has a five-second budget, with 50-250 ms interruptible intervals. This is
the retry/wait budget, not a new limit on an already-running resource observation.
Cancellation, request deadlines and runtime shutdown are checked before each
attempt and again before worker launch. No shared browser command lock is held.
No completed healthy sample, new permission, extra browser slot, action refund,
model retry or changed broker/policy/catalog contract is introduced.

A second correction rechecks admission completion when its shutdown wait times
out. If cleanup finished in that gap, the runtime no longer reinserts the already
clean record as an orphan. Pending admission remains tracked; an orphan sweep
cannot release a lease whose bind operation has not returned.

## Evidence

- Before: seven regression failures and eight boundary passes.
- Final: 80 targeted cases pass across sampling, admission concurrency, existing
  browser behavior and host pressure. F-lint passes; original unchanged line
  endings and pyproject bytes preserved.
- The real-guard fixture gates one fresh observation while a different owner
  opens. Both get separate fresh observations and exact leases. An existing
  browser remains usable, and global capacity remains enforced.
- One Linux native check uses the real host/Windows pressure observer, real
  broker and two Playwright Chromium workers. Both public Python documentation
  pages return HTTP 200 with the expected titles. The starts encounter nine
  sampler refusals internally, then both succeed (17.44 seconds each).
- At overlap there are exactly two leases and two activities; both owner closes
  are clean. No remaining lease/activity or known child process survives.

The native check launches no model or source app and uses no synthetic healthy
observation. Its criteria precede execution. It qualifies two-owner browser
admission, not a model swarm, serial speedup or a general performance score.
No UI changed, so the already-qualified UI was not needlessly relaunched.

## Self-audit and remaining limits

Verified immutable request reuse, fresh per-attempt timestamps, finite refusal
matching, cancellation/drain, pending orphan sweeps, owner/global capacity and
same-time completion cleanup. Source and controlled tests address C118's sampling
and stale-orphan findings. Real measured pressure is still allowed to block work.

C118 also mentions an extraordinary thread-start interruption after OS launch
but before handle publication. Ordinary start-failure and normal shutdown are
tested; no observed live leak or standard Thread.start behavior establishes this
conditional advisory. It is retained rather than adding a speculative thread
state machine to this focused correction.

Next efficiency work will attribute the already-observed lead prompt/call costs
from saved evidence before changing prompts or running more models. R15's
original failed Sol delivery remains separate from its successful assisted Grok
recovery. No app build, installation or activation occurred.

Packet: `artifacts/maintenance/harness-browser-sampling-contention-20261013/`;
seal: `checkpoint-C1050/manifest.json`.
