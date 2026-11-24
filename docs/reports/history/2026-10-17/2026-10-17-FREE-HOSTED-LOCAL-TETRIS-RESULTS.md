# Free hosted endpoints with a local standby — C1231

This source-only exercise succeeded: Rocko created a sub-orchestrator, the free hosted author was throttled, a second free provider wrote the game, and local Qwen completed independent review and a repair loop after the hosted reviewer failed. A separate follow-up then used Groq successfully again. No paid API fallback was configured or used.

Playable preserved output: `artifacts/maintenance/free-local-tetris-failover-20261017/game-final/index.html`. Keep its adjacent `style.css` and `game.js` together. These are exact captures of the reviewed copy, not the unchanged placeholder files in the source fixture.

## Actual run

The isolated source UI used the existing portable **Codex 6.1 Sol** as the strong parent/coordinator. Delegated routes were **Groq gpt-oss-20b**, **Gemini 3.5 Flash Lite**, **Cohere Command A**, and an AR-managed **Qwen3.8-27B Q4_K_M** local standby. Groq/Gemini were labeled free and Cohere trial using the supplied accounts; monetary balance remains unknown. OpenRouter, DeepSeek and other paid API routes were absent.

1. A real UI setup request made Rocko create `tetris-free-pool`, bound to `free-tetris-copy`. Operator provisioning had materialized the three-file copy and configured the account routes beforehand.
2. Default sharing made the child readable but did not authorize the user's chat publishing. A first task send was correctly refused before model execution. Rocko's sharing-repair attempt exhausted contract discovery, including an oversized contract result, without applying a grant. I applied the existing exact **user** read/publish/send grant through the normal first-party API. No model capability or file permission was widened. This setup assistance is a limitation of the exercise, not a zero-click onboarding success.
3. Through the visible UI I granted **16 writes to exactly three copy files**, no test commands, and selected Full auto for the task. Rocko created its workers, standbys and reviewer, previewed the plan and started the workflow. No subsequent development or repair prompt was supplied for the game.
4. **Groq returned a real HTTP 429**, with `Retry-After: 16`. The pool recorded the rejection and the workflow selected the explicitly authorized Gemini author. No completed write was replayed.
5. **Gemini wrote all three game files.** Cohere returned an invalid review finding about its own alleged unauthorized model identity. This was model output, not an HTTP authorization refusal. AR rejected its invalid finding scope rather than accepting a verdict or treating its prose as trusted account state.
6. The coordinator automatically created a linked review workflow carrying the exact saved author output. It preserved the implementation, selected local Qwen as reviewer, and avoided conflicting author/reviewer backups.
7. Qwen requested a JavaScript change; Gemini made one exact replacement, and Qwen approved the revised files. The recovery workflow finished **accepted**, with no further operator prompt and no test runs.

There were **four successful workspace edits** in total: three initial file writes and one JavaScript replacement. All used the original single workspace grant. HTML and CSS were not regenerated. The original blocked workflow remains blocked in history; acceptance belongs to the linked completion.

## A route returning to service

After the game completed, I sent one separate, explicit read-only follow-up asking the coordinator to check whether Groq could be used again. This was a reintegration qualification, not assistance to finish the game.

Rocko checked current eligibility and gave Groq a small source-excerpt task, with Gemini standby and independent local Qwen review. **Groq actually answered; no standby was needed.** Qwen correctly rejected the summary's claim that Space starts the game, and Groq corrected it. The follow-up finished accepted. No game files changed.

The distinction matters: a route becomes eligible after its cooldown, but AR cannot know that account allowance has reset without a subsequent real response. This test proves reuse for that new assignment at that time. It does not prove a daily/monthly allowance reset or an always-on quota watcher.

## Local capacity and adaptation

The normal admitted stock CUDA llama engine loaded the existing Qwen27B weights on the **3090 only**, with reasoning off, Q8 KV and **65,536 total context across two slots**. Runtime `/props` readback verified **32,768 per request and capacity two**. Health, native ownership and resource admission were ready before the game task began. The 3060 was not assigned to inference.

The local load plan took **268.07 seconds**, and the admitted native load took **247.85 seconds** on this storage. Those are cold verification/loading costs, separate from task inference. One observed local call decoded about 33 tokens/second and prefilling was about 900 tokens/second; these are individual observations, not an engine ranking. The live review calls were sequential; this exercise does not claim a two-active-request throughput benchmark.

Requests use each selected executor's actual context limit. A backup does not inherit a larger hosted window or transfer another model's KV cache. Required data must fit, and insufficient routes are refused. Two Qwen slots remain the same model: if Qwen authors work and no other reviewer is available, two slots cannot establish independent review.

## Failure coverage and the small fix

Four controlled cases passed, separate from live account evidence:

- Two free-route failures select the authorized smaller standby, with completed peer work retained.
- Malformed responses and silent/time-out failures can select a configured standby.
- With no eligible route, the workflow blocks once; resume does not spin or create duplicate calls.
- A later new assignment can use a route after its simulated cooldown. A focused follow-up extended this case to prove an actual HTTP200 dispatch after the simulated reset, not just an eligible status.

These fixtures did not deliberately drain real accounts. Their standby was deterministic; the real local model's participation is proven separately by the live game/reintegration reviews.

A real recovery omission was found and fixed in `workflow_failure_recovery.py`: HTTP **402** and **410** now permit an **explicitly authorized fallback**, without retrying the same route. They are not automatically labeled quota exhaustion. Both new regression cases failed before the change; **56 relevant recovery/preview tests pass** afterward. The existing permission, terminal-evidence, no-mutation-replay, model-independence, context and round/deadline checks remain intact.

The live source process started before this two-status change. Thus HTTP429 recovery and the live workflows use the unchanged existing path; HTTP402/410 behavior is proven by the final regression selection, not claimed as a live provider event. No tool schema, routing policy, catalog definition, dependency or UI product code changed.

## Browser checks and honest review limits

I used AR's own governed Playwright to play the exact captured game in one visible browser at a time: start, keyboard movement/rotation/soft and hard drop, touch rotation/drop, pause/resume and restart. A useful screenshot is `game-browser/game-playing.png`. The final game and its controls worked in that check. Exhaustive row-clear, SRS and browser/platform qualification are not claimed. The agents did static review only, exactly as their final report says; my browser check came afterward.

The self-audit found a false-positive reviewer claim. Qwen said the original wall-kick loop could run forever on negative offsets. Its alternating offsets already reach a positive exit bound. A bounded isolated check on both original and final functions proves termination for the actual piece widths. The accepted change narrows the kick policy; it is **not a demonstrated infinite-loop repair**. Current gameplay passed, but this finding must not be credited as a genuine caught hang. Qwen's later Space-key correction was source-backed and correct. Model reviews are useful evidence, not infallible proof.

## What happens when everything is limited

- A trusted HTTP429 starts a route-local cooldown. Timeouts, malformed protocol and invalid review content remain separate outcomes. Provider prose cannot grant permission or establish account balance.
- An available, explicitly authorized standby may take new safe work. Completed mutations are never blindly replayed; uncertain or write-bearing failures need inspection/continuation with the saved files and existing authority.
- If every eligible hosted and local route is unavailable, the bounded workflow stops with its work and reason preserved. It does not silently use paid credit or promise automatic resurrection of a blocked/expired workflow.
- Cooldown expiry permits future selection; it does not switch a running inference stream back to a hosted model. A lead can inspect fresh status and select a ready free route for a later assignment, as this run demonstrated.
- If only the same local author model remains, independent acceptance must wait for a different reviewer. An explicitly configured future schedule is different from an indefinite retry loop; no such watcher was added here.

## Custody and cleanup

All **45 saved streams / 763 events** verify, along with **318 content-addressed artifacts**. Three workflow creations have three run intents and terminal records: one original blocked workflow and two accepted completions. All four prepared file edits have successful receipts; there is exactly one workspace grant and four consumed write attempts. The final source-broker export has **22 released workloads and no active ones**.

The local model was released through AR, its native process count reached zero, the source UI was shut down through its UI, all three browser sessions closed cleanly, the tiny static server stopped, temporary Linux state/login copies were removed, and the model volume was normally unbound/detached. The 3090 returned to zero allocated memory in the observed final check. Only the owned test distro was terminated. Five current Windows test-cache folders were removed using exact verified paths without force. No app/distro build, new model download or engine installation occurred; the normal installed profile files were not edited.

The supplied API keys were not found in checked evidence or temporary Linux state before removal. Vault/master-key files and CLI login profiles were not exported. Earlier setup refusals and helper mistakes are retained, including missing stock-next metadata, a lost WSL bind, incorrect source-relative paths, empty conversation history and one shell quoting error. They are not attributed to model quality.

Plan: `2026-10-17-FREE-HOSTED-LOCAL-TETRIS-PLAN.md`.
Evidence: `artifacts/maintenance/free-local-tetris-failover-20261017/`.
Official background: [Groq rate limits](https://console.groq.com/docs/rate-limits), [Gemini troubleshooting](https://ai.google.dev/gemini-api/docs/troubleshooting), [Cohere trial limits](https://docs.cohere.com/v2/docs/rate-limits). Account behavior is still established by the saved live responses, not inferred from these pages.
