# C1009: research dispatch and provider diagnostics

## Result

The S5c one-message public-research run reached a real local Qwen worker and real DuckDuckGo search. It did **not** finish the requested independently reviewed answer. Rocko automatically delivered a blocked result in 403.469 seconds, with no follow-up prompt or manual approval. The normal UI released its exact owned model afterward; zero active invocations and zero contained processes remained on that route. The source app remains open for the next format gate.

The first search returned ten links including the official Python copy documentation with relevant snippets. The next returned no matches. Six subsequent searches failed with the old transport's generic non-200 error. Eight effects were auto-approved; the ninth proposed search was correctly refused at the shared limit. The worker never saved its final explanation, so no reviewer ran. This combines useful initial evidence, poor worker stopping behavior and external provider failures. It is not proof that the local worker lacked permission or that research is complete.

The final lead message honestly reported failure but overemphasized missing approval. Its count of six failed/two successful tool calls is accurate; one successful response had zero matches. No HTTP status was preserved for the six old failures, so do not label them 202, 403, 429 or bot challenges without evidence.

## Source corrections

1. Bounded HTTP transport now retains the numeric refusal status. Search adds a static provider-specific explanation and an explicit alternative-provider/stop hint. It never includes remote response bodies or headers in the error and does not retry or switch providers automatically. For 202/403/429 it advises against repeatedly changing queries to retry the refusal. Successful results, DNS/redirect restrictions, cancellation and H2 ownership stay unchanged.
2. C95's fresh-dispatch cost gap is corrected. Research checks the canonical message grant immediately before each new uncached provider call. Revoked/expired grants prevent further inference. The first turn of each new attempt/repair also requires remaining effects; a later turn may synthesize an answer after the last allowed search. The actual search effect still independently revalidates and reserves permission. Cached observations and completed workflow replay do not become new authorization requests.

No routing version, tool definition, discovery catalog, published API, provider default or task grant is changed. The callback is absent for other roles. No new authority, resource ceiling, download or model load is granted by either fix.

## Verification and self-audit

Eight changed/new source/test files are itemized with originals and final hashes in `artifacts/maintenance/harness-swarms-20261012/research-final-source-changes.json`. Unchanged line endings are preserved. All relevant production/test bytes were final before these runs:

- Three provider-refusal regressions fail before; 39 search/HTTP/browser-research cases pass after.
- Five new dispatch cases fail before and one preservation case passes before; 27 final research permission/preflight/workflow/dispatch cases pass after.
- 21 related mediated recovery/cancellation cases pass.

These are 87 distinct final targeted cases, not a full suite. No tests were repeated just for totals. Self-audit is `research-self-audit.json`. C95 was read in full, hashed in `shadow-C95-ack.json`, then its exact letter was archived. Delivery-root expiry remains subject to existing owned-root and effect checks; no root field was invented on saved task references.

The live S5c run used C1008, **not these source corrections**. The two new behavior changes are source-tested only. No new model retry was made merely to force a research pass.

## Evidence and efficiency

`qualify_s5c.py`, `s5c-qualification.json`, `s5c-research-run.json`, and `s5c-export/` retain the exact result. The incremental export preserves all 4,815 baseline events, adds 194 events across 290 streams, verifies every chain and 40 new blobs, and has no unresolved artifact reference. It also includes setup-only activity, not extra model tasks. Prior full histories are referenced rather than re-exported.

Grok: nine calls, 320.141 provider seconds, public counters 328,418 prompt / 16,265 completion / 392,555 total. The total exceeds those components by 47,872. This discrepancy is preserved without claiming a billing, caching or provider cause. Local Qwen: six calls, 62.044 provider seconds, 32,681 prompt + 619 completion = 33,300 total. Warm request time excludes cold load.

The terminal screenshot was inspected: the app is Ready and has four messages, but its scroll position shows the earlier background acknowledgement. The exact final message is established by the saved transcript, not that screenshot alone.

## Remaining work

ExL3 and HyperQwen worker gates have frozen copies, criteria and bounded ordinary UI requests. The previous ExL3/HyperQwen qualification used separate managed test roots; this harness state lacks those components. The first ExL3 plan therefore refused before any model call. Its normal UI package installation is now underway; no full distro build/install/activation is involved. Do not claim no component setup was needed. Each model will load alone under fresh resource admission. Model quality and supported runtime availability remain separate ratings.

Bonsai's earlier passing edit used private 285542d code and a launch bridge. Its current managed Prism lock is e8fd209 and the managed pairing already failed; `bonsai-managed-disposition.json` records why that lane is not being rerun or silently credited as qualified. No private bridge is added.

Useful autonomous learning remains unproved. `learning-disposition.md` explains why this wave's product fixes should not be disguised as learned skills or trigger an unmotivated expensive experiment. The remaining format gates, consolidated ratings and final cleanup continue.
