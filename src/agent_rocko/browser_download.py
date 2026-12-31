"""One explicitly requested Chromium download into an owned temporary directory.

Uses Browser.setDownloadBehavior/downloadProgress/cancelDownload from Chromium's
DevTools protocol. Downloads stay disabled outside this one operation. Browser
cookies and navigation policy remain in the existing context; no HTTP replay.
"""
from __future__ import annotations

import os
import re
import tempfile
import time
from pathlib import Path

MAX_DOWNLOAD_BYTES = 32 * 1024 * 1024
_GUID = re.compile(r"\A[0-9a-f-]{36}\Z")
# Installation-owned scratch folder; used when a caller passes no temp_dir.
TEMP_DIR_ENV = "AR_TEMP_DIR"


def _download_parent(temp_dir: str | Path | None) -> str | None:
    """Explicit temp_dir, else $AR_TEMP_DIR, else the process temp folder (None)."""
    chosen = temp_dir or os.environ.get(TEMP_DIR_ENV) or None
    if chosen is None:
        return None
    parent = Path(chosen)
    parent.mkdir(parents=True, exist_ok=True)
    return str(parent)


def download_once(browser, context, page, click, *, max_bytes: int, timeout_ms: int,
                  temp_dir: str | Path | None = None) -> dict:
    deadline = time.monotonic() + timeout_ms / 1000
    control = None
    target = None
    context_id = None
    selected = None
    active: set[str] = set()
    complete = False
    failure = None
    filename = "download.bin"

    def cancel(guid):
        control.send("Browser.cancelDownload", {"guid": guid, "browserContextId": context_id})

    def began(event):
        nonlocal selected, failure, filename
        guid = event.get("guid", "")
        if _GUID.fullmatch(guid) is None:
            failure = "Browser returned an invalid download identity"
            return
        active.add(guid)
        if selected is not None:
            cancel(guid)
            return
        selected = guid
        suggested = str(event.get("suggestedFilename") or "download.bin")
        filename = re.sub(r"[^A-Za-z0-9._ ()-]", "_", suggested)[:128].strip(" .") or "download.bin"

    def progress(event):
        nonlocal complete, failure
        guid = event.get("guid")
        if event.get("state") in {"completed", "canceled"}:
            active.discard(guid)  # Also for the extra downloads this operation cancels.
        if not selected or guid != selected:
            return
        if failure is None and event.get("state") == "inProgress" and max(float(event.get("receivedBytes") or 0), float(event.get("totalBytes") or 0)) > max_bytes:
            failure = "Download exceeds the selected size limit"
            cancel(guid)
        state = event.get("state")
        if state == "completed":
            complete = True
        elif state == "canceled" and failure is None:
            failure = "Browser canceled the download"

    try:
        control = browser.new_browser_cdp_session()
        target = context.new_cdp_session(page)
        context_id = target.send("Target.getTargetInfo")["targetInfo"]["browserContextId"]
        with tempfile.TemporaryDirectory(prefix="ar-browser-download-",
                                         dir=_download_parent(temp_dir)) as directory:
            control.on("Browser.downloadWillBegin", began)
            control.on("Browser.downloadProgress", progress)
            try:
                control.send("Browser.setDownloadBehavior", {
                    "behavior": "allowAndName", "browserContextId": context_id,
                    "downloadPath": directory, "eventsEnabled": True,
                })
                click(max(1, int((deadline - time.monotonic()) * 1000)))
                while not complete and failure is None:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("The page did not finish a download within the time limit")
                    page.wait_for_timeout(50)
                    if selected:
                        for suffix in ("", ".crdownload"):
                            path = Path(directory) / (selected + suffix)
                            try:
                                size = path.stat().st_size
                            except FileNotFoundError:
                                continue
                            if size > max_bytes:
                                failure = "Download exceeds the selected size limit"
                                cancel(selected)
                                break
                if failure:
                    raise ValueError(failure)
                if not selected:
                    raise ValueError("The page did not start a download")
                path = Path(directory) / selected
                if path.is_symlink() or not path.is_file() or path.stat().st_size > max_bytes:
                    raise ValueError("Downloaded file failed its size/type check")
                with path.open("rb") as stream:
                    content = stream.read(max_bytes + 1)
                if len(content) > max_bytes:
                    raise ValueError("Download exceeds the selected size limit")
                return {"content": content, "filename": filename}
            finally:
                try:
                    control.send("Browser.setDownloadBehavior", {
                        "behavior": "deny", "browserContextId": context_id, "eventsEnabled": False,
                    })
                except Exception:
                    # A context with uncertain download policy must not remain usable.
                    context.close()
                else:
                    for guid in tuple(active):
                        try:
                            cancel(guid)
                        except Exception:
                            pass
                    try:
                        page.wait_for_timeout(1)
                    except Exception:
                        pass
                try:
                    control.remove_listener("Browser.downloadWillBegin", began)
                    control.remove_listener("Browser.downloadProgress", progress)
                except Exception:
                    pass
    finally:
        # A closed context makes detach raise; the browser-level session must
        # still be detached and the original error kept.
        if target is not None:
            try:
                target.detach()
            except Exception:
                pass
        if control is not None:
            try:
                control.detach()
            except Exception:
                pass
