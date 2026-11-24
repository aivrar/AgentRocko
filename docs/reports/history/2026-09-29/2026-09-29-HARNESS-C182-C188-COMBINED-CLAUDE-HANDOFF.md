# Combined core-harness audit: C182-C188

The user asked to continue the related work and audit it together. **You have already audited C182-C184 cleanly** in `2026-09-29-CLAUDE-HARNESS-C182-C184-AUDIT.md`; C185 records acceptance. Reuse that audit. The new review scope is C186-C188, with only **one production file and one test file changed** in C187.

No app build, install, activation, native compilation or downloads. No creative/installer/backup work. The app/guardian was not launched. No new live run or full suite is needed for audit; all evidence is exported. Do not edit Codex's canonical ledger. Preserve line endings and unrelated work.

## Read first

1. [Current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).
2. [New results and limitations](artifacts/maintenance/harness-pool-parallel-20260929/RESULTS.md).
3. [Earlier C182-C184 handoff](2026-09-29-HARNESS-C182-C184-CLAUDE-AUDIT-HANDOFF.md) and [your clean audit](2026-09-29-CLAUDE-HARNESS-C182-C184-AUDIT.md). Earlier evidence is immutable and need not be re-tested.
4. [Harness research entry point](side_auditor/START_HERE.md). Keep implementation scope on the core harness, not the entire research backlog.

## New source and qualification

| Receipt | What to review |
|---|---|
| C185 | Offline acceptance: 15 source files, 76 frozen evidence entries and audit fingerprint verified. No earlier model/test runs repeated. |
| C186 | Actual production resolver, fleet API and LM Studio ownership: Astra created its team, selected three eligible routes, and ran Grok/Qwen concurrently for 82.242 seconds. Grok finished; Qwen exhausted 4,096 output tokens. Workflow remained blocked and reported honestly. This is partial qualification, not full acceptance. |
| C187 | `workflow_failure_recovery.py` preview now exposes the engine's existing retryable/fallback-only code sets and uncovered workloads. Guidance explains reasoning/output exhaustion, HTTP statuses and route failures. Execution/authority/retry counts are unchanged. The only other source change is regression coverage in `test_workflow_recovery_preview.py`. |
| C188 | Only unfinished Qwen work plus independent Astra review. Exact saved Grok output was supplied as historical evidence, without re-running it. Accepted, but the lead hit its turn limit after preparation and an explicit operator Run was needed. Qwen corrected one rejected 400-line read itself. |

C187 changes read-only response facts, not tool descriptions or schemas; no policy/discovery version bump was made. Verify old recovery classifications, admission and replay remain unchanged. Both files' before hashes trace directly to C183. All unchanged line endings are preserved.

## Evidence index

Root: `E:\AgentRocko\artifacts\maintenance\harness-pool-parallel-20260929\`.

- `source.diff`, `source-identities.json`, `originals/`, `line-ending-verification.json`, `source-chain-verification.json`.
- `targeted-tests.txt`: 45 passed, two new cases failed due to an import typo. `corrected-tests.txt`: only those two cases rerun, both passed. **47 distinct passing cases.** `lint.json`: clean Ruff F. `test_preview_failed_import.py` preserves the erroneous draft.
- `prior-audit-acceptance.json`: C185; no source mutations.
- `pool186/`: driver scope error before inference; cleanup succeeded. `live_pool_preflight_original.py` preserves that driver. The corrected driver checks fleet authorization before loading.
- `pool186a/result.json`, `qualification-verification.json`, `canonical-observations.json`, `verified-tool-results.json`, `resource-samples.json`, `all-events.json`, `qwen-observed-1.json`, `qwen-observed-2.json`, `source-inputs/`, `owner-prompt.txt`: full first mixed-team evidence. Eligible-selection previews occurred after agent creation but before workflow creation; the catalog was read first.
- `pool188/result.json`, `qualification-verification.json`, `canonical-observations.json`, `verified-tool-results.json`, `all-events.json`, `resource-samples.json`, `saved-selector.txt`, `inspect-listing-output.txt`, `review-verdict.json`, `owner-prompt.txt`, `initial-owner.json`, `operator-run.json`: assisted successful continuation.
- `live_pool.py`, `continue_pool.py`, `prepare_continuation.py`, `start_prepared.py`: historical one-time drivers, **do not rerun**. The operator helper calls the existing durable run-intent API on the validated unchanged prepared workflow; the existing runtime discovers it through its normal index. No second runner, plan rewrite, authority extension or process injection.
- `inspect_pool.py`, `qualify_parallel.py`, `qualify_completion.py`: saved-evidence verification, not product tests.
- `cleanup-verification.json`, `final-state.json`: no owned processes, credentials or model residency; AR stopped, Omni/3060 preserved, 3090 idle.
- `evidence-manifest.json`: final immutable evidence and handoff fingerprints. Recording/edit scripts are historical, not resume instructions.

Retained Linux state without credentials: `/tmp/ar-pool186` (driver failure) and `/tmp/ar-pool186a` (original and continuation). Offline exports should suffice; do not start WSL for an audit unless a concrete missing fact requires it.

## Claims to keep narrow

- The lead selected among three configured routes under operator task/role preferences. This is useful pool-selection evidence, not open-ended routing or comparative quality proof.
- Qwen's successful final call used 2,758 output tokens, below the old limit. The task wording also changed. Do not say a larger allowance alone fixed the earlier failure.
- The first parallel workflow stays historically blocked. Its completed Grok work was preserved and separately reviewed in the continuation.
- Independent review approved with qualifications about source descriptions; it did not run tests or certify imported helper implementations.
- The continuation required operator dispatch after the lead's turn limit. The observer also waited unnecessarily before recognizing that prepared-only state. This is recorded, not presented as unsupervised success.

## Next focused slice after audit

Address completion of authorized work before the lead's turn limit, and measured model-selected reply budgets. Preserve the distinction between preparing and running: merely exhausting a turn must not authorize effects. Avoid blanket budget/time increases, speculative new planners, extra providers, repeated successful workers or packaging work. B09-03 remains open; this is not a 10/10 readiness claim.
