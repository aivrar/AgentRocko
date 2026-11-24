# Controlled normal/default Wan placement probe: C662

One source-app probe reused C658's installed Wan2.2 5B model, same prompts/seed/dimensions/sampler/20 steps, fp16 precision, and unchanged GPU/CPU reservation. Operator changed lowvram to normal, CLIPLoader cpu to default, and the unique instance/operation/output origin. It used AR's first-party public API and one visible governed Edge; no model call, download, build, install, activation or paid media. This is operator-controlled performance qualification, not another independent autonomous request.

The text encoder actually loaded on cuda:0. Engine prompt time was 479.47 seconds versus the earlier 584.10: about 18% lower. Startup was 73.396 seconds; sampling took about 22 seconds rather than the earlier 10.86. Different cold/cache/initialization conditions remain possible. One comparison does not prove causal CPU attribution or a guaranteed gain. No peak VRAM, per-stage time or private-worker byte identity is claimed. The live memory observation had ample available RAM and no swap in use.

Exactly one symbolic submit/one prompt execution/one attempt produced a silent H264 512x320 video, 17 frames at 16fps. Output b835ab76... is 58,433 bytes; exact identity and all 17 frames decode. No perceptual review or native playback-ended claim is made. The last wait failed with comfy.internal_failure after 46.948 seconds. The completed private job was collected once via the UI Refresh status, without regenerating it. The original helper wrongly expected wait to import outputs; its local read-only collector never issued an effect and was stopped after the UI collection. All failures and assistance are retained.

The source log independently shows a TTS heartbeat thread failing on sqlite3.OperationalError at PRAGMA synchronous=FULL. This is not enough to identify the separate wait failure. Public source shutdown reports clean, zero survivors/resources and exact Comfy containment cleanup; the one owned browser closed cleanly. The PowerShell wrapper returned 1 with that thread traceback; native process exit was not separately captured. Do not turn the clean containment receipt into a claim that no background thread failed.

UI completion detail correctly showed one output saved in Media, but the saved-run row still said Active. That stale row is queued for a small projection repair. Setup-only errors are preserved: the first view helper expired before readiness; a guessed route opened Home; a Unicode separator sent through PowerShell became ASCII ?. No production effect was retried. The corrected observed ASCII prefix opened the exact run. Sealed evidence includes the stopped-state contiguous delta with every prior stream head preserved.

Next: diagnose unknown Comfy failures privately without exposing raw error text; fix the confirmed worker connection/heartbeat hazard and stale history-row projection. C660's reported cause race/throttle and sibling delivery notes are carried for targeted repair. CR01–CR10 remain in progress; no broader ASR/reuse/aspect/engine closure.

Evidence: artifacts/maintenance/creative-comfy-normal-placement-live-20261007/manifest.json.

