# C505: producer recovery/timing and shadow-audit disposition

The shadow audit is useful and was checked against the current source. Its
snapshot differs only in the later progress documents. This receipt records
the audit and fixes the producer issues affecting the current story path.

- AR-C03: source fixed. Persist exact render requests before dispatch, expose
  the running/paused render ID, retain at most four attempts, and permit a new
  attempt only for an explicitly retried confirmed failed/cancelled operation.
  Unknown outcomes retain their original ID. Lost-response recovery renders once.
- AR-C04: source fixed. An edit before new render admission invalidates the
  earlier approval and produces a fresh review token. Admitted operations keep
  their original immutable revision; saved Speech is reused.
- AR-C06: source fixed with a fixed-scene timing policy. Recipe narration must
  fit its visual scene and not overlap subsequent narration. Its captions must
  remain within the audio bounds, with the established 200 ms tolerance. Approval
  is refused until timing is repaired; ordinary overlapping music/SFX is allowed.
  Repair uses existing timeline controls and reuses generated audio.
- AR-C05: partial source fix. Persist the verified original user-event origin
  at admission and enroll internal renders in the existing completion observer,
  including after restart. No new grants or model dispatch. Awaiting-review and
  paused-stage continuation are still open; final enrollment alone is not full
  autonomous producer completion.
- AR-C01/C02/C10/C11: next coordinated Comfy ownership/recovery/cancellation work.
- AR-C07/C08/C09/C12 and the qualification-only rows remain open as described
  by the audit; no broad runtime certification or mass download is claimed.

## Verification

26 distinct targeted producer/delegation/status cases passed across the logs:
24 in producer-tests-after.txt, the corrected timing case in timing-verified.txt,
and lost-response-final.txt. The unchanged successful cases were not rerun after
test-fixture-only repairs. Six initial new regressions reproduce on old source;
the timing reproduction was repeated with valid artifact lineage and fails on
the missing warning. Fixture corrections and the earlier aborted editing script
are retained rather than hidden. Ruff passes; both changed Python files parse;
all unchanged lines retain their exact original endings. No catalog, routing,
dependency, contract, native host, app build, install or activation change.

## Live story outcome and correction to C504

The normal Rocko request failed from its long context before doing work. A
supported fresh conversation was created without deleting that history. A
browser timeout had sent nothing, verified from the empty transcript. The first
visible retry was also refused before model execution: initial sharing was
read-only. A one-hour human publish grant fixed that test setup. The same prompt
then reached Grok once in the fresh conversation, but five model calls and 38
tool attempts exhausted context after about 112 seconds, with zero effects,
zero approval clicks and no product. Three tool errors are retained. C504's
running-story statement was true at its checkpoint, not a completion claim.

The final lookups found the exact saved boat artifact; no asset was regenerated.
This is a demonstrated discovery/context limitation, not a successful autonomy
test. No identical model attempt will be repeated. Narrow discovery/payload
fixes and durable producer continuation precede the next live story attempt.
The source app still runs its previous imports; these Python fixes require one
source restart for live qualification. Operator browser remains visible.

## References

Audit: shadow_auditor/2026-10-05_creative_orchestration/CREATIVE_ORCHESTRATION_AUDIT.md
Fix list: shadow_auditor/2026-10-05_creative_orchestration/CODER_FIX_LIST.md
Coverage: shadow_auditor/2026-10-05_creative_orchestration/COVERAGE_MATRIX.csv
Evidence: artifacts/maintenance/creative-production-reliability-20261005/manifest.json
Live failure: artifacts/maintenance/creative-saved-boat-story-20261005/fresh-result.json
One-time edit/record scripts are records, not reusable recovery commands.
