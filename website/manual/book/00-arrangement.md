# How Agent Rocko is put together

> This chapter describes the packaged Tester copy's folder, identity and startup, which is the one thing in this book that is about the Tester rather than the development build. Chapters 01–14 and 16 describe the development tree as of 2026-10-30, and [chapter 15](15-development-changes.md) lists the differences. Source and version details are in the [book index](README.md).

You launch a folder, and the folder stays together. Agent Rocko is a local Windows desktop app. The copy this manual describes is the Tester release. Opening it does not create an account, and it does not download a model.

## What you double-click

`AgentRocko.exe` is the guardian. It checks the files it owns, starts and watches the host, and can restart or roll back when startup fails. It is not itself the model, an agent, or the scheduler.

`AgentRockoRuntime.exe` is the host. It opens the WebView2 window and starts the Linux runtime for this copy. The window size in `app.json` is 1440 by 900.

Behind the window, one HTTP service listens on loopback. The product file `config/product/agent-rocko.json` names the host `127.0.0.1`, the protocol `http`, and the exposure `loopback_only`. Authentication is required before any non-loopback use. A websocket protocol is listed as planned. The UI and any local client share that one ingress.

## Product default and this copy

Each copy can override the product's default identity. The values below distinguish the product default from the Tester copy described in this book.

| | Product default | This Tester copy |
| --- | --- | --- |
| Display name | Agent Rocko | Agent Rocko - Tester |
| Port | 10190 | 10191 |
| Linux distro | `agent-rocko` in the product file; the guardian source also names `linbox-Agent_Rocko` | `linbox-Agent_Rocko_Tester` |
| Where it is written | `app.json`, `config/product/agent-rocko.json` | `instance.ini` |

`instance.ini` wins for the copy you are holding. `START HERE.txt` in the same folder still mentions port 10190 and `linbox-Agent_Rocko_Release`. That line describes the release default, and it is stale for this Tester copy.

Release version in the product file is 0.1.0. The Linux side runs direct CPython 3.14.7, with no virtual environment by default. Python in that file is qualified in the catalog.

The machine needs Windows x64, WSL 2, and WebView2.

## First open

The first launch imports the included Linux image and creates empty model storage. On a slow drive that import can take several minutes. Windows may ask for a storage permission. Approve it for this folder.

The Linux startup prepares the state and runtime directories and checks existing model storage. It will not start a second instance for the same distro or proceed while an application update or storage migration is pending. A first startup may take longer while the included image and storage are prepared; subsequent starts reuse the copy's existing state.

The folder ships with no personal accounts and no models. Optional engines stay uninstalled except two that the catalog marks `default_installed`: `omni.core` and `tts.core`. Choosing an installer later is a separate review on Models → Install. Nothing downloads every engine because the window opened.

Keep the folder on a writable drive, with room for the Linux image, the model disk, and whatever you later choose to install.

## Another copy

`Create another copy.cmd` makes an independent copy. You choose a new folder, a display name, and an unused port. The helper copies the public release files, checks their hashes, and creates a separate Linux and storage identity. It leaves behind accounts, chats, models, caches, and a used Linux disk. A new app build is not required. If source in the folder has been edited, that source has to be published with an updated inventory before the helper will copy it.

Per-copy settings live in `instance.ini`. Use the helper for a fresh identity. Leave an already-used copy pointed at its own Linux installation.

## Shut down

Use the in-app **Shut down** button, or close the window, so the supervisor can stop the processes this distribution owns. The button is in the top bar (`index.html`, `#shutdown-open`). It is not a Settings control. Chapter 01 describes the dialog.

Editable Python and UI source is picked up on a normal close and reopen, with rollback if startup fails. Native Windows changes need the small executables rebuilt. Dependency and image changes go through the reviewed runtime update path.

## Where the rest of this book goes

The window is one product: three groups, eleven sections, 57 tabs (the same 57 routes in the development tree and the Tester). Chapter 01 is the map. Chapters 02 through 11 are the pages. Chapter 12 indexes libraries and engines, chapter 13 follows a job through the service, and chapter 14 brings several everyday paths together.

## Figures worth capturing

- The portable folder in Explorer, with `AgentRocko.exe` and `AgentRockoRuntime.exe` visible, and the rest of the tree collapsed. Caption: keep this folder together.
- The first-launch wait, showing the Linux import before Welcome. Caption: first use creates the distro and an empty model disk.
- The Shut down dialog from chapter 01, so this chapter can point at it.

Skip any frame that includes a password prompt, a key file, or the contents of `storage\models.vhdx`.

## Source read

- Tester `START HERE.txt`, corrected by `instance.ini` (this copy: name, port 10191, distro `linbox-Agent_Rocko_Tester`)
- `app.json` (window 1440×900, product port 10190)
- `config/product/agent-rocko.json` (release 0.1.0, CPython 3.14.7, loopback)
- `native/windows_guardian/src/main.rs` (guardian duties, envelope file list)
- `native/windows_host/README.md` (host family; the template README is broader than this product)
- `inventory/release-identity.json`
- Shutdown labels in [WRITER-FACTS.md](../WRITER-FACTS.md)
- `packaging/linux/start.sh` and `packaging/linux/initialize_state.py`
