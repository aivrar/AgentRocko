# TODO reconciliation - 2026-09-19

The canonical action list is the **Consolidated remaining work - 2026-09-19**
section at the top of the [readiness scorecard](../../../2026-09-06-OVERALL-READINESS-SCORECARD.md).
This report explains the reconciliation; it is not another independently maintained backlog.

## Result

34 workstreams now cover baseline truth, optional installation, the creative ports,
UI/manual/tool parity, model management, harness outcomes, reliability and deferred
improvements. Each has a status, completion boundary and originating reference.
`Open` means a known unresolved item; `Verify` requires checking current evidence
before creating implementation work; `Later` keeps optional work visible without
turning it into a donor-port blocker. Workstreams overlap in their source evidence;
their count is not a defect count or completion percentage.

The new user direction is explicit: **Codex implements the remaining app ports
directly.** AR's self-building ability remains a testable product feature. It is not
a gate that indefinitely delays implementation of the other donors. No implementation
or live tests were performed in this consolidation turn.

## Sources and coverage

- 322 Markdown documents: root entry points, organized reports/research, decisions,
  appendices, four side audits, skills research, and top-level QA notes.
- Current full TQ semantic dispositions and four-donor behavior dispositions.
- Creative transfer, optional component, TTS lock, Omni/Comfy dependency/lock,
  video dependency/runtime and UI-control records.
- September19 code audit, dead-code cleanup and baseline test-failure evidence.

The keyword sweep is a broad discovery aid. Historical mentions of “pending”,
“blocked” or “next” are not automatically reopened. The action index reconciles
thematic requirements against subsequent reports; it does not claim fresh live
verification or manual correctness review of every historical sentence.

Retained evidence:

- [Document sweep](../../../artifacts/maintenance/todo-reconciliation-20260919-sweep.json)
- [Named issues absent from the earlier scorecard](../../../artifacts/maintenance/todo-reconciliation-20260919-stray-ids.json)
- [All 412 donor records, source hashes and exact gap/decision lists](../../../artifacts/maintenance/todo-reconciliation-20260919-donor-items.json)
- Structured component/transfer summaries beside those files.

The donor snapshot is a dated reconciliation input. Maintain future disposition
changes in the actual source ledgers and the scorecard, not by silently mutating
this historical snapshot.

## Important corrections to interpretation

1. The full donor ledger's 293 non-composed aggregate is **not 293 required fixes**.
   It includes 41 intentional retire/reject decisions, alongside 252 missing,
   partial or implementation-only records. Conditional entries also need their
   conditions respected. Accepted improvements may replace donor internals while
   preserving user behavior.
2. The four-donor ledger records routing 2.13.0; the latest installed checkpoint
   records 2.34.0. Six donor-index tests reject the policy/service basis with both
   pre-cleanup and post-cleanup code. Counts are historical leads until reconciled.
3. September6 counts of blocked libraries and absent packages are not current
   live inventory. The first implementation phase must reconcile the installation
   matrix against the actual runtime, without discarding qualified candidate work.
4. The September4 side audits are partly superseded by the creative remediation:
   donor encoding repairs, built-in TTS core instead of a fake pack, skill-route
   integration and specific source/metadata repairs must not be repeated blindly.
5. HF credentials/Xet were implemented; a legitimate gated-model run remains
   separate. Media Gallery repairs were installed in396; that evidence did not
   include live curation. Dead-code groups01-07 were removed from source but have
   not been deployed. These are distinct completion boundaries.
6. A237-09 appeared outside the old scorecard but its own report lists it as
   completed reference consolidation. It was recorded as closed, not a new defect.
7. Historical competitor ideas and recommendations to modify external Hermes/TQ
   repositories are research inputs, not authorization to change donor repos or add
   every feature/framework. Selected AR equivalents remain under HOV-05/14/15.

## Scope and execution discipline

Keep Linux VME as the agreed video donor; do not silently expand to Windows VME.
Use existing Buun/vanilla and LM Studio options, with no new llama forks. Keep
working multi-slot evidence and platform constraints. Test all retained creative
library installations but only a representative set of creative model weights,
recording untested variants explicitly. A real gated-model token must come from
the user; no token is assumed available.

The current ledger reconciliation and component matrix come first, followed by
bounded install/creative workflow slices with native UI and orchestrator controls.
Fix dependent harness problems directly as needed. Preserve meaningful parallelism,
resource cleanup, exact retry identity and portable deployment. Avoid broad repeated
testing, speculative refactors and an abstract moving 10/10 gate.

The scorecard remains the one place to record new work, decisions, completion
evidence and source-versus-installed status.
