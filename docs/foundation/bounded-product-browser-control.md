# Bounded product browser control

Date: 2026-08-30

Status: implemented and focused-test-qualified; optional browser payload
installation remains gated by its AR component qualification.

## Outcome

Agent Rocko now owns one frontend-neutral `browser.control` application
capability. It adapts the useful, tested TQ browser-launcher and semantic-tool
ideas into the AR application-service, artifact, operation-log, and distro
shutdown authorities. It does not import TQ's global bridge registry, expose
filesystem paths, start another API listener, or create another Python
environment.

The lean base imports and launches no browser. The source tree declares
Playwright as the standard optional product dependency and exposes Camoufox
plus BrowserForge as a separate optional fallback pack. Neither extra is
installed by the lean base. The portable component is not yet locked,
payload-qualified, or installed by Agent Rocko. Runtime
availability reports a locally discoverable package plus a regular executable;
that is adapter evidence, not proof of managed product packaging. The first
real session open performs the lazy launch. A missing package/executable or
missing global H2 resource authority leaves the capability truthfully
unavailable.

## Public contract

`POST /api/v1/browser/actions` is the only new public route and uses the
existing authenticated application-service ingress on the single AR listener.
It requires `browser:control` and supports this closed action set:

- `status` reads backend and lifecycle truth plus active hard limits;
- `session.list`, `session.open`, and `session.close` manage only the caller's
  sessions;
- `navigate` applies either the public or exact-private policy;
- `snapshot` returns bounded semantic nodes and generation-scoped references;
- `interact` performs one deterministic semantic action and requires explicit
  request confirmation;
- `screenshot` writes PNG bytes directly to the immutable product artifact
  store and returns only artifact metadata.

Direct authenticated remote clients can invoke this capability through the
normal scope boundary. Model-initiated use is projected through AR's mediated
application-service tools as two fail-closed action sets. `status` and
owner-scoped `session.list` use the read projection; every other browser
action uses the approval-bearing effect projection. The generic master can see
both projections. A browser specialist with exactly the `browser.control` and
`tool.invoke` authorities plus the `browser.control` skill receives only
`application.browser.control.observe`, limited to those same two read actions.
Other specialists do not receive that tool. Recursive browser mutation remains
unavailable until durable approval pause/resume exists. The application-service
registry still enforces request size, cancellation, and deadline checks.

## Ownership, threading, and bounds

Each session is owned by the authenticated principal. Another principal
cannot list, close, or use it. Each browser and its page are created, used,
and closed on one dedicated daemon worker thread. That worker consumes a
bounded FIFO queue, which provides deterministic thread affinity without a
shared event-loop shim. Reservation and registration are atomic with respect
to distro drain, so shutdown cannot miss a session being opened.

Before that worker can start, the sole production `GlobalResourceBroker` must
admit one exact batch `tool` workload and bind its `browser_session` activity.
There is no ungoverned fallback. Each session reserves 1,000 CPU millicores,
1 GiB RAM, eight process slots, 16 MiB/s in each I/O direction, and 16 MiB/s
of network receive capacity. The current product H2 policy has no nonzero
network-send budget, so this adapter does not fabricate one. The lease lasts
for the idle TTL plus a 60-second
cleanup margin and is renewed through the same fenced authority while the
session remains active. Public session state exposes only lease ID, expiry,
and lifecycle status; fencing tokens and broker internals remain private.

| Resource | Hard bound |
|---|---:|
| Sessions per product | 8 |
| Sessions per owner | 2 |
| Work items per session queue | 16 |
| Idle session TTL | 300 seconds |
| Operation timeout | 30 seconds maximum |
| Session initialization | 30 seconds maximum |
| Session close | 5 seconds maximum |
| Semantic nodes per snapshot | 500 |
| Semantic text per snapshot | 64 KiB |
| Screenshot bytes | 25 MiB |
| Full-page screenshot pixels | 16,000,000 |
| URL bytes | 2,048 |
| Interaction text | 8 KiB |
| Concurrent bounded DNS resolver slots | 4 |

Timed-out or cancelled work closes the owning session. The owner worker also
enforces idle TTL without waiting for another request, so its H2 lease cannot
age out behind a still-live idle browser. A timed-out DNS lookup
keeps its bounded resolver slot occupied until the operating-system call
returns, preventing an unbounded thread leak. Request-side sweeping remains a
bounded cleanup retry; the global session limit keeps retained failure state
finite.

## Navigation boundary

Public navigation accepts only HTTP(S), and browser-created WebSocket requests
are checked as WS(S). Credentials in URLs are rejected. Every resolved
address for a public host must be globally routable; loopback, private,
link-local, multicast, reserved, unspecified, and otherwise non-global
addresses fail closed. Redirects and subresources are rechecked by browser
request interception. Service workers are blocked, downloads are disabled,
dialogs are dismissed, popups are closed, and no persistent browser profile is
used. Camoufox GeoIP discovery is disabled so opening an empty session cannot
make its own public-IP request, and humanized random action delays are disabled
so the closed semantic actions remain deterministic.

Private navigation is a separate `private_exact` policy. Its canonical origin
must exactly match an origin explicitly configured in
`AR_BROWSER_PRIVATE_ORIGINS`, and each navigation request must include
`confirm_private: true`. A matching host on another port is not accepted.
Malformed private-origin or backend-selection configuration blocks only
`browser.control` and is reported in availability; it does not prevent the
rest of the AR product from starting.

One hardening limit remains explicit: the current Playwright/Camoufox route
interception revalidates DNS for each observed request but does not pin the
browser's actual TCP connection to the resolved address. Therefore it narrows
SSRF exposure but is not claimed as complete DNS-rebinding-proof transport.
A future pinned proxy or browser-network authority must be qualified before
making that stronger claim.

## Semantic state and artifacts

Snapshots walk a bounded set of visible semantic and interactive elements.
They expose roles, accessible names, element kind, selected state, and limited
safe metadata. Password values are never returned; only value presence may be
reported. Frames are not traversed. Opaque references have the form
`s<generation>-n<node>` and map to per-page element keys. Navigation or any
interaction advances the generation and invalidates all earlier references.
A content hash excludes those transient references, so unchanged semantic
state has a stable digest across generations.

The deterministic interaction set is click, fill, select-option, check,
uncheck, hover, and a closed safe-key list for press. There is no arbitrary
JavaScript or selector execution in the public contract.

Screenshot bytes never cross the capability as a path. The runtime verifies
the PNG signature and size, then stores an immutable, verified
`ProductArtifactStore` artifact with content-neutral browser provenance.
Session identity stays in the lifecycle log instead of changing artifact
identity, so identical bytes deduplicate through the artifact authority.

## Logging and shutdown

Browser lifecycle events use the comprehensive AR operation debug log. Events
identify the action, owner/session coordinates, outcome, counts, and timing
without recording page text, form values, URLs with user data, or screenshot
bytes. Existing application-service audit events record the surrounding
request lifecycle.

`BrowserControlShutdownParticipant` joins the distro shutdown transaction.
Drain rejects new sessions, removes active reservations, closes every browser
on its owner worker, then confirms the H2 activity stopped, then releases the
exact fenced lease. Initialization failure, idle expiry, cancellation, request
timeout, explicit close, and shutdown all use that same replay-safe ordering.
A worker that does not stop cleanly retains its activity and lease instead of
falsely returning resources to the pool; surviving worker or lease cleanup is
reported as `DistroShutdownIncomplete`.

Stock Playwright and Camoufox do not expose a stable authoritative browser
process identity through this adapter. AR therefore does not invent PID
introspection or bind a guessed PID to H2. Thread-affine close proves the
logical cleanup path, but whole-child-tree containment is not yet qualified:
the current in-process worker does not place the Playwright driver and browser
children under an AR-owned inherited workload cgroup.

## Optional dependency truth

The source-declared `browser` extra pins BrowserForge, Camoufox, and Playwright,
but `config/product/shared-python-graph.json` has no browser group and the
browser component manifests have no exact target version or ref.
`tools.browser-control` is not installed by default, is marked expensive, and
advertises unknown download/install sizes rather than fabricated estimates.
Its component state remains `pending_ar_qualification`: the local no-network
stock-Playwright check proves this runtime adapter, not the final portable
Linux browser payload or a release-qualified shared dependency lock.

## Verification and deferred donor surface

Focused fake-driver and fake-broker tests cover exact public/private policy,
caller ownership, session capacity, H2 denial before launch, missing-H2
fail-closed truth, conservative resource coordinates, process-first activity
and lease cleanup, active lease renewal, replay-safe shutdown, cancellation cleanup, initialization
failure cleanup, thread serialization, semantic-ref generations, stable
snapshot hashes, action confirmation, stale-ref rejection, artifact-only
screenshots and deduplication, complete shutdown, unavailable-state truth, and
authenticated remote scope enforcement. A controlled local stock-Playwright
qualification opened `about:blank`, captured a semantic snapshot and artifact
screenshot under a real temporary H2 broker, and closed cleanly without
network navigation or downloads.

The final focused regression on 2026-08-30 passed 133 tests across browser
control, H2 contracts/broker behavior, application/API catalogs, optional
components, CLI composition, and portable-product contracts. Ruff passed on
the affected Python surface. The controlled qualification script also passed
against the already installed Playwright 1.58/Chromium payload; it did not
install or download anything.

TQ donor features deliberately not adapted in this bounded tranche are
multi-tab ownership, popup workflows, uploads/downloads, cookies or persistent
profiles, browser extraction/LLM-act helpers, saved snapshot files, pixel
grounding, HAR/tracing/code generation, mobile emulation, arbitrary route
blocks, arbitrary JavaScript/selectors, and Canvas/UI presentation. They are
not compatibility-stubbed or falsely advertised. Each can be added later only
with an AR-owned contract, bounds, lifecycle, approval policy, tests, and
optional-package qualification.

## Portable Linux packaging audit, 2026-08-31

The recommended standard production target is stock `playwright==1.60.0` with
only its Chromium headless-shell payload. Camoufox remains a separately
selectable fallback backend rather than a mandatory dependency. The implemented status/session/navigation/
snapshot/interaction/screenshot surface uses generic Playwright context and
page operations (`src/agent_rocko/browser_control.py:607-909`). AR disables
Camoufox GeoIP and humanized behavior (`src/agent_rocko/browser_control.py:628-640`)
so fallback selection stays deterministic. BrowserForge, Camoufox, and its
patched Firefox payload remain excluded from the standard Playwright pack and
must be qualified as their own optional pack. Full Chromium, WebKit, video,
and Xvfb remain excluded unless later qualification establishes a product
requirement. This is a recommended target, not a payload qualification.

The Python support lock must resolve Playwright 1.60.0 and its exact Linux
CPython 3.14 closure (`greenlet`, `pyee`, and `typing_extensions`) from an
offline hash-verified wheelhouse. The browser payload must have a separate
immutable lock taken from the Playwright 1.60.0 wheel: exact browser version and
revision, official archive URL, bytes and SHA-256, complete extracted tree with
per-file hashes and modes, executable-relative path and version output, and
license/SBOM evidence for Ubuntu 24.04 x86_64. None of the missing revision,
archive, or tree facts may be guessed from the host's Playwright 1.58 cache.

Three bounded seams remain, in order:

1. Qualify the Playwright-only Python wheelhouse/root lock and an optional,
   target-specific Ubuntu browser system-package group.
2. Qualify the 1.60 Chromium headless-shell archive/tree and select only the
   executable owned by the installed component state; remove production
   Camoufox-first and user-cache discovery behavior.
3. Run browser sessions in an AR-owned worker process whose Playwright and
   Chromium descendants inherit distro cgroup containment, then qualify
   offline install/update/rollback and clean/forced shutdown in a fresh
   portable rootfs.

Concrete blockers are the absent CPython 3.14 Linux transitive wheel hashes;
absent Playwright 1.60 headless-shell revision/archive/tree/license evidence;
no optional Ubuntu system-group activation; no component-state-owned executable
selection; and no inherited-cgroup browser worker. In addition, the current
native archive qualifier accepts only `tar.gz` and at most 32 payload entries
(`src/agent_rocko/qualified_native_component.py:40-41,323-367`), while a real
browser tree is much larger, and rootfs review is not yet connected through
builder, guardian promotion, and component-state reconciliation. Keep the
component optional/default-off and expensive: its binary/system payload,
network authority, and per-session 1 GiB/eight-process reservation do not
belong in the lean base.
