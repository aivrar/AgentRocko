# C161-C163: core harness batch for independent audit

The [source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md) remains authoritative.
Receipts C161-C163 belong to open B09-03. This batch stays on core coding/delegation,
provider failure, saved-work recovery, owner feedback and resource cleanup.

## What changed

Only one production file and its existing test file changed:

- `src/agent_rocko/orchestrator_application_services.py`: a bounded per-registry map
  of at most 128 workflow fingerprints adds a truthful same-turn unchanged-snapshot
  hint to confirmed `await_notification` responses. Fresh reads, exact permission,
  ordinary control/terminal guidance and completion delivery remain unchanged.
- `tests/foundation/test_workflow_follow_up.py`: verifies fresh-state access,
  terminal behavior, changed child outputs, caller/turn/fence isolation and bounds.

All three callers of the shared response function pass the context, including
cleanup recovery. No schema, policy version, dependency, native or authority change.
Both files keep LF. `pyproject.toml` retains its previously recorded hash.

## Verification already completed

The follow-up, workflow service and cleanup recovery suites passed: **68 tests**.
The updated integration regression fails on the original implementation. Lint has
no new findings; an old unrelated E731 remains. No full suite was run.

Real source-harness results:

- Initial Grok authentication failed; Qwen completed its part. Explicit Codex
  recovery preserved Qwen's work, passed all eight tests once, gained independent
  Astra approval and delivered the accepted outcome automatically.
- User refreshed Grok login. Grok then completed a fresh helper while Qwen exhausted
  its 4096-token reply allowance. They actually overlapped for about 60 seconds.
- An explicit Grok continuation completed only the missing helper. All 14 combined
  tests passed once against the final fingerprint. Astra's independent review then
  failed at its provider call; no review verdict exists. Owner notification was
  accurate, and the workflow stayed blocked.
- C164 correction: the first extension made 3 active polls and received 2 hints;
  its continuation added 4 polls and 3 hints. **Combined: 7 polls, 5 hints.**
  The earlier count covered only the first attempt. **Polling remains unresolved.**
  See [audit acceptance and cost accounting](artifacts/maintenance/harness-c161-c163-audit-acceptance-20260929/RESULTS.md).

These are scoped qualification fixtures, not product features. Model-owned planning
used supplied agents/grants/budgets. Recovery was explicitly requested by the outer
supervisor; automatic fallback and fully successful concurrent workers are unproven.
Grok worker capability is demonstrated; Grok lead capability is not.

## References for review

- [Batch results and exact limits](artifacts/maintenance/harness-mixed-team-20260929/RESULTS.md)
- [C162 patch results](artifacts/maintenance/harness-workflow-progress-hint-20260929/RESULTS.md)
- [Patch diff](artifacts/maintenance/harness-workflow-progress-hint-20260929/source.diff)
- [Before/after hashes and original paths](artifacts/maintenance/harness-workflow-progress-hint-20260929/source-identities.json)
- [Targeted tests](artifacts/maintenance/harness-workflow-progress-hint-20260929/focused-tests.txt)
- [Original-code regression](artifacts/maintenance/harness-workflow-progress-hint-20260929/regression-before.txt)
- [Lint comparison](artifacts/maintenance/harness-workflow-progress-hint-20260929/lint.json)
- [Accepted first recovery](artifacts/maintenance/harness-mixed-team-20260929/resume162/result.json)
- [Fresh mixed attempt](artifacts/maintenance/harness-mixed-team-20260929/team163/result.json)
- [Final continuation](artifacts/maintenance/harness-mixed-team-20260929/finish164/result.json)
- [Verified final files and saved 14-test receipt](artifacts/maintenance/harness-mixed-team-20260929/finish164/final-source-verification.json)
- [Review failure metadata](artifacts/maintenance/harness-mixed-team-20260929/finish164/review-failure-diagnostics.json)
- [Independent cleanup](artifacts/maintenance/harness-mixed-team-20260929/cleanup-verification.json)
- [Final source, WSL and GPU state](artifacts/maintenance/harness-mixed-team-20260929/final-verification.json)
- [Evidence fingerprints](artifacts/maintenance/harness-mixed-team-20260929/evidence-manifest.json)
- [Harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md)
- [Research map](side_auditor/FINDINGS_MAP.md)

The batch directory also contains `PLAN.md`, task fixtures, reference/baseline results,
preflight, four live drivers and offline inspection/export helpers. Each attempt
folder retains prompts, canonical events, verified tool receipts and observations.
The source patch originals are under its `originals/` directory. A read-only export
helper's one missing keyword was corrected; it did not require repeated inference.

## Audit focus and next work

Check that the hint cannot cross callers or fences, cannot obscure changed child
outputs and does not disturb cleanup recovery. Check saved-effect and final-test
identity through both explicit continuations. No repeat full suite or model runs
are needed merely to review this evidence; run a targeted check if a real gap appears.

Next acceptance is review-only of the retained finished extension. Do not redo its
edits or passing tests. Then address eligible recovery, local response budgeting and
unnecessary polling as a coherent core-harness slice. CLI failure detail was bounded
but unrecognized in the last review; its exact upstream cause is not established.
Do not infer missing funds, login failure or model incompetence from that receipt.

No app build, install, activation or download occurred. The installed guardian was
never started. Test-owned authentication copies, models, runtime threads and leases
are cleared. AR WSL is stopped; user Omni and LM Studio remain available. Keep native
delivery/backup expansion parked. Preserve portability, existing line endings and
all unrelated dirty work. No speculative refactors or repeat successful testing.
