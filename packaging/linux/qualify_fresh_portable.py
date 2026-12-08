"""Qualify a freshly exported Agent Rocko rootfs after relocated WSL import.

This is an external qualification harness.  It runs with the imported distro's
direct system Python and launches the start/stop scripts installed in that
rootfs.  It deliberately does not import or run a donor distro.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


PROCESS_MARKERS = (
    "agent_rocko.cli serve",
    "agent_rocko.tts_engine_server",
    "agent_rocko.minimax_music3_worker",
)
# Account runtimes offered by the immutable optional-component catalog. cli.antigravity is offered by Runtime
# updates only; a catalog row for it needs a new image.
CATALOG_ACCOUNT_OFFERS = frozenset({"cli.codex", "cli.grok", "cli.claude"})
LEGACY_LOOPBACK_REQUEST_HEADER = "X-Agent-Rocko-Legacy-Request"
REMOTE_SCOPES = (
    "artifacts:read",
    "capabilities:read",
    "components:read",
    "contracts:read",
    "history:read",
    "implementation:read",
    "observability:read",
    "orchestrators:read",
    "resources:read",
    "system:read",
    "system:shutdown",
    "vme:projects",
    "vme:render",
    "vme:timeline",
)
REQUIRED_NATIVE_CAPABILITIES = frozenset(
    {
        "artifacts.content",
        "artifacts.read",
        "capabilities.discover",
        "components.read",
        "contracts.read",
        "history.read",
        "implementation.read",
        "observability.read",
        "orchestrators.read",
        "resources.read",
        "system.health",
        "system.shutdown",
        "vme.projects",
        "vme.render",
        "vme.timeline",
    }
)


def _request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
) -> tuple[int, bytes]:
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request_headers = dict(headers or {})
    if (
        method.upper() in {"POST", "PUT", "DELETE"}
        and not path.startswith("/api/v1/")
        and not path.startswith("/api/ui/")
    ):
        request_headers.setdefault(LEGACY_LOOPBACK_REQUEST_HEADER, "1")
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        endpoint + path,
        data=body,
        headers=request_headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _json_request(
    endpoint: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    status, raw = _request(endpoint, path, method=method, payload=payload)
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise RuntimeError(f"{path} returned a non-object JSON response")
    return status, value


def _issue_remote_token(environment: dict[str, str]) -> str:
    # The health check runs eight requests at once. Leave admission headroom
    # for a preceding response to finish its socket-level completion callback.
    command = [
        "/usr/local/bin/agent-rocko",
        "remote-client",
        "issue",
        "--credential-id",
        "portable.qualifier",
        "--principal-id",
        "portable-qualification",
        "--max-concurrent",
        "16",
    ]
    for scope in REMOTE_SCOPES:
        command.extend(("--scope", scope))
    result = subprocess.run(
        command,
        cwd="/",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "remote qualification credential issuance failed: " + result.stderr.strip()
        )
    value = json.loads(result.stdout)
    token = value.get("bearer_token") if isinstance(value, dict) else None
    if not isinstance(token, str) or not token.startswith("ar1.portable.qualifier."):
        raise RuntimeError("remote qualification token was malformed")
    return token


def _seed_artifact(state_root: Path) -> tuple[str, bytes]:
    from agent_rocko.product_artifacts import ProductArtifactStore

    content = (b"agent-rocko-portable-range-" * 100_000) + b"complete"
    manifest = ProductArtifactStore(state_root / "artifacts").put_bytes(
        content,
        media_type="application/octet-stream",
        producer="portable-qualification",
        metadata={"qualification": "fresh-portable-rootfs"},
    )
    return manifest.artifact_id, content


def _native_api_checks(
    endpoint: str,
    token: str,
    *,
    artifact_id: str,
    artifact_content: bytes,
    cache_root: Path,
) -> dict[str, Any]:
    from agent_rocko.reference_client import AgentRockoApiError, AgentRockoClient

    client = AgentRockoClient(token, base_url=endpoint, timeout_seconds=30)
    discovery = client.discover(include_unavailable=True)
    capabilities = {
        item["capability_id"]: item
        for item in discovery.get("capabilities", [])
        if isinstance(item, dict) and isinstance(item.get("capability_id"), str)
    }
    missing = sorted(REQUIRED_NATIVE_CAPABILITIES - capabilities.keys())
    if missing:
        raise RuntimeError(f"native capability discovery omitted: {missing}")
    unavailable_required = sorted(
        capability_id
        for capability_id in REQUIRED_NATIVE_CAPABILITIES
        if not capabilities[capability_id]["status"]["accepts_requests"]
    )
    if unavailable_required:
        raise RuntimeError(
            f"required native capabilities were unavailable: {unavailable_required}"
        )
    lean_optional = _assert_lean_optional_capabilities(capabilities)

    health = client.invoke("GET", "/api/v1/system/health")
    if (
        health.get("status") != "ready"
        or health.get("subsystems", {}).get("embedded_engines") != "disabled"
    ):
        raise RuntimeError("native health did not report lean ready state")
    first_run = client.invoke(
        "GET", "/api/v1/components", query={"action": "first_run"}
    )
    offers = first_run.get("offers")
    if (
        first_run.get("base_install") != "lean"
        or first_run.get("unselected_downloads_or_starts") is not False
        or not isinstance(offers, list)
        or not offers
        or any(
            item.get("selected_by_default") is not False
            or item.get("starts_automatically") is not False
            for item in offers
        )
    ):
        raise RuntimeError("first-run component projection was not strictly lean")

    manifest = client.contracts("manifest")
    openapi = client.contracts("openapi")
    artifact_schema = client.contracts("schema", schema_id="artifact-range.schema.json")
    if (
        manifest.get("api_version") != "v1"
        or openapi.get("openapi") != "3.1.0"
        or artifact_schema.get("schema", {}).get("title")
        != "Agent Rocko bounded artifact range"
    ):
        raise RuntimeError("generated native API contract package was inconsistent")
    contract_capability_ids = {
        capability_id
        for path_item in openapi.get("paths", {}).values()
        if isinstance(path_item, dict)
        for operation in path_item.values()
        if isinstance(operation, dict)
        for capability in (operation.get("x-agent-rocko-capability"),)
        if isinstance(capability, dict)
        for capability_id in (capability.get("capability_id"),)
        if isinstance(capability_id, str) and capability_id
    }
    if not contract_capability_ids:
        raise RuntimeError("generated native API contract exposed no capabilities")
    discovered_capability_ids = set(capabilities)
    if discovered_capability_ids != contract_capability_ids:
        raise RuntimeError(
            "live capability discovery differs from the installed OpenAPI contract: "
            f"missing={sorted(contract_capability_ids - discovered_capability_ids)}, "
            f"extra={sorted(discovered_capability_ids - contract_capability_ids)}"
        )

    resources = client.invoke("GET", "/api/v1/resources")
    observability = client.invoke("GET", "/api/v1/observability")
    if resources.get("content_included") is not False:
        raise RuntimeError("resource snapshot included unexpected content")
    if observability.get("schema_version") != 1:
        raise RuntimeError("observability snapshot was malformed")

    stream = client.collect_stream(
        "GET",
        "/api/v1/observability",
        query={"action": "events", "after_sequence": 0, "limit": 100},
    )
    if stream["terminal"].get("ok") is not True:
        raise RuntimeError("native SSE stream omitted its success receipt")

    download_root = cache_root / "qualification" / str(os.getpid())
    download_root.mkdir(parents=True, exist_ok=True)
    destination = download_root / "artifact.bin"
    destination.with_name(destination.name + ".part").write_bytes(
        artifact_content[:12345]
    )
    download = client.download_artifact(artifact_id, destination)
    if (
        download.resumed_from_bytes != 12345
        or download.ranges_downloaded < 1
        or destination.read_bytes() != artifact_content
    ):
        raise RuntimeError("resumable artifact transfer did not verify")

    try:
        client.invoke(
            "GET",
            f"/api/v1/artifacts/{artifact_id.replace(':', '%3A')}/content",
            query={"start": len(artifact_content) + 1, "end_exclusive": 1},
        )
    except AgentRockoApiError as exc:
        invalid_range_status = exc.status
    else:
        raise RuntimeError("invalid artifact range did not fail closed")

    try:
        AgentRockoClient("invalid-token", base_url=endpoint).discover()
    except AgentRockoApiError as exc:
        rejected_auth_status = exc.status
    else:
        raise RuntimeError("invalid remote credential was accepted")
    if rejected_auth_status != 401:
        raise RuntimeError("invalid remote credential returned the wrong status")

    def read_health(index: int) -> str:
        value = client.invoke(
            "GET",
            "/api/v1/system/health",
            request_id=f"portable-concurrent-health-{index}",
        )
        return str(value.get("status"))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        concurrent_health = list(executor.map(read_health, range(16)))
    if concurrent_health != ["ready"] * 16:
        raise RuntimeError("concurrent native health calls were inconsistent")

    return {
        "discovered_capabilities": len(capabilities),
        "contract_capabilities": len(contract_capability_ids),
        "capability_contract_match": True,
        "required_capabilities_ready": sorted(REQUIRED_NATIVE_CAPABILITIES),
        "lean_optional_capabilities": {
            capability_id: capabilities[capability_id]["status"]["lifecycle_state"]
            for capability_id in (
                "harness.chat",
                "models.inference",
                "tts.synthesize",
                "tts.transcribe",
            )
        },
        "tts_planning_only": lean_optional,
        "component_offers": len(offers),
        "account_runtime_offers": _account_offers(offers),
        "contract_schema_count": len(manifest.get("schemas", [])),
        "openapi_paths": len(openapi.get("paths", {})),
        "sse_events": len(stream["events"]),
        "sse_terminal_receipt": True,
        "artifact": download.as_dict(),
        "invalid_range_status": invalid_range_status,
        "invalid_auth_status": rejected_auth_status,
        "concurrent_health_requests": len(concurrent_health),
    }


def _account_offers(offers):
    from agent_rocko.native_cli_startup import ACCOUNT_SOURCES
    observed = {}
    for offer in offers:
        name = offer["id"]
        if name in ACCOUNT_SOURCES:
            target = offer["target"]
            if (offer["installed_status"] != "absent" or target["version"] is not None
                    or target["ref"] != "latest-stable" or target["source"] != ACCOUNT_SOURCES[name][1]
                    or target["update_policy"] != "explicit_check"):
                raise RuntimeError(f"Invalid fresh account runtime offer for {name}")
            observed[name] = target["source"]
    if observed.keys() != CATALOG_ACCOUNT_OFFERS:
        raise RuntimeError("Fresh startup must offer all three account runtimes")
    return observed


def _assert_lean_optional_capabilities(capabilities: dict[str, Any]) -> dict[str, Any]:
    """Planning is available without permitting synthesis/transcription effects."""
    for optional_id in ("harness.chat", "models.inference"):
        if capabilities.get(optional_id, {}).get("status", {}).get("accepts_requests") is not False:
            raise RuntimeError(f"lean startup unexpectedly enabled {optional_id}")
    expected = {
        "availability": "degraded", "lifecycle_state": "stopped",
        "confidence_grade": "qualified_with_limits",
    }
    observed = {}
    for name, accepts, partial in (("tts.synthesize", True, True), ("tts.transcribe", False, False)):
        status = capabilities.get(name, {}).get("status", {})
        if (any(status.get(key) != value for key, value in expected.items())
                or status.get("accepts_requests") is not accepts
                or status.get("partial") is not partial
                or status.get("instance_ids") != []):
            raise RuntimeError(f"lean startup did not report precise planning-only TTS status: {name}")
        observed[name] = dict(status)
    return observed


def _qualifier_source(expected_sha256: str | None) -> dict[str, str]:
    path = Path(__file__).resolve(strict=True)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if expected_sha256 is not None and (
        len(expected_sha256) != 64 or expected_sha256.lower() != digest
    ):
        raise RuntimeError("external Fresh qualifier differs from the approved SHA256")
    return {"kind": "external_fresh" if expected_sha256 is not None else "installed",
            "path": str(path), "sha256": digest}


def _listener_accepts(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _wait_ready(endpoint: str, process: subprocess.Popen[bytes]) -> bytes:
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(
                f"Agent Rocko exited during startup with {process.returncode}"
            )
        try:
            health_code, health = _json_request(endpoint, "/health")
            page_code, page = _request(endpoint, "/")
            if (
                health_code == 200
                and health.get("status") == "ready"
                and page_code == 200
            ):
                return page
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(0.1)
    raise RuntimeError("Agent Rocko unified ingress did not become ready")


def _shutdown(endpoint: str) -> dict[str, Any]:
    from agent_rocko.first_party_ui_probe import FirstPartyUiProbe

    return dict(FirstPartyUiProbe(endpoint).shutdown())


def _native_shutdown(endpoint: str, token: str) -> dict[str, Any]:
    from agent_rocko.reference_client import AgentRockoClient

    result = AgentRockoClient(token, base_url=endpoint).invoke(
        "POST",
        "/api/v1/system/shutdown",
        {"confirmation": "shutdown-agent-rocko"},
        request_id="portable-native-shutdown",
    )
    if result.get("clean") is not True and result.get("status") not in {
        "completed",
        "ready_to_close",
    }:
        raise RuntimeError(f"native Agent Rocko shutdown failed: {result}")
    return dict(result)


def _launch(
    start_script: Path,
    environment: dict[str, str],
    log_path: Path,
) -> tuple[subprocess.Popen[bytes], Any]:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_stream = log_path.open("wb")
    process = subprocess.Popen(
        [str(start_script)],
        cwd="/",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=log_stream,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    return process, log_stream


def _terminate(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        process.wait(timeout=10)
    except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            pass


def _run_stop(stop_script: Path, environment: dict[str, str]) -> None:
    result = subprocess.run(
        [str(stop_script)],
        cwd="/",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Agent Rocko stop.sh failed: "
            + result.stdout.decode("utf-8", errors="replace")
        )


def _owned_processes() -> list[dict[str, Any]]:
    result = subprocess.run(
        ["ps", "-eo", "pid=,args="],
        capture_output=True,
        text=True,
        check=True,
    )
    survivors: list[dict[str, Any]] = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        pid_text, _, command = line.partition(" ")
        if not pid_text.isdigit() or int(pid_text) == os.getpid():
            continue
        if any(marker in command for marker in PROCESS_MARKERS):
            survivors.append({"pid": int(pid_text), "command": command})
    return survivors


def _assert_clean(ports: tuple[int, ...]) -> list[dict[str, Any]]:
    open_ports = [port for port in ports if _listener_accepts(port)]
    survivors = _owned_processes()
    if open_ports or survivors:
        raise RuntimeError(
            f"Agent Rocko cleanup failed: open_ports={open_ports}, "
            f"survivors={survivors}"
        )
    return survivors


def _write_evidence(path: Path, evidence: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-distro", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--artifact-bytes", required=True, type=int)
    parser.add_argument("--core-profile-context", type=Path)
    parser.add_argument("--core-profile-context-sha256")
    parser.add_argument("--qualifier-sha256")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--state-root", type=Path, default=Path("/var/lib/agent-rocko"))
    parser.add_argument(
        "--cache-root", type=Path, default=Path("/var/cache/agent-rocko")
    )
    parser.add_argument("--run-root", type=Path, default=Path("/run/agent-rocko"))
    parser.add_argument("--log-root", type=Path, default=Path("/var/log/agent-rocko"))
    parser.add_argument("--ingress-port", type=int, default=10190)
    parser.add_argument("--tts-port", type=int, default=18190)
    parser.add_argument("--minimax-port", type=int, default=18291)
    args = parser.parse_args()
    qualifier_source = _qualifier_source(args.qualifier_sha256)

    started = time.monotonic()
    distro = os.environ.get("WSL_DISTRO_NAME", "")
    start_script = Path("/usr/local/share/agent-rocko/source/packaging/linux/start.sh")
    stop_script = Path("/usr/local/share/agent-rocko/source/packaging/linux/stop.sh")
    installed_contract = Path(
        "/usr/local/agent_rocko_contracts/product/vme-project-foundation.schema.json"
    )
    source_contract = Path(
        "/usr/local/share/agent-rocko/source/contracts/product/"
        "vme-project-foundation.schema.json"
    )
    evidence: dict[str, Any] = {
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-fresh-portable-rootfs",
        "qualifier_source": qualifier_source,
        "status": "running",
        "artifact": {
            "bytes": args.artifact_bytes,
            "sha256": args.artifact_sha256.upper(),
        },
        "wsl_distro": distro,
        "expected_wsl_distro": args.expected_distro,
        "public_ingress": f"127.0.0.1:{args.ingress_port}",
        "donor_runtime_used": False,
        "donor_port_used": False,
        "runtime_identity": {
            "actual": distro,
            "safety_guard_expected": args.expected_distro,
            "production_default": "linbox-Agent_Rocko",
            "guard_disabled": False,
        },
    }
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("VIRTUAL_ENV", None)
    core_profile = None
    if args.core_profile_context is not None or args.core_profile_context_sha256 is not None:
        if args.core_profile_context is None or args.core_profile_context_sha256 is None:
            raise RuntimeError("Fresh core profile requires both context and exact hash")
        from agent_rocko.portable_qualification_profile import (
            prepare_fresh_core_profile, read_fresh_core_profile,
        )
        inspected = read_fresh_core_profile(
            args.core_profile_context, args.core_profile_context_sha256,
            environment=environment, require_roots=False,
        )
        if inspected.build_id != "build-" + args.artifact_sha256.lower() or inspected.rootfs_bytes != args.artifact_bytes or inspected.distro != args.expected_distro:
            raise RuntimeError("Fresh core profile differs from the host-qualified candidate")
        # Defaults are production roots only for legacy unmarked profiles. Never
        # carry those roots into the mixed candidate's isolated core check.
        for name in ("state", "cache", "run", "log"):
            supplied = getattr(args, name + "_root")
            default = Path({"state": "/var/lib", "cache": "/var/cache", "run": "/run", "log": "/var/log"}[name]) / "agent-rocko"
            if supplied != default:
                raise RuntimeError("Fresh core profile owns its isolated roots; root overrides are forbidden")
        core_profile = prepare_fresh_core_profile(
            args.core_profile_context, args.core_profile_context_sha256, environment=environment,
        )
        for name, path in core_profile.roots().items():
            setattr(args, name + "_root", path)
        evidence["startup_profile"] = core_profile.evidence()
    environment.update(
        {
            "AR_STATE_ROOT": str(args.state_root),
            "AR_CACHE_ROOT": str(args.cache_root),
            "AR_RUN_ROOT": str(args.run_root),
            "AR_LOG_ROOT": str(args.log_root),
            "AR_DISTRO_NAME": args.expected_distro,
            "AR_PORT": str(args.ingress_port),
            "AR_TTS_INTERNAL_PORT": str(args.tts_port),
            "AR_MINIMAX_MUSIC_INTERNAL_PORT": str(args.minimax_port),
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
    )
    endpoint = f"http://127.0.0.1:{args.ingress_port}"
    ports = (args.ingress_port, args.tts_port, args.minimax_port)
    process: subprocess.Popen[bytes] | None = None
    log_stream: Any = None
    original_project: dict[str, Any] | None = None
    token = ""
    artifact_id = ""
    artifact_content = b""
    native_api: dict[str, Any] = {}
    try:
        if distro != args.expected_distro:
            raise RuntimeError(f"unexpected WSL distro: {distro!r}")
        if sys.version_info[:3] != (3, 14, 7):
            raise RuntimeError(f"unexpected Python: {sys.version}")
        if sys.executable != "/usr/local/bin/python3.14":
            raise RuntimeError(f"unexpected Python executable: {sys.executable}")
        if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
            raise RuntimeError("fresh portable qualification refuses a venv")
        if not all(
            path.is_file()
            for path in (start_script, stop_script, installed_contract, source_contract)
        ):
            raise RuntimeError("fresh rootfs omitted a required installed file")
        pip_check = subprocess.run(
            [sys.executable, "-m", "pip", "check"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        evidence["python"] = {
            "version": sys.version.split()[0],
            "executable": sys.executable,
            "prefix": sys.prefix,
            "base_prefix": sys.base_prefix,
            "venv": False,
            "pip_check": pip_check,
        }
        token = _issue_remote_token(environment)
        artifact_id, artifact_content = _seed_artifact(args.state_root)
        _assert_clean(ports)

        process, log_stream = _launch(
            start_script, environment, args.log_root / "fresh-portable-run-1.log"
        )
        _wait_ready(endpoint, process)
        native_api = _native_api_checks(
            endpoint,
            token,
            artifact_id=artifact_id,
            artifact_content=artifact_content,
            cache_root=args.cache_root,
        )
        product_code, product = _json_request(endpoint, "/api/product")
        schema_code, schema = _json_request(endpoint, "/api/project/schema")
        if product_code != 200 or product["product"]["ingress"]["port"] != 10190:
            raise RuntimeError("installed product manifest was not served on 10190")
        if (
            schema_code != 200
            or schema.get("schema") != "vme.project"
            or schema.get("version") != 1
            or schema.get("render_contract") != "vme.render-contract/2"
            or schema.get("full_timeline_semantics_qualified") is not True
        ):
            raise RuntimeError("installed VME foundation schema was incorrect")

        current_code, current = _json_request(endpoint, "/api/project/current")
        if current_code != 200:
            raise RuntimeError("current VME project was unavailable")
        original_project = dict(current["project"])
        project = dict(original_project)
        project["fresh_portable_qualification"] = args.artifact_sha256.upper()
        save_code, saved = _json_request(
            endpoint,
            "/api/project/current",
            method="POST",
            payload={
                "project": project,
                "expected_change_token": current["change_token"],
            },
        )
        if save_code != 200:
            raise RuntimeError("current VME project save failed")
        named_code, named = _json_request(
            endpoint,
            "/api/project/save",
            method="POST",
            payload={
                "name": "Fresh Portable Qualification",
                "expected_revision": 0,
                "project": project,
            },
        )
        if named_code != 200 or named.get("revision") != 1:
            raise RuntimeError("named VME project save failed")
        conflict_code, conflict = _json_request(
            endpoint,
            "/api/project/save",
            method="POST",
            payload={
                "name": "Fresh Portable Qualification",
                "expected_revision": 0,
                "project": project,
            },
        )
        if conflict_code != 409 or conflict.get("current_revision") != 1:
            raise RuntimeError("VME revision conflict did not fail closed")
        list_code, listing = _json_request(endpoint, "/api/project/files")
        public_payload = json.dumps(
            {"saved": saved, "named": named, "conflict": conflict, "list": listing}
        )
        if list_code != 200 or "/var/lib/" in public_payload or "path" in named:
            raise RuntimeError("VME project metadata exposed private storage")

        shutdown_one = _native_shutdown(endpoint, token)
        process.wait(timeout=30)
        if process.returncode != 0:
            raise RuntimeError(f"first start.sh exited with {process.returncode}")
        log_stream.close()
        log_stream = None
        process = None
        _run_stop(stop_script, environment)
        _assert_clean(ports)

        process, log_stream = _launch(
            start_script, environment, args.log_root / "fresh-portable-run-2.log"
        )
        _wait_ready(endpoint, process)
        from agent_rocko.reference_client import AgentRockoClient

        restarted_health = AgentRockoClient(token, base_url=endpoint).invoke(
            "GET",
            "/api/v1/system/health",
            request_id="portable-restarted-health",
        )
        if restarted_health.get("status") != "ready":
            raise RuntimeError("native credential or health did not survive restart")
        load_code, loaded = _json_request(
            endpoint,
            "/api/project/load",
            method="POST",
            payload={"name": "Fresh Portable Qualification"},
        )
        if (
            load_code != 200
            or loaded.get("revision") != 1
            or loaded["project"].get("fresh_portable_qualification")
            != args.artifact_sha256.upper()
        ):
            raise RuntimeError("VME project did not survive a real start.sh restart")
        delete_code, deleted = _json_request(
            endpoint,
            "/api/project/delete",
            method="POST",
            payload={
                "name": "Fresh Portable Qualification",
                "expected_revision": 1,
                "confirm": True,
            },
        )
        if delete_code != 200 or not deleted.get("deleted"):
            raise RuntimeError("guarded VME project deletion failed")
        latest_code, latest = _json_request(endpoint, "/api/project/current")
        restore_code, _restored = _json_request(
            endpoint,
            "/api/project/current",
            method="POST",
            payload={
                "project": original_project,
                "expected_change_token": latest["change_token"],
            },
        )
        if latest_code != 200 or restore_code != 200:
            raise RuntimeError("VME current-project cleanup failed")

        shutdown_two = _shutdown(endpoint)
        process.wait(timeout=30)
        if process.returncode != 0:
            raise RuntimeError(f"second start.sh exited with {process.returncode}")
        log_stream.close()
        log_stream = None
        process = None
        _run_stop(stop_script, environment)
        survivors = _assert_clean(ports)

        runtime_root = args.state_root / "component-updates/runtimes"
        if any(os.path.lexists(runtime_root / name) for name in (*native_api["account_runtime_offers"], "cli.codex-sdk")):
            raise RuntimeError("Fresh startup touched an account runtime installation")
        evidence.update(
            {
                "status": "passed",
                "account_runtime_offers": native_api["account_runtime_offers"],
                "installed_files": {
                    "start_script": str(start_script),
                    "stop_script": str(stop_script),
                    "installed_vme_contract": str(installed_contract),
                    "source_vme_contract": str(source_contract),
                },
                "ingress": {
                    "health": 200,
                    "product": product_code,
                    "vme_schema": schema_code,
                    "shutdown_first": shutdown_one,
                    "shutdown_second": shutdown_two,
                    "real_start_script_runs": 2,
                    "native_credential_restart_persistence": True,
                },
                "native_api": native_api,
                "vme": {
                    "schema": schema["schema"],
                    "version": schema["version"],
                    "render_contract": schema["render_contract"],
                    "full_timeline_semantics_qualified": True,
                    "current_cas": True,
                    "named_revision": 1,
                    "revision_conflict_status": conflict_code,
                    "restart_persistence": True,
                    "guarded_delete": True,
                    "private_paths_exposed": False,
                },
                "cleanup": {
                    "stop_script_idempotent": True,
                    "ports_checked": list(ports),
                    "open_ports": [],
                    "owned_process_survivors": survivors,
                },
                "qualification_boundaries": {
                    "source_profile": "qualified_separately",
                    "wheel_profile": "qualified_separately",
                    "fresh_rootfs_profile": "passed",
                    "relocation_profile": "qualified_separately",
                    "cpu_only": True,
                    "gpu_profiles": "deferred_busy_by_user_direction",
                    "local_model_loading": "deferred_by_user_direction",
                    "non_loopback_tls": "source_qualified_not_executed_in_rootfs",
                    "ui_implementation": True,
                    "component_activation": (
                        "deferred_until_independent_qualification"
                        if core_profile is not None else "legacy_unmarked_rootfs"
                    ),
                },
            }
        )
        return 0
    except Exception as exc:
        evidence["status"] = "failed"
        evidence["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        _terminate(process)
        if log_stream is not None:
            log_stream.close()
        try:
            _run_stop(stop_script, environment)
        except Exception as cleanup_exc:
            evidence["cleanup_error"] = f"{type(cleanup_exc).__name__}: {cleanup_exc}"
        evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
        _write_evidence(args.evidence, evidence)
        print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit(main())
