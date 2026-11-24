---
name: safety-boundary-audit
description: Audit code or a planned change for permission, authentication, credential, filesystem, process, cancellation, concurrency, data-preservation, and destructive-action boundaries. Use for security reviewers, runtime/process management, writable agents, installers/updaters, cleanup, external APIs, or changes that can mutate user or operator state.
---

# Safety Boundary Audit

Inspect the assigned boundary without mutating it.

1. Enumerate actors, trusted inputs, credentials, writable roots, processes, network destinations, and durable state touched by the slice.
2. Trace authorization and validation before every mutation. Check path resolution, symlinks/reparse points, command construction, secret redaction, SSRF, cancellation, timeout, retry, idempotency, and concurrent ownership.
3. Verify failure behavior preserves user data and reports partial or indeterminate outcomes honestly. Confirm retries cannot duplicate a mutation and cleanup cannot target broad or unresolved paths.
4. Check that logs, receipts, UI messages, and exceptions reveal enough evidence without leaking credentials or private content.
5. Classify findings as required, regression, recommended, or optional. Cite exact evidence and propose the smallest bounded repair and focused verification.

Do not perform destructive probes, weaken guards for test convenience, or infer safety from a successful happy path.
