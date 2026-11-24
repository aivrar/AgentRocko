# Catalog the libraries chapter expands

Facts below were read from the Tester release on 2026-10-20. The JSON extracts in `inventory/` hold every row. This file is the outline and the limits. When you write `book/12-libraries.md`, copy ids and display names from the JSON, and read the matching object's `description` or `summary` in the source catalog before you shorten it.

Regenerate with:

```powershell
python E:\AgentRocko\website\manual\tools\extract_release_inventory.py
```

## Where a person meets each family

| Family | Install / review | Run / inspect |
| --- | --- | --- |
| First model connection | `#/models/connect`, `#/welcome/start` | `#/chat/conversation`, `#/models/playground` |
| Optional components and packs | `#/models/install` | `#/models/engines`, `#/settings/system` |
| Loaded instances and placement | `#/models/load`, `#/models/lmstudio` | `#/models/loaded`, `#/models/routes`, `#/models/capacity` |
| Hosted APIs | `#/models/connections` | `#/models/routes` |
| Speech | `#/models/install` (`tts.*`) | `#/create/speech`, timeline speech in the video editor |
| Image and video generation | `#/models/install` (`omni.*`) | `#/create/visual` |
| Music and Omni audio | `#/models/install` | `#/create/audio` |
| Specialist text | AnyGPT pack | `#/create/text` |
| Comfy workflows | `omni.comfyui`, `comfy.libraries` | `#/create/workflows` |
| Audio finish | shared media graph | `#/create/finish` |
| Video editor runtime | `system.media-core`, optional FluidSynth | `#/projects/video` |
| Browser tool | `tools.browser-control` | Canvas browser tools, opened from `#/chat/canvas` |
| Codex CLI, Grok CLI | `#/models/install` | model routes and Chat, after the install review |
| API surface | Settings → System and `#/api/server` | `#/api/routes`, `#/api/documentation` |

## Optional components (62)

Source: `config/product/optional-components.json` → `components[]`. Qualification is `target.qualification_status`. Full rows: `inventory/optional-components.json`.

`default_installed: true` only for `omni.core` (Omni core services) and `tts.core` (TTS core service). Everything else defaults to not installed.

Catalog qualification: 61 `qualified`, one pending: `tts.vits` (VITS).

### By kind

| Kind | Count | Ids |
| --- | --- | --- |
| product-tool | 1 | `tools.browser-control` |
| inference-engine | 19 | `inference.sglang`, `inference.vllm-isolated`, `inference.vllm`, `inference.llama-cpp.stock`, `inference.llama-cpp.stock-cuda`, `inference.llama-cpp.buun`, `inference.llama-cpp.rotor`, `inference.llama-cpp.prism`, `inference.llamampere`, `inference.beellama`, `inference.ik-llama`, `inference.llama-cpp.expert-cache`, `inference.llama-cpp.stock-next`, `inference.ninfer-3090`, `inference.exllamav3`, `inference.hyperqwen`, `inference.strata`, `inference.tqllm`, `inference.magnitude` |
| frontier-cli | 2 | `cli.codex`, `cli.grok` |
| creator-engine | 3 | `omni.core`, `omni.comfyui`, `vme.audio.fluidsynth` |
| creator-pack | 2 | `omni.audio-lab`, `omni.ace-step` |
| creator-model-pack | 10 | `omni.anygpt`, `omni.minicpm-o`, `omni.minimax-music3`, `omni.moshi`, `omni.moss-sfx`, `omni.moss-tts`, `omni.nemotron-nano-omni`, `omni.qwen3-omni`, `omni.qwen-omni-3b`, `omni.qwen-omni-7b` |
| speech-engine | 1 | `tts.core` |
| tts-model-pack | 18 | `tts.kokoro`, `tts.dia`, `tts.fish`, `tts.f5`, `tts.bark`, `tts.xtts`, `tts.chatterbox`, `tts.qwen`, `tts.vibevoice`, `tts.higgs`, `tts.speecht5`, `tts.parler`, `tts.outetts`, `tts.vits`, `tts.edge`, `tts.voxcpm2`, `tts.csm`, `tts.orpheus` |
| speech-model-pack | 2 | `tts.whisper`, `tts.voxtral` |
| audio-content-pack | 1 | `vme.audio.soundfont` |
| creator-library-bundle | 2 | `creative.libraries`, `comfy.libraries` |
| creator-source-pack | 1 | `omni.moss-source` |

Several later inference engines carry a catalog summary that limits hardware. Read those summaries into the manual instead of replacing them with "works on your GPU":

| Id | Limit already written in the catalog summary |
| --- | --- |
| `inference.llama-cpp.stock-cuda` | NVIDIA Ampere sm86, including RTX 3090 and RTX 3060 |
| `inference.ninfer-3090` | Prepared `.ninfer` only. Private RTX 3090 proof. Other GPUs unqualified. No weights included |
| `inference.exllamav3` | ExLlamaV3 with pinned Tabby. Private RTX 3090 proof. No weights included |
| `inference.hyperqwen` | Isolated patched vLLM. Graph and FP8 modes unqualified. No weights included |
| `inference.strata` | Linux x86_64 AVX2, one NVIDIA sm86 GPU, driver 580+. Private 3090 proof for one 16K sequence |
| `inference.tqllm` | CUDA sm86, supported Qwen GGUF, one or two 16K slots tested |
| `inference.magnitude` | One NVIDIA GPU, at most two admitted requests. No desktop, boot service, updater, or weights |

`inference.llama-cpp.stock-next` is named in the fleet presets as speculation (`llama.cpp b11429`). `inference.llama-cpp.expert-cache` is named as a proposal. Keep those words if they are still on the preset.

Browser control's description says Camoufox remains an unqualified fallback. The qualified path is Playwright and the Chromium headless shell.

## Shared dependency groups (14)

Same file, `shared_dependency_groups[]`. These are shared install roots, not extra sidebar items. Twelve are `kind: python` and two are `kind: system`.

Qualified: `system.media-core`, `python.accelerated-inference`, `python.vllm-runtime`, `python.browser-control`, `python.media-core`, `python.vme-midi`, `python.service-core`, `python.speech-transcription`, `python.comfy-stack`, `python.creative-libraries`, `python.voxtral-runtime`, `python.edge-speech`, `python.qwen-gptq-runtime`.

Pending: `system.native-build` (Shared native build toolchain).

`python.media-core` is the shared TTS, Omni, and VME Python graph. `python.comfy-stack` is the shared ComfyUI and Omni graph. `system.media-core` is the pinned Linux media tools (the FFmpeg lock). Say that in the video chapter so the editor's renderer is not described as a loose download.

## Inference fleet presets (19)

Source: `config/product/inference-fleet-presets.json`. Rows in `inventory/inference-presets.json`.

`local.sglang-throughput`, `local.vllm-isolated`, `local.vllm-throughput`, `local.llama-cpp-stock`, `local.llama-cpp-stock-cuda`, `local.llama-cpp-buun`, `local.llama-cpp-rotor`, `local.llama-cpp-prism`, `local.llamampere`, `local.beellama`, `local.ik-llama`, `local.llama-cpp-expert-cache`, `local.llama-cpp-stock-next`, `local.ninfer-3090`, `local.exllamav3`, `local.hyperqwen`, `local.strata`, `local.tqllm`, `local.magnitude`.

Team specs are a panel on `#/models/capacity`, not a Settings or Chat control. Display names: General quality-gated team, Parallel coding and review team, Parallel research and review team, Multimodal creator and review team. Roles, seat triples, and the Review / Apply behavior are in `inventory/inference-teams.json` and [WRITER-FACTS.md](WRITER-FACTS.md). Apply creates a logical team and owned capsules. It does not download, install, start, or take a model route. Fleet preset cards are on `#/models/library`.

## Speech locks (20)

Source: `config/product/tts-engine-lock-status.json`.

`bark`, `chatterbox`, `csm`, `dia`, `edge`, `f5`, `fish`, `higgs`, `kokoro`, `orpheus`, `outetts`, `parler`, `qwen`, `speecht5`, `vibevoice`, `vits`, `voxcpm2`, `voxtral`, `whisper`, `xtts`.

`vits` is the component whose catalog qualification is pending. The lock file existing is not a second, stronger status. Read the lock entry when you write that engine.

Whisper is transcription (`tts.whisper`, speech-model-pack). The Speech page and `tts-whisper-panel.js` are where it should be documented. Voxtral is the other speech-model-pack.

## Omni engines (12)

Source: `config/product/omni-engines.json`. The October 2026 audit's modality column is older. Use this table.

| Id | Name | Confidence | Transfer | Modalities in this catalog | Placement |
| --- | --- | --- | --- | --- | --- |
| `ace_step` | ACE-Step 1.5 | deferred | source_transferred | audio, text | component_split |
| `audio_lab` | Stable Audio Lab | deferred | source_transferred | audio, text | dedicated_single_device |
| `anygpt` | AnyGPT | deferred | source_transferred | text | standalone_sharding |
| `minicpm_o` | MiniCPM-o | deferred | source_transferred | audio, image, text | standalone_sharding |
| `minimax_music3` | MiniMax Music 3 | verified | verified | audio, text | dedicated_single_device |
| `moshi` | Moshi | deferred | source_transferred | audio, text | standalone_sharding |
| `moss_sfx` | MOSS SoundEffect | deferred | source_transferred | audio, text | dedicated_single_device |
| `moss_tts` | MOSS TTS | deferred | source_transferred | audio, text | dedicated_single_device |
| `nemotron_nano_omni` | Nemotron 3 Nano Omni | deferred | source_transferred | image, text | standalone_sharding |
| `qwen3_omni` | Qwen3 Omni 30B | deferred | source_transferred | image, text | standalone_sharding |
| `qwen_omni_3b` | Qwen2.5 Omni 3B | deferred | source_transferred | image, text | standalone_sharding |
| `qwen_omni_7b` | Qwen2.5 Omni 7B | deferred | source_transferred | image, text | standalone_sharding |

MiniMax Music 3 is the only engine marked `verified`. Document the others as present in the catalog with deferred confidence. Packs that feed them are the `omni.*` component packs.

## Packs, locks, and wheels

- 39 files in `config/product/component-packs/`. Names are in `inventory/packs-locks-wheels.json`. They cover the isolated inference runtimes, every Omni pack, the speech packs except the ones that are locks or pure Python packages, and `vme.audio.soundfont`.
- 14 files in `config/product/component-locks/`: Codex, Grok, the llama.cpp family variants, BeeLlama, ik_llama, llamAmpere, NInfer, and FluidSynth.
- 33 wheels in `config/product/python-wheels/`, pinned with `+agentrocko` local versions where the product rebuilt them (Kokoro, Chatterbox, F5, Fish, ACE-Step, Moshi, vLLM, Playwright, and others). List the wheel names in an appendix table. Do not document wheel internals.

`comfy.libraries` and `creative.libraries` are bundles, not single models. `omni.moss-source` is the source pack MOSS model packs depend on.

## In-app audiogen library

`src/audiogen/` is Agent Rocko's own composition code, separate from the Omni music models. The UI never imports it. The person reaches it on `#/create/audio` → Soundtrack Composer → `vme.audio` (`vme_audio_generation.py`, producer `agent-rocko.vme.audiogen`). Numpy recipes run without FluidSynth. Fluidsynth recipes raise `vme.audio.backend_not_qualified` until the qualified binary and soundfont exist. Copy the 38 static rows from `inventory/audiogen-recipes.json`, then add the 13 numpy Thumpr styles (`thumpr_*`) named in [WRITER-FACTS.md](WRITER-FACTS.md). The composer dropdown is `RECIPES`, which is both. Field labels and the check-then-generate gate are in that same file.

Recipe groups, from the file names:

- MIDI: acoustic folk, blues walking, bossa nova, celtic folk, cinematic orchestral, classical solo piano, flamenco, gospel, jazz lounge, lofi chillhop, reggae, samba, solo piano sad, solo piano upbeat, trailer epic.
- Numpy / synth: acid, ambient evolving, chiptune, cinematic ambient, dark trailer, deep house, dnb, dreamy pad, drone, dubstep, industrial, lo-fi house, synthwave, techno, tense pulse, thumpr symbolic, trap.
- Sound effects: ambient rain, ambient wind, drone sub, impact, riser, vinyl crackle, whoosh.

Supporting code: `theory.py`, `harmony.py`, `form.py`, `motif.py`, `humanize.py`, `compose.py`, `midi/`, `patterns/` (bass, drums, melody, thumpr), `synth/voices/` (fm, pad, perc, physical, sfx, subtractive), `synth/effects/` (dynamics, filters, modulation, time).

## Video and audio cores

| Path | What to say |
| --- | --- |
| `src/vme_core/audio_beat_analysis.py`, `audio_beat_attachments.py`, `manual_beat_map.py`, `manual_beat_reactors.py` | Beat grid and reactors behind `vme-beat-tools.js` |
| `src/vme_core/bridge_render_contract.py`, `contracts/render_contract.v2.json` | Render contract the editor's export uses |
| `src/vme_core/bridge_anim.py` | Animation bridge |
| `src/tts_audio_core/audio_editor.py`, `audio_io.py` | Shared edit and I/O for Audio Edit & Finish |
| `engines/tts_server/server/` | Speech worker implementation |
| `engines/omni/server/` | Omni worker implementation |
| `engines/comfy/upstream/` | Upstream Comfy. Out of the page-by-page manual |

## Application services (71)

Source: `config/product/application-services.json`. Each entry has `capability_id`, `summary`, routes, scopes, and flags for cancellation, dry run, and idempotency. Group the API chapter and the libraries chapter by prefix. Do not turn each capability into a fake settings page.

| Prefix | Capability ids |
| --- | --- |
| artifacts | `artifacts.content`, `artifacts.manage`, `artifacts.read` |
| browser | `browser.control` |
| canvases | `canvases.manage`, `canvases.read` |
| capabilities / contracts | `capabilities.discover`, `contracts.read` |
| components | `components.manage`, `components.read` |
| connectors | `connectors.invoke`, `connectors.manage` |
| comfy | `comfy.bridge`, `comfy.manage`, `comfy.workflows` |
| harness | `harness.chat`, `harness.operations` |
| logs / observability | `logs.read`, `observability.read` |
| models | `models.catalog`, `models.hub.read`, `models.hub.manage`, `models.inference`, `models.fleet`, `models.manage` |
| omni | `omni.generate`, `omni.manage` |
| operations | `operations.control`, `operations.read` |
| product | `product.state`, `product.state.supplemental` |
| resources | `resources.control`, `resources.read` |
| settings | `settings.manage`, `settings.read` |
| system | `system.health`, `system.shutdown` |
| tts | `tts.manage`, `tts.synthesize`, `tts.transcribe` |
| media | `media.audio`, `media.finish`, `media.hosted` |
| vme | `vme.production`, `vme.speech`, `vme.audio`, `vme.beats`, `vme.media_upload`, `vme.projects`, `vme.render`, `vme.timeline`, `vme.transcription` |
| orchestrators | `orchestrators.read`, `orchestrators.plan`, `orchestrators.manage`, `orchestrators.chat` |
| implementation / history | `implementation.read`, `history.read` |
| self_build | `self_build.application_update`, `self_build.manage` |
| skills | `skills.routes.read`, `skills.routes.manage` |
| workspaces | `workspaces.read`, `workspaces.manage` |
| publications | `publications.read`, `publications.manage` |
| server | `server.read`, `server.manage`, `server.clients`, `server.cli`, `server.client` |

`published-skill-routes.json` has `"assignments": []`. The skill route capabilities exist. No published route assignment shipped in this snapshot. Say that once. Do not invent a skill catalog.

## Harness behavior library

`config/product/harness-library/` is how the agent's tools behave. It is not a screen.

```
full-behavior-semantic-dispositions.json
recursive-phase-dispositions.json
required-tool-semantic-dispositions.json
required-tool-source-manifest.json
source-manifest.json
tool-source-manifest.json
tq-source/                         116 files
tq-tool-source/                     42 files
tq-required-tool-source/            31 files
```

Those files are donor evidence. `tool-source-manifest.json` records 239 unique tools with `production_registry_enabled` false and `execution_enabled` false. `source-manifest.json` records 59 profiles, 18 maintained skills, and 33 curated skills, with `production_routing_enabled` false. `required-tool-source-manifest.json` names 21 donor tool ids and is also not execution-enabled.

Live tool ids are built in `mediated_application_services.py`: `application.<capability_id>`, plus `application.<capability_id>.effects` for `media.hosted`, `self_build.manage`, `connectors.invoke`, `browser.control`, and `models.fleet`. Effect projections require exact user approval. `inventory/mediated-tools.json` lists 17 additional literal ids (repository, web, catalog). It is not the full surface. The action split is in [WRITER-FACTS.md](WRITER-FACTS.md).

Use that rule when Chat → Manage or Operations → Govern describes a tool. The manual lists the user-visible name and whether approval is required. It does not paste the disposition JSON.

## Base runtime, once

From `agent-rocko.json`, `app.json`, `instance.ini`, and `START HERE.txt`:

- Product release 0.1.0, service id `agent_rocko`.
- Linux distro, direct CPython 3.14.7, no virtual environment by default.
- Product ingress `127.0.0.1:10190`, one public HTTP endpoint, authentication required before any non-loopback exposure. WebSocket is listed as planned, not implemented.
- This Tester copy overrides the port to 10191 and the distro name to `linbox-Agent_Rocko_Tester`.
- Window 1440×900. WebView2. WSL 2. First use imports the Linux image and creates empty model storage.
- `Create another copy.cmd` makes another folder with its own name, port, and Linux identity, and it does not copy chats, accounts, models, or a used Linux disk.
