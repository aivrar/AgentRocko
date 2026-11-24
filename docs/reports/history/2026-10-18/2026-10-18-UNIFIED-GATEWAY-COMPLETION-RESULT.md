# Unified gateway completion ? C1238

2026-10-18. Implements the remote-access gaps recorded in C1237. Delivery: source-only, exercised through a visible source app and real Windows-to-portable-Linux HTTPS forwarding. No distro build, dependency installation, new model download, paid hosted API or Astra call.

## Result and use

AR now publishes its configured chat-model sources and native creative services through one authenticated public gateway. The local UI and guardian retain loopback HTTP; the same registry also listens on a selected network interface using HTTPS, on the same port. Private engine ports remain internal. No default chat model is needed to serve explicit model routes.

In **API ? Server**, choose HTTPS network access, the runtime interface, and the address other computers will use. Portable WSL can discover the Windows LAN address and explicitly configure that single Windows forwarding/firewall rule. Download the public trust certificate and optional standalone Python client. In **API ? Clients**, issue an expiring token for chat, creatives, all public scopes, or selected scopes. Tokens appear once and can be revoked. Provider credentials and official CLI profiles stay on the server. Defaults use the actual bound port; 10520 was an isolated test port, not a new product default.

Other apps discover model IDs at `/v1/models`, then call `/v1/chat/completions`. Native creative and lifecycle operations use the advertised `/api/v1` contracts. The downloadable standard-library Python client supports contract discovery, invocation, streams, operation replay/cancellation and verified artifact download; `--ca-cert` trusts the installation's public CA without disabling TLS checks.

Compatibility is explicit: the OpenAI surface covers text chat, function tools and its existing streaming subset. Creative services use AR's typed native APIs. This is not certification of every upstream provider protocol, embedding model, Responses API, or arbitrary donor administration endpoint.

## Changes

- Standalone durable inference uses the existing runtime, receipts and resource governor with an explicit executor, even before a main chat worker exists. Raw API calls preserve the caller's messages/tools; they do not receive AR's orchestration prompt or execute AR tools. Ordinary coding/chat orchestration retains its original routing. Completed results replay; uncertain attempts remain fenced.
- Portable Codex, Grok and Claude have independent configurable gateway routes. Multiple gateway model choices on a login profile share capacity, and global provider/CPU/RAM admission still applies. Official adapters, runtime execution leases, login profiles, child reporting, cancellation and shutdown remain in use. Raw CLI inference is mediated without native AR tools.
- LM Studio observes externally loaded LLM instances as well as AR-owned ones. Routes use the actual load context, exact instance reference and confirmed capacity. Observation does not adopt unload ownership. Changed/unloaded instances fail closed. Engine overrides outside the managed adapter's supported contract remain unqualified.
- Server-only startup provisions shared provider permits without inventing a chat worker or increasing host RAM/CPU/VRAM budgets. Explicit hosted-pool limits apply with or without a primary route.
- Portable HTTPS configuration persists in state. It uses an installation-specific private CA and a renewed server certificate, with public CA export. Invalid settings leave local access available. Each interface owns its active request cancellation; closing LAN does not cancel local requests. Credentials and quotas remain shared.
- Windows setup preflights the exact TLS/authentication boundary before mutating forwarding, refuses another owner's mapping, acknowledges with a fresh operation nonce, and rolls back failed changes. Removal only targets the saved app-owned mapping/firewall rule. Networking discovery works without iproute2 and avoids the slow Windows WMI enumeration.
- The visible API pages provide network controls, portable CLI model fields, scoped credential issue/revoke, certificate/client downloads, current addresses and active progress feedback. The package already includes UI JS and Windows source helpers in source updates.
- The live Grok call exposed a finish-status mismatch: valid native `completed`/`end_turn` now translate to OpenAI `stop`, including streams. Unknown and tool-inconsistent finishes still fail.
- Real API traffic also exposed telemetry collisions when catalog preflight, inference and retries share a request ID. Each audit observation now gets a unique source cursor; request identity remains queryable and no content is added to telemetry.

## What actually ran

| Path | Result |
| --- | --- |
| Real Windows client ? LAN address ? Windows forwarding ? WSL HTTPS | Certificate validation, unauthenticated 401, scoped catalog and native API discovery passed |
| Hosted Groq | `AR_GATEWAY_OK`, HTTP 200, 2.50 s, standalone app |
| Portable Codex, gpt-6.1-sol | `AR_GATEWAY_OK`, HTTP 200, 15.35 s; no Astra |
| Portable Claude, Sonnet | `AR_GATEWAY_OK`, HTTP 200, 24.49 s |
| Portable Grok | Initial successful native answer exposed the shim finish-status bug; after the fix HTTP 200 in 20.74 s |
| Grok exact completed replay | Same response ID/result, 72 ms; final durable export proves one Grok model call, not two |
| External LM Studio Gemma 4 E4B load | Loaded an existing 6.33 GB model through the public SDK; actual context 4096, HTTP 200, 25 prompt + 7 output tokens, 4.92 s |
| LM Studio ownership | Same external instance survived AR shutdown; explicit test-owner unload later confirmed |
| TTS / Omni / Comfy / editor | Native status/catalog/instance/project reads passed over the same HTTPS origin with the embedded runtime enabled |
| Creative output | Native API generated 2 s procedural music, read its saved operation, and downloaded 352844 bytes to Windows; SHA-256 `85e953e06348a72b8b5eff01a65a068a1e296357f0506130149eafb67863d3b9` matched |
| Existing AR-managed local engine routes | Existing fleet path retained; resolver/runtime/delegated-admission regression coverage passed. No new individual engine cold-load in this slice |
| Visible UI | Network discovery/configuration, Windows allow/remove, saving CLI routes, issuing/dismissing/revoking a client token, and shutdown exercised through AR's governed Playwright browser |
| Windows negative cases | Stopped TLS backend refused before mutation; another owner's mapping refused unchanged; removal with backend stopped succeeded |

A separate physical machine was not available. The Windows client and WSL server ran in separate networking/process environments using the actual LAN address and forwarding. Physical-device routing/firewall reachability still needs that final user-environment check. Weighted creative engines and every local inference engine were not requalified here; this slice checks their public contract and shared transport, using one real creative output and one real LM Studio load.

## Tests and spot self-audit

- Main relevant backend group: **161 passed**. Follow-up final-code groups: **38 passed** (observability, inference bindings, OpenAI compatibility), **61 passed** (runtime, delegated admission, endpoint inference), **5 passed** (network/credential controls). These groups overlap; do not add them as unique cases.
- UI group: **28 passed**; final focused controls/client group **9 passed**, overlapping the earlier group.
- **4725 historical groups / 10781 tool definitions** for discovery versions 1?75 remain identical. A real registry test proves new server services are absent at 75 and present at 76. New policy 2.100.0 maps to discovery 76; old sessions stay pinned.
- Generated API files match their generators exactly. All **41 changed source/test/contract files** have original/final fingerprints and complete final snapshots. Unchanged lines retain their original bytes/endings. Seven predecessors are explicitly marked captured source baselines rather than asserting an unsupported ledger link.
- Checked tool isolation, provider/profile sharing, actual load context, no external-model unload ownership, interface-specific cancellation, credential boundaries, TLS identity, forwarding conflicts, receipt replay and zero live resource bindings after work.
- Evidence contains no copy of the active qualification bearer token; UI token values were redacted before persistence. Private CA keys, provider credentials and copied account data are not exported.

## Trial corrections and limits

The first source launch found missing interface discovery on the minimal image; corrected. A real UI mutation exposed immutable nested request objects rejected by the new controls; fixed and covered through the registry rather than direct handlers. A 4K LM Studio call first failed because the raw server was adding AR's large chat instructions; removing those instructions for model-only calls made the exact small-context route work. Grok's first shim response failed even though its native model call succeeded; corrected without relaxing unknown statuses. The initial Windows address check timed out using WMI; the .NET interface inventory passed.

The first isolated state used `/dev/shm` and disappeared when WSL went idle after shutdown. Subsequent checks use a persistent isolated qualification directory. The first forwarding ownership marker was reconstructed from the already saved public CA/configuration evidence; exact mapping ownership was verified before removal. A few UI-driver setup attempts used stale references or wrong dialog selectors; these are retained as failed helper attempts, not product successes. The driver acknowledgement reader was corrected to wait for a complete result file without repeating a mutation.

Completed Codex/Claude/Groq calls used the earlier pre-raw-prompt-fix source; their successful source-kind wiring is retained as such. Final Grok and LM Studio calls used the final model-only behavior. Final controlled regression tests cover the shared change; those successful paid-account calls were not repeated merely for counts.

## Shutdown and retained files

The source app exited 0, both browser owners report clean release, the test LM Studio instance is unloaded, and Windows forwarding is back to its original entries. The final broker has zero active leases, processes, activities, cleanup-required leases or quota reservations. The test client token was revoked. The 3090 returned to 6 MiB; the 3060 remained on its desktop load. Normal installed app settings/models were not replaced.

Automatic approval review rejected recursive removal of the private qualification/browser-cache directories with **blocked by policy**, without a detailed reason. The refusal was not bypassed. Retained protected state: `/var/lib/agent-rocko/qualification/gateway-completion-20261018/`; browser artifact stores: `%TEMP%/ar-gateway-completion-browser-20261018` and `%TEMP%/ar-gateway-completion-browser-final-20261018`. These folders retain test data and private test configuration; they are not running services. The disabled test gateway configuration and revoked client give no active network access.

## Reference packet

`artifacts/maintenance/gateway-completion-20261018/README.md`, `source-changes.json`, `final-source/`, `final-package-check.json`, `final-live-receipts.json`, the live probe JSONs, visible browser evidence and `evidence-manifest.json`. The earlier audit remains `2026-10-18-UNIFIED-GATEWAY-SERVER-CHECK.md` (C1237).
