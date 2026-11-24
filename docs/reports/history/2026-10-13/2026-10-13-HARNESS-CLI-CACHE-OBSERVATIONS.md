# C1067: preserve Codex's reported input-cache counts

AR now retains valid `input_tokens` and `cached_input_tokens` from Codex CLI's terminal usage event in its bounded operation log. Previously it kept aggregate model usage but discarded this cache detail. Future efficiency analysis can distinguish reported cache reuse from total prompt traffic instead of assuming every reported prompt token was uncached.

The event is `native_cli.cache_usage`, correlated to the request and provider. It contains only a fixed basis label and two bounded nonnegative integer counters. Missing, malformed, overflowing or inconsistent cache counts emit no cache event; missing is unknown, not zero. Counts come only from the successful terminal event and are not copied from earlier partial/retry events. A logging failure cannot discard the model's valid answer.

This is diagnostic evidence, not a cost estimate or optimization of cache behavior. No new model call was made to manufacture a cache-hit result. No claim is made about cache savings in earlier runs whose detail was discarded. Grok, Claude and other providers retain their existing behavior; their differently shaped cache details are not guessed from Codex's format.

## Verification

53 selected cache and existing native-parser/result/cancellation cases pass on final source in2.63 seconds, with16 unrelated cases deselected. The tests use captured process responses, not CLI accounts or models. They verify valid zero/partial/full cache counts, missing/malformed values, terminal-only selection, no prompt/credential text in the log, exact unchanged model-result serialization and diagnostics failure tolerance. Lint passes.

Self-audit preserves original line endings and confines changes to the private parsed-result field, terminal Codex parsing, a bounded numeric selector and best-effort logging after normal result validation. ModelUsage and ModelExecutionResult formats are unchanged. Provider commands, prompts, limits, routing, permissions, cancellation and retry policy are unchanged. No catalog or routing-version bump is needed because no model-visible tool or prompt changes.

Evidence: `artifacts/maintenance/harness-cli-cache-observation-20261013/`. No app build, installation, activation or broad test rerun.
