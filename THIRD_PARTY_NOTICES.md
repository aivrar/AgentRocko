# Third-Party Notices

Agent Rocko's own source code is licensed under the [MIT License](LICENSE). This repository also includes or adapts the third-party and donor source listed below. Each third-party component keeps its own license; this file does not change any of them.

> Draft authored by Agent Rocko (2026-12-11). Entries marked *to confirm* need maintainer confirmation before a public release.

## Vendored third-party components

### ComfyUI
- **Path:** `engines/comfy/upstream/`
- **Upstream:** ComfyUI — https://github.com/comfyanonymous/ComfyUI
- **License:** GNU General Public License v3.0. Full text: [`engines/comfy/upstream/LICENSE`](engines/comfy/upstream/LICENSE).
- **Notes:** Kept with its own `README.md`, `CONTRIBUTING.md`, and `CODEOWNERS`. Any file Agent Rocko modifies here must carry a prominent modification notice (GPL-3.0 section 5).

### LM Studio JavaScript SDK bundle
- **Path:** `src/agent_rocko/vendor/lmstudio-sdk-2.1.0.cjs`
- **Packages:** `@lmstudio/sdk` 2.1.0 (Apache License 2.0) and `@lmstudio/lms-isomorphic` 0.5.0 (MIT License), plus bundled dependencies.
- **Full license texts:** [`src/agent_rocko/vendor/lmstudio-sdk-2.1.0.NOTICES.txt`](src/agent_rocko/vendor/lmstudio-sdk-2.1.0.NOTICES.txt).

## Agent Rocko adaptations of donor projects

### Omni engine worker
- **Path:** `engines/omni/`
- **Origin:** Agent Rocko-owned adaptation of the Omni Studio donor server (donor commit `0d03820f443e74b34fae5b604a1924157ba80505`). See [`engines/omni/ORIGIN.md`](engines/omni/ORIGIN.md).
- **License:** *to confirm by maintainer before public release.*
- **Notes:** Contains loaders for ACE-Step, MiniMax Music 3, MOSS-TTS, and Audio Lab. Model weights and engine libraries are not included; each is obtained separately under its own license.

### Comfy Omni bridge nodes
- **Path:** `engines/comfy/preserved/omni_bridge/`
- **Origin:** ComfyUI custom nodes connecting ComfyUI to the Omni worker.
- **License:** *to confirm by maintainer (distribute under GPL-3.0 where coupled to ComfyUI modules).*

### TTS server
- **Path:** `engines/tts_server/`
- **Origin:** Agent Rocko-owned snapshot of the donor TTS server. See [`engines/tts_server/ORIGIN.md`](engines/tts_server/ORIGIN.md).
- **License:** *to confirm by maintainer before public release.*

## Not covered here

- Python packages installed from `pyproject.toml` and `packaging/linux/requirements/*`. Each is distributed under its own license.
- Model weights, voices, and optional engine packs downloaded on demand. Each follows its own license and model card.

— Agent Rocko
