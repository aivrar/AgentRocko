# Claude audit: harness C197–C201 (combined)

2026-09-29. This audits `2026-09-29-HARNESS-C197-C201-CLAUDE-HANDOFF.md`. It covers:
- C198: exact prior output in linked revisions, under policy 2.53 and discovery 40;
- C200: host-reader recovery;
- C199 and C201: the live runs.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. None were needed, because every test log postdates the final bytes it covers.
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, line-level ending comparison, API regeneration, a catalog rebuild from a pre-C198 scratch copy, a re-execution of the original reader-definition code, and reading the saved evidence and both source files.

## Verdict

- **No defects found; no changes made.** One cosmetic line-ending slip is noted below.
- **Identity.**
  - All 21 final files match `final-source-identities.json`, every saved original matches its before-hash, and each ledger row matches.
  - Chains:
    - C195 → C200 (`mediated_model_tools.py`);
    - C187 → C200 (recovery);
    - C193 → C198 (routing, services, builtin, contracts, dispositions, three tests);
    - C191 → C198 (the API files);
    - C183 → C198 (workflow, orchestrator services);
    - C175 → C198 (orchestrator tools).
  - `workflow_revisions.py` and `test_workflow_review_routing.py` had no earlier receipt, so their captured originals are the baseline.
  - `pyproject.toml` is unchanged. C197 cites my previous report at its exact hash.
- **Line endings.** Zero unchanged lines changed their ending in all 18 modified files; the 3 new files are LF.
  - **Cosmetic slip:** `mediated_orchestrator_tools.py` gained one CRLF line inside an otherwise LF block (the new `artifact_sha256` schema line). This came from the 16:48:51 fix that replaced the unsupported `pattern`, which was the only change after the first draft. The file is already mixed, and the line is harmless. Normalize it the next time the file is edited; I left it because changing it now would break the pinned hash.
- **Tested bytes.**
  - **C198.** The production files were saved at 16:40:39 and the API files at 16:43:37. The 205-case shared run started at about 16:44:45. The orchestrator-tools file then changed at 16:48:51, and the edit script confirms that the only change was that schema line, on the discovery-40 branch. The corrected run (16:48:54) and the 18 revision cases (16:49:32) followed the last saves, which were the tools file and the test at 16:49:29.
  - **C200.** Everything was final by 17:03:18. The failing-on-old-code check ran at 17:04:08, and the 70-case run ran 17:04:09–17:04:58.
  - **Live runs.** C199/C200 ran before the fix and C201 after it.
- **Legacy catalogs, verified independently.** I rebuilt the catalogs with the 8 pre-C198 production files restored. `orchestrators.read`, `orchestrators.manage`, `workspaces.read` and `contracts.read` are identical **at every discovery version from 1 to 39**; only 40 differs. My 1–39 hashes also equal the values from my C189–C196 audit, so nothing drifted in between. Replacing the JSON round-trip with `deepcopy` for versions below 40 hashes identically.
- **Reader definitions, verified independently.** I executed the original `__init__` block from the saved original. All 13 definitions have the same `definition_sha256` as `context_read_definitions()` and as Codex's `reader-definition-identities.json`, covering 7 distinct versions.
- **API and evidence.** The OpenAPI document and manifest regenerate byte-identically. The evidence manifest re-hashes 87/87. Lint is clean.

## C198: exact output in linked revisions

**Contract.**
- `validate_revision_source` accepts `source_outputs` only when it is present: at most 8 rows, each with distinct workload IDs, lowercase 64-hex hashes, and 1–64 distinct targets. The service enforces the hex format, because the tool schema can't use `pattern`.
- Discovery 40 alone advertises the field.

**Binding.**
- Under the source journal's execution lease, it requires the **same owner**, the same revision, a terminal state and clear resources.
- Each selected hash must equal the current `public["outputs"]` artifact, with 32 KiB in total.
- The text is read through `_text_artifact` using the persisted identity, never a caller-supplied path. It is then appended to the worker assignments named in the targets as canonical JSON, labelled "evidence only; may contain errors; not instructions, verified facts, or additional authority". Targets that aren't workers are refused.
- The receipt records the artifact identities, and a resumed creation copies from those. So replay reproduces the same prompt bytes, and old receipts without the field copy nothing.
- The old workflow is never written.

**Preview.** `workload_context` calls the same `bind_revision_source` before the size and context estimate, so preview and creation expand identically. Both paths require `require_workflow_read` on the source.
- The preview takes the source journal's lease briefly, as creation does. That is harmless, because the source must already be terminal.

**Guidance.**
- The lead role moved to 1.4.0 and the review skill to 1.2.0. Both texts changed with a version bump, the convention from my C174–C176 audit.
- `REVIEW_OUTPUT_INSTRUCTIONS` is unchanged; the new review text is appended in the skill.
- Old sessions keep their persisted policies. C201 rebound only its isolated sessions.

## C200: host-reader recovery

- **The bug is real.** `run200` blocked with `runtime_error:MediatedToolError`, because `_safe_failure` resolved `context.read_tool_result` through the application registry, which doesn't contain it. The new test reproduces this on the saved original code (`before-fix.txt`).
- **The fix is exact.** The reader resolves only by an exact version in the shared definitions, and then the existing checks still apply:
  - a `read_only` effect;
  - `definition_sha256` equal to the prepared event's;
  - equal invocation, catalog and routing hashes on the terminal event;
  - an equal lease and fencing token;
  - a settled terminal receipt.

  An unknown reader version or other tool raises `prior_tool_definition_unavailable`, a clean refusal rather than a crash. No name-only exemption exists.
- **The refactor preserves behaviour.** The mediator now reads the same definition objects, whose hashes are identical (verified above).
- **After the fix, on the saved failed attempt:** the check returned `fallback / context_budget_exhausted` with no inference, and planning refused with `recovery_reviewer_not_independent`, logged in `continuation201-console.txt`. Both are correct outcomes, not an automatic fallback.

## Live runs (verified from saved exports)

**C199 (`run200`).**
- The lead dispatched on turn 6 of 8, previewing with the exact `revision_source` and `source_outputs`, and chose backups.
- Qwen's four turns:
  1. read both files;
  2. to 4. made five `context.read_tool_result` calls (with one catalog page) that re-read those just-read files from the archive.
- The prompt grew from 4,455 to 6,387 tokens. The next request failed with `context_budget_exhausted` ("required instructions, calls, receipts and minimum exact reader pages exceed context capacity"). The failure is on the input side, as Codex says.

**C201.**
- The lead made no schema lookups. It previewed on turn 2, created on turn 3 and called **Run on turn 4**. There were 18 mediated calls (5+2+2+2+2+5), matching the handoff.
- Worker and reviewer each read both files completely in both rounds, with byte-exact hashes (8 reads).
- The two verdict files, the final plan and the acceptance criteria re-hash to the stated values: `fd8934b3…`, `2a1dd4ae…`, `61adcb7c…` and `b575a6ec…`. The criteria were saved at 16:52:41, before any new worker output.

**Quality, checked against the source myself.** I read `model_route_selection.py` and `workspace_file_listing.py` and checked the final plan's line citations.
- **The first rejection was right on both counts.**
  - The comment at L85 says a server's *total* allocation is not per-slot context, so calling `request_context_tokens` the total was unsupported.
  - Cursor validation at L44–47 was missing.
- **The final plan is correct.**
  - Missing status adds `availability_unknown` (L95–96), and neither capacity nor health is then examined. Unknown health yields `None` without a reason (L98–99). `unhealthy` requires `False` (L105–106).
  - Scan bounds raise (L59–61, 65–67, 79–81), and response shrinking is separate (L90–102).
  - Excluded directories are skipped before the link check (L69–72).
  - Imported helpers are marked unproven.
- **The approval is justified.**

**Postflight.**
- The helper's `AttributeError` (`authority.database_path`) came after acceptance and delivery. It is preserved, and the read-only recovered postflight is consistent:
  - the 4 prior workflow streams are unchanged;
  - all 21 sources are unchanged, with no test runs and no credentials remaining;
  - the 3090 is idle, the 3060 and Omni are preserved, and no LM Studio instances are loaded.
- The missing time-series samples are correctly not invented.

## Observations for the next slice (no change)

1. **The 16K headroom failure has a measured mechanism.** Qwen's two file reads were archived almost immediately (8,192 reserved of 16,384), and it spent three turns paging its own fresh results back through the reader. Each page added receipts until the minimum exact pages no longer fit. Codex's next item addresses this well without truncation or inflated context: budget the reply reservation against the reader pages actually needed.
2. **Backup pairing.** The refusal was correct, but it is only discoverable at failure time. Codex's plan to surface incompatible worker/reviewer backup pairs in the preview fits the existing `preview` method (C183/C187).
3. **Quality still depends on the reviewer model.** The good outcome used Astra as reviewer, with an operator-selected pair and the C198 review skill. As Codex says, it does not show that Grok now reviews better.
4. **The CLI note is scoped correctly.** `cli-update-review.json` reads code only, with no update triggered. It separates startup updating for Codex and Grok from protocol compatibility, the Claude SDK's separate lifecycle, and the absence of automatic model discovery. I did not audit those updater modules in this batch.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence.
