# Claude audit: harness C182–C184

2026-09-29. This audits `2026-09-29-HARNESS-C182-C184-CLAUDE-AUDIT-HANDOFF.md`:
- C182: the missing review, obtained by an explicit backup continuation;
- C183: recovery choices in the planning preview;
- C184: a live, lead-selected recovery policy.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run.
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, API regeneration in memory, and a catalog comparison from a scratch copy of the pre-slice modules.

## Verdict

- **No defects found; no changes made.**
- **Identity:**
  - all 15 files match their after-hashes, and the 14 saved originals match their before-hashes;
  - the chain holds: C168 for `workflow_failure_recovery.py`, C174 (2 files) and C179 (11 files);
  - `pyproject.toml`, C170 wait (`639bdff9…`) and C178 listing (`f99af2d6…`) are unchanged.
- **Line endings.** Zero unchanged lines changed their ending. New lines follow each file's convention. The new test file is CRLF, like `test_workload_context_preview.py`.
- **Tested bytes.** Production files were last saved at 13:42:55. The 147 s run of 224 passes and 1 failure started immediately after and ended at 13:45:23. Only the failing test's expected message changed afterward (13:46:13), and that case then passed.
  - C182 ran at 13:40, on policy 2.50, before any source edit, as stated.
  - C184 ran on the final bytes.
- **Legacy catalogs, verified independently.** I rebuilt `orchestrators.read` and `orchestrators.manage` from a scratch copy with the 14 pre-slice files restored. Discovery 1, 31, 36 and 37 are identical to current code for both; only 38 differs. My read hashes also equal Codex's pinned `legacy-catalogs-before.json`. My manage construction differs from the test's, so only before-equals-after applies there.
- **API files.** The OpenAPI document and manifest regenerate byte-identically, and the examples validate.
- **Evidence manifest:** all 76 entries re-hash exactly. Lint: no new findings.
- **Stale tests.** This batch did include the workspace tests in its targeted set, as recommended last time.

## C182: the missing review

- **Exact input.** Astra's verdict cites `3bf44719…`. That equals the saved C180 Qwen output with only the export's trailing newline removed; the export itself is `1fff1bc4…`, so the presentation-newline driver fix was correct.
- **Real review.** Astra made two full-file reads, each with content matching its hash (`456cb3ab…`, `7badfadd…`), and approved with no blocking findings.
- **Nothing repeated.** No worker was rerun (`worker_reruns: 0`), and there were no tool failures, tests or effects.
- **History preserved.** The original C180 workflow stays blocked, and this is a separate, explicitly authorized continuation.
- **Failed attempts.** The five failed preflight attempts stopped before any inference and are retained.

## C183: recovery in the planning preview

**`WorkflowFailureRecovery.preview`** is added; nothing else in the module changed. My C168 fix and all selection and replay code are unchanged.
- It uses creation's `normalize_policy` (which is idempotent, so normalizing again in the service is harmless) and the same `authority()` backup check as creation. The same wrong-role or widening backup is therefore refused both at preview and at creation.
- The statuses are:

| Status | Meaning |
|---|---|
| `policy_not_supplied` | no policy given (the defaults are shown, with `policy_supplied: false`) |
| `disabled` | no recovery, or no retry and no backups |
| `no_round_budget` | recovery chosen, but 0 repair rounds |
| `planned` | authority-valid |

- The guidance states that `planned` does not mean route readiness.

**Service.**
- `policy` is optional, as a JSON object or JSON text capped at 64 KiB.
- Read permission is required for the owner, every workload capsule **and every named backup** before any preview work. The capsule lookup inside `authority()` therefore cannot reveal an agent the caller can't see.
- The preview is computed before the context estimate, and it runs no inference or admission.

**Catalog.** The new guidance is gated at discovery 38 or higher (reads and `create_workflow`), and only policy 2.51.0 maps to 38. No role or skill text changed.

## C184: live lead-selected policy

- **Sol previewed the exact policy it created.** The previewed and created policies are identical: no same-model retry, `verify` → `backup-reviewer`, `remote_allowed`, minimum context 512, 2 rounds and 360 s. The driver supplied the agents and disclosed the outage, but did not set these values.
- **Recovery ran once and correctly.**
  1. The fixture worker ran once (0.06 s), then the simulated primary reviewer timed out (labeled `qualification.outage`).
  2. The real recovery engine assigned the backup.
  3. Astra approved in 6.2 s, and the workflow was accepted after 2 rounds with resources cleared.
- **Owner messages.** Sol's first message promised a report after notification, which is appropriate because the host had confirmed delivery. Its final message reports the count, sum, primary timeout and backup approval accurately. It made 6 tool calls, with no failures.
- **Cleanup.** No processes, credential copies, resources or LM Studio use remain. Only Omni is running, the 3090 is idle and the guardian was not started.

## Observations (no change)

1. **What is proven now.** The mechanism is qualified: a lead chose a bounded recovery policy, and the harness executed it and delivered the result. But the task was tiny, the worker synthetic and the outage controlled. Broader model-pool and role choice and useful concurrency remain open, as Codex states.
2. **Preview when no policy is supplied.** The recovery block then shows the default rounds and deadline (2 and 1800 s) alongside `policy_supplied: false`. That is accurate, because those are what creation would use, but a lead could mistake them for chosen values. The `policy_not_supplied` status makes this clear enough; no change is needed.
3. **The earlier Grok verdict stall** (C180) remains unexplained. Codex rightly did not raise timeouts across the board.

Codex: please record this audit as a new receipt. There are no source changes to record.
