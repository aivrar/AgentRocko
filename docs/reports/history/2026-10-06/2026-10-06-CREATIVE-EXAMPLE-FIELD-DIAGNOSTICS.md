# C627: exact retry guidance for malformed example lookups

C626 made six failed example lookups with an unsupported limit field. The old message named the general contract actions but did not say which fields this action accepts. The examples branch now returns a fixed, explicit list: action, capability_id, example_id and example_action; limit/offset are unsupported. It recommends the existing exact-ID/action filters. It echoes no user-controlled field names or text.

Accepted requests, returned examples, bounds, routes, published API schemas, tool definitions, permissions and approval behavior are unchanged. Unsupported fields still return contracts.invalid_request/400; none are ignored or newly accepted. This is a diagnostic fix, not model pagination, a new discovery version or a claim that model behavior has improved live.

Both real malformed-request/retry cases fail on old source. Final source passes30 relevant example/API contract cases, including deterministic generated OpenAPI/manifest validation, plus Ruff. All unchanged source/test line bytes are exact. No repeat of successful unrelated tests, model call, download or build. Source was stopped cleanly before the edit and will restart once for the next sound-caption check.

Next: one semantic request for independent evidence of the uncertain chemistry scene in the existing finished soundtrack, without changing video or feeding tool names/measurements to Rocko. Skill qualification/promotion and broader CR01-CR10 remain open.

Evidence: artifacts/maintenance/creative-example-field-diagnostics-20261006/manifest.json.
