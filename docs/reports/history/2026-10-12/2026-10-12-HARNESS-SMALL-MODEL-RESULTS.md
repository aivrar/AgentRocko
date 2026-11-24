# Smaller local model qualification - C1018

The existing Qwen3-8B completed the simple direct-chat check correctly in **9.104 seconds**, with one recorded model call and no tools or workflow. The known-URL research task remained **blocked and automatically delivered** after two browser failures. This is not an 8B research or coding pass.

## What ran

One visible UI request asked a fresh Sol 6.1 lead to use a small local worker and independent reviewer to explain `tomllib.load` versus `loads` from the official Python URL. The acceptance facts were frozen first and hidden from the agents. The existing Qwen3-8B Q4_K_M model used two configured 16K slots, only one active worker. Grok independently reviewed. The operator supplied the loaded route, scoped fresh owner and eight-action public-research permission; there were no follow-up prompts or approval clicks. Cold plan/load cost was 158.82/197.53 seconds and is excluded from warm task time.

The worker made two actual page-read attempts, then truthfully said it lacked source text. First: a browser request deadline expired after about 34.5 seconds; the saved failure does not identify its internal stage. Second: global browser resource admission was refused. It also incorrectly said search fallback was forbidden; Grok identified that overstatement. The reviewer cited the host-provided failed-read receipts under workflow context 7, rejected the missing answer, and the lead automatically delivered an honest unverified result. No fake source quotation or false acceptance occurred.

Research warm completion: **409.230 seconds**. Provider-call sums: Sol 172.227 seconds / 9 calls; Qwen 19.058 seconds / 3 calls; Grok 139.757 seconds / 1 call. Reported usage is not billing, cache misses or a causal performance explanation. Large lead context and review time remain expensive.

A separate fresh capability-empty chat owner on the same 8B route answered ?What is 90 seconds in minutes and seconds?? correctly: 1 minute 30 seconds. One ordinary visible Send, one recorded local call (4.834 provider seconds, 3,831 prompt / 327 completion tokens), zero tools/delegates/workflows. This is useful bounded direct chat; the operator selected its route/scope. It does not prove automatic task-to-model routing or broad local orchestration. The earlier Sol baseline had a different capability scope/date/provider; no controlled speedup ratio is claimed.

## Diagnosis and source boundary

These two runs used the exact pre-live hashes for C1015-C1017. The later transport concurrency changes were not imported. The direct-chat screenshot visibly contains the correct result; its activity header was briefly refreshing. R5's missing sourced answer is retained unchanged.

A subsequent no-model app-browser check opened in 2.885 seconds, then refused a public navigation on a 5-second DNS timeout and closed cleanly. Separate bounded system lookups returned the same public addresses in 0.032 seconds on WSL and 10.231 seconds on Windows. These observations show variable DNS latency; they do not prove the first browser startup timeout had the same cause. A fresh source start also exceeded the browser initialization limit before any model retry. Native startup is being isolated with a bounded observation-only trace; another model call is not justified until its browser path works.

## Integrity, audit and next step

The incremental export preserves all 6,086 prior events exactly, validates every hash chain across371 streams, and adds 169 events / 36 verified blobs with no unresolved references. Both prior owners and their failed/completed history remain intact. C104's full letter/report were read, hash-ACKed and archived. It supports the selected C1015-C1017 boundaries and identifies conditional high-fd/DNS-concurrency reliability findings, addressed separately. Legacy news HTTP-status and open-tool textual non-answer limitations remain explicit.

The R5 source process exited zero; its visible browser returned clean with zero remaining resources/workers. The separately restarted diagnostic source/UI remains active, so this is not a claim that all operation resources are stopped. No model files, app distro build, installed delivery or learning activation occurred.

Packet: `artifacts/maintenance/harness-small-research-20261012/`. Key entries: `qualification.json`, both frozen criteria and run files, `r5-export/receipt.json`, `browser-diagnostic.json`, both DNS observations, `pre-live-source.json`, `prior-lead-cost.json`, and visible UI captures. Current roadmap now distinguishes completed source boundaries from qualification limits.
