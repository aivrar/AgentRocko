# Hosted connection onboarding — C1230

The focused onboarding slice is complete in source. A user can supply a compatible hosted API URL and key in chat, or use Models > Connect, without having to construct API requests. Rocko now has a bounded way to discover and verify a working model, diagnose failures, and save it while preserving the current main model unless asked to change it.

## What changed

- Explicit endpoint/key chat intake accepts a full compatible `/chat/completions` or `/models` URL and normalizes it to the API base before vault binding. It accepts an unlabeled provider with explicit endpoint/API-key wording. The key is vaulted locally and removed before model dispatch. Provider-name and key-file intake from C1228 remain available.
- The shared `endpoints.check` action reads the same endpoint's advertised models and sends a small, unique echo challenge through AR's actual compatible model adapter. It accepts only a valid matching completion. A plain HTTP 200 or constant `OK` cannot qualify.
- A check is serialized, cancellable, limited to 45 seconds in aggregate and three inference attempts, each with at most 512 output tokens and a 15-second call limit. It uses existing resource and quota accounting. A new provider can be checked before its production pool budget exists, without granting production concurrency.
- Authentication, throttling and service errors stop the attempt sequence. Missing/retired models, bounded timeouts, exhausted check replies or a valid but wrong answer can try a different candidate. It never blindly repeats an authentication or quota error, follows a key to a different origin, or changes settings while checking.
- Automatic model choices favor advertised tool support and larger advertised windows, skip known tiny/specialist catalogs, and stay bounded. Explicit model selections remain possible; names and catalogs are guidance, not proof of competence.
- New-session guidance gives Rocko the exact check/save sequence and official documentation pointers. When compatible API details remain unresolved, it directs Rocko to public official documentation using its existing research tools, without credentials in research requests. The API example `hosted-connection-check` supplies the exact request shape.
- Models > Connect offers **Check connection**, visible elapsed-time feedback and clear success/failure messages. A new hosted connection is checked before route/primary save; the model ID may be left blank. Failure leaves the saved key available but does not save a connection. A recent matching check can be reused for 60 seconds to avoid an immediate duplicate probe.
- A route save blocked by the launch-time provider-budget override now explains that restarting alone will not remove that override.

No new role permissions, dependencies, app build, distro build or model installation were needed. Routing policy 2.98.0 uses discovery 74. Earlier saved sessions retain their prior tool definitions and instructions.

## Visible live proof

AR's own governed Playwright opened one visible Edge window at a time. The isolated source UI used the existing portable Codex **6.1 Sol**, with a temporary copy of its existing login. The ordinary portable profile was not changed.

The final fresh chat received this minimal request, with the actual Groq key supplied through the UI:

> Add this hosted endpoint as a free worker connection. Keep my current main model. Endpoint: https://api.groq.com/openai/v1/chat/completions API key: [redacted]

No model ID, API example, request schema, tool name or budget instructions were supplied. Rocko inspected setup, checked the endpoint, selected **qwen/qwen3.8-27b**, saved the missing provider budget, and saved **endpoint:groq-worker**. The exact requests were approved in the UI; this is approval-guided onboarding, not evidence of a zero-click run.

The check completed in **0.514 seconds**, with an advertised **131,072-token** context. Rocko chose a configured **8,192-token** worker context, one concurrent request, a 120-second timeout and the user-requested free-tier label. The saved main model remained **gpt-6.1-sol**. Its final reply correctly said the small check passed, balance/free allowance were unknown, and a restart after active work was required to apply the new connection.

The manual UI check also succeeded from a blank model field with the existing Groq vault reference. Its final result named **openai/gpt-oss-20b** and said nothing was saved. Progress was visible during the request. The final corrected help text was inspected after a source restart; the earlier manual-check screenshots precede that final help-only correction. No second manual inference was needed.

Screenshots and semantic snapshots are in `artifacts/maintenance/hosted-connection-onboarding-20261017/visible-browser-final/`. Saved settings and the final chat evidence are in `state-export/`.

## Failed trials and fixes retained

1. Initial automatic discovery chose a tiny prompt guard. After its rejection, Rocko attempted further discovery and requested official-documentation research. This attempt did not complete; operator delays during diagnosis consumed its turn deadline. Selection now skips known tiny specialist windows by default.
2. A subsequent trial selected a safeguard model that could pass a tiny echo but was an unsuitable general worker default. The trial was stopped before saving. Conservative automatic specialist exclusions were added; explicit specialist selections remain supported.
3. The next trial verified general Qwen but could not save its budget because my test launcher explicitly set an empty `AR_HARNESS_POOL_PROVIDER_SLOTS`. This was a test setup mistake. The override was removed, and a no-model preflight now proves a newly saved provider budget is accepted before starting the final trial. The product's refusal message was also made accurate for this real configuration case.
4. The first browser's outer observation limit ended while an approval was pending. A successor browser re-opened the same running conversation and completed the exact pending saves. No extra user task prompt or model hints were sent.

All three earlier trials are retained separately. They are not counted as successful onboardings or silently replaced by the final run.

## Verification and self-audit

- 135 shared backend tests passed in the selected integration run. Later checker/service changes passed their final **31-case** selection. These overlap and are not added together.
- **68 UI tests** passed after the final UI wording change. They cover blank-model setup, failed check without a route/primary save, URL normalization, check reuse, masking and existing flows.
- Changed new Python modules and the new checker test file pass Ruff.
- **146 earlier catalogs / 21,222 real definitions**, discovery versions 1–73, are byte-identical. All six generated API files match regeneration. Seventeen existing changed files preserve unchanged lines' endings; two new files are recorded.
- Four retained exports contain **218 events and 53 content-addressed artifacts**. Every retained event chain and artifact hash verifies. The final export has 48 events, ten artifacts and three released resource workloads. Earlier trial exports also show only released workloads.
- No supplied raw API key was found in the checked packet and all temporary Linux trial states before removal, or in the retained Windows test caches. Encrypted vaults and CLI login profiles are not exported.
- Both browser sessions closed with zero remaining workers/resources. Source processes stopped; temporary Linux state and login copies were removed. Only the test distro was terminated; no global WSL shutdown or GPU model load was used.
- Automatic approval review rejected deletion of 13 explicitly identified Windows test-cache folders as **blocked by policy**, without a detailed reason. They remain under the user's TEMP folder and are listed in `windows-cleanup.json`; no deletion bypass was attempted. Their scan found no supplied raw keys.

## Limits and next work

This qualifies onboarding through a compatible hosted completion API, not every provider's native protocol or account entitlement. A catalog, a successful small reply, an advertised context ceiling and a user-selected free-tier label mean different things; the UI and checker keep those distinctions explicit. An undocumented or incompatible API may still require official-documentation research or a separate adapter. Credentials are never silently rebound to another origin.

The real minimal-prompt success is Groq. Authentication/quota handling, alternatives, cancellation, credential changes and false-success rejection have targeted fixture coverage; this slice does not claim a successful live recovery for every failure class or autonomous official-documentation repair on every provider.

The next separate qualification is a genuine multi-step worker/reviewer job on selected available hosted accounts, with context, tool calls, rate limits and saved-result handling exercised. No new provider should be called fully harness-qualified on the basis of this small onboarding check.

Plan: `2026-10-17-HOSTED-CONNECTION-ONBOARDING-PLAN.md`.
Evidence: `artifacts/maintenance/hosted-connection-onboarding-20261017/`.
