"""Interactive Windows Edge WebView2 live browser for Agent Rocko.

Gives the user a genuine, normal interactive desktop browser window powered by
Microsoft Edge WebView2 (isolated persistent profile on the portable install
drive, zero automation/webdriver flags, strict isolation from AR's origin and
host objects). Parent EOF owns the window's lifetime.
"""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
from pathlib import Path, PureWindowsPath
from queue import Empty, SimpleQueue
import re
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

MAX_LIVE_URL_BYTES = 2048
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_LOOPBACK_PORTS = frozenset({10190})
_CONTROL_PLANE_PORT_ENV_VARS = (
    "AR_PORT",
    "AR_CONTROL_PORT",
    "AR_TLS_PORT",
    "AR_SECONDARY_PORT",
)


def _blocked_loopback_ports(
    control_ports: tuple[int, ...] | list[int] | frozenset[int] = (),
) -> frozenset[int]:
    ports: set[int] = set(_BLOCKED_LOOPBACK_PORTS)
    for env_name in _CONTROL_PLANE_PORT_ENV_VARS:
        raw = os.environ.get(env_name, "").strip()
        if not raw:
            continue
        try:
            parsed = int(raw, 10)
        except ValueError:
            continue
        if 1 <= parsed <= 65535:
            ports.add(parsed)
    for raw_port in control_ports:
        if isinstance(raw_port, int) and not isinstance(raw_port, bool) and 1 <= raw_port <= 65535:
            ports.add(raw_port)
    return frozenset(ports)


def _parse_noncanonical_ipv4(host: str) -> ipaddress.IPv4Address | None:
    """Parse WHATWG/inet_aton-style numeric IPv4 literals (decimal, octal, hex, 1..4 parts)."""
    parts = host.split(".")
    if not parts or len(parts) > 4:
        return None
    if len(parts) > 1 and parts[-1] == "":
        parts = parts[:-1]
    if not parts:
        return None
    nums: list[int] = []
    for part in parts:
        if not part:
            return None
        low = part.lower()
        try:
            if low.startswith("0x"):
                if len(low) == 2 or any(ch not in "0123456789abcdef" for ch in low[2:]):
                    return None
                val = int(low[2:], 16)
            elif len(low) > 1 and low.startswith("0"):
                if any(ch not in "01234567" for ch in low):
                    return None
                val = int(low, 8)
            else:
                if any(ch not in "0123456789" for ch in low):
                    return None
                val = int(low, 10)
        except ValueError:
            return None
        nums.append(val)
    if any(n > 255 for n in nums[:-1]):
        return None
    last_limit = 256 ** (5 - len(nums))
    if nums[-1] >= last_limit:
        return None
    ipv4_int = nums[-1]
    for idx, n in enumerate(nums[:-1]):
        ipv4_int += n * (256 ** (3 - idx))
    return ipaddress.IPv4Address(ipv4_int)


_NAT64_WELL_KNOWN = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL_USE = ipaddress.ip_network("64:ff9b:1::/48")
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


def _is_local_control_host(host: str) -> bool:
    normalized = host.lower().rstrip(".")
    if normalized.startswith("[") and normalized.endswith("]"):
        normalized = normalized[1:-1]
    if (
        normalized in {"localhost", "localhost.localdomain"}
        or normalized.endswith(".localhost")
        or normalized.endswith(".localhost.localdomain")
    ):
        return True
    bare = normalized.split("%", 1)[0]
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        addr = ipaddress.ip_address(bare)
    except ValueError:
        addr = _parse_noncanonical_ipv4(bare)
    if addr is None:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        elif addr in _NAT64_LOCAL_USE:
            return True
        elif addr in _NAT64_WELL_KNOWN or (addr in _IPV4_COMPATIBLE and int(addr) > 1):
            addr = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    return addr.is_loopback or addr.is_unspecified


def validate_live_browser_url(
    url: str,
    *,
    control_ports: tuple[int, ...] | list[int] | frozenset[int] = (),
) -> str:
    """Validate an interactive user navigation URL cleanly."""
    if not isinstance(url, str):
        raise ValueError("URL must be text")
    cleaned = url.strip()
    if not cleaned or len(cleaned.encode("utf-8")) > MAX_LIVE_URL_BYTES:
        raise ValueError("URL must be 1..2048 UTF-8 bytes")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise ValueError("URL must not contain control characters")
    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise ValueError("Live browser supports only http:// and https:// URLs")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Live browser URLs must not contain embedded credentials")
    host = parsed.hostname.lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    if _is_local_control_host(host) and port in _blocked_loopback_ports(control_ports):
        raise ValueError("Live browser cannot navigate to Agent Rocko's own control origin")
    return cleaned


def _is_blocked_navigation_uri(
    uri: str,
    *,
    control_ports: tuple[int, ...] | list[int] | frozenset[int] = (),
) -> bool:
    if not uri:
        return False
    text = str(uri).strip()
    lower = text.lower()
    if lower in {"about:blank", "about:srcdoc"}:
        return False
    if lower.startswith(("blob:", "data:")):
        return False
    try:
        validate_live_browser_url(text, control_ports=control_ports)
        return False
    except ValueError:
        return True


def _attach_navigation_guards(
    core,
    on_navigation_starting,
    on_frame_navigation_starting=None,
) -> None:
    """Attach main-frame and subframe navigation guards to a WebView2 core."""
    core.NavigationStarting += on_navigation_starting
    if hasattr(core, "FrameNavigationStarting"):
        try:
            core.FrameNavigationStarting += (
                on_frame_navigation_starting or on_navigation_starting
            )
        except Exception:
            pass


def _begin_invoke_if_alive(form, action) -> None:
    """Marshal work onto the WinForms UI thread only while the form handle is alive."""
    if form.IsDisposed or form.Disposing or not form.IsHandleCreated:
        raise RuntimeError("Browser window is closed")
    form.BeginInvoke(action)


def _run_windows_host(profile_dir: Path, initial_url: str | None, title: str) -> int:
    """Run the isolated WinForms + Edge WebView2 interactive browser on Windows."""
    if os.name != "nt":
        raise RuntimeError("Windows Live Browser host requires Windows")

    # Strip any inherited parent WEBVIEW2_* env vars (such as AgentRocko.exe's
    # WEBVIEW2_USER_DATA_FOLDER or --remote-debugging-port) so this interactive
    # browser always uses its own isolated profile and never hits 0x800700AA.
    for env_key in list(os.environ):
        if env_key.upper().startswith("WEBVIEW2_"):
            os.environ.pop(env_key, None)

    import clr  # type: ignore
    from webview.util import interop_dll_path  # type: ignore

    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.Core.dll"))
    clr.AddReference(interop_dll_path("Microsoft.Web.WebView2.WinForms.dll"))

    from System.Threading import ApartmentState, Thread, ThreadStart  # type: ignore
    from System.Threading.Tasks import TaskScheduler  # type: ignore

    exit_box = [0]

    def _run_on_sta_thread() -> None:
        _run_windows_host_sta(profile_dir, initial_url, title, TaskScheduler, exit_box)

    sta_thread = Thread(ThreadStart(_run_on_sta_thread))
    sta_thread.SetApartmentState(ApartmentState.STA)
    sta_thread.Start()
    sta_thread.Join()
    return exit_box[0]


def _run_windows_host_sta(profile_dir: Path, initial_url: str | None, title: str, TaskScheduler, exit_box: list[int]) -> None:
    from Microsoft.Web.WebView2.Core import (  # type: ignore
        CoreWebView2CapturePreviewImageFormat,
        CoreWebView2PermissionState,
    )
    from Microsoft.Web.WebView2.WinForms import (  # type: ignore
        CoreWebView2CreationProperties,
        WebView2,
    )
    from System import Action  # type: ignore
    from System.Drawing import Color, Font, FontStyle, Point, Size  # type: ignore
    from System.IO import MemoryStream  # type: ignore
    from System.Windows.Forms import (  # type: ignore
        AnchorStyles,
        Application,
        BorderStyle,
        Button,
        Clipboard,
        DockStyle,
        FlatStyle,
        Form,
        Keys,
        Panel,
        Padding,
        TextBox,
    )

    profile_dir.mkdir(parents=True, exist_ok=True)
    state_lock = threading.Lock()
    state = {
        "ready": False,
        "url": initial_url or "",
        "title": title,
        "loading": False,
        "can_go_back": False,
        "can_go_forward": False,
        "error": "",
    }
    pending_url = [initial_url or ""]
    core_ref = [None]
    scheduler_ref = [None]
    write_lock = threading.Lock()

    def emit(payload: dict) -> None:
        with write_lock:
            sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
            sys.stdout.flush()

    Application.EnableVisualStyles()
    form = Form()
    form.Text = title
    form.Size = Size(1280, 840)
    form.MinimumSize = Size(640, 420)
    form.BackColor = Color.FromArgb(255, 12, 17, 25)
    form.ForeColor = Color.FromArgb(255, 237, 243, 250)

    # Dark-themed navigation toolbar matching Agent Rocko's Midnight theme
    toolbar = Panel()
    toolbar.Dock = DockStyle.Top
    toolbar.Height = 46
    toolbar.Padding = Padding(8, 7, 8, 7)
    toolbar.BackColor = Color.FromArgb(255, 17, 24, 34)

    ui_font = Font("Segoe UI", 9.5, FontStyle.Regular)
    btn_bg = Color.FromArgb(255, 23, 33, 46)
    btn_border = Color.FromArgb(255, 53, 72, 96)
    fg = Color.FromArgb(255, 237, 243, 250)

    def make_btn(text: str, left: int, width: int = 36) -> Button:
        b = Button()
        b.Text = text
        b.Font = ui_font
        b.Location = Point(left, 7)
        b.Size = Size(width, 30)
        b.FlatStyle = FlatStyle.Flat
        b.BackColor = btn_bg
        b.ForeColor = fg
        b.FlatAppearance.BorderColor = btn_border
        b.FlatAppearance.BorderSize = 1
        return b

    back_btn = make_btn("←", 8, 36)
    fwd_btn = make_btn("→", 48, 36)
    reload_btn = make_btn("↻", 88, 36)
    go_btn = make_btn("Go", 1126, 48)
    go_btn.Anchor = AnchorStyles.Top | AnchorStyles.Right
    copy_btn = make_btn("Copy", 1180, 58)
    copy_btn.Anchor = AnchorStyles.Top | AnchorStyles.Right

    address = TextBox()
    address.Font = ui_font
    address.Location = Point(132, 9)
    address.Size = Size(986, 26)
    address.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right
    address.BackColor = Color.FromArgb(255, 11, 17, 25)
    address.ForeColor = fg
    address.BorderStyle = BorderStyle.FixedSingle
    if initial_url:
        address.Text = initial_url

    toolbar.Controls.Add(back_btn)
    toolbar.Controls.Add(fwd_btn)
    toolbar.Controls.Add(reload_btn)
    toolbar.Controls.Add(address)
    toolbar.Controls.Add(go_btn)
    toolbar.Controls.Add(copy_btn)

    webview = WebView2()
    webview.Dock = DockStyle.Fill
    props = CoreWebView2CreationProperties()
    props.UserDataFolder = str(profile_dir)
    props.set_IsInPrivateModeEnabled(False)
    props.AdditionalBrowserArguments = "--disable-features=ElasticOverscroll"
    webview.CreationProperties = props
    webview.DefaultBackgroundColor = Color.FromArgb(255, 12, 17, 25)

    form.Controls.Add(webview)
    form.Controls.Add(toolbar)

    def navigate_to(raw_url: str) -> None:
        text = raw_url.strip()
        if text and "://" not in text:
            text = "https://" + text
        validated = validate_live_browser_url(text)
        address.Text = validated
        core = core_ref[0]
        if core is not None:
            core.Navigate(validated)
        else:
            pending_url[0] = validated

    def on_address_keydown(_sender, args) -> None:
        if args.KeyCode == Keys.Enter:
            args.SuppressKeyPress = True
            try:
                navigate_to(address.Text)
            except ValueError:
                pass

    address.KeyDown += on_address_keydown
    go_btn.Click += lambda _s, _a: _safe_nav(address.Text)
    back_btn.Click += lambda _s, _a: core_ref[0].GoBack() if core_ref[0] and core_ref[0].CanGoBack else None
    fwd_btn.Click += lambda _s, _a: core_ref[0].GoForward() if core_ref[0] and core_ref[0].CanGoForward else None
    reload_btn.Click += lambda _s, _a: core_ref[0].Reload() if core_ref[0] else None

    def _copy_url(_s, _a) -> None:
        try:
            if address.Text:
                Clipboard.SetText(address.Text)
        except Exception:
            pass

    copy_btn.Click += _copy_url

    def _safe_nav(raw: str) -> None:
        try:
            navigate_to(raw)
        except ValueError:
            pass

    def _sync_nav_buttons() -> None:
        core = core_ref[0]
        if core is None:
            return
        back_btn.Enabled = bool(core.CanGoBack)
        fwd_btn.Enabled = bool(core.CanGoForward)
        with state_lock:
            state["can_go_back"] = bool(core.CanGoBack)
            state["can_go_forward"] = bool(core.CanGoForward)

    def _on_navigation_starting(_sender, args) -> None:
        uri = str(args.Uri or "")
        if _is_blocked_navigation_uri(uri):
            args.Cancel = True
            return
        with state_lock:
            state["loading"] = True
            state["url"] = uri
        address.Text = uri

    def _on_frame_navigation_starting(_sender, args) -> None:
        uri = str(args.Uri or "")
        if _is_blocked_navigation_uri(uri):
            args.Cancel = True

    def _on_navigation_completed(_sender, args) -> None:
        core = core_ref[0]
        with state_lock:
            state["loading"] = False
            if core is not None:
                state["url"] = str(core.Source or state["url"])
                state["title"] = str(core.DocumentTitle or title)
            if not args.IsSuccess:
                state["error"] = f"Navigation status: {args.WebErrorStatus}"
            else:
                state["error"] = ""
        if core is not None:
            address.Text = str(core.Source or "")
            form.Text = f"{core.DocumentTitle} · Agent Rocko Browser" if core.DocumentTitle else title
        _sync_nav_buttons()

    def _on_source_changed(_sender, _args) -> None:
        core = core_ref[0]
        if core is None:
            return
        src = str(core.Source or "")
        address.Text = src
        with state_lock:
            state["url"] = src
        _sync_nav_buttons()

    def _on_title_changed(_sender, _args) -> None:
        core = core_ref[0]
        if core is None:
            return
        doc_title = str(core.DocumentTitle or "")
        with state_lock:
            state["title"] = doc_title
        form.Text = f"{doc_title} · Agent Rocko Browser" if doc_title else title

    def _on_new_window(_sender, args) -> None:
        uri = str(args.Uri or "")
        args.Handled = True
        if uri and not _is_blocked_navigation_uri(uri) and core_ref[0] is not None:
            core_ref[0].Navigate(uri)

    def _on_permission(_sender, args) -> None:
        args.State = CoreWebView2PermissionState.Deny

    def _on_ready(sender, args) -> None:
        if args is not None and not args.IsSuccess:
            detail = str(getattr(args, "InitializationException", "") or "WebView2 initialization failed")
            with state_lock:
                state["error"] = detail
            emit({"event": "error", "error": detail})
            return
        core = sender.CoreWebView2
        core_ref[0] = core
        settings = core.Settings
        settings.AreDefaultContextMenusEnabled = True
        settings.AreDevToolsEnabled = False
        settings.IsStatusBarEnabled = True
        settings.AreHostObjectsAllowed = False
        settings.IsWebMessageEnabled = False
        settings.AreDefaultScriptDialogsEnabled = True
        _attach_navigation_guards(
            core,
            _on_navigation_starting,
            _on_frame_navigation_starting,
        )
        core.NavigationCompleted += _on_navigation_completed
        core.SourceChanged += _on_source_changed
        core.DocumentTitleChanged += _on_title_changed
        core.HistoryChanged += lambda _s, _a: _sync_nav_buttons()
        core.NewWindowRequested += _on_new_window
        try:
            core.PermissionRequested += _on_permission
        except Exception:
            pass
        with state_lock:
            state["ready"] = True
        emit({"event": "ready", "pid": os.getpid()})
        if pending_url[0]:
            target = pending_url[0]
            pending_url[0] = ""
            try:
                navigate_to(target)
            except ValueError:
                pass

    webview.CoreWebView2InitializationCompleted += _on_ready

    def _on_shown(_sender, _args) -> None:
        scheduler_ref[0] = TaskScheduler.FromCurrentSynchronizationContext()
        webview.EnsureCoreWebView2Async(None)

    form.Shown += _on_shown

    def run_on_ui(fn, *, timeout: float = 15.0):
        done = threading.Event()
        box = [None, None]

        def wrapped() -> None:
            try:
                box[0] = fn()
            except Exception as exc:
                box[1] = exc
            finally:
                done.set()

        _begin_invoke_if_alive(form, Action(wrapped))
        if not done.wait(timeout):
            raise TimeoutError("Timed out waiting for browser window")
        if box[1] is not None:
            raise box[1]
        return box[0]

    def capture_png(output_path: str | None) -> dict:
        done = threading.Event()
        result = [None, None]

        def start_capture() -> None:
            core = core_ref[0]
            if core is None:
                result[1] = RuntimeError("WebView2 is not ready yet")
                done.set()
                return
            stream = MemoryStream()
            task = core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png, stream)

            def on_done() -> None:
                try:
                    if task.IsFaulted:
                        result[1] = RuntimeError(f"CapturePreviewAsync failed: {task.Exception}")
                    else:
                        raw = bytes(stream.ToArray())
                        if output_path:
                            out = Path(output_path)
                            out.parent.mkdir(parents=True, exist_ok=True)
                            out.write_bytes(raw)
                            result[0] = {"saved": str(out), "bytes": len(raw)}
                        else:
                            result[0] = {"bytes": len(raw), "png_base64": base64.b64encode(raw).decode("ascii")}
                except Exception as exc:
                    result[1] = exc
                finally:
                    try:
                        stream.Dispose()
                    except Exception:
                        pass
                    done.set()

            task.GetAwaiter().OnCompleted(Action(on_done))

        _begin_invoke_if_alive(form, Action(start_capture))
        if not done.wait(20.0):
            raise TimeoutError("Screenshot capture timed out")
        if result[1] is not None:
            raise result[1]
        return result[0]

    def stdin_loop() -> None:
        for line in sys.stdin:
            text = line.strip()
            if not text:
                continue
            req_id = None
            try:
                msg = json.loads(text)
                req_id = msg.get("id")
                action = msg.get("action")
                if action == "status":
                    with state_lock:
                        emit({"id": req_id, "ok": True, "result": dict(state)})
                elif action == "navigate":
                    url = validate_live_browser_url(msg.get("url", ""))
                    def _do_nav():
                        navigate_to(url)
                        if form.WindowState.ToString() == "Minimized":
                            form.WindowState = form.WindowState.Normal
                        form.Activate()
                        return True
                    run_on_ui(_do_nav)
                    with state_lock:
                        snap = dict(state)
                    emit({"id": req_id, "ok": True, "result": snap})
                elif action == "focus":
                    run_on_ui(lambda: (form.Activate(), True)[1])
                    emit({"id": req_id, "ok": True, "result": {"focused": True}})
                elif action == "screenshot":
                    cap = capture_png(msg.get("path"))
                    with state_lock:
                        cap["url"] = state["url"]
                        cap["title"] = state["title"]
                    emit({"id": req_id, "ok": True, "result": cap})
                elif action == "close":
                    emit({"id": req_id, "ok": True, "result": {"closed": True}})
                    try:
                        form.BeginInvoke(Action(form.Close))
                    except Exception:
                        pass
                    return
                else:
                    emit({"id": req_id, "ok": False, "error": f"Unsupported action: {action}"})
            except Exception as exc:
                emit({"id": req_id, "ok": False, "error": str(exc)})
        # Parent closed stdin -> close cleanly
        try:
            if form.IsHandleCreated and not form.IsDisposed:
                form.BeginInvoke(Action(form.Close))
        except Exception:
            pass

    threading.Thread(target=stdin_loop, name="ar-live-browser-ipc", daemon=True).start()
    try:
        Application.Run(form)
    except Exception as exc:
        emit({"event": "error", "error": f"UI loop error: {exc}"})
        exit_box[0] = 1


# Per-user python.org installs tried first, in this order (the WebView2 host's tested versions); others follow,
# newest first.
_PREFERRED_WINDOWS_PYTHONS = ("Python313", "Python312", "Python314")
# Shared Windows profiles that never hold a person's per-user Python install.
_SHARED_WINDOWS_PROFILES = frozenset({"public", "default", "default user", "all users", "defaultapppool"})


def _windows_user_dirs(users_root: Path) -> list[Path]:
    """Person profiles under users_root; the current Windows user's (USERPROFILE / USERNAME) first."""
    try:
        entries = list(users_root.iterdir())
    except OSError:
        return []
    found = []
    for item in entries:
        if item.name.lower() in _SHARED_WINDOWS_PROFILES:
            continue
        try:
            if not item.is_dir():
                continue
        except OSError:  # one unreadable (ACL-restricted) profile must not hide the others
            continue
        found.append(item)
    found.sort(key=lambda item: item.name.lower())
    wanted = []
    for name in (PureWindowsPath(os.environ.get("USERPROFILE", "")).name, os.environ.get("USERNAME", "")):
        if name and name.lower() not in wanted:
            wanted.append(name.lower())
    first = [item for name in wanted for item in found if item.name.lower() == name]
    return first + [item for item in found if item not in first]


def _python_install_rank(folder: Path) -> tuple[int, int, str]:
    if folder.name in _PREFERRED_WINDOWS_PYTHONS:
        return (0, _PREFERRED_WINDOWS_PYTHONS.index(folder.name), "")
    match = re.fullmatch(r"Python3(\d+)(.*)", folder.name)
    return (1, -int(match.group(1)) if match else 0, folder.name)


def _find_windows_python() -> str | None:
    """Find a Windows Python interpreter capable of hosting WebView2."""
    env_py = os.environ.get("AR_WINDOWS_PYTHON")
    if env_py and Path(env_py).is_file():
        return env_py
    if os.name == "nt":
        return sys.executable
    return _find_profile_python(Path("/mnt/c/Users"))


def _find_profile_python(users_root: Path) -> str | None:
    """Inside WSL: a per-user python.org install in a Windows profile under users_root (/mnt/c/Users)."""
    for user_dir in _windows_user_dirs(users_root):
        try:
            installs = sorted((user_dir / "AppData/Local/Programs/Python").glob("Python3*"), key=_python_install_rank)
        except OSError:
            continue
        for folder in installs:
            exe = folder / "python.exe"
            try:
                if exe.is_file():
                    return str(exe)
            except OSError:
                continue
    return None


def _windows_script_path() -> str:
    here = Path(__file__).resolve()
    if os.name == "nt":
        return str(here)
    distro = os.environ.get("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    return f"\\\\wsl.localhost\\{distro}" + str(here).replace("/", "\\")


def _wsl_mnt_to_windows(path_text: str) -> str:
    """Convert a POSIX /mnt/<drive>/... path to <DRIVE>:\\... for Windows hosts."""
    text = path_text.strip()
    if text.startswith("/mnt/") and len(text) >= 6 and text[5].isalpha() and (len(text) == 6 or text[6] == "/"):
        drive = text[5].upper()
        rest = text[7:].replace("/", "\\") if len(text) > 6 else ""
        return f"{drive}:\\{rest}" if rest else f"{drive}:\\"
    return text


def _default_profile_dir(*, mnt_root: Path = Path("/mnt")) -> str:
    configured = os.environ.get("AR_LIVE_BROWSER_PROFILE_DIR")
    if configured:
        return configured
    # Keep profile on the portable installation drive (never C:)
    if os.name == "nt":
        base = Path(__file__).resolve().parents[2]
        return str(base / "storage" / "live-browser-profile")
    # Inside WSL, derive from explicit portable root if configured, else any
    # mounted non-C portable drive hosting AgentRocko/storage, else WSL state.
    portable_root = (
        os.environ.get("AR_PORTABLE_ROOT")
        or os.environ.get("AGENT_ROCKO_PORTABLE_ROOT")
        or ""
    ).strip()
    if portable_root:
        win_root = _wsl_mnt_to_windows(portable_root).rstrip("\\/")
        return f"{win_root}\\storage\\live-browser-profile"
    try:
        mounts = sorted(mnt_root.iterdir(), key=lambda p: p.name.casefold())
    except OSError:
        mounts = []
    for entry in mounts:
        drive = entry.name.casefold()
        if len(drive) != 1 or not drive.isalpha() or drive == "c":
            continue
        try:
            if (entry / "AgentRocko" / "storage").is_dir():
                return f"{drive.upper()}:\\AgentRocko\\storage\\live-browser-profile"
        except OSError:
            continue
    distro = os.environ.get("WSL_DISTRO_NAME", "linbox-Agent_Rocko")
    return f"\\\\wsl.localhost\\{distro}\\var\\lib\\agent-rocko\\live-browser-profile"


class WindowsLiveBrowserController:
    """Manages one isolated, user-visible Windows Edge WebView2 browser window."""

    def __init__(
        self,
        *,
        windows_python: str | None = None,
        profile_dir: str | None = None,
        control_ports: tuple[int, ...] | list[int] = (),
    ) -> None:
        self._python = windows_python or _find_windows_python()
        self._profile_dir = profile_dir or _default_profile_dir()
        self._control_ports = tuple(
            int(p)
            for p in control_ports
            if isinstance(p, int) and not isinstance(p, bool) and 1 <= p <= 65535
        )
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._stdout_lines: SimpleQueue[str] = SimpleQueue()
        self._seq = 0

    def available(self) -> bool:
        return bool(self._python and Path(self._python).is_file())

    def _ensure_started(self, initial_url: str | None = None) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self.available():
            raise RuntimeError("Windows Live Browser requires a Windows Python WebView2 host")
        cmd = [
            self._python,
            _windows_script_path(),
            "--host",
            "--profile-dir",
            self._profile_dir,
        ]
        for blocked_port in sorted(_blocked_loopback_ports(self._control_ports)):
            cmd.extend(["--control-port", str(blocked_port)])
        if initial_url:
            cmd.extend(["--url", initial_url])
        from .local_media_client import _wsl_interop_env
        self._proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_wsl_interop_env(),
            text=True,
            bufsize=1,
        )
        stdout = self._proc.stdout
        assert stdout is not None
        lines: SimpleQueue[str] = SimpleQueue()
        self._stdout_lines = lines

        def read_stdout() -> None:
            try:
                with stdout:
                    for line in iter(stdout.readline, ""):
                        lines.put(line)
            except (OSError, UnicodeError):
                pass
            finally:
                lines.put("")

        # Wait briefly for ready event
        deadline = time.monotonic() + 20.0
        threading.Thread(target=read_stdout, name="ar-live-browser-stdout", daemon=True).start()
        while True:
            line = self._read_host_line(deadline)
            if line is None:
                break
            if not line:
                self._terminate_proc()
                raise RuntimeError("Windows Live Browser host exited before ready")
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("event") == "ready":
                return
            if ev.get("event") == "error":
                err_msg = str(ev.get("error") or "WebView2 failed to initialize")
                self._terminate_proc()
                raise RuntimeError(err_msg)
        self._terminate_proc()
        raise TimeoutError("Windows Live Browser did not become ready within 20 seconds")

    def _terminate_proc(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        finally:
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def _read_host_line(self, deadline: float) -> str | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            line = self._stdout_lines.get(timeout=remaining)
        except Empty:
            return None
        if not line:
            # Keep EOF visible to subsequent commands on the same host.
            self._stdout_lines.put(line)
        return line

    def _call(self, payload: dict) -> dict:
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        self._seq += 1
        req_id = f"req-{self._seq}"
        self._proc.stdin.write(json.dumps({"id": req_id, **payload}) + "\n")
        self._proc.stdin.flush()
        deadline = time.monotonic() + 25.0
        while True:
            line = self._read_host_line(deadline)
            if line is None:
                break
            if not line:
                raise RuntimeError("Windows Live Browser closed unexpectedly")
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == req_id:
                if not msg.get("ok"):
                    raise RuntimeError(str(msg.get("error") or "Live browser action failed"))
                return msg.get("result") or {}
        raise TimeoutError("Windows Live Browser command timed out")

    def open_url(self, url: str) -> dict:
        validated = validate_live_browser_url(url, control_ports=self._control_ports)
        with self._lock:
            self._ensure_started()
            result = self._call({"action": "navigate", "url": validated})
            return {"mode": "windows_webview2", "open": True, **result}

    def status(self) -> dict:
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            if not running:
                return {"available": self.available(), "mode": "windows_webview2", "open": False}
            try:
                info = self._call({"action": "status"})
                return {"available": True, "mode": "windows_webview2", "open": True, **info}
            except Exception:
                return {"available": self.available(), "mode": "windows_webview2", "open": False}

    def capture_png_bytes(self) -> tuple[bytes, str, str]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                raise RuntimeError("Live browser is not open")
            res = self._call({"action": "screenshot"})
            raw = base64.b64decode(str(res.get("png_base64") or ""), validate=True)
            if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("Live browser screenshot returned invalid PNG bytes")
            return raw, str(res.get("url") or ""), str(res.get("title") or "")

    def close(self) -> dict:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self._proc = None
                return {"closed": True, "clean": True}
            try:
                self._call({"action": "close"})
            except Exception:
                pass
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            finally:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
                self._proc = None
            return {"closed": True, "clean": True}

    def stop(self) -> dict:
        return self.close()


def main(argv: list[str] | None = None) -> int:
    global _BLOCKED_LOOPBACK_PORTS
    parser = argparse.ArgumentParser(description="Agent Rocko Windows Live Browser (Edge WebView2)")
    parser.add_argument("--host", action="store_true", help="Run the interactive WinForms WebView2 host")
    parser.add_argument("--profile-dir", required=True, help="Persistent WebView2 profile directory")
    parser.add_argument("--url", default="", help="Initial http(s) URL to open")
    parser.add_argument("--title", default="Agent Rocko Browser", help="Window title")
    parser.add_argument("--control-port", action="append", type=int, default=[], help="Additional blocked loopback control port")
    args = parser.parse_args(argv)
    if not args.host:
        parser.error("--host is required")
    if args.control_port:
        _BLOCKED_LOOPBACK_PORTS = _blocked_loopback_ports(args.control_port)
    initial = validate_live_browser_url(args.url, control_ports=args.control_port) if args.url else None
    return _run_windows_host(Path(args.profile_dir), initial, args.title)


if __name__ == "__main__":
    raise SystemExit(main())
