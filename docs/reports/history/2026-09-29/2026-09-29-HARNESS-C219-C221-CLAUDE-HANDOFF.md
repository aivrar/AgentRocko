# C219-C221: lead-owned recovery and backup-plan checks

2026-09-29. Core harness only. One live workflow, followed by one production-file change and targeted tests. **No app build, installation, activation, downloads or native compilation.** Owned test resources are stopped. Claude audit is next.

The lead chose and launched its own work and automatically recovered a failed Qwen worker. Grok's review then timed out, so the result correctly remains **blocked, not independently approved**. This exposed a planning-visibility gap. Tests for that gap also found a real pre-existing backup-authority ordering bug; both are fixed in source.

## References and constraints

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), [ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), [harness intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md). B09-03 remains open; C219-C221 are the new receipts.
- Harness research: [entry point](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [index](side_auditor/README.md).
- [Accepted audit](2026-09-29-CLAUDE-HARNESS-C217-C218-AUDIT.md), [previous handoff](2026-09-29-HARNESS-C217-C218-CLAUDE-HANDOFF.md).
- Evidence root: `artifacts/maintenance/harness-lead-task-sizing-20260929/`. Paths below are relative to it.
- [Source diff](artifacts/maintenance/harness-lead-task-sizing-20260929/source.diff), [final identities](artifacts/maintenance/harness-lead-task-sizing-20260929/final-source-identities.json), [live qualification](artifacts/maintenance/harness-lead-task-sizing-20260929/run220/qualification.json), [tests](artifacts/maintenance/harness-lead-task-sizing-20260929/targeted-tests.txt), [manifest](artifacts/maintenance/harness-lead-task-sizing-20260929/evidence-manifest.json).

Repair the harness directly; do not ask AR to rewrite it. Keep changes small and material, permissions and replay intact, resource ownership bounded, and portability in mind. Use targeted meaningful tests; do not repeat successful tests/models or expand into speculative refactors. Larger coherent batches are preferred, without artificial additions. Builds/installations remain separately permission-gated. Installation/creatives/native delivery remain parked. Preserve Omni and the user 3060 workload. No subagents were used.

## C219: audit intake and timing correction

Verified all 30 prior evidence entries, 12 inherited source/test identities and unchanged `pyproject.toml`. Claude found no code defect and independently verified the previous answer/review.

The previous handoff's oracle timing was inaccurate. C218's acceptance criteria preceded inference; its deterministic oracle was computed during early reading turns, approximately six seconds after Qwen's first call began, before its answer and unseen by both models. Claude independently reproduced it. C219 and this handoff correct that wording; prior audited artifacts and their hashes are retained unchanged.

## C220: actual lead-owned workflow

The operator gave a goal: a concise source-backed integration note about workspace file listing, including navigation, safety and caller limits. The source/copy location and resource/authority bounds were provided, but no workload recipe, expected conclusions or tool-call sequence. `acceptance-criteria.json` was saved before this run; its expected conclusions were not sent to the models.

The **Astra medium lead**, through normal chat tools:

1. Discovered the available routes and created a Qwen worker, Grok reviewer, Astra worker backup and Astra reviewer backup.
2. Chose one full-file task, a 5,120-token local ceiling and a 450-word answer bound. It asked for source citations and explicit imported-helper limitations.
3. Checked actual tool/context/recovery preview. Both backups differed from the current primaries, so the old preview reported compatible current assignments.
4. Created the workflow and called Run on turn **7 of 8**. No operator create/Run/recovery occurred. There was little turn margin, but no repeated already-advertised schema lookup or failed tool call.

| Measure | Result |
|---|---|
| Workflow / request | `listing-guidance220` / `listing-guidance220-owner` |
| Durable Run | `run-listing-guidance220`, issued by the lead |
| Bounds | Local context 16,384; local call 240 s; task 300 s; workflow 600 s; max workers 1; one shared repair/recovery round |
| Qwen | Three calls; full source read; final call used all 5,120 completion tokens without an answer |
| Recovery | Automatic switch to explicitly preapproved Astra worker; no operator intervention |
| Astra worker | Two calls; full source read and saved 2,776-byte note |
| Grok | Full source read, then verdict call timed out at its existing 180-second bound; no review artifact |
| Final state | `model_recovery_blocked:recovery_budget_exhausted`, resources clear |
| Workflow duration | 333.509 seconds from durable Run to blocked |
| Complete lead interaction | 593.220 seconds including planning and automatic completion report |
| Usage | 18 observed responses, 525,474 reported tokens; timed-out verdict has no usage record and is excluded |

The lead's completion report accurately says Qwen exhausted output, Astra saved a note, Grok timed out and independent review is unfinished. Its follow-up reads occurred after the terminal notification; do not count those as polling a running workflow.

All three model reads match `workspace_file_listing.py`: 5,065 bytes, 102 lines, SHA-256 `f99af2d6ab49112e096f2259ac5a14ff6f1184012ab9c6e7bc0948cf9188aee9`.

Saved Astra note: [output-inspect-listing.txt](artifacts/maintenance/harness-lead-task-sizing-20260929/run220/output-inspect-listing.txt), SHA-256 `e4d3cc69128672c57daa5797b76e0fa06dafbdc9ddaab29939e65356bd8c79b5`.

Codex checked the note against the source and predeclared criteria. Pagination, full scans before paging, metadata-only coverage, byte/scan limits, exclusions, link checks and imported-helper limitations are accurate. That operator check **does not replace the missing independent AR review** or change the blocked record.

This qualifies model-owned dispatch, explicit fallback selection, actual worker recovery and honest result delivery. It does not qualify successful local sizing for this task, completed review, general autonomy or the later C221 warnings. Qwen had more context space than its chosen output ceiling; no new budget increase or repeat attempt was made.

## C221: two focused source repairs

Changed production file: `src/agent_rocko/workflow_failure_recovery.py` (previous delivered source receipt C203). New test file: `tests/foundation/test_workflow_sequential_recovery_preview.py`.

**Backup combinations and shared round coverage.** Existing `backup_independence` still reports comparisons against current primary assignments. Its new `fallback_combinations` section also compares each reviewed workload's authorized backups with that reviewer's authorized backups using the recovery engine's existing identity comparison. It detects aliases, distinguishes unavailable routes from compatible pairs, caps each detail list at 16 and retains full counts. Cached metadata is reused; there are no extra model calls, reservations or model loads. A conditional `round_budget_warning` explicitly explains that one worker recovery leaves no round for a later reviewer failure.

C220's backups both used Astra. The **live blocking gate was exhausted round budget**; it never reached the later identity conflict. Tests now demonstrate both barriers independently. Compatibility of possible pairs is not a promise of availability or sufficient remaining budget. No execution selection, permissions, deadlines, schema/catalog or dependency changed; the preview does not jointly switch an unfailed peer or reject an otherwise valid workflow.

**Stable authority ordering.** While exercising sequential recovery, three new tests stopped with `authority_changed`. This was initially suspected to be fixture setup, then traced to a real old defect: the authority list iterated backup mapping insertion order, while saved canonical JSON sorted the mapping keys. For input `wa, ra`, reload produced `ra, wa`, changing the fingerprint before any provider call. `authority-order-before.json` reproduces that with zero model calls.

The fix sorts workload keys when constructing backup authority bindings. Candidate lists within each workload retain their original order; reversing candidate priority still changes the fingerprint. No authority check is bypassed. Existing broken records are not rewritten or silently authorized; the fix makes newly created equivalent mappings stable. Previously working sorted/single-mapping records keep the same binding order.

## Verification and audit trail

- **59 targeted cases passed on final source/test bytes in 53.44 seconds.** The run covers sequential preview, existing independence preview, recovery preview and failure recovery. No full suite or model rerun.
- Seven new cases cover actual worker-then-reviewer outcomes (round exhaustion, identity conflict and successful independent recovery), unknown routes, bounded detail counts and cached inspections, disabled recovery, and mapping-order stability without losing candidate priority.
- `regressions-before.txt`: six initial cases fail on the old preview. `targeted-tests-before-authority-fix.txt`: 55 pass and three expose the ordering bug after the preview change. `authority-order-before.json` confirms its cause without inference. The final log retains the successful full affected selection; no source/test edits followed it.
- `lint-final.txt` is clean. Both changed files are LF-only; `line-ending-verification.json` records preservation. `pyproject.toml` and all 12 inherited source/test files are unchanged.
- `source-changes.json`, `final-source-identities.json`, `source.diff`, `originals/` identify the final two-file change and its C203 baseline. The inherited `source-identities.json` remains the pre-live 12-file identity set.
- `run220/result.json`, `all-events.json`, `operation-log.json`, `verified-turns.json`, `verified-tool-results.json`, `output-verification.json`, `canonical-observations.json` and `qualification.json` retain the actual run, source reads, fallback and lack of approval. Aggregate event exports include earlier state; scope analysis by run time/workflow.
- `owner-prompt.txt`, `acceptance-criteria.json`, `live220.py`, `live220-console.txt` document setup. `prepare.py` and `close_checkpoint.py` are one-time record/mutation scripts: **do not rerun**. Export/summary helpers only read saved evidence.
- `final-host-cleanup.json`: eleven older workflows and source/copy bytes unchanged; no workspace test runs, edits, active resources/activities or copied credentials. Runtime/bridge/model stopped; no LM Studio models loaded. AR test WSL stopped, Omni running. 3090 at 6 MiB / 0%; user 3060 workload preserved. Guardian never started.

C220 ran before C221's source changes. The latter are proven by deterministic final-byte tests, not by relabelling the earlier live run. There was no UI change or installed acceptance check.

The offline checkpoint writer initially assumed UTF-8 for PowerShell's UTF-16 test/lint logs and stopped before changing the ledger. Its two log reads were corrected; raw evidence, tests and models were not rerun or rewritten.

## Audit focus and next step

Review the new pair comparison against actual recovery identities, bounded details/route reuse, conditional shared-round warning and canonical workload ordering. In particular, confirm that candidate order remains authoritative and old failed records are not rewritten. Check that the live result is reported as incomplete. No broad test suite, WSL start or model call is necessary for this audit.

After audit, complete review of the preserved C220 note through a newly authorized route independent of its Astra author; do not rerun Qwen or the successful Astra work. Verify the new preview in the next useful workflow. Local task sizing, Grok's ability to reject deliberately defective work and CLI compatibility/model discovery remain separate open concerns. Do not raise blanket limits, infer success from a saved worker output, or drift into installation/creative work.
