# C1157: local research follow-through

One fresh visible UI prompt tested the C1154-C1156 changes with two local Qwen 27B researchers, a Sol 6.1 lead and an assigned independent Grok reviewer. The requested comparison of Hermes and Pi remained incomplete. AR delivered that blocked result honestly without another user prompt.

## Observed result

- Both workers ran concurrently on the managed 4-slot, 16K-per-request Qwen route. There were 16 local calls and 9 Sol calls; Grok never ran because Hermes failed its prerequisite.
- Hermes returned an archive-reader call as literal XML at the last, tool-free turn. C1154 rejected it as `invalid_tool_protocol`; it was not accepted as research or executed.
- Pi made real reads and returned a clearly qualified partial answer. Two central quotations were checked against the saved fetched text. It explicitly left tool-exposure/activation details and default-tool controls unverified; this is not a complete comparison.
- C1155 plain-text archive reading was exercised. Pi confused the end of a saved extract with a fetch offset once and got an empty archive page; it did not falsely claim to have read the missing part. Hermes explicitly chose serialized exchange views instead of the new plain-text default.
- One workflow round only: neither C1155 repair paging nor C1156 multi-round terminal guidance was exercised live. No credit is assigned to those branches.
- Automatic final delivery reported the failed Hermes worker, partial Pi output, and absent independent review correctly. Full auto was selected through the UI; no operator follow-up, supplied URLs, answer hints, manual rescue, or expanded permission was used.

## Cost and next diagnosis

Prompt to final saved reply: **397.602 seconds**, excluding cold plan/load. The shorter time than C1153 is not a speed improvement: this run did less work and no independent review. Summed local counters show 121,798 prompt tokens, 11,500 cached tokens, and 2,111 generated tokens; per-call timing sums yield 19.779 decode and 619.168 prefill tokens/s, not aggregate concurrent throughput.

The workers used their seven working turns on discovery, reads and recall. A provider refusal affected one search per worker; Hermes also guessed three missing URLs. The saved envelopes reveal that discovery schemas can displace web reading once recall is present. The next step is an offline, real-selector reproduction and a bounded complete-catalog correction if warranted, not an unchanged live retry. Broad source discovery and answer quality remain open.

## Integrity and cleanup

All 31 source pins still match the launch versions. The export preserves 17,112 prior events in 1,003 streams, adds 279 events, validates all event hashes and resolves 135 artifacts. The normal UI shutdown and browser quit completed; the isolated source app and model processes are gone, source port closed, and all four resource counters are zero. No global WSL shutdown or unrelated workload changes were made.

The startup composition is source-development testing, not an installed-image qualification. One preparation probe assumed optional Linux PSI files existed and was corrected before launch. A read-only baseline-export wrapper timed out while its child finished successfully; its completed baseline was checked and reused. These did not cause duplicate application/model launches or prompts. The helper screenshot named `managed-model-loading` captured the Models connection tab; it is not proof of loading progress. The chat-start and terminal screenshots were visually inspected.

No production changes or new test runs belong to this receipt. The C189 shadow report and its full linked report were read, fingerprinted and archived; identities are in `shadow-c189-full.json`. Ratings remain unchanged. C1156's policy-refused test-folder cleanup remains inventoried in that earlier packet; no alternate deletion was attempted.

Evidence: `artifacts/maintenance/harness-research-qualified-context-20261014/manifest.json`.
