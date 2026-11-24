> **Latest: C132-C133, 2026-09-28 ? independent audit corrections accepted.** [Claude audit](2026-09-28-CLAUDE-HARNESS-C129-C131-AUDIT.md) fixed superseded/settled transaction rollback and durable acceptance hidden by a stale journal; handoff error detail is preserved. Codex verified hashes and reviewed25passing guardian tests/2intentional skips without rerunning. C133 also corrected the lead-orchestrator wording;3targeted guidance cases pass. [Acceptance, follow-up diff and resume](artifacts/maintenance/harness-c129-c131-audit-acceptance-20260928/RESULTS.md).
>
> Native changes remain uninstalled; keep installed guardian stopped. Claude's offline test compilation was within the existing permission. No new app build/install/activation,model or WSL work. C130 is still a failed coding qualification. Structured copy-ID assignment remains conditional on the next useful live run. Broader B09/B10 remain open. The original audit-request text below is historical.

# Harness C129-C131 review and resume

2026-09-28. Harness only. Ready for independent audit. C129 and C131 source changes pass targeted tests; C130 live coding attempt failed safely and is retained as failed evidence. All owned work is stopped.

## Read first

- [Current source of truth](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md)
- [Authoritative work ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json)
- [Harness audit intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md)
- [C129 results and remaining startup limits](artifacts/maintenance/harness-startup-recovery-20260928/RESULTS.md)
- [C129 exact diff](artifacts/maintenance/harness-startup-recovery-20260928/source.diff) and [four-file hashes](artifacts/maintenance/harness-startup-recovery-20260928/source-identities.json)
- [C130 bounded plan](artifacts/maintenance/harness-natural-workflow-20260928/PLAN.md) and [driver changes from C122](artifacts/maintenance/harness-natural-workflow-20260928/driver-changes.diff)
- [Previous C127/C128 handoff](2026-09-28-HARNESS-C127-CLAUDE-AUDIT-HANDOFF.md) and [clean independent audit](2026-09-28-CLAUDE-HARNESS-C127-AUDIT.md)
- Broader research: [side_auditor/START_HERE.md](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md).

## Rules

Direct assistant repairs to the harness; no AR self-repair of the harness. Small complete changes, meaningful targeted tests, no speculative refactors or provider matrix. No successful-suite repetition. Preserve original line endings and unrelated edits; source receipt hashes and saved originals are the baseline, not dirty Git. User authorized necessary fast development work and targeted native test compilation after discussion. No portable build, package, install, activation or compaction is needed for this slice. Keep installed guardian stopped: its incompatible accepted-build rollback remains unfixed in installed binaries. No guardian-state edits or activation replay. Leave user LM Studio and unrelated Omni WSL alone. Do not rerun historical one-shot scripts.

## Review C129

1. native/windows_guardian/src/main.rs: shared rollback_transaction refuses health_verified/completed before mutation; the exhausted normal-start branch now enters safe mode preserving active identity. Failed unaccepted activation still uses its existing rollback sites. Accepted downgrade now requires a future compatible recovery mechanism; there is no claim of transparent downgrade. Check every explicit/automatic rollback caller against that boundary.
2. native/windows_guardian/src/replacement_tests.rs: actual temporary replacement envelopes, retained bytes and identities; accepted rollback refusal and unaccepted rollback success.23 native tests passed,2 intentionally ignored; clippy all-targets passed.
3. packaging/linux/configure_resources.py: immediate flushed stderr stage messages, success stdout still one JSON object. No budgets, checks, timeouts or schema changes.
4. tests/packaging/test_configure_resources.py: two new real temporary config/DB cases prove failure-stage visibility and clean success JSON. Both failed on old code; all16 targeted cases now pass. Ruff clean. All four files keep LF; root pyproject unchanged.

Saved originals, before/after diff, exact identities, native test/clippy and Python logs are under artifacts/maintenance/harness-startup-recovery-20260928/. Rust tests compiled only a test executable, not a portable app image.

## Startup evidence limits

Retained old logs narrow the historical two300s failures to resource bootstrap after settings. One read-only installed import/database profile completed in5.830s with integrity OK; it does not establish the cause or a repaired normal startup. Stage diagnostics will identify a future stall. No live database reconciliation or installed launch. Prior6.985s clean normal shutdown remains valid; no need to repeat it. B10-02/03/04 remain open. The retained active build is build-2c8266017044fdb25fad999e6470c0b7dfc5c70883c201c83965a5a07f04549d; do not roll it back against newer records.

## Scope limits and deferred work

User wants size/portability considered later. Current observations are retained in C129 RESULTS (~15.68GB portable output,~50.53GB Linux used,~140.20GB VHD logical length); no promise of exact reclaimable storage. Compaction is not required to develop/test the harness. No cleanup task or model downloads added here. Broader B09/B10, image structured output and installed candidate qualification remain separate. This slice does not certify 10/10 app readiness.

## Review C130-C131

[Live observation and corrective guidance results](artifacts/maintenance/harness-natural-workflow-20260928/RESULTS.md), [exact two-file diff](artifacts/maintenance/harness-natural-workflow-20260928/source.diff), [identities](artifacts/maintenance/harness-natural-workflow-20260928/source-identities.json), [cleanup verification](artifacts/maintenance/harness-natural-workflow-20260928/natural130/observation-verification.json).

C130: one real Sol-medium owner/Qwen worker/Astra-medium reviewer attempt. Owner selected correct edit phase and started work without status polls; Qwen supplied workflow/capsule IDs as experiment_id,then pursued unavailable binding tools because of misleading host advice.8local calls,maximum estimated context13063/16384,308.789s through cleanup. No coding/test/review success. The driver stops on blocked; it cancelled automatic failure delivery during cleanup,so that path is not qualified. Do not blame it on a measured production delivery defect. No rescue/retry.

C131: src/agent_rocko/workspace_commands.py changes only the missing-binding error for capsule callers. Correct assigned ID guidance; no implicit substitution,global listing,path disclosure or permission changes. tests/foundation/test_workspace_file_paging_tools.py adds2regressions covering rejection,correction,outsider denial and unchanged source/grants.2before-fix failures;18focused cases pass;ruff clean. Saved originals retain their existing line endings (workspace_commands.py originally493CRLF+7LF); a transient editor normalization was corrected before recording,with identical tested text.

Cleanup independently checked: source and copy unchanged,pyproject exact,zero task effects/resources/activities,owned model unloaded,credentials deleted,no owned Linux processes. AR WSL then terminated to restore its original stopped state; user LM Studio and unrelated Omni WSL untouched. No app rebuild,activation or new models. Next useful live task can observe guidance effectiveness; do not repeat synthetic runs just for a green receipt.

## Suggested bounded audit

Read all6changed source/test files across C129/C131 and their call boundaries; examine saved C130 inputs/results independently. Check rollback refuses accepted phases before effects while unaccepted failure recovery remains; errors do not widen authority. Do not rerun passed suites without a concrete reason. Record any correction as a new receipt after C131 rather than editing historical evidence. This is a good audit checkpoint; broader B09/B10 stay open.
