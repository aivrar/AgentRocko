# Libraries, engines, and runtimes

> This index uses the development tree's catalog as read from `config/product/` on 2026-10-30. The packaged Tester's snapshot of 2026-10-20 had 62 optional components; the development catalog has 87. The installed state on a particular machine may differ, and the app is under construction, so counts can change. The `inventory/*.json` extracts in this folder are still the Tester snapshot; the counts and ids below were recomputed from the development files.

The catalog marks two optional components `default_installed`: `omni.core` (Omni core services) and `tts.core` (TTS core service). It does not mark the other 85 as installed by default. Use Models → Engines to inspect the state of this copy and Models → Install to review optional components. Qualified in the catalog and installed on the machine are different facts. A successful job is a third fact. This chapter copies the catalog status only.

Of the 87 optional components, 86 are `qualified`. `tts.vits` (VITS) is `pending_ar_qualification`. In the shared dependency groups, `system.native-build` is `pending_ar_qualification`. The other thirteen of the fourteen shared groups are qualified. Shared groups are install roots. They are not sidebar items.

The catalog includes skill-route capabilities but no published skill-route assignments (the published-routes file lists zero).

## Where each family is installed and run

| Family | Install or review | Run or inspect |
| --- | --- | --- |
| First model connection | `#/models/connect`, `#/welcome/start` | `#/chat/conversation`, `#/models/playground` |
| Optional components and packs | `#/models/install` | `#/models/engines`, `#/settings/system` |
| Loaded instances and placement | `#/models/load`, `#/models/lmstudio` | `#/models/loaded`, `#/models/routes`, `#/models/capacity` |
| Hosted APIs | `#/models/connections` | `#/models/routes` |
| Hosted image and video (OpenAI, xAI) | A saved API key on `#/models/connections`, under the provider name `openai` or `xai` | The "Hosted image & video" disclosure on `#/media/library`; capability `media.hosted` |
| Speech | `#/models/install` for each `tts.*` pack | `#/create/speech`, and timeline speech in the video editor |
| Image generation | `#/models/install` for the `omni.*` packs | `#/create/visual` |
| Omni music and audio | `#/models/install` | `#/create/audio`, local tab AI Engines |
| In-process audiogen | Shared media graph. FluidSynth is a separate optional install | `#/create/audio`, local tab Soundtrack Composer |
| Specialist text | `omni.anygpt` | `#/create/text` |
| Comfy | `omni.comfyui`, `comfy.libraries` | `#/create/workflows` |
| Audio finish | Shared media graph | `#/create/finish` |
| Video editor | `system.media-core`. FluidSynth is optional and is not required to open the editor | `#/projects/video` |
| Browser tool | `tools.browser-control` | Canvas browser tools, from `#/chat/canvas` |
| Codex CLI, Grok CLI | `#/models/install` | A model route, then Chat, after the install review |
| API surface | `#/api/server` and Settings → System | `#/api/routes`, `#/api/documentation` |

Fleet preset cards are on `#/models/library`. There are 20 (the twentieth is `local.strata-qwen36`, "Strata Qwen3.6 (single GGUF)", which needs the installed Strata engine, at least 32 GiB of RAM and one selected GPU, and says its model qualification is pending). Each card includes "Starts a model: No". The team panel is on `#/models/capacity`. Apply creates a logical team and its agents. It does not download, install, start, or take a model route. The four team names are in chapter 08.

## Base runtime

Windows x64, WebView2, and WSL 2, as chapter 00 describes. The product file names direct CPython 3.14.7, qualified, with no virtual environment by default. `system.media-core` is the pinned Linux media tools, including the FFmpeg lock. `python.media-core` is the shared Python graph for TTS, Omni, and VME. They are different installs.

## Inference engines

Nineteen inference components. Ids, in catalog order:

`inference.sglang`, `inference.vllm-isolated`, `inference.vllm`, `inference.llama-cpp.stock`, `inference.llama-cpp.stock-cuda`, `inference.llama-cpp.buun`, `inference.llama-cpp.rotor`, `inference.llama-cpp.prism`, `inference.llamampere`, `inference.beellama`, `inference.ik-llama`, `inference.llama-cpp.expert-cache`, `inference.llama-cpp.stock-next`, `inference.ninfer-3090`, `inference.exllamav3`, `inference.hyperqwen`, `inference.strata`, `inference.tqllm`, `inference.magnitude`.

The catalog records these limits in individual component descriptions (unchanged from the Tester snapshot):

| Id | Limit already written in the catalog summary |
| --- | --- |
| `inference.llama-cpp.stock-cuda` | NVIDIA Ampere sm86, including RTX 3090 and RTX 3060 |
| `inference.ninfer-3090` | Prepared `.ninfer` only. Private RTX 3090 proof. Other GPUs unqualified. No weights included |
| `inference.exllamav3` | ExLlamaV3 with pinned Tabby. Private RTX 3090 proof. No weights included |
| `inference.hyperqwen` | Isolated patched vLLM. Graph and FP8 modes unqualified. No weights included |
| `inference.strata` | Linux x86_64 AVX2, one NVIDIA sm86 GPU, driver 580+. Private 3090 proof for one 16K sequence |
| `inference.tqllm` | CUDA sm86, supported Qwen GGUF, one or two 16K slots tested |
| `inference.magnitude` | One NVIDIA GPU, at most two admitted requests. No desktop, boot service, updater, or weights |

The fleet presets describe `inference.llama-cpp.stock-next` as speculation (`llama.cpp b11429`) and `inference.llama-cpp.expert-cache` as a proposal. In the development catalog `inference.vllm` targets version `0.31.0` (the Tester had `0.28.0+agentrocko.1`) and `creative.libraries` targets `2026.10.27.1` (the Tester had `2026.09.19`). The installed catalog is the place to check their current descriptions. Preset ids use a `local.` prefix.

## Frontier CLIs

`cli.codex` and `cli.grok`. Both are frontier-cli components. Install reviews them. Chat uses them only after a route exists.

## Speech

`tts.core` is the speech-engine component and is installed by default. Thirty-one TTS model packs and eight speech model packs are not. `tts.audiocpp` (kind creator-engine, "Optional native speech C ABI; reuses AR shared CUDA libraries and does not include model weights") is a separate native speech runtime.

TTS packs: `tts.kokoro`, `tts.dia`, `tts.fish`, `tts.f5`, `tts.drama3`, `tts.audex`, `tts.tada3b`, `tts.tada`, `tts.lux`, `tts.bark`, `tts.xtts`, `tts.chatterbox`, `tts.chatterbox_turbo`, `tts.qwen3tts_design`, `tts.qwen3tts_custom_small`, `tts.qwen3tts_custom`, `tts.breeze`, `tts.qwen3tts_base_small`, `tts.qwen3tts_base`, `tts.chatterbox_mtl`, `tts.qwen`, `tts.vibevoice`, `tts.higgs`, `tts.speecht5`, `tts.parler`, `tts.outetts`, `tts.vits`, `tts.edge`, `tts.voxcpm2`, `tts.csm`, `tts.orpheus`.

Speech model packs: `tts.whisper` (transcription, Base checkpoint), the size packs `tts.whisper_tiny`, `tts.whisper_small`, `tts.whisper_medium`, `tts.whisper_large` and `tts.whisper_turbo`, `tts.underdog` (Underdog Bark 3.0 Clean: disfluency-removing English speech recognition, hosted by the Whisper worker and selectable wherever a Whisper size is accepted), and `tts.voxtral`. The Speech page and `tts-whisper-panel.js` are where Whisper is documented.

Thirty-four lock ids match the TTS and speech packs (every one except `tts.core` and the five Whisper size packs): `audex`, `bark`, `breeze`, `chatterbox`, `chatterbox_mtl`, `chatterbox_turbo`, `csm`, `dia`, `drama3`, `edge`, `f5`, `fish`, `higgs`, `kokoro`, `lux`, `orpheus`, `outetts`, `parler`, `qwen`, `qwen3tts_base`, `qwen3tts_base_small`, `qwen3tts_custom`, `qwen3tts_custom_small`, `qwen3tts_design`, `speecht5`, `tada`, `tada3b`, `underdog`, `vibevoice`, `vits`, `voxcpm2`, `voxtral`, `whisper`, `xtts`. A lock file is not a second qualification. `vits` remains the pending component.

## Omni engines

Thirteen engines. MiniMax Music 3 is the only one marked `verified`. The other twelve are `deferred` and `source_transferred`. The button on the Create page can still be there. Catalog confidence is a separate sentence. Current modalities are audio, text, and image. No engine lists `video` or `music` as its own modality.

| Id | Name | Confidence | Modalities | Where it runs |
| --- | --- | --- | --- | --- |
| `ace_step` | ACE-Step 1.5 | deferred | audio, text | AI Engines |
| `audio_lab` | Stable Audio Lab | deferred | audio, text | AI Engines |
| `anygpt` | AnyGPT | deferred | text | Specialist Text |
| `minicpm_o` | MiniCPM-o | deferred | audio, image, text | Image & Video and AI Engines |
| `minimax_music3` | MiniMax Music 3 | verified | audio, text | AI Engines |
| `moshi` | Moshi | deferred | audio, text | AI Engines |
| `moss_sfx` | MOSS SoundEffect | deferred | audio, text | AI Engines |
| `moss_tts` | MOSS TTS | deferred | audio, text | AI Engines |
| `nemotron_nano_omni` | Nemotron 3 Nano Omni | deferred | image, text | Image & Video |
| `qwen3_omni` | Qwen3 Omni 30B | deferred | image, text | Image & Video |
| `qwen_omni_3b` | Qwen2.5 Omni 3B | deferred | image, text | Image & Video |
| `qwen_omni_7b` | Qwen2.5 Omni 7B | deferred | image, text | Image & Video |
| `yue2` | YuE2 | deferred | audio, text | AI Engines |

Packs that feed them are the `omni.*` component packs, including `omni.anygpt`, `omni.minicpm-o`, `omni.minimax-music3`, `omni.audio-lab`, `omni.ace-step`, `omni.moss-source`, and, new since the Tester, `omni.yue2` with its variants `omni.yue2-q4`, `omni.yue2-bf16`, `omni.yue2-instrumental` and `omni.yue2-real-audio`. `omni.moss-source` is the source pack the MOSS model packs depend on. `omni.comfyui` is the Comfy component, not one of these thirteen engines. YuE2 shares the managed audio.cpp runtime and keeps its weights on the model volume. Its load controls (Create → Music & Audio → AI Engines) are a composition adapter (none or instrumental), a sound adapter (none or real-audio-v9), a strength from 0 to 2 for each, and whether to keep model stages cached between requests; changes take effect after unload and reload. The initial profile uses one CUDA GPU and reserves at least 16 GiB of VRAM.

The Image & Video page says MiniCPM-o offers image and audio input in Chat, plus speech output, and that video input is unavailable.

## Comfy, video, and the browser

`omni.comfyui` and `comfy.libraries` install from Models → Install and run on `#/create/workflows`. On that page, Extensions, Workflow GPU placement, and Workflow requirements are the three disclosures written in chapter 05. `creative.libraries` is the other creator bundle. Upstream Comfy under `engines/comfy/upstream/` is not a chapter of this book.

`system.media-core` is the pinned FFmpeg lock the editor's renderer uses. `vme.audio.fluidsynth` and `vme.audio.soundfont` are optional. Numpy audiogen does not wait on them. A fluidsynth recipe raises `vme.audio.backend_not_qualified` until the qualified binary and soundfont exist.

`tools.browser-control` is the one product-tool component. The catalog description says the qualified path is Playwright and the Chromium headless shell, and that Camoufox remains an unqualified fallback.

## Audiogen recipes

The user path is Soundtrack Composer. The dropdown is the service list: 38 static recipes in `inventory/audiogen-recipes.json`, plus 13 numpy Thumpr styles registered from the genre file. Thumpr display names are Hip-Hop, House, Techno, Rock, Metal, Lo-Fi, Trap, Drum & Bass, Funk, Reggaeton, Afrobeat, Jazz, and Ambient. Ids look like `thumpr_hip_hop`.

Static groups, from the file names:

- MIDI: acoustic folk, blues walking, bossa nova, celtic folk, cinematic orchestral, classical solo piano, flamenco, gospel, jazz lounge, lofi chillhop, reggae, samba, solo piano sad, solo piano upbeat, trailer epic.
- Numpy and synth: acid, ambient evolving, chiptune, cinematic ambient, dark trailer, deep house, dnb, dreamy pad, drone, dubstep, industrial, lo-fi house, synthwave, techno, tense pulse, thumpr symbolic, trap.
- Sound effects: ambient rain, ambient wind, drone sub, impact, riser, vinyl crackle, whoosh.

A listed MIDI style is not a promise that it plays. Numpy styles are the ones that do not wait on FluidSynth. The producer stamp on a generated artifact is `agent-rocko.vme.audiogen`.

## Packs, locks, and wheels

Sixty-three pack manifests, fifteen native lock files, and seventy-one wheels (the Tester had 39, 14 and 33). The files are in `config/product/component-packs/`, `component-locks/` and `python-wheels/`; the Tester-era names are in `inventory/packs-locks-wheels.json`. Wheels are pinned for optional installs, and some packages now appear twice with the suffixes `+agentrocko.1` and `+agentrocko.2`. This book does not document wheel internals. Locks cover Codex, Grok, the llama.cpp family variants, BeeLlama, ik_llama, llamAmpere, NInfer, FluidSynth, and audio.cpp (`tts.audiocpp`).

## What the agent can call

The preserved donor harness and the live tool surface are separate libraries.

The donor harness under `config/product/harness-library/` has 239 donor tools with production registry and execution turned off. Those names are not the buttons in Chat.

Live tools use `application.<capability_id>`, with an additional `application.<capability_id>.effects` projection for five mixed capabilities: `media.hosted`, `self_build.manage`, `connectors.invoke`, `browser.control`, and `models.fleet`. The catalog identifies effect calls as approval-requiring and observational calls separately. Chat also offers bounded automatic permissions for certain actions; their limits and the actions that still ask are described in [Chat](03-chat.md#chat). The action split is in [WRITER-FACTS.md](../WRITER-FACTS.md). `inventory/mediated-tools.json` lists 17 extra literal tool ids, including `web.fetch` and `web.search`; the computed application-tool ids are additional.

Chat → Manage and Operations → Govern are where a person meets tools.

## Capabilities

Seventy-one capabilities and 73 route entries in the development catalog (`config/product/application-services.json`) on 2026-10-30; the ids are the same as in the Tester snapshot of 2026-10-20, and the development OpenAPI file lists 73 paths. The Documentation tab is the schema. Grouped by prefix:

| Prefix | Ids |
| --- | --- |
| artifacts | `artifacts.content`, `artifacts.manage`, `artifacts.read` |
| browser | `browser.control` |
| canvases | `canvases.manage`, `canvases.read` |
| capabilities and contracts | `capabilities.discover`, `contracts.read` |
| components | `components.manage`, `components.read` |
| connectors | `connectors.invoke`, `connectors.manage` |
| comfy | `comfy.bridge`, `comfy.manage`, `comfy.workflows` |
| harness | `harness.chat`, `harness.operations` |
| logs | `logs.read`, `observability.read` |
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
| orchestrators (capability ids keep this word; the app calls them agents) | `orchestrators.read`, `orchestrators.plan`, `orchestrators.manage`, `orchestrators.chat` |
| implementation and history | `implementation.read`, `history.read` |
| self build | `self_build.application_update`, `self_build.manage` |
| skills | `skills.routes.read`, `skills.routes.manage` |
| workspaces | `workspaces.read`, `workspaces.manage` |
| publications | `publications.read`, `publications.manage` |
| server | `server.read`, `server.manage`, `server.clients`, `server.cli`, `server.client` |

## Source read

- [CATALOG.md](../CATALOG.md) (Tester snapshot of 2026-10-20)
- `config/product/optional-components.json`, `omni-engines.json`, `inference-fleet-presets.json`, `tts-engine-lock-status.json`, `application-services.json` (development tree, read 2026-10-30)
- `inventory/optional-components.json`, `inventory/omni-engines.json`, `inventory/inference-presets.json`, `inventory/tts-engine-locks.json`, `inventory/audiogen-recipes.json`, `inventory/capabilities.json`, `inventory/mediated-tools.json`
- Chapters 05, 07, and 08 for the pages named above

## Figures worth capturing

- Engines with `tts.vits` marked pending beside a qualified row (the only pending component), and one inference row whose summary still says no weights are included.
- Library preset cards cropped so "Starts a model: No" is readable.
- Soundtrack Composer style menu scrolled to a numpy name and a MIDI name, captioned so a MIDI row is not read as ready to play.
- Install review for one pack, before confirm. The runtime-source notice from older evidence stays out of the crop.
