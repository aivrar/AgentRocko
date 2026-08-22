# Live VHDX interiors (2026-08-13)

Companion to [05-SHARED-DEPENDENCIES-AND-MERGE.md](../05-SHARED-DEPENDENCIES-AND-MERGE.md).
These are **running WSL trees**, not the Windows source trees. Inspected
by `wsl -d <distro>` on 2026-08-13. Dual host GPUs: **RTX 3060 + RTX 3090**.
vLLM warned: set `CUDA_DEVICE_ORDER=PCI_BUS_ID`.

Windows VHDX `Length` (sparse; not allocated bytes): TQ ~537 GiB,
TTS ~411 GiB, Omni ~878 GiB, VME leftover ~1.06 GiB (unused).

---

## TQ — `linbox-TQ_Server`

| Item | Live value |
| --- | --- |
| Python | `/opt/tq-python` **3.13.14** (Clang 22.1.3) |
| torch | **2.11.0+cu130** |
| vLLM | **0.26.0** (docs/default pin was 0.24.0 — **live drift**) |
| `/opt/models` | **341G** |
| GGUF files | **21** |
| `/var/cache/tq-bridge` | 575M |
| `/opt/llama-stock` | 2.8G |
| `/opt/llama-buun` | 3.3G |
| `/opt/llama-rotor` | 1.2G |
| `/opt/llama-prism` | 544M |
| `/opt/tq-python` | **11G** |

### `/opt/models` top-level

Loose GGUF:

- `Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_P.gguf` — 5,369,246,688 (~5.00 GiB)
- `Qwen3.5-35B-A3B-Q4_K_M.gguf` — 21,169,116,992 (~19.7 GiB)
- `mmproj-Qwen3.5-35B-A3B-BF16.gguf` — 902,822,016 (~861 MiB)

Directories (maxdepth-2 children):

| Path | Role |
| --- | --- |
| `.cache/huggingface` | HF blob cache inside the model root |
| `Holo2-4B` | Holo-2 4B |
| `Nanbeige/Nanbeige4.2-3B` | Nanbeige 4.2 3B (HF/vLLM layout) |
| `owao/Nanbeige4.2-3B-GGUF` | Nanbeige 4.2 3B GGUF |
| `Edge-Quant/Nanbeige4.1-3B-Q4_K_M-GGUF` | Nanbeige 4.1 3B Q4_K_M |
| `QuantTrio/Qwen3.6-27B-AWQ` | Qwen3.6 27B AWQ |
| `Qwen3.6-27B-UD-Q4_K_XL` | Unsloth Dynamic Q4_K_XL |
| `Qwen3.6-27B-int4-AutoRound` | int4 AutoRound |
| `Qwopus3.5-27B-v3-FP8-vllm-ready` | FP8 vLLM-ready |
| `YTan2000/Qwen3.6-27B-TQ3_4S` | TQ3_4S quant |
| `Youssofal/Qwen3.6-35B-A3B-Abliterated-Heretic-GGUF` | 35B-A3B GGUF |
| `batiai/Qwen3.6-27B-GGUF` | 27B GGUF |
| `byteshape/Qwen3.5-35B-A3B-GGUF` | 35B-A3B GGUF |
| `groxaxo/Qwen3.6-27B-GPTQ-Pro-4bit` | GPTQ-Pro 4bit |
| `nvidia/Qwen3.6-27B-NVFP4` | NVFP4 |
| `unsloth/Qwen3.6-27B-NVFP4` | Unsloth NVFP4 |
| `unsloth/Ornith-1.0-35B-GGUF` | Ornith 35B GGUF |
| `deepreinforce-ai/Ornith-1.0-9B-GGUF` | Ornith 9B GGUF |
| `deepreinforce-ai/Ornith-1.0-35B-GGUF` | Ornith 35B GGUF |
| `prism-ml/Ternary-Bonsai-27B-gguf` | Ternary Bonsai GGUF |
| `prism-ml/Ternary-Bonsai-27B-AWQ-4bit` | Ternary Bonsai AWQ |
| `yuxinlu1/gemma-4-12B-agentic-fable5-composer2.5-v2-3.5x-tau2-GGUF` | Gemma 12B agentic GGUF |
| `yuxinlu1/gemma-4-12B-coder-fable5-composer2.5-v1-GGUF` | Gemma 12B coder GGUF |
| `dots.ocr-1.5` | OCR |
| `bartowski` | (empty/shallow at listing) |

Merge note: these blobs stay **TQ-owned**. Share by path/copy/reflink onto
a suite cache, not by pointing Omni/TTS venvs at `/opt/models`.

---

## Omni — `linbox-Omni_Studio`

`/opt/omni_studio/models` is a symlink to `/var/lib/omni_studio/models`.
Shallow `find` on the symlink can look empty; inspect persist.

Live Python venv: `/opt/omni_studio/venv/bin/python`.
Confirmed import: **torch 2.7.1+cu128 True**, **transformers 4.57.6**.
System `python3` is not the authority — use the venv.

| Tree | Size |
| --- | ---: |
| `/var/lib/omni_studio/models` | **444G** |
| `/var/lib/omni_studio/comfyui/models` | **287G** |
| `/opt/omni_studio/models` | 0 (symlink; `du` does not follow) |

### Persist model tree (`/var/lib/omni_studio/models`)

Top-level: `ace_step`, `audio_lab`, `comfyui`, `hf_datasets`, `hub`,
`lora`, `minimax_music3`, `modules`, `omni`, `torch`, `xet`.

**Audio Lab local copies:** `sao-open-1.0`, `sao-open-small`,
`sao-instrumental`, `foundation-1-diffusers`, `audialab-edm`,
`nekochu-music`, `rc-infinite-pianos`, `rc-vocal-textures`, `vae`,
`clap`, `custom`.

**Omni local copies:** `moss-tts-local-v1.5`, `moss-audio-tokenizer-v2`,
`moss-soundeffect-v2.0`, `qwen3-omni-30b-instruct`,
`qwen-omni-7b-gptq-int4`, `qwen-omni-7b`, `qwen-omni-3b`,
`nemotron-nano-omni-30b-bf16`, `minicpm-o`, `moshi`, `anygpt`.

**HF hub cache (`models/hub`)** — downloaded repos observed:

- `ACE-Step/Ace-Step1.5`, `acestep-v15-base`, `acestep-v15-sft`,
  `acestep-v15-xl-turbo`, `acestep-v15-turbo-continuous`,
  `acestep-5Hz-lm-0.6B`, `acestep-5Hz-lm-4B`,
  `ace-step-v1.5-1d-vae-stable-audio-format`,
  `ACE-Step-v1.5-chinese-new-year-LoRA`, `ACE-Step-v1-chinese-rap-LoRA`
- Community ACE LoRAs: `smoki9999/smoki-lofi-acestep1.5`,
  `DisturbingTheField/ACE-Step-v1.5-raspy-vocal-and-instrumental-5-LoRAs`,
  `DisturbingTheField/ACE-Step-v1.5-acoustic-guitar-and-a-merge-LoRA`,
  `Nekochu/ACE-Step-xl-base-pop-electro-lora`,
  `daydreamlive/synthpop`,
  `veeceey/RagaLoRA-indian-music-ace-step`,
  `scragnog/Ace-Step-1.5-ScragVAE`, `scragnog/HOT-Step-CPP-PP-VAE`
- SAO / Audio Lab: `stabilityai/stable-audio-open-1.0`,
  `stabilityai/stable-audio-open-small`,
  `santifiorino/SAO-Instrumental-Finetune`,
  `Nekochu/stable-audio-open-1.0-Music`,
  `tintwotin/Foundation-1-Diffusers`, `adlb/Audialab_EDM_Elements`,
  `RoyalCities/RC_Infinite_Pianos`, `RoyalCities/Vocal_Textures_Main`,
  `lyraaaa/sao_vae_tuned_100k`,
  `laion/larger_clap_music_and_speech`, `laion/larger_clap_general`
- Omni / chat: `Qwen/Qwen3-Omni-30B-A3B-Instruct`,
  `Qwen/Qwen2.5-Omni-7B`, `Qwen/Qwen2.5-Omni-7B-GPTQ-Int4`,
  `Qwen/Qwen2.5-Omni-3B`,
  `nvidia/Nemotron-3-Nano-Omni-30B-A3B-Reasoning-BF16`,
  `openbmb/MiniCPM-o-2_6`, `fnlp/AnyGPT-chat`,
  `kyutai/moshiko-pytorch-bf16`
- MOSS: `OpenMOSS-Team/MOSS-TTS-Local-Transformer-v1.5`,
  `OpenMOSS-Team/MOSS-SoundEffect-v2.0`,
  `OpenMOSS-Team/MOSS-Audio-Tokenizer-v2`
- MiniMax: `MiniMaxAI/MiniMax-Music3`
- Misc: `t5-base`

Shallow `find` also saw `/var/lib/omni_studio/comfyui/models` and
`models/comfyui/style_models`. Persist sizes are in the table above
(444G persist + 287G Comfy weights).

Custom nodes at `/opt/omni_studio/comfyui/custom_nodes` (confirmed `ls`):

- `ComfyUI-ClipProj`
- `ComfyUI-GGUF`
- `ComfyUI-LTXVideo`
- `ComfyUI-Manager`
- `ComfyUI-Spectrum-MiniMax-H3`
- `comfyui-kjnodes`
- `infinitetalk-native-sampler`
- `omni_bridge`
- plus stock `example_node.py.example`, `websocket_image_save.py`

MOSS-TTS / MOSS-SFX keep **separate venvs** (live pins from source
docs: MOSS-TTS torch 2.9.1+cu128 / transformers 5.0; MOSS-SFX torch
2.9.0 / numpy 1.26.4). Do not unify those with the Omni gateway venv.

---

## TTS — `linbox-TTS_Server`

Fail-closed at `E:\tts_server`. Live data root `/opt/tts_server/data`.

Live gateway torch (`/opt/tts_server/venv`): **2.6.0+cu124 True**.
Venv size **8.3G**. Data root **202G**. Per-engine venvs still diverge
(F5 / Coqui / Parler / Fish torch 2.8.0; Dia 2.6.0; Voxtral vLLM 0.21).

`/opt/tts_server/data` sizes (`du -sh`, 2026-08-13):

| Dir | Size | Kind |
| --- | ---: | --- |
| `orpheus-3b` | 53G | engine |
| `bark` | 21G | engine |
| `qwen-omni` | 21G | engine |
| `csm-1b` | 19G | engine |
| `dia` | 19G | engine |
| `coqui` | 15G | engine |
| `chatterbox` | 11G | engine |
| `higgs-audio` | 11G | engine |
| `voxtral-4b-tts` | 7.5G | engine |
| `f5-tts` | 6.3G | engine |
| `vibevoice` | 5.1G | engine |
| `voxcpm2` | 4.7G | engine |
| `parler-tts` | 3.6G | engine |
| `fish-speech` | 3.4G | engine |
| `xtts-v2` | 2.0G | engine |
| `higgs-audio-tokenizer` | 769M | sidecar |
| `speecht5` | 559M | engine |
| `hub` | 406M | HF cache |
| `hubert_base` | 361M | sidecar |
| `kokoro` | 347M | engine |
| `whisper` | 211M | engine |
| `snac-24khz` | 76M | sidecar |
| `speecht5-hifigan` | 49M | sidecar |
| `xet` | 88K | cache |
| `torch` | 4.0K | leftover |
| `modules` | 4.0K | leftover |
| `datasets` | 4.0K | leftover |

Largest shareable blobs: Orpheus 53G, Bark 21G, Qwen-Omni 21G,
CSM-1B 19G, Dia 19G. Cache leftovers (`torch`/`modules`/`datasets`)
are empty placeholders.

Share **weights** under a suite cache. Do not merge TTS venvs with
Omni or TQ.

---

## VME

No live GPU/model tree. Native Windows portable. Leftover
`wsl/ext4.vhdx` (~1.06 GiB) is unused by the launcher.

---

## Merge implication from the live trees

| Blob class | Where it lives today | Share? |
| --- | --- | --- |
| TQ GGUF / AWQ / NVFP4 / FP8 | TQ `/opt/models` 341G | Path-share or copy onto `E:\suite-cache`. Never import into Omni/TTS venvs. |
| Omni HF hub + local omni/audio_lab/ace/minimax | Omni persist `/var/lib/omni_studio/models` | Same HF cache can be bind-mounted; keep Omni venv isolated. |
| TTS engine weights | TTS `/opt/tts_server/data/*` | Same: share blobs, not venvs. |
| llama.cpp builds | `/opt/llama-{stock,buun,rotor,prism}` ~7.8G | TQ-only. |
| Comfy custom nodes | Omni `/opt/omni_studio/comfyui/custom_nodes` | Omni-only. |

Torch pins **cannot** unify: TQ 2.11.0+cu130 / Omni 2.7.1+cu128 /
TTS 2.6.0+cu124 (+ engine 2.8 / 2.9 islands).
