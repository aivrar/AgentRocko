# ADR 0028: Frontend-neutral application services and capability catalog

Date: 2026-08-28

Status: accepted and qualified in source and isolated wheel; public authenticated
transport and portable rebuild deferred

## Context

Agent Rocko must become one coherent product rather than four donor servers
hidden behind a page router. Independent applications must be able to use its
harness, model, creator, project, artifact, component, resource, observability,
and shutdown capabilities without going through Rocko chat or a future GUI.
Trusted in-process callers and public transports also cannot be allowed to grow
different authorization, bounds, availability, or error semantics.

The existing code already has authoritative listener, component, H1 routing,
H2 resource, H3 operation, artifact, project, and logging state. A new service
layer must compose those owners without turning catalog declarations into a
second source of runtime truth.

## Decision

`ApplicationServiceRegistry` is the frontend-neutral invocation boundary. A
strict packaged catalog declares 29 versioned product capabilities across:

- artifacts and capability discovery;
- optional components and ComfyUI;
- harness chat/operations and logs;
- model inference/management;
- observability, Omni, operations, and resources;
- settings and whole-product health/shutdown;
- TTS synthesis/transcription/management; and
- VME project/timeline/render work.

Every definition declares stable routes, required scopes, allowed execution
boundaries, immediate/job/streaming modes, public policy, request/response
limits, and cancellation/idempotency/dry-run behavior. The catalog remains
useful when optional engines are absent.

Definitions contain no mutable availability boolean. Concrete bindings supply
both a handler and a dynamic status projection from the existing owner. Status
separates availability, lifecycle state, evidence confidence, request
acceptance, exact build/instances, observation/expiry, and partial evidence.
Missing, invalid, mismatched, throwing, or stale status providers fail closed.

`build_application_service_registry` declares the complete catalog, accepts
only explicit unique bindings, owns safe discovery, and freezes composition by
default. There is no reflection wiring, task-string guessing, implicit plugin
loading, subprocess escape, server socket, scheduler, persistence layer, or
second lifecycle authority.

`invoke` is shared by internal and transport callers. Before a handler receives
an immutable JSON value it enforces exact capability identity, availability,
remote policy, authentication, required scopes, cancellation, deadline, JSON
validity, and configured size. Results and safe errors use one bounded outcome
shape. Unknown exceptions do not expose detail. The audit projection records
identity, transport, outcome, error code, and duration without request or result
contents.

Authenticated discovery may describe remote-enabled installable capabilities
even when the principal cannot invoke them. Each entry separately reports
`authorized`; private listener addresses, credentials, capsule state, and
project contents are never included. This separation is required so clients
can understand optional installation choices without gaining an invocation
grant.

## Qualification

The focused application-service/import/packaging gate passed 31 tests in 9.57
seconds. The complete source suite passed 1,571 tests with six expected skips
in 186.65 seconds. Ruff is clean across `src`, `tests`, `agent_rocko`, and
`packaging`; Python compilation and all 110 active JSON files pass. The Draft
2020-12 catalog schema validates the packaged 29-capability catalog.

Fresh wheel
`build/wheel-application-services-20260828-1903/agent_rocko-0.1.0-py3-none-any.whl`
is 825,659 bytes with SHA-256
`6D1D3BFE2CF13949B6E216C3F8003C8BCD62B1E20D366C146EEDC56B50374616`.
It passed an isolated direct target install with no venv; the installed package
resolved its packaged catalog and built all 29 definitions. Canonical evidence
is `docs/qualification/2026-08-28-application-services.json`.

No visual UI, GPU, local model, provider credential, remote bind, new public
port, second Python, venv, donor mutation, scheduler, or portable-rootfs rebuild
was used.

## Consequences

The product now has one typed vocabulary on which HTTP, WebSocket, CLI, MCP,
ACP, automation, and the future GUI can converge. It is not yet a claim that all
29 services are runtime-bound or remotely published. Those bindings must be
added as their existing authorities are integrated; absent ones remain
explicitly unavailable.

The next bounded pre-UI area is the authenticated versioned remote ingress. It
will project this same registry, add scoped/revocable client identity, bind/TLS
policy, quotas/rate limits, replay/deadline/body/connection bounds, streaming,
and compatibility namespaces. It must not fork service behavior or expose a
private worker address.
