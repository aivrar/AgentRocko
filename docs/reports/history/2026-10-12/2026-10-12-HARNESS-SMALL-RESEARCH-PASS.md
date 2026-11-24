# C1020: one-request 8B public-source research

R6 completed a known-URL research assignment through the visible source app. Qwen3-8B read the official Python page, Grok independently approved the answer against the host-saved page receipt, and GPT 6.1 Sol delivered the final answer automatically. No follow-up prompt or manual approval was needed. This is a bounded research pass, not a general 8B coding or autonomous fact-discovery qualification.

Packet: `artifacts/maintenance/harness-small-research-retry-20261012/`.

## Request, evidence and assistance

The normal UI prompt asked for two short bullets distinguishing `tomllib.load` and `tomllib.loads`, including the file mode and a source link, using a small local worker and independent reviewer. Acceptance criteria were saved before Send. The answer correctly says `load` accepts a readable binary file object opened with `rb`, while `loads` accepts a string containing TOML.

The operator prepared Sol/Grok roles, the existing Qwen3-8B-Q4_K_M route with two 16K slots, and an eight-action public-research grant. A successful no-model native browser preflight warmed the browser/DNS path before R6. The operator supplied the known URL, but did not send the hidden oracle or an answer to AR. The lead itself included the expected facts in its worker assignment. These facts limit what the trial proves about independent discovery.

The local worker made one successful `web.read_page` call, then two unnecessary discovery calls, then answered. The source response was HTTP 200, 7,116 characters, untruncated. Grok received workflow-context-7 host evidence, not only the worker's quotation. It approved the two claims with concrete source reasoning. Sol delivered the accepted result without intervention.

| Evidence | SHA-256 |
|---|---|
| Captured source text | `697df0f64b9883ae97954813ecad6365bb2b568e47d27e27bb2123b80e26ccd9` |
| Worker answer | `211fbc952da70b69955a10f5f98fbe22c7c2e680bca484e13fc8b871a886f030` |
| Independent review | `3874248b8a0dac42f695b8563108f1b6c189d3a4dca5662c1d62817e7bbf9f00` |
| Combined review evidence | `6a6f377a26bb4cfff6ecda0edd4b91014eaf9165387968309c076d9fe970d1fd` |

The incremental export preserves all 6,255 earlier events exactly, adds 147 events, validates 383 stream heads and retains 37 new verified blobs with no missing references. R5 remains blocked; no historical result was rewritten.

## Cost and UI

Warm Send-to-final time: **239.049 seconds**. The page read took **5.983 seconds**; its traced driver opening took approximately 0.545 seconds. This warmed sample does not resolve the earlier cold-start failures.

| Role | Calls | Provider seconds | Reported total tokens |
|---|---:|---:|---:|
| GPT 6.1 Sol lead | 8 | 140.689 | 424,685 |
| Qwen3-8B worker | 4 | 24.296 | 23,597 |
| Grok reviewer | 1 | 61.265 | 25,331 |

Provider sums are not a serial wall-time partition or billing estimate. Separate plan/load calls took 105.043/99.586 seconds; they are excluded from warm task time. No matched throughput comparison was performed.

The final UI was inspected after scrolling to the accepted answer. Both bullets and the accepted status are visible. The source is displayed as literal Markdown link text under the intentionally limited chat renderer; clickable public citations remain a usability limitation. Initial terminal screenshot was above the final response, so `r6-final-visible.png` is the relevant visual evidence.

## Cleanup and limits

The app was shut down using its visible confirmation, and the source process exited zero. The controller reports zero remaining workers/resources. A subsequent owned-distro process listing contained only init/relay and the observation command, with no app, local model or browser process. Portable credentials were used in place, not copied. No distro build, installation or activation occurred.

The source-only startup composition and observation wrapper are disclosed in `source-boundary.json` and copied under `source-observation/`. They do not qualify the installed launcher. The later C1021 changes were made only after R6 ended and exported; R6 does not test them live. `pre-live-source.json` identifies its actual code.

The first offline qualifier guessed two Qwen calls and failed; inspection showed four, including two discovery calls. The corrected qualifier verifies and reports four. This was an evidence-helper mistake, not an additional model run.

This pass supports small, coherent public-source work with a capable lead and independent review. Search discovery, broad 8B coding, useful learned procedures, arbitrary websites and other hardware remain unqualified.
