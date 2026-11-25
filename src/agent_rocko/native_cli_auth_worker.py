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

TRANSPORTS = ("codex_cli", "grok_cli", "claude_agent_sdk")
TERMINAL = frozenset({"completed", "failed", "cancelled", "timeout"})
MAX_OUTPUT = 65536
TIMEOUT_SECONDS = 600
AUTH_PATHS = {
    "codex_cli": {("auth.openai.com", "/codex/device")},
    "grok_cli": {("accounts.x.ai", "/oauth2/device")},
    "claude_agent_sdk": {("claude.com", "/cai/oauth/authorize"),
                         ("claude.ai", "/oauth/authorize")},
}


def sign_in_url(transport, value):
    if not isinstance(value, str) or not 1 <= len(value) <= 8192:
        return None
    if any(ord(c) <= 32 or ord(c) == 127 for c in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "https" or parsed.username is not None
                or parsed.password is not None or parsed.port not in (None, 443)
                or parsed.fragment or (parsed.hostname, parsed.path) not in AUTH_PATHS[transport]):
            return None
    except (ValueError, KeyError):
        return None
    return value


def public_prompt(transport, output):
    """Extract only terminated URLs: a partial pipe read cannot publish half a URL."""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    url = None
    for match in re.finditer(r"https://[^\s<>\"']+(?=[\s<>\"'])", text):
        candidate = sign_in_url(transport, match.group(0))
        if candidate is not None:
            url = candidate
    if url is None:
        return {"sign_in_url": None, "device_code": None, "requires_code": False}
    device = None
    if transport != "claude_agent_sdk":
        candidate = parse_qs(urlsplit(url).query).get("user_code", [None])[0]
        if candidate and re.fullmatch(r"[A-Z0-9]{4,6}-[A-Z0-9]{4,6}", candidate):
            device = candidate
        else:
            matches = re.findall(r"(?<![A-Za-z0-9])[A-Z0-9]{4,6}-[A-Z0-9]{4,6}(?![A-Za-z0-9])", text)
            device = matches[-1] if matches else None
    return {"sign_in_url": url, "device_code": device,
            "requires_code": transport == "claude_agent_sdk"}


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
    for name in (".config", ".cache", ".local/share", ".codex", ".grok/logs"):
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
    component = {"codex_cli": "cli.codex", "grok_cli": "cli.grok"}[transport]
    store = NativeCliRuntimeStore(state_root)
    with store.execution(component, "") as executable:
        if not executable:
            raise ValueError("Portable CLI is not installed")
        yield ([executable, "-c", 'cli_auth_credentials_store="file"', "login", "--device-auth"]
               if transport == "codex_cli" else [executable, "--no-auto-update", "login", "--device-auth"])


def run_login(command, environment, home, directory, transport, *, seconds=TIMEOUT_SECONDS):
    status_path, input_path = directory / "status.json", directory / "code.json"
    process = None
    phase, prompt = "failed", public_prompt(transport, "")
    sent_code = False
    try:
        # No new session: the governed parent's process group contains the CLI too.
        process = subprocess.Popen(command, cwd=home, env=environment, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False)
        os.set_blocking(process.stdout.fileno(), False)
        output = bytearray()
        deadline = time.monotonic() + seconds
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                if time.monotonic() >= deadline:
                    phase = "timeout"
                    break
                if input_path.exists():
                    if transport != "claude_agent_sdk" or sent_code or not prompt["requires_code"] or input_path.is_symlink():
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
                ready = selector.select(0.1)
                if ready:
                    chunk = os.read(process.stdout.fileno(), 4096)
                    if chunk:
                        output.extend(chunk)
                        if len(output) > MAX_OUTPUT:
                            raise ValueError("Sign-in output exceeded its limit")
                        current = public_prompt(transport, output.decode("utf-8", "replace"))
                        if sent_code:
                            current["requires_code"] = False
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
    args = parser.parse_args()
    try:
        if not re.fullmatch(r"cli-auth-[0-9a-f]{32}", args.job_id):
            return 2
        directory = private_directory(Path(args.session_root) / args.job_id, args.session_root)
        environment, home = auth_environment(Path(args.state_root), args.role, args.transport)
        with official_command(Path(args.state_root), args.transport) as command:
            phase = run_login(command, environment, home, directory, args.transport)
        return 0 if phase == "completed" else 1
    except Exception:
        # Never print a provider exception: it may contain a URL, code or token.
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
