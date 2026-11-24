# C771: installed Qwen Omni, actual placement and lifecycle corrections

The selected Qwen2.5-Omni-3B text task passed through the visible AR UI on the3090 alone, split across the3090/3060, and with3090/CPU offload. A single-GPU image-understanding task also passed against the exact saved image. This is selected understanding/placement evidence, not completion of the whole creative operation, all Omni variants, a quality benchmark or an autonomy pass. The26-row remaining checklist stays open.

## Acquisition and observed results

One UI search/review/download/license approval/install acquired omni.qwen-omni-3b:18 pinned files,11,989,113,444bytes. A real UI reload retained its installation identity, and the original transaction completed without retry. Operation components-pack-install-c3689051-590c-4d95-b942-883a6e4e3173; transaction tx-5b4be7303a084a1eb3ea6457d3793505. Existing vault credentials were used in place, never copied into evidence.

The fixed text question asked the total duration of three four-second scenes, with temperature0 and64 reply tokens. All three configurations answered12. The image question correctly identified the green background and the complete top sentence, “At last, the little comet was home”, in the existing artifact98aefc405eea6529b600662635251129fce5cbcbe0f5ce86e0ec34e59c94468f. Criteria were saved before the corresponding calls. The image contains historical duplicate caption text; it was used as a reference, not created in this slice.

| Configuration | Recorded model tensor bytes | Durable operation elapsed |
| --- | --- | --- |
|3090 single, text |11,980,035,376 on3090 |10.949s |
|3090 single, image |same loaded worker |8.968s |
|3090+3060, text |6,325,811,280 on3090;5,654,224,096 on3060 |3.208s |
|3090+CPU, text |6,479,976,752 on3090;5,500,058,624 onCPU |4.829s |

These tiny calls differ in cache warmth and do not establish a speed ranking. Split/offload maps include Thinker decoder layers, so they are not merely unused audio components. Model weights remained FP16. Samples every3seconds can miss spikes; NVIDIA whole-device readings include desktop/other allocations and are not per-process peaks. Exact measurements and operation IDs are in comparison.json; only those four durable records were read/exported, with verified hashes. No repeated full-history export.

Historical split private health UUID labels were reversed because sorted physical-map keys were zipped with primary-first UUIDs. Actual logical placement and independent NVIDIA UUID observations establish the correct devices. The source now keys UUID lookup by logical ordinal; the historical evidence is unchanged. Whole-device NVIDIA single/split/offload3090 sampled peaks were12,220/6,368/7,110MiB, respectively; the3060 includes its desktop baseline. Do not confuse these with Torch total-minus-free readings.

## Changes and checks

- Installation: journal listing is observational; stale completion/status from installationA cannot clear replacementB; new dispatch clears stale phase/error/notice.21 Python and29 UI/client cases passed. The real install/reload exercises continuity.
- Runtime loaders: MiniCPM respects the analyzed map/budgets; Qwen7B automatic int4 retains explicit placement. Actual placement is checked before ready. Manual assignments apply to each tensor alias; known Accelerate CPU backing is checked without lazy disk reads; supported bitsandbytes persistent quantization tensors are counted; shared storage is counted once; large uniform mapless inventories reduce before the map bound. Unknown backing/state refuses rather than qualifying it.
- Lifecycle: failed loads drop the candidate and release owned staging without reacquiring the non-reentrant load lock. New supervisors provide an exact per-worker staging directory and remove it only after process death; redirected paths refuse. Graceful native shutdown unloads. Shared caches and other workers are preserved.
- ACE: audio-to-audio/cover/edit/repaint/extend check selected checkpoint tasks before inference and again in the native backend. Only the existing stem modes require a native base model. Unsupported modes return a400-class refusal.
- Resources: hosted-media send reservation now fits the existing8MiB/s default; tested without network or billing. Extension admission wording no longer promises that waiting can fix an above-total request.
- UI: a named animated Omni lifecycle status is visible while loading. Screenshot qwen-load-feedback-current.png was inspected.50 final relevant UI cases pass.
- Catalog/transfer: the Qwen3B estimate rises from8GiB to14GiB because its measured weights alone exceed8GiB. Four older transfer hashes were traced to prior intentional edits before refresh. Existing catalog CPU-success fixtures now provide sufficient memory. The running source loaded the old estimate before this edit; live tests used explicit budgets sufficient for both. Updated catalog/supervisor behavior needs the next normal source restart.

Final followup-final-tests.log:112 passed across the changed placement, loader, cleanup, private-worker, ACE, hosted and extension paths. Other unchanged final runs remain separately recorded: catalog-final-tests.log26 cases and installation observation/UI results above; overlapping counts are not added. Twelve new guard cases reproduce the pre-fix defects. The real installed Torch2.13/Accelerate1.14 probe uses tiny tensors, performs CPU offload and a forward pass, and counts a native QuantState; it passes on final worker bytes. No pretrained model or download was used by that probe. Two existing lint findings remain (unused MODELS_DIR and an older test semicolon); the new test's unused import was removed.

All21 source/test paths have before/after fingerprints and unchanged-line preservation. The current-file placement test was new in C771; an intermediate backup briefly put in originals was moved to a correctly labeled intermediate file before sealing. No earlier baseline is invented. New helper text follows the surrounding LF convention. The served UI's late newline-only change has an exact retained loaded body and normalized-equality proof. No API contracts, routing policy, tool catalog, dependencies, pyproject, installed app or native binaries changed.

## Failures, limits and self-audit

The first actual Qwen load was falsely refused because Transformers5.15 omits hf_device_map for direct single-device loading. The second loaded but its root-module empty object key failed private-health validation. Both are fixed, with real private-client coverage; both failed workers were stopped before generation. Later successful Qwen runs predate the final backing/quantization/cleanup hardening. They are not claimed as a full weighted rerun of that final code; the installed-SDK tiny probe and targeted tests cover the final changes. A new engine run will use the current source after restart.

Operator mistakes are retained: initially treating checkbox value'on' as checked, one wrong accessible-name selection, one disabled chat attempt during the health error, and a browser command submitted after its one-hour context expired. None is counted as a product success. Browser command082 cleanly closed the owned session with zero remaining workers/resources. All five observed model-worker attempts exited. The3090 returned to6MiB used; the3060 desktop allocation was preserved. Source app PID1403 remains idle for the next planned source restart, not claimed shut down. No build/package/activation or paid creative call occurred.

Shadow201401 and205130 messages and complete linked reports were read, exact originals archived, and receipts saved. Source fixes address their scoped placement, installation, prerequisite and staging findings. Native peak host-RAM reservation versus mapped-file RSS remains a specific R11 investigation; registered/persistent weight verification does not prove activation, temporary staging or total process admission. The old C770 loaded component-manager hash mismatch remains an explicit historical custody limitation; new startup hashes do not retroactively resolve it.

Next: continue R06–R11 engine/resource checks, then the saved-project delivery/reviewer loop, final story/music-video quality and remaining control/skill qualification. Installed/native and other-OS gates stay separate and require the applicable delivery/environment. Evidence: artifacts/maintenance/creative-omni-placement-20261008/manifest.json.

