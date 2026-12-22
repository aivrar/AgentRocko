"""Fixed official sign-in commands; raw provider output never leaves this process.

The existing governed runner owns this helper's process group and deadline. CLI
children remain in that group and the managed release lease spans their lifetime.
Only a validated sign-in link/code is published to the private local-UI mailbox.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

# Execute the helper adjacent to the running manager, including source launches.
# -I ignores ambient PYTHONPATH; the only added import root is this file's own
# package parent, never a caller-supplied directory or current working directory.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "agent_rocko"

from .bounded_json import read_bounded_json
from .claude_sdk_runtime import ClaudeSdkRuntimeStore, CodexSdkRuntimeStore
from .native_cli_runtime import NativeCliRuntimeStore, write_document

TRANSPORTS = ("codex_cli", "grok_cli", "claude_agent_sdk", "antigravity_cli")
_CODE_TRANSPORTS = frozenset({"claude_agent_sdk", "antigravity_cli"})
TERMINAL = frozenset({"completed", "failed", "cancelled", "timeout"})
MAX_OUTPUT = 65536
TIMEOUT_SECONDS = 600
AUTH_PATHS = {
    "codex_cli": {("auth.openai.com", "/codex/device")},
    "grok_cli": {("accounts.x.ai", "/oauth2/device")},
    "claude_agent_sdk": {("claude.com", "/cai/oauth/authorize"),
                         ("claude.ai", "/oauth/authorize")},
    "antigravity_cli": {("accounts.google.com", "/o/oauth2/auth")},
}
DEVICE_CODE = r"(?:[A-Z0-9]{4,6}-[A-Z0-9]{4,6}|[A-Z0-9]{8,12})"


def sign_in_url(transport, value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192:
        return None
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return None
    try:
        parsed = urlsplit(value)
        path = parsed.path if transport in _CODE_TRANSPORTS else parsed.path.removesuffix("/")
        if (parsed.scheme != "https" or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.fragment or (parsed.hostname, path) not in AUTH_PATHS[transport]):
            return None
    except (ValueError, KeyError):
        return None
    return value


def public_prompt(transport, output, *, allow_unterminated=True):
    """Extract only allowlisted URLs and bounded device codes."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    code_flow = transport in _CODE_TRANSPORTS
    at_end = allow_unterminated and not code_flow
    urls, codes = [], []
    for match in re.finditer(r"https://[^\s<>\"']+", text):
        if match.end() == len(text) and not at_end:
            continue
        candidate = sign_in_url(transport, match.group(0))
        if candidate is None:
            continue
        embedded = parse_qs(urlsplit(candidate).query).get("user_code", [""])[0] if not code_flow else ""
        if re.fullmatch(DEVICE_CODE, embedded):
            codes.append((match.start(), embedded))
        urls.append((candidate, embedded))
        if transport == "codex_cli":
            # The SDK prints the URL and code together on one line.
            code = re.match(rf"[ \t]+({DEVICE_CODE})(?![A-Za-z0-9-])", text[match.end():])
            if code and (at_end or match.end() + code.end() < len(text)):
                codes.append((match.end() + code.start(1), code[1]))
    if not urls:
        return {"sign_in_url": None, "device_code": None, "requires_code": False}
    if code_flow:
        return {"sign_in_url": urls[-1][0], "device_code": None, "requires_code": True}
    printed = r"(?<![A-Za-z0-9-])([A-Z0-9]{4,6}-[A-Z0-9]{4,6})(?![A-Za-z0-9-])"
    labelled = rf"(?i:\b(?:user |device |verification )?code\s*:\s*)({DEVICE_CODE})(?![A-Za-z0-9-])"
    for match in re.finditer(rf"{printed}|{labelled}", text):
        if at_end or match.end() < len(text):
            group = match.lastindex
            codes.append((match.start(group), match[group]))
    device = min(codes)[1] if codes else None
    url = next((candidate for candidate, embedded in urls if embedded == device), urls[0][0])
    return {"sign_in_url": url, "device_code": device, "requires_code": False}


def private_directory(path, boundary):
    path, boundary = Path(path).absolute(), Path(boundary).absolute()
    relative = path.relative_to(boundary)
    current = boundary
    for part in (None, *relative.parts):
        if part is not None:
            current = current / part
        if current.is_symlink():
            raise ValueError("Sign-in directory cannot be a link")
        current.mkdir(exist_ok=True, mode=0o700)
        if not current.is_dir():
            raise ValueError("Sign-in directory is unavailable")
    return path


def auth_environment(state_root, role, transport):
    root = private_directory(Path(state_root) / "harness/native-cli" / role, state_root)
    home = private_directory(root / "home", state_root)
    scratch = private_directory(root / "scratch", state_root)
    for name in (".config", ".cache", ".local/share", ".codex", ".grok/logs", ".gemini/antigravity-cli", ".gemini/config"):
        private_directory(home / name, state_root)
    claude_home = private_directory(Path(state_root) / "harness/native-cli/worker/home/.claude", state_root)
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home),
        "TMPDIR": str(scratch), "TMP": str(scratch), "TEMP": str(scratch),
        "XDG_CONFIG_HOME": str(home / ".config"), "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"), "CODEX_HOME": str(home / ".codex"),
        "GROK_HOME": str(home / ".grok"), "GROK_LOG_FILE": "/dev/null",
        "CLAUDE_CONFIG_DIR": str(claude_home), "GROK_NO_AUTO_UPDATE": "1",
        "GROK_DISABLE_AUTOUPDATER": "1", "DISABLE_AUTOUPDATER": "1",
        "AGY_CLI_DISABLE_AUTO_UPDATE": "1", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "1",
        "BROWSER": "/bin/false", "NO_COLOR": "1", "TERM": "dumb",
    }, home


@contextmanager
def official_command(state_root, transport):
    if transport == "codex_cli":
        sdk = CodexSdkRuntimeStore(state_root)
        if sdk.record() is not None:
            with sdk.execution() as (python, _):
                yield [str(python), "-I", str(Path(__file__).with_name("codex_sdk_worker.py")), "--login"]
            return
    if transport == "claude_agent_sdk":
        with ClaudeSdkRuntimeStore(state_root).execution() as (_, executable):
            yield [str(executable), "auth", "login"]
        return
    component = {
        "codex_cli": "cli.codex",
        "grok_cli": "cli.grok",
        "antigravity_cli": "cli.antigravity",
    }[transport]
    store = NativeCliRuntimeStore(state_root)
    with store.execution(component, "") as executable:
        if not executable:
            raise ValueError("Portable CLI is not installed")
        if transport == "codex_cli":
            yield [executable, "-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"]
        elif transport == "antigravity_cli":
            yield [executable, "acp", "--login"]
        else:
            yield [executable, "--no-auto-update", "login", "--device-auth"]


def run_login(command, environment, home, directory, transport, *, seconds=TIMEOUT_SECONDS, deadline_at_ms=None):
    status_path, input_path = directory / "status.json", directory / "code.json"
    process = None
    phase, prompt = "failed", public_prompt(transport, "")
    sent_code = False
    scan_tail = False
    try:
        if deadline_at_ms is not None:
            seconds = min(seconds, (deadline_at_ms - time.time_ns() // 1_000_000) / 1000)
            if seconds <= 0:
                phase = "timeout"
                return phase
        deadline = time.monotonic() + seconds
        # No new session: the governed parent's process group contains the CLI too.
        process = subprocess.Popen(command, cwd=home, env=environment, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False)
        os.set_blocking(process.stdout.fileno(), False)
        output = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            stdout_open = True
            while True:
                if time.monotonic() >= deadline:
                    phase = "timeout"
                    break
                if input_path.exists():
                    if transport not in _CODE_TRANSPORTS or sent_code or not prompt["requires_code"] or input_path.is_symlink():
                        raise ValueError("Unexpected sign-in code")
                    payload = read_bounded_json(input_path, max_bytes=8192)
                    input_path.unlink()
                    code = payload.get("code") if isinstance(payload, dict) and set(payload) == {"code"} else None
                    if not valid_code(code):
                        raise ValueError("Invalid sign-in code")
                    process.stdin.write((code + "\n").encode())
                    process.stdin.flush()
                    sent_code = True
                    prompt = {**prompt, "requires_code": False}
                    write_document(status_path, {"phase": "running", **prompt})
                    del code, payload
                if stdout_open:
                    if selector.select(0.1):
                        chunk = os.read(process.stdout.fileno(), 4096)
                        if not chunk:
                            unregister = getattr(selector, "unregister", None)
                            if unregister is not None:
                                unregister(process.stdout)
                            stdout_open = False
                    else:
                        chunk = b""
                else:
                    chunk = b""
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(0.1, remaining))
                if chunk:
                    output.extend(chunk)
                    if len(output) > MAX_OUTPUT:
                        raise ValueError("Sign-in output exceeded its limit")
                if chunk or scan_tail:
                    current = public_prompt(transport, output.decode("utf-8", "replace"), allow_unterminated=not chunk)
                    # Wait for a pause before treating the end of a pipe read as the end of a URL.
                    scan_tail = bool(chunk) and transport not in _CODE_TRANSPORTS
                    if sent_code:
                        current["requires_code"] = False
                    if prompt["device_code"] is not None:
                        current["device_code"] = prompt["device_code"]
                    if current != prompt:
                        prompt = current
                        write_document(status_path, {"phase": "waiting" if not sent_code else "running", **prompt})
                if process.poll() is not None:
                    phase = "completed" if process.returncode == 0 else "failed"
                    break
    finally:
        if process is not None:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
            process.wait(timeout=3)
            process.stdin.close()
            process.stdout.close()
        input_path.unlink(missing_ok=True)
        write_document(status_path, {"phase": phase, "sign_in_url": None,
                                    "device_code": None, "requires_code": False})
    return phase


def valid_code(value):
    return (isinstance(value, str) and 1 <= len(value) <= 4096
            and value == value.strip() and all(32 < ord(c) < 127 for c in value))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-root", required=True)
    parser.add_argument("--session-root", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--transport", choices=TRANSPORTS, required=True)
    parser.add_argument("--role", choices=("worker", "reviewer"), required=True)
    parser.add_argument("--deadline-at-ms", type=int, required=True)
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"cli-auth-[0-9a-f]{32}", args.job_id):
            return 2
        directory = private_directory(Path(args.session_root) / args.job_id, args.session_root)
        environment, home = auth_environment(Path(args.state_root), args.role, args.transport)
        with official_command(Path(args.state_root), args.transport) as command:
            phase = run_login(command, environment, home, directory, args.transport, deadline_at_ms=args.deadline_at_ms)
        return 0 if phase == "completed" else 1
    except Exception:
        # Never print a provider exception: it may contain a URL, code or token.
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
