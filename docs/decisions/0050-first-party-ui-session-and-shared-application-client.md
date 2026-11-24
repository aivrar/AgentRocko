# ADR 0050: First-party UI session and shared application client

Date: 2026-08-29

Status: accepted and source-implemented; product state is subsequently supplied
by ADR 0051; Settings, Canvas, and specialist donor mounts remain pending

## Context

The AR shell must invoke the same typed application-service registry used by
direct and authorized remote clients. A reusable bearer credential or shutdown
secret cannot be embedded in HTML, JavaScript, DOM metadata, browser storage,
or query strings. A separate browser-only API implementation would create a
second authority and allow UI behavior to drift from the public product API.

The boundary must remain local-first and lean: one listener on port 10190, no
new daemon, no frontend runtime, no additional Python, and no default venv. It
must also bound sessions, replay history, request rate, body bytes,
concurrency, deadlines, and shutdown cleanup.

## Decision

1. The loopback shell obtains an opaque first-party session through
   `GET /api/ui/session`. The browser receives a host-only `HttpOnly`,
   `SameSite=Strict`, `/api/ui` cookie and a separate CSRF value in the bounded
   JSON response. The raw cookie credential is never returned to JavaScript.
2. JavaScript keeps the CSRF/session description only in the module instance.
   It is not written to the DOM, local storage, session storage, a URL, or a
   log. The old `/api/shutdown` page-token route and HTML metadata token are
   removed.
3. First-party calls use `/api/ui/v1/...`, which is only a transport prefix.
   Requests are translated to canonical `/api/v1/...` application-service
   paths and invoke the same `ApplicationServiceRegistry`, capability schemas,
   principals, result envelopes, streaming events, cancellation, and shutdown
   authority as direct and remote callers.
4. Initial UI authority is explicit and least-privileged:
   `capabilities:read`, `system:read`, and `system:shutdown`. Artifact/native
   media delivery is implemented at the shared boundary but is not activated
   for the production UI until the Media slice deliberately grants
   `artifacts:read`.
5. Admission requires loopback transport, an exact allowed Host, same-origin
   Fetch Metadata, a first-party marker, no conflicting `Authorization`, and a
   valid session plus CSRF on every application-service request. Unsafe methods
   additionally require an exact same-origin `Origin`. Duplicate security
   headers fail closed.
6. Native browser media requests are separately admitted only for GET and the
   expected `audio`, `image`, or `video` Fetch destination. Marker-bearing
   range requests use the ordinary session/CSRF path. Invalid marker values do
   not silently downgrade to native mode. Markerless native media has an
   explicit 15-minute timeout, still clamped by the session's earlier absolute
   expiry. Verification and range I/O observe cooperative cancellation. A full
   SHA-256 verification is currently performed for every delivery request,
   including every Range request; safe cross-request verification caching or
   another bounded integrity design is therefore a Media activation and
   performance gate.
7. Sessions are in-memory, restart-revoked authorities. The default ceilings
   are 32 sessions, 8 concurrent requests per session, 240 requests and 64 MiB
   admitted body bytes per 60-second window, a 30-minute idle lifetime, an
   8-hour absolute lifetime, and bounded bootstrap/resume/replay records.
   Reused request IDs must match method, path, query, and body fingerprints;
   unexpired replay entries are never evicted merely to admit more work. Each
   expired session emits a payload-free audit event that identifies `idle` or
   `absolute` expiry, and every admission deadline is clamped to the session's
   absolute expiry so active work cannot extend its maximum lifetime.
8. Every admitted call owns a cancellation event. Session expiry, explicit
   revocation, whole-product shutdown, listener close, client timeout, or
   disconnect propagates cancellation. Server close revokes every session and
   closes active sockets.
9. `FirstPartyApplicationClient` is the one browser application-service
   client. It enforces bounded request/response bodies, exact content length,
   strict UTF-8/JSON/envelopes, per-call deadlines, a maximum of eight active
   fetches, abort propagation, and safe GET-only reauthentication. Mutations
   are never automatically replayed after an authorization failure. Browser
   path normalization rejects fragments, literal C0 controls, and paths larger
   than 4,096 UTF-8 bytes before any fetch begins.
10. First-party admission, rejection, expiry, and revocation events enter the
    comprehensive payload-free operation debug log under a distinct UI-session
    component. Request/session correlation is retained without logging
    cookies, CSRF, bodies, media bytes, or credentials.
11. Transitional legacy loopback routes remain compatibility surfaces, not a
    second browser authority. They require a directly observed loopback peer,
    the exact allowed Host, and, when supplied, only `same-origin` or `none`
    Fetch-Site plus the exact same-origin Origin. Duplicate security headers
    and any `Transfer-Encoding` fail closed. Unsafe calls also require
    `X-Agent-Rocko-Legacy-Request: 1`, and selected JSON mutations require an
    `application/json` media type. The marker is nonsecret anti-CSRF
    compatibility posture, not authentication. TTS compatibility prefixes
    match only at path-segment boundaries. Every legacy route remains slated
    for canonical v1 migration and retirement.
12. `ProductArtifactStore` rolls failed imports back without leaving unindexed
    CAS blobs or deleting a blob already referenced by a committed row.
    Durable tombstones allow a later exact delete retry to finish blob cleanup
    after an unlink failure, and full verification plus range transfer accept
    cooperative cancellation.

## Consequences

The shell can now call health and whole-product Stop through the real typed
application-service registry without carrying a reusable remote secret. Remote
bearer/TLS ingress remains independent and fully available to external apps.
The UI path adds no public port or parallel business API.

The first-party session is intentionally ephemeral. Durable user preferences,
Canvas documents, product/job projections, and orchestrator workspaces need
their own server authorities; they must not be hidden inside the session.

Native Media remains deliberately dormant because the initial UI scopes do not
include `artifacts:read`. The implemented transport is not an activation claim,
and its per-request full-file verification cost must be resolved with a safe,
bounded integrity design before Media performance qualification.

No donor UI was mounted by this decision. The next dependency order is:

1. enumerate current product/job providers;
2. compose one generation-aware product-state projection and bounded shared
   event/cursor stream;
3. replace shell polling with one disposable browser product-state client;
4. implement durable scoped Settings;
5. implement durable Canvas and the keyed workspace registry.

The source and protocol tests cover the session, transport, cancellation,
shutdown, native media boundary, artifact integrity, packaging qualifiers, and
client syntax. A real desktop/mobile browser review remains a separate visual
and interaction gate; its unavailable host attachment does not substitute for
or invalidate the deterministic protocol tests.

## Superseding note

ADR 0051 completed the bounded read-only product-state authority and
deliberately added `product-state:read` to the first-party scope set. The
current four scopes are `capabilities:read`, `product-state:read`,
`system:read`, and `system:shutdown`. The browser `ProductStateClient`, durable
Settings, durable Canvas, and donor mounts remain later operations; this note
does not grant `artifacts:read` or broaden any other browser authority.
