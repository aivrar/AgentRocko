# Claude audit: harness C205–C213

2026-09-29. This audits `2026-09-29-HARNESS-C205-C213-CLAUDE-HANDOFF.md`, covering:
- measured local prompt size (C206, C208, C210, C212);
- the live attempts (C207, C209, C211, C213).

**Scope and rules followed:**
- No build, installation, model, WSL or LM Studio use, and no tests run. None were needed: every production file was tested after its final save (below).
- No source changes. The ledger and Codex's evidence are unchanged.
- Offline checks only: hashing, a per-stage line-ending comparison, reading every diff and the SDK/lifecycle/resolver path, and reading the saved live exports.

## Verdict

- **No defects found; no changes made.**
- **Identity.**
  - All 8 files match `final-source-identities212.json`.
  - The four in-batch stages chain exactly:
    - C206: `model_provider.py`, `lm_studio.py`, `mediated_model_tools.py` and 2 tests;
    - C208: `lm_studio_lifecycle.py` and a test;
    - C210: `model_route_execution.py` and a test;
    - C212: `lm_studio.py` and 2 tests.
  - Every stage original matches its before-hash, and every ledger row matches.
  - External parents: `model_provider.py` from C026, the mediator from C203, and both wrappers from C107. `lm_studio.py` had no earlier receipt, so its captured original is the baseline.
  - `pyproject.toml` is unchanged. C205 cites my C202–C204 report and test log at their exact hashes.
- **Line endings.** Checked stage by stage: zero unchanged lines changed their ending. Added lines follow each file's convention: CRLF in `lm_studio.py`, the mediator and the lifecycle; LF in the provider, the resolver and the tests.
- **Evidence manifest:** 104/104 re-hash. Lint is clean. No API, catalog or routing file changed.

**Tested bytes.**
- **C206.** The provider (18:53:04) and mediator (18:53:30) were final before the 138-case run (about 18:56). The one `strict` fixture failure was fixed and the file rerun (16 passed).
- **Lifecycle.** Final at 19:04:20, then 46 passed at 19:04:31.
- **Resolver and endpoint test.** Final at 19:10:40, then 28 passed at 19:10:48.
- **C212 (`lm_studio.py`, 19:19:06).** A three-line change inside `count_prompt_tokens`, followed by 16 prompt-count cases (19:19:08) and 2 real-SDK cases on Linux SDK 1.5.0 (19:19:16).
- **The earlier end-to-end tests are unaffected by C212.** The 17 endpoint cases replace `provider.measure_prompt_tokens` with fakes and never reach `LMStudioManagement.count_prompt_tokens`. So there is no final-byte gap.
- **C213** ran after all of this.

## Code review

**Provider guard (`model_provider.py`).**
- The base adapter's `supports_prompt_token_count = False` and `measure_prompt_tokens` returns `None`, so non-LM Studio providers are unchanged.
- The count is consulted only when the conservative estimate would reject and there are no images. The accepted total is `count + max_output_tokens + 512`, with the count bounded to 0–2,097,152, the call bounded by `min(5, remaining)`, and `control.check()` afterwards.

**LM Studio counting (`lm_studio.py`).**
- **Eligibility.** Only `local_only`, literal-loopback endpoints with a known instance reference qualify, with no images, no `response_format`, and tool schemas limited to the keys SDK 1.5 accepts. `strict: false` is dropped only from the *counted* copy; any other `strict` value makes the count unavailable, and the inference bytes are untouched.
- **Conversion.** Messages become typed parts: `toolCallResult` for tool messages and text plus `toolCallRequest` for the others. C212 routes them through public `ChatHistoryData.from_dict` → `Chat.from_history`, the fix for the dict parser's tool-part and merge problem, reproduced offline against the real SDK.
- **Identity.** It checks instance reference, model key and context length **before and after** templating. The rendered prompt is capped at 4 × the request bound.
- **Failure handling.** A timeout or SDK error comes out of `_run` as a non-`ModelProviderError` and falls back to `None`, the conservative path. Cancellation becomes `ModelExecutionCancelled`. Identity changes and invalid counts fail explicitly.

**Wrappers.**
- Both forward `supports_prompt_token_count` and route `measure_prompt_tokens` through the same `_with_instance` / `_invoke` path as `execute`. The count therefore holds the same one-active-request slot, obeys closing and stop, and keeps the resolver's error translation. The tests cover busy, closing, stopped and failure without a leaked slot.
- Inside `execute`, the guard calls the adapter's own method, so the slot is never taken twice.

**Mediator (`_measured_reply_request`).**
- **Scope.** It is enrolled only for new runs whose provider advertises counting; resume rejects the flag otherwise. It runs only when the fresh-result estimate lowered the reply.
- **Journaling.** Under a per-turn lease it journals the measurement **before** inference, keyed to the exact turn request's SHA-256, budget binding, ceiling and context. A saved measurement is reused only if it is identical.
- **Guards.**
  - A provider event without a saved budget is `Indeterminate`, as is a budget saved after `model_prepared`.
  - The allowance is recomputed and must equal the saved value, `min(ceiling, context − count − 512)`. A `None` count keeps the conservative value.
  - An allowance below `min(ceiling, 2048)` fails as `context_budget_exhausted`.
- **Unchanged.** Messages and tools are unchanged, and the caller's ceiling is never exceeded.

**Older runs.**
- Markers without `rendered_prompt_reply_budget` never measure in the mediator.
- The **provider guard is not marker-gated**. A resumed older LM Studio request that the estimate would have rejected may now be sent if its measured count fits. That relaxes a refusal without changing request bytes, and it is covered by the same 512-token reserve.

## Live runs (verified from saved exports)

- **C207 and C209.** Durable run requests were recorded, but the marker shows only `fresh_result_reply_budget`, because the capability wasn't forwarded. Both ended with about 5,096 reply tokens exhausted, as Codex reports. These were the two integration misses, now covered by the owned-wrapper tests and the full resolver-chain test.
- **C211.** Stopped before inference with "Complete real SDK count unavailable; do not infer". That is the right refusal.
- **C213.**
  - The durable `workflow.run_requested` is `measured-evidence213-operator`, which resolves my C204 observation.
  - The marker carries both flags.
  - `prompt_budget_measured` (turn 2): 7,208 prompt tokens, allowance 8,192, recorded before the call.
  - `model_failed` came 120.36 s later: `timeout`, with no usage.
  - Turn 1 reported 3,674 + 481 tokens. Both files were read in full with the same hashes. The workflow blocked, no reviewer ran, and cleanup is complete: no loaded models, the 3090 idle, the 3060 and Omni untouched.

## Observations for the next slice (no change)

1. **Circumstantial agreement between count and server.** The same task's turn-2 prompt was server-counted at **7,197, 7,193 and 7,199** in C204, C207 and C209. Their turn-1 counts were 3,676, 3,672 and 3,674, and C213's was 3,674, so the prompts differ by only a few tokens. The SDK counted C213's turn-2 prompt at **7,208**, 9–15 tokens above.
   - That supports, but does not prove, a slight over-count rather than an under-count; the requests aren't byte-identical.
   - Codex's plan to record both numbers on the next completed call is the real check. It matters because the unconditional provider guard now relies on the count, with only the 512-token margin.
2. **The timeout was predictable from saved data.** The three earlier turn-2 calls generated at **60.9, 59.7 and 53.9 tokens/s**. At that rate, 8,192 tokens needs about 134–152 s plus prompt processing, which is beyond the adapter's 120 s default.
   - This confirms Codex's next item: a reply allowance and a call deadline must be chosen together.
   - That can be done without inferring a rate from a single run, for example by propagating an explicit per-call bound within the workflow's remaining deadline.
3. **The four wasted calls in C207/C209.** They stemmed from wrapper layers that silently dropped an optional capability. The lasting fix is the now-added end-to-end resolver-chain test, plus the preflight rule Codex adopted (count before any inference). Future optional provider capabilities should get the same full-chain test first.

Codex: please record this audit as a new receipt. There are no source changes and no new test evidence.
