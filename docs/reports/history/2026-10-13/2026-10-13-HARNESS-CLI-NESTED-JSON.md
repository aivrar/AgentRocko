# C1071: explicit JSON answers inside CLI tool responses

The native CLI adapter now tells tool-enabled Codex and Grok requests when the assistant's content must be a serialized JSON object. The outer assistant/tool-call envelope is unchanged. This aligns the transmitted requirement with the strict validation AR already performed.

C1070 exposed an unsupported outer response type. The discarded reply cannot be reconstructed, so this contract clarification is not claimed to prove or fix that particular model response. C135 independently confirmed the static omission; its full letter/report were read and the exact letter archived.

Only `_prompt_payload` changes in production. Tools remain host-executed. No parser, approval, role, route, tool catalog, review validation, retry, timeout or model-result change. Normal text requests and tool-free JSON requests remain byte-identical in the before/after projection check. Claude SDK, local models and hosted API transports are unaffected.

Validation on final bytes: **101 passed, 9 skipped** across the new transport cases and existing native provider/completion tests. Skips require Linux managed-process recovery, which this projection-only change does not alter. The new ten cases fail before the change because the inner requirement is not projected, then pass after; they exercise actual adapter serialization for both providers, valid nested verdicts and tool requests, rejection of bare verdicts and invalid/non-object inner content, and temporary prompt cleanup. Ruff passes. This is deterministic transport validation, not a live-model success claim.

Evidence: `artifacts/maintenance/harness-cli-nested-json-20261013/`. The self-audit proves only the formatter changed and six unaffected request combinations retain identical bytes. The two tool-enabled JSON combinations add the requirement; messages/tools remain exact. Source line endings remain LF, and pyproject.toml is unchanged.

Next qualification is a short operator-selected review of saved work, with complete evidence and no local worker rerun. The original failed workflows remain failed. Broader planning efficiency and evidence selection are separate from response formatting.
