# Third-Party Notices

Agent Rocko's own source code is licensed under the [MIT License](LICENSE) (`Copyright (c) 2025-2026 aivrar`). This repository and its Windows release archives also include, link, or provide opt-in installers for the third-party and maintainer-owned components listed below. Each third-party component retains its own license; this file does not change any of them.

## Vendored & distributed third-party components

### ComfyUI
- **Path:** `engines/comfy/upstream/`
- **Upstream:** ComfyUI — https://github.com/comfyanonymous/ComfyUI
- **License:** GNU General Public License v3.0. Full text: [`engines/comfy/upstream/LICENSE`](engines/comfy/upstream/LICENSE).
- **Notes:** Kept as a separate process runtime with its own `README.md`, `CONTRIBUTING.md`, and `CODEOWNERS`. Any file modified under `engines/comfy/upstream/` carries a prominent modification notice (GPL-3.0 section 5).

### LM Studio JavaScript SDK bundle
- **Path:** `src/agent_rocko/vendor/lmstudio-sdk-2.1.0.cjs`
- **Packages:** `@lmstudio/sdk` 2.1.0 (Apache License 2.0) and `@lmstudio/lms-isomorphic` 0.5.0 (MIT License), plus bundled dependencies.
- **Full license texts:** [`src/agent_rocko/vendor/lmstudio-sdk-2.1.0.NOTICES.txt`](src/agent_rocko/vendor/lmstudio-sdk-2.1.0.NOTICES.txt).

### webview/webview (`webview.dll` in Windows releases)
- **Build / Release artifact:** `webview.dll` (built by `native/windows_host/` CMake from commit `3ab4b5d722438fc8a13e6ca830c5e2372d19a01d`, recorded in [`config/product/native-host-build-receipt.json`](config/product/native-host-build-receipt.json))
- **Upstream:** https://github.com/webview/webview
- **Copyright:** `Copyright (c) 2017 Serge Zaitsev and contributors`
- **License:** MIT License.
  > Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
  > The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
  > THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### Microsoft Edge WebView2 SDK / Loader
- **Component:** Microsoft Edge WebView2 Loader (`WebView2Loader` / `Microsoft.Web.WebView2` headers and loader interface used by `webview.dll` and `AgentRockoRuntime.exe` on Windows)
- **Upstream:** https://learn.microsoft.com/en-us/microsoft-edge/webview2/
- **Copyright:** `Copyright (c) Microsoft Corporation. All rights reserved.`
- **License:** Microsoft WebView2 SDK Redistribution License (BSD-style redistribution terms).
  > Redistribution and use in source and binary forms, with or without modification, are permitted provided that redistributions of source code retain the above copyright notice, this list of conditions, and the following disclaimer, and redistributions in binary form reproduce the above copyright notice, this list of conditions, and the following disclaimer in the documentation and/or other materials provided with the distribution. THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.

### Bundled Rocko App Manager
- **Path:** `src/agent_rocko/bundled_apps/rocko-app-manager/`
- **Upstream:** https://github.com/aivrar/rocko-app-manager
- **License:** MIT License (`Copyright (c) 2026 aivrar`). Full text: [`src/agent_rocko/bundled_apps/rocko-app-manager/LICENSE`](src/agent_rocko/bundled_apps/rocko-app-manager/LICENSE).

## Maintainer-owned adaptations & ComfyUI bridge modules

### Omni engine worker
- **Path:** `engines/omni/` (provenance metadata in [`engines/omni/ORIGIN.md`](engines/omni/ORIGIN.md) and `config/product/omni-source-transfer.json`)
- **Origin:** Maintainer-authored (`aivrar`) adaptation from the internal Omni Studio server snapshot (commit `0d03820f443e74b34fae5b604a1924157ba80505`).
- **License:** MIT License ([`LICENSE`](LICENSE), `Copyright (c) 2025-2026 aivrar`).
- **Notes:** Contains worker adapters/loaders for ACE-Step, MiniMax Music 3, MOSS-TTS, YuE 2, Qwen-Omni, and Audio Lab. External model weights and third-party engine packages are not bundled in this repository and remain subject to their respective upstream licenses when installed on demand.

### Comfy Omni bridge nodes
- **Path:** `engines/comfy/preserved/omni_bridge/`
- **Origin:** Maintainer-authored (`aivrar`) ComfyUI custom nodes connecting a local ComfyUI worker to the Omni HTTP service.
- **License:** GNU General Public License v3.0 when loaded into or distributed alongside ComfyUI (`engines/comfy/upstream/LICENSE`); maintainer-authored bridge source itself is dual-licensed under MIT and GPL-3.0-or-later (`Copyright (c) 2025-2026 aivrar`) for full GPL-3.0 compatibility with ComfyUI.

### TTS server
- **Path:** `engines/tts_server/` (provenance metadata in [`engines/tts_server/ORIGIN.md`](engines/tts_server/ORIGIN.md))
- **Origin:** Maintainer-authored (`aivrar`) adaptation from the internal TTS gateway snapshot.
- **License:** MIT License ([`LICENSE`](LICENSE), `Copyright (c) 2025-2026 aivrar`).
- **Notes:** Voice files, checkpoints, and optional speech engine packages are not bundled in this repository and follow their own upstream licenses when downloaded on demand.

### Tracked provenance & harness ledger archives
- **Paths:** `config/product/donor-source/` and `config/product/harness-library/`
- **Origin & License:** Maintainer-authored (`aivrar`) internal baseline snapshots and provenance manifests retained for deterministic self-build verification under the repository [MIT License](LICENSE) (except where individual ComfyUI-coupled reference files note GPL-3.0 compatibility).

## Opt-in 1-click Optional Ecosystem Packs (not bundled; downloaded only upon user approval)

Core's `optional_ecosystem_packs.py` (`Models → Install`) provides opt-in installers that require explicit user license acceptance before downloading into `<state_root>/optional_ecosystem_packs/<pack_id>/`:

| Pack ID | Name | Upstream Repository | License |
| --- | --- | --- | --- |
| `audio.overtone` | **Overtone** | https://github.com/fakerybakery/overtone | Apache License 2.0 |
| `research.agent_reach` | **Agent-Reach** | https://github.com/Panniantong/Agent-Reach | MIT License |
| `research.magic_scraper` | **Magic Scraper** | https://github.com/Abomination81/magic-scraper | MIT License |
| `browser.blood_browser` | **Blood Browser** | https://github.com/context-dot-dev/blood-browser | MIT License |
| `computer_use.noca` | **NVIDIA NOCA** | https://github.com/NVIDIA/NOCA | Apache License 2.0 |

## External dependencies not vendored in this repository

- Python packages installed from `pyproject.toml` and `packaging/linux/requirements/*` are distributed under their own upstream licenses.
- Model weights, voices, and optional Studio App runtimes downloaded on demand follow their respective upstream licenses and model cards.

— Agent Rocko
