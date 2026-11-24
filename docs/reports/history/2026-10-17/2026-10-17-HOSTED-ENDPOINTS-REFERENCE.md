# Hosted endpoint reference — 17 October 2026

The user's existing keys file is `E:\AgentRocko\free-ai-keys.env`. No extra plaintext copy was necessary. It is now explicitly ignored by Git. Do not publish its contents.

Models must come from live discovery. A successful model list proves neither inference access nor remaining free quota. Context capacity and requests/tokens per minute are different limits. None of the ten supplied accounts has a monetary balance API integrated in this work; unavailable balances remain **unknown**. An SDK cannot override an account's quota, model retirement or an app-only free-tier restriction.

```text
GROQ
  base:    https://api.groq.com/openai/v1
  chat:    https://api.groq.com/openai/v1/chat/completions
  models:  https://api.groq.com/openai/v1/models
  usage:   https://console.groq.com/settings/limits
  quota:   x-ratelimit-* response headers; not a dollar balance

CLOUDFLARE WORKERS AI
  base:    https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1
  chat:    https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/v1/chat/completions
  native:  https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/run/{model}
  models:  https://api.cloudflare.com/client/v4/accounts/{ACCOUNT_ID}/ai/models/search
  token:   https://api.cloudflare.com/client/v4/user/tokens/verify
  usage:   https://dash.cloudflare.com/

COHERE
  base:    https://api.cohere.com/compatibility/v1
  chat:    https://api.cohere.com/compatibility/v1/chat/completions
  native:  https://api.cohere.com/v2/chat
  models:  https://api.cohere.com/v1/models
  check:   https://api.cohere.com/v1/check-api-key (POST)
  usage:   https://dashboard.cohere.com/

NVIDIA BUILD
  base:    https://integrate.api.nvidia.com/v1
  chat:    https://integrate.api.nvidia.com/v1/chat/completions
  models:  https://integrate.api.nvidia.com/v1/models
  account: https://build.nvidia.com/

GOOGLE GEMINI
  base:    https://generativelanguage.googleapis.com/v1beta/openai
  chat:    https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
  models:  https://generativelanguage.googleapis.com/v1beta/models
  native:  https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent
  usage:   https://aistudio.google.com/usage

GITHUB MODELS — RETIRED
  docs:    https://docs.github.com/en/github-models
  Do not configure the former catalog or inference URLs as a working backup.

SAMBANOVA
  base:    https://api.sambanova.ai/v1
  chat:    https://api.sambanova.ai/v1/chat/completions
  models:  https://api.sambanova.ai/v1/models
  account: https://cloud.sambanova.ai/

HUGGING FACE
  base:    https://router.huggingface.co/v1
  chat:    https://router.huggingface.co/v1/chat/completions
  models:  https://router.huggingface.co/v1/models
  account: https://huggingface.co/api/whoami-v2
  usage:   https://huggingface.co/settings/billing

MISTRAL
  base:    https://api.mistral.ai/v1
  chat:    https://api.mistral.ai/v1/chat/completions
  models:  https://api.mistral.ai/v1/models
  limits:  https://admin.mistral.ai/plateforme/limits

OPENCODE ZEN
  base:    https://opencode.ai/zen/v1
  chat:    https://opencode.ai/zen/v1/chat/completions
  models:  https://opencode.ai/zen/v1/models
  docs:    https://opencode.ai/docs/zen/
  The supplied account explicitly refused free inference outside OpenCode.
```

## Observed account checks

| Provider | Model listing | Tiny text inference | Tool round trip through AR adapter |
| --- | --- | --- | --- |
| Groq | 11 models; context/output metadata | READY | Passed on gpt-oss-20b |
| Cloudflare | 71 total; AR filters 37 text generators | READY on Llama 3.2 3B | Llama 3.3 70B returned string `"7"` for integer `7`; refused as incorrect, no coercion |
| Cohere | 20 total; AR filters 17 chat models | READY | Passed on Command A |
| NVIDIA | 81 models | An advertised older model returned 404; an advertised current model timed out after 20 seconds | Not qualified; an intermediate unadvertised Qwen probe was a setup mistake and is not account-access evidence |
| Gemini | Native inventory with 46 generation models and advertised limits | READY on current Flash Lite; older ID refused for new users | Passed after fixing signed tool metadata and index-less complete stream calls |
| GitHub | Retired service, not a model-list response | Not attempted | Not available |
| SambaNova | 6 models | 429 / high demand | Not qualified |
| Hugging Face | 137 router models | Not attempted against an account with no documented included free credit | Not qualified |
| Mistral | 45 models | 429 | Not qualified |
| OpenCode | 44 models | 403 FreeTierError: restricted to OpenCode | Not available as a free AR route on this account |

These are bounded checks of the supplied accounts, not guarantees about all models or future entitlement. A large advertised window does not bypass a small free token-per-minute allowance.

## Current official references

- [Groq model inventory](https://console.groq.com/docs/models) and [rate-limit headers](https://console.groq.com/docs/rate-limits).
- [Cloudflare compatible API](https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/) and [pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/).
- [Cohere trial and production limits](https://docs.cohere.com/docs/rate-limits).
- [Gemini model fields](https://ai.google.dev/api/models), [account limits](https://ai.google.dev/gemini-api/docs/rate-limits) and [compatible tool transport](https://ai.google.dev/gemini-api/docs/openai).
- [GitHub retirement notice](https://docs.github.com/en/github-models).
- [Hugging Face included credits](https://huggingface.co/docs/inference-providers/en/pricing): current free accounts have none.
- [Mistral activation](https://docs.mistral.ai/getting-started/quickstarts/studio/activate-and-generate-api-key) and [limits](https://help.mistral.ai/en/articles/698531-why-am-i-hitting-api-rate-limits-and-how-do-i-increase-them).
- [OpenCode models and API](https://opencode.ai/docs/zen/); its published model list is distinct from the account's observed app-only free restriction.
