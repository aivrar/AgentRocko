# Agent Rocko donor distro and dependency audit

Audit date: 2026-08-27

## Purpose and authority

This file records read-only evidence from the four Linux donor distros while
Agent Rocko is rebuilt as one fresh distro. The donors define capabilities and
provide source/compatibility evidence. Their base images, Python installations,
virtual environments, dependency pins, ports, process layouts, and accumulated
disk contents are not release authority for Agent Rocko.

Agent Rocko will own one Linux rootfs, one directly installed Python, one
shared dependency baseline wherever compatibility permits, one lifecycle, and
one public ingress at `127.0.0.1:10190`. Isolation is an evidence-backed
exception, not the default architecture.

## Donor identity

The registered Linux donors inspected read-only are:

- `linbox-TQ_Server`
- `linbox-Omni_Studio`
- `linbox-TTS_Server`
- `linbox-video-maker-editor`

The separate VME Windows build is excluded from this audit and must not be
used as a silent substitute for missing Linux-source evidence.

## Base-runtime finding

All four inspected donor disks report Ubuntu 24.04.4 and the inherited Ubuntu
`/usr/bin/python3` version 3.12.3. That common version is child-template history,
not evidence that Agent Rocko should use Python 3.12.

The current AR candidate is checksum-locked CPython 3.14.7 compiled and
installed directly under `/usr/local`. Python 3.13.15 remains only a fallback
if required functionality proves incompatible with 3.14 through real
installation/import/execution testing.

## Disk-contamination and layout findings

The TQ distro is not a clean distributable source root. In addition to its
`/opt/app` link, its disk contains `/opt/omni_studio`, `/opt/tts_server`, four
or more llama build/source trees, research trees, caches, and model data.
Copying that disk would import unrelated history and duplicate runtimes.

The Omni and TTS registered distros both have `/opt/app` linked to the TQ host
source path rather than to a self-contained Omni or TTS application root. The
TQ disk also contains an older dedicated `/opt/tq-python` and Node toolchain.
These findings rule out stacking/exporting donor VHDX files as the AR build
method.

## TQ evidence

TQ's current project declaration says Python `==3.13.*`, and its newer runtime
script owns Python 3.13.14 and Node 22.23.1. Those constraints are donor
implementation history and must be re-qualified against AR's newer baseline.

The current TQ declaration/lock provides newest-first candidates including:

- Torch 2.11.0 and its matching CUDA dependency family
- `openai-codex==0.144.4`
- `lmstudio==1.5.0`
- Pydantic 2, cryptography, Hugging Face Hub, and keyring
- Browserforge, Camoufox, and Playwright in the 1.55-1.60 range
- gRPC and Protobuf
- NumPy 2, ONNX Runtime, and Tokenizers
- MCP, pypdf, and DuckDB

TQ's vLLM setup currently proposes vLLM 0.24.0, Transformers
`>=5.5.1,<6`, Tokenizers `<0.23`, and Hugging Face Hub `>=1.5`. These are useful
modern candidates, not yet an AR lock.

Current-index qualification later found vLLM 0.28.0 available. The old 0.24.0
candidate cannot resolve with Torch 2.11.0: its FlashInfer/cuda-tile chain
requires CUDA toolkit `>=13.2`, while Torch 2.11.0 declares toolkit 13.0.2.
This is donor-version drift and a CUDA package conflict, not evidence against
Python 3.14 or in favor of a second environment. AR therefore advanced the
candidate to current vLLM 0.28.0 for newest-first testing.

## Omni evidence

Omni carries a substantial ComfyUI, Stable Audio, ACE-Step, and related
creator dependency surface. Its older setup constrains Torch roughly to
`>=2.6,<2.8`, Transformers to `>=4.45,<5`, NumPy 2, and Hugging Face Hub below
1. It also contains targeted workarounds and separate MOSS-related overrides.

Those constraints conflict with the newer TQ/vLLM candidates and therefore
must not be copied as a second environment by default. AR must first adapt and
test the Omni source against the selected current shared Torch/Transformers
line. Only a reproduced, required incompatibility can justify a narrow
isolated runtime.

## TTS evidence

The TTS donor has a shared/base setup around Torch `>=2.2,<2.8`,
Transformers `>=4.40`, and common audio packages, followed by many model-family
install overrides. Its server source exposes install behavior mainly through
`setup.sh` and `install_model.sh`; its disk also contains an old `venv` and
large per-model override trees (including Dia, Fish, Higgs, Orpheus, OuteTTS,
Parler, Qwen, VibeVoice, VoxCPM2, and Voxtral).

AR must separate the common TTS runtime from optional model engines and
qualify engines deliberately. Copying every old override environment would
defeat the one-Python/shared-dependency product requirement.

## VME Linux evidence and verified source provenance

The VME Linux distro contains no embedded application source or Python
dependency manifest. Its `/opt/app` is a link to `/mnt/e/video-maker-editor`,
which resolves to the authoritative donor source tree at
`E:\video-maker-editor`. The maintained creator-suite integration reference
independently identifies that same tree as the only authoritative VME source.
The installed Python package list is only PyGObject, dbus-python, pip,
setuptools, and wheel; its manually installed apt surface is essentially the
base plus FFmpeg, FluidSynth, curl, wget, and Ubuntu Python.

AR will migrate reviewed Linux-capable behavior from
`E:\video-maker-editor`. The separate `E:\video-maker-editor-windows` tree is
packaging/staging for the Windows product, is explicitly excluded by the user,
and is not a second source checkout. Windows packaging artifacts that may be
present in the authoritative source history are not migration payloads. VME
capability still requires an explicit AR transfer record and qualification,
but its source provenance is no longer an evidence gap.

## Initial unified candidate, not a lock

The first shared qualification line began from donor evidence, but current
package resolution advanced it during the audit:

- CPython 3.14.7
- Torch 2.13.0 for current vLLM 0.28.0 (replacing TQ's stale 2.11.0 candidate)
- current vLLM (0.28.0 at this audit checkpoint) where its Linux/CUDA
  distribution supports the selected Python and Torch line
- Transformers `>=5.5.1,<6`
- Tokenizers `>=0.22,<0.23`
- current Hugging Face Hub compatible with the selected Transformers/vLLM line
- current NumPy 2, FastAPI/Pydantic, gRPC/Protobuf, ONNX Runtime, media, and
  agent-harness packages

This line must pass real wheel/source availability, installation, imports,
representative CPU behavior, applicable GPU/CUDA probes, and donor-source
execution. Package metadata resolution alone is not sufficient.

TorchAudio currently exposes stable 2.11.0 on the tested package index while
current Torch is 2.13.0. Contrary to the initial version-number concern, the
full current resolver union succeeds with TorchAudio 2.11.0, TorchVision
0.28.0, TorchCodec 0.16.0, Torch 2.13.0, and vLLM 0.28.0 on cp314. Real
installation/import/device execution is still required, but this result removes
the metadata-only basis for a separate audio environment.

## Decisions that remain open

- Exact current versions must be resolved from primary project/package sources
  and then proven inside AR's Linux CPython 3.14 environment.
- Omni/TTS source adaptations must be designed after failures are reproduced,
  not by preserving their old pins preemptively.
- Optional models and user data need a managed storage/download policy; they
  are not grounds for bundling old donor caches into the rootfs.
- Build-only compiler/header packages must be removed from the release rootfs
  after the dependency set is built, while required runtime libraries remain.
- VME source must be transferred capability by capability from the verified
  `E:\video-maker-editor` tree; source provenance alone does not qualify it.

## Unified runtime qualification result

The clean AR CPython 3.14.7 qualifier successfully installed the TQ-derived
core/capability candidates, the common audio substrate, and the current
Torch/vLLM stack into one direct interpreter. No venv or secondary Python was
created. `pip check` passes after the entire union is present.

The exact qualified foundation versions are constrained in
`packaging/linux/requirements/qualified-foundation-cp314.lock`. Important
resolved versions include Torch 2.13.0, TorchAudio 2.11.0, TorchVision 0.28.0,
TorchCodec 0.16.0, vLLM 0.28.0, Transformers 5.15.1, Tokenizers 0.22.2,
Hugging Face Hub 1.29.0, NumPy 2.4.6, and Protobuf 6.33.6. These are current AR
qualification results, not donor constraints.

Representative execution passed across the union: TQ cryptography/Codex/data
probes, ONNX Runtime and native tokenizer probes, Torch CPU and CUDA work,
offline Transformers execution, vLLM platform detection, and common audio
decode/transform/analysis work. Installing the ML stack changed NumPy from
2.5.2 to 2.4.6 and Protobuf from 7.36.0 to 6.33.6 as required by the resolved
union; every earlier TQ probe was rerun successfully afterward.

Python 3.14 exposed Pydub's reliance on the removed `audioop` stdlib module.
The maintained `audioop-lts` ABI3 wheel resolves that incompatibility. The
`pyrubberband` package also requires the distro-native `rubberband` executable,
so AR now embeds Ubuntu's `rubberband-cli` rather than relying on host state.
Neither issue requires a separate environment.

This qualifies the shared foundation, not all donor products. Browser engine
launch, controlled TorchCodec media decode, a managed small-model vLLM engine
run, Omni migration, remaining TTS models, and VME capability transfers remain
required. The evidence for those open gates must determine whether any narrow
isolation exception is ever needed.

## First concrete donor-engine result

The allowlisted TTS gateway source now runs as an AR-owned private engine on
the same direct Python. Its old `/opt/tts_server`, dedicated distro, venv,
override environment, public port, donor installer, and Windows launcher
assumptions were removed. AR supervises the engine, injects its private token,
and proxies selected capability routes through the single public ingress at
`127.0.0.1:10190`.

Current PyArrow 25.0.1 was the only additional Python dependency required for
the first local SpeechT5 worker. `pip check` still passes. Managed content is
pinned outside the base image to the current SpeechT5 model and HiFi-GAN
vocoder revisions plus the immutable commit behind the xvector dataset's
official `refs/convert/parquet` branch.

Real CPU execution loaded SpeechT5, synthesized a valid mono 16 kHz WAV (4.744
seconds in the latest cold-worker run),
served its metadata and bytes through port 10190, unloaded to an empty worker
registry, and completed full AR shutdown with both public/private listeners
closed and no surviving owned process. No venv or second Python was introduced.

The official `kokoro` 0.9.4 package currently declares Python `<3.13` even
though older compatible releases remain visible to pip on 3.14. AR therefore
did not silently downgrade it and did not create an isolation environment;
Kokoro requires a separate source-forward-port review if it remains a required
model.

## First concrete Omni engine result

MiniMax Music 3 is now the first real Omni engine qualified on the shared AR
runtime. The donor used a 0.40.0 development snapshot as a source override;
the package index now provides stable Diffusers 0.40.0, which supports the
required MiniMax modular types under CPython 3.14.7 alongside Transformers
5.15.1, Accelerate 1.14.0, and Torch 2.13/CUDA 13. `pip check` remains clean.
The stable package therefore replaces the donor override without a venv.

AR downloaded only the pinned official Diffusers subset at
`bd348f9c49ea3c1b39f33ace3436f8fad435f24e`: 78 files totaling
28,517,647,673 bytes. The duplicate SGLang checkpoint tree is excluded, and
the MiniMax community license is retained for presentation before use.

Qualification found that stable Diffusers retained upstream repository IDs in
the modular component specs even when the outer pipeline was opened from a
local directory. In offline mode, `load_components()` logged failures but did
not raise, leaving required components as `None`. AR now overrides every
component's `pretrained_model_name_or_path` with its pinned local snapshot and
fails closed unless all seven required components are present.

The corrected direct worker produced a 0.998-second stereo 44.1 kHz PCM-24 WAV
on the RTX 3090, unloaded, closed its private listener, and left no survivor.
A second real run exercised load, generation, artifact retrieval, and unload
through public port 10190, followed by the visible UI shutdown route. The
public ingress, private TTS listener, and private MiniMax listener all closed
with no owned survivor. This verifies the dedicated single-device Omni family;
Comfy component placement and standalone multi-GPU model sharding remain
separate gates.
