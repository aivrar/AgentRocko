---
name: api-contract-review
description: Trace an API change or defect across its public route, request and response schema, authentication, implementation, callers, error semantics, persistence, UI consumers, and tests. Use for endpoint additions, API integration work, client/server mismatches, compatibility reviews, or claims that an API surface is complete.
---

# API Contract Review

Review or implement only the assigned API slice.

1. Identify the authoritative public route and every accepted request form. Record defaults, bounds, authentication, permissions, idempotency, cancellation, and error status/type behavior.
2. Trace the route through validation, handler, service, persistence, and external transport. Then trace every in-scope caller, profile/tool wrapper, UI control, and saved preset that constructs or consumes it.
3. Compare field names, types, units, optionality, context/capacity semantics, and stale-state cleanup at each boundary. Treat source comments and generated docs as non-authoritative when runtime code or tests disagree.
4. Inspect focused positive, negative, compatibility, and round-trip tests. Add or recommend the smallest missing deterministic contract tests; do not substitute an unbounded full-suite run.
5. Return a compact matrix of contract element, producer, consumers, verification, and unresolved discrepancy. For implementation work, change only owned paths and report exact observed verification.

When the authoritative implementation is outside the managed workspace, use a
bounded source excerpt or immutable reference packet supplied by the parent.
Require the same packet for every independent reviewer. Do not traverse outside
the granted workspace, and report the comparison as unavailable when no such
evidence was supplied.

Do not invent endpoints, silently broaden permissions, expose credentials, or declare completeness from route enumeration alone.
