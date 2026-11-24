# C754: reject unproven native CLI completion

The shared native CLI normalizer now applies its existing successful-finish allow-list to tool-free answers too. stop/end_turn/completed retain their original content and finish; length retains partial output-budget evidence. Any unfamiliar explicit label refuses invalid_response before accepting text or a JSON verdict. Unknown max_tokens/refusal/max_turns labels are not silently mapped to stop or length. Known parser-level failure/cancellation and nonzero process exits are unchanged. This closes the shadow auditor's CL-54 defensive gap without a permission, catalog, budget or saved-format change.

Sixteen synthetic real-adapter cases cover exit-zero Codex/Grok responses with valid JSON content but four unsuccessful/unknown labels, both with and without require_json_object. Every case fails on the old source and passes on the fix; rejected unknown statuses provide no trusted successful-terminal observation, and temporary prompt files are cleaned. No actual CLI/model call.

The final relevant Windows run passes122 cases and skips9 Linux-managed-process cases; Ruff passes. The first full run had9 failures/122 passes, all nine due to managed Linux process recovery being unsupported on Windows. Re-executing those nine against the exact pre-change provider reproduces the same failures. The two affected existing test functions are now marked Linux-only. They are not product failures fixed by the normalizer and no Linux pass is claimed; this distro currently has no pytest, and nothing was downloaded. Other successful suites and models were not rerun.

Only _normalized_native_tool_response changes in production. All other definition ASTs and unchanged line bytes are exact; source/test originals, final copies, diffs and all failed/final logs are retained. The earlier C753 live run used f787 source and remains sealed; this later guard is source/test verified, not shipped or separately live-qualified. Native turn floors and opt-in backup admission remain explicit qualification limits, not new features or assumed successful recovery.

The existing test_native_cli_completion.py had never been listed in an earlier ledger receipt. Receipt preparation caught this historical omission. Its exact frozen13324c18 baseline is explicitly retained and identified, rather than assigning it an invented prior receipt. The first receipt attempt stopped on that check before changing the ledger; the queue entry remains single and original plan copies were preserved for the resumed seal.

Evidence: artifacts/maintenance/creative-native-completion-status-20261007/manifest.json. No app build/install/activation, browser/model service, paid request, download or creative generation.

