# LM Studio small-context and funded DeepSeek follow-up

2026-10-25. Main project only. This was a bounded live qualification following the user's clarification: OpenRouter has no credits, DeepSeek has a user-reported $2.24, and Claude should wait for its normal account reset. Claude cloud-credit work is closed; no Claude or OpenRouter inference occurred in this follow-up.

**Result:** DeepSeek answered correctly twice. LM Studio successfully loaded the existing Qwen3.8 27B at 4K and 8K with two prediction slots and confirmed the requested configuration. However, the full native AR child conversation failed in preparation at both sizes, including the final 8K attempt; no completed local chat answer was recorded. **Full-conversation 8K operation remains unqualified.** Do not interpret this as a failed Qwen answer or proof that the engine cannot generate at 8K.

Two general context-budget improvements were implemented, tested and applied. They did not close the final native 8K case. This distinction is part of the result, not unfinished unchanged retries hidden as success.

## Earlier evidence recovered

- `artifacts/maintenance/lmstudio-agent-ui-check-20261017/RESULTS.md`: live 8,192/16,384-context Qwen loads, actual context readback, two-step typed tool checks. These were controlled tool fixtures with narrower inputs, not a full native conversation campaign.
- `artifacts/maintenance/lmstudio-sdk-controls-20261017/RESULTS.md`: JS SDK 2.1.0 management, two 8K prediction slots using separate and shared KV, concurrent controlled AR tool workers through the actual lifecycle executor, plus an embedding load. This closed the earlier fixture's managed-permit gap.

Those results remain useful. The new native conversation test covers a larger role/instruction envelope, so it cannot be represented by the earlier fixture passes. No complete concurrency, creative or coding campaign was repeated here.

## What the visible native app did

AR's existing WebView was used, with no Chrome windows or additional browser tabs. LM Studio was already running. The native Models > LM Studio controls discovered the same 16 downloaded entries. There were no active user loads at baseline; historical released rows were preserved.

The current SDK hardware survey identified GPU 0 as the RTX3090 and GPU 1 as the RTX3060. Settings used the observed SDK mapping and stable UUID reservations, not a guessed shared CUDA numbering:

- Existing `qwen3.8-27b` GGUF; no download.
- Full offload to the allowed 3090; 3060 excluded.
- Context 4096 or8192; two concurrent predictions; separate KV.
- Flash Attention, strict VRAM limit, mmap enabled; keep-in-RAM disabled.
- Operator-sized reservations:16GiB RAM and22GiB on the3090. These are this machine's settings, not universal recommendations.

SDK readback confirmed all12 requested configuration fields, with no differing or unreported values. Both context and capacity were confirmed. An8192-per-prediction context was advertised as8192, **not4096 after dividing again by two**. Two configured slots do not by themselves prove concurrent job throughput; the earlier controlled concurrency evidence is separate.

One disposable private child conversation used existing AR credentials and routes. DeepSeek confirmed teal background, K guide shortcut and local calculations. The user update to M was accepted into AR history during a rejected local turn. Switching back to DeepSeek correctly returned teal/M/local. Thus the rejected local attempts did not erase the current user decision.

Reported DeepSeek measurements:

| Call | Input tokens | Output tokens | Cached input | Provider-adapter latency |
| --- | ---: | ---: | ---: | ---: |
| Initial choices |4112|34|0|1142.8ms|
| Recovery of latest M decision |4287|75|4096|1660.5ms|

These are adapter measurements, not complete UI durations. The second call's cached fraction was about95.5%. The account balance was not queried and remaining credit is not asserted; $2.24 was the user's supplied balance. The configured large endpoint window was not filled or independently stress-qualified.

## Native small-context failures and implemented changes

The initial4K load was ready with capacity2, but the full conversation failed early with `context_budget_exhausted`. The initial8K load had the same class of early rejection. Neither produced a local answer, and no local generation speed was measured.

The audit found that the preliminary working-history projector used a conservative byte estimate before reaching the existing qualified local tokenizer path. The first change optionally counts the complete required routed instructions when that estimate would reject a local route that supports token counting. Invalid/unavailable counts retain the conservative fallback. Cancellation and provider/instance errors propagate. The tool-page, answer and framing reserves remain; final complete-request admission is unchanged. Remote routes and ordinary windows gain no counting calls from this fallback.

The first installed change progressed to a `ContextCapacityError` in the live8K conversation. A full-chat regression then demonstrated that automatic reply expansion could leave too little working history: short earlier decisions were unnecessarily omitted. The second change reserves up to a4KiB short-history floor before expanding the automatic reply, while retaining the512-token automatic answer floor. Explicit and saved reply ceilings retain their existing behavior.

The final8K native attempt still returned `context_budget_exhausted` before a new routing/projection receipt or local chat answer. Its UI duration was about21seconds. The run therefore does **not** prove whether the remaining early rejection is justified by the full role budget or caused by unavailable/conservative tokenizer accounting in this real SDK path. Do not relabel it as an engine quality or tokens-per-second failure. The evidence counts completed chat results; it is not a packet capture of every SDK read or possible preparation utility call.

Further work should instrument the failing preflight's instruction bytes/tokens, counter availability, schema reserve, answer reserve and required history, using the exact live role/template. A compact worker contract is another separate candidate for genuinely tiny windows. Do not remove authority instructions, silently enlarge a loaded context, weaken final checks or keep retrying the same window to obtain a pass.

For practical use, the existing controlled8K/16K tool results and larger-context routes remain the supported evidence. This report does not promise that every coordinator role or conversation fits8K, or that4K is unusable for every narrower workload.

## Tests and installed source

Final focused runs:30 context/adaptive/new regression cases pass, and37 tokenizer/continuity/status cases pass. Scoped Ruff passes. The new full-chat regression failed before the history-allocation adjustment and passes afterwards, preserving three decisions without an extra summarizer/model call.

Only one existing product file changed: `src/agent_rocko/model_harness_runtime.py`. New tests are in `tests/foundation/test_small_local_chat_projection.py`. Original file bytes and line endings were preserved through the scoped source receipt. No public model-result schema, tools, permissions policy, dependencies, engines, model files or release/tester packages were changed.

Final source SHA256: `c11567d0c2b1a6a1ec97429c5a9d5c9edca6e74e18b0a14b793642d09e5fe833`. Both installed source and site-package copies matched. Final accepted source revision: `3c92852d3c4d587689323de2bbf29cef24e8896780016b07853258231fdf7aaf`. The rootfs build identity stayed unchanged; no distro rebuild occurred.

These focused passes do not turn the unsuccessful native8K conversation into a pass, and the earlier375-case operation is not counted again as a new full-suite run.

## Startup, setup deviations and cleanup

The first source-adoption launch passed under the normal user. A subsequent launch timed out waiting for Windows model-volume approval and never reached runtime startup. That was identified from `guardian-state/last-error.log` and `model-storage.log`; the observation helper was stopped once the guardian had exited. The helper now checks process liveness to avoid waiting out the whole observation bound after an early exit.

For the final launch, the existing elevated maintenance session verified the same desktop user, no app process and the detached main model disk. It attached only `E:\AgentRocko\storage\models.vhdx` using AR's existing identity-checking helper. The app itself then launched through Explorer with `elevated=false`. This was **operator-assisted storage attachment**, not proof that a fresh standard user can avoid Windows authorization. No permission policy was disabled. Final native startup passed in221.63seconds; cold startup speed is not resolved by this work.

Qualification setup mistakes are preserved: the first pytest run lacked its parent basetemp directory, so28 setup errors ran no product cases; subsequent focused runs pass. The load-status formatter initially assumed a non-null snapshot while loading; that helper was corrected. An unload attempt initially waited for a button after the load had already auto-released through TTL; the helper now checks saved state before issuing an unload. One archive acknowledgement timed out; reading current state and reusing the same immutable transition IDs completed cleanup without creating a new effect identity. None was counted as a successful model test.

All follow-up-owned LM Studio loads are released; the original user models/inventory were not removed or changed. The temporary child was archived and its publish grant revoked, with canonical history preserved. Final preflight reports no active or cleanup-required leases. The external LM Studio app remains running, and the main AR window is left on Rocko with Sol. Own disposable test state was cleaned under the verified E: qualification directory; evidence remains in the project. No bulky C: working data or new models were created.

## Evidence

Packet: `artifacts/maintenance/master-session-lmstudio-deepseek-followup-20261025/`.

Key files: `BASELINE.json`, `UI-*.json`, `LOAD*REQUEST.json`, `LOAD*READY.json`, `LOAD-STATUS-*.json`, `UNLOADED-*.json`, `OBSERVED-*.json`, `LIVE-EVENTS-*.json`, `CONTEXT-*.json`, `CONTINUITY-ARCHIVED.json`, `SOURCE-NORMALIZE.json`, `source.diff`, `FINAL-CHECKS.json`, passing/failing XML receipts, `INSTALLED-SOURCE-CHECK.json`, `OPERATOR-STORAGE-ATTACH.json`, native launch/startup receipts, `NATIVE-PREFLIGHT.json`, `NATIVE-FINAL.json` and `DISPOSABLE-STATE-CLEANUP.json`.

The preceding [master session optimization report](2026-10-25-MASTER-SESSION-OPTIMIZATION-AND-QUALIFICATION.md) remains historical evidence. This follow-up adds a real small-context qualification gap instead of rewriting the earlier narrower passes.
