# Portable distribution tools

Foundations for shipping Agent Rocko as one small setup file that builds a self-contained AR
folder: a small base first, heavier parts downloaded in the background or when a feature is
first used. The plan, decisions and remaining work are in
`2026-09-27-PORTABLE-DISTRIBUTION-PLAN.md` at the repository root.

These tools are not used by `build-portable.ps1` yet, and nothing here is copied into a build.

| Tool | Purpose |
|---|---|
| `rootfs_inventory.py` | Read-only scan of a rootfs tar. Attributes every file to its Python distribution (from `*.dist-info/RECORD`) or a system area. Records version, wheel tag, declared licence and a sampled gzip/xz(/zstd) ratio. |
| `layer_plan.py` + `layer-plan.json` | Draft assignment of distributions to layers (base, gpu-core, vllm, comfy, speech-languages, speech-engines, music-engines, browser). Reports each layer's size and estimated download. |
| `rootfs_slim.py` + `slim-rules.json` | Slim a rootfs without behaviour change. Byte-identical files with the same owner and mode become hard links. Opt-in removal rules are measured in dry-run and applied only with `--enable`. Optional gz/xz/zst output. |
| `release_manifest.py` | `build`: split layers into parts under 2 GiB with SHA-256 and write `release.json` and `release.index`. `verify`, `join`. `embed`: append the app layer to `AgentRockoSetup.exe`. |
| `e2e_setup_check.py` | End-to-end check of the native setup (`native/bootstrap`) against a local test release in a non-ASCII folder. |

```powershell
python packaging/distribution/rootfs_inventory.py linux/rootfs.tar.gz inventory.json
python packaging/distribution/layer_plan.py inventory.json --out layer-sizes.json
python packaging/distribution/rootfs_slim.py linux/rootfs.tar.gz --report slim.json          # dry run
python packaging/distribution/release_manifest.py build --release-id ar-0.1.0 --out release `
    --layer id=app,kind=app,path=app.tar.gz,requires= `
    --layer id=base,kind=rootfs-base,path=rootfs.tar.gz,requires=app
python packaging/distribution/release_manifest.py embed --exe AgentRockoSetup.exe `
    --payload app.tar.gz --out dist/AgentRockoSetup.exe
python packaging/distribution/e2e_setup_check.py path\to\AgentRockoSetup.exe work-dir
```

Tests: `tests/foundation/test_portable_distribution_tools.py`.
