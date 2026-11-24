# C1202: CLI caching boundary, measured without model calls

The accepted C1201 utility was used on real saved CLI diagnostics. It aggregates twelve exact request IDs to 283,923 input tokens and zero provider-reported cached input tokens. Their process times total 161.995 s. This is useful artifact use, not learned-skill activation or evidence of an avoidable 162 seconds.

Evidence: `artifacts/maintenance/harness-cli-prefix-boundaries-20261015/manifest.json`. No AR production code, settings, credentials, installed component or model changed.

## Saved requests

All twelve calls join to twenty-four cache/timing records from the operations log whose bytes and hash exactly match C1201's retained identity. Counter and latency values agree with the saved model results. Eight adjacent pairs are within the same operation; seven have identical tool definitions. Moving header/tool fields before messages increases common bytes in seven pairs but reduces them in one (352,480 to 534,614 summed prefix bytes). Every JSON value remains equal in this diagnostic.

Those byte counts are not token-cache hits. No request reordering has been implemented, and no model task was rerun.

## Actual portable transport

The portable binary reports `codex-cli 0.153.2`, SHA-256 `f8786262ebc0fa1337448a2977332beadec66c8d0cda0ce973c7849766d7943c`. Its help advertises text stdin for exec, not structured-message stdin. Its offline experimental schema export produced 416 JSON schemas; the relevant three are retained along with the full hash inventory. They expose `thread/inject_items` and separate thread/turn operations, but advertise no explicit prompt-cache field. Absence from these schemas does not prove every possible configuration lacks one.

A second bounded probe used a credential-free temporary home and a local HTTP server that deliberately rejects requests with HTTP 400. It captured one exec request and one app-server request. It never called a real model or hosted endpoint, offered no tool execution and required no login. Temporary state, child process and listener were removed normally.

- Exec wraps the entire AR-style serialized payload in one user `input_text` block. JSON role labels inside that text do not become separate wire messages.
- App-server `thread/inject_items` preserves synthetic developer, user and assistant items as separate wire messages, followed by the new user message.
- An explicit `prompt_cache_breakpoint` supplied on the injected text block disappears before the outgoing request. Neither captured request has `prompt_cache_options`.
- Both fresh requests carry a generated thread cache key. These synthetic captures establish rendering, not the real ChatGPT backend's cache-accounting behavior. Earlier C1193 cache hits remain valid; `--ephemeral` is not claimed to disable all caching.

See `wire-probe.json` for exact synthetic inputs, RPCs and captured bodies. The HTTP 400 is the intentional stand-in's stop response, not a product/provider failure. Schema generation emitted a harmless warning refusing PATH aliases under the temporary home; it completed without installing helpers.

## Official guidance and decision

The current OpenAI API guide distinguishes shared bytes from reusable cache endpoints: newer models use message/block boundaries, and extending one text message can lose reuse of its previous endpoint. A changed suffix can therefore prevent reuse even with a long common prefix. This supports investigating structured input; it does not establish identical behavior for Codex's authenticated backend. [Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching).

The official app-server documentation describes raw-history injection and version-specific schema generation. Those surfaces were checked against the installed portable binary, rather than assumed from the documentation alone. [App-server protocol](https://learn.chatgpt.com/docs/app-server).

Do **not** ship JSON key reordering as a demonstrated cache fix. Do not guess cache keys, add synthetic warmup model calls, weaken immutable request replay, or replace the adapter with hidden persistent history. A supported structured transport is a separate integration with cancellation, ownership, restart and context-reconstruction obligations; its actual cache benefit is not proven here. The shadow auditor has the precise evidence for that focused assessment.

## Audit intake and next work

C215/FULL285 was whole-read, copied with verified hashes and acknowledged; its root mail was then moved into the existing mail archive. It accepts C1201's bounded continuation, final source/test/review binding and cleanup, with no blocking defect. It preserves the missed first-round line-number requirement, declared operator assistance, unchanged ratings and absence of causal speed/learning claims.

The conditional two-slot/32K local profile is the next capacity assessment. Start with the real saved-request sizing path; leave C1200's retention guard and total configured context unchanged. Any later useful live task must measure admission, memory, concurrency and final quality, not merely successful load. Do not rerun the completed cache utility for another green result. No new local run or profile default was started by C1202.

Self-audit: no credentials or real model calls; exact saved-log binding; generated schemas and loopback captures kept distinct from production acceptance; no speculative product fix. Minor offline search mistakes (PowerShell wildcard paths and one overly broad file listing) caused no model retry or product mutation; subsequent searches used explicit files or rg filters. They are tooling overhead, not Qwen failures.
