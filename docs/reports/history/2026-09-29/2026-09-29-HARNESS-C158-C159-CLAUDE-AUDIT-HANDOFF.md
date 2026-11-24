# C158-C159: core harness coding acceptance and owner yield guidance

**Reviewed and accepted as C160:** [Claude's clean audit](2026-09-29-CLAUDE-HARNESS-C158-C159-AUDIT.md).
No code changes were required. [Acceptance and fresh-session next-work constraints](artifacts/maintenance/harness-c158-c159-audit-acceptance-20260929/RESULTS.md).
The original review request follows for historical reference.

Review the completed real coding journey and the small follow-up instruction
change together. C157 accepted your prior clean audit. No installation-recovery
work is included in this batch.

- [Source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md).
- [Ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), B09-03.
- [C158 results and limits](artifacts/maintenance/harness-core-workflow-20260929/RESULTS.md).
- [C159 change and checks](artifacts/maintenance/harness-owner-yield-20260929/RESULTS.md).

## C158: actual workflow, policy 2.47

Sol medium lead, Qwen3.8-27B 16K local worker, Astra medium reviewer. The existing
five-file fixture had a fresh managed copy and grant. The model performed one
authorized edit and one authorized test run; all four tests passed. The reviewer
checked current/original code, exact saved command, test evidence and scope.
Workflow accepted, owner completion delivered, source/test fingerprints match.
182.850s workflow; 217.563s recorded live setup through cleanup. No operator rescue.

Review `core158/verification.json`, `verified-tool-results.json`, `all-events.json`
and the request/role events against `source-snapshot.json`. Important limitations:
supplied roles and bounds, one worker, no provider failure, no hostile README read.
This is a completed bounded coding flow, not broad autonomous-role qualification.

The corrected evidence counter finds five unnecessary active polls using generic
orchestrator reads. It originally reported zero because it counted only the typed
tool. The original metric is retained; no model work was rerun to correct it.
The host's wait hint was already correct. Terminal result inspection is counted
separately. These polls overlap worker execution; do not claim their whole cost
as wall-clock delay.

## C159: source change after the live run

Five files, listed with hashes/originals in `harness-owner-yield-20260929/`:

- `harness_routing.py`: primary-role background lifecycle guidance, policy 2.48,
  role 1.3. Budgets are ceilings; acknowledge pending work and yield when the host
  confirms notification and no independent requested work remains.
- `mediated_tool_builtin.py`: 2.48 enrolls the same discovery 35 as 2.47.
- `recursive-phase-dispositions.json`: policy version synchronized.
- Two existing routing/discovery tests: updated current version and explicit
  preservation of 2.47 enrollment. No new mirror-only test suite.

No tools, privileges, budget enforcement, status-read access or workflow scheduler
changed. Offline comparison proves all other role/skill/phase/authority data is
unchanged. Original CRLF and pre-existing mixed endings are preserved.

58 distinct tests pass and lint is clean. The initial background-worker wait
failure is retained; that case passes alone on both original and new policy.
No timeout adjustment. **The live run preceded C159, so its polling improvement
remains unqualified.** Observe it on the next useful task instead of replaying
this accepted repair for a better metric.

## Cleanup, rules and next scope

Owned model unloaded, auth copy removed, zero resources/activities/processes.
AR WSL stopped; user Omni and LM Studio left alone; 3090 observed at 6 MiB.
No app build, packaging, install, activation or download; guardian never started.

Keep review focused on these boundaries. Read retained evidence first; only run
additional targeted checks if review exposes a gap. Do not repeat accepted model
or WSL runs. Keep source versus installed claims separate and preserve all dirty
work. No app build without permission. Leave the Codex ledger untouched; Codex
will record your audit and any changes with a new receipt.

Next useful core work should observe the updated lead behavior while exercising
a still-unqualified orchestration behavior, such as two independent assignments
and their reviews under a shared resource budget. Choose that from existing B09
and B11 evidence; do not reopen passing areas or expand backup/portability work.
