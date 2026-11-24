# Scientific calculator and harness qualification — C1232

The working offline calculator is `artifacts/maintenance/free-local-calculator-20261017/calculator-final/index.html`, with adjacent `style.css` and `calculator.js`. Open the HTML file directly. The final mobile screenshot is `calculator-final-ui/fixed05.png` in that packet.

Rocko created a new sub-orchestrator through visible UI chat. The operator used the existing Manage → Share access form to grant user chat access, preserving read-only default sharing and model permissions. The child planned and previewed its own team: Qwen27B implemented the calculator engine while Gemini built the interface. No operator wrote the calculator implementation. This was an isolated source UI, not the installed/native app or a persistent session in the normal user profile.

## Working result

Responsive offline dark UI, expression input, arithmetic/scientific buttons, DEG/RAD, keyboard Enter/Escape/Backspace, clear/error feedback and bounded reusable history. Safe recursive-descent evaluation handles precedence, parentheses, right-associative powers, standard unary minus, negative exponents, scientific notation, sin/cos/tan, sqrt, ln, base-10 log, pi and e. Malformed input, invalid real domains, division by zero and overflow are refused. No eval/Function, downloads or external assets.

The 22-case oracle was frozen before the first model call. All 15 valid cases passed through AR Playwright using actual visible history; all seven errors passed via AR's live HTML extraction. The initial error-reader log has false failures because compact semantic snapshots omitted the generic alert div; that observation error is preserved. Keypad multiplication, Enter, native Backspace, Escape and 390px/mobile and desktop layouts were checked. No arbitrary page JavaScript was used for UI automation.

Final-file checks: all 22 original cases pass against the final evaluator/display path, and all 13 focused display cases pass, including signed tiny values, integer zeros and Number.MIN_VALUE. Internal calculation precision remains unchanged; presentation uses 12 significant digits and negative zero displays as 0. Byte comparisons prove that only formatResult differs from the original working draft; the parser/controller, HTML and CSS are unchanged. The final visible UI shows 0.1+0.2 as 0.3 and sin(30) as 0.5. These overlapping checks are not summed into a single test total.

Final JS SHA-256: `9f131eebe9b55278f7e879801d58ea33ecad7b436055d6dfc05cb434baf2cf71`.

## Failures, corrections and review limits

- Original workflow v1 blocked after Groq's reviewer returned HTTP400. Both authors' files were preserved; no false approval was reported.
- One operator review-setup turn was cancelled by closing its browser during foreground work. This was a setup mistake, not a missing permission or product defect. Subsequent foreground turns were left open until complete.
- Qwen's display polish in v3 timed out after saving edits. The lead independently inspected those edits, found formatter defects and created linked v4 without another user prompt. It preserved blocked history and the original four-write limit.
- Cohere approved v4 incorrectly. Independent executed checks reproduce five failures in that accepted version (tiny values, signs and large integer zeros). The accepted record is retained in `calculator-accepted-v4`, with failing logs and counterexamples. Approval alone is not a correctness oracle.
- After the operator explicitly switched the final repair to Codex6.1 Sol, Sol made one localized replacement using standard number formatting. Cohere's next review call returned HTTP400, so v5 remained blocked despite the correct saved repair.
- A new read-only v6 continuation carried the saved Sol output and exact current JS. Gemini independently approved that JS, which it did not author. Gemini's earlier HTML/CSS authorship is explicitly excluded from this new review scope; unchanged UI files retain their earlier static review and operator UI evidence. This is component-scoped approval, not a fresh whole-product independent approval.

There were five workflow creates and normal Run requests: three blocked and two accepted. One accepted intermediate formatter was wrong and is not the delivered result. Six user messages include setup, the implementation request and four follow-ups (one cancelled). Thus this is not claimed as a one-prompt, fully unattended completion. All eight copy writes were made by AR through three exact UI grants; the operator's oracle and selection of the final repair/reviewer are disclosed.

## Small harness fix

HTTP400 now follows an explicitly authorized backup instead of stopping provider recovery. It is fallback-only: the same rejected route is not retried. Existing terminal receipts, settled-effect checks, owner/privacy/context limits, reviewer independence, completed-peer reuse and deadline/round limits are unchanged. No provider name heuristics or response-body parsing were added.

The durable HTTP400 workflow case fails before the change. On the final production bytes, the targeted selection had 56 passes and one obsolete classification expectation failure. That expectation was corrected; all eight classification cases then pass, including unknown418 still refusing recovery. Six overlap the prior passing selection: 58 distinct final cases are covered across runs, not one 58-case run. The changed terminal-refusal test passes lint. Unchanged UI/catalog/engine suites were not rerun. Only recovery source (two lines) and two test files changed, with originals, predecessor receipts and unchanged line endings verified. Policy, catalog, permissions, API documents and pyproject.toml are unchanged.

The live source server started before this narrow recovery fix and was not hot-patched. Final-source durable tests qualify the new HTTP400 behavior; the live HTTP400 failures demonstrate the earlier behavior.

## Dynamic routing and resources

The existing managed stock CUDA Qwen27B load was admitted normally and reported two actual 32K slots. Its 64K aggregate setting was not treated as 64K per worker. Hosted routes retained separate configured contexts and explicit free/trial labels; labels do not assert balances or guaranteed quota. Primary/backup model identity checks and previews remained in use. No paid API fallback or Astra was used; existing Codex CLI allowance was consumed. Qwen was unloaded as soon as the final work moved to CLI, before completion of the remaining hosted review.

The prior C1231 timeout/malformed/quota/all-unavailable/cooldown-return qualifications were reused rather than repeated. This run adds a harder actual implementation, a live bad-review counterexample, accepted-history correction and component-scoped review. It does not qualify every hosted model, permanent quota recovery, two-active-local-call throughput, fresh-machine sign-in, installed/native delivery or other operating systems. This test granted no in-workflow test commands: JavaScript execution and UI checks were operator qualification, not model-run tests. A future JS test-runner integration is a separate product enhancement, not silently claimed here.

## Evidence and cleanup

Packet: `artifacts/maintenance/free-local-calculator-20261017/`. Read `SELF-AUDIT.json`, `saved-run-audit.json`, final/counterexample test results, `source-changes.json`, `CLEANUP.json` and the evidence manifest. All 58 streams/956 events verify, all 390 content-addressed artifacts re-hash, and all 27 broker workloads are released. Final review output is `f80e16b410434ce0a0461d1e46ce15688a8b9bd31ac01c362c0e9f05471c25d4`.

Seven AR-governed visible browser sessions closed cleanly; both static servers and the source UI closed, Qwen is stopped/unpublished with zero contained processes, the 3090 returned to 0MiB, temporary Linux state/auth copies and current task's four Windows caches were removed, and the model disk was unbound/detached. Only the owned app distro was terminated; no global WSL shutdown was used. Older C1230 cache residue was not part of this cleanup. No app build, engine install or model download occurred. Normal installed user settings and credentials were not used as writable test state. Current source is ready for later delivery; no installed app update is claimed.
