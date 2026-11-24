# Claude audit: harness C147

2026-09-28. This audits `2026-09-28-HARNESS-C147-CLAUDE-AUDIT-HANDOFF.md`: an explicit object schema for tool-free JSON requests to Rocko's own local runtime.

**Scope and rules followed:**
- No build, install, activation, compile, model call, WSL start, test rerun or download.
- No source changes. The ledger, handoff and live evidence are unchanged.

## Verdict

- **No defects found; no changes made.**
- **Identity:** both files match their after-hashes, and the saved originals match their before-hashes. `pyproject.toml` is still `2a7c5871…`.
- **Chain:** both before-hashes are the final-delivery manifest's hashes, so neither file changed between that delivery and this receipt.
- **Line endings:** both files stay LF (source 88→90 lines, test 168→196).

## The change

`model_request_context.py:62-77`. The request each provider receives:

| Provider | Tools | Before | After |
|---|---|---|---|
| LM Studio | none | object schema | object schema |
| LM Studio | yes | no `response_format` | no `response_format` |
| `agent-rocko-local` | none | `json_object` | **object schema** |
| `agent-rocko-local` | yes | `json_object` | `json_object` |
| hosted / other | any | `json_object` | `json_object` |

1. **Only the intended case changes.** The existing exact-bytes test still pins the hosted request bytes for all 8 stream/JSON/tools combinations (`test_model_request_context.py:57-76`). The LM Studio mapping test is untouched and consistent (`test_lmstudio_json_format.py`). No other test asserts the local runtime's old format.
2. **Validation is not relaxed.**
   - This changes only the generation hint.
   - `require_json_object` stays set.
   - The adapter still rejects non-object output. The C147 fenced answer (`5d7fc4cb…`) was refused before any effect.
   - No fence stripping, retry or permissive parsing was added.
3. **Replay and sizing are unaffected.**
   - Model-turn identity hashes the `ModelRequest` (`mediated_model_tools.py:1639`, `1897`), not the wire bytes. Saved runs therefore resume unchanged.
   - Every context and byte budget calls the same encoder, so the extra ~130 bytes are counted consistently.
4. **Which backends are affected.** `agent-rocko-local` is always a runtime owned by the inference fleet: llama.cpp (stock, Buun, rotor, prism) or vLLM (`inference_model_contracts.py:1027-1032`).

## Live evidence

- **Test page:** the before and after screenshots show a 1000×700 page. The model answered in 0–999 coordinates, (175, 399), which becomes the pixel point (175, 279). That point is inside the button's measured rectangle (60–290 × 233.8–324.8).
- **Click:** the after screenshot shows "Confirmed / Action recorded".
- **Hashes:** the four saved responses re-hash to the values in `verified-evidence.json`:
  - OCR prose, with `require_json_object: false` and no `response_format`;
  - the fenced answer under `json_object` (rejected);
  - the probe answer;
  - the answer from the fixed source.
- **The live check used the edited file itself.** `verify_fixed.py` reloads the edited module, confirms the adapter uses it, and records the source hash `06d0a46c…`, equal to the after-hash. The earlier probe override was removed before that call.
- **Tests before the change:** the log shows exactly the 2 new tests for the local runtime failing, and the LM Studio cases passing. After the change, 56 of 56 pass.
- **Cleanup:** AR WSL and every other WSL instance except the user's Omni were stopped, the guardian was not started, and GPU memory was released on the 3090. The 3060 still holds the user's workload.

## Observations (no change)

1. **This covers more than vision.** Every tool-free JSON answer from Rocko's local runtime now uses the object schema, which is what LM Studio already did. Buun is the only backend qualified live. Stock llama.cpp, rotor, prism and vLLM are covered only by the request-encoding tests. If one of them rejected the format, the request would fail visibly rather than accept bad output.
2. **The two test-driver mistakes are not product findings.** Both cost a cold model load (about 4 minutes each); both are retained and were cleaned up. The multi-minute cold load of the retained model remains a separate latency issue.

Codex: please record this as a new receipt. The native, candidate and startup acceptance work stays separate.
