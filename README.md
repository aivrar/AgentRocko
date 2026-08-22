# Creator-suite inventory (2026-08-13)

## Completeness contract

These reports plus the `appendices/` catalogs are the merge-phase source of
truth for **every public surface**: HTTP routes, CLI verbs, model/engine
IDs, pins, ports, skills, profiles, orchestrator tools, and test names.

A new agent should **not** invent endpoints or pins. If a field-level
schema is needed, open the machine file named in the appendix (typed
routers, `http_routes.v1.json`, `API_REFERENCE.md`, `env_vars.md`).
Function bodies of the 1358 TQ modules are not transcribed; every
module, profile, skill, and test **name** is.

| Appendix | Contents |
| --- | --- |
| [appendices/TTS-COMPLETE.md](appendices/TTS-COMPLETE.md) | Every TTS HTTP route + pipeline fields, 19 infer adapters, 72 CLI verbs, tests |
| [appendices/OMNI-COMPLETE.md](appendices/OMNI-COMPLETE.md) | All 208/211 Omni routes, Comfy proxy allowlist, **every typed request model**, tests |
| [appendices/VME-COMPLETE.md](appendices/VME-COMPLETE.md) | All 159 VME routes, 46 orchestrator tools, 51 recipes, **clip/track `$defs`** |
| [appendices/TQ-COMPLETE.md](appendices/TQ-COMPLETE.md) | 109 agent modules, 59 profiles, 50 skills, `tq_coding` map, test map |
| [appendices/TQ-HTTP-COMPLETE.md](appendices/TQ-HTTP-COMPLETE.md) | **Every** TQ `register(ctx)` HTTP path (agent/fleet/llama/vLLM/hub/remote/connectors/system) |
| [appendices/TQ-PROFILE-FLOORS.md](appendices/TQ-PROFILE-FLOORS.md) | All 59 profile `tool_filter_floor` + allow/deny lists |
| [appendices/TQ-TESTS.md](appendices/TQ-TESTS.md) | All 569 `tests/test_*.py` + 105 `tests/live_*.py` names |
| [appendices/LIVE-VHDX.md](appendices/LIVE-VHDX.md) | Live WSL interiors: TQ `/opt/models`, Omni persist, TTS data, torch/vLLM |

---

These reports index the four child apps that will be assembled into one
application. They are inventories, not a redesign. The next build phase
should treat them as the source of truth for files, ports, runtimes,
models, and shareable downloads.

| Report | App | Distro / runtime | Preferred ports |
| --- | --- | --- | --- |
| [01-TQ_Server.md](01-TQ_Server.md) | TQ Server | `linbox-TQ_Server` (WSL) | UI/API `10090`; llama/vLLM fleet `8080–8119`; remote-API virtual `9100–9199` |
| [02-tts_server.md](02-tts_server.md) | TTS Server | `linbox-TTS_Server` (WSL, hard-bound to `E:\tts_server`) | Gateway `8300`; WebView bridge `9300` |
| [03-video-maker-editor.md](03-video-maker-editor.md) | Video Maker Editor | Native Windows portable (legacy WSL leftover only) | Bridge `8764` (preferred, not guaranteed) |
| [04-Omni_Studio.md](04-Omni_Studio.md) | Omni Studio | `linbox-Omni_Studio` (WSL) | Bridge/UI `9200`; gateway `8200`; ComfyUI `8188–8199`; workers `8201–8250` |
| [05-SHARED-DEPENDENCIES-AND-MERGE.md](05-SHARED-DEPENDENCIES-AND-MERGE.md) | Cross-app | — | Port map, torch/HF/model sharing, merge constraints |

Parent template at `E:\linux\template` was ignored, as requested.

## Source file counts (approx., excluding node_modules / isolated labs / VME audit dumps / vendored music-py)

| App | `.py` | `.md` |
| --- | ---: | ---: |
| TQ Server | 1358 | 383 |
| Video Maker Editor | 366 | 90 |
| Omni Studio | 126 | 38 |
| TTS Server | 20 | 8 |

TTS is small on purpose: almost all product logic is `server/*.py` plus a
large `install_model.sh`. TQ is the giant (agent + coding + eval + tests).

## One-screen truth

The four apps already know they are a suite. TQ is the coordinator. Omni
owns image/video/music GPU generation. TTS owns speech engines. Video
Maker owns timeline, FFmpeg render, and native Windows UI. They already
call each other over loopback HTTP plus an AppHub discovery registry.

They do **not** share Python environments, Hugging Face caches, or model
directories today. Each GPU app has its own WSL VHDX and its own `/opt`
tree. That is the largest waste, and the only safe share is **weights and
pip wheels**, not a single venv.

## Apparent on-disk runtime blobs (Windows file size)

These are the packaged Linux disks / fallbacks. WSL `ext4.vhdx` files are
often sparse; the numbers below are the Windows `Length` field, not
proved allocated bytes.

| App | `wsl\ext4.vhdx` | Fallback / base |
| --- | ---: | --- |
| TQ Server | 576,819,560,448 (~537 GiB) | `linux\ubuntu-base.tar.gz` 28.6 MiB |
| TTS Server | 441,657,065,472 (~411 GiB) | `linux\rootfs.tar.gz` ~10.1 GiB + ubuntu-base 28.6 MiB |
| Video Maker | 1,134,559,232 (~1.06 GiB, leftover) | `linux\rootfs.tar.gz` ~931 MiB; not used by native launcher |
| Omni Studio | 942,468,497,408 (~878 GiB) | `linux\ubuntu-base.tar.gz` 28.6 MiB |

## Do not do in the merge

- Do not install one global `torch` / `transformers` and hope every engine
  imports it. Pins conflict (TQ `torch==2.11.0`, Omni `torch>=2.6,<2.8`,
  several TTS engines `torch==2.8.0`, Voxtral pulls its own vLLM/torch).
- Do not point TQ, Omni, and TTS at the same venv.
- Do not delete any `wsl\ext4.vhdx`. Those disks are live model/runtime
  state, not caches.
- Do not move TTS off `E:\tts_server` / `linbox-TTS_Server` without
  rewriting its fail-closed path contract.
- Do not treat Video Maker's leftover `linux/` + `wsl/` as a second
  product runtime. The supported product is native Windows.

## Foundation validation bootstrap

Install the package in an environment, then validate the foundation service
registry with either entry point:

```text
python -m agent_rocko foundation validate
agent-rocko foundation validate
```

Both commands validate `config/foundation/service-registry.json` and return a
nonzero exit code with a concise diagnostic when it is missing or invalid.
