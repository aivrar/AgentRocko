# Linbox child-template build pattern

Date recorded: 2026-08-27

This note records the child-application mechanism verified from the actual
Linbox parent template at `E:\linux\template`. It is an implementation reference
for the portable Agent Rocko build. It does not place the separate VME Windows
build in scope.

## What a child actually is

A generated Linbox child is not an ordinary Python wheel and is not merely a
source checkout. It is a self-contained application folder with:

- a child-named copy of the Linbox Windows host executable;
- `webview.dll`;
- an `app.json` launch/install contract;
- a `linux/` directory containing bootstrap images, most importantly
  `ubuntu-base.tar.gz`, or an initialized `rootfs.tar.gz` snapshot;
- a child-local `wsl/` install directory containing the live `ext4.vhdx` after
  WSL import; and
- application source/setup assets as needed by that child.

The portable folder is the host package. The actual application runtime is a
child-specific Linux distro registered in WSL. Existing children use names such
as `linbox-TQ_Server` and `linbox-Omni_Studio`.

## How the parent creates it

The parent template's Create App path, implemented by `create_app_work` in
`src/gui/webview_gui.c`, performs this sequence:

1. Read the child name, repository, dependencies, setup command, start command,
   ports, window size, and terminal setting.
2. Sanitize the child name and check requested ports for collisions.
3. Create `apps/<safe-name>/linux`.
4. Write the child's `app.json`.
5. Copy the current host executable as the child executable and copy
   `webview.dll`.
6. Copy the available Linux bootstrap assets, including
   `ubuntu-base.tar.gz`, `bzImage`, `initramfs.cpio.gz`, `bbl64.bin`, and
   `rootfs-riscv64.ext2`.
7. Leave a folder that can be zipped and transferred as the child application.

## First-run and persistence path

The WSL backend in `src/linux/wsl_backend.c` creates a local `wsl/` directory
beside the child executable. If `linux/rootfs.tar.gz` exists, it imports that
initialized snapshot. Otherwise it imports the bundled
`linux/ubuntu-base.tar.gz`. The resulting WSL filesystem is persisted as the
child-local `wsl/ext4.vhdx`.

The host then applies the dependencies and setup command and starts the child
according to `app.json`. `src/main.c` derives a per-app WSL identity of the form
`linbox-<sanitized-name>`; the legacy `distro` value in individual manifests is
not the only naming authority.

When `snapshot` is enabled, the initialized distro is exported with
`wsl.exe --export` to `linux/rootfs.tar.gz`. A transferred child can then import
that snapshot and avoid reconstructing the complete runtime on the destination
machine. With `snapshot` disabled, the transferable folder carries the base
bootstrap and performs setup on first run, while the already-installed local
instance persists in `wsl/ext4.vhdx`.

## Verified examples

- TQ Server uses port `10090`, runs its own setup/start scripts, and currently
  has `snapshot: false`. Its child folder contains the host executable,
  `webview.dll`, `app.json`, Linux bootstrap material, a setup hash, and a live
  local WSL VHDX.
- Omni Studio uses port `9200`, declares its Linux dependency/setup/start
  commands, and also currently has `snapshot: false`.

These examples explain how the registered `linbox-*` child distros and their
portable folders were produced. The parent template's Alpine rootfs build
scripts are primarily fallback material for QEMU/WHPX-style backends; the
normal child WSL path imports the Ubuntu base or an exported initialized
snapshot.

## Consequence for Agent Rocko

The portable AR work must follow this real child-package mechanism. A generic
Python wheel or unrelated Linux archive would not reproduce how the existing
children were built.

Agent Rocko must still be one unified Linux distro and one product—not four
donor child distros kept alive behind a wrapper. The appropriate use of this
mechanism is one AR child package containing/importing one AR-owned Linux
distro, with the four donors' applicable capabilities converged inside it. That
distro keeps the current AR requirements: one directly installed AR-owned
Python by default, shared dependencies wherever compatible, one public ingress
on the AR port, and no dependency on the separate VME Windows build.

The Windows host files are the portability/launch envelope used by the Linbox
children; they do not change the Linux runtime into four Windows applications.
Build and relocation qualification have now made that choice: the root-level
portable envelope ships the preinitialized `linux/rootfs.tar.gz` snapshot so a
destination does not reconstruct the multi-gigabyte runtime from donor-era
installers. The Linbox setup hash accompanies it, and mutable first-run state
is created later under the child-local `wsl/` directory.

This note originally claimed only the construction model. The current artifact
and qualification status are recorded in
`docs/reports/runtime/2026-08-27-AR-PORTABLE-DISTRO-BUILD-STATUS.md`; the runnable envelope is now
visible directly under `E:\AgentRocko`.
