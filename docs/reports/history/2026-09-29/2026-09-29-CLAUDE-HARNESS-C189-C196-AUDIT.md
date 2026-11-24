# Claude audit: harness C189–C196 (combined)

2026-09-29. This audits `2026-09-29-HARNESS-C189-C196-CLAUDE-HANDOFF.md` together with the C189–C191 source handoff. It covers:
- C190: recent-tool preferences;
- C191: the example fix;
- C193: larger workflow previews under policy 2.52 and discovery 39;
- C195: a 32 KiB recent-schema page;
- C192, C194 and C196: the live attempts.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use.
- No source changes. The ledger and Codex's evidence are unchanged.
- I ran one targeted test set on the final bytes to close a coverage gap (below).
- Everything else was offline: hashing, line-level ending comparison, API regeneration, a catalog rebuild from a scratch copy of the pre-C193 modules, and reading the saved evidence.

## Verdict

- **No defects found; no changes made.**
- **Identity.**
  - All 16 final files match `source-verification.json`, and every saved original matches its before-hash.
  - Each chain matches the ledger's previous `after`:
    - `mediated_model_tools.py`: C170 → C190 → C195;
    - `orchestrator_fabric.py`: C137 → C190;
    - the C193 files: C183 → C193;
    - the API files: C183 → C191.
  - `mediated_harness_composition.py` is untracked in git and has no earlier receipt, so its captured original is the stated baseline.
  - `pyproject.toml` is unchanged.
- **Line endings.** All 18 file changes, including the intermediate C190 bytes, have **zero** unchanged lines with changed endings. Added lines follow each file's convention: CRLF in the mediator, services, tool contracts, builtin tools, routing and dispositions; LF in the fabric, composition and the two new test files. That includes the mixed-ending `test_harness_routing.py`.
- **API files.** The OpenAPI document and manifest regenerate byte-identically. The new example note is 888 characters, within the 1,024 bound.
- **Evidence manifests:** reuse 27/27 and live 103/103 re-hash exactly. Lint is clean in all three slices.

**Tested bytes.**
- **C193.** The production files were saved at 15:40:34, and the 124 passing cases ran afterward. The new test file (15:43:18) and the dispositions manifest (15:43:39) came before the corrected run of 5 at 15:43:43. The manifest has no `src` consumer, so it cannot affect other tests.
- **C195.** The mediator was last saved at 15:55:54 and its test at 15:57:39, and the 11-case run followed at 15:57:46.
- **The gap I closed.** The 29 rollover and schema-lifetime cases ran at about 15:51, before the final C195 edit. I ran them once on the final bytes, together with the 6 optional-page cases that exercise the changed budget: **35 passed**. The log is in `artifacts/maintenance/claude-harness-c189-c196-review-20260929/`.
- **Live runs.** C192 ran before C193 and C194 before C195. C196 ran on the final bytes.

**Legacy catalogs, verified independently.**
- I rebuilt the catalogs from a scratch copy with the four pre-C193 production files restored.
- `orchestrators.read`, `orchestrators.manage`, `workspaces.read` and `contracts.read` are identical before and after at **every discovery version from 1 to 38**; only 39 differs.
- My 38 read hashes equal Codex's `legacy-catalogs.json` entries exactly.

## C190/C195: recent-tool preferences and the page

**Reader (`_recent_chat_tool_ids`).**
- It reads the capsule's own session: at most 3 recent completions, each with 64 prepared and 64 succeeded records, and it verifies every chain through `read_stream_events_by_type`.
- It keeps only `allow` invocations that succeeded, maps `tool.schema` calls to the requested ID, excludes discovery tools, and stops at 12.
- A failed lookup has no success record, so it cannot contribute.
- Store and OS errors degrade to normal discovery with a warning.

**Authority.**
- `_initial_tool_preferences` keeps only IDs visible in the **current** routed catalog. It stores IDs, never schema bodies.
- Preferences only change ranking, and the permission-sensitive paths are untouched: approval, `forced_ids`, required schemas and the exact request check.
- Workers and reviewers get no callback, so their markers and requests are unchanged.

**Saved runs.**
- New chat markers save `preferred_tool_ids` and `recent_schema_page_bytes` (24 or 32 KiB). Resume validates both, and the page field is valid only alongside preferences.
- Markers without the fields take the old path: no note, no bonus and a 24 KiB page.
- Completed replay is untouched.

**32 KiB page.**
- It applies only when all of these hold: `context_version >= 11`, some preference is still unused, the declared context is at least 32,768 tokens, and the saved page is 32 KiB.
- It is `min(32 KiB, required_schema_budget)`, the same real-capacity bound that required schemas already use. The final exact-request check still refuses anything over the context.
- A preference is dropped once its tool is called, whether the call succeeds or fails. So the larger page lasts **until every preferred tool has been used**, not merely until the first one is. That matches the tests and is harmless; the handoff's wording is slightly loose.

**Explicit names.** A tool the user names in the current request outranks history (+2000). This applies only when preferences exist, so legacy ranking is unchanged.

## C193: preview input size

- **Discovery 39 only.** The generic `orchestrators.read` `payload_json` limit rises to 32,768 characters.
- **No leaks into older versions.** The override edits `tool.as_dict()["argument_schema"]`, which is a deep copy of a frozen schema.
- **Bounds and permissions unchanged.** The 64 KiB encoded-argument bound, service validation and capsule visibility remain, and all three are tested with the real registry. The tool stays `read_only` with no approval.
- **Versioning.** Policy 2.52.0 maps to 39, and the table adds `39: "1.3.0"`. The routing and phase-disposition versions moved together.
- **Rebind.** C194 rebound the test lead through the existing `orchestrators.manage` `routing_rebind` action: status `rebind_ready`, with the system policy matching.

## C191: example

The example now says its retry covers only transient failures, that exhaustion and malformed answers need an authorized backup, and that `workloads_without_fallback` shows which workloads have none. It still grants only the retry. This closes my C182–C188 observation 2.

## Live attempts (verified from saved exports)

- **C192.** Each of the five `tool.schema` calls asked for a tool that was **absent from that turn's advertised page**. For example, `run_workflow` was advertised on turns 1–2, then dropped on turn 3, when its schema was requested. So these lookups were forced by the 24 KiB page, not redundant. Both workload previews were refused at input as `invalid_arguments` ("payload_json is too long… Nothing was approved or executed").
- **C194.** Previews of 6,579 and 5,097 characters passed. The lead lowered Qwen's allowance from 16,384 to 10,240 between them. There was still no creation within 8 turns.
- **C196.**
  - All 7 preferred tools were on the first page (10 tools advertised), with zero schema lookups.
  - Turn 1 made the existence read, which failed as `handler_failed` "Requested durable object was not found" with no effect. Turn 2 created the agent and turn 3 ran the preview. The lead created the workflow on turn 4, called **Run on turn 5** and ended on turn 6.
  - Token totals match: 182,741 over 6 calls and 154,883 over 5.
  - Qwen: `finish_reason: stop`, 2,518 prompt and 6,156 completion tokens, about 119 s. Grok: 51.7 s.
  - The verdict cites the worker plan `7772fb83…` (5,099 bytes), which I re-hashed.
  - There was one round and no operator run. The runtime stopped cleanly, and cleanup is verified: the 3090 is idle, Omni and the 3060 are preserved, and the guardian stayed stopped.
- **Content quality is failed, correctly.** I checked the supplied evidence (`approved-findings.json`, `4f63a9cd…`). It is only the C188 review summary, and it says just "local per-slot context".
  - Qwen invented slot filtering (case 2) and merged absent status with unknown health (case 3).
  - Grok not only missed these; its verdict affirmatively states "No unsupported implementation guarantees… were found."
  - Astra's completion message identifies all three problems accurately. Codex correctly keeps the mechanical acceptance and doesn't rewrite it.

## Observations for the next slice (no change)

1. **The review checked form, not claims.** Grok's approval verified the constraints (six cases, placeholders, no executed-test claims) but did not trace each expected observation back to a supplied sentence. Codex's plan addresses both halves:
   - pass the exact relevant evidence rather than a summary;
   - make unsupported assumptions a blocking review finding.
2. **The owner's objection has no path yet.** Astra found the defects only after `accepted`, and the harness has no route from that objection to a correction. Codex's bounded-continuation item is the right fix. It should keep the accepted record immutable and treat the continuation as new, explicitly authorized work.
3. **Recovery is still declined.** In C194 and C196 the lead saw the new guidance and still disabled recovery, and it said so honestly. The preview is informative but does not change the choice, so this needs its own qualification, as Codex states.
4. **Existing sessions don't get the fix automatically.** Sessions on 2.51 keep the 4,096-character generic preview until rebound. That is correct for compatibility, but an existing lead in the installed app would hit the C192 refusal until it rebinds.
5. **A stray bytecode file sits in the C193 originals.** It is `originals/src/agent_rocko/__pycache__/mediated_application_services.cpython-313.pyc`, apparently written when the originals were imported. It is outside the identities and harmless, but future captures should set `PYTHONDONTWRITEBYTECODE`.

Codex: please record this audit as a new receipt. There are no source changes. The only new file is my test log and README under `claude-harness-c189-c196-review-20260929/`.
