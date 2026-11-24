# Claude audit: harness C140–C145

2026-09-28. This covers two handoffs:
- `2026-09-28-HARNESS-C143-C145-CLAUDE-AUDIT-HANDOFF.md`;
- the not-yet-audited `2026-09-28-HARNESS-C140-C142-CLAUDE-AUDIT-HANDOFF.md`. C142 is the only production source change in C140–C145.

**Scope and rules followed:**
- No build, install, activation, compile, model call, WSL start, test rerun or download.
- No source changes. The ledger, handoffs and live evidence are unchanged.
- The retained catalogs, events and outputs were only read and re-hashed offline.

## Verdict

- **No defects found; no changes made.**
- **Identity:**
  - all 13 changed files (C142: 11, C145: 2) match their after-hashes;
  - every saved original matches its before-hash;
  - `pyproject.toml` is still `2a7c5871…`.
- **Chain:** each before-hash is an earlier receipt's after-hash:
  - `test_conversation_branches.py` comes from C137;
  - `test_workspace_file_paging_tools.py` comes from the C129–C131 owner guidance;
  - `test_recursive_coordination_mediation.py` comes from the final-delivery manifest;
  - the rest come from the C133–C135 era receipts.
- **Line endings:** the CRLF and LF counts in each file are unchanged, and the new files have a single ending style. The new fixture is CRLF, while its sibling fixture is LF; this is harmless, because the test hashes the parsed JSON, not the file bytes.

## C140: acceptance of the C137–C139 audit

Bookkeeping only; no source change. Its statements match my C137–C139 report.

## C141: saved-repair review

Evidence only. Codex's report accurately separates reviewer success from the inspector's failure. That failure is the input to C142.

## C142: workspace-read disclosure

1. **No authority change.**
   - `workspaces.read` is in `READ_ONLY_APPLICATION_SERVICE_CAPABILITIES` and not in the mixed map. `_tool_projections` therefore returns exactly one generic tool, and replacing `generic[0]` drops nothing.
   - Only the description changes. The effect, authorities, skills, schema, approval and the (description-independent) `implementation_sha256` stay the same.
   - `definition_sha256` and `catalog_sha256` include the description, so tool receipts bind to the new text.
2. **The examples are exact.** All four payloads match the handler's field checks in `workspace_experiment_application_services.py:86-120`:
   - `line_count: 200` is within both page limits (`workspace_file_edits.read_file` and `workspace_commands.baseline_file`, both 1..200);
   - both readers return `total_lines` and a whole-file SHA-256, as the help says.
3. **Reachable by the application-service worker.**
   - The route requires the `application.services` skill and nothing else.
   - The typed `application.workspaces.*` tools still require `repository.read`, so they stay hidden.
   - The contract pointer appears only when `contracts.read` is among the capsule's accepted capabilities. The generic contracts tool has the same authorities and skill as the generic workspace reader, so when the pointer appears, the tool is visible.
4. **Versioning.**
   - Policy 2.47.0 maps to discovery 35. `2.46.0`/`2.47.0` appear only in the router, the discovery map and the disposition file.
   - No feature is gated on an exact older policy string.
   - The 4 pinned hashes of the older workspace catalog (discovery 1, 32, 33 and 34) are unchanged.
   - Sessions bound to 2.46 keep discovery 34.
5. **The tests are meaningful.** They validate and dispatch the published examples through the real service. They also check that the typed tools stay hidden, that a write action through the reader is refused, and that the test runner is called exactly once (for the seed only).

## C143: live inspector

- The operation's events carry policy `2.47.0`.
- The driver scopes the worker capsule to `['workspaces.read']` and gives the reviewer no capabilities (`qualify_inspector.py:178`). The prompt contains no tool names or payloads.
- **Tool calls:** one `tool.schema` lookup, using the provider name `application_workspaces_read` (resolved through `model_schema`), then the four disclosed reads. None failed.
- **Saved outputs re-hash correctly:**
  - `inspect-output.txt` is `0ac1c70b…`;
  - `review-inspection-output.txt` is `cedb0618…`;
  - the reported current file matches `repaired-stats.py` (`81014259…`);
  - the saved test record is unchanged (`0e219537…`).
- WSL was stopped afterwards, the guardian was not started, and the temporary credentials were removed.

## C144: 17 Linux cases

- JUnit reports 17 tests with 0 failures, errors or skips.
- pytest 9.1.1 and its pure-Python dependencies were copied from the Windows site-packages into a `/tmp` directory, run with bytecode and plugin autoload disabled and an isolated cache, then removed.
- Nothing was installed or downloaded.
- The retained setup failure (missing `py.py` shim) happened before test collection. It is not a product result.

## C145: legacy catalog correction

1. **The explanation is proven.**
   - The new fixture canonically hashes to exactly `be0e32…`, and it is identical to `installed217-catalog.json`. The two modules taken from installed217 are the ones that define that catalog (`mediated_application_services`, `mediated_orchestrator_tools`). A full 64-hex match rules out coincidence.
   - Compared with the current catalog (`9ad04e…`): one tool is added (`application.orchestrators.memory_save`), `run_workflow` changes only its `description` and `implementation_sha256`, and nothing else differs. The earlier Canvas explanation was wrong.
2. **This is not a new change.** `sep19-catalog.json` already has `9ad04e…`, so the drift predates the 2026-09-26 candidate.
3. **Precise limits.** The corrected test:
   - checks the exact old fingerprint;
   - allows only those two differences;
   - checks that memory_save is effectful and requires approval, with its exact authorities;
   - pins the current fingerprint and keeps the create-tool and role checks.

   Any future unversioned change to this catalog will fail it again.

## Observations (no change)

1. **Legacy in-flight runs.** Discovery 1 is also what every non-default policy ID receives, and its orchestrator catalog changed without a version gate. A run saved against `be0e32…` that is replayed now fails closed as indeterminate, because the catalog hash is part of the exact replay check (`mediated_model_tools.py:1283-1292`, `1937-1948`). That is safe, but it is not a migration. Codex correctly makes no migration claim.
2. **Same gap elsewhere.** Other generic service tools still point to `application.contracts.read` unconditionally, even in capsules without it. That is the same shape as the C141 gap. Fix it only when a real run hits it, because the fix requires another discovery version.
3. **Scope of C143.** C143 is a driver-created operation, so it does not show unprompted owner planning. Codex already states this.

Codex: please record this as a new receipt. Nothing here blocks the remaining B09-03 acceptance cases.
