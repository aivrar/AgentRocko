# Agent Rocko first-party UI session and shared client report

Date: 2026-08-29

## Outcome

The AR shell now reaches canonical application services through a secure,
bounded first-party browser session. Health and whole-product Stop no longer
use a page-injected secret or a legacy screen-specific endpoint. Direct callers
and independently authorized remote applications retain the same service
registry and public `/api/v1` surface.

This is prerequisite UI foundation work. No TQ, Omni, TTS, Linux VME, or shadow
dashboard UI control was mounted. No GPU/model operation ran, no portable image
was rebuilt, and no Python, venv, daemon, public port, frontend framework, or
runtime package manager was added.

## Implemented boundary

- `src/agent_rocko/first_party_ui.py` owns the ephemeral first-party session,
  least-privileged principal, admission rules, replay/rate/body/concurrency
  ceilings, active cancellation, native media admission, and payload-free audit
  events.
- `src/agent_rocko/ui/application-client.js` is the one browser client for
  canonical application services. It bootstraps the session, retains CSRF only
  in module memory, validates bounded responses, enforces deadlines and at most
  eight active requests, and retries only a safe GET once after session expiry.
- `src/agent_rocko/served_ui.py` composes the shell, first-party session, remote
  ingress, and one `ApplicationServiceRegistry` on the existing listener. It
  revokes sessions and closes active sockets during server shutdown.
- `src/agent_rocko/application_service_http.py` exposes the existing canonical
  payload/response translation so first-party and remote adapters do not fork
  result semantics.
- `src/agent_rocko/first_party_ui_probe.py` gives Linux qualification scripts a
  bounded CookieJar client. Qualifiers no longer scrape a secret from HTML.
- `contracts/product/first-party-ui-session.schema.json` records the bounded
  JavaScript-safe session response.
- `src/agent_rocko/product_artifacts.py` and the served transport now verify an
  artifact once per delivery request before streaming an authorized range,
  recheck the manifest and file boundary, and report exact native response
  outcomes. Failed imports clean up only newly installed unindexed CAS blobs,
  durable tombstones let exact retries finish a failed blob unlink, and full
  verification plus range I/O are cooperatively cancellable.
- `src/agent_rocko/cli.py` writes first-party admission, rejection, expiry, and
  revocation evidence to the comprehensive operation debug log under a distinct
  `ui.first_party_session` component without request bodies or credentials.

## Security and authority contract

The browser receives a 256-bit opaque host-only cookie with `HttpOnly`,
`SameSite=Strict`, and `Path=/api/ui`. Only its SHA-256 digest is retained by
the session authority. The separate HMAC-derived CSRF value is returned in the
bounded bootstrap response and retained only by the application-client module.

Ordinary UI service requests require:

- loopback transport and an exact allowed Host;
- `Sec-Fetch-Site: same-origin` and the exact first-party marker;
- no conflicting remote `Authorization` credential;
- the session cookie, CSRF value, unique request ID, and bounded deadline;
- exact same-origin `Origin` for unsafe methods;
- one value for every security-sensitive header.

The browser client also rejects application-service paths containing a `#`
fragment or literal C0 control, and measures the 4,096-byte path ceiling in
UTF-8 rather than JavaScript code units.

The remaining legacy loopback routes are transitional compatibility surfaces.
They require a directly observed loopback peer and the exact allowed Host.
When Fetch-Site or Origin is present, Fetch-Site must be exactly `same-origin`
or `none` and Origin must exactly match the served origin. Duplicate security
headers and any `Transfer-Encoding` fail closed. Unsafe compatibility calls
require `X-Agent-Rocko-Legacy-Request: 1`; selected JSON mutations additionally
require an `application/json` media type. This marker is a nonsecret anti-CSRF
compatibility posture, not an authentication credential. TTS compatibility
prefixes match only at path-segment boundaries. All legacy routes remain
scheduled for canonical v1 migration and retirement.

The current production UI scopes are exactly `capabilities:read`,
`product-state:read`, `system:read`, and `system:shutdown`. The product-state
scope was added only after its bounded read-only authority and provider privacy
contracts qualified. `artifacts:read` is deliberately absent.
The shared native image/audio/video and range response path is implemented but
will not become active for the production UI until the Media slice grants and
qualifies that authority. Markerless native Media has an explicit 15-minute
timeout, subject to an earlier session absolute expiry. Verification and range
I/O observe cooperative cancellation. Full SHA-256 verification still runs for
every delivery request, including every Range request, so safe cross-request
verification caching or another bounded integrity design remains a Media
activation and performance gate.

The retired AR route `/api/shutdown`, shutdown header, page metadata token, and
DOM/client token handling have been removed. The similarly named route inside
the private TTS worker remains because it is a separate loopback worker
lifecycle protocol, not public AR ingress.

## Resource and lifecycle limits

Default authority bounds are explicit:

| Boundary | Ceiling |
| --- | ---: |
| Live sessions | 32 |
| Concurrent admitted requests per session | 8 |
| Requests per 60-second session window | 240 |
| Admitted body bytes per 60-second session window | 64 MiB |
| Bootstrap requests per authority window | 240 |
| Session resumes per session window | 60 |
| Idle lifetime | 30 minutes |
| Absolute lifetime | 8 hours |
| Maximum request deadline | 15 minutes |
| Markerless native Media timeout | 15 minutes, clamped by absolute session expiry |
| Retained replay records | 2,400 |

Replay fingerprints cover method, path, query, and body. Unexpired records are
not evicted to admit more work. An active request ID cannot be reused or lose
its cancellation handle when replay history ages out.

Every admitted request or stream owns a cancellation event. Timeout,
disconnect, expiry, explicit revocation, whole-product Stop, and listener close
propagate cancellation. Shutdown is scheduled after the canonical cleanup
response is produced even if the response pipe breaks, so a disconnected page
cannot leave product ingress running after successful cleanup.

Session expiry now emits a payload-free `ui.session.expired` audit event with
an `idle` or `absolute` reason. Each admission deadline is the earlier of the
requested timeout and the session's absolute expiry, so active work cannot
outlive the maximum session lifetime.

## Audit findings closed

The post-implementation adversarial review identified and the source now closes
the following concrete defects:

- active stream cancellation could be overwritten after replay eviction;
- query data was missing from request-ID replay fingerprints;
- replay capacity did not match the configured request window;
- bootstrap and session-resume traffic were not rate bounded;
- duplicate Fetch Mode/Destination headers were not rejected;
- several pre-adapter and malformed-cookie rejections escaped audit evidence;
- native delivery could not report actual 206/304/404/416/failure outcomes;
- an invalid marker could accidentally select native mode;
- artifact integrity failure before headers could close without safe JSON;
- artifact delivery hashed the complete file twice;
- whole-product session revocation did not initially cancel active streams;
- session expiry lacked a reasoned audit event and request deadlines could
  extend beyond the absolute session lifetime;
- browser path validation counted code units and admitted fragments and C0
  controls;
- transitional legacy mutations lacked a uniform loopback/Host/Fetch
  Metadata/Origin/marker posture, JSON mutation checks, and fail-closed
  duplicate-header and transfer-encoding handling;
- TTS compatibility prefix matching was not constrained to path-segment
  boundaries;
- failed artifact imports could leave unindexed CAS blobs, delete retry could
  strand a tombstoned blob after unlink failure, and verification/range I/O did
  not consistently observe cancellation.

## Verification

Focused verification on the current shared tree covers:

- first-party session, served UI, artifact boundary, portable-contract, and
  CLI-composition suites;
- Ruff over 16 touched production/test/qualification Python files;
- Python byte compilation over the same 16 files;
- JavaScript syntax checks for `application-client.js` and `app.js`.

The tests cover session secrecy and schema, principal/scope restriction,
Host/Origin/Fetch Metadata/CSRF/duplicate-header failures, credential conflict,
request replay and capacity, bootstrap/resume/request/concurrency bounds,
reasoned expiry, absolute deadline clamping, revocation, disconnect and stream
cancellation, compatibility-route anti-CSRF guards and TTS segment boundaries,
canonical health and shutdown, cleanup failure, native media and Range
behavior, failed-import and tombstone recovery, cancellable artifact I/O, exact
artifact hashing, packaging, and audit composition.

A local source listener was also started for a real browser interaction check
and then stopped without touching a model or GPU. The available browser-control
host rejected its own bundled connection module before it could attach to the
page. Therefore no visual/interactive browser claim is made from that attempt;
desktop/mobile, keyboard, focus, cookie, Fetch Metadata, and resource-lifetime
qualification remain a later browser gate. This host-tooling failure does not
replace or invalidate the deterministic HTTP/session tests.

## Remaining pre-donor sequence

Read-only audits of the current shell and backend established this order:

1. Enumerate every current product-state and asynchronous job provider.
2. Compose one `ProductStateProjectionAuthority` with a generation-aware
   snapshot, bounded ring/cursor stream, deterministic resync, and common job
   projection. The current repository `/api/state` slice and ten-second product
   polling are transitional, not the final plane.
3. Add one browser `ProductStateClient` with selector subscriptions, one shared
   stream, one bounded fallback poller, hidden-view suspension, and complete
   disposal/leak tests.
4. Implement durable scoped Settings in a bounded revisioned SQLite authority
   with provenance, optimistic conflicts, idempotency, search, and explicit
   migration of local Welcome/appearance preferences.
5. Implement durable Canvas in a separate bounded revisioned SQLite authority
   keyed by capsule and optional session/operation/project. Store references and
   presentation state only; coalesce interaction and never persist pointer
   movement as individual writes.
6. Add the bounded keyed orchestrator workspace client. Only then begin the
   first specialist donor control transfer under the exact migration ledger.

This sequence preserves one owner for each piece of state and prevents donor
pollers, caches, job flags, and mutable controllers from multiplying inside the
new shell.

## Superseding product-state status, 2026-08-29

Items 1 and 2 of the preceding research sequence are now complete in current
source. `product.state` uses the same registry and first-party session boundary
as every other application service. Its direct/HTTP/SSE contract provides
bounded operation and artifact pages plus eight explicit supplemental domains,
with independent provider watermarks and `cross_provider_atomic=false`.
Streaming is deliberately one finite replacement snapshot; no aggregate
durable event log or total cursor is claimed.

The browser client in item 3 is still pending. The existing shell has not been
rewritten to consume this state plane, no donor controller was mounted, and no
new browser subscription/poller exists. The next UI operation must be announced
to the user before implementing that disposable `ProductStateClient`.
Durable scoped Settings, per-capsule Canvas, and keyed workspace lifecycle then
remain in the stated order.

Backend-focused evidence for the new projection is recorded in
`docs/reports/harness/2026-08-29-AR-PRODUCT-STATE-FOUNDATION-IMPLEMENTATION-REPORT.md` and ADR 0051.
The promoted portable remains intentionally older than this source checkpoint.
