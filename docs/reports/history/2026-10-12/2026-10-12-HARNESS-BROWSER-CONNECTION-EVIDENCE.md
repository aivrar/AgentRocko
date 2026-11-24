# C1031: bounded connection-failure evidence

The owned browser SOCKS proxy previously converted every failed connection into
the same browser-visible refusal. AR now retains a bounded journal identifying
the boundary: handshake, inactive policy, address admission, numerical connection,
relay, policy change or shutdown. Address admission includes both DNS and policy
validation; this is not a claim that every such failure is a policy violation.

Records belong to the exact browser proxy and include its connection sequence,
policy generation, time, port and normalized host/port digest. They retain no raw
exception, hostname, address, URL path, query, credential or response content.
Only 32 failures are retained, with an overflow count. The existing owner-scoped
browser journal exposes them; its existing clear operation clears both journals.
Reading returns copies. A late old-policy failure remains labeled with the old
generation. No network authorization, retry, timeout, cache or connection limit
changes. There is no per-connection disk write.

These are connection observations, not inferred navigation attribution. Concurrent
subresources may fail independently. The navigation error remains unchanged; AR
must not treat the newest unrelated connection record as its definitive cause.
Unsupported SOCKS authentication and admission-capacity refusals that return
before connection handling are not covered by this failure journal.

Verification in `artifacts/maintenance/harness-browser-proxy-evidence-20261012/`:

- Two pre-change cases demonstrate that connection evidence was unavailable.
- Final Windows run: 31 passes, three Linux-only skips. It covers real SOCKS
  refusals, pinned address fallback, streaming/cleanup, separate session and
  policy identities, bounded immutable snapshots, clear and malformed inputs.
- The three skipped high-descriptor relay cases pass separately on Linux, using
  the existing offline test runner. No dependency download or installation.
- Native Linux Chromium 148 produces a controlled address-admission refusal;
  the correct target digest and phase are available through the real driver's
  journal. The fixture never allows an external connection. Clean browser close.
- F-class lint passes. Source hashes match that native run; unchanged source
  lines retain exact endings. No model call or distro build/activation.

This supplies bounded transport evidence. It does not promise exact attribution
between a browser request and a SOCKS connection, diagnose TLS/HTTP after a TCP
connection succeeds, or establish a browser speedup. Host-note prefix churn,
native-modal snapshot labeling and resource-pressure qualification remain open.
