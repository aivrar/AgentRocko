# Shared automatic-permission contention

C1036, following the blocked R11 source-discovery run. The broader harness objective remains active.

## Change

Parallel workers share the original user's finite action grant. The grant's short reservation/revalidation section used a nonblocking OS lease, so two valid effects could collide and terminate a worker with `HarnessExecutionLeaseUnavailable`. R11 saved its eighth reservation but failed before that tool was approved/prepared. The saved error has no stack trace; controlled tests independently reproduce the source defect.

Only automatic effect authorization now retries acquisition of that specific shared lease for up to five seconds, also bounded by the event store's busy timeout. The critical section and the effect are never retried. After acquiring the lease, the existing checks reread exact origin, grant identity, revocation, expiry, previous approval and remaining action count. An exact revalidation consumes nothing extra. All other executor locks remain nonblocking; grant and revoke paths are unchanged.

Because authorization can now briefly wait, the mediator rechecks cancellation and the active workload immediately before recording preparation. A real before-fix test showed cancellation during the last approval check still recorded `mediated_tool.prepared` (the web handler then refused; no network call occurred). The new check leaves the reservation intact but creates no preparation record and invokes no handler. It does not refund or renew permissions.

No routing policy, tool catalog, API contract, dependency, prompt or resource ceiling changed. Coding/build permissions still use their separate authorities. The preparation recheck applies to all mediated tools and has its own existing regression coverage.

## Verification and self-audit

- Three old-source tests collide on the real OS grant lock and reproduce blocked workflows: two effects, competing for the last slot, and exact revalidation after reservation.
- The final grant tests also cover revocation while another authorization waits, bounded contention failure, releasing the lease on exceptions, and not retrying exceptions from inside the critical section.
- Grant/public-research suites: 60 passed on the final authorization code. The final preparation change plus all mediation cases: 84 passed, two Linux-only cases skipped on Windows. Five cases overlap; 139 distinct Windows passes.
- Five grant cases also passed on Linux using existing offline pytest files. The separate Linux preparation/native-CLI log records the new cancellation check and the two platform-specific cases. No package downloads, actual models or live credentials are used by these tests.
- The lint-only fixture annotation followed the first Windows run; it changes no test behavior. The complete six-case regression file subsequently ran with the mediator suite. Other successful tests were not repeated without a relevant change.
- Saved preimages and byte comparison preserve every unchanged line's ending, including the authorization file's existing mixed endings. `pyproject.toml` remains exact.

Lock-order review: authorization holds only the short grant lease while validating/reserving; it never acquires an invocation lease or runs a handler. The mediator may hold its own invocation lease while revalidating the grant, but no reverse dependency is introduced. Contention can still fail visibly after its finite wait. Existing OS guard/database waits retain their own limits; this is not a hard five-second end-to-end deadline.

One edit helper initially refused its mixed-line-ending precondition before writing source. Its prematurely started test process was stopped; the empty aborted log is retained and not counted. The corrected helper preserves the actual surrounding LF lines. No production partial edit or app run used that failed attempt.

## Next qualification

R11 remains blocked and unchanged. Its unsupported quotations and failure to follow page offsets are separate quality limitations. One fresh 27B local-worker source-reading task is prepared with the same question and eight-action ceiling, no supplied URLs or answer hints. The model and context configuration differ, so it is not a controlled speed comparison. No blanket small-model reliability claim is justified.

Evidence: `artifacts/maintenance/harness-grant-contention-20261012/`, including preimages, one-time edits, before/final logs, self-audit checks and `checkpoint-C1036/manifest.json`. No app distro build, install or activation.
