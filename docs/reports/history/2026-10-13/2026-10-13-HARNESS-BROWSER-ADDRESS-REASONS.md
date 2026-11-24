# C1074: browser address-admission failure reasons

AR's bounded browser connection journal now distinguishes DNS capacity, timeout, startup failure, lookup failure and invalid result count from an address-policy rejection. This closes the remaining reason ambiguity in `SA-BROWSER-PROXY-REFUSAL-EVIDENCE-01` at the connection boundary.

Only a typed local error and a finite allowlist can add `admission_reason`. Unknown resolver errors stay unclassified. Messages, credentials, raw hostnames and IP addresses are never copied into the journal. A policy change or shutdown supersedes an old admission reason. The 32-record bound, per-browser ownership and target digest remain unchanged.

Navigation checks, DNS slots/deadlines, numeric-address validation, fallback connection order, socket cleanup and all permission rules are unchanged. Existing `BrowserNavigationRejected`/`BrowserControlForbidden` catches remain valid. This is connection evidence, not an inferred cause of a particular page-navigation failure.

Verification on final source: 47 focused tests passed, three pre-existing Linux descriptor cases skipped on Windows. Five cases fail against the saved original modules with the corrected fixtures. An initial new fixture did not accept the standard positional `getaddrinfo` arguments; both the invalid earlier run and the corrected before/after results are retained. Unchanged lines and new line endings preserve each file's original convention; selected F lint is clean.

Evidence: `artifacts/maintenance/harness-browser-address-reasons-20261013/`, including exact originals, final files, diff and self-audit. C137's whole letter/report acknowledgement is included; the incoming letter was archived intact. Its SDK affected-route correction is addressed separately in C1075.

No model, browser launch, native build, application build, install, catalog or routing-policy change was needed. This does not qualify Camoufox's open implicit-modality boundary or eliminate network latency.
