# C1016 — Browser connections use checked addresses

The governed browser now uses a bounded, browser-owned SOCKS5 TCP transport. Each connection is checked against the current navigation policy and connects directly to a numeric checked address. Chromium no longer performs a second, uncontrolled target DNS resolution. HTTPS stays end-to-end in the browser; AR does not decrypt it, rewrite pages or remove JavaScript.

## Behavior and boundaries

- Public connections reject any non-global DNS answer. All checked addresses are available for connection fallback, including IPv4 after an unavailable IPv6 address. Connect time is bounded across the attempts.
- Existing URL and exact-private-origin checks remain. At the transport layer, private connections additionally require a matching configured host and port. A policy switch closes prior connections and fences in-flight resolution/connect work.
- The listener is loopback-only and belongs to one browser lifetime. It accepts TCP CONNECT only: no BIND, UDP, direct fallback or general service exposure. There are at most 24 connection workers, two 64 KiB relay buffers per connection, a five-second whole handshake and a five-second connect budget. Session close closes sockets and joins workers before reporting cleanup complete.
- The transport refuses startup connections before the first admitted navigation. This matters on Edge: an early live attempt showed background connections could occupy all four bounded DNS slots before the requested navigation began.
- Chromium disables QUIC and non-proxied WebRTC UDP and removes its implicit loopback proxy bypass. Camoufox is configured for remote SOCKS DNS, localhost proxying and no HTTP/3; its live runtime is unavailable here and remains unqualified for this change.
- No tool catalog, policy version, API contract, dependency or permission changed. The old DNS-only boundary is not retroactively qualified by this fix.

## Verification

The initial focused set passed **80 tests**, followed by **23 lifecycle/research tests**. After adding the launch-failure regression, its file passed **13 tests**. After the final startup-connection correction, the affected connection, launch and idle-callback files passed **28 tests** on final bytes. These runs overlap and must not be added as unique coverage.

Tests exercise mixed public/private DNS rejection, rebinding between URL validation and connect, numeric IPv6/IPv4 fallback, denial of UDP/BIND, exact private endpoints, bounded connections, startup refusal, complete streaming above the buffer cap, half-close, in-flight policy change, idle handshake shutdown, browser launch failure and real delayed page callbacks. Unchanged lines retain their byte endings; pyproject remains `2a7c58710a429ca95a668407bff1a14b0ec5313b316464b6a898bc0220cace8d`.

One bounded real Edge check used AR's BrowserControlRuntime, headless so the existing visible AR window remained the only visible one. It:

1. Opened `https://docs.python.org/3/library/copy.html` with HTTP 200 and extracted the rendered page.
2. Switched to private navigation and loaded the running AR Models UI.
3. Followed a local fixture's redirect to an unconfigured endpoint: navigation failed and that endpoint received **zero requests**.
4. Closed its browser and proxy cleanly, leaving no active broker bindings or fixture threads.

The successful check took **3.77 seconds**, made no model calls, and recorded the final production-source hashes. Two preceding helper setup errors (missing constructor/required method arguments) and the observed startup DNS-budget failure are retained separately; they are not successful checks. There was no browser download or app build.

## Resource state and remaining work

The previously idle `s4-qwen27b` route was reviewed and released through the visible UI. Its release record reports zero contained processes and no cleanup failure. The source server and original visible controller remain running with their earlier imported source; this is not an installed delivery or a restart qualification. The standalone live transport check imported the changed source directly.

Still open: narrow admission of textual fake tool calls, useful learned-skill transfer, broader small-worker reliability and completion cost. The successful page and redirect check is not a comprehensive hostile-site or all-browser security certification. Camoufox and other operating systems need their own runtime acceptance when available.

Evidence: `artifacts/maintenance/harness-browser-transport-20261012/checkpoint-C1016/manifest.json`.

Implementation references: [Chromium proxy behavior](https://chromium.googlesource.com/chromium/src/+/HEAD/net/docs/proxy.md), [Playwright proxy configuration](https://playwright.dev/python/docs/network#http-proxy), [Camoufox launch options](https://camoufox.com/python/usage/).
