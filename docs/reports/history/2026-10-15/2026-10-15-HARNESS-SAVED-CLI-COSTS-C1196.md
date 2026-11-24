# C1196: saved CLI cache and response timing

All 15 Sol 6.1 calls from C1193 join by exact request ID to 30 existing operation-log observations: one cache record and one response observation per call. The source log's 30,975,544 bytes and SHA-256 exactly match C1193's saved identity before and after extraction. No app, CLI, model or test was run.

The records report 381,797 input tokens, 12,288 cached input tokens (3.218%), 4,527 output tokens and 998 reasoning-output tokens. Three calls each report 4,096 cached input tokens. These are provider-reported counters, not a hidden prompt/token trace or proof of a particular cache boundary.

The 15 CLI calls sum to 201.469 seconds. Completed-agent-message observations sum to 187.459 seconds; the intervals from those observations to process completion sum to 14.010 seconds, approximately 0.83–1.22 seconds per call. This interval is not process startup time, first-token latency or automatically removable overhead. Flat reasoning counters are present for this run; the earlier suggestion that those observations were missing is narrowed to their absence from the prior evidence export.

The saved audit's provider-interval union remains 342.318 of 370.576 warm task seconds. Per-call sums can overlap and are not the critical path. Local inference, CLI reasoning, orchestration round trips and avoidable review of noncompliant output all matter; optimizing just the local decoder would not eliminate the other costs.

Source inspection confirms CLI payloads are serialized with sorted JSON keys, placing tool definitions after ordered messages. A new versioned prompt layout could improve stable-prefix reuse, but these counters do not establish the provider's hidden cache boundary or quantify a benefit. No prompt-format change, tool freezing, effort reduction or timeout increase follows from this observation alone.

Self-audit: each observation's input/output counters and process latency agree with its saved model result; each source record is unique; raw matching log lines, line hashes, source identity and request joins are retained. C1193 remains unchanged and formally blocked. No ratings or causal performance claims increased.

Next bounded compatibility check: inspect the exact bound GGUF metadata/tensor names and qualified runtime identity for its already exposed MTP option. No model load until compatibility is established. The runtime's current public MTP control uses three draft tokens; a two-token setting is not an existing supported knob.

Evidence: `artifacts/maintenance/harness-saved-cli-cost-attribution-20261015/manifest.json`, `request-joins.json`, `summary.json`, and `matched-log-lines.jsonl`.
