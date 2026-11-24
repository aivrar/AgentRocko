# Agent Rocko GPU and browser qualification readiness

Date: 2026-08-29

Status: hardware and tool paths inventoried; model execution and browser UI
qualification not started

## User authorization

The user has released the system GPUs for Agent Rocko work and authorizes
purpose-bound library installation and model acquisition, including GGUF and
safetensors, when a corresponding qualification gate is reached. The user also
identified Playwright as the later CLI-side path for launching the application,
operating real UI elements, and capturing screenshots.

This authorization supersedes the earlier GPU-busy deferral. It does not
supersede the one-direct-Python, no-default-venv, shared-dependency,
optional-component, managed-cache, provenance, license, H2 admission, cleanup,
single-port, or tell-before-UI requirements.

## Live hardware inventory

Read-only NVIDIA inventory found driver 596.36 with CUDA driver capability
13.2:

| CUDA index | Stable UUID | Device | VRAM | Initial use |
|---|---|---|---:|---:|
| `cuda:0` | `GPU-80c24f57-c604-b55c-5433-5d248304eec9` | RTX 3060 | 12,288 MiB | about 2.1 GiB; desktop attached |
| `cuda:1` | `GPU-36feccef-50ef-2eaf-5c0c-5448e28a4d8a` | RTX 3090 | 24,576 MiB | effectively idle |

AR's no-CUDA-context `observe_nvidia_devices()` path resolved both stable UUIDs
and reported roughly 10,001 MiB free on the 3060 and 24,321 MiB free on the
3090 at the later probe. The 3090 is therefore the primary qualification
device; the display-attached 3060 remains secondary capacity.

C: is space constrained at about 15.6 GB free. Large models, build caches, and
evidence must remain in managed AR/shared-CAS storage or an explicit D:/E:
path, where more than 500 GB was free on each volume at inventory time.

## Runtime truth

- The product target remains one direct Linux CPython 3.14.7.
- The current Windows development `python` is CPython 3.13.11 with CPU-only
  Torch 2.11.0. It is not a valid substitute for Linux GPU qualification.
- Windows CPython 3.14.2 is present but currently has no Torch, Transformers,
  safetensors, vLLM, or llama-cpp package. Installing a parallel Windows ML
  stack would not qualify the Linux distro and was deliberately avoided.
- The latest promoted portable rootfs is about 1.25 GB and contains the direct
  Linux CPython 3.14 runtime plus Agent Rocko, but not the optional Torch/vLLM
  graph or model weights. This matches the lean opt-in product boundary.
- `python.accelerated-inference` already has a qualified shared CPython 3.14.7
  roots lock. `python.comfy-stack` remains explicitly pending AR
  qualification. Model and engine execution remain separately qualified facts.

No library or model download was performed during the Settings/Canvas storage
foundation because it would add cost and state without exercising those
authorities.

## Staged GPU qualification path

1. Rebuild or stage the current AR source into a disposable candidate portable
   before changing the promoted visible generation.
2. Install the existing qualified shared accelerated-inference graph once in
   that candidate, never in a venv, and verify its lock/hash/provenance.
3. Run live CUDA identity and small matrix tests on the 3090 and 3060; prove
   stable UUID mapping, H2 admission, fencing, release, and zero surviving AR
   processes/leases/allocations.
4. Use one managed small safetensors model for a vLLM/harness end-to-end test on
   the 3090, then unload and verify cleanup. Do not infer correctness from an
   import-only check.
5. Qualify each optional llama.cpp engine independently with one managed small
   GGUF only when that engine's build gate is reached. Do not install all forks
   merely because GPU access is available.
6. Qualify TTS, Omni, and Comfy adapters through their AR-owned lifecycle and
   the unified application-service/API boundary. Reuse their trusted donor
   behavior but prove AR adaptation, resource ownership, cancellation,
   artifacts, unload, and cleanup.

Exact models and downloads must be selected at the corresponding gate so their
current license, hash, size, engine compatibility, and source can be recorded.

## Browser path

Read-only discovery found Node.js 24.11.1 and callable Playwright 1.58.2 through
`npx`. TQ also retains prior Python Playwright 1.60.0 evidence. AR has not yet
created its own browser test harness, launched browser automation, taken UI
screenshots, or mounted donor controls. When that separately announced UI gate
begins, prefer a small AR-owned Playwright harness against the existing port
10190 and the real first-party session boundary; do not copy TQ browser state
or create another public listener.
