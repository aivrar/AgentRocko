# C1138: bounded local throughput check

The dual-GPU baseline completed one ordinary visible UI request correctly. The planned single-3090 comparison did not run: after correcting an operator configuration omission, AR deferred it for host RAM headroom. No comparative improvement or rating increase is claimed. Source was unchanged; no build or download occurred.

## Observed result

Same stock Qwen3.8-27B Q4_K_M configuration as C1137: four configured slots, 16K per slot, 2:1 split over the3090 and3060. One fresh sterile chat, one Send, no tool calls, exact JSON array0..127. The saved screenshot visibly shows the answer and Turn complete; its activity banner was separately checking status, so it is not proof every UI status settled. Transcript and activity records confirm completion and no active request.

- Engine decode:404 tokens /16.982579s =23.789084 tokens/s.
- Engine prefill:3910 tokens /4.682176s =835.081808 tokens/s; cache_n0.
- Adapter latency21.685287s; Send to saved final28.011347s.
- Cold preparation separate: plan287.376615s, load235.222092s. No claim this isolates model hashing/import/load causes.
- Baseline released in1.410133s through AR's managed route release.

The candidate kept the same model/options and four16K configuration except GPU placement and reservation. My first candidate plan omitted required engine_options.tensor_split and returned400 before load. The corrected single-GPU value is[]; the preserved invalid original and failed response document this setup error. Its next plan returned409 in2.078902s: Windows host required21,474,836,480 bytes, available19,876,385,588 bytes. No candidate model load, chat owner creation or message occurred; limits were not reduced and admission was not retried. The model_calls initializer in run.json is not a measured count; the single model.execution.completed event establishes the actual call count.

## Verification and limits

Twenty source pins are unchanged (fifteen captured at launch and five additional engine pins during setup). All15,511 previous events across917 streams remain exact prefixes;17 new events have valid chains. No artifact references were unresolved. The initial analyzer expected mediated tool events, but this sterile tool-free chat uses model.execution.completed; analyze_deferred.py correctly attributes that saved response and its exact request-ID engine observation. It performs no model execution.

Normal UI shutdown and AR browser quit completed. Cleanup found no owned source/llama process, closed source port, all four broker active counts zero, unchanged resource configuration, and no remaining browser workers/resources. No global WSL shutdown or Omni mutation. This is one short single-active-request measurement, not full-context concurrency, peak-memory, statistically repeated performance or an optimized-profile proof.

## Continued operation

C1137's autonomous recovery is proven but closure remains expensive. Shadow C174's additive review identifies a rotating earlier-read working set despite retained latest results and test receipt. Next: replay those exact snapshots, check bounded distinct-read retention before any production change, preserve effects/permissions/archives and old reconstruction. No extra model retry/turn budget. Broader objective remains active; ratings unchanged.

Evidence: artifacts/maintenance/harness-single-gpu-check-20261014/manifest.json. Includes original/corrected configurations, complete requests/refusals, transcript, screenshot, engine timings, source pins, incremental history proof, cleanup and shadow mail custody.
