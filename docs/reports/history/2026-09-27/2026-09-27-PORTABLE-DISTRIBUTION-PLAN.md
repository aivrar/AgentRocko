# Agent Rocko portable distribution - plan, findings and foundations

Written by Claude on 2026-09-27, at the user's request, while Codex continues the four-donor port. It records the goal, what was measured, the decisions, the foundations built so far, and everything still to build and test.

**Status:** foundations only. Nothing here is built into or installed with Rocko. `build-portable.ps1` does not copy `packaging/distribution/` or `native/bootstrap/`. No existing product file was modified. The native fixes exist as ready diffs, proven in scratch builds.

## 1. Goal (user's words, condensed)

- **One file to share:** `AgentRockoSetup.exe`. Put it in its own folder and run it. It deploys every file and subfolder there.
- **Everything lives in the AR folder:** runtime, Linux system, libraries, models, caches and state. Moving or copying the folder moves the app.
- **Download only what's immediately needed for a good start.** Downloads are resumable and verified.
- **Everything else on demand.** ffmpeg-type tools, engines and libraries download automatically when first needed, or are installed manually by the user or through the assistant.
- **System changes only with consent.** WSL is offered for installation if missing.
- **Windows first. Linux as well** ("it is Linux after all").

## 2. What was measured (frozen candidate `AgentRocko-0.1.0-20260926-082339`)

Evidence is in `artifacts/maintenance/portable-distribution-20260927/`: `rootfs-inventory.json`, `layer-sizes.json`, `slim-dry-run.json`, `licence-inventory.json` and `setup-e2e.txt`.

**Size**
- The folder is **15 GB**. `linux/rootfs.tar.gz` is 14.3 GB of that: a **plain, uncompressed tar** despite its name, with 173,940 files and 13.85 GiB of content. The rest is config at 569 MB (418 MB of it wheels, 103 MB a browser archive) and the app itself at about 70 MB.
- **Why it is big:** every engine's dependencies are preinstalled. 11.06 GiB is Python packages (476 distributions). Roughly 7 GiB of that is the GPU stack: CUDA libraries 2.96 GiB, PyTorch 1.08, vLLM 0.77, Triton 0.69, plus tokenspeed-triton, TileLang, CUTLASS DSL and FlashInfer. The Ubuntu base is already lean.
- **Compression** (sampled): gzip about 38%, xz about 35%. The full image would be **about 4.8 GiB** as `.tar.xz`.
- **Double storage after install:** users keep the 14 GB tar next to the imported distro disk, so 28 GB or more.

**Bloat, measured exactly by `rootfs_slim.py` in dry-run: about 1.30 GiB**
- 264 MiB of byte-identical files, hard-linked with no behaviour change.
- 519 MiB of wheels and browser archive duplicated inside the bundled source tree.
- 264 MiB for two copies of static `libpython3.14.a`.
- 162 MiB of package test suites.
- 91 MiB for the Weights & Biases client.

**Draft layers** (`layer-plan.json`; sizes before slimming, downloads estimated at the xz ratio)

| Layer | When | Size | Download |
|---|---|---|---|
| base (Ubuntu, Python, AR backend/UI, infrastructure) | startup | 4.57 GiB (about 3.3 after slimming) | ~1.6 GiB (about 1.1) |
| gpu-core (PyTorch plus CUDA runtime) | background | 4.76 GiB | ~1.65 GiB |
| vllm (vLLM, kernels, CUDA JIT toolchain) | on demand | 2.40 GiB | ~0.83 GiB |
| speech-languages (JA/ZH/ES/DE dictionaries, spaCy) | on demand | 0.85 GiB | ~0.29 GiB |
| comfy (Comfy libraries and template packs) | on demand | 0.64 GiB | ~0.22 GiB |
| browser (Playwright plus headless Chromium) | on demand | 0.39 GiB | ~0.13 GiB |
| speech-engines, music-engines | on demand | 0.16 GiB | ~0.06 GiB |

The base still includes packages that probably belong elsewhere (pyarrow, opencv, scipy, llvmlite, transformers, pandas); see section 7.

**Portability defects found**

| # | Defect | Effect | Fix status |
|---|---|---|---|
| P1 | `AgentRocko.exe` (Rust guardian), `AgentRockoRuntime.exe` and `webview.dll` import `VCRUNTIME140.dll`, `VCRUNTIME140_1.dll`, `MSVCP140.dll` and the api-ms-win-crt DLLs. None are shipped. | Will not start on a clean Windows install without the Visual C++ Redistributable. | Diffs ready and proven (section 4). |
| P2 | The C host uses ANSI Win32/CRT calls (`GetModuleFileNameA`, `CreateProcessA`, `fopen` and others) and has no UTF-8 manifest. | Breaks when installed under a folder name outside the system code page, such as Cyrillic or CJK user names. | Manifest diff ready and proven. The Rust guardian uses wide APIs and is unaffected. |
| P3 | `build-portable.ps1` hard-codes `E:\linux\template\app` (Ubuntu base tarball). The host build reads the webview source and the WebView2 SDK from `E:\linux\template\build\_deps`. | The build only works on this machine. | Open (section 7). |
| P4 | `setup.sh` runs unpinned `apt-get install`, downloads Python from python.org and `pip install`s from the locks. The 708 lock pins carry **no hashes**. | Builds drift over time, and installs cannot be verified byte-for-byte. | Open. |
| P5 | The rootfs payload is uncompressed, and the tar is kept after import. | 2x download and 2x disk. | Tools ready (section 4); integration open. |

## 3. Decisions and recommendations agreed

1. **Tiny exe, then base, then background, then on demand.**
   - The exe (about 200 KB plus an optionally embedded app layer) downloads a small base and opens the app.
   - GPU basics install in the background.
   - Everything else installs on first use, with an "Install everything now" button and an optional full offline bundle.
   - Auto-installing moves downloads; it does not shrink the total for someone who wants everything.
2. **Install prebuilt, tested layers** from our own hosting, not live from PyPI. PyPI stays a possible fallback, but only once the locks carry hashes. Models keep coming from Hugging Face through the existing Model Hub and component packs.
3. **Our own verified download mechanism.** Per-part SHA-256, resume, and a release index pinned by hash. This extends what AR already does for models.
4. **Clean up and compress first.** It's quick, low risk, and removes about 1.3 GiB, then roughly halves the download.
5. **Fix the two "won't start" defects** (P1, P2) in the next combined native build (B10).
6. **Linux is phase 2.** It reuses the same base and layers, skips WSL, and needs a Linux launcher.

**Still needs the user's decision**
- **Hosting.** GitHub Releases (public; 2 GiB per file, handled by parts; a separate public releases repo if the code stays private) or Hugging Face (larger files, already where the models live).
- **A code-signing certificate.** Without one, SmartScreen and antivirus will warn on a downloading exe. Sign after embedding.
- **What "good start" means.** Chat and UI only, or Speech ready out of the box too.
- **Licences before any public release** (`licence-inventory.json`, declared metadata only, not legal advice):
  - 27 NVIDIA proprietary packages (3.43 GiB). Redistributing CUDA runtime libraries is allowed under NVIDIA's terms for the listed redistributables, but compiler/JIT pieces (nvcc, nvvm, CUTLASS DSL) need checking.
  - 20 packages with no declared licence (0.26 GiB, for example sphn, torchao, torchcodec, espeakng-loader).
  - 13 copyleft packages to review: pykakasi (GPL-3), Unidecode (GPL-2+), coqui-tts (MPL-2.0), pycountry and pygithub (LGPL), and others.
  - The 21 custom `+agentrocko` patched packages: each upstream licence must allow redistributing a modified version.

**Must be hosted by us (no public source)**
- 21 custom `+agentrocko` wheels (about 420 MB; the vLLM wheel alone is 300 MB).
- The FluidSynth offline build (6 MB).
- Bundled pack assets (32 MB).
- Everything else is public: PyPI (including PyTorch and the NVIDIA wheels), Hugging Face (906 model files, about 382 GiB across all packs), GitHub and the OpenAI CDN (Whisper), Ubuntu, python.org, and Playwright's Chromium.

## 4. Foundations built (source-only, isolated, tested)

**`packaging/distribution/`** (Python; not used by the product build yet)
- `rootfs_inventory.py`: per-distribution sizes, versions, wheel tags, licences and a compression estimate from one read-only pass.
- `layer_plan.py` + `layer-plan.json`: the draft layer assignment and size report.
- `rootfs_slim.py` + `slim-rules.json`: hard-link dedupe of identical files (always on, no behaviour change), plus four opt-in removal rules. Each rule states its reason and the verification it needs. Optional gz/xz/zst output.
- `release_manifest.py`:
  - `build` splits layers into parts of at most 1900 MiB and writes `release.json` and a tab-separated `release.index` whose SHA-256 is recorded;
  - `verify` and `join`;
  - `embed` appends the app layer to the setup exe with a trailer (magic, offset, size, SHA-256, name).
- `e2e_setup_check.py`: native end-to-end qualification against a local release.
- Tests: `tests/foundation/test_portable_distribution_tools.py`, **8 passed**. Ruff is clean. The tests caught and fixed one attribution gap in the inventory tool (dist-info metadata).

**`native/bootstrap/`** (C, prototype `AgentRockoSetup.exe`, 187 KB)
- Static CRT: it imports only ADVAPI32, bcrypt, KERNEL32, SHELL32 and WINHTTP. Its manifest sets UTF-8, long paths and `asInvoker`.
- `check` is read-only. It covers the Windows build, firmware virtualization or a present hypervisor, WSL executable and service, registered distros, the WebView2 runtime version and free space. On this PC: build 19045, virtualization on, WSL installed, WebView2 153.
- `install`:
  - fetches `release.index` and checks it against the expected SHA-256;
  - selects layers (startup, `--layers`, or `--all`, with requirements) and checks free space;
  - downloads over HTTPS only, honouring the system proxy, refusing HTTPS-to-HTTP redirects and retrying with backoff;
  - resumes with byte ranges, restarting cleanly if the server ignores ranges;
  - verifies each part and each layer by SHA-256; corrupt partial downloads are discarded;
  - joins parts and deletes them afterwards;
  - extracts the app layer with the built-in `tar.exe`, run inside the target folder because that tool rejects non-ASCII path arguments;
  - places rootfs layers in `DIR\linux\` and records `installed.tsv`;
  - installs WSL only with `--install-wsl`, through the elevation prompt.
- `verify` re-hashes placed layers.
- Tests:
  - `setup_index_test` (CTest) passes: parser safety, requirement expansion, SHA-256 known answer.
  - `e2e_setup_check.py`: **21/21 checks passed** into a Cyrillic-named folder (`setup-e2e.txt`). It covers multi-part layers, index hash refusal, plain-HTTP refusal, byte-range resume, corrupt-partial recovery, startup-only then on-demand layers, part cleanup, verify and tamper detection, a single-file install from the embedded payload with no app downloads, and refusal of a damaged embedded payload.

**Native portability fixes** (`artifacts/maintenance/portable-distribution-20260927/native-portability/`; not applied to the repository)
- `windows-host-cmake.diff` plus `agent-rocko-runtime.manifest`: `CMAKE_MSVC_RUNTIME_LIBRARY` set to static (it applies to the fetched webview too), and the UTF-8 manifest on `AgentRockoRuntime.exe`.
  - Scratch build, offline, with the same webview and WebView2 inputs: no linker warnings. `AgentRockoRuntime.exe` and `webview.dll` import only system DLLs, and the manifest carries UTF-8 plus the existing trustInfo.
  - Host CTest: **3/3 passed**.
- `build-portable-guardian-crt.diff`: `cargo build ... --config "target.x86_64-pc-windows-msvc.rustflags=['-C','target-feature=+crt-static']"`. A `.cargo/config.toml` would be ignored, because cargo reads config from the working directory, not from `--manifest-path`.
  - Scratch build: the guardian imports only system DLLs.
  - `cargo test`: **21 passed**, 2 ignored.

**Also verified:** Windows' built-in `tar.exe` (bsdtar 3.8.4 here) extracts `.tar.gz`, `.tar.xz` and `.tar.bz2`, so layers can use xz without shipping a decompressor.

## 5. Target architecture

```
AgentRockoSetup.exe (signed; optional embedded app layer)
  |- check machine (read-only) -> offer WSL install with consent; explain BIOS virtualization if off
  |- fetch release.index (hash pinned by the exe) -> verify
  |- app layer (embedded or downloaded) -> AR folder
  |- base rootfs layer -> AR\linux\ -> guardian imports into WSL (distro disk inside AR\guardian-state)
  '- launch AgentRocko.exe
AgentRocko (running)
  |- background: gpu-core layer
  '- on first use of a feature: vllm / comfy / speech-languages / speech-engines / music / browser / ffmpeg-type tools
     (same verified parts; UI shows "installing..." inline; the assistant can request the same installs)
Moving or copying the AR folder: on first start in a new place, re-register the existing distro disk
  (`wsl --import-in-place`) instead of rebuilding.
```

## 6. Linux (phase 2) sketch

- **No WSL.** Run the same base rootfs and layers rootless in a user-namespace sandbox (bubblewrap), or directly under a relocatable Python in the AR folder.
- **GPU:** bind the host NVIDIA driver libraries and devices, the way container toolkits do.
- **UI:** the same webview library's GTK/WebKit build, or the user's browser on localhost.
- **Launcher:** a Linux launcher equivalent to the Windows host and guardian, either a port of the C host or a small new launcher.
- **Distribution:** an AppImage-style single file, or a tar with a setup script, using the same `release.index`.

## 7. Remaining work (with suggested owner and order)

**Now or with Codex's B10 combined build**
1. Apply the native diffs (P1, P2). Rebuild, run native tests, then qualify startup on a clean Windows. Windows Sandbox can test the native start only, since WSL doesn't run inside it.
2. Integrate slimming into the rootfs build:
   - hard-link dedupe always on;
   - enable each removal rule only after its verification in `slim-rules.json` passes (engine imports, Triton/TileLang/FlashInfer JIT, self-build and dependency-update flows);
   - publish the base as `.tar.xz`, or `.tar.zst` via Python 3.14 in the build distro.
3. Decide whether the guardian imports compressed tars directly or decompresses first. Check which formats `wsl --import` accepts on the minimum supported Windows build. Delete or optionalize the retained tar after a verified import.
4. Remove the build's dependency on `E:\linux\template` (P3). Vendor or fetch-by-hash the Ubuntu base, the webview source and the WebView2 SDK.
5. Pin the build (P4): add hashes to the locks (`pip --require-hashes`), pin the apt package versions or snapshot, and pin the Python source tarball hash.

**Phase 1 (after the port)**

6. **Layered rootfs.** Build per-layer archives from the slimmed image, then validate every engine with only its declared layers installed. Refine `layer-plan.json` (move pyarrow, opencv, scipy, llvmlite, transformers and pandas where they belong), and decide the layer install mechanics: overlay versus extract into the distro, plus version and upgrade rules.
7. **In-app layer installer.** A backend service that uses the same `release.index` (verified parts, resume, cancel), wired to "installing..." states in the UI and to assistant tools. ffmpeg-type tools become on-demand native-tool layers.
8. **Guardian hand-off.** Import the base on first start. Re-register the existing disk in place when the folder has moved or is on a new PC. Test "copy the AR folder to another PC".
9. **Setup exe completion:**
   - a small window with progress;
   - a compiled-in index hash per release, and signature verification;
   - a private WebView2 fallback;
   - resume after reboot (for the WSL install);
   - the embedded app layer built by the release pipeline;
   - code signing.
10. **Release pipeline:** a build, slim, split, publish and verify script. Upload to the chosen host, and test downloads from it, including GitHub redirects and the 2 GiB parts.
11. **Licence compliance** for the redistributed layers (section 3), and notices shipped in the AR folder.

**Phase 2**

12. The Linux launcher and packaging (section 6).

## 8. Test plan still to run

| Test | Where |
|---|---|
| Clean Windows 10 build 19041 or later and Windows 11, with no Visual C++ Redistributable and no WSL: setup, the WSL install prompt, reboot and resume, first start | VM or spare PC |
| Windows Sandbox: native start of the fixed `AgentRocko.exe` and `AgentRockoRuntime.exe` (no WSL) | This PC, with the Sandbox feature enabled (user's call) |
| Install into folders with spaces, Cyrillic or CJK names, and a long path | VM |
| Built-in `tar.exe` format support (xz) on the minimum supported Windows build | VM |
| `wsl --import` and `--import-in-place` with a compressed or plain base; copying the folder to a second PC | VM or second PC |
| Download from the real host: GitHub redirects, parts, a proxy, interruption and resume, a corrupt mirror | Real host |
| Layer isolation: each engine loads and runs with only its declared layers | Build distro |
| Removal rules: the verification listed per rule in `slim-rules.json` | Build distro, GPU |
| Offline bundle install without network | VM |
| SmartScreen and Defender behaviour, signed and unsigned | VM |

## 9. Files

- **New source:**
  - `packaging/distribution/`: 5 tools, 2 JSON configs, a README;
  - `native/bootstrap/`: CMake, manifest, 5 C sources, a unit test, a README;
  - `tests/foundation/test_portable_distribution_tools.py`.
- **Evidence:** `artifacts/maintenance/portable-distribution-20260927/`. Inventory, layer sizes, slim dry-run, licence inventory, the setup end-to-end results and the native-portability diffs.
- **Unchanged:** all existing product source, `build-portable.ps1`, the frozen candidate, `guardian-state` and the running installation.
