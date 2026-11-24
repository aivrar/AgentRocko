# C1082: retain optional local-engine timing and cache observations

AR now keeps bounded numeric cache and prompt/decode timing fields reported by a managed local engine in its existing operation log. This closes the source measurement gap from shadow C142. It does not establish a speedup or explain the previous local-model failures retrospectively.

## Behavior and boundaries

- Both normal JSON and streaming responses can supply `timings.cache_n`, `prompt_n`, `predicted_n`, `prompt_ms`, `predicted_ms`, and `usage.prompt_tokens_details.cached_tokens` with its prompt count. Missing or invalid optional values remain unknown; a real zero remains zero. Arbitrary provider fields, prompts and answers are not copied into the observation.
- Streaming observations use the last present version of each field group, including a terminal usage-only event. Groups may originate from different events; this is a server report, not a synchronized hardware measurement. An invalid later group cannot silently reuse its earlier valid values.
- An observation is emitted only after a valid complete response. It is tied to request and response fingerprints plus the managed engine/build, worker generation, configuration and launch contract. It records response observation, not proof that the subsequent durable invocation receipt was saved.
- The existing operation log is best effort. Logging failure cannot fail a valid completion. Replaying a saved invocation makes no provider request and emits no second response observation.
- `ModelUsage`, `ModelExecutionResult`, their strict readers, outgoing requests and fleet admission/replay logic remain unchanged. No migration, new tool version, routing policy, cache setting or cache-affinity rule was introduced.

Current upstream [llama.cpp server documentation](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) describes these optional fields. That is not proof that every installed engine or fork returns them. A useful later live run can check availability without reloading a model solely for this measurement.

## Verification

115 targeted Python cases pass on the final source, including eight new cases using real local HTTP/SSE exchanges and the managed fleet path. They cover bounded field selection, unknown versus zero, invalid fields, stream completion, failing diagnostic sinks, independent request state and persisted log correlation across replay. Existing provider deadlines, tool validation and fleet tests are included. The initial eight-case run is a subset, not an additional total.

Targeted lint passes. Offline AST comparisons confirm all model contracts/readers and request execution before result construction are unchanged, result construction is identical, and fleet code differs only by the optional callback. Unchanged line endings and `pyproject.toml` are preserved.

Evidence: `artifacts/maintenance/harness-local-engine-observations-20261013/`, including exact originals/finals, `tests-final.txt`, `lint.txt`, `self-audit.json`, `changes.patch` and the C1082 manifest. No app build, installation, model call, browser launch or hosted endpoint was used.

## Next scope

C1080 remains a failed quality gate; it has not become an accepted concurrency comparison. Do not rerun that unchanged lane. Continue the broader harness work on concrete open gaps, retaining the distinction between source qualification, live model behavior and installed/cross-platform delivery.
