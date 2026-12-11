"""Bounded, unauthenticated CLI-advertised model metadata, never inference."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

CATALOG_TIMEOUT_SECONDS = 15
MAX_CATALOG_BYTES = 512 * 1024
MAX_FRAME_BYTES = 128 * 1024
MAX_MODELS = 128
MAX_PAGES = 8
PAGE_SIZE = 16
_FIELDS = {"model", "display_name", "reasoning_efforts", "default_reasoning_effort", "input_modalities"}


def _text(value: object, field: str, maximum: int) -> str:
    if (not isinstance(value, str) or not value or value != value.strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ValueError(f"CLI model catalog has invalid {field}")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise ValueError(f"CLI model catalog has invalid {field}") from None
    if size > maximum:
        raise ValueError(f"CLI model catalog {field} exceeds its byte bound")
    return value


def _strings(value: object, field: str, maximum: int) -> list[str]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError(f"CLI model catalog has invalid {field}")
    result = [_text(item, field, 64) for item in value]
    if len(set(result)) != len(result):
        raise ValueError(f"CLI model catalog has duplicate {field}")
    return result


def validate_catalog_rows(rows: object) -> list[dict]:
    """Validate and copy normalized cache rows with the same transport bounds."""
    if not isinstance(rows, list) or len(rows) > MAX_MODELS:
        raise ValueError("CLI model catalog exceeds its model bound or is not a list")
    result: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict) or not _FIELDS.issubset(row):
            raise ValueError("CLI model catalog row lacks required fields")
        normalized = {
            "model": _text(row["model"], "model", 256),
            "display_name": _text(row["display_name"], "display name", 256),
            "reasoning_efforts": _strings(row["reasoning_efforts"], "reasoning efforts", 16),
            "default_reasoning_effort": _text(row["default_reasoning_effort"], "default reasoning effort", 64),
            "input_modalities": _strings(row["input_modalities"], "input modalities", 16),
        }
        for key in ("tier", "purpose", "resolved_model"):
            if key in row:
                normalized[key] = _text(row[key], key, 256)
        for key in ("is_default", "recommended"):
            if key in row:
                if type(row[key]) is not bool:
                    raise ValueError(f"CLI catalog {key} must be boolean")
                normalized[key] = row[key]
        if "reasoning_supported" in row:
            if type(row["reasoning_supported"]) is not bool:
                raise ValueError("CLI model catalog has invalid reasoning support")
            normalized["reasoning_supported"] = row["reasoning_supported"]
        if normalized["default_reasoning_effort"] not in normalized["reasoning_efforts"]:
            raise ValueError("CLI model catalog default reasoning effort is not advertised")
        previous = result.get(normalized["model"])
        if previous is not None and previous != normalized:
            raise ValueError("CLI model catalog has conflicting duplicate models")
        result[normalized["model"]] = normalized
    return list(result.values())


def _normalize(rows: list[dict]) -> list[dict]:
    normalized = []
    ids: dict[str, str] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("CLI model catalog has an invalid provider row")
        identity = _text(row.get("id"), "id", 256)
        model = _text(row.get("model"), "model", 256)
        if identity in ids and ids[identity] != model:
            raise ValueError("CLI model catalog has conflicting provider IDs")
        ids[identity] = model
        if row.get("hidden") is not False:
            raise ValueError("CLI model catalog returned a hidden or invalid model")
        efforts = row.get("supportedReasoningEfforts")
        if not isinstance(efforts, list) or len(efforts) > 16 or any(not isinstance(item, dict) for item in efforts):
            raise ValueError("CLI model catalog has invalid reasoning efforts")
        normalized.append({
            "model": model,
            **{target: row[source] for source, target in (("isDefault", "is_default"), ("tier", "tier"),
                ("purpose", "purpose"), ("recommended", "recommended")) if isinstance(row.get(source), str if target in {"purpose", "tier"} else bool)},
            "display_name": row.get("displayName"),
            "reasoning_efforts": [item.get("reasoningEffort") for item in efforts],
            "default_reasoning_effort": row.get("defaultReasoningEffort"),
            "input_modalities": row.get("inputModalities", []),
        })
    return validate_catalog_rows(normalized)


def _check_system_configuration() -> None:
    # Do not try to override enterprise requirements, MCP/hooks, or auth policy.
    if sys.platform == "linux":
        system = Path("/etc/codex")
    elif sys.platform == "win32":
        program_data = os.environ.get("ProgramData")
        if not program_data or not Path(program_data).is_absolute():
            raise ValueError("CLI model discovery cannot locate system configuration")
        system = Path(program_data) / "OpenAI/Codex"
    else:
        raise ValueError("CLI model discovery configuration isolation is not qualified on this platform")
    if system.exists() or system.is_symlink():
        raise ValueError("CLI model discovery refuses machine-wide Codex configuration")


def _environment(root: Path, *, auth_home: Path | None = None) -> tuple[dict[str, str], Path]:
    cwd, temporary = root / "cwd", root / "tmp"
    for directory in (cwd, temporary, root / "appdata", root / "localappdata"):
        directory.mkdir(mode=0o700)
    if auth_home is not None:
        home = Path(auth_home).resolve(strict=True)
        codex = home / ".codex"
        if codex.is_symlink() or not codex.is_dir():
            raise ValueError("CLI model discovery Codex auth home is missing or unsafe")
    else:
        home = root / "home"
        codex = home / ".codex"
        home.mkdir(mode=0o700)
        codex.mkdir(mode=0o700)
        (codex / "config.toml").write_text(
            'cli_auth_credentials_store = "file"\nproject_root_markers = []\n[analytics]\nenabled = false\n',
            encoding="utf-8")
    # Deliberately exclude all ambient auth, provider, proxy and plugin settings.
    environment = {"HOME": str(home), "USERPROFILE": str(home), "CODEX_HOME": str(codex),
                   "APPDATA": str(root / "appdata"), "LOCALAPPDATA": str(root / "localappdata"),
                   "TEMP": str(temporary), "TMP": str(temporary), "NO_COLOR": "1"}
    if os.name == "nt":
        environment.update({key: os.environ[key] for key in ("SystemRoot", "WINDIR", "ProgramData") if key in os.environ})
        environment["PATH"] = str(Path(os.environ["SystemRoot"]) / "System32")
    else:
        environment["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    return environment, cwd


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("CLI model catalog has duplicate JSON fields")
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError("CLI model catalog has non-finite JSON numbers")


def probe_codex_models(executable: Path, work: Path, *, auth_home: Path | None = None) -> list[dict]:
    """Query metadata inside the caller's owned process group/cgroup.

    No separate session/group is created: stopping the updater also stops this
    probe. Discovery starts no conversation, tools, login or inference. Cached
    results are CLI advertisements, not account entitlement or model fitness.
    """
    _check_system_configuration()
    executable = executable.resolve(strict=True)
    work = work.resolve(strict=True)
    deadline = time.monotonic() + CATALOG_TIMEOUT_SECONDS
    with tempfile.TemporaryDirectory(prefix="catalog-", dir=work) as directory:
        root = Path(directory)
        environment, cwd = _environment(root, auth_home=auth_home)
        with (root / "stdout").open("wb") as output, (root / "stderr").open("wb") as errors:
            process = subprocess.Popen(
                [str(executable), "app-server", "--stdio", "--strict-config"],
                cwd=cwd, env=environment, stdin=subprocess.PIPE, stdout=output, stderr=errors,
                shell=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                with (root / "stdout").open("rb") as reader:
                    pending = bytearray()
                    written_bytes = 0

                    def check_bound():
                        if time.monotonic() >= deadline:
                            raise RuntimeError("CLI model discovery exceeded its deadline")
                        if os.fstat(output.fileno()).st_size + os.fstat(errors.fileno()).st_size > MAX_CATALOG_BYTES:
                            raise RuntimeError("CLI model discovery exceeded its output bound")

                    def send(packet):
                        nonlocal written_bytes
                        check_bound()
                        # All fixed requests combined are below a pipe buffer;
                        # no model text or arbitrary server reply is written.
                        payload = json.dumps(packet, separators=(",", ":")).encode("utf-8") + b"\n"
                        written_bytes += len(payload)
                        if written_bytes > 4096:
                            raise ValueError("CLI model discovery exceeded its request byte bound")
                        process.stdin.write(payload)
                        process.stdin.flush()

                    def response(expected_id):
                        while True:
                            check_bound()
                            if b"\n" in pending:
                                line, _, tail = pending.partition(b"\n")
                                pending[:] = tail
                                if len(line) > MAX_FRAME_BYTES:
                                    raise ValueError("CLI model discovery frame exceeds its byte bound")
                                if not line.strip():
                                    continue
                                try:
                                    packet = json.loads(line.decode("utf-8"), object_pairs_hook=_object, parse_constant=_nonfinite)
                                except (UnicodeError, ValueError, RecursionError):
                                    raise ValueError("CLI model discovery returned invalid JSON") from None
                                if not isinstance(packet, dict):
                                    raise ValueError("CLI model discovery returned a non-object frame")
                                if "method" in packet:
                                    if "id" in packet:
                                        raise ValueError("CLI model discovery refuses server-initiated requests")
                                    _text(packet["method"], "notification method", 256)
                                    continue
                                if type(packet.get("id")) is not int or packet["id"] != expected_id:
                                    raise ValueError("CLI model discovery returned an unexpected response ID")
                                if "error" in packet:
                                    raise ValueError("CLI model discovery server refused the metadata request")
                                if not isinstance(packet.get("result"), dict):
                                    raise ValueError("CLI model discovery returned an invalid result")
                                return packet["result"]
                            if len(pending) > MAX_FRAME_BYTES:
                                raise ValueError("CLI model discovery frame exceeds its byte bound")
                            chunk = reader.read(8192)
                            if chunk:
                                pending.extend(chunk)
                                continue
                            if process.poll() is not None:
                                # A final write can race the prior empty read.
                                chunk = reader.read(8192)
                                if chunk:
                                    pending.extend(chunk)
                                    continue
                                if expected_id is None and not pending:
                                    return None
                                raise RuntimeError("CLI model discovery exited before completing its response")
                            time.sleep(min(0.02, max(0, deadline - time.monotonic())))

                    send({"id": 1, "method": "initialize", "params": {
                        "clientInfo": {"name": "agent-rocko-catalog", "version": "1.0.0"},
                        "capabilities": {"experimentalApi": False, "explicitGatewayOauth": True}}})
                    initialized = response(1)
                    server_home = _text(initialized.get("codexHome"), "Codex home", 4096)
                    if Path(server_home).resolve() != Path(environment["CODEX_HOME"]).resolve():
                        raise ValueError("CLI model discovery used an unexpected Codex home")
                    send({"method": "initialized", "params": {}})
                    cursor = None
                    cursors = set()
                    rows = []
                    for page in range(MAX_PAGES):
                        params = {"includeHidden": False, "limit": PAGE_SIZE}
                        if cursor is not None:
                            params["cursor"] = cursor
                        send({"id": page + 2, "method": "model/list", "params": params})
                        value = response(page + 2)
                        received = value.get("data")
                        if not isinstance(received, list) or len(received) > PAGE_SIZE:
                            raise ValueError("CLI model discovery returned an invalid model page")
                        rows.extend(received)
                        if len(rows) > MAX_MODELS:
                            raise ValueError("CLI model discovery exceeded its model bound")
                        cursor = value.get("nextCursor")
                        if cursor is None:
                            break
                        cursor = _text(cursor, "pagination cursor", 256)
                        if not received or cursor in cursors:
                            raise ValueError("CLI model discovery returned an empty or repeated page")
                        cursors.add(cursor)
                    else:
                        raise ValueError("CLI model discovery exceeded its page bound")
                    result = _normalize(rows)
                    process.stdin.close()
                    # Validate all trailing frames; only notifications may follow
                    # the final response, and an incomplete final frame fails.
                    response(None)
                    check_bound()
                    if process.returncode != 0:
                        raise RuntimeError("CLI model discovery did not exit cleanly")
                    return result
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                if process.stdin is not None:
                    process.stdin.close()
