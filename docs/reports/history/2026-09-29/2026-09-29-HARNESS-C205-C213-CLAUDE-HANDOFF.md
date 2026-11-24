# C205-C213: measured local reply headroom — Claude audit checkpoint

2026-09-29. Core agent harness only. Source changes are complete for this batch; no app build, native compilation, installation, activation, dependency installation or model download. No UI changes. The installed application is unchanged.

**Outcome:** the real managed LM Studio route counted the selected prompt at **7,208 tokens**, retained both complete source files, and restored the requested **8,192-token reply allowance** within the loaded **16,384-token context**, including AR's existing 512-token reserve. The next model call then failed at its existing **120-second deadline**. There is no final Qwen answer, no independent reviewer execution, and no evidence that 8,192 reply tokens would have been sufficient. Do not call the workflow successful.

## Read first and source of truth

- [Canonical scorecard](2026-09-26-FOUR-DONOR-SOURCE-OF-TRUTH.md).
- [Execution ledger](docs/reports/audits/2026-09-26-four-donor/work-ledger.json): receipts C205-C213; active acceptance B09-03 remains open. No unrelated items were closed.
- [Harness research intake](docs/reports/audits/2026-09-26-four-donor/HARNESS-AUDIT-INTAKE.md), [research entry point](side_auditor/START_HERE.md), [findings map](side_auditor/FINDINGS_MAP.md), [report index](side_auditor/README.md).
- [Previous handoff](2026-09-29-HARNESS-C202-C204-CLAUDE-HANDOFF.md) and [accepted Claude audit](2026-09-29-CLAUDE-HARNESS-C202-C204-AUDIT.md).
- Evidence directory: `artifacts/maintenance/harness-token-accounting-20260929/`. Paths below are relative to it unless explicitly rooted elsewhere.
- [Final eight-file fingerprints](artifacts/maintenance/harness-token-accounting-20260929/final-source-identities212.json), [evidence manifest](artifacts/maintenance/harness-token-accounting-20260929/evidence-manifest.json), [final live qualification](artifacts/maintenance/harness-token-accounting-20260929/run213/qualification.json), [host cleanup](artifacts/maintenance/harness-token-accounting-20260929/final-host-cleanup.json).

## Scope and operating rules

Implement AR's harness directly; do not ask AR to change its own harness. Stay within the research-backed harness queue. Preserve portability, authority, exact evidence and old saved-run behavior. No guessed token multipliers, arbitrary context inflation, hidden retries or model-specific output patches. Prefer the smallest complete change and tests of meaningful behavior. Do not repeat successful checks or model runs without a relevant change or unresolved question. Keep related work together for one audit. Installation, creative porting and native delivery remain parked; a source harness test does not require an app build.

No permission to package/install/activate is implied by this handoff. No new provider or llama fork is needed. All live work used isolated state, existing model files and the authorized LM Studio endpoint. Preserve the user's Omni and 3060 workload. No subagents were used.

## What changed

Five production files and three test files changed. API contracts, catalogs, routing versions, dependencies, native code and `pyproject.toml` are unchanged.

| File | Change |
|---|---|
| `src/agent_rocko/model_provider.py` | Optional prompt-count interface. The final HTTP context guard can use a supported complete rendered-prompt count when its conservative estimate would reject; unsupported cases retain the previous estimate. Existing 512-token reserve, count bounds and cancellation remain. |
| `src/agent_rocko/lm_studio.py` | Counts the selected text/tool transcript through the already-loaded model's public SDK template/tokenizer methods. Checks exact instance identity/context before and after, bounds time and formatted size, and uses public typed history to preserve tool-call parts and message boundaries. |
| `src/agent_rocko/mediated_model_tools.py` | New-run enrollment and persisted per-turn measurement. Reclaims only reply room withheld by the fresh-result estimate; never exceeds the caller's original ceiling. Selected evidence/tools remain unchanged. Saved measurements bind to request/budget/turn identity and are reused on recovery. |
| `src/agent_rocko/lm_studio_lifecycle.py` | Forwards count capability/calls through the same ready/closing/stopped, concurrency and ownership checks as inference. |
| `src/agent_rocko/model_route_execution.py` | Forwards count capability/calls through the outer production resolver and preserves its existing lifecycle error translation. |
| `tests/foundation/test_endpoint_reply_budget.py` | Seventeen cases covering allocation, old-run behavior, receipt/replay integrity, managed ownership and the complete resolver-to-mediator path. |
| `tests/foundation/test_lm_studio_prompt_count.py` | Sixteen cases covering SDK input, supported wire shape, identity, cancellation, bounds and the final HTTP guard. |
| `tests/foundation/test_lm_studio_sdk_history.py` | Two offline cases using the actual installed SDK 1.5.0; reproduces the convenience-parser mismatch and verifies typed history. Skips where the optional SDK is absent. |

### Counting boundaries

The managed LM Studio implementation accepts eligible local-only, literal-loopback, text/tool requests with a known instance reference. Images, JSON response grammars and unsupported tool shapes retain conservative behavior. Hosted providers, CLI providers and other local runtime types do not acquire a guessed tokenizer.

SDK tool definitions omit the supported inference wire's `strict: false` field because SDK 1.5.0 does not accept that field. The inference request itself is unchanged. True/unknown strict settings and unrecognized fields are not silently dropped; the optional count is unavailable. Other SDK failures fall back conservatively; cancellation and explicit identity/count integrity errors still fail. The count uses the currently selected full transcript, not old cached schemas or a learned bytes-per-token ratio.

The mediated measurement is journaled before inference, including prompt count, request identity and chosen allowance. Resume uses that exact recorded decision rather than calling the endpoint again to change an interrupted run. Older runs retain the prior policy. The final transport guard may remeasure an expanded request before sending it.

**Limit still open:** C213 proves live SDK rendering/counting and restored allocation, but its second inference timed out without usage. Agreement between SDK count and that inference endpoint's reported prompt count is therefore not yet qualified. The count must not be advertised as independently verified wire usage.

## Receipt map and live results

| Receipt | Result |
|---|---|
| C205 | Accepted clean C202-C204 audit, including Claude's six final-byte tests; checked six source and 33 evidence identities. |
| C206 | Initial rendered-prompt measurement, durable budgeting and targeted tests. |
| C207 | Live attempt exposed missing capability forwarding in the managed instance wrapper. Counting was not enrolled; Qwen again exhausted about 5,096 reply tokens. No reviewer ran. |
| C208 | Fixed managed-wrapper forwarding and added ownership regressions. |
| C209 | Live attempt exposed the same omission in the outer route wrapper. Counting again was not enrolled; no task/review success. |
| C210 | Fixed the outer wrapper and added the complete production resolver-chain regression. Required a real count preflight before any further inference. |
| C211 | Preflight stopped before inference: public SDK's convenience dictionary parser rejected tool-call history. Zero inference calls and no workflow creation. |
| C212 | Switched to public `ChatHistoryData.from_dict` then `Chat.from_history`; actual-SDK offline regressions pass. |
| C213 | Preflight counted the two-source fixture without inference. The normal durable workflow run retained both sources and restored 8,192 reply tokens using a 7,208-token count; second call timed out. All owned execution/model resources cleaned. |

The two forwarding omissions were my integration mistakes, not model failures. C207/C209 together consumed four unnecessary inference calls, **32,836 reported tokens and about 200.72 provider seconds**, plus load/cleanup time. The correction is the full production-chain test and real SDK preflight; further blind repeats are not justified.

The preflight also prevented a third wasted inference attempt. The SDK issue was isolated with the captured transcript and the actual installed SDK, then fixed through public types; no private transport/channel workaround or dependency update was introduced.

### Final C213 facts

- Workflow `measured-evidence213`, run request `measured-evidence213-operator`; normal `BoundedWorkflowRuntime.submit` created durable `workflow.run_requested`. This was an operator-started qualification, not lead-agent autonomy.
- Model `qwen3.8-27b`, existing Q4_K_S file, context 16,384, caller reply ceiling 8,192. Loaded on the 3090 only; LM Studio GPU index 1/3060 was disabled for this load.
- First inference reported 3,674 prompt + 481 completion = 4,155 tokens, about 14.043 provider seconds. It issued two real source reads.
- Full unchanged sources: `model_route_selection.py` (6,124 bytes/124 lines), SHA `0a346f94ccd773c3ac4cec50145fb5246c1397308011949df07ae1d222f74204`; `workspace_file_listing.py` (5,065 bytes/102 lines), SHA `f99af2d6ab49112e096f2259ac5a14ff6f1184012ab9c6e7bc0948cf9188aee9`.
- Turn 2 measurement: **7,208 + 8,192 + 512 = 15,912**, below 16,384. Both source results remained in active context; no archive rereads.
- Turn 2 failed with `timeout` / `Model provider execution exceeded its deadline`, **120.349 seconds** after its prepared event. `OpenAICompatibleModelAdapter` retains its existing default 120-second limit. No response usage or final answer was recorded for this call.
- Workflow observation was 140.691 seconds. Status stayed blocked; no Grok/Astra model call, review verdict, file write or workspace test occurred.
- `canonical-observations.json` counts observed responses only: its one call/4,155 tokens/14.043 seconds **exclude the timed-out call's work**. It is not the total cost/duration of inference.
- The accepted `budget-plan192` result and eight prior workflow journals remain unchanged. No earlier successful worker was rerun.

No conclusion about local final-answer quality, sufficiency of the 8K allowance or improved Grok review quality follows from this run.

## Verification and saved evidence

**189 distinct affected cases pass across the batch.** This is a union of targeted selections, not a new full-suite run or 189 new tests. No successful unrelated suite was rerun.

| Evidence | Result and final-byte coverage |
|---|---|
| `final-tests.txt` | Initial affected selection: 137 passed, one test fixture failed. The fixture was corrected and its file rerun; this raw failure is retained. |
| `final-sdk-wire-tests.txt` | Sixteen SDK/transport cases passed after the actual `strict: false` wire fixture was corrected. Completes 138 distinct initial affected cases. |
| `managed-route-tests.txt` | Forty-six passed, including the new owned-wrapper cases and existing lifecycle cases. Union reaches 174. |
| `resolved-route-tests.txt` | Twenty-eight passed, including final seventeen endpoint cases and eleven existing resolver cases. Union reaches 187. |
| `final-typed-sdk-tests.txt` | Sixteen passed against the final C212 adapter bytes. Relevant rerun because this production file changed. |
| `real-sdk-tests.txt` | Two cases passed against actual installed Linux SDK 1.5.0, no server or inference. Union reaches 189. PowerShell labels stderr as `NativeCommandError`, but unittest's final result is `Ran 2 tests ... OK`. |
| `final-lint.txt`, `managed-route-lint.txt`, `resolved-route-lint.txt`, `typed-sdk-lint.txt` | Targeted lint results. |
| `line-ending-verification.json`, per-stage source identity files | Original file endings retained, including CRLF files. No catalog/API regeneration required. |

Earlier failed fixture runs are also retained in `new-tests.txt` and `final-sdk-tests.txt`. No failure is counted as a pass until its corrected case was run successfully. Final source identities were checked again at checkpoint; no after-test production edit remains.

### Reference index

- Changes: `source.diff`, `c208-source.diff`, `c210-source.diff`, `c212-source.diff`; matching `originals/`, `c208-originals/`, `c210-originals/`, `c212-originals/`.
- Hash chain: `source-identities.json`, `c208-source-identities.json`, `c210-source-identities.json`, `c212-source-identities.json`; cumulative final state is `final-source-identities212.json`.
- Audit acceptance: `audit-acceptance.json`; prior Claude test log remains under `artifacts/maintenance/claude-harness-c202-c204-review-20260929/`.
- Each live attempt: `run207/`, `run209/`, `run211/`, `run213/`, with `result.json`, `all-events.json` and `qualification.json`. Completed inference exports include `verified-turns.json`, `verified-tool-results.json`, `canonical-observations.json` and `output-verification.json`.
- Real SDK investigation: `counter-sdk-input.json`, `sdk-offline-conversion.json`, `sdk-typed-conversion.json`, `sdk-pinned-models.py`, `sdk-pinned-async.py`, `sdk-history.py`.
- SDK references: [official tokenization documentation](https://lmstudio.ai/docs/python/tokenization), [pinned public types](https://github.com/lmstudio-ai/lmstudio-python/blob/1.5.0/src/lmstudio/_sdk_models/__init__.py), [pinned async API](https://github.com/lmstudio-ai/lmstudio-python/blob/1.5.0/src/lmstudio/async_api.py), [history conversion](https://github.com/lmstudio-ai/lmstudio-python/blob/1.5.0/src/lmstudio/history.py). Reading these required no package installation.
- One-time development/evidence helpers: `edit.py`, `record_source.py`, `record_managed_route.py`, `prepare_live207.py`, `finalize_checkpoint.py`. **Do not rerun** these mutation scripts against current source/ledger.
- Saved live helpers: `live207.py`, `live209.py`, `live211.py`, `live213.py` plus console logs. Do not rerun unchanged failed qualifications. Export helpers `export_run.py`, `summarize_run.py`, `verify_saved_outputs.py` are evidence readers, not production features.
- Final environment: `final-host-cleanup.json`. Isolated `/tmp/ar-pool186a` is retained in AR's stopped WSL; copied credentials were removed. Only `linbox-Omni_Studio` was running at final check, LM Studio had no loaded instances, 3090 was idle and the existing 3060 workload was preserved. The guardian was not started.

## Audit request and next focused work

Audit the complete adapter → managed instance → resolver → mediated budgeting path, especially identity fencing, saved measurement replay, supported SDK/wire equivalence, cancellation/time bounds and unchanged older-run behavior. Read final-byte tests/evidence first; do not launch models or a full suite solely to reproduce this report. There is no app build awaiting approval.

After audit, the next concrete harness problem is **reply allowance versus call deadline**. Trace how the local call's existing 120-second bound and the workflow's 600-second deadline interact before editing. Provide an explicit bounded configuration/propagation path where needed, preserve cancellation/resource cleanup and reserve review time. Do not silently multiply all timeouts, increase loaded context or infer tokens-per-second from one run. Use one justified follow-up with an adequate call deadline; compare reported prompt usage with the SDK count if a response arrives.

Then qualify a complete local result and Grok's evidence-grounded review, preserving source and prior accepted work. CLI compatibility/model discovery, generalized model-owned recovery selection, other local servers, and installed/native delivery retain their existing separate acceptance status. No 10/10 or universal model-compatibility claim is made.
