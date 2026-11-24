# Unified gateway and server coverage check — C1237

2026-10-18. Read-only product audit requested after C1236. No product source, application settings, network exposure, installed runtime, credentials or model loads were changed. Evidence is in `artifacts/maintenance/gateway-server-audit-20261018/`.

## Finding

**AR does have the intended single public gateway. The full requirement that every model, CLI and creative API be easily available to another network application is only partially satisfied.** The gateway itself works; model publication, standalone composition, compatibility coverage and portable LAN setup have boundaries that matter.

The same HTTP listener serves the local UI, authenticated native `/api/v1/...` services and two OpenAI-compatible routes. Its normal port is 10190. Internal inference, TTS, Omni and Comfy workers still need private ports, but clients do not need those addresses or their credentials. Those workers retain their existing lifecycle and resource owners.

## Current coverage

| Source or capability | Existing public access | Boundary |
|---|---|---|
| AR-managed local inference engines | `GET /v1/models`, `POST /v1/chat/completions`, and native model catalog/inference | Published ready fleet routes are included regardless of engine. A downloaded model or an unavailable/unpublished load is not a callable route. Capacity and generation checks remain in the fleet. |
| Configured hosted endpoints | Same catalog and inference APIs, using the exact `endpoint:...` route ID | Saved model routes are included; every model offered by the provider is not automatically exposed. Standalone composition defect below. |
| LM Studio | Same APIs for published AR-owned LLM instances; a manually configured endpoint can also be used | AR does not automatically publish every model loaded independently in LM Studio. Standalone composition defect below. |
| Codex, Grok and Claude | A CLI selected as the canonical worker or reviewer is reachable through `agent-rocko.default`, `model-route:worker` or `model-route:reviewer`, as applicable | There is no independent gateway catalog entry for every installed CLI/profile/model. Installing and signing into all three does not itself publish all three simultaneously. The configured adapter's own capabilities and limits still apply. |
| TTS and transcription | Native `/api/v1/tts/synthesis`, `/api/v1/tts/transcription`, `/api/v1/tts/actions` | Requires the installed/ready engine and corresponding scopes. Not the standard OpenAI audio API. |
| Omni generation | Native `/api/v1/omni/generate` and `/api/v1/omni/actions` | Typed AR operations over the private worker; optional engine/dependency/model availability still applies. Not a raw proxy of every donor endpoint. |
| Comfy | Native `/api/v1/comfy/workflows`, `/api/v1/comfy/actions`, `/api/v1/comfy/bridge` | Workflow construction/execution and managed lifecycle share AR's service and resource boundaries. No public donor Comfy port is needed. |
| Video editor and finished media | Native VME project/timeline/render/production/audio/speech/transcription services, media finishing and artifact APIs | Jobs, status, cancellation and authorized output transfer use the native contract. Upstream editor raw API parity is not implied. |

The generated OpenAPI document contains 67 native paths. The route matrix records every path, method, capability, remote policy and required scope. This audit confirms public binding/composition, not weighted execution of every optional creative engine.

## Compatibility and network behavior

An application that understands OpenAI-style **text chat** can use `http://127.0.0.1:10190/v1` on the same machine, an AR-issued bearer token, and an exact model ID returned by `GET /v1/models`. The compatibility adapter supplies AR's internal transport identities, so these clients do not need the native timestamp/request-ID headers. Streaming and function tools are supported within the implemented subset.

The compatibility namespace currently contains only `/v1/models` and `/v1/chat/completions`. It does not implement `/v1/responses`, `/v1/embeddings`, OpenAI image generation or OpenAI audio endpoints. Chat content is text-only in this projection; unsupported fields and formats are refused rather than silently discarded. Other apps must use AR's native creative APIs for the creative features listed above.

The default bind is loopback: **another machine cannot simply connect to the normal portable launch.** Direct non-loopback binding requires TLS plus authenticated services. A trusted HTTPS reverse proxy is also supported while AR stays on loopback. This is the existing design, not a missing authentication mechanism. A remote client receives its own scoped AR token; upstream provider keys and CLI logins remain internal.

The CLI has `serve --host ... --port ... --tls-cert ... --tls-key ...`, trusted-proxy support, and `remote-client issue/list/revoke`. However, the portable `start.sh` passes host/port without TLS/proxy arguments, and its default is `127.0.0.1`. The UI's Server and Clients pages describe the gateway and effective UI scopes; they do not implement an end-to-end LAN publication or remote-token issuance wizard. The Server page also hardcodes the displayed local address and port instead of presenting the actual bound configuration.

No firewall rule, Windows/WSL forwarding rule, certificate or LAN listener was changed. Access from a second physical computer remains unqualified by this check.

## Concrete standalone defect

`harness_application_services.py` uses the route resolver for hosted and LM Studio inference, but first calls `require_runtime("models.inference")`. Consequently these sources depend on a canonical model harness even though a server may have independently configured endpoint/LM Studio owners. Local fleet inference has its own path and does not have this dependency.

The no-model reproduction used the actual registry, application bindings and production resolver with an intentionally absent canonical harness. Both a local fleet route and a hosted endpoint appeared in the catalog. The local inference control succeeded. Calling the listed endpoint returned **503 `models.inference.unavailable`**, before endpoint resolution. The fixture made no network/model calls. See `server-only-probe.json`.

The same guarded branch handles LM Studio. Its analogous dependency is source-confirmed; the saved reproduction exercises the endpoint branch specifically. This is not a claim that normal hosted calls fail when the main harness is enabled.

## Qualification

**37 tests passed in 14.40 seconds** across:

- `tests/foundation/test_openai_compatibility.py`;
- `tests/foundation/test_harness_application_services.py`;
- `tests/foundation/test_remote_ingress.py`;
- `tests/foundation/test_reference_client.py`.

They cover real isolated loopback listener requests, catalog/inference translation, streaming/tool envelopes, authentication, scope denial, durable replay, quotas, transport-policy checks, cancellation and native client behavior. The OpenAI-compatible tests use controlled service bindings; this was not a fresh call to every installed inference engine or CLI. No upstream API credits, GPU loads, app build or distro start were used.

All 16 captured product source files retained their initial hashes. No fix is included in this read-only check.

## Smallest useful follow-up

1. Separate standalone endpoint/LM Studio inference execution and its durable request records from the requirement to configure a canonical chat harness. Keep one execution/resource authority and existing cancellation/idempotency semantics.
2. Publish explicit configured CLI/profile/model routes through the existing route resolver, so all configured CLI choices can coexist instead of being limited to the worker/reviewer aliases. Do not advertise unsupported combinations as callable.
3. Make the existing single-listener LAN/TLS/proxy and scoped-token setup accessible in the portable product, and show the real server address. Keep engine ports private. Qualify it from a second device when available.
4. Clearly document native creative endpoints versus the OpenAI chat subset. Add a compatibility translation only for an actual external client's needs; do not proxy every private donor API or add another public port.

The architectural foundation can serve these needs. A blanket claim that every installed model/CLI/creative API is already a frictionless network endpoint would be inaccurate.
