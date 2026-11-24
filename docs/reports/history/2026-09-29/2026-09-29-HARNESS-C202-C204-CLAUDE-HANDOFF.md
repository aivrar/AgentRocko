# Core harness C202-C204: fresh evidence and backup pairing

This related batch is ready for one independent audit: **six changed/new files, 111 distinct targeted cases passing, and one bounded live qualification.** Source only. No app build, packaging, installation, activation, native compilation or downloads.

## Authority and scope

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), active B09-03; [canonical ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json).
- [Harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md); [research entry](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [research index](side_auditor/README.md).
- [Accepted C197-C201 audit](2026-09-29-CLAUDE-HARNESS-C197-C201-AUDIT.md), recorded as C202 after rehashing all 21 source identities and 87 evidence entries. No audit fixes or new tests were needed.
- User direction: directly improve the core harness, not AR self-building it. Keep portability, strict permission boundaries, exact evidence and resources bounded. Larger coherent batches; no speculative refactors, repeated successful tests/models, unnecessary builds, or unrelated creative/installation/UI work. Preserve line endings.
- Edit, prepare, live and receipt helpers are one-time records. Do not rerun old request/workflow IDs or overwrite their evidence.

## C203: budget the reply around fresh evidence

C199 reserved 8,192 reply tokens at 16K, archived two freshly read files, then spent three turns recalling those same files. Those extra receipts eventually exhausted input capacity.

New mediated API runs persist an explicit fresh-result reply-budget flag before work. Existing saved runs without it keep their original behavior. Native CLI adapters are excluded. No routing/tool catalog version or archived-reader definition changes.

The calculation sizes the existing exact projection and required-schema envelope. When complete fresh results fit alongside at least 2,048 reply tokens (or the smaller requested ceiling), it uses the remaining capacity for the reply. It never increases the caller's ceiling. If complete results cannot fit even at that floor, ordinary bounded archival remains in charge. Text and receipts are not cut or synthesized.

Archived-reader page allocation uses that same floor. Exact pages, hashes, page limits, ordering and permission checks remain unchanged. The actual per-turn request carries its effective cap, and activity/catalog feedback exposes requested versus effective tokens. Later turns may return to the original ceiling when there is room.

The 2,048 floor is an allocation bound, **not a quality guarantee**. Output includes reasoning; length-limited answers still fail visibly. Initial admission and every actual encoded request retain their context checks.

Production changes:

- [mediated_context_rollover.py](src/agent_rocko/mediated_context_rollover.py): pure sizing of the existing projection with fresh results retained; no artifact writes.
- [mediated_model_tools.py](src/agent_rocko/mediated_model_tools.py): persisted enrollment, reply-headroom calculation, page allocation and visible effective caps.
- [orchestration_workflow.py](src/agent_rocko/orchestration_workflow.py): accurate preview guidance.

## C203: show backup conflicts before execution

[workflow_failure_recovery.py](src/agent_rocko/workflow_failure_recovery.py) adds backup-independence evidence to the preview, after unchanged authority checks. Preview and recovery share the existing endpoint/model and route-activity identity comparison.

It distinguishes a duplicate primary model, a backup conflicting with a current worker/reviewer counterpart, unavailable metadata, and compatible identities against current primary assignments. No inference, route selection, resource reservation or agent mutation occurs. Detail lists stop at 16 conflicts and 16 unavailable pairs; full counts and an explicit truncation flag remain.

This does not evaluate every combination of future failures or jointly switch an unfailed reviewer. Actual recovery still checks terminal evidence, permissions, route health, privacy, capacity and independence. Preview is information, not admission.

## Verification

**111 distinct cases pass:** 11 new behavioral cases plus 100 affected context, replay, paging, output-limit, recovery and preview cases.

The new full-source regression fails against the saved original mediator: both fresh results are archived. It passes on the fix. Other cases cover exact source retention, request ceilings, smaller requested replies, oversized archival, interrupted/replayed replies, exact recall pages, actual recovery agreement, unavailable routes and bounded preview details.

Production code was final before tests. Two new assertions initially used an incorrect comparison/accessor; a follow-up assertion needed to handle an archived null result. These were test mistakes. Only affected cases were repeated, and all logs remain. The 101-case related run includes the final corrected legacy case plus the 100 existing cases.

Four modified production files preserve every unchanged line ending; two new test files are LF. Lint is clean. The cosmetic line from the previous audit is untouched because its file is outside this batch. No generated API files changed. No full suite was rerun.

## C204: live improvement confirmed; final-answer capacity remains open

A **new, operator-dispatched** workflow ran Qwen3.8-27B at 16K on the 3090, with the same 8,192-token requested reply ceiling and exact assignment text/source draft that failed in C199. This is not a lead-autonomy test and does not rerun an accepted workflow.

The fresh local route and operator dispatch differ from C199: this run has no lead-chat original-request envelope. It allows one shared repair round and only an independent Astra reviewer backup. No worker fallback may hide the local result.

Observed evidence:

- The new preview identified the real conflicting Grok worker backup/Grok reviewer pair. After removing the worker fallback, it reported the remaining Astra reviewer backup compatible with the primary assignments. Both previews used actual configured routes and made no inference calls.
- Qwen read both complete source files once. Content hashes match the same audited files: model_route_selection.py, 6,124 bytes; workspace_file_listing.py, 5,065 bytes.
- No context rollover, archived-reader call, schema lookup or failed tool occurred. The complete results stayed in active context for the next call.
- The second call's reply allowance was reduced from 8,192 to **5,098**. Qwen used all 5,098 reply tokens, reported finish reason length and returned no visible final answer.
- AR correctly recorded **output_budget_exhausted**, not context_budget_exhausted. Recovery had no authorized worker backup, so the workflow ended blocked with resources clear. Grok and Astra reviewer inference never ran.
- Two model calls, 16,437 provider-reported tokens, 94.542 provider seconds; workflow observation 98.790 seconds. These numbers are not an apples-to-apples speed comparison with C199, whose lead/delivery calls and request envelope differ.

The archived-evidence loop is fixed in this live case; the six-case task is still unfinished on local Qwen. No approval, local quality success or improved Grok reviewer quality is claimed. The effective reply ceiling and conservative input estimate now expose the next capacity question; repeating this same load/task without a relevant change would add little.

## Preservation and cleanup

All five prior workflow journals, inspected copy files and six delivered source identities remain unchanged. No workspace command/test run occurred. Runtime/model ownership stopped cleanly, all active resource counts reached zero, and both temporary CLI credential copies were deleted.

LM Studio has no loaded models; the 3090 is at 6 MiB / 0%. The user's 3060 workload remains. Only owned linbox-Agent_Rocko was stopped; linbox-Omni_Studio remains running. The installed guardian was never started. The isolated state /tmp/ar-pool186a is retained without credentials, but all needed evidence is exported; this audit need not start WSL.

## Complete reference index

Evidence root: artifacts/maintenance/harness-fresh-evidence-recovery-20260929/

- audit-acceptance.json: C202 audit hash and accepted identity checks.
- originals/, source-identities.json, source.diff, line-ending-verification.json: all six final files and four captured originals.
- before-fix.txt, focused-tests.txt, corrected-test-assertions.txt, related-tests.txt, lint.txt: actual results, including test mistakes.
- check_original.py: in-memory old-mediator comparison; never restored old code over working source.
- prepare_live204.py, live204.py, live204-console.txt: single live helper and its original output.
- run204/result.json: both real previews, exact-text checks, blocked workflow, preservation and cleanup.
- run204/all-events.json, operation-log.json, verified-turns.json, verified-tool-results.json, canonical-observations.json: exact durable events and hash-verified exported calls.
- run204/output-verification.json: two complete file reads, no finished output or review.
- run204/qualification.json: precise partial qualification and remaining failure.
- run204/host-cleanup.json: GPU/model/process/WSL postflight.
- evidence-manifest.json: final evidence and root handoff hashes.

New tests: tests/foundation/test_fresh_result_reply_budget.py and tests/foundation/test_workflow_backup_independence_preview.py. The manifest/ledger pin final identities.

## Next core work after audit

1. Address local final-answer headroom using trustworthy input-token accounting where an endpoint supports the fully rendered request, or narrower task/evidence assignments. The observed prompt count was 7,197 while AR's conservative estimate reserved more. Do not replace hard bounds with a guessed scaling ratio, inflate context, blindly retry, or silently split/change the user's task.
2. Keep model-owned use of the new backup preview separate from its verified correctness. The live choice here was made by the operator.
3. Grok reviewer semantic quality is still unqualified by this batch.
4. CLI protocol compatibility/model discovery remains recorded from C201. Automatic binary updating is not comprehensive adapter qualification.

Installed acceptance, guardian/backup delivery, broader cross-platform account portability and creative/UI work remain parked. No 10/10 or universal model-reliability claim.

