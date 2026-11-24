# Hosted provider retest addendum — 17 October 2026

This supplements the sealed C1228 report without changing its evidence or production code. The user supplied reports of successful GitHub Models and NVIDIA calls and correctly distinguished SambaNova demand from account exhaustion.

## NVIDIA: confirmed working on the named model

AR's actual OpenAI-compatible adapter called `https://integrate.api.nvidia.com/v1` with `openai/gpt-oss-20b`. It returned `OK`, finish reason `stop`, in 1.476 seconds. This supersedes C1228's limited NVIDIA inference qualification. The earlier 404/timeouts were real observations of those particular model attempts; they did not establish that the provider or account was unusable. No tool or autonomous job qualification is claimed for this new model.

NVIDIA's [current model card](https://build.nvidia.com/openai/gpt-oss-20b/modelcard) lists the model. Catalog membership alone remains insufficient evidence of live account access.

## GitHub: HTTP success was not a model completion

Three bounded checks used the exact current hostname and inference path, not the former Azure hostname:

1. AR's adapter requested `openai/gpt-4o-mini` and rejected the streaming response as truncated because no completion terminator arrived.
2. A direct, non-streaming JSON request to `https://models.github.ai/inference/chat/completions` asked for `OK`. HTTP 200 returned `Content-Type: text/plain` and four bytes: `OK\r\n`. There was no chat-completion JSON envelope.
3. A control request asked for the distinct answer `AR_GITHUB_CHECK_7319`. It returned the same four-byte plain-text `OK\r\n` in 0.289 seconds. No redirects were followed.

These results do **not** qualify GitHub inference. They show why interpreting HTTP 200 plus the word OK as a model answer is a false-positive risk. They do not establish which server component produced the constant response.

GitHub's [current retirement notice](https://github.blog/changelog/2026-07-30-github-models-is-now-retired/) and [documentation](https://docs.github.com/en/github-models) explicitly cover the playground, catalog, inference API and BYOK, including existing customers, effective 30 July 2026. The [older Azure-host deprecation](https://github.blog/changelog/2025-07-17-deprecation-of-azure-endpoint-for-github-models/) is a separate 2025 event. The source classification remains unchanged; the new evidence does not justify enabling this provider as a verified backup.

## SambaNova: high demand, not proven account exhaustion

The saved C1228 error explicitly says the selected model is experiencing high demand and asks for a later retry. HTTP 429 alone does not distinguish demand, account quota and other throttling. A later bounded retry is reasonable; it was not run in this addendum.

## Current qualification

Five supplied providers have confirmed small text-inference success in these checks: Groq, Cohere, Gemini, Cloudflare and now NVIDIA. Groq, Cohere and Gemini additionally passed the earlier strict synthetic tool/result round trip. Cloudflare's selected tool-test model returned an incorrect argument type. GitHub remains unqualified. SambaNova is temporarily demand-blocked in the saved observation. Other account restrictions from C1228 are unchanged.

The recommended next qualification remains one real, bounded multi-step job on Groq or Gemini, with the actual free token allowance accounted for and independent review. No claim is made that a simple reply or synthetic tool round trip proves a complete autonomous worker/reviewer/task-list loop.

Evidence: `artifacts/maintenance/hosted-provider-corrections-20261017/`. Four tiny live calls total, no product tool effects, no app/server/model-runtime launch, no build, no production edits. Keys were read privately from the existing ignored input and were not included in the outputs.
