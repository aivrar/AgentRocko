# Agent Rocko directory-cleanup audit

Date: 2026-08-27

Scope: the initial audit of `E:\AgentRocko` was read-only. The user then
explicitly authorized the bounded cleanup, whose completion is recorded below.

## Answer

Yes, the checkout needs a bounded generated-output cleanup. The source and
product layout do not need a broad reorganization. The worthwhile cleanup is
almost entirely old build/qualification state under `build`, plus ordinary
test and Python caches.

The cleanup must preserve the promoted portable application at the project
root. In particular, `linux/rootfs.tar.gz` is the current qualified Linux
runtime and is not disposable build cache.

## Cleanup completed

The authorized cleanup completed on 2026-08-27:

- Preserved `build/repair-ingress-smoke.json` as
  `docs/qualification/2026-08-27-pre-build-repair-ingress-smoke.json`, 10,795
  bytes, SHA-256
  `A26DA277EB2F6A2ADFD9A59A2C65644AF1AE193201E14E3B0127B9D7557FD92B`.
- Terminated and unregistered only
  `linbox-Agent_Rocko-qualify-20260827`, after revalidating its exact registry
  base path under `E:\AgentRocko\build\portable-work\qualify-20260827`.
- Removed the complete generated `build` tree. The rootfs survived and now has
  one NTFS name: `E:\AgentRocko\linux\rootfs.tar.gz`.
- Permanently removed the recorded retired Windows development venv, all 16
  detected checkout cache/metadata directories, loose bytecode if present, and
  the empty `.agents` directory.
- Retained the source tree, documentation, contracts, packaging, tests, root
  portable envelope, and the small pre-repair rollback archive.
- Observed E-drive free space increase from 569,073,098,752 bytes to
  611,953,831,936 bytes: 42,880,733,184 bytes (39.94 GiB) reclaimed.

At the immediate post-delete checkpoint, `build` and every `.venv` location
were absent, neither the obsolete proof distro nor production
`linbox-Agent_Rocko` was registered, and the 11,093,053,440-byte rootfs remained
present. Final hash and source verification are recorded at the end of this
file.

## Measured state

The audit measured logical file lengths and, for the three large files,
Windows allocated size. The E drive currently has about 529.99 GiB free.

| Area | Logical size | Classification |
|---|---:|---|
| `build` | 53,893,243,221 bytes (50.19 GiB) | Generated; mostly obsolete |
| `linux` | 11,093,053,448 bytes (10.33 GiB) | Required current portable runtime |
| `.recovery` | 61,460,558 bytes (58.61 MiB) | Deliberate recovery state |
| checkout caches | 10,577,256 bytes (10.09 MiB) | Safe generated cleanup |

At audit time, the `build` logical total overstated extra disk consumption because the
11,093,053,440-byte current rootfs has two NTFS names pointing to one file:

- `linux/rootfs.tar.gz`
- `build/portable/AgentRocko-0.1.0-20260827-114104/linux/rootfs.tar.gz`

Removing the build-path name did not reclaim that 10.33 GiB because the required
root-level name remains. It reduced the hard-link count from two to one.

## High-value obsolete state

### Registered qualification VHD

`build/portable-work/qualify-20260827/ext4.vhdx` is 41,286,631,424 bytes
(38.45 GiB), with the same measured Windows allocated size. It belongs to the
stopped AR-only proof distro `linbox-Agent_Rocko-qualify-20260827`. The WSL
registry maps that distro exactly to:

`E:\AgentRocko\build\portable-work\qualify-20260827`

This was the first proof qualification, not the current fresh qualification
and not the production distro. The later current artifact was qualified under
`linbox-Agent_Rocko-fresh-qualify-20260827-114104`, and that temporary distro
and VHD were already removed. The production name `linbox-Agent_Rocko` remains
intentionally unregistered for first launch.

The old proof distro must be terminated/unregistered before its VHD directory
is removed. Cleanup must not unregister or modify any donor distro.

### Superseded portable generations

The following directories are generated attempts, not source:

| Generation | Logical size | Disposition |
|---|---:|---|
| `083253` | 3,296,092 bytes | Incomplete pre-rootfs attempt |
| `083307` | 3,296,092 bytes | Incomplete pre-rootfs attempt |
| `084930` | 1,498,358,399 bytes | Superseded proof; rootfs has no artifact manifest and is not a release candidate |
| `113932` | 0 bytes | Empty failed/staging attempt |
| `114019` | 0 bytes | Empty failed/staging attempt |
| `114053` | 2,392,303 bytes | Stage-only proof without a rootfs |
| `114104` | 11,095,446,287 logical bytes | Qualified candidate; its rootfs data and runnable envelope are already promoted at the project root |

The obsolete `084930` rootfs alone occupies 1,495,060,480 bytes (1.39 GiB).
The `114104` build directory can be retired only after rechecking the promoted
root files, hash, and manifest. Its large rootfs name is a hard link, so doing
so will not remove or shrink the root-level runtime.

### Other generated build output

`repair-wheel-2026-08-27`, `repair-wheel-install-2026-08-27`, `lib`, the
two empty `bdist.*` directories, and `repair-ingress-smoke.json` are build or
smoke-test output. The wheel hash and result are already documented. Before a
whole-`build` cleanup, the small unique `repair-ingress-smoke.json` should be
copied into `docs/qualification` so its evidence is not lost, and documentation
that names build paths should be marked as historical/retired.

After preserving that small record, unregistering the old proof distro, and
retaining the top-level hard link, removing generated `build` state should
reclaim approximately 42,800,189,781 bytes (39.86 GiB). This estimate excludes
the current rootfs allocation because `linux/rootfs.tar.gz` must remain.

## Safe small cleanup

The checkout contains 16 generated cache/metadata directories with 595 files
and 10,577,256 bytes total:

- `.pytest_cache`
- `.ruff_cache`
- `.test-tmp`
- Python `__pycache__` directories under the checkout
- `src/agent_rocko.egg-info`

These are ignored, reproducible, and safe to remove when cleanup is authorized.
`build` also contains several empty attempt directories. The top-level
`.agents` directory is empty and may be removed, although doing so saves no
material space.

## Retain

Do not remove or flatten these as cleanup:

- `AgentRocko.exe`, `app.json`, `artifact-manifest.json`, `webview.dll`, and
  `linux/`: the current portable Linbox envelope.
- `src`, `engines`, `config`, `contracts`, `packaging`, and `tests`: current AR
  implementation, contracts, packaging, and verification.
- `agent_rocko`: a tiny intentional repository-root import shim that loads the
  canonical `src/agent_rocko` package without creating duplicate class
  identities.
- `.github`, `.git`, `.gitattributes`, `.gitignore`, and `pyproject.toml`:
  repository/build configuration.
- `START-HERE-FULL-BUILD.md`, `CURRENT-USER-DIRECTIVES.md`, the current plans,
  audits, ADRs, appendices, and qualification JSON: active routing and durable
  provenance. Older documents are already classified as historical rather
  than silently treated as active plans.
- `.recovery/agent-rocko-pre-repair-2026-08-27.tar.gz`: a small 2.15 MiB
  rollback archive worth retaining.

At audit time, the retired Windows development venv under
`.recovery/retired-environments/windows-dev-venv-py313-20260827` is 56.47 MiB.
It was not active and was not part of the product. It was permanently deleted
during the authorized cleanup after its package record in `docs/legacy` was
preserved.

## Recommended cleanup transaction

When the user authorizes cleanup, perform it as one narrowly checked
transaction:

1. Reverify the root envelope, 11,093,053,440-byte rootfs, manifest, and SHA-256
   `99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`.
2. Preserve `build/repair-ingress-smoke.json` under `docs/qualification` and
   update historical build-path references where needed.
3. Confirm `linbox-Agent_Rocko-qualify-20260827` is stopped and that its WSL
   registry base path is still exactly inside this checkout, then unregister
   only that distro.
4. Remove the verified generated `build` children, caches, bytecode, egg-info,
   test temporary state, and empty attempt directories. Do not touch donor
   disks, donor distro registrations, source paths, or root `linux`.
5. Recheck the rootfs hash/hard-link survival, production distro registration,
   AR listeners, source imports, focused packaging tests, and disk space.

The audit question did not itself authorize deletion. The user's following
instruction—clean `E:\AgentRocko` before moving on—provided that authorization,
and the transaction above was completed with the stated boundaries.

## Post-cleanup verification

- `linux/rootfs.tar.gz`: 11,093,053,440 bytes; SHA-256
  `99131C042D6A6D9266BD240E69401F037078D55B4617FC888D79DA796794F29E`;
  one canonical NTFS filename. A complete post-delete rehash matched.
- Focused portable packaging contract: 8 passed using no pytest cache and no
  Python bytecode writes.
- Maintained Ruff scope `src tests agent_rocko`: passed with Ruff cache disabled.
- Root import and actual product-manifest load: `agent_rocko`, Linux target,
  direct Python 3.14.7 policy, public port 10190, and zero validation issues.
- `build`, `.venv`, the retired recovery venv, `.agents`, `__pycache__`, pytest,
  Ruff, test-temporary, and egg-info directories: absent after verification.
- The obsolete proof registration and production `linbox-Agent_Rocko`
  registration: absent. No donor registration was touched.
