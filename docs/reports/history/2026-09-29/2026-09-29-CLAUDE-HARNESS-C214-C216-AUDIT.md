# Claude audit: harness C214–C216

2026-09-29. This audits `2026-09-29-HARNESS-C214-C216-CLAUDE-HANDOFF.md`, covering:
- C215: the saved model-call timeout reaching managed LM Studio, plus the UI and validation wording;
- C216: the live local run.

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. None were needed: every test log postdates the final bytes it covers (below).
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, a line-ending comparison, reading the diff and the startup, resolver and pool paths, and reading the saved live exports.

## Verdict

- **No defects found; no changes made.** There is one compatibility note for existing saved settings (below).
- **Identity.**
  - All 5 files match `source-identities.json` and their C215 ledger rows. The 4 originals match their before-hashes.
  - Chains:
    - `lm_studio_lifecycle.py`: C208 → C215;
    - `cli.py`: C156 → C215;
    - `harness_settings.py` and `ui/endpoint-settings.js`: C065 → C215;
    - `test_lm_studio_call_timeout.py` is new.
  - The other seven C205–C213 files are still at their C212 final hashes.
  - `pyproject.toml` is unchanged. C214 cites my C205–C213 report at its exact hash (`a4918f65…`).
- **Line endings.** Zero unchanged lines changed their ending. Added lines follow each file's convention:
  - CRLF in the lifecycle (17 lines) and in `cli.py` (3 lines), whose existing mix of 2,534 CRLF and 23 LF lines is retained;
  - LF in `harness_settings.py`, the JS file and the new test.
- **Evidence manifest:** 40/40 re-hash. Lint is clean.
- **No other files changed.** No API, catalog, contract, dependency or settings-format file changed.

**Tested bytes.**
- The four production files were saved at 19:41:44 and the test file at 19:43:00.
- The 110-case run ended at 19:43:15 after 14.21 s, so it started after the test file's last save.
- The 50 UI cases (19:44:14) followed the JS save.
- C216 ran after all of this.

## Code review

**Startup parsing (`LMStudioLifecycle.from_environment`).**
- It reads the same `AR_HARNESS_MODEL_TIMEOUT_SECONDS` as the fixed routes (`harness_bootstrap.py:545-549`), with the same default of `"120"` and the same "must be numeric" error.
- `__init__` enforces a finite value of 0.1–3600 and rejects `bool`. These are the adapter's own bounds (`model_provider.py:748-753`).
- Validation runs before any state is touched. The tests confirm that invalid values leave no `lm-studio` directory and trigger no SDK load.
- The new argument is keyword-only with a default of 120, so existing direct constructions behave as before.

**Use.**
- The value is snapshotted once per owner.
- `executor()` applies it with `setdefault`, so an explicit per-executor `timeout_seconds` still wins.
- The production resolver (`model_route_execution.py:257`) passes none, so it gets the owner's value.
- This is the lifecycle's only adapter construction. Prompt counting keeps its own 5 s bound.

**Precedence.**
- The launcher (`packaging/linux/read_harness_settings.py` → `startup_environment`) exports the saved value only when the launch environment doesn't already set it. So the order is launch value, then saved value, then 120.
- The new test covers all three cases through the real settings store, resolver and HTTP control. It also shows that editing the environment after composition doesn't change the executor.

**App composition (`cli.py`).**
- This is the only production construction.
- A failure still leaves the rest of the app running, now with a hint that mentions the timeout.

**Wording.** The new UI text is accurate:
- API pool routes use their own per-route `timeout_seconds` (`endpoint_model_pool.py:37`, default 120).
- CLI roles can still take a lower per-role limit (`harness_bootstrap.py:344-349`).
- The field, bounds and storage are unchanged.

**Cancellation.**
- `HTTPExecutionControl` still honours task and workflow deadlines and user cancellation.
- Four blocked-I/O cases through the full managed route confirm the correct code for each, a stop in under 2 s, disconnection, and release of both the slot and the broker lease.

**Compatibility note (stored data; no change needed).** The settings format is unchanged, but what an **existing saved** `model_timeout_seconds` controls has widened:
- After the next normal restart, it also governs managed LM Studio calls. Before, it covered only the coding and review defaults.
- An installation with a saved value will therefore run local calls at that value instead of 120 s. The history records a saved 300 s in H06; I did not read installed state.
- This is the intended effect, but a short value chosen for remote routes would now also shorten local calls. The per-role CLI limit remains the way to shorten only CLI calls.

## C216 live run (verified from saved exports)

**Setup.**
- The driver saved 240 s in the isolated state root, built the owner through `from_environment` using that saved setting, and asserted 240 (`live216.py:112-119`).
- The workflow was submitted through `BoundedWorkflowRuntime.submit`, producing the durable `workflow.run_requested` event `measured-evidence216-operator`.

**Integrity.** All 1,115 exported events re-hash (payload SHA-256), and the worker stream's 18-event hash chain is intact.

**Worker stream.**
- **Policy.** The marker carries both reply-budget flags. `budget_started` records a 300 s task deadline, and the parent deadline is 600 s after workflow creation.
- **Turn 1.** 3,674 prompt + 528 completion tokens, taking 11.69 s. It made two complete reads with the stated hashes.
- **Measurement.** `prompt_budget_measured` (sequence 13) precedes `model_prepared` (14). It recorded 7,196 prompt tokens and an allowance of 8,192, which equals min(8,192, 16,384 − 7,196 − 512 = 8,676).
- **Turn 2.** A non-streamed call of **132.09 s**, reporting 7,193 prompt + 8,192 completion tokens, `finish_reason: length`, empty content and no tool calls.
  - In C213 the old default cut the same kind of call at 120.36 s, so this completion shows the configured limit took effect.
  - The result artifact is `e15a4d7c…`, matching `qualification.json`.
- **Outcome.** The workload failed with `executor_error:output_budget_exhausted`, the review dependency failed, and the workflow is blocked. No review ran, and no worker output is claimed.

**Cleanup.** It is consistent: zero resources and activities, no credentials remaining, and no loaded models. The 3090 is at 6 MiB. Omni is the only running WSL distro and the 3060 is untouched.

## Observations for the next slice (no change)

1. **Count agreement is now direct.** For the same stream and turn, the SDK counted 7,196 and the server reported 7,193.
   - This replaces my earlier cross-run comparison and confirms a slight over-count, which is the safe direction.
   - It still covers only one model and chat template, as the handoff says.
2. **The 8,192 tokens almost certainly went to reasoning, not an unfinished answer.**
   - Turn 2's response was 35,077 bytes with empty content and no tool calls, so the text sat in a field AR doesn't keep, most likely Qwen's reasoning output. AR's own guidance already says "an output allowance includes reasoning".
   - Turn 1 shows the same pattern: 3,585 bytes for 528 tokens, with only about 400 bytes of tool arguments.
   - So the saved evidence can't show whether Qwen was progressing or looping. That supports Codex's next step, a smaller concrete assignment, over any further limit increase.
   - If diagnosis is ever wanted, the cheapest signal is the size of the non-answer output, recorded without its text.
3. **The task budget fits about two full-length local replies at most.** A full 8,192-token reply took about 132 s here (~62 tokens/s), and earlier runs were as slow as 54 tokens/s (about 152 s). So the 300 s task budget holds roughly two such turns plus short tool turns. That is ample for a smaller assignment, but worth checking when sizing it.
4. **Cosmetic formatting in Codex's text.** The C214–C216 ledger summaries and `audit-acceptance.json` lose the space before numbers ("the120-second", "and104 evidence"). It affects readability only.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence.
