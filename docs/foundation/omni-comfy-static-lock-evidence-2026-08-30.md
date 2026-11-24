# Omni and Comfy static dependency-lock evidence

Date: 2026-08-30

## Outcome

Agent Rocko now has one exact, bounded source-of-truth inventory for the local
Omni and Comfy evidence that can feed future component locks:
`config/product/omni-comfy-lock-inventory.json`. Its strict schema is
`contracts/product/omni-comfy-lock-inventory.schema.json`.

The inventory intentionally creates **zero installable component-pack locks**.
A source URL or Git commit is not a pack. An installable lock also needs every
payload file and byte digest, accepted license evidence, an SBOM, resolved
direct-CPython dependencies, qualification evidence, and the existing reviewed
pack driver. Those facts are not all present for any current Omni or Comfy
candidate.

## Exact local evidence

The inventory binds each retained evidence file by repository-relative path,
byte count, and SHA-256. It covers:

- ComfyUI core at donor pin
  `1ac60da2c9c8f83654204b2a1db13908cf7614f7`;
- ComfyUI-Manager at donor pin
  `7955e638db7d4a4b8bf7a614e724a2013b83dfd7`;
- the exact 13-file Omni bridge custom-node payload from Omni donor commit
  `0d03820f443e74b34fae5b604a1924157ba80505`;
- the exact seven-file AR Omni source-transfer record at that donor commit;
- ACE-Step source at
  `6d467e4b5081ccb0abf1ec1bf4fdf9051a2d34b0` and its transferred loader;
- the Audio Lab integration revision
  `20260711_audio_lab_native_runtime_v2` and its transferred loader. That label
  is correctly classified as an integration revision, not immutable upstream
  source identity;
- all twelve live Omni engine families and their exact live-catalog variant
  identifiers;
- the full retained ACE-Step model, language-model, VAE, and LoRA registry IDs;
- the full retained Audio Lab Stable Audio, VAE, and CLAP registry IDs; and
- MiniMax Music 3's immutable model snapshot revision
  `bd348f9c49ea3c1b39f33ace3436f8fad435f24e`.

MiniMax having a pinned snapshot and previously verified weighted execution is
still not a downloadable pack lock: its selected repository files, byte sizes,
digests, license acceptance, and SBOM are not locally bound by the component
pack schema.

## Dependency truth

The product policy remains one direct product CPython 3.14.7. Qualified Python
graphs are assembled only in an immutable candidate rootfs and activated by
whole-product replacement. No donor venv or alternate `site-packages` tree is
approved.

The retained donor `python_constraints.txt` says itself that it is a broad
compatibility constraint file, not a lock. Comparing those ranges with the
qualified current foundation proves seven declaration mismatches:

| Package | Donor declaration | Qualified foundation pin |
|---|---|---|
| `torch` | `>=2.6,<2.8` | `2.13.0` |
| `torchvision` | `>=0.21,<0.23` | `0.28.0` |
| `torchaudio` | `>=2.6,<2.8` | `2.11.0` |
| `transformers` | `>=4.45,<5.0` | `5.15.1` |
| `librosa` | `>=0.10,<1.0` | `1.0.0` |
| `huggingface-hub` | `>=0.23,<1.0` | `1.29.0` |
| `diffusers` | `>=0.27,<0.40` | `0.40.0` |

These are exact solver inputs, not proof that a second Python is needed. The
next clean-image solve must test the current upstream sources against the
current shared foundation. A separate compatibility environment may exist only
after a reproducible runtime conflict is named and independently qualified.
There are currently zero approved compatibility environments.

The AR-owned generic Omni worker directly imports FastAPI, Pydantic, and
Uvicorn. Its exact optional-component consumer is `omni.core`; ACE-Step and
Audio Lab depend on that component and therefore must share the same service
roots rather than duplicate them. The AR-owned Comfy control plane uses the
standard library. Comfy core and Manager requirements are not present locally,
so their direct service-root needs are not guessed.

## Fail-closed candidates

Seven candidate units are explicitly `pending_non_installable`:

1. the unresolved `python.comfy-stack` graph;
2. ComfyUI core source;
3. ComfyUI-Manager source;
4. the exact but unbound Omni bridge payload;
5. the partial exact Omni core source transfer;
6. ACE-Step runtime/source/dependency/weight composition; and
7. Audio Lab runtime/dependency/weight composition.

Every engine family separately records whether it lacks an immutable weight
revision, an exact file manifest, or both. MOSS TTS and MOSS SFX retain their
catalog's compatibility-review warning, but the inventory also states that no
runtime conflict has been reproduced and no isolated environment is approved.

The existing optional-component planner continues to block `omni.core`,
`omni.comfyui`, `omni.audio-lab`, and `omni.ace-step`. The shared graph continues
to block `python.comfy-stack`. No acquisition, installation, import, model load,
worker launch, network request, GPU operation, WSL action, venv, daemon, port,
or UI work is performed by this inventory.

## Qualification needed next

For one candidate at a time:

1. obtain or produce the exact source/content file manifest without activating
   it;
2. bind license files and acceptance requirements;
3. resolve the full CPython 3.14.7 dependency graph against the current
   foundation in a clean candidate rootfs;
4. generate and hash its SBOM and qualification evidence;
5. write a component-pack lock only after all required facts exist; and
6. use the existing review/acquisition/install/verify/release transaction rather
   than any retained donor installer.

## Static verification

`tests/foundation/test_omni_comfy_lock_inventory.py` checks the JSON schema,
every evidence-file byte count and digest, exact coverage of the twelve live
engine families and variants, ACE-Step/Audio Lab/MiniMax registry parity, donor
source pins, the seven dependency-range mismatches, planner fail-closed truth,
and the exact retained bridge payload. It starts no process and imports no
optional model library.
