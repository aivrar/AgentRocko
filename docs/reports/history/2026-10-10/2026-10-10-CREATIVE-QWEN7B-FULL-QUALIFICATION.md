# C886: full Qwen2.5 Omni7B GPTQ backend qualification

The complete official GPTQ checkpoint passes a bounded text and image check using the exact disposable C885 candidate. This is a real full-model load on the 3090, not another tiny fixture. The candidate is **not installed** in AR's shared Python, and this does not claim an installed-worker or model-orchestrated UI inference pass.

The source catalog's 6 GiB GPTQ estimate was disproven by the measurement and is now 10 GiB. This is a conservative planning floor, not a guarantee for arbitrary prompts, image sizes, concurrency or other quantization kernels. The variant's confidence remains deferred. Other optional engine/mode gates and the user-deferred Moshi scope remain explicit in the full checklist.

## Download and visible UI

- Used AR's source app at port10218 and its BrowserControlRuntime with visible installed Edge, one window at a time.
- Models → Install reviewed the base package at20.8 GiB; that download was not approved. Models → Library searched for the exact GPTQ repository, selected GPTQ, browsed files and reviewed the full snapshot instead.
- Downloaded all20 files of `Qwen/Qwen2.5-Omni-7B-GPTQ-Int4`, about11.8 GiB, pinned to `6d33b6bb5114a84de7efd38310779242520e7d4e`, using the UI's confirmation and Start reviewed download controls. No shell/HF-library weight download was used.
- The first confirmation `check` action timed out and AR closed that browser; Start was not reached. A new single browser showed zero queued downloads. An ordinary click then checked the control and the download completed. This does not establish a product cause for the first timeout.
- The UI reached44 downloaded files and0 downloading (24 already present plus20 new). All20 AR completion receipts, file sizes, snapshot identity and the four-shard index were checked. Receipt digests are retained; no redundant independent full-file rehash is claimed. The same receipts and size/mtime facts remained unchanged after inference.
- `download-complete.png` was visually inspected; it shows the selected repository's shard cards and collapsed activity/downloaded sections. Completion counts come from the saved DOM and receipts, not from visible text in that screenshot alone.

The snapshot remains in AR's shared Model Hub cache. It has not been silently copied or linked into an Omni package. Its exact location and receipts are in `first-download-inventory.json`.

## Full-model test

One model attempt ran and passed; it was not repeated. `first-executed.py` is the immutable child source actually launched, SHA256 `6d9b533d3b88745b214e152d14fa2a6086a6b7690bd645d90fff2c55b5f0d3f1`. Acceptance criteria were written before execution.

The candidate is GPTQModel4.2.5 plus the three initialization-import adaptations and buffer-shape check, and Optimum2.0.0 plus the keyword-argument correction. `first-candidate-patches.json` records every original/final fingerprint. Installed Torch2.13.0, Transformers5.15.1 and Python3.14.7 were used without a shared dependency change, virtualenv or metadata-discovery substitution.

The test explicitly selected eager Torch, FP16 and the 3090. It loaded the Thinker with speech output disabled, matching AR's advertised text/image adapter scope. It contains196 quantized linear layers; no parameter or buffer remained meta. Load warnings concern unused `talker`/`token2wav` weights, which are present in the full official snapshot but deliberately excluded from this adapter.

| Observation | Recorded result |
| --- | --- |
| Setup/imports/processor before model load |75.892 s |
| Actual model-load interval after that |15.192 s |
| Text prompt: reply with exactly READY |`READY`,2 output tokens;16.544 s generation |
| Synthetic224×224 blue background/yellow circle |`Blue and yellow.`,5 output tokens;6.408 s generation |
| Model tensor bytes |8,215,365,456 |
| Peak Torch allocated / reserved |8,647,163,904 /8,753,512,448 bytes |
| Peak process RSS |9,667,137,536 bytes |
| Whole parent preparation/run/cleanup |133.662 s, exit0 |

These are cold-process observations with recently downloaded, potentially warm filesystem data. They are not a cold-disk benchmark or universal memory/throughput bounds. The two short prompts do not establish general image quality, audio/video understanding, long-context capacity, concurrency or autonomous orchestration. Six named Torch initializer functions and `PreTrainedModel.init_weights` retained identity on this selected successful path; C885 separately covers the selected malformed-shape failure.

The source explicitly disables Torch compilation; Dynamo counters were empty and the temporary Inductor cache contained no files. The upstream “compilation triggered” line denotes entry to its wrapper and is not evidence that compilation occurred. No native compiler or app build was launched.

## Resource admission and cleanup

The probe used the source app's real shared resource broker and unmodified Windows/WSL pressure guard. It reserved24 GiB RAM,20 GiB3090 VRAM and two CPU cores, held the shared cold-load phase, limited Torch allocation to18 GiB, watched process RSS against24 GiB and imposed a900-second total execution limit. Existing safety margins were not reduced. The source app remained running; no3060 model was loaded.

The native runner waited for the exact child and confirmed its process binding stopped before the parent released the cold-load phase and reservation. The disposable Linux candidate folder was removed. Post-exit GPU observation shows3090 at6 MiB/0%; the3060 desktop remained active and was not targeted.

The source app was shut down through its visible confirmation dialog and its parent completed with exit0. AR browser cleanup reported zero remaining workers/resources and its parent also exited. The final read-only OS/broker observation found no matching source/TTS/probe process, no listeners on10218/10228, no active/cleanup-required workload, no active process/activity binding and no cold-load phase. It retains four historical expired and1,583 released workloads; these were not erased.

The first cleanup-observation helper assumed `ss` was installed and failed before writing its output. The corrected helper reads `/proc/net/tcp` and `tcp6`; only observation was retried, not model work. The failed helper is retained. Windows pytest temporary folders remain, as do the older policy-rejected folders; they were not removed by an alternative command.

## Necessary source correction and focused checks

Only `config/product/omni-engines.json` and `tests/foundation/test_omni_quantized_prerequisites.py` changed in product/test source. The GPTQ variant estimate moves from6144 to10240 MiB. AWQ, base weights, permissions, routing and installed dependencies are unchanged.

A regression using the real management service shows an8 GiB device with its normal reserve was previously advertised ready despite being below measured model needs. It fails on the old catalog, then passes after correction. A12 GiB fixture remains eligible for planning; neither fixture claims native qualification. Refusal precedes supervisor construction and leaves no process/configuration/reservation effects. All53 cases in the prerequisite, engine-catalog and placement files pass on their final bytes in6.32 s; Ruff is clean. No broad suite, successful prior model test or UI suite was repeated for this catalog-only change. The changed estimate is source-tested, not newly served in a restarted UI.

## Audit and exact next boundary

Fully read and archived shadow letter021301 and its complete C885 loading-qualification report. C885's narrow acceptance and numerical limitations are retained. The new full-run helper was statically checked before launch; a temporary-child path assumption was fixed before any execution. Minor early UI locator mistakes had no download effects. During shutdown the bounded DOM snapshot omitted the open dialog; its real screenshot and geometry identified the confirmation for a fresh-screen-checked click. This is operator automation, not a model's discovery success.

`dependency-delivery-proposal.json` provides the concrete candidate set, exact patches and existing dependency edges. All rechecked installed edges still fit. Remaining before normal UI use:

1. Package the exact adapted GPTQ/Optimum bytes with pinned provenance through AR's existing shared dependency path. Keep eager Torch explicit; AUTO/native/Triton kernels are not qualified. Do not use an arbitrary local version label or a production `sys.path` workaround.
2. Deliberately handle upstream build/dev dependency declarations (including random-word's testing/formatting dependencies) instead of silently installing a loosely resolved set. No existing shared dependency downgrade is needed by the selected metadata closure.
3. Bind the reviewed Model Hub snapshot through AR's normal Omni package mechanism, then perform one bounded UI load/infer/stop check against the delivered packages. The disposable probe does not replace that check.

No app package, installed backend, activation or shared dependency change was made. This completes the requested full-checkpoint qualification boundary; it does not close delivery or the other optional-mode gates.

Evidence: `artifacts/maintenance/creative-qwen7b-full-qualification-20261010/manifest.json`.
