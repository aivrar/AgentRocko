# Hosted endpoint fleet: results, 17 October 2026

The source harness now supports easier manual and chat-assisted hosted connection setup, advertised context discovery, explicit free/trial labels, observed quota headers, and bounded recovery through an explicitly configured backup. The visible source UI successfully accepted a Groq key directly in chat; Rocko discovered the live model list and saved a free-tier worker connection without changing its main model. A separate probe using that exact saved connection returned `READY`.

Delivery is source-only. No app/distro build, installed-app activation, new inference engine or provider SDK was required. Live setup used isolated test state, including temporary copies of the portable CLI login. It did not configure the user's normal installed profile. Provider availability and account entitlement can change.

## Direct-key and file setup

The existing private input is `E:\AgentRocko\free-ai-keys.env`. It is explicitly ignored by Git and excluded from the evidence packet. No second plaintext copy was created.

The real UI prompt was: “Add Groq as a free-tier worker option using its live model list and advertised context. Keep my current main model. Groq API key: [actual key supplied locally].” Before model dispatch, the first-party UI stored the secret in the encrypted credential vault and substituted its origin-bound credential reference. Rocko received that reference, not the key. Retrying an identical key reuses its reference; a different account gets a separate reference without replacing an existing connection.

The current portable Codex 6.1 Sol queried the live Groq inventory and saved:

| Field | Saved value |
| --- | --- |
| Connection | `endpoint:groq-worker` |
| Model | `openai/gpt-oss-120b` |
| Context | 131,072 advertised tokens |
| Capacity | 1 |
| Account usage | `free_tier` |
| Credential | `groq:chat` |

The main-model settings remained unchanged. The source app was restarted after the completed turn to load the connection. One bounded request through an endpoint pool constructed from this exact saved row returned `READY`; it exposed request/token allowances from response headers and correctly left monetary balance unknown. This is not a 131K-context stress test.

The separate UI file-import prompt saved/reused nine provider references and skipped retired GitHub Models with an explicit reason. It changed no routes. A generic new compatible provider can also be supplied using separate `Provider:`, `Endpoint:` and `API key:` lines. Imported keys are local user actions; model-mediated calls cannot import keys or widen credentials' origin bindings.

## Dynamic limits and free backups

- The provider directory covers the ten supplied services plus existing OpenRouter and DeepSeek presets. Cloudflare requires the explicit account identifier. Native Gemini, Cohere and Cloudflare catalogs are normalized on the same credential-bound HTTPS origin; pagination is bounded. Unknown and conflicting limits remain unknown.
- Hosted advertised context can populate the editable Connect field. It does not overwrite the context actually loaded on a local server. Existing runtime context/tool fitting applies to each selected route, including a smaller backup; a large window does not bypass a small token-per-minute allowance.
- Free/trial is the user's declaration, not verified unlimited access. These routes avoid hidden repeated 429 retries and enter a bounded route-local cooldown, honoring `Retry-After` when supplied. Settings can show observed allowance and cooldown for the loaded configuration.
- Existing workflow recovery can select an explicitly authorized backup. A durable test drives a primary HTTP 429, a smaller 16K backup, and independent review without repeating the completed peer. No second scheduler or automatic paid fallback was added.
- Recovery does not blindly replay mutating tool work or silently change the main chat provider. A failed write-bearing task still needs the existing safe continuation/recovery procedure. The live free-failover scenario was not tested against an actual exhausted account.
- No supplied provider's monetary balance API was integrated. The app reports unknown and links to the relevant usage dashboard. A successful model listing does not establish inference entitlement. An SDK cannot remove account restrictions.

## Account qualification

The full copyable provider URL list and current official references are in [HOSTED-ENDPOINTS-REFERENCE](2026-10-17-HOSTED-ENDPOINTS-REFERENCE.md).

| Provider | Bounded result on the supplied account |
| --- | --- |
| Groq | Live inventory and tiny text inference pass; strict two-call tool/result round trip passes on gpt-oss-20b. The UI-selected saved gpt-oss-120b also answers. |
| Cloudflare | Live inventory and tiny text inference pass. The selected 70B model supplied string `"7"` for integer `7`; the synthetic tool check refused it without coercion. Not fully tool-qualified. |
| Cohere | Native chat inventory, text inference and strict tool/result round trip pass. Its setup attempt guessed a retired Groq model/wrong save shape and did not save a route. |
| Gemini | Native generation inventory, current Flash Lite text inference and strict tool/result round trip pass after two protocol compatibility fixes. A setup attempt used malformed arguments; it was refused safely. |
| NVIDIA | Inventory works. An older advertised model returned 404; a current advertised model timed out at 20 seconds. Not inference-qualified. An intermediate unadvertised model guess was an operator mistake, not account-access evidence. |
| SambaNova | Inventory works; tiny inference returned HTTP 429/high demand. |
| Mistral | Inventory works; tiny inference returned HTTP 429. |
| Hugging Face | Router inventory works. No paid call attempted; current free accounts have no included inference credit. |
| GitHub Models | Service retired; key skipped, no inference attempted. |
| OpenCode | Inventory works; the supplied account explicitly refused free inference outside OpenCode. No restriction bypass attempted. |

## Protocol fixes and compatibility

Gemini's compatible API returned opaque signed tool metadata and complete streamed calls without OpenAI fragment indexes. AR now preserves the bounded signature through saved results and sends it back only to Google's host. Complete index-less calls require a stable call ID; anonymous fragments remain invalid. Other providers retain the prior wire format and strict argument validation. No tool permission or schema was weakened.

New guidance uses routing policy 2.97.0 / discovery 73. An actual-capability comparison confirms all 144 historical catalogs for discovery 1–72, containing 20,902 real tool definitions, are unchanged. Legacy routes omit the new advisory usage field, and reviewed topology fingerprints do not depend on that advisory field.

## Verification and self-audit

- Shared endpoint/configuration/discovery/pool/rate-limit/service/API/import selection: **167 passed**. Subsequent quota-status behavior and intake cases were checked by the final **16-case** hosted module.
- Final provider/request/tool wire selection: **72 passed**. Final Gemini protocol module: **4 passed**.
- UI connection/intake/conversation selection: **132 passed**; the later quota-display case separately passed on final behavior. These selections are reported separately, not summed with overlapping earlier runs.
- New Python modules and test files pass Ruff. Six API package files regenerate byte-for-byte. All unchanged lines retain their endings. Complete custody includes **28 changed source/test/contract files**, including all **7 new files**.
- Actual UI screenshots were inspected. The task packet and isolated runtime state were scanned for the supplied raw keys; none were found. Only public credential metadata is exported, never vault/master-key files or CLI profiles.

Earlier draft failures remain in the packet. They include two test assertion mistakes; the initial static-method protocol edit; an overlong new tool description/schema clone; an older Gemini model ID; a wrong NVIDIA model guess; accidentally selecting packaged CLI bootstrap binaries; and a test executable environment override that invalidated settings preview. These were corrected or bounded and disclosed. Grok's isolated CLI attempt exited with an unstructured error before a model result and remains unqualified here. It was not retried indefinitely.

One progress update prematurely said the first Groq route save had succeeded. It had actually been refused by the isolated launch override. The no-model diagnosis identified that setup problem; the corrected current-CLI UI run subsequently saved the route, completed its reply and passed the saved-route inference check. The packet preserves both attempts.

The first visible browser reached its one-hour session TTL and closed cleanly; its command records/screenshots remain, but its final action-journal export was not produced. A short successor session inspected the completed reply and loaded connection and exported its journal normally. After final shutdown, WSL automatically discarded tmpfs. A redundant export then overwrote three public snapshot files with fresh empty state; they were recovered exactly from a previously backed-up, hash-verified tool result. The 11-stream/293-event database backup and all 49 content-addressed artifacts were preserved. No installed-app, fresh-machine sign-in, cross-OS or full-context saturation claim is made.

Evidence, exact hashes, test logs and cleanup are in `artifacts/maintenance/hosted-endpoint-fleet-20261017/`. The ledger receipt is C1228. Further provider qualification should use explicit accounts and representative tasks, not repeated retries against exhausted/free-restricted services.
