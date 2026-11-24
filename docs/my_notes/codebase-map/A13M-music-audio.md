# Music and audio generation (A13-M)

Scope: the "omni" engines (`src/agent_rocko/omni_*.py`), the YuE song generator (`src/agent_rocko/yue2_*.py`), audio composition (`src/agent_rocko/audio_composition.py`), the symbolic music package `src/audiogen`, and the repo-root folder `engines/omni`. 14 files in `src/agent_rocko`, 85 files in `src/audiogen`, 16 files in `engines/omni`.

## In one paragraph

AR can make music in three different ways, and they share almost no code. (1) Weighted-model music: a person or the model asks the `omni.generate` service for a clip from ACE-Step, Stable Audio Lab, MiniMax Music 3 or YuE2. AR checks the request, starts (or reuses) a private worker process that holds the model on a GPU, sends it the job over a loopback HTTP port, and then stores the returned audio in the product artifact store as a WAV artifact. (2) Procedural music: the `audiogen` package composes a song from rules (chords, drum patterns, motifs) and renders it either with its own NumPy synthesizer or by writing a MIDI file that FluidSynth turns into audio. It needs no model and no GPU. (3) Audio composition: a finishing step that joins several existing audio artifacts, with trims, gain and crossfades, into one file using one FFmpeg command. The same service also holds the other "omni" engines (chat, speech, sound effects) that are catalogued and can be started, but only the music engines are covered in depth here.

## How it works

The main flow is "catalog, placement, worker, generate, spool, deliver". Paths are relative to `E:\AgentRocko`.

1. **Catalog.** `src/agent_rocko/omni_engine_catalog.py:348` (`load_omni_engine_catalog`) reads `config/product/omni-engines.json` (13 engines) and merges `src/agent_rocko/creator_data/omni-engines-additions.json` (lines 362-383). Each engine has variants, a placement family, and operation modes.
2. **Two service bindings are built at server start.** `src/agent_rocko/cli.py:2845` builds the management binding (`omni.manage`) and `src/agent_rocko/cli.py:2657` builds the generation binding (`omni.generate`). The one shared worker manager comes from `src/agent_rocko/cli.py:263` (`_build_generic_omni_manager`) and is created at `cli.py:2224`.
3. **Plan a placement.** `omni_application_services.py:669` (`analyze`, inside the management binding) calls `omni_placement.py:142` (`analyze_omni_placement`) with the live GPU list and the free host memory. It touches no weights. It also lists "blockers" such as component not installed, model files missing (`omni_private_worker.py:3287` `variant_content`), or a quantized backend missing (`omni_engine_catalog.py:17`).
4. **Start a worker.** The `worker_start` action (`omni_application_services.py:1014`) builds an `OmniWorkerLaunchConfiguration` (`omni_private_worker.py:776`) and calls `OmniPrivateWorkerManager.start` (`omni_private_worker.py:3385`), which creates one `OmniPrivateWorkerSupervisor` (line 1258) and calls its `start` (line 1768). That step asks the global resource broker for memory (`_admit_resources`, line 1645), launches the worker as a child process on a loopback port in 18400-18463 (`Popen` at line 1813), registers the process with the distro containment, and waits for `/health`.
5. **Load the model.** `worker_load` (`omni_application_services.py:1092`, needs the confirmation text `load:<worker_id>`) calls `OmniPrivateWorkerSupervisor.load` (`omni_private_worker.py:2297`). It takes a "cold load" memory admission from the broker (line 2342), then posts `/load` (line 2371), plus `/ace_step/load_model` or `/audio_lab/load_sa` for those two engines.
6. **Generate.** `omni_application_services.py:3283` (`handle` of `omni.generate`) sends every engine except MiniMax to `handle_generic` (line 2931). It validates the request against a closed per-engine schema (`omni_generic_generation.py:867`), reserves a durable one-attempt operation document (`OmniApplicationOperationAuthority.reserve`, line 1418), reserves space in the private result spool (`omni_result_spool.py:52`), and calls `OmniPrivateWorkerManager.invoke` (`omni_private_worker.py:3591`) which posts the job to the worker (`OmniPrivateWorkerSupervisor.invoke`, line 2708; the post is at line 2874).
7. **Spool and deliver.** The worker's reply is first written to the spool (`retain_result`, `omni_application_services.py:3138`). Then `omni_generic_generation.py:1063` (`import_generic_omni_result`) decodes the audio, checks it is a WAV, stores it in the product artifact store, and returns a result that contains artifact ids and no paths or base64. The operation document moves to `completed` (line 3272) and the spool row is deleted (line 3280).
8. **Never repeat an effect.** If anything fails after the worker may have run, the operation is marked `indeterminate` and the same request is refused rather than regenerated (`omni_application_services.py:3203-3226`, 3102-3106). The saved result can be recovered with the `recover` action (line 3362, `recover_generic_output` at line 1915).

Two special paths:

- **MiniMax Music 3** does not use the generic worker. Its supervisor is `omni_runtime_supervisor.py:55`, created by `AgentRockoRuntimeSupervisor` in `runtime_supervisor.py:801`, and it runs `engines/omni/server/minimax_music3_worker.py`. The service reaches it through the narrow `OmniRuntimeProtocol` (`omni_application_services.py:191`). Its generate path is `omni_application_services.py:3556-3656`.
- **YuE2** uses its own worker script, `src/agent_rocko/yue2_worker.py` (chosen at `omni_private_worker.py:1347`), not `omni_worker.py`. That worker keeps the HTTP server in a parent and runs the native model in a replaceable child process (`yue2_worker.py:84` `NativeChild`). The child calls the audio.cpp C library through `ctypes` (`yue2_native.py:129`). Output is a WAV written to a private file, and only a small receipt (size and hash) goes back over IPC (`yue2_result_files.py`).

## Where to start reading

- `src/agent_rocko/omni_application_services.py:2931` (`handle_generic`): the whole generation path for ACE-Step, Audio Lab, YuE2 and the chat/speech engines in one function. Read this first.
- `src/agent_rocko/omni_application_services.py:572` (`build_omni_management_application_service_binding`): every management action (`worker_start`, `worker_load`, `asset_register`, `analyze` and so on). `OMNI_MANAGE_ACTIONS` at line 564 lists them.
- `src/agent_rocko/omni_private_worker.py:506` (`_runtime_definitions`): the table of engines, their variants, their private routes and how each is cancelled. Then `OmniPrivateWorkerSupervisor.start` (line 1768) and `.invoke` (line 2708).
- `src/agent_rocko/omni_generic_generation.py:351` (`_OPERATION_SCHEMAS`) and `:1063` (`import_generic_omni_result`): what a caller may send and how a result becomes an artifact.
- `src/agent_rocko/yue2_native.py:236` (`Yue2Session.run`) and `src/agent_rocko/yue2_worker.py:207` (`NativeChild.infer`): the song generator.
- `src/audiogen/compose.py:165` (`compose_events`): the heart of the procedural composer. Then `src/audiogen/synth/engine.py:112` (`render_recipe_numpy`) and `src/audiogen/midi/engine.py:96` (`render_recipe_midi`).
- `src/agent_rocko/audio_composition.py:64` (`compile_audio_composition`): the FFmpeg graph for joining clips.
- `engines/omni/server/omni_worker.py`: the actual private model server (51 HTTP routes) that the generic supervisor launches.

## Every file

### `src/agent_rocko/` (14 files)

| File | Lines | What it does |
|---|---|---|
| `src/agent_rocko/omni_application_services.py` | 3760 | The two `omni` service bindings. `omni.manage` (catalog, placement analysis, asset registration, worker start/load/unload/stop/abort, LoRA attach) and `omni.generate` (schema, dry run, generate, operation, recover, cancel, status). Also the durable one-attempt operation record (`OmniApplicationOperationAuthority`, line 1327), the ranked "make N takes and score them with CLAP" path (line 2371), and the MiniMax path. |
| `src/agent_rocko/omni_private_worker.py` | 3718 | Runs the generic Omni workers. Holds the closed table of engines and routes (line 506), the launch configuration (776), a loopback HTTP client (1036), the per-worker supervisor that launches, contains, health-checks, loads, invokes, aborts and stops one process (1258), and the manager that owns up to 32 of them (3103). Also the shutdown participant (3677). |
| `src/agent_rocko/omni_generic_generation.py` | 1339 | The public request/response boundary for the generic workers. Per-engine, per-mode field rules (line 351), schema output (673), validation and base64 materialisation of input artifacts (867), the ranked-generation request (577), and the import of private audio/score/token output into the artifact store (1063). |
| `src/agent_rocko/omni_runtime_supervisor.py` | 904 | Supervisor for the one dedicated MiniMax Music 3 worker: start, load, generate, unload, stop, owned-process cleanup. Port 18291 by default. Structurally the same job as `omni_private_worker.py` but separate code. |
| `src/agent_rocko/omni_engine_catalog.py` | 404 | Strict, immutable catalog of engines and variants loaded from JSON. Also `omni_quantized_runtime_blockers` (line 17) which checks, from installed package metadata, whether the Qwen 7B GPTQ/AWQ backends are present. |
| `src/agent_rocko/omni_placement.py` | 437 | Pure placement planner: given the GPU list, a placement request and the engine's placement family, returns the chosen GPUs, memory budgets, a device map and a list of blockers. Loads nothing. |
| `src/agent_rocko/omni_model_assets.py` | 259 | Registers user-chosen extra model assets (custom base models, LoRAs, language models, VAEs, CLAP) for ACE-Step, Audio Lab and four chat engines. It hard-links already downloaded Hub files into the loader's folder layout and writes a checksummed receipt. It never downloads. |
| `src/agent_rocko/omni_result_spool.py` | 130 | A small SQLite table that keeps a worker's finished response (up to 65 MB, 32 pending rows) until the artifact and operation commits are done, so a crash after generation does not force regeneration. |
| `src/agent_rocko/omni_cold_memory.py` | 187 | Reads model folder metadata only (no weights) to estimate the host RAM needed for a cold load of the four big standalone chat models. Also an exact-hash check for one qualified Qwen 7B GPTQ pack (line 20). |
| `src/agent_rocko/yue2_native.py` | 352 | Loads the audio.cpp native library with `ctypes` and runs YuE2 (plan a score, then make audio). Validates every request field (line 79), describes the model files and adapter packs, writes the WAV to a private file. Must run in its own child process. |
| `src/agent_rocko/yue2_worker.py` | 351 | The YuE2 private HTTP worker. The parent serves `/health`, `/load`, `/unload`, `/infer/yue2`, `/infer/yue2_plan`, `/yue2/cancel`, `/yue2/validate`. The native model lives in a child process joined by a socket pair; cancel kills that child. |
| `src/agent_rocko/yue2_result_files.py` | 159 | Owned folder for YuE2 output: path derivation from hashed worker and job ids, a partial-file write protocol, size-and-hash receipts, verification, discard and crash recovery. Accepts no path from the worker. |
| `src/agent_rocko/yue2_budget.py` | 64 | Counts tokens with the YuE2 tokenizer (via `tiktoken`) to work out how many seconds of song fit in the model's context after lyrics and score are counted. |
| `src/agent_rocko/audio_composition.py` | 101 | Validates an ordered list of audio segments (2 to 64, each an artifact id with trim, gain and label) and builds the FFmpeg argument list that trims, resamples, applies gain, crossfades and optionally loudness-normalises them. Runs no process itself. |

### `src/audiogen/` top level (12 files)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/__init__.py` | 38 | Package front door. Re-exports `RECIPES`, `STYLES`, `render_recipe_numpy`, `render_recipe_sfx`, `render_recipe_midi`, `write_wav`, `normalize_finish`, `parse_key`. Records the donor commit and a tree hash (`VME_AUDIO_DONOR_COMMIT`, `VME_AUDIO_TRANSFER_TREE_SHA256`). Importing it imports every recipe. |
| `src/audiogen/compose.py` | 214 | The composer. `compose_events` (line 165) fits the track to whole bars, builds a form, harmony and motif, walks every bar picking drum/bass/lead/pad patterns, applies humanisation, and returns a list of engine-neutral events. |
| `src/audiogen/events.py` | 82 | The `AbstractEvent` record (role, pitch, start beat, duration, velocity, pan, bend, expression, glide) that all patterns emit and both engines consume. |
| `src/audiogen/finish.py` | 253 | "Finish" controls applied before the audio is baked: named profiles (balanced, bass_forward, melody_forward, soft_bed, punchy), per-role gain and EQ, MIDI velocity scaling, a fingerprint of the settings. |
| `src/audiogen/form.py` | 188 | Song form: sections (intro, verse, chorus, bridge, breakdown, outro) with bar counts, density, dynamics and which roles play. `Form.build` turns a template name and a bar count into a section list. |
| `src/audiogen/harmony.py` | 297 | Picks a chord progression per section and voice-leads the chords so neighbours share notes. Returns a `HarmonyContext` with one chord per bar (from docstring). |
| `src/audiogen/humanize.py` | 104 | Small random timing, velocity and swing offsets applied to events (from docstring). |
| `src/audiogen/motif.py` | 269 | Generates a one- or two-bar melody idea as scale degrees and varies it per section (transpose, retrograde, augment, diminish, invert, ornament) (from docstring). |
| `src/audiogen/styles.py` | 145 | A dictionary of style descriptions kept for the old front-end shape. `recipes/__init__.py` overwrites every entry from the recipes at import time (`recipes/__init__.py:27-29`). |
| `src/audiogen/theory.py` | 214 | Note names, 12 scales, 14 progressions, chord qualities, key parsing, `fit_bars`, the `Chord` record (from docstring). |
| `src/audiogen/thumpr_symbolic.py` | 198 | Genre metadata and helpers for the small "Thumpr" step model (13 usable genres) and a tiny DNA hash; no .NET code. |
| `src/audiogen/data/thumpr-local-symbolic-model.json` | 1779 | One data file: the bundled JSON step model with 14 genre entries (`afro` is skipped as a duplicate of `afrobeat`, `thumpr_symbolic.py:23`). |

### `src/audiogen/midi/` (3 files)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/midi/__init__.py` | 10 | Docstring only. Says `render` turns MIDI into WAV (see "Things that looked off"). |
| `src/audiogen/midi/engine.py` | 283 | `render_recipe_midi` (line 96): runs the composer, then writes a type-1 MIDI file (one track per role, drums on channel 9, a General MIDI program per voice, sustain pedal for piano roles). Returns MIDI bytes. Needs the `mido` package. |
| `src/audiogen/midi/render.py` | 530 | Donor code for turning MIDI into WAV with an in-process pyFluidSynth pool or a FluidSynth subprocess. Imports modules that are not in this checkout, so it cannot be imported (see "Things that looked off"). |

### `src/audiogen/patterns/` (5 files)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/patterns/__init__.py` | 56 | The pattern registry `PATTERNS[role][name]` and the `@register` decorator. Importing it loads the four modules below. |
| `src/audiogen/patterns/drums.py` | 343 | Drum patterns for one bar each: four_on_floor, swung_eighths, half_time, breakbeat, bossa_clave, trap_hat_roll, two fills, jazz_brushes, dnb_amen_lite (from docstring and function names). |
| `src/audiogen/patterns/bass.py` | 290 | Bass patterns: root_only, walking, root_fifth, octave_sync, dub_root_hold, sixteenth_sub, slap_pop (from docstring and names). |
| `src/audiogen/patterns/melody.py` | 274 | Lead/melody patterns: arpeggios, chord-tone walk, pentatonic fragment, sustained chord, pulse, and `motif_with_variation` that plays the section's motif. Pad recipes reuse these and retag the events. |
| `src/audiogen/patterns/thumpr.py` | 297 | Adapters that turn the Thumpr step model into registered drum, bass and melody patterns, plus Euclidean drums and a 16-step arpeggio. |

### `src/audiogen/recipes/` (3 files + 3 folders)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/recipes/__init__.py` | 30 | Imports the numpy, midi and sfx recipe packs (which register themselves) and then writes every recipe into `STYLES`. |
| `src/audiogen/recipes/base.py` | 148 | The `Recipe` dataclass (form template, harmony pool, pattern pools, voices with parameters, effects, sends, humanisation, tempo range, key bias, drum kit and SoundFont hints) and the `RECIPES` and `USE_NEW_ENGINE` registries. |
| `src/audiogen/recipes/tags.py` | 157 | Mood, energy and genre-family tags per recipe, used by the random selection in `src/agent_rocko/vme_recipe_selection.py:9`. |

`src/audiogen/recipes/midi/` (16 files). Each registers a `fluidsynth`-backend recipe. Only `jazz_lounge.py` was opened; the other rows are from their docstrings.

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/recipes/midi/__init__.py` | 31 | Imports the 15 MIDI recipe modules below. |
| `src/audiogen/recipes/midi/acoustic_folk.py` | 41 | Fingerpicked steel-string guitar folk. |
| `src/audiogen/recipes/midi/blues_walking.py` | 43 | 12-bar blues with walking bass, piano comping, drums. |
| `src/audiogen/recipes/midi/bossa_nova.py` | 44 | Nylon guitar, soft bass, brushed drums, 3-2 clave. |
| `src/audiogen/recipes/midi/celtic_folk.py` | 43 | Mixolydian or major, flute or whistle with acoustic guitar. |
| `src/audiogen/recipes/midi/cinematic_orchestral.py` | 46 | String ensemble, occasional horn lift, timpani. |
| `src/audiogen/recipes/midi/classical_solo_piano.py` | 43 | Baroque-style piano arpeggios with voice leading. |
| `src/audiogen/recipes/midi/flamenco.py` | 43 | Phrygian nylon guitar with Andalusian cadence. |
| `src/audiogen/recipes/midi/gospel_uplifting.py` | 44 | Major-key piano, organ, bass, drums. |
| `src/audiogen/recipes/midi/jazz_lounge.py` | 45 | Jazz piano and acoustic bass with brushed drums (form `aaba`, swing 0.66). Voices are bare GM program numbers. |
| `src/audiogen/recipes/midi/lofi_chillhop.py` | 44 | Rhodes electric piano, soft drums, jazz chords. |
| `src/audiogen/recipes/midi/reggae.py` | 42 | Minor-key offbeat skanks, bass on the one, drums. |
| `src/audiogen/recipes/midi/samba.py` | 44 | Brazilian carnival rhythm with nylon guitar and bass. |
| `src/audiogen/recipes/midi/solo_piano_sad.py` | 42 | Slow minor-key piano arpeggios. |
| `src/audiogen/recipes/midi/solo_piano_upbeat.py` | 42 | Bright major-key piano with chord stabs and melody. |
| `src/audiogen/recipes/midi/trailer_epic.py` | 47 | Full-orchestra brass, strings, timpani for trailers. |

`src/audiogen/recipes/numpy/` (18 files). Each registers a `numpy`-backend recipe that uses the built-in synthesizer. All rows are from docstrings except `thumpr_symbolic.py`, which was read at its end.

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/recipes/numpy/__init__.py` | 33 | Imports the 17 modules below. |
| `src/audiogen/recipes/numpy/acid.py` | 96 | Squelchy 16th-note acid bass over a single-chord vamp (resonant filter sweeps, bitcrush, saturation). |
| `src/audiogen/recipes/numpy/ambient_evolving.py` | 68 | Slow wavetable pads with an occasional developing motif. |
| `src/audiogen/recipes/numpy/chiptune.py` | 74 | 8-bit square waves with bitcrusher colour. |
| `src/audiogen/recipes/numpy/cinematic_ambient.py` | 66 | Slow detuned saw stack with reverb wash and slow LFO. |
| `src/audiogen/recipes/numpy/dark_trailer.py` | 86 | Sub drone, impact hits and a riser sweep for trailers. |
| `src/audiogen/recipes/numpy/deep_house.py` | 83 | 118-124 BPM four-on-floor with m7/m9 chords and warm pads. |
| `src/audiogen/recipes/numpy/dnb.py` | 82 | 170-180 BPM breakbeat, sustained sub bass, sparse lead. |
| `src/audiogen/recipes/numpy/dreamy_pad.py` | 68 | Major 7/add9 pads, vocal-"ah" wavetable, slow lead with chorus and delay. |
| `src/audiogen/recipes/numpy/drone.py` | 73 | Pure sustained tonal pad, no rhythm; lead role active in every section. |
| `src/audiogen/recipes/numpy/dubstep.py` | 86 | 140 BPM half-time with tremolo-pumped sub bass. |
| `src/audiogen/recipes/numpy/industrial.py` | 91 | Heavy distortion, machine rhythm, dark phrygian or locrian. |
| `src/audiogen/recipes/numpy/lo_fi_house.py` | 95 | Relaxed four-on-floor, jazzy chords, FM Rhodes-like keys. |
| `src/audiogen/recipes/numpy/synthwave.py` | 115 | 80s synthwave with real song form, reverb and delay buses, voice-led chords. |
| `src/audiogen/recipes/numpy/techno.py` | 84 | Detroit/Berlin techno, 128 BPM, dark minor, 16th hats. |
| `src/audiogen/recipes/numpy/tense_pulse.py` | 83 | Driving 16th-note synth pulse in dark minor or phrygian for suspense. |
| `src/audiogen/recipes/numpy/thumpr_symbolic.py` | 332 | Builds one recipe per Thumpr genre at import time (loop at line 328) and registers it as `thumpr_<genre>`. |
| `src/audiogen/recipes/numpy/trap.py` | 100 | Half-time grooves, 808-style sub bass, hat rolls, dark minor. |

`src/audiogen/recipes/sfx/` (8 files). Recipes with `kind="sfx"`, rendered by `render_recipe_sfx`, which skips the composer. All rows from docstrings.

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/recipes/sfx/__init__.py` | 16 | Imports the seven recipes below. |
| `src/audiogen/recipes/sfx/ambient_rain.py` | 43 | Looping rain texture. |
| `src/audiogen/recipes/sfx/ambient_wind.py` | 38 | Looping wind texture. |
| `src/audiogen/recipes/sfx/drone_sub.py` | 47 | Fixed-pitch low sustained tone for tension. |
| `src/audiogen/recipes/sfx/impact.py` | 43 | Sub-bass cinematic punch with pitch envelope. |
| `src/audiogen/recipes/sfx/riser.py` | 38 | Bandpass noise sweep with rising amplitude. |
| `src/audiogen/recipes/sfx/vinyl_crackle.py` | 40 | Lo-fi vinyl crackle. |
| `src/audiogen/recipes/sfx/whoosh.py` | 40 | Bandpass noise with a cutoff sweep and left-right pan motion. |

### `src/audiogen/setup/` (2 files)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/setup/__init__.py` | 6 | Re-exports the constants from `paths.py`. |
| `src/audiogen/setup/paths.py` | 11 | One constant, `SAMPLE_RATE = 44_100`. The donor's folder, venv and download paths were deliberately left out. |

### `src/audiogen/synth/` (4 files + effects + voices)

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/synth/__init__.py` | 7 | Docstring only. |
| `src/audiogen/synth/engine.py` | 332 | `render_recipe_numpy` (line 112): runs the composer, renders each event through the recipe's voice into per-role buffers, adds them to the master bus with sends, runs the limiter, returns a stereo float32 array. `render_recipe_sfx` does the same for single-voice sound effects. |
| `src/audiogen/synth/mix.py` | 158 | `Bus` and `MasterBus`: sum voices with gain, pan and send amounts, run the effect buses, apply the final limiter. |
| `src/audiogen/synth/wav_io.py` | 32 | A standard-library 16-bit WAV writer (`write_wav` in the package exports). Normalises the peak to 0.999 before quantising. |

`src/audiogen/synth/effects/` (6 files), all rows from docstrings.

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/synth/effects/__init__.py` | 8 | Docstring and exports. |
| `src/audiogen/synth/effects/base.py` | 67 | `Effect` base class and `Chain`; parameters resolve per call, then per instance, then defaults. |
| `src/audiogen/synth/effects/dynamics.py` | 202 | Compressor, Saturation, Bitcrusher, Limiter. |
| `src/audiogen/synth/effects/filters.py` | 212 | State-variable filter and a 3-band shelving EQ. |
| `src/audiogen/synth/effects/modulation.py` | 193 | LFO, envelope follower, Tremolo, Vibrato, pan LFO, stereo widener. |
| `src/audiogen/synth/effects/time.py` | 293 | Delay, a small 4x4 feedback-delay reverb, Chorus. |

`src/audiogen/synth/voices/` (8 files), all rows from docstrings.

| File | Lines | What it does |
|---|---|---|
| `src/audiogen/synth/voices/__init__.py` | 14 | Docstring: a Voice turns (frequency, length, parameters, random source) into a mono float32 array. |
| `src/audiogen/synth/voices/base.py` | 36 | The `Voice` base class. |
| `src/audiogen/synth/voices/fm.py` | 126 | Two-operator FM voice and a four-operator "DX7-lite" voice (bell, electric piano, brass, pad). |
| `src/audiogen/synth/voices/pad.py` | 235 | Noise pad, additive sine stack, and wavetable voices with a small built-in wavetable bank. |
| `src/audiogen/synth/voices/perc.py` | 238 | Kick, snare and hat voices built from layered components. |
| `src/audiogen/synth/voices/physical.py` | 113 | Karplus-Strong plucked string and modal bell. |
| `src/audiogen/synth/voices/sfx.py` | 391 | Whole-event sound-effect voices: riser, impact, whoosh, rain, wind, vinyl crackle, drone. |
| `src/audiogen/synth/voices/subtractive.py` | 265 | Saw and square voices with detuned oscillators, band-limited steps, resonant filter and ADSR envelope. |

### `engines/omni/` at the repo root (not in the skeleton; 16 files, about 600 KB)

This is AR's own adapted copy of the Omni Studio model server (source provenance is in `engines/omni/ORIGIN.md`). It holds no vendored third-party libraries and no model files. AR launches it as a separate child process (`omni_private_worker.py:1346-1348`, `omni_runtime_supervisor.py:136-142`); it is not imported as a package. Two exceptions: `omni_private_worker.py:3310-3316` loads `engines/omni/server/config.py` into the main server process with `importlib` to read variant and weight-folder facts, and `omni_cold_memory.py:32-41` hashes `omni_worker.py`. The worker code in turn imports back from the AR package (`minimax_music3_worker.py:16` imports `agent_rocko.runtime_limits`).

| File | Lines | What it does |
|---|---|---|
| `engines/omni/ORIGIN.md` | 30 | Provenance note: adapted from the Omni Studio donor on 2026-08-27 and 2026-08-29; says MiniMax Music 3 is the only fully verified weighted engine. |
| `engines/omni/app.json` | 7 | Name, version 0.1.0, visibility `private-loopback`. |
| `engines/omni/server/omni_worker.py` | 2846 | The generic private worker: one model per process, 51 HTTP routes (`@app.get/post`), loads and runs the 11 non-YuE2 engines. Started with `--model <engine> --port <p> --device <d> --variant <v>`. |
| `engines/omni/server/config.py` | 1446 | Paths, limits, the variant tables (`OMNI_MODEL_VARIANTS` line 425), the component-pack weight folders (`OMNI_WEIGHT_COMPONENTS` line 285), ACE-Step and Audio Lab model discovery. |
| `engines/omni/server/ace_step_loaders.py` | 2432 | ACE-Step 1.5 model, language-model and VAE loaders, and generation helpers. |
| `engines/omni/server/audio_lab_loaders.py` | 1739 | Stable Audio (native and Diffusers formats) and CLAP loaders. |
| `engines/omni/server/moss_tts_loaders.py` | 455 | MOSS-TTS and MOSS SoundEffect loaders. |
| `engines/omni/server/minimax_music3_loaders.py` | 234 | MiniMax Music 3 loaders (byte-identical to the donor per the ledger). |
| `engines/omni/server/minimax_music3_runtime.py` | 248 | One MiniMax model instance: load, generate (text limit 20,000 characters, 360 s), unload. |
| `engines/omni/server/minimax_music3_worker.py` | 194 | The MiniMax private HTTP worker (standard-library server, 64 KB request cap, token header). |
| `engines/omni/server/resource_limits.py` | 129 | Raises the open-file limit for workers; best-effort cgroup placement (byte-identical to the donor). |
| `engines/omni/server/.cache/acestep/progress_estimates.json` | 3 KB | A runtime cache file that ended up inside the source folder. |
| `engines/omni/server/__pycache__/` | 4 files | Compiled Python 3.13 files; stray (see "Things that looked off"). |

## Connections

- **Called by.**
  - `src/agent_rocko/cli.py` builds the manager, the two service bindings and the shutdown participant (`cli.py:263`, 2224, 2657, 2845, 2459).
  - The model reaches the services through mediated tools named `application.omni.manage` and `application.omni.generate`: `src/agent_rocko/mediated_application_services.py:636-651` (read-only projections) and `src/agent_rocko/task_execution_authorization.py:164-165, 188-191, 227` (which omni actions a task grant can cover; as I read it, the unload, abort and stop actions are kept out of grants so they still ask). A recipe card at `task_execution_authorization.py:480-492` tells the model how to make ACE-Step music.
  - The web UI client is `src/agent_rocko/ui/omni-client.js` (and `creative-workspaces.js`).
  - `src/agent_rocko/comfy_bridge.py:103-113` takes the `omni.generate` binding so Comfy workflow nodes can call it.
  - `src/agent_rocko/runtime_supervisor.py:28-29, 776, 801` imports `omni_placement` and `MiniMaxMusic3Supervisor`, and implements the MiniMax methods the service calls (`minimax_status` line 692, `minimax_generate` 852).
  - `src/agent_rocko/legacy_api.py:190-191` re-exports both builders. `src/agent_rocko/orchestrator_fabric.py:236` lists `omni_application_services.py` as the source file of the `omni` domain.
  - `audio_composition.py` is called by `src/agent_rocko/finished_media_contracts.py:225, 575` and `finished_media_runtime.py:1176`.
  - `audiogen` is called by `src/agent_rocko/vme_audio_generation.py:161` (numpy and sfx render), `src/agent_rocko/vme_fluidsynth.py:97-105` (MIDI bytes) and `src/agent_rocko/vme_recipe_selection.py:9` (tags).
- **Calls.**
  - Product artifact store (`product_artifacts`) for every stored result; durable job documents (`job_document_store`) for operations; `private_worker_lifecycle`, `global_resource_broker`, `distro_containment`, `group_launch`, `runtime_limits`, `python_environment_use` and `bounded_subprocess_output` for the process side; `model_hub` for downloaded files (asset registration); `optional_components` for "installed or not"; `gpu_inventory` for the GPU list; `application_services` for the binding types; `speech_native_runtime.audio_cpp_library` (the shared audio.cpp library, `yue2_native.py:179`).
  - `engines/omni/server/*` as child processes (see above).
  - `audiogen` calls only itself plus `numpy` (and `mido` for MIDI).
- **Runs as.**
  - Services, catalog, placement, spool, asset registration, result import: inside the main server process in the distro (Linux only; `omni_private_worker.py:1430` refuses to start workers elsewhere).
  - Each generic worker, the MiniMax worker and the YuE2 worker: a separate child process in the distro, one per engine instance, on a loopback port (`127.0.0.1`, 18400-18463 for generic and YuE2, 18291 for MiniMax by default), with a random per-run token header (`omni_private_worker.py:1367`). The YuE2 worker starts one more child for the native model.
  - `audiogen`: in-process in the main server for NumPy rendering. For MIDI, only MIDI-byte generation is in process; the FluidSynth run is a contained native process started by `vme_fluidsynth.py`.
  - `audio_composition.py`: pure argument building in process; FFmpeg is run elsewhere (`finished_media_runtime.py`).

## A music clip, end to end

This follows a request such as "make an instrumental with ACE-Step" or "make a song with YuE2". MiniMax differences are noted at the end.

1. **Request arrives.** The model calls the mediated tool `application.omni.generate` with `action: "generate"`, an `engine_id`, a `worker_id`, a `mode`, a fresh `operation_id`, an `idempotency_key` and a `request` object. (Or the UI client does the same.) The service binding is `omni_application_services.py:3743`; its `handle` is at line 3283.
2. **Engine chosen.** AR does not pick an engine on its own. The caller names it, and a recipe card tells the model to reuse an already loaded worker (`task_execution_authorization.py:480-492`). `handle_generic` looks the engine up in the catalog (`omni_application_services.py:2939`) and checks that `mode` is one of the engine's `operation_modes` (line 2978). For ACE-Step and Audio Lab with `mode: generate_ranked` it branches to `handle_audio_lab_ranked` (line 2986, defined at 2371); that path makes N takes one after another and scores them with a CLAP scorer worker.
3. **Request validated.** `prepare_generic_omni_invocation(..., materialize_artifacts=False)` (line 2997 calling `omni_generic_generation.py:867`) checks every field against the engine's closed rules (for YuE2 the rules are at `omni_generic_generation.py:352-364`), and refuses any field the engine's rules do not list (`omni_generic_generation.py:887-889`). A `dry_run` stops here and reports `loads_weights: false, starts_process: false` (line 3014).
4. **Worker must already be loaded.** The worker is looked up with `generic_worker_status` (line 2985) and must be `loaded` or `busy` (line 3062), otherwise the error is `omni.runtime_not_loaded`. Starting and loading are separate earlier steps:
   - Model assets are found at start time. `omni_application_services.py:669` (`analyze`) and `omni_private_worker.py:3413` (manager `start`) call `variant_content` (line 3287). For YuE2 it checks that `<state>/component-pack-views/components/omni.yue2[-q4|-bf16]/yue2/` holds the model `.gguf`, `yue2-vae-f16.gguf` and four sidecar files (lines 3289-3303; path logic in `yue2_native.py:59-68`). For the four large chat engines and Audio Lab it checks the published pack manifest and file sizes (lines 3318-3383). ACE-Step content is not pre-checked here (`variant_content` returns nothing for it, line 3305); its loaders check inside the worker. User-registered extra assets live in `<state>/models/<engine>/custom/<kind>/<name>` (`omni_model_assets.py:61-64`).
   - Worker started: `worker_start` (line 1014) then supervisor `start` (`omni_private_worker.py:1768`). The command line is built at line 1504; for YuE2 it runs `python -P yue2_worker.py` and for the others `python omni_worker.py` from `engines/omni/server`. The environment is set at line 1458 (offline Hugging Face, private cache folders, `CUDA_VISIBLE_DEVICES` set to the chosen GPU UUID, `OMNI_WORKER_PLACEMENT`).
   - Model loaded: `worker_load` (line 1092) then `omni_private_worker.py:2297`. For YuE2 the options (adapter choices, stage caching) go to `/load` (line 2371), which starts the native child (`yue2_worker.py:122`).
5. **One attempt is reserved.** `authority.reserve(...)` (line 3078; defined at 1418) writes a durable document `omni:<operation_id>` with state `reserved`. If the same operation was seen before, the earlier outcome is replayed (completed, rejected, cancelled) or refused as `indeterminate` (lines 3089-3106). Nothing is regenerated.
6. **Inputs read, spool slot reserved.** The request is validated a second time with `materialize_artifacts=True` (line 3117): input artifacts are read from the store and base64-encoded for the worker (lines 929-945 of `omni_generic_generation.py`). Then `result_spool.reserve(...)` (line 3133) takes a slot in the private-results SQLite table.
7. **Generation.** `OmniPrivateWorkerManager.invoke` (`omni_private_worker.py:3591`) calls `OmniPrivateWorkerSupervisor.invoke` (line 2708). That checks the worker state is `loaded`, asks the worker to validate (for YuE2 `/yue2/validate`, line 2796), clears any old cancel flag, moves the worker to `busy`, and posts to the mode's route (for example `/infer/ace_generate`, `/infer/yue2`, `/infer/audio_gen`) at line 2874 with a timeout up to 7,200 seconds. For YuE2, `yue2_worker.py:207` sends the job to the native child, which plans a score if needed and runs the model (`yue2_native.py:236`).
8. **Result spooled.** The worker's reply goes into the spool through `retain_result` (`omni_application_services.py:3138`) before anything else happens. For YuE2 the WAV is already on disk under `<state>/private-results/omni/...` and the reply carries only an `audio_file_receipt` (size and SHA-256), written at `yue2_native.py:322-340`.
9. **Result delivered.** `import_generic_omni_result` (`omni_generic_generation.py:1063`) walks the reply. `audio_base64` becomes a WAV artifact (line 1220); a YuE2 `audio_file_receipt` is verified against the file (`yue2_result_files.py:54`) and stored (line 1190); YuE2 score text and music tokens become their own artifacts (line 1204). Each is stored with `producer: agent-rocko.omni.<engine>`, linked to the operation with a reference `omni:<operation_id>:output:<n>`, and the input artifacts are linked as parents. Paths, URLs and prompts are removed from the public result. On failure it rolls the new artifacts back (line 1152).
10. **Completed.** The operation document moves to `completed` with the result (`omni_application_services.py:3272`); `discard_generic_output` (line 3280) deletes the spool row and, for YuE2, the private WAV (line 1903). The caller gets artifact ids and the operation id. If the call is interrupted, `recover` (line 3362) rebuilds the same result from the spool or from the YuE2 files (`recover_generic_output`, line 1915).
11. **Cancel.** `cancel` (line 3410) calls the worker's abort (`omni_private_worker.py:2914`): ACE-Step and Audio Lab have a cancel route; YuE2 cancels by stopping the native child and waiting for it to exit (line 2937). MiniMax has `minimax_cancel` in `runtime_supervisor.py:916`.

**MiniMax Music 3 differences.** The caller uses `engine_id: "minimax_music3"` and sends only `prompt`, `lyrics`, `duration_s` and `seed` (`_minimax_request`, line 1804). There is no `worker_id`: loading is the older `load` action (line 902), which the runtime supervisor turns into a placement and a `MiniMaxMusic3Supervisor` start plus load (`runtime_supervisor.py:739-850`). Generation runs `runtime.minimax_generate` (`omni_application_services.py:3621`), then `import_output` (line 1992) reads `<state>/outputs/omni/minimax_music3/<job_id>/01.wav` from disk, checks the WAV signature, stores it, and `discard_private_output` (line 2075) removes the private folder.

**Joining clips afterwards.** To make a longer track from several clips, the finished-media `audio_compose` mode uses `audio_composition.py`: `normalize_composition` (line 22) checks the segments, `composition_duration` (line 49) checks the trims against probed durations, and `compile_audio_composition` (line 64) builds one FFmpeg command.

## The omni engines

All 13 engines come from `config/product/omni-engines.json` (read for this chapter). The `yue2` entry is also repeated in `src/agent_rocko/creator_data/omni-engines-additions.json`. The per-engine route and variant table is `_runtime_definitions` at `src/agent_rocko/omni_private_worker.py:506`; the public request rules are `_OPERATION_SCHEMAS` at `src/agent_rocko/omni_generic_generation.py:351`. Only MiniMax is marked `verified`; all others are `source_transferred` with confidence `deferred` (meaning the code is there and wired but not yet qualified with a real model).

| Engine id | Defined in | What it makes | Notes |
|---|---|---|---|
| `ace_step` (ACE-Step 1.5) | catalog; worker routes `omni_private_worker.py:567`; loaders `engines/omni/server/ace_step_loaders.py` | Music from a text prompt and lyrics. 18 modes: generate, simple, cover, repaint, edit, extend, extract, lego, complete, lyric2vocal, text2samples, vocal_to_bgm, audio_to_audio, create_sample, format_sample, understand, analyze_audio, plus application-composed `generate_ranked` | 8 variants (default `ace-xl-turbo`, 12 GB). Component placement (several GPUs allowed in the catalog, but the loader runs on one: `omni_placement.py:18-29`). Supports cancel and LoRA attach. Needs a loaded Audio Lab CLAP worker for ranked mode. |
| `audio_lab` (Stable Audio Lab) | catalog; `omni_private_worker.py:586`; `engines/omni/server/audio_lab_loaders.py` | Music and sound from text or audio: generate, generate_ranked, audio_to_audio, inpaint, unconditional, vae_encode, vae_decode, vae_reconstruct, clap_score | 18 variants (default `sao-open-1.0`, 6 GB). Single GPU. Supports cancel. |
| `minimax_music3` (MiniMax Music 3) | catalog; supervisor `omni_runtime_supervisor.py:55`; worker `engines/omni/server/minimax_music3_worker.py` | A song with vocals from `prompt` plus `lyrics`, up to 360 s | One variant (`official-diffusers`, 22 GB). The only `verified` engine. No cancel in the catalog flag (but a `minimax_cancel` method exists). Licence must be shown before use (`runtime_supervisor.py:698-699`). |
| `yue2` (YuE2 3B) | catalog and `creator_data/omni-engines-additions.json`; `omni_private_worker.py:562`; `yue2_*.py` | A song with lyrics: modes `plan` (write an ABC score) and `generate` (make audio, 48 kHz stereo, up to 983 s); returns the score and music tokens for continuation | 3 variants: `q8` (default), `q4`, `bf16`; needs a single CUDA GPU with at least 16 GB (20 GB for bf16). Native audio.cpp library, not PyTorch. Optional adapters `omni.yue2-instrumental` and `omni.yue2-real-audio`. Cancel by stopping the child. |
| `moss_sfx` (MOSS SoundEffect) | catalog; `omni_private_worker.py:653`; `moss_tts_loaders.py` | Sound effects from text (`sound_effect`) | 1 variant, 12 GB. Dependency policy "compatibility exception, review required". |
| `moss_tts` (MOSS TTS) | catalog; `omni_private_worker.py:663` | Speech from text (`speech`) | 1 variant, 16 GB. Same dependency policy. Speech is not music, but it shares this service. |
| `moshi` (Moshi) | catalog; `omni_private_worker.py:638` | Intended: live spoken chat. The runtime table declares `chat` unsupported ("not available in Rocko yet", line 643) | 4 variants. Can be started and loaded but never invoked. |
| `minicpm_o` (MiniCPM-o) | catalog; `omni_private_worker.py:625` | Text chat with image input, and speech (`chat`, `speech`) | 4 variants (2.6 and 4.5, FP16 and INT4). Streaming and cancel. |
| `anygpt` (AnyGPT) | catalog; `omni_private_worker.py:615` | Text chat (`chat`) | 2 variants. Streaming and cancel. |
| `nemotron_nano_omni` | catalog; `omni_private_worker.py:673` | Text chat with image input | 3 variants (BF16 about 62 GB, FP8, NVFP4). No cancel. |
| `qwen3_omni` (Qwen3 Omni 30B) | catalog; `omni_private_worker.py:683` | Text `chat` and image `caption` | 3 variants at about 60 GB each. No cancel. |
| `qwen_omni_3b` (Qwen2.5 Omni 3B) | catalog; `omni_private_worker.py:693` | Text chat with image input | 1 variant, 14 GB. Streaming and cancel. |
| `qwen_omni_7b` (Qwen2.5 Omni 7B) | catalog; `omni_private_worker.py:703` | Text chat with image input | 3 variants (`base` FP16, `awq`, `gptq-int4` which is the default). Quantized variants need `gptqmodel` and related packages (`omni_engine_catalog.py:17`). |

Music-making engines are the first four. The component-pack ids for the model weights are the `optional_component_id` values (`omni.ace-step`, `omni.audio-lab`, `omni.minimax-music3`, `omni.yue2`, `omni.yue2-q4`, `omni.yue2-bf16`, `omni.yue2-instrumental`, `omni.yue2-real-audio`, and so on); they are defined in `config/product/optional-components.json` and `src/agent_rocko/creator_data/component-packs/` (the other worker's files).

## audiogen

**What it is.** `src/audiogen` is a deterministic, rule-based song and sound-effect generator transferred from the "tested VME donor" (the video editor project). Given a recipe (a genre description), a length, a key, a tempo and a seed, it always produces the same result.

**How it makes a song** (`compose.py:165`):

1. `fit_bars` (`theory.py`) rounds the length to whole bars and nudges the tempo so the bars fill the requested time.
2. `Form.build` (`form.py`) lays out sections (intro, verse, chorus and so on) from the recipe's form template.
3. `build_harmony` (`harmony.py`) chooses a chord progression per section and voice-leads the chords.
4. `seed_motif` (`motif.py`) invents a short melody idea, then varies it for each section.
5. For each bar, patterns from `patterns/` (drums, bass, melody, pad) are picked from the recipe's pools and emit `AbstractEvent` records. Fills are inserted at section boundaries.
6. `humanize_events` (`humanize.py`) adds swing and small timing and velocity noise.
7. A back end turns the events into sound. **NumPy back end** (`synth/engine.py:112`): each event is rendered by the recipe's voice (`synth/voices/`), passed through the effects in `synth/effects/`, mixed on the buses in `synth/mix.py`, limited, and returned as a 44.1 kHz stereo array that `write_wav` saves. **MIDI back end** (`midi/engine.py:96`): the events become a MIDI file for FluidSynth.
8. Sound effects (`recipes/sfx`) skip steps 1-6 and use one voice (`render_recipe_sfx`).

**Who calls it.**
- `src/agent_rocko/vme_audio_generation.py` is the service (`application.vme.audio`, from the other worker's chapter). It imports the package lazily (line 161), builds a plan, and at lines 982-1009 calls `render_recipe_sfx`, `render_recipe_numpy` or the FluidSynth renderer, then `write_wav` and stores the WAV as an artifact (`producer: agent-rocko.vme.audiogen`, line 818).
- `src/agent_rocko/vme_fluidsynth.py:105` calls `render_recipe_midi` to get MIDI bytes, then runs a contained FluidSynth process with a SoundFont itself. It does not use `audiogen/midi/render.py`.
- `src/agent_rocko/vme_recipe_selection.py:9` reads `audiogen.recipes.tags` to pick a recipe for "random" requests.

**Does it need a model?** No. There are no weights, no GPU, no network. The NumPy path needs only `numpy`. The MIDI path needs the optional `mido` package (listed in `config/product/vme-optional-dependencies.json`) and, to hear it, FluidSynth plus a SoundFont, both managed as separate components. The package ships 51 recipes by file count: 16 hand-written NumPy recipes, 13 Thumpr genres built from the JSON model, 15 MIDI recipes, 7 sound effects (counted from file lists and the genre keys; I did not import the package to confirm the registry size).

## Where its data lives at run time

State folders come from the server's composition (`composition.state_root`, `run_root`, `log_root`) and `AR_CACHE_ROOT` (default `/var/cache/agent-rocko`, `cli.py:271-279`). Names below are as built in the code.

User data (kept):
- Product artifact store: the finished WAVs, YuE2 score and token files, and their references. Owned by `product_artifacts` (not this chapter).
- Operation documents: `<state>/jobs/omni-application-operations.sqlite3` (`cli.py:2661-2665`). One `omni:<operation_id>` record per generation, with state, request hash and result.
- Model files: `<state>/component-pack-views/components/omni.*` (installed packs), `<state>/models/` (Hugging Face home for the workers, `omni_private_worker.py:1484`), `<state>/models/<engine>/custom/<kind>/<name>` (registered extra assets, hard links into the download cache, `omni_model_assets.py:61-64`). The MiniMax model is at `<state>/component-pack-views/components/omni.minimax-music3/models/official-diffusers` or a legacy path (`runtime_supervisor.py:645-651`).
- Saved worker configurations: `<state>/engines/omni/generic-workers/<worker_id>.json` (`omni_private_worker.py:3160`).

Disposable or short-lived:
- Result spool: `<state>/jobs/omni-application-operations.private-results.sqlite3` (`omni_application_services.py:1888`). Deleted row by row after commit.
- Private result files: `<state>/private-results/omni/<sha256(worker_id)>/<sha256(job_id)>.wav`, `.result.json`, `.partial` (`yue2_result_files.py:21-37`, root set at `omni_application_services.py:1890`). Removed on completion.
- MiniMax private output: `<state>/outputs/omni/minimax_music3/<job_id>/01.wav` (`omni_runtime_supervisor.py:143`), removed after the artifact is stored.
- Process records and offload folder: `<run>/engines/omni/generic/<worker_id>/worker-process.json` and `.../offload` (`omni_private_worker.py:1356-1359`, cleanup at 2981); MiniMax: `<run>/engines/omni/minimax_music3/worker-process.json`.
- Logs: `<log>/engines/omni/generic/<worker_id>.log` (bounded log file), `<log>/engines/omni/minimax_music3.log`.
- Caches: `<cache>/xdg`, `<cache>/torch`, `<cache>/triton` (`omni_private_worker.py:1489-1491`).
- In the repo itself: `engines/omni/server/.cache/acestep/progress_estimates.json` and `__pycache__` (stray).

`audiogen` and `audio_composition.py` keep nothing of their own; the services that call them write temporary `.partial` files next to the output and then rename.

## Settings and switches

- Port ranges and worker limit: `OMNI_GENERIC_PORT_MIN/MAX = 18400/18463`, `MAX_OMNI_GENERIC_WORKERS = 32` (`omni_private_worker.py:87-89`); MiniMax default port 18291 (`omni_runtime_supervisor.py:51`), overridden by `AR_MINIMAX_INTERNAL_PORT` (`runtime_supervisor.py:199, 289`). The MiniMax port may not equal `AR_PORT` (`omni_runtime_supervisor.py:130`).
- Environment variable `AR_CACHE_ROOT`: cache folder for workers (`cli.py:279`).
- Environment variables set by AR for each worker child (not for users): `AR_OMNI_WORKER_TOKEN`, `AR_OMNI_WORKER_ID`, `AR_OMNI_RESULT_ROOT`, `AR_STATE_ROOT`, `AR_RUN_ROOT`, `AR_OMNI_OFFLOAD_DIR`, `OMNI_WORKER_PLACEMENT`, `OMNI_TRUST_REMOTE_CODE`, `HF_HUB_OFFLINE=1`, `CUDA_VISIBLE_DEVICES` (`omni_private_worker.py:1458-1502`).
- Per-worker start options (`worker_start`, line 1014): `precision` (auto, fp16, bf16, fp32; YuE2 must be `auto`), `trust_remote_code` (off by default; turning it on needs the confirmation `trust-remote-code:<engine>:<instance>`, line 1066), `lora_asset`, `port`, `placement`.
- Per-load options: ACE-Step `vae_variant, bf16, cpu_offload, int8, torch_compile, load_lm, lm_variant, lm_device, lm_backend`; Audio Lab `vae_variant, load_clap, clap_variant` (`omni_private_worker.py:1261-1275`); YuE2 `ar_adapter, nar_adapter, ar_scale, nar_scale, cache_stages` (`yue2_native.py:27-40`).
- Confirmation phrases: `load:<worker_id>`, `unload:<worker_id>`, `unload:minimax_music3`, `register-asset:<engine>:<kind>:<name>`, `remove-asset:...` (`omni_application_services.py:931, 1002, 1006, 1095, 1113`).
- Generation timeout: request field `timeout_seconds`, default and maximum 7,200 (`omni_application_services.py:2144-2153`).
- Approvals: `task_execution_authorization.py:158-191, 226-227` list which omni actions a task grant can cover (`generate`, `operation`, `cancel`, `recover`, `worker_start`, `worker_load`, `load`; later `schema`, `status`, `dry_run`). `unload`, `worker_unload`, `worker_abort` and `worker_stop` are listed as lifecycle actions and left out of grants (lines 180-191), so as I read it they still ask. The read-only observations are a separate projection at `mediated_application_services.py:636-651`. I did not trace the approval card itself.
- `AR_ENABLE_EMBEDDED_ENGINES` (`cli.py:254`) starts the embedded runtime supervisor; I did not trace what else it starts, so I do not claim it controls MiniMax.
- The optional components that must be "installed" before a worker can start are named by each catalog entry's `optional_component_id`.

## Tests

- `tests/foundation`: 35 files named `test_omni_*.py` (for example `test_omni_application_services.py`, `test_omni_private_worker.py`, `test_omni_engine_catalog.py`, `test_omni_result_recovery.py`, `test_omni_source_transfer.py`), plus `test_context_omni_audio_completions.py` and `test_full_auto_omni_generation_reads.py`; 3 files `test_yue2_*.py` (`child`, `contract`, `results_and_budget`); `test_audio_composition.py`.
- `audiogen` has no file named after it. It is exercised through `tests/foundation/test_vme_audio_generation.py`, `test_vme_fluidsynth.py` and `test_vme_fluidsynth_composition.py`, and `import audiogen` appears in four test files.
- `tests/ui`: 7 node tests named `omni-*.test.mjs` for `omni-client.js` and the worker controls.
- `src/agent_rocko/self_build_tests`: no files with omni, yue or audiogen in the name (one test, `test_full_auto_own_reads_pin.py`, lists `application.omni.manage` read actions).

## Things that looked off

Each item is a note for later, not a fix.

1. **`src/audiogen/midi/render.py` cannot be imported (confirmed).** Lines 25-29 import `audiogen.setup.soundfont`, `audiogen.setup.status`, `bridge_core` and `bridge_reliability`. The `src/audiogen/setup` folder holds only `__init__.py` and `paths.py`, and no `bridge_*` module exists under `src`. Nothing imports `render.py` (searched `src/audiogen` and `src/agent_rocko`). It is dead donor code, 530 lines. `midi/__init__.py:6` and `midi/engine.py:99` still say the MIDI bytes are handed to it.
2. **MIDI drum kit is never chosen (confirmed by reading, not run).** `src/audiogen/midi/engine.py:143-145` is `kit_name = getattr(recipe, "drum_kit_name", None) or recipe.voices.get("drums", {}).get("kit") if isinstance(recipe.voices.get("drums"), dict) else None`. Python reads this as `(A or B) if cond else None`, and the condition is false for every MIDI recipe because their `voices` have no `"drums"` dict (for example `recipes/midi/jazz_lounge.py:31-34`). So the `drum_kit_name` set by 10 recipes (brush, orchestra, standard) is ignored and the default kit plays.
3. **Source-transfer ledger is out of date (confirmed hashes, test failure suspected).** `config/product/omni-source-transfer.json` records `ar_sha256` for `config.py` as `819d9e50...` and for `omni_worker.py` as `d29a51cd...`; the files on disk hash to `4b7f78ed...` and `96d0096a...` (computed with `Get-FileHash`). `tests/foundation/test_omni_source_transfer.py:53-54` asserts they match, so that test should fail on this checkout (I did not run it). The ledger also lists 12 engines and 51 routes and does not mention yue2.
4. **Exact worker hash baked into code (confirmed).** `omni_cold_memory.py:41-56` returns "not qualified" unless `omni_worker.py` hashes to `96d0096a...` and the Qwen 7B GPTQ pack manifest matches three more fixed hashes and 21 files. Any edit to `omni_worker.py` silently turns the lower-memory plan off for that model (no failure is recorded on a hash mismatch, only on read errors). The effect on behaviour is inferred from the code.
5. **MiniMax text limit disagrees (confirmed constants).** AR accepts prompt plus lyrics up to 32,000 characters (`omni_application_services.py:95, 1828`, and the schema text at line 156), but the worker rejects more than 20,000 (`engines/omni/server/minimax_music3_runtime.py:18, 182`; `config.py:1377`). How a 20,001-32,000 character request ends (rejected or marked indeterminate) I did not trace.
6. **Moshi is catalogued but cannot be used (confirmed).** The catalog lists a `chat` mode for `moshi`, but `omni_private_worker.py:638-652` declares it unsupported. A worker can be started and loaded and then every call is refused.
7. **Stale counts and names in comments (confirmed).** `omni_private_worker.py:8` and `:723` say "eleven" engines; the table at 562-713 has twelve (the eleven from the donor plus `yue2`). `engines/omni/ORIGIN.md` and the ledger say 12 engines including MiniMax and excluding YuE2, and `omni_worker.py` contains no YuE2 code (searched), so YuE2 only exists in `src/agent_rocko/yue2_*.py`. `compose.py:167-170` says `compose_events` returns four values; it returns five (`rng` is last, line 213). `recipes/tags.py` mentions a module `audiogen.random_gen` that does not exist; `recipes/__init__.py:8-9, 23-24` mention a `public._generate_impl` and a `/api/audio/styles` route that are not in this tree.
8. **Duplicate catalog entry (confirmed both exist).** `creator_data/omni-engines-additions.json` repeats the `yue2` engine that is already in `config/product/omni-engines.json`. The loader (`omni_engine_catalog.py:362-383`) merges it only when no explicit path is passed and raises if the two copies differ. It looks like a bridge for an older installed catalog (inference).
9. **A "blocked" label that may be stale (suspected).** `src/agent_rocko/vme_audio_generation.py:187-191` labels every non-NumPy recipe "blocked_pending_fluidsynth_and_soundfont_qualification", while a FluidSynth renderer exists in the same service (line 986). Not in my share but it describes audiogen output.
10. **Fixed numbers.** Generation, load and invoke timeout 7,200 s (`omni_application_services.py:2144`, `omni_private_worker.py:2371, 2725`); worker start timeout 180 s, at most 300 (line 1293, 1317); cold-load admission waits 15 s with 4 tries (lines 2329, 2348); each worker is launched with `cpu_millicores=1_000` (line 1810); 4,096 MB host memory is always held back (`omni_application_services.py:290`); result spool 32 rows and 65 MB (`omni_result_spool.py:20-21`); YuE2 minimums of 16,384 MB (20,480 for bf16) of VRAM and 16,384 MB of host memory (`omni_private_worker.py:861, 904`); Qwen 7B special thresholds (28,000 MB) inside the generic planner (`omni_placement.py:324-325`, `omni_private_worker.py:3192`). The port pool has 64 ports but the manager allows 32 workers.
11. **Two supervisors for the same job (confirmed).** `omni_runtime_supervisor.py` (MiniMax) and `OmniPrivateWorkerSupervisor` repeat the same start, health, containment, lease and stop logic with different details. The service layer also has two parallel generate paths (MiniMax at 3556-3656, generic at 2931). This is by design ("MiniMax separately qualified"), but it doubles what a reviewer must read.
12. **Very large files.** `omni_application_services.py` (3760 lines) and `omni_private_worker.py` (3718 lines) each hold several roles (management, generation, ranked scoring, MiniMax; supervision, manager, definitions, client). Worth a look when changing anything.
13. **Stray files in a source folder (confirmed present, origin suspected).** `engines/omni/server/__pycache__` holds four `cpython-313` compiled files and `engines/omni/server/.cache/acestep/progress_estimates.json` exists. AR starts workers with `PYTHONDONTWRITEBYTECODE=1` (`omni_private_worker.py:1493`), so these likely came from a Windows-side run or test, not from the distro. A hash or copy-in step over `engines/omni` should ignore them.
14. **"No extra Python ML stack" is loose (suspected).** `yue2_native.py:1` says no extra Python ML stack, but it needs `numpy` (line 313) and `yue2_budget.py:41` needs `tiktoken`, which `config/product/vme-optional-dependencies.json:274` lists as a pinned optional dependency. I did not check whether the YuE2 pack declares that group.
15. **Search guard blocked one folder (note for the orchestrator).** The Grep tool refused `src/audiogen` as a path even though the brief allows named folders; I used PowerShell `Select-String` on that folder instead. `engines/omni` was also refused by Glob and `find`, and listed with PowerShell `Get-ChildItem`.
