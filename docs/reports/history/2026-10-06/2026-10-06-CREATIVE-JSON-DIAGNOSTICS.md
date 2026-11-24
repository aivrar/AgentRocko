# Creative JSON diagnostic boundary (C546)

The refused C545 preview had an extra brace. The existing strict parser now returns its fixed
diagnostic and exact line/column/zero-based character position, without echoing input content.
Nothing is repaired, executed or retried automatically. Object/finite-JSON and service-size checks,
permissions, approvals, turn budgets, tool definitions and saved routing policy stay unchanged.
This small improvement reaches generic application calls; it does not establish that Rocko will
correct a malformed call or finish the requested product.

## Verification and self-audit

Six regression cases (read and effectful services, extra trailing data, missing value, incomplete
object) fail before the change and pass after it. The final 42-test mediated-application file passes;
its existing dispatch/status/scope tests and three new object/nonfinite refusals pass as well.
Ruff is clean. AST and byte comparison confirm unchanged lines preserve their original endings.
Only the decoder's error branch changes; service dispatch is never reached for invalid input.
No API regeneration, catalog/policy bump, model call, build or installation is required for this fix.

The shadow auditor also found that the operator helper lost the receipt of a successful first
action if the second timed out. The helper now retains its completed results, failing zero-based
item index and elapsed seconds, and stops before subsequent actions. An isolated AST-extracted
function check proves this behavior without opening a browser. This is helper evidence, not a
confirmed Media or browser product fix. It does not replay earlier clicks.

The C545 failure remains sealed. Continue with a declared natural UI message after a clean
source-only restart; do not supply a corrected tool payload or change budgets. Narration, music
coverage, timed captions, independent review, mix quality and final playback remain open for
the three-scene story. No successful unchanged test suite was repeated.
