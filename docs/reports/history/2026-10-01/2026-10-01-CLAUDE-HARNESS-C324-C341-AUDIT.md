# Claude audit: harness C324–C341 (source UI journey)

2026-10-01. This is an independent audit of 18 receipts, 44 changed files and 53 change stages. The scope is `2026-10-01-HARNESS-C324-C341-CLAUDE-AUDIT-BRIEF.md`, the review index `artifacts/maintenance/harness-ui-journey-20261001/claude-review-index.json`, the results document and the ledger.

**Rules followed.**
- No build, install, download, model call, credential access, WSL, LM Studio or source-app start.
- No dated script was rerun, and Codex's ledger, manifests and evidence are unchanged.
- **No source changes.** The fixes below are proposed, not applied, because the brief requires separate authorization for fixes.
- **Evidence** is in `artifacts/maintenance/claude-harness-c324-c341-review-20261001/`, and its README lists the hashes.

## Verdict

The journey's reported outcomes are supported by the evidence, and the listed strengths hold up under the boundary and race checks I traced. There is **one real regression** (A1), plus one small evidence-semantics defect, one test gap and a few notes. **There is no blocker.**

| # | Kind | Receipt | Finding | Files |
|---|---|---|---|---|
| A1 | **Source defect, low–medium (reproduced)** | C335 | At discovery 49, an invalid generic `create`/`create_workflow` call no longer brings up the typed schema for the next attempt. The new generic tool version 1.5.0 is missing from the corrective-schema allowlist, so new runs on the current policy silently lose an earlier repair. | `corrective_tool_schema.py:10`, `mediated_application_services.py:1396`, `mediated_model_tools.py:735-739` |
| A2 | Source defect, low (semantics) | C340 | Output that reaches the 1 MiB cap is truncated by the kernel file-size limit, yet still gets a "complete raw output" `log_sha256`. The result is already `failed` with "sandbox log limit reached", so this can't produce a false pass. | `self_build_behavioral_qualification.py:396-401` with `:277` and `:164`; test `test_workspace_command_log_hash.py:107` |
| A3 | Test gap | C338 | No UI test exercises the new `app.js` "Continue approved request" branch; only the client logic is tested. Reading the code found no defect. | `ui/app.js:8842-8854, 9146-9183` |
| N1 | Note, low | C337 | Idle maintenance now always touches the page. If the page crashes right after a successful action, that action is reported as an error. | `browser_control.py:1049`, `:2124-2131` |
| N2 | Evidence hygiene | C339, C341 | 7 PowerShell-written evidence JSON files start with a UTF-8 BOM, which strict JSON readers reject (listed below). | evidence only |

## Verification performed

**Integrity.**
- All 44 changed files match the index and the final source-integrity record.
- All 18 receipts are contiguous in the ledger, and the index stages equal the ledger's `source_changes` exactly.
- All 53 stages chain with no breaks. Each file starts from one of three points:
  - 30 continue from earlier receipts;
  - 8 start from an untouched baseline;
  - 6 are newly created.
- All 66 evidence paths and the 32 focused paths exist. Every original and intermediate version was found.

**Line endings.** The only ending changes are in `app.js`: C329 changed 15 lines and C330 restored them. Comparing the version before C329 with the final file shows zero net change to any unchanged line, and all 37 added lines are CRLF like the rest of the file.

**Saved catalogs** (`catalog-compatibility.txt`):
- I rebuilt the pre-C324 tree and compared the mediated tool catalog for each discovery version 1–48. The comparison covered every one of the 65 real capabilities alone and together, in both coordination modes.
- Result: **6,336/6,336 identical**, and also identical to my C318 audit's final catalogs. So C319–C341 changed no older catalog.
- Discovery 49 builds without errors.

**Tests on final bytes.** I ran only the files needed to close gaps:
- **Python, 121 passed and 1 skipped (contained execution):**
  - C334's two test files, which C335's final run omitted;
  - the corrective-schema consumers and the Run-choice and approval-fallback tests;
  - the six caller files listed in C340's manifest.
- **UI, 98 passed:** the 7 UI files that load the final `app.js`.
- The 44 fingerprints were the same before and after, and no bytecode was written.
- These counts overlap Codex's receipt runs, so **don't add them** to Codex's totals.

**The calculator evidence chain** (read only; no model-generated code was executed):
- The frozen acceptance was written at 11:32 with 0 model calls before the freeze. The test file hash `b158b709…` is identical in the fixture, the final experiment copy and the freeze.
- Only `calculator.py` changed (`c9c8365e…` → `2cbbdf5d…`). The 553 + 973 bytes match the run's `source_bytes` 1526, and the implementation is correct by inspection.
- The accepted run's 540-byte log tail is the complete output: its SHA-256 is exactly `10472d5b…`. The stored `log_sha256` `f49c71…` is the outer native envelope, as the brief states.
- The grants are consistent:
  - **first task:** 2 writes and 1 run, of which 1 write and 1 run were used; the grant was then revoked;
  - **second task:** a new, explicit test-only grant (0 writes, 1 run), recorded against the recorded Grok review of the recorded Codex work.
- The automatic notice `workflow-completion-3cd62c5a…` (accepted, `reviews_accepted`) and its assistant reply are in the canonical transcript.
- **The success needed a second explicit grant,** which the frozen single-task limits didn't anticipate. The results document says this honestly.

**Was the screenshot's progress stale?** Canonical completion was written at 15:00:05.48. The DOM snapshot (15:00:09.87) and the screenshot (15:00:10.04) show 16 messages, "WORKING" and "Returning results", while the canonical transcript at 15:00:08.85 already had all 17 messages.

The 4.4-second gap is within the client's 5-second activity poll (`conversation-client.js:1213`), so this is **normal refresh timing, not a stuck indicator**. No extra polling is warranted.

**Cleanup.**
- The fresh-incarnation shutdown is `clean`, with 21 participants OK and no cgroup survivors.
- The launcher process (PID 12, recorded start ticks) is absent after the stop.
- All 5 recorded browser children are absent, with no kills.
- No historical blanket cleanup is claimed, correctly.

## Findings

### A1. The corrective schema is silently disabled at discovery 49 (C335, reproduced)

**Background:** when a model sends an invalid generic `application.orchestrators.manage` call with action `create` or `create_workflow`, AR adds the matching typed schema to the next request. A run gets this help only if its saved policy marker includes `corrective_tool_schema: 1`. That marker is written only when the catalog contains the generic tool at a version listed in `SOURCE_VERSIONS` (`mediated_model_tools.py:735-739`). C290 added `1.4.0` to that list for discovery 47.

**What C335 broke:** C335 gives discovery 49 version **1.5.0** (`mediated_application_services.py:1396`) but doesn't add it to `SOURCE_VERSIONS` (`corrective_tool_schema.py:10`). So new runs on the current default policy (2.67) lose the corrective schema, both the run marker and the per-call target. The C335 tests don't cover this, and the existing eligibility test is parameterized only for discovery 42 and 43.

**Reproduction** (`repro_corrective_schema_v49.py`, fixture service only):
- discovery 43 (1.3.0) and 48 (1.4.0) pass;
- discovery 49 (1.5.0) gives `corrective_tool_id(...) is None`, and the new-run marker is missing.

**Straightforward fix:**
- add `"1.5.0"` to `SOURCE_VERSIONS`;
- keep the `run_workflow` redirect limited to `1.4.0`, so the C335 loop fix stays intact;
- add `(49, "1.5.0")` to `test_creation_correction_remains_eligible_for_old_and_new_generic_tools`.

**Saved runs are unaffected:** each run's saved marker decides its behaviour (`mediated_model_tools.py:676-681`), so discovery-49 runs started before the fix keep their exact behaviour. **Cost:** one line plus one test case. **Benefit:** restores a qualified self-correction path on the current policy.

### A2. A digest of truncated output at the log cap (C340)

`qualify()` attaches the sandboxed command with `RLIMIT_FSIZE = MAX_LOG_BYTES` (`:277` via `attach()`, `:164`). The kernel therefore never lets the shared log grow past the cap: a larger output is cut to exactly 1 MiB.

The new digest condition at `:396` (`len(raw_output) == size`, process reaped, cleanup complete) is then true, so a hash of the truncated prefix is published as `log_sha256`.

**Why the tests miss it:** the test fixture writes 65 bytes past a 64-byte limit, which can't happen under the real limit. `test_exact_limit_fails_policy_but_retains_fully_captured_byte_digest` explicitly asserts a digest at the cap. This contradicts the results document's statement that "Truncated/unavailable full output has no invented full hash".

**Impact is low:** the outcome is `failed` with the reason "sandbox log limit reached", and the old record is correctly left as it was.

**Fix:** add `and size < MAX_LOG_BYTES` to the condition, and change the exact-limit test to expect `None`. Alternatively, keep the digest under a clearly named prefix field.

### A3. The app.js approval-continuation branch is untested (C338)

**Tested:** the client (`conversation-client.js`) checks are well covered and sound:
- a duplicate click is claimed before the first await;
- the epoch, phase, request and pause are rechecked after every await;
- an expired or changed approval stays refused;
- the original prompt is reused.

**Untested:** the `app.js` panel branch (`alreadyApproved` view, click routing to `resumeApproved`, reset on `conversation.approval_already_saved`) has no UI test.

**Reading it found no defect.** A stale review is cleared when the phase changes (`:9102-9104`), and the call's arguments are captured before the client publishes the phase change. One mounted-panel UI test would close the gap.

### N1. Idle-maintenance errors (C337)

`capture_maintenance()` now calls `page.wait_for_timeout(1)` on every tick.
- **Idle failures** close the session through the existing owner-worker path, which is designed and tested.
- **After a successful work item,** a maintenance failure (for example a renderer crash after a click) turns the item's response into an error (`:2124-2131`). Callers could see a completed effect as a failure.

This is rare and pre-existing for traced sessions. A small tune-up would return the item's result and report the maintenance failure separately.

### N2. Evidence files with a BOM

These 7 evidence JSON files start with a UTF-8 BOM:
- `acceptance/calculator-chat-final-ui-continuation/exact-recorded-child-cleanup.json`
- `acceptance/calculator-chat-fresh-authority-planning/exact-recorded-native-child-cleanup.json`
- `acceptance/calculator-chat-test-review-only-fresh-incarnation/exact-recorded-native-child-cleanup.json`
- `acceptance/calculator-exact-run-ui-retry-diagnostic/exact-recorded-child-cleanup.json`
- `acceptance/calculator-expired-turn-ui-stop-loaded/exact-recorded-child-cleanup.json`
- `acceptance/source-launcher-incarnation/current-source-process-after-stop.json`
- `acceptance/source-launcher-incarnation/current-source-process-before-stop.json`

Use `utf-8-sig` or write future PowerShell JSON without a BOM. Existing evidence should not be rewritten.

## Strengths verified, and the brief's questions

**1. Managed-local first primary.**
- Confirmed unimplemented.
- The external bridge (C331) is a generic endpoint transport:
  - `EndpointTransportOwner` owns only relay helpers and never takes a residency lease (`endpoint_model_pool.py:81-82`);
  - the logical loopback URL stays the saved and result identity;
  - the bridge address is used only for transport and is validated as private, literal and pathless.
- The gap and decision records match the code. No fake or nullable primary was added.

**2. Grounded self-awareness.** The primary role instructions (2.62 and later) already separate saved routes, installed engines, advertised models, loaded context and reservations, and say "Missing evidence is unknown". The unsupported installation claim was a model-compliance slip that was corrected in the same session. I don't recommend a source change; keep it as a qualification observation.

**3. Saved-approval continuation.** It is sound (see A3). Refusing an expired lease is correct and is not a permission bug.

**4. Context and model differences.**
- C326 lowers the automatic reply budget below 2048 only when 2048 would not fit the exact latest input. It keeps 2048 and 4096 whenever they fit, and the floor is 512. Explicit ceilings and saved ceilings are unchanged.
- C327's 32K (CLI) and 16K (API) are pre-filled form values and are labelled as such.
- C334's lookup index is capped at 4 KB, never displaces required schemas and is skipped if it doesn't fit. Saved CLI runs are validated against their own marker value (2), and unflagged and native-owner runs are unchanged.

**5. Run and catalog boundaries.**
- Older catalogs are identical (6,336/6,336).
- At discovery 49, typed Run stays preferred, and generic prior-task Run reaches the unchanged exact-approval external-effect path.
- Discovery 47 and 48 keep their typed-run guard.
- A1 is the one gap.

**6. Log evidence (C340).**
- New rows store the inner raw hash and the native envelope separately.
- Old rows aren't rewritten, as asserted by `test_legacy_ambiguous_hash_record_is_not_rewritten_or_rerun`.
- Readers don't depend on the old field.
- A2 is the cap edge case.

**7. UI settling.** The pending screenshot is explained by the 5-second poll (above).

**8. Evaluator.**
- The acceptance criteria were frozen before any model call and were not edited afterwards.
- The first workflow's consumed attempt stays consumed.
- The second task's grant was new and explicit, not a refund.
- Evaluator mistakes are retained as failures.
- C335's `tests-final.txt` contains the policy-metadata failure, honestly followed by a 1-case rerun in `tests-policy-metadata.txt`.

**9. Cleanup and portability.** Current cleanup is proved, and historical blanket cleanup isn't claimed. Native, installed, clean-machine and cross-OS qualification remain open.

**Other receipts read with no defect found:**
- C324: provider refusals and the HTTP-status hints.
- C325: DeepSeek preset.
- C328: independent Govern loading.
- C329: lookup disclosure.
- C332: Chat-publish grant label.
- C336: verified singleton rejection; archive records already allow a null `tool_id`.
- C337: callback progress.
- C331 permissions:
  - transport changes and bridge discovery require the local UI;
  - model tool calls run as an internal principal, so they can't pass `require_local_ui`;
  - lock ordering between transport and bridge is safe;
  - the owner is registered for shutdown.

**My C280–C318 findings are resolved** in the current source:
- **G1:** the SDK probe now checks `include_partial_messages`, `message_id` and `StreamEvent`.
- **G2:** a model-originated save that changes the Windows Python path is refused.
- **G3:** the Windows test is now guarded by `process_group_recovery_supported`.
- **G4:** there are no CRLF lines left in `endpoint_model_discovery.py`.

## Not verified

- Live UI or model behaviour, because no app, model or WSL was run. Native, installed or clean-machine behaviour.
- The real 1 MiB cap under bwrap: A2 is established from the code and the kernel's file-size semantics.
- DeepSeek or any credentialed provider.
- Older receipts' test logs were reused where they post-date the final bytes. I didn't re-run C331's endpoint suite, C326's budget tests, C336's tests or the conversation-client tests, because their final-byte logs exist.

## Changes

- No source, test, ledger, manifest or Codex evidence file was modified.
- **New files only:**
  - this report;
  - `artifacts/maintenance/claude-harness-c324-c341-review-20261001/`: the README, the hash snapshot, two test logs, the catalog comparison and the A1 reproduction and its output.

**For Codex:**
- Record this audit as a receipt.
- A1 is a one-line fix with a test case and should go in first.
- A2 is a one-condition fix plus one test expectation.
- A3 and N1 are optional tune-ups.

There is no blocker. The open qualification gaps are the managed-local first primary, clean-machine authentication, native/installed delivery and cross-OS.
