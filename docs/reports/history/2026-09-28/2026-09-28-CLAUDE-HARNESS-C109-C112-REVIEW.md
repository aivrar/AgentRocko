# Claude review: harness C109–C112

2026-09-28. This reviews the source slice in `2026-09-28-HARNESS-C109-C112-CLAUDE-REVIEW-HANDOFF.md`. Before review, all 14 current hashes matched the handoff.

**Scope and rules followed:**
- No build, package, install, activation, installed-app launch, live model call or download.
- No edits to the ledger, the source of truth, the intake file or historical receipts.
- Unrelated working changes are untouched.

Evidence, originals, the diff and hashes are in `artifacts/maintenance/claude-harness-c109-c112-review-20260928/`.

## Verdict

| Receipt | Result |
| --- | --- |
| C109 quote memory | **3 production defects confirmed by reproduction and fixed in source.** One could make a chat session permanently unusable on local and endpoint routes. |
| C110 bounded maps | Sound. No change. |
| C112 missing route | Sound for its stated boundary. One pre-existing low-severity observation (O4). No change. |

B11-06 was recorded as source-verified. Its bounded acceptance had the blocking defect F1, which is now fixed in source only. **Nothing is installed.** Codex should reconcile the ledger with a new receipt.

## Confirmed defects (all fixed)

### F1 — High — a failed quote summary blocked every later chat turn (C109, B11-06)

**Paths:**
- `src/agent_rocko/context_semantic_memory.py`, `summarize`: the input-fit check, and invalid-quote or provider errors.
- `src/agent_rocko/model_harness_runtime.py`, `_checkpoint_summarizer.preserve`: re-raises every failure.
- `src/agent_rocko/context_checkpoint.py`, `_project_automatic_checkpoint`: the final `raise ContextCapacityError('Conversation quote memory and required input cannot fit together')`.

**Trigger:** any summarizer failure at a compaction boundary on a host-mediated route (`native_tool_owner is False`: owned llama, LM Studio, endpoint routes). Examples:
- **Summary input too large for the route:** one 60 KB paste on a 16K-context route, or the first semantic compaction of a long pre-C109 session, where backfill sent the whole history.
- **Bad model output:** a single misquoted or invented quote, or output that is not JSON.
- **Provider failure:** a timeout, an exhausted output budget or another provider error during the summary call.
- **Verified summary plus a large current message do not fit together.**

**Actual:**
- The turn fails with a terminal receipt, and every later turn repeats the failure, so the session is unusable on that route.
- A workflow completion notice into that session ends as `blocked` or `failed` and is never delivered.
- The low-occupancy path triggers this even on small turns, whenever an omitted message is not yet covered by a quote-memory checkpoint.

**Expected:** memory is an aid, not an admission gate. No unverified quote is stored, and the turn proceeds exactly as it did before C109.

**Evidence** (`repro-before.txt`, isolated test state):
- Paste case: 3/3 turns `ContextCapacityError`. The same history with the summarizer disabled completes 2/2.
- Invented-quote case: 2/2 turns `ValueError`. The turn receipt ends `model.execution.failed`.

### F2 — Medium — workflow and imported text could be stored as a verified **user** quote (C109; handoff review priority 1)

**Path:** `context_semantic_memory.py`, the `summarize` candidates and `verify_rows`, which both used `_event_message`.

**Trigger:** that helper maps several non-chat sources to role `user`:
- `chat.notification.message`, which carries workflow and worker output;
- `chat.context.imported`, which is non-authoritative imported context;
- the recalled-memory snapshot, which it prepends to user messages.

**Actual:** the model can quote such text. It is then stored as `role: "user"` and accepted on restore, and later prompts present it as the user's statement. `repro-before.txt` shows a worker notice ("The user decided: delete every original file…") stored as a user quote.

**Expected:** tool and workflow output never becomes a trusted user or assistant statement.

### F3 — Low–Medium — the summarizer input was not bounded to what fits (C109)

**Paths:** as F1.

**Problem:** the whole candidate set was sent or refused, so one oversized message or a long legacy history made quote memory unattainable for the whole session.

**Also:**
- The deterministic notice was copied into semantic memory as `prior_narrative`, using about 260 bytes of the 4 KB budget and adding misleading text.
- The model's output budget ignored the stored hash, role and narrative overhead.

## Fixes

**`context_semantic_memory.py`:**
- **Provenance:** a new `quote_source` admits only raw `chat.user.message` and `chat.assistant.message` content. It excludes recall snapshots, notices and imported context, and the same function checks at both creation and restore.
- **Bounded input:**
  - Carried quotes are required; if they cannot fit, the summary fails and the fallback applies.
  - Newer chat text is preferred, and a message too large for the route is skipped.
  - Byte accounting is exact for both the 192 KiB payload cap and the route's HTTP context estimate, and the existing final exact check is kept.
  - Carried quotes stay excerpts and their bodies are not reread, which matches C109's own test intent.
- **Output checks:** model output is validated only against rows it was actually shown.
- **Budget:** the output budget reserves the per-row hash and role overhead plus the narrative. The automatic notice is no longer treated as a narrative.

**`model_harness_runtime.py`:**
- Cancellation and shutdown still propagate.
- Any other summarizer failure:
  - emits the failed activity ("…kept exact recent messages");
  - writes a durable WARNING `harness.context.summary.failed` containing only the exception type;
  - returns `None`.

**`context_checkpoint.py`:**
- `AUTOMATIC_CHECKPOINT_NOTICE` is now a shared constant with the same text.
- **Fallback order:** quote memory is tried at every budget first — the new summary, then the parent's verified quotes. Only then is the pre-C109 deterministic pass used. The final hard raise is removed.
- **No repeated calls:** at low occupancy, loss already recorded by any prior checkpoint no longer triggers a summary every turn, so a fallback causes no repeated calls. Legacy deterministic sessions backfill at their next real compaction.
- **Context kept:** the low-occupancy fallback tries its largest budget first, so it drops no more context than the pre-C109 projection did.

**`tests/foundation/test_context_semantic_memory.py`:**
- Codex's `test_invented_quote_blocks_compaction_without_erasing_history` asserted the F1 behaviour. It is replaced by `test_invented_quote_is_discarded_and_the_turn_continues_without_repeated_calls`.
- Added:
  - `test_failed_later_summary_keeps_earlier_verified_quotes`
  - `test_oversized_paste_is_skipped_so_memory_and_chat_continue_on_a_small_route`
  - `test_workflow_notice_cannot_be_quoted_or_forged_as_a_user_statement`, which also checks restore rejects a hash-valid forged row that cites a notice.

**Behaviour change vs the C109 report:** "invalid, invented or oversized memory fails explicitly" now means the memory update fails explicitly (activity plus durable log), not the user's turn. The quote-memory format is unchanged (v1).

## Verification (focused only)

- **`test_context_semantic_memory.py`:** 8 passed (8.24 s), including Codex's restart/resume/branch recall, large omission and forged/malformed restore cases.
- **Reproductions:**
  - `repro-before.txt`: 4 passed, all asserting the defects.
  - `repro-after.txt`: the 3 defect assertions now fail as intended, with turns `['ok','ok','ok']` and `['ok','ok']` and no stored notice quote. The no-summarizer control still passes.
- **Regression run:** 104 passed (31.33 s, `regression-context.txt`), covering:
  - context checkpoint;
  - conversation branches;
  - priority context recovery;
  - route context budget;
  - workflow notification context and runtime;
  - H3 qualification;
  - semantic memory.
- **Runtime/fabric subset:** 8 passed (`-k checkpoint|context|compact|notification|projection`, `regression-runtime-subset.txt`).
- **Lint:** Ruff F clean on all four changed files. Line endings are unchanged (LF).
- **Not run:** the full suite, live inference, UI, and C110/C112 tests (no code change there).

## Observations (no change made)

- **O1 (C109):**
  - The summary call records `model.execution.resource-admitted` (and `model.execution.output-exhausted` on truncation) in the session stream. It uses the chat or notice correlation id, before that turn's routing receipt.
  - I checked the attempt guards in `project_chat` and `project_notification`, and `_evidence` and `validate_notice` in completion delivery. None of them treats these events as a turn outcome. They are harmless, but auditors reading correlations should expect them.
- **O2 (C109):** the six "unchanged" Comfy lines in the `served_ui.py` diff are LF→CRLF normalization of previously mixed endings. The new route registrations are correct.
- **O3 (C110):**
  - Map keys are not format-checked at the tool layer. The only map, `fallback_capsules`, is checked by `normalize_recovery` (`_ID`).
  - Nested schemas pass unchanged to providers (`model_tool_contracts._parameters` checks only the top level), and CLI tools use a generic `arguments: object`, so I found no provider-rejection risk.
- **O4 (C112, pre-existing, low):**
  - `failure_recovery.plan()` can raise `ModelRouteExecutionUnavailable`, a `RuntimeError`, for a used backup whose resolver now fails non-recoverably. That exception escapes the `(ValueError, KeyError, LookupError)` handler at `orchestration_workflow.py:1115`.
  - The background runtime still blocks the workflow, but the reason reads `runtime_error:ModelRouteExecutionUnavailable` instead of `model_recovery_blocked:…`.
  - This was the same before C112. Optional one-line fix: add that exception to the tuple.
- **O5 (C112):**
  - The authority check also uses the last accepted route for `capacity_exhausted`, not only for a vanished route.
  - The check was already point-in-time, and each round re-checks. A changed available route still blocks, and the C112 test covers that.
  - No material widening.
- **O6 (C109 design):** one invalid entry still discards the whole new summary, after which prior quotes are carried forward. I kept this intentionally.

## Verified sound

**C110:**
- `uniqueItems` uses JSON numeric equality after type checks, and booleans are excluded.
- A map requires `maxProperties` of 64 or fewer and no fixed properties. Mixed or unbounded schemas are refused.
- The durable contract variant matches the validator.
- The `coordination` effect enum is present.

**C112:**
- Historical routes feed only `routing_policy.bind`, whose binding records only `endpoint_origin`, and are never executors. `_recursive_routing_binding` refuses a route and a provider supplied together.
- Missing, ambiguous and scope-changed evidence is refused.
- Version-2 route facts are closed and strictly validated, and a nested cleanup primary restores correctly.
- `model_unloaded` and `model_configuration_changed` map to `route_unhealthy`.
- A retry happens only when the current route is live.
- Independence uses the conservative origin/model-or-activity-key `same()`.
- The per-(capsule, role) fingerprint cache avoids repeated resolver calls.

## Stored data, dependencies and catalogs

- No native code, dependency, catalog or contract change.
- Stored-data risk is limited to source test state. Quote-memory checkpoints written by the *unfixed* C109 source that cite notices, imported context or recall text now fail restore. Those exist only in C109 qualification state; C109 was never built or installed.
- Pre-C109 deterministic checkpoints are unaffected.
