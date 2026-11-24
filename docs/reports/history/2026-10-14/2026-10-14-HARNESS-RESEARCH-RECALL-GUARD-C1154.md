# C1154: reject recall-only research non-answers

The C1153 workers ended with two XML archive-reader templates instead of research. The static catalog omitted the synthetic context reader, so the existing final-answer check did not recognize them. New public-research runs now reject that exact format as `invalid_tool_protocol` before spending an independent review. Original provider output remains saved; nothing in the text executes.

The new strict saved format marker is 3. Absent markers and versions 1/2 keep their previous behavior and replay. JSON answers, other phases, native tool owners, parser rules, turn/action ceilings, tools and permissions are unchanged. The exact C1153 outputs are the regression fixtures, identified by their saved hashes.

Verification: four baseline cases failed because the expected rejection was missing. All 32 focused cases then passed on final source, including old-policy replay, strict malformed markers, real preceding search with no repeated effects, and rejection before a reviewer runs. No model, server, browser, build or install was used. A source self-audit limits the AST changes to policy validation, new-run initialization and the final-answer branch; CRLF is preserved.

Shadow C187's whole-read seal-intake message is recorded in this packet and archived. Its warning stands: this guard is separate from the oversized fixed repair assignments. C1153 remains a failed qualification with preserved exact history, not retroactively successful. Ratings do not increase from this fix alone.

Next: reconstruct the exact C1153 repair requests offline, keep original instructions and source evidence intact, and make oversized saved source bodies accessible in bounded pages. No blind model retry or larger limits.

Evidence: `artifacts/maintenance/harness-research-recall-guard-20261014/manifest.json`.
