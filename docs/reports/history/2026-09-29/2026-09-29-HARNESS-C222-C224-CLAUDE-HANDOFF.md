# Harness C222-C224: audit intake and independent saved-result review

2026-09-29. Core harness only. Source of truth: [four-donor scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md), backed by [work-ledger.json](docs/reports/audits/2026-09-26-four-donor/work-ledger.json), active item **B09-03**. Research and broader harness plans remain indexed in [side_auditor/START_HERE.md](side_auditor/START_HERE.md) and [HARNESS-AUDIT-INTAKE.md](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md).

This checkpoint closes the missing independent review of C220's saved Astra note. It does **not** turn the original blocked workflow into an accepted workflow or establish autonomous recovery. There is one production help-text change; no new execution policy, tools, permissions, dependencies, native code, app build, install, activation or download.

## C222: clean audit accepted, attribution corrected

[Claude's C219-C221 audit](2026-09-29-CLAUDE-HARNESS-C219-C221-AUDIT.md) found no defects. Intake independently rehashed all 14 final source/test identities and 43 retained evidence entries. No previous tests or models were repeated for intake. The C168 rejection-safety guard and C221 authority sorting remain unchanged.

Corrections to interpreting C220:

- The operator fixed one shared recovery round, a 600-second workflow deadline and one worker, and suggested Astra plus the earlier small-task token measurement.
- The lead chose task wording, the 5,120-token reply ceiling and Astra for both backups. The exhausted round therefore does not demonstrate the lead's own round budgeting.
- Grok's 180-second call limit came from `live220.py`, not AR settings. The saved LM Studio setting was a separate 240 seconds.
- Even another round would not have made an Astra reviewer independent of the fallback Astra author.

Historical evidence is immutable; these corrections are recorded in C222 and `audit-acceptance.json` rather than rewriting the old handoff, qualification or receipts.

## C223: complete the shared-budget warning

Only `src/agent_rocko/workflow_failure_recovery.py` changed, from its C221 identity. The conditional warning now says using the shared round for a worker leaves none for a later reviewer failure **or review repair**. The general guidance already described that behavior. The trigger, actual recovery, authority, limits and older saved records are untouched. This runtime preview string does not change the tool schema/catalog.

The existing seven sequential-recovery/preview cases passed on final source bytes in **10.25 seconds**. Ruff is clean. No new test merely restates the help text; no broad suite or repeated 59-case run. LF line endings and all 13 carried source/test identities are preserved. `pyproject.toml` also retains its earlier recorded hash.

## C224: Sol reviews exactly the saved Astra note

The existing validated **review-only operation** path was used, as in C182. This was an operator-selected continuation, with no lead planning call and no worker dispatch. Its operation is `saved-listing-review224c`, run ID `run-saved-listing-review224c`, context ID `explicit-listing-review224c`.

The new reviewer uses the available Codex CLI model **gpt-5.6-sol, medium reasoning**, a deliberately selected 180-second per-call limit, 300-second operation cancellation bound and 4,096-token output ceiling. Those are this qualification's operator settings, not newly imposed product defaults. The two actual calls took 21.809 and 16.445 seconds.

The production route resolver kept the saved author's `model-route:reviewer` identity as Astra and bound the other fixed route to Sol for this isolated operation. Existing capsules were not rebound. A new read-only reviewer capsule uses that Sol route. AR's existing identity comparison confirms the author and reviewer differ; only the reviewer is scheduled. No background workflow runtime was started, so old work could not resume.

The context uses the original successful fallback operation's actual worker assignment and immutable receipt, with a new reviewer assignment. AR's context validation and artifact reader verify it before running. The evidence sent to Sol is exactly:

- Worker output SHA-256: `e4d3cc69128672c57daa5797b76e0fa06dafbdc9ddaab29939e65356bd8c79b5` (2,776 bytes).
- Source: `src/agent_rocko/workspace_file_listing.py`, SHA-256 `f99af2d6ab49112e096f2259ac5a14ff6f1184012ab9c6e7bc0948cf9188aee9` (5,065 bytes, 102 lines).

Sol made **one successful file read**, returning the whole file with exact matching bytes/hash, then approved the note. Its verdict explicitly discusses pagination, cursor ordering, safety/exclusions, scan/cancellation/output bounds and the limits of imported-helper conclusions. It cites the exact worker-output hash. Codex checked this verdict against the unchanged source and saved note; no unsupported material claim was found.

| Measure | Observed |
|---|---|
| Operation duration | 39.800 seconds |
| Provider calls | 2, both Sol reviewer calls |
| Provider time | 38.253 seconds |
| Reported tokens | 35,926 prompt + 752 completion = 36,678 |
| Worker or lead calls | 0 |
| Workspace edits / test runs | 0 / 0 |
| Original C220 workflow | Still blocked and byte-for-byte unchanged |
| Prior journals preserved | All 12 checked snapshots |
| Review artifact SHA-256 | `9a96ae2040e7b1394a36ec092c6cccd1467073418572a6f29e9c7cd9a22f218b` |

This demonstrates independent review of preserved work without duplicate execution. It does not qualify autonomous backup selection, fix Qwen's earlier task sizing, or prove Grok can reject bad work.

### Qualification helper mistakes, retained transparently

Two preflights stopped **before model calls**:

1. `review224` supplied a different resource-budget configuration to a retained broker; the broker correctly refused it. The helper was changed to reuse the exact existing budget.
2. `review224b` used a chat-only capsule accessor for a worker. The helper was changed to use the agent graph's actual capsule objects. This preflight created a read-only reviewer capsule but never ran it.

Each attempt, console and helper version is retained. New IDs were used for the successful `review224c`. These were operator/helper mistakes, not AR defects. The final helper selected the locally listed `gpt-5.6-sol`, rather than assuming a newer Sol model name. Two offline reporting reads also needed encoding/result-field corrections; they caused no extra model calls, tests or production edits.

## Cleanup and evidence

Owned resource and activity counts are zero, the copied CLI credential was removed, source/copy files and all 12 previous workflow journals are unchanged, and workspace test-run count remains zero. AR test WSL is stopped; Omni alone remains running. LM Studio was not used or modified, no local model was loaded, the 3090 is idle at 6 MiB, and the user's 3060 workload was preserved. The installed guardian never started.

Evidence directory: [artifacts/maintenance/harness-saved-review-20260929](artifacts/maintenance/harness-saved-review-20260929).

- `audit-acceptance.json`: audit fingerprint and attribution corrections.
- `source-changes.json`, `source.diff`, `originals/`, `final-source-identities.json`: one-line source delta and carried identities.
- `targeted-tests.txt`, `lint.txt`: untouched PowerShell UTF-16 logs.
- `review224c/result.json`, `review.txt`, `saved-worker-output.txt`, `qualification.json`: outcome, exact input and strict review.
- `review224c/verified-turns.json`, `verified-tool-results.json`, `all-events.json`, `operation-log.json`: hash-verified provider/tool artifacts and retained events. The aggregate event export includes earlier history; scope analysis to this attempt's start timestamp.
- `review224/`, `review224b/`, saved preflight helpers and console logs: failed preparations, with no inference.
- `host-cleanup.json`, `evidence-manifest.json`: final cleanup and file inventory.
- `accept_audit.py`, `close_checkpoint.py`: one-time ledger writers; **do not rerun**. `review_saved.py` is the actual successful qualification helper, also not for replay. `export_run.py` only reads saved artifacts.

## Audit boundary and next core work

This checkpoint is ready for Claude's targeted evidence/code audit. No full suite, model run or WSL start is necessary: the production change is help text, and the live evidence is retained.

After this checkpoint, the next useful core qualification is a **deliberately defective, source-checkable answer for Grok to review**, with acceptance criteria saved before inference and explicit reasoning/time limits. Positive approvals alone do not establish rejection quality. Then test lead-owned small local assignments and compatible backup/round choices without attributing operator-imposed limits to the model. The lead's thin turn margin, CLI compatibility/model discovery, and broader side-audit backlog remain open. Do not repeat the unchanged C220 task, raise blanket limits, load local models for a saved review, or drift into installation/creative work. B09-03 stays open; no overall 10/10 claim.

Continue the user's efficiency rules: smallest complete scoped changes, targeted final-byte tests, no successful reruns without relevant changes, no speculative refactors, source-only execution, portability/ownership preserved, direct harness repairs by Codex. Any app delivery/build still needs the user's authorization.
