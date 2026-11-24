# C1043 — prepared research evidence, reuse and interrupted replay

This source slice closes the material C115 evidence-boundary checks. It does not turn the blocked R14 trial into a successful research run.

## Changes

- Saved research consumers and source operations must match the authoritative prepared workflow round: owner, exact context, operation ID, workload list and creation time. A canonical-looking but unprepared context is refused. The public API already excludes arbitrary workflow contexts; the new check makes that upstream invariant explicit at evidence consumption.
- A real campaign test exposed a missing source reader during initial API-route sizing. Admission now reads only the campaign's explicitly frozen, same-owner direct output receipts. It does not invent a prepared consumer round or waive fetch permission.
- A repaired frozen output can carry its directly referenced foreign source bundle as a labelled leaf. It never walks the foreign workflow's history. Foreign leaves do not qualify for the exhausted-fetch exception, even after a subsequent same-workflow repair. All source bodies and receipt hashes stay exact within the existing aggregate bound.
- New workflow context10 gives accurate foreign-output wording and supports that labelled leaf. Saved context9 prompts remain unchanged. No tool catalog, routing version, dependency, permission or build changed.
- Interrupted reply-budget tests now cover commit-before-call, observe-before-completion, markerless old runs, invalid marker types and changed eligibility. No extra model/tool call occurs on replay or refusal.

## Verification and self-audit

88 targeted cases passed on final source in 127.83 seconds. They include actual campaign rejection/repair, two successive repairs, independent reviewer fallback without rerunning the worker, exact preserved first-workflow events, citation reconstruction, revoked/expired permissions, and rejected unprepared consumer/source plans. The before-fix test confirms the unprepared consumer was previously accepted. Lint F checks pass. Forty-eight sampled prior workflow prompts/citations are byte-exact against preimages, including context9; this is not an exhaustive tool-catalog comparison.

The tests also found and corrected two fixture assumptions: API stand-ins need to declare host-owned tools for genuine recovery; a failed worker's old output is deliberately not retained as completed work during model fallback. The final fallback test switches the reviewer after the repaired worker succeeds, and proves exact saved worker evidence survives. It does not claim worker-failure source recovery. An initial suite command used a nonexistent test filename and ran nothing; the corrected command is the 88-case result. An offline helper initially lacked its source import path; corrected before its successful check. Intermediate failures remain in the packet and are not counted as passes.

Explicit R13 source bundle: `artifacts/maintenance/harness-repair-boundaries-20261013/r13-source-bundle.json`, 71,719 bytes, SHA-256 `a5bec30b3ada9f2bcdb2e00222c94429f664bbc052f98458ef48fe5e0db8cb55`. This reconstructs the existing canonical evidence, not a new fetch. Real small-context worker and reviewer fit on that large bundle remains a live qualification gap.

## Correction to C1042 and next work

The detailed R14 timeline corrects the earlier sentence that its eighth page read failed during the task timeout. It failed at about 174.9 seconds with `BrowserControlBusy: ... host_pressure_unknown`. At 204.0 seconds a further attempt was denied by the action limit. The eighth model call then ran from about 204.3 to 300.2 seconds and hit the task deadline. Seven earlier completed calls reported 136.5 provider seconds; the interrupted call has no completed usage receipt. Neither an approval delay nor a slow completed tool explains that final interval.

The sealed C1042 packet remains untouched. Timeline: `artifacts/maintenance/harness-research-timing-20261013/r14-timeline.json`. Next: diagnose the resource observation failure without treating unknown or stale counters as healthy; then choose a bounded efficiency test. No unchanged live retry, longer default timeout or new model has been started. Installed delivery, wider model/hardware qualification, controlled concurrency speedup and useful learned-skill improvement remain open in the active roadmap.
