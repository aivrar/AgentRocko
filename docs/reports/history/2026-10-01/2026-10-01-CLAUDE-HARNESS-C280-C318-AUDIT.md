# Claude audit: harness C280–C318

2026-10-01. This is an independent audit of the accumulated C280–C318 changes: 39 receipts, 103 current files and 168 recorded change stages. The scope is `docs/reports/audits/2026-09-26-four-donor/HARNESS-C280-C318-REVIEW-PACKET.json`, the audit handoff, the roadmap, the ledger and the C280–C286 follow-up dispositions.

**Rules followed.**
- No build, installation, activation, credentials, model calls, WSL or LM Studio.
- No historical scripts were rerun, and the ledger and Codex's evidence are unchanged.
- **No source changes.** Every finding below is reported for Codex to decide.
- **What I ran:**
  - one combined Python test run and one UI test run on the final bytes, to close the chained-file coverage gap;
  - in-process contract regeneration;
  - a catalog comparison against a pre-C280 tree rebuilt in a scratch directory.
- **Evidence** is in `artifacts/maintenance/claude-harness-c280-c318-review-20261001/`, and its README lists the hashes.

## Verdict

This is a strong batch. All eight earlier findings (F1–F8) are correctly resolved. Saved-run compatibility holds across every older discovery version, contracts regenerate exactly, and the C318 MCP authority fix is sound. **I found no product regression.**

There are two low-severity product points, one pre-existing test-fixture mistake and one cosmetic slip:

| # | Severity | Receipt | Finding | Files |
|---|---|---|---|---|
| G1 | Low: update compatibility | C297, C298 (C282/C284 probe) | Claude calls now depend on three SDK features that the automatic SDK updater's compatibility probe does not check. A future SDK release missing one would be activated and then fail every Claude call. | `claude_sdk_upgrade_worker.py:210-212`, `claude_sdk_worker.py:34,49,116`, `claude_sdk_runtime.py:17` |
| G2 | Low–medium: permission hardening | C289 | The model can now propose saving harness settings (with approval). Those settings include the one executable path AR runs at the next restart, buried in a full settings JSON. | `mediated_application_services.py:1302-1323`, `harness_settings.py:128-136`, `endpoint_configuration_service.py:175-187`, `cli.py:2000-2008` |
| G3 | Test fixture (pre-existing) | Not in this batch | A test expects Linux-only activity binding but isn't skipped on Windows. It fails identically on the pre-C280 tree; C295 recorded it but didn't fix it. | `tests/foundation/test_resource_governed_execution.py:276-300` |
| G4 | Cosmetic | C289 | A new LF file has one CRLF line. | `endpoint_model_discovery.py:19` |

**Performance and research claims are appropriately bounded:**
- C316 keeps its negative saturation measurement.
- C317 declines an unrepresentative learning trial.
- C285 records that the token refresh was not observed.
- C305–C313 separate executable portability from credential provenance.

No receipt claims learned uplift, universal autonomy or cross-company independence.

## Verification performed

**Identity and chains.**
- All 103 `current_files` match their current hashes.
- All 39 `receipt_records` equal their ledger rows, and the receipt IDs are contiguous C280–C318 in the ledger.
- The packet stages equal the ledger stages.
- All 168 stages chain with no breaks. Each file starts from one of three points:
  - 53 continue from earlier receipts;
  - 17 start from an untouched baseline;
  - 33 are newly created.
- The prior `HARNESS-REVIEW-PACKET.json` is still frozen (sha256 `42fcb0e1…`).

**Evidence.**
- All 281 evidence references exist, and their union equals the receipts' evidence.
- Every original and intermediate version is present; 8 were found in receipt `originals/` folders outside the directly referenced directories.
- 64 evidence manifests (1,514 rows) re-hash, except 3 rows in `harness-natural-cli-journey-20260930/completion-manifest.json`. Those rows name living documents (scorecard, roadmap, ledger) that have legitimately changed since that checkpoint.

**Line endings.**
- No unchanged line changed ending, apart from the intended C286 repair of the 42 F7 lines.
- C286's 4 files are now uniform, and their normalized content is identical.
- C308's apparent 4-line ending change in `workflow-panel.test.mjs` is a diff-alignment artifact. The new 16-line LF test sits at the start of an existing LF region, and no existing line's ending changed.

**Saved tool catalogs** (`catalog-compatibility.txt`):
- I rebuilt the pre-C280 tree and compared the mediated tool catalog against it for each discovery version 1–45. The comparison covered every one of the 65 real product capabilities alone and all together, in both coordination modes.
- Result: **5,940/5,940 identical**. The C230–C279 baseline still matches 160/160.
- The frozen v43 action snapshot (C283) equals the live 32-action tuple, so the 1.3.0 tool hash is unchanged.
- Policy mappings 2.61→45, 2.62/2.63→46, 2.64/2.65→47 and 2.66→48 keep the reverted trial versions (2.63, 2.64) resolvable.

**Contracts.** The 4 request schemas and the OpenAPI document and manifest regenerate byte-identically, and `api-examples-v1.json` validates.

**Tests on the final bytes.**
- **Python:** the 45 changed Python test files gave 772 passed and 12 skipped (Linux-only locks and process groups). The 1 failure is G3.
- **UI:** 11 UI files covering every changed UI module gave 241 passed.
- No source changed, and no `.pyc` or cache was written.
- **Why these runs were needed:** 29 changed source files were edited by 2–6 receipts each. Examples are `mediated_model_tools.py` (six receipts), `orchestrator_fabric.py` and `native_cli_provider.py`. Only `native_cli_upgrade_worker.py` (a C286 ending-only change) had no later log.

## Earlier findings F1–F8

| # | Receipt | Verified |
|---|---|---|
| F1 | C281 | `lmstudio` routes without a model key are treated like any other provider. Only AR-managed instance names (`ar-lms-` plus 32 hex characters, matching `lm_studio_lifecycle.py:249`) still require their stable key. A managed load and a generic route to the same endpoint and model are still detected as the same model. |
| F2 | C281 | Preview reports `review_independence`. Creation rejects known self-review and unavailable identities before queuing anything, using routes resolved once by the fingerprint pass. Reused campaign outputs keep their reviewed identity, and the dispatch-time actual-author check remains. |
| F3 | C282 | Install and probes run under the update lock only. Only the final commit takes the execution writer lock, and does so non-blocking: a busy commit defers. Unpublished candidates are removed, and durable references are re-read before any cleanup. |
| F4 | C284 | Each attempt resolves a dry-run plan of `pythonhosted.org` wheels with SHA-256 hashes. It then installs with `--require-hashes --no-index` and checks the install report against the plan. The hashes are trust-on-first-use per attempt (registry trust remains external), and the receipt says so. |
| F5 | C285 | Qualified by evidence only. The receipt keeps the "refresh not observed" limit. |
| F6 | C283 | Fixed by the literal snapshot, and hashes are unchanged (see above). |
| F7 | C286 | 42 lines repaired, and the content is identical. |
| F8 | C286 | Supplement recorded. The residue directory is empty. |

## Findings

### G1. The SDK updater probe does not check what C297/C298 now rely on (low)

C297 and C298 made each Claude call depend on three SDK features:
- `AssistantMessage.message_id`, read at `claude_sdk_worker.py:116`;
- `ClaudeAgentOptions(include_partial_messages=True)`, at `:49`;
- `claude_agent_sdk.types.StreamEvent`, at `:34`.

The startup updater installs the **latest** PyPI release automatically, then activates it once the compatibility probe passes. That probe (`claude_sdk_upgrade_worker.py:210-212`) checks only the older option fields and the bundled CLI.

**Failure scenario:** a future release renames or drops one of these features. The probe still passes and the release is activated. Every Claude call then fails, either as `provider_failed` or as invalid response identity, until someone intervenes. The previous release is kept as `previous`, but nothing rolls back automatically.

The live evidence covers SDK 0.2.162, but `MINIMUM_VERSION` is 0.2.160 (`claude_sdk_runtime.py:17`). Whether 0.2.160 or 0.2.161 has these features isn't recorded.

**Straightforward fix:**
- add `include_partial_messages` to the probe's `required` set;
- assert that `message_id` is a field of `AssistantMessage`;
- import `StreamEvent` in the probe;
- optionally, raise the minimum to a verified version.

I did not apply it, because it can only be qualified on the Linux runtime.

### G2. A model-proposed settings save can change an executed path (low–medium, hardening)

From discovery 46, `models.fleet` offers `endpoints.harness_save` to models as an external effect, so each call needs approval (`mediated_tool_contracts.py:528` enforces this).

The settings include `lm_studio.windows_python`. AR resolves and runs that path through WSL interop at the next startup (`cli.py:2000-2008`, `lm_studio_transport.py:47`). Validation only requires an absolute path ending in `.exe` (`harness_settings.py:128-136`).

The model's guidance says to resubmit the **entire** saved settings object (`mediated_application_services.py:1316-1320`). So every approval shows this field, and a changed path is easy to miss.

**This is not a bypass:** the user approves the exact request. But it is now the only executable path that model proposals can set.

**Options:**
- reject a model-originated save (`context.mediated_workload_id` set) that changes `windows_python` from the saved value, keeping path changes in the local Connect screen as is already done for keys and CLI sign-in;
- or highlight changed fields in the approval prompt.

### G3. A Windows test failure that predates this batch (test fixture)

`test_native_model_executor_fences_exact_child_before_resource_release` expects `activity_bound`/`activity_stopped` broker events. Those are produced only when `process_group_recovery_supported` is true, which means Linux (`resource_governed_execution.py:653`).

On Windows the test fails, and it fails identically on the rebuilt pre-C280 tree. C295's verification records "one platform-specific expectation failure", but the test is still unguarded.

**Fix:** add a Linux `skipif`, or derive the expected event list from `process_group_recovery_supported`. This is not a product defect.

### G4. One CRLF line in a new LF file (cosmetic)

`src/agent_rocko/endpoint_model_discovery.py:19` (a comment, added in C289). The other 163 lines are LF. Fix it at the file's next edit.

## Priority areas reviewed (no further defects)

**Permissions.**
- CLI sign-in actions require the local UI and a non-mediated caller (`native_cli_auth_service.py`). Models see only redacted status.
- Device codes and links are validated against fixed official hosts and paths, kept in a private mailbox, and cleared when the attempt ends.
- Endpoint model discovery sends a saved key only to its saved provider and HTTPS base URL (`get_for_endpoint`). It is loopback-only for `local_only`, follows no redirects, and rejects model IDs that echo the key.
- C290's typed `run_workflow` redirect is rejected before approval and execution, and only when the typed tool is equally authorized and registered.

**Optional fixed reviewer (C287).**
- With no reviewer configured, chat works. Reviewed operations, recursive review and workflow dispatch fail with `reviewer_unavailable` before any work, while completed operations still replay.
- A partial `AR_HARNESS_REVIEWER_*` configuration is an explicit error.
- Setting a primary endpoint uses the pool executor, which shares its capacity and timeout ceiling.
- A key or route still used by the primary can't be removed.
- Endpoint mutations are serialized, but discovery and status are not.

**Model identity (C309).** Recorded worker and reviewer identities come only from verified saved records. Missing old proof is reported as `unavailable`, never inferred from today's route.

**Saved-run compatibility.**
- C292's context 15, C299's feedback version 3 and C304's saved reply ceiling are all version-gated or read from saved receipts. Old versions keep their exact behaviour.
- C315 tries each historical notification-context hash before using new text.
- C302's new projection field is always present, because `max_output_tokens` is a required workload field.

**Constrained context (C304).** C304 chooses 4096 reply tokens only when the route's projector accepts that reservation with room for the exact latest input. Otherwise it uses 2048, and an explicit ceiling always wins. On small local contexts this trades history room for reply room; that is a design choice, not a defect.

**Recovery and cleanup (C295, C296).**
- A partial native registration is retired only after termination, pipe drain and reap, and only for the exact recorded PID and start token.
- Failed workloads that still hold lease records join resource-only recovery. Broker rows are retained, and released leases are a no-op.

**Claude SDK (C294, C297, C298).**
- Responses are counted by distinct response ID. Typed `max_tokens` stops become `output_budget_exhausted` and are never accepted as partial work.
- Diagnostics are allowlisted, and tool names appear only as fingerprints.
- G1 is the only gap.

**MCP authority (C318).**
- Each request first passes the static method ceiling, then resolves current authority once and dispatches with that request-local object. Nothing shared is mutated.
- Discovery uses the intersection of static and current methods.
- A resolver exception returns an error and never falls back to the startup grants. One nuance: a resolver `KeyError` would be labelled `not_found` rather than an authority error. It fails closed, but the wording is imprecise.
- Callers without a resolver behave exactly as before.

**Portable CLI isolation.** The sign-in helper uses the same portable `HOME`, `CODEX_HOME`, `GROK_HOME` and shared `CLAUDE_CONFIG_DIR` as execution. It disables auto-updaters and the browser, refuses custom executable or account overrides, and never retains raw provider output.

**Truthful UI feedback (C308).** Provider timeouts are now distinguished from workflow deadlines. The failed-reply text accurately says saved results remain available and the failed reply can't be replayed.

## Changes

- No source, test, ledger, packet or Codex evidence file was modified.
- Every packet file's hash is the same before and after my runs (`final-bytes-identities-before-run.json`).
- **New files only:**
  - this report;
  - `artifacts/maintenance/claude-harness-c280-c318-review-20261001/`: the README, two test logs, the catalog script and result, the contract regeneration and the hash snapshot.
- The scratch reconstruction stayed in my session scratch directory.

Codex: please record this audit as a new receipt. It contains new final-byte test evidence (772 Python passes and 241 UI passes) and the full catalog comparison. G1 and G2 are short, contained fixes for Codex to schedule. G3 is a one-line test guard.
