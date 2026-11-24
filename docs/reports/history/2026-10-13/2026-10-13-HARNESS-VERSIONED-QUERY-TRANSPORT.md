# C1087: larger workflow previews reach the existing service checks

C1086 exposed a real transport mismatch: the HTTP service adapter permits a separate bounded query, but the outer server and qualification client counted that query against the 4,096-byte path limit. Supplying a few complete source files in a planning preview therefore failed before authorization or preview validation.

The outer server now bounds path and query separately for `/api/ui/v1/` and `/api/v1/`. The qualification client applies the same separation, including the full prefixed path. No workflow, provider, routing, tool-catalog or permission behavior changed.

## Boundaries retained

- Path: 4,096 UTF-8 bytes.
- Versioned-service query: the existing 64 KiB bound; the standard HTTP request-line ceiling can still reject a request slightly below that query size once method/path/protocol overhead is added.
- Legacy and non-versioned targets: the old combined 4,096-byte limit.
- Cookie, CSRF, bearer authentication, scopes, body limits and service validation: unchanged.

This is not an unlimited-plan feature or a new POST preview API. Model-mediated planning already uses the service directly; this corrects the HTTP path to that service.

## Verification and self-audit

Two meaningful regression cases fail on the old code: the qualification client rejects the legitimate long preview locally, and the server returns 414 before its normal CSRF check. The corrected live-loopback tests preserve the exact larger workload, reject missing CSRF and remote credentials, and retain overlong path/query and legacy limits across all five supported HTTP methods.

**120 distinct targeted cases pass on the applicable final files:** 110 existing ingress/service/session cases and 10 new query cases. This is a union, not the sum of repeated runs. Lint passes. Unchanged source lines retain their exact endings. No app build, model run, installed-app launch or UI change was needed.

The initial new-test import typo and Windows test-ID overflow are retained in the evidence. The latter prevented one case and contaminated the following setup; shortening the display IDs fixed the runner issue. All affected cases were rerun. Other successful unchanged cases were not rerun. PowerShell's original UTF-16 logs are preserved alongside explicitly derived UTF-8 copies and their hashes.

Files: `src/agent_rocko/served_ui.py`, `src/agent_rocko/first_party_ui_probe.py`, `tests/foundation/test_versioned_query_transport.py`.

Packet: `artifacts/maintenance/harness-versioned-query-transport-20261013/`. Start with `changes.json`, `self-audit.json`, `before-actual-tests.utf8.log`, `final-tests.utf8.log`, `final-focused-tests.log`, and `final-query-tests.log`.

C1086's failed preview and parallel result remain unchanged. This correction removes the transport barrier; it does not turn the earlier failed model answer into a pass. The broader harness objective remains active, with quality and review cost still limiting useful throughput.

Automatic approval review rejected removal of the exact C1087 temporary test directories as "blocked by policy", without a detailed reason. No deletion was executed or retried. They remain inventoried in `scratch-cleanup-blocked.json`; they contain test scratch, not a running app or model.
