# Paused for Codex CLI restart — September 21, 2026

Paused at the user's request at 19:46 UTC. Direct Codex implementation remains
authorized on resume; do not use AR to author the remaining work. Follow the
Efficiency, Scope and Testing rules and the full readiness scorecard.

## Safe stopped state

- Image477 finished successfully in **1,612.589 seconds**. Qualification and
  activation have **not started**. Do not rerun the build.
- Installed/native-accepted application remains **source476 on image472**.
- Native AR was shut down normally with all four owned resource counters zero.
  The builder exited normally and cleaned up its processes. Final inspection
  found **zero workspace app/helper processes**, **zero running AR WSL
  distributions**, and **closed ports10190 and9229**. No forced kill was needed.
  The active Codex/tool ancestry was excluded so this checkpoint could be saved.
- No model/provider trial or additional product edit was made in the final
  continuation. Source478 deployment helpers were prepared, not executed.
- Existing workspace changes, model files, generated media, build candidates and
  rollback data are preserved. No cleanup, reset, commit or rollback was issued.
- Machine-readable stop evidence:
  `artifacts/maintenance/port19-pause-20260921/pause-state.json`.

## Image477: built, awaiting qualification

Candidate: `build/portable/AgentRocko-0.1.0-20260921-122031`.

Build ID: `build-74a2e155dcd38566fe76b477c3b7c91c6e1fb7e2f868ef7ca142ed13df7a0a2f`.

Frozen source manifest SHA-256:
`ed91381fa581d8dca96fa9f11c6e1741d6f57fe80a470f0c1d0097e5f792422f`.

Canonical receipt identity (not the raw receipt-file SHA):
`c300ee7f6dbf93125246f46ec3b2c5033d1d0f4444b7bb4f8cb422b7318317f8`.

Evidence and helpers: `artifacts/maintenance/port19-delivery477/`.
The immutable `source/` has2,866 files and18 overlays. The copied-state build
request leaves the live component state unchanged. The Python graph remains474
packages; no new Python dependencies were added.

Changes include managed F5 with explicit local Vocos, Chatterbox English and
Parler Mini1.1 content packs, stricter required local files, and simpler Media
header copy. Remote download sizes are1.403GB,3.192GB and3.767GB respectively;
the large checkpoints have **not** been downloaded. Installed API/local-tokenizer
checks pass. Pack qualification does not claim weighted inference or GPU success.
Keep Parler's observed nested configuration-type warning as a qualification limit.

## Source478: tested, awaiting deployment after477

`artifacts/maintenance/port19-source478/checks.json` is the status record.
Use **overlays-final/** and **overlay-manifest-ready.json** (five files), not the
earlier four-file manifests. It adds donor strength curves for brightness/contrast,
exposure, saturation and hue. Grade curves run before the final color key and
recompute its mask. Other unsupported geometry/key animations remain rejected.

The UI ordering bug is fixed: new compatible animations insert before an active
key instead of after it. Unsupported clip/inherited-key combinations show an
explanation and cannot be prepared.

Passed evidence to reuse:

- Windows:160-frame grade comparison,20-frame mask-change render and retained
  negative cases; focused UI behavior checks pass.
- Linux: three matching compiler cases passed19.15s, wrapper20.658s,
  `linux-final.json`. The first attempt lacked pytest; the corrected run used
  existing `port19-source456/qa-python` without installing QA packages into AR.
- Ready deployment helpers: `prepare.py`, `shutdown.py`, `install.py`, `launch.py`.
  These preserve the477 build/catalog/package guards. The launch helper reads the
  actual477 `runtime_identity` receipt. No478 prepare/install/launch has run.

## Resume in this order

1. Read this checkpoint, the root scorecard's consolidated PORT19 table, and
   `port19-delivery477/build-result.json`. Verify no subsequent receipts appeared.
2. Run `python -B artifacts/maintenance/port19-delivery477/qualify-candidate.py`
   once. It runs Fresh, Relocated and Mixed sequentially. Inspect progress before
   any recovery; never replay a passed profile.
3. After all three pass, run
   `python -B artifacts/maintenance/port19-delivery477/activate-qualified-candidate.py`
   once. It performs guarded catalog upgrade, replacement and normal launch.
   A retained-data replacement is lengthy I/O, not ordinary cold-start latency.
   Image472's replacement took4,247.71s; do not blindly relaunch if observation ends.
4. Verify477 installed sources using its `verify-installed-source.py` under
   isolated WSL Python, and native Ready using `observe-normal-ui.py`. View the
   screenshot. All477 helpers already exist.
5. Prepare478 against that accepted477 using isolated WSL Python:
   `wsl.exe --distribution linbox-Agent_Rocko --user root --cd / -- /usr/local/bin/python3.14 -I -B /mnt/e/AgentRocko/artifacts/maintenance/port19-source478/prepare.py`.
   Then run its Windows `shutdown.py`, isolated WSL `install.py`, and Windows
   `launch.py`, each once. This is a source refresh, **not another image build**.
6. Native acceptance: one grade-animation edit/review/apply/render/reopen/inverse
   roundtrip, plus F5 managed download/install, one reference-audio synthesis,
   output verification/playback and explicit unload. Capture and view screenshots.
   Native acceptance scripts for these new steps are **not yet prepared**; inspect
   current controls rather than guessing selectors.
7. Update the scorecard with exact results and continue remaining PORT19 rows.
   Whole donor parity and10/10 are not yet established.

## Existing native evidence to retain

- Source476 native audio controls pass at1441px and900px with no horizontal
  overflow. Existing playback advances. Strobe/zoom controls are visible and all
  resource counters are zero. A first metadata timeout recovered on native Retry
  in0.902s; its cause is **not diagnosed or claimed fixed**.
- Source475: all41 named donor effects have manual controls. One native seven-
  effect2s MP4 passed,131,081bytes/48frames. QA project
  `QA Creative Video20260905` was restored exactly at revision28.
- Source475 Kokoro managed install, CPU load, synthesis, playback and unload pass.
  Keep its weights/output. Reference artifact for F5:
  `sha256:80ea1389c028868b0eb28d77d3883399b65fd55b864c89706bf797ebeaef89d2`.
  Exact transcript: **Clear speech helps us check the audio tools.**
  It is182,012bytes, mono24kHz PCM16,3.791s. Do not synthesize Kokoro again.
- Image472 Fresh/Relocated/Mixed and retained-state restore are accepted. PORT19-22
  orchestration reconciliation and native restored409 workflow are accepted.
- Reuse existing SpeechT5, Whisper, Edge, FluidSynth and Comfy weighted evidence;
  Comfy's acceptance covers VAE decode, not every generative family or H3.

## Remaining scope and observations

The consolidated PORT19 rows remain authoritative. Open/verify work includes
semantic donor reconciliation; remaining creative content/modalities and controls;
waveforms, sidecars and dynamic composition; video roundtrips; broader native UI;
HF gating where a legitimate token exists; runtime/provider/memory/workspace/
connector/self-install/recovery reconciliation.31–34 remain explicitly Later.

Final read-only inspection confirmed that Media text/family search still filters
the loaded page; exact-ID opening can find off-page items. Global search and recent
ordering remain open under PORT19-15. No global-search implementation was started.

Additional small PORT19-05/15 observation to address after resume:
`renderContractControl()` in `ui/creative-workspaces.js` always gives reference
text the placeholder “Optional reference transcript”, even when the field is
required. F5 validates a nonempty exact transcript. Correct the help when touching
that native workflow; no fix or new test has been claimed here.

Use the existing native WebView Playwright connection at9229 after launch. Do not
launch Chrome or call `browser.close()`. No models are currently loaded. No goal
object is active; the operation is paused by user instruction.
