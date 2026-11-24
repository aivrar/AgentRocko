# C1052: bounded CLI failure timing

Failed Codex/Grok calls now retain elapsed runner time, first captured stdout time, selected protocol-event counts and an observed turn-start-to-terminal interval. The data comes from monotonic timestamps already captured by the process runner. This adds no model call, retry, routing change or raw output retention.

The timing projection examines at most32 stdout lines and16KiB, independently of the existing bounded label extraction. Both fit within the existing4096-byte diagnostic ceiling. Counts apply only to inspected captured stdout, not hidden provider activity or reconnect attempts. Missing, reversed, invalid, multiple or truncated turn boundaries yield a null interval. No wall-clock subtraction or arbitrary message/status parsing is used. The execution duration includes runner startup and cleanup; it is not a measurement of server inference alone.

The same request/provider/caller correlation is retained on nonzero exits, successful exits with rejected responses and early terminal failures. Optional diagnostic errors still cannot replace the original provider error. Generic error records retain their existing nonterminal behavior; permissions, cancellation and cleanup are unchanged. Claude SDK behavior is unchanged when timestamp arguments are absent.

## Verification

Packet: `artifacts/maintenance/harness-cli-failure-timing-20261013/`.

-90 final targeted tests pass in3.04seconds, including existing privacy, bounded parsing, failure preservation and caller isolation checks. New cases exercise both adapters at all three failure boundaries, incomplete/ambiguous/invalid timing, noisy/oversized captures and the combined byte ceiling.
- The initial new-file run had18 failures before telemetry existed. One assertion also assumed Codex and Grok classify the same malformed response identically; that test expectation was corrected to their existing behavior. The intermediate88-pass/one-failure log and final90-pass log are retained.
- F lint passes; unchanged lines retain their exact endings and pyproject.toml is unchanged. No model, app, browser, credential, build or installation activity was needed for this slice.

Original R15 delivery remains failed with unknown cause. Historical timestamps were not retained in its diagnostic receipt, so this change cannot retrospectively establish its timing or cause. It improves the next failure's evidence without manufacturing an explanation or changing fallback policy.

Next: the remaining controlled serial/parallel local-worker comparison, using a fixed small source-inspection task and the same loaded two-slot profile. That is an operator-planned concurrency qualification, not evidence that a lead planned the benchmark autonomously.
