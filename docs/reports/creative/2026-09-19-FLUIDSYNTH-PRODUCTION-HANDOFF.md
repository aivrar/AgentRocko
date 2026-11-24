# PORT19-09: MIDI production handoff

Status: **gated production source implemented; native delivery and installed acceptance remain open.** No current catalog, frozen rootfs request, runtime, or installed state was changed.

The earlier disposable candidate already rendered all 15 recipes with Ubuntu `fluidsynth`/`libfluidsynth3` `2.3.4-1build3` and the exact managed SoundFont. Preserve `artifacts/qa/creative-campaign-20260905/candidate-fluidsynth-recipes.json` as that bounded proof. It does not qualify a relocatable native pack.

## Source now implemented

- `vme_fluidsynth.py` adapts the donor's offline FluidSynth CLI route to the existing `ResourceGovernedNativeProcessRunner`. The VME audio operation lends one H2 process slot; its resource lease remains owned by the operation. Native code stays outside ingress. There is no new daemon, shell invocation, native-library search override, or second Python environment.
- The renderer verifies the complete qualified native tree and the managed SoundFont before execution. Its argv is compiler-owned. MIDI is limited to 16 MiB, native execution to 120 seconds or the caller's earlier deadline, and WAV finishing streams bounded chunks at 44.1 kHz stereo PCM16 with exact duration and the donor's fade.
- `VmeAudioGenerationRuntime` accepts this renderer only with the same H2 broker. It retains existing operation ownership, once-only execution, temporary-output recovery and CAS publication. Uncertain native outcomes remain indeterminate, and a still-bound process prevents activity-resource release, including on restart.
- Existing Composer controls and the `vme.audio` service already cover style, duration, key, tempo, seed, finish profile and every finish dial. The UI client now accepts a `fluidsynth` plan while continuing to reject unknown backends. No new public fields or parallel tool route were needed.

The normal app remains truthfully blocked because the renderer is not composed without qualified dependencies. The retained `audiogen/midi/render.py` is not activated: it imports retired donor setup and bridge helpers. No native FluidSynth library is imported into ingress.

## Smallest remaining delivery sequence

1. Produce one relocatable Linux x86_64 native archive, with complete shared-library closure, exact payload digests, dependency licenses/notices and SBOM. Prefer the already-proven 2.3.4 lineage for this acceptance slice rather than changing versions while qualifying. Use an ordinary build-time origin-relative loader configuration; do not mutate system registrations or inject arbitrary library search paths at runtime. Official FluidSynth publishes Windows/Android binary distributions, while its [Linux download guidance](https://www.fluidsynth.org/download/) uses distribution packages or source builds; no suitable official Linux archive was established in this inspection.
2. Qualify that archive in the exact target Linux baseline, including relocation. Then create `config/product/component-locks/vme.audio.fluidsynth-linux-x86_64.json` using the existing `QualifiedNativeComponentLock` schema and native install authority. Do not create a lock marked qualified from the historical recipe output alone. Installation already has manual and tool review/install surfaces through `NativeComponentProductService` and `component_application_services.py`.
3. Include the existing exact `python.vme-midi` group (`mido==1.3.3`, `pyFluidSynth==1.3.4`) in a new request-bound shared runtime build. The current frozen four-group candidate does not include it. Reuse `qualified-vme-midi-cp314.lock` and the foundation constraints; no pip operation on the active runtime is appropriate. The chosen CLI render path uses `mido`; retaining the already-qualified graph avoids inventing a new resolution.
4. Coordinate catalog promotion only after native qualification. Preserve current content-pack ownership of `vme.audio.soundfont`. In CLI composition, construct `VmeFluidSynthRenderer` from the actually installed native lock/tree, existing `QualifiedComponentPackManager`, and shared contained native runner, and inject it into `VmeAudioGenerationRuntime`. Check installed component/group identities before binding, as for other optional runtime adapters.
5. Run one installed representative recipe through the same manual/tool service, then bounded cancellation/timeout and restart acceptance. Confirm the existing global process-reconciliation boundary stops or confirms any orphaned native process before releasing its retained activity lease. Reuse the historical all-15 musical output sweep; repeat it only if native/audio semantics change.

## Verification

`artifacts/maintenance/port19-fluidsynth-validation.json` records hashes and receipts. Eighteen unique targeted Python tests pass, including previous NumPy behavior, exact PCM duration/fade, native tampering before reservation, once-only publication, timeout/cancel/failure/unknown outcomes, truncated PCM rejection and retained-process lease protection. One targeted UI contract test passes. Ruff passes. Native output is injected in these tests; no models, native installs, builds, WSL imports, or live state changes occurred.
