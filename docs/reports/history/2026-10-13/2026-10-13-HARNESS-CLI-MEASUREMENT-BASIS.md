# CLI measurements: report what is actually observed

C1095 addresses C152's misleading timing semantics and C153's optional usage-observation gap. No models, CLI processes, WSL, browser or app build were run for this change.

## Change

The saved-chat UI now says "Observed output" and explains that buffered CLIs report a completed response, not the first generated token. Numeric values and saved records are unchanged. No provider identity is guessed from a model name.

A best-effort native success diagnostic records the exact timing basis: Codex's completed agent message, Grok's final stdout line, or process completion when no timestamped line is available. It records process latency separately. The canonical `time_to_first_token_ms` field retains its legacy value for compatibility; it must not be interpreted as actual provider TTFT for these adapters. This observation does not measure startup, reasoning, network time or cache savings.

The same bounded diagnostic retains at most 16 valid flat integer fields from terminal provider usage. Names are limited to 64 identifier characters; values must be nonnegative signed-64-bit integers, excluding booleans. Missing usage, an empty map and explicit zero are distinct. Counts identify ignored fields and valid fields omitted by the cap. Nested objects, strings and other encodings are not interpreted. Generic diagnostic redaction still applies. Request/provider/model identity accompanies the measurement; raw prompts and provider text are not copied.

Core usage normalization, result serialization, prompts, requests, resource handling, commands, approvals, policies and catalogs do not change. Replay does not invoke the CLI to obtain a new diagnostic. An observation failure cannot turn a successful answer into a failure or replace a primary parser error. The existing Codex cache event remains available.

## Verification and self-audit

- 100 targeted Python tests passed on final source, including native providers, mediated execution boundaries, saved chat and the new observations.
- 17 saved-chat UI tests passed; the existing rendering test covers the changed label and explanatory text.
- Three fake-process integration regressions fail on the saved old source; two error/success controls pass. The first old-source driver lacked the source import path, was corrected without editing application code, and both logs are retained.
- Lint is clean. Unchanged lines keep their line endings. AST comparisons confirm core usage parsing, prompt construction, response normalization and existing cache extraction are unchanged.
- No live UI screenshot was needed for this small text-only change. Real future provider emissions and their extra-counter availability remain unqualified until an ordinary useful call supplies them.

## Corrections to performance interpretation

The seven C1077 legacy timing values sum to 556.399 seconds, but they are not evidence that 95% of planning preceded the first generated token. Actual saved process-call latency sums to 571.043 seconds; turns 4 and 6 together took 303.464 seconds. No startup or thinking-time deduction follows. Grok's five 1,152-token excesses remain unexplained; no billing or reasoning claim is made, and historical receipts are not recalculated.

C1094 additional setup qualification: each reviewer first attempted to list a repository-relative fixture directory through a workspace-copy tool and was correctly refused as outside the copy. The prompt named the repository path while the copied files were at its root. Serial recovered through repository reads; parallel used workspace reads. Both complete source/hash checks and accepted claims remain valid, but this was operator reference ambiguity, not a new product permission bug. Future trials must clearly distinguish copy-relative and repository-relative paths. The 114-second serial model call is not attributed to this refusal without evidence.

Evidence: `artifacts/maintenance/harness-cli-measurement-basis-20261013/`. C152/C153 whole-read acknowledgements remain in sealed C1094. No unchanged model experiment was repeated to populate diagnostics. Remaining work is quality per minute, sound task sizing and honest model-role qualifications, not an open-ended counter collection exercise.
