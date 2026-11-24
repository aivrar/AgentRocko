# AgentRockoSetup.exe - portable setup bootstrapper (prototype)

A single Windows file that lays out a self-contained Agent Rocko folder in the folder it runs
from (or `--dir`). Everything it writes stays inside that folder.

- `check`: read-only machine check. Covers the Windows build (19041 or later for WSL 2), firmware virtualization, WSL presence and registered distributions, the WebView2 runtime and free space.
- `install --source URL [--index-sha256 HEX] [--layers a,b | --all] [--install-wsl]`:
  - fetches `release.index`, checks it against the expected SHA-256, then downloads each part with resume and retries, verifying size and SHA-256;
  - joins parts and verifies each whole layer;
  - extracts the app layer with the built-in `tar.exe`, and places rootfs layers in `DIR\linux\` for the AR guardian to import;
  - installs the startup layers by default, then others on request.
- `verify`: re-checks installed layer files against their recorded SHA-256.

Design points:
- **Visual C++ runtime:** linked statically, so it runs on a clean Windows install.
- **Manifest:** UTF-8 active code page and long paths. The code uses wide Win32 APIs throughout.
- **No elevation by default:** installing WSL only happens with `--install-wsl`, which goes through the Windows administrator prompt (`wsl --install --no-distribution`).
- **HTTPS only**, with the system proxy honoured. Redirects from HTTPS to HTTP are refused. `--allow-http-localhost` exists only for the local test release.
- **Embedded app layer.** `release_manifest.py embed` appends the app layer to the exe. The setup then installs it without the network, after verifying its SHA-256.
- **Signing order.** Sign the final exe after embedding, so the signature covers the payload.

Build (outside the repository; the product build does not include this yet):

```bat
cmake -S native/bootstrap -B <scratch>/setup-build -G "Visual Studio 17 2022" -A x64
cmake --build <scratch>/setup-build --config Release
ctest --test-dir <scratch>/setup-build -C Release
python packaging/distribution/e2e_setup_check.py <scratch>/setup-build/Release/AgentRockoSetup.exe <work>
```

Not implemented yet:
- the guardian hand-off for layered rootfs;
- a private WebView2 fallback download;
- a window with a progress bar, since this prototype is console-only;
- a compiled-in index hash, and signature verification.

See `2026-09-27-PORTABLE-DISTRIBUTION-PLAN.md`.
