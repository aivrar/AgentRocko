# C1159: visible research qualification and failure boundaries

The C1158 tool-selection correction is exercised: both public web tools were present on all 14 working Qwen requests, and both final requests correctly had no tools. The requested research comparison did not finish. No rating increase or broad research qualification is claimed.

## Two separate attempts

A: one visible UI Send to Sol6.1 low. Three model calls completed; call4 timed out after roughly120s, before any workflow or local call. Three agent-creation receipts remain in the failed chat's saved-work panel. This is not a Qwen failure.

B: a separate fresh Grok low lead, identical natural prompt and32-action public-research permission, reused the loaded Qwen27B4x16K route. This is operator-selected route substitution, not automatic recovery or one overall successful attempt. No URLs, source answers, worker graph, reply hints or follow-up prompts were supplied. Grok chose the graph and2800-token worker allowances. Lead and reviewer share Grok; the intended reviewer is distinct from the Qwen authors.

Both Qwen workers ran concurrently, with167.636s caller-level overlap. This does not prove overlapping GPU kernels. Both returned readable, explicitly incomplete reports. Fourteen public actions were used:7 searches and7 page reads. DuckDuckGo202, verification pages, DNS timeouts, one404 and navigation/cleanup errors left only one successful primary page window:6017 characters of the Pi repository's12124-character extracted page. Neither worker reached the detailed mechanism documentation in the hidden operator oracle. Hermes also made4 searches despite its lead's3-search instruction; that instruction was not a separate enforceable grant.

The Grok reviewer timed out twice, approximately120.18s each, under the lead's single same-model retry. Both exact worker outputs were preserved; no worker reran. No independent verdict exists. On automatic completion the lead inspected saved state, created c1159g-tool-vis-2, and paused while asking approval for run_workflow. That new plan never ran. The operator opened the exact request, cancelled the paused completion through Stop response, then shut down through the UI. This was not automatic final delivery.

## Measurements and integrity

30 completed observations:3Sol,11Grok lead/delivery,16local, plus3 provider timeouts (oneSol/twoGrok reviews). Qwen counters:27986 prompt,46122 cached,1902 generated tokens; summed per-call prefill616.31tok/s and decode29.25tok/s. These are not aggregate concurrent throughput. The226.315s saved assistant reply was dispatch;771.307s marks the paused observation boundary, not completion. The different lead and failed network make this unsuitable for matched speed comparisons.

Cold plan230.887s and load223.904s were separate and performed once. All31 source pins match. All17391 prior events across1015 streams remain exact;352 new events and82 referenced artifacts verify. The two worker outputs are2799bytes/09dcb554... and2399bytes/82b74887.... See qualification.json for full identities.

The visible UI showed team-working, then blocked/waiting-approval, then cancelled. One owned Edge session closed cleanly. Source app/model processes are gone; all four broker active/reserved counts arezero and resource configuration is unchanged. No installed app, distribution build, activation, unrelated WSL stop or credential copy.

## Confirmed diagnostic bug and next work

The offline real-runtime probe reproduces BrowserResearch masking BrowserControlCancelled with BrowserControlNotFound during cleanup after the runtime already closed its owned browser. Its driver closes and session list is empty. Fix this narrowly next; retain original cancellation/timeout and never turn failed cleanup into a successful page.

One separate OS DNS lookup per affected host on Windows and WSL succeeded later in under0.2s. This does not identify the earlier DNS cause or justify DNS settings changes. Do not repeat the expensive model task unchanged. Inspect the completion-turn decision and exact authority context offline before changing its behavior; do not widen grants to make this run pass.

C190 full mail/report were read wholly and the mail archived exactly; identities are in shadow-c190-full.json. This receipt includes no source change or pytest suite. The offline cancellation and DNS observations are distinct from the live qualification.
