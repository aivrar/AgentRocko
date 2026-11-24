"""Qualify real Codex acquisition/install/probes without login or inference."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import tempfile
from pathlib import Path

from agent_rocko.harness_bootstrap import global_resource_broker_from_environment
from agent_rocko.native_component_product import NativeComponentProductService
from agent_rocko.product_resource_policy import (
    ProductHostCapacity,
    build_default_product_resource_configuration,
)
from agent_rocko.qualified_native_component import (
    resolve_qualified_native_component_lock,
)


COMPONENT_ID = "cli.codex"
OPERATION_ID = "qualification-native-codex-install"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def qualify(output_path: Path) -> dict[str, object]:
    output_path = output_path.resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    _lock_path, lock = resolve_qualified_native_component_lock(
        "config/product/component-locks/cli.codex-linux-x86_64.json"
    )
    with tempfile.TemporaryDirectory(prefix="agent-rocko-native-product-") as raw:
        root = Path(raw)
        state_root = root / "state"
        cache_root = root / "cache"
        log_root = root / "logs"
        install_root = root / "components"
        configuration_path = root / "global-resources.json"
        configuration = build_default_product_resource_configuration(
            ProductHostCapacity(4_000, 8 * 1024**3, 64)
        )
        configuration_path.write_bytes(configuration.to_json() + b"\n")
        environment = {
            "AR_ENABLE_GLOBAL_RESOURCE_BROKER": "1",
            "AR_GLOBAL_RESOURCE_CONFIG": str(configuration_path),
            "AR_GLOBAL_RESOURCE_DATABASE": str(
                state_root / "resources/global.sqlite3"
            ),
            "AR_STATE_ROOT": str(state_root),
            "AR_CACHE_ROOT": str(cache_root),
            "AR_LOG_ROOT": str(log_root),
            "AR_COMPONENT_ROOT": str(install_root),
        }
        previous = {name: os.environ.get(name) for name in environment}
        os.environ.update(environment)
        try:
            service = NativeComponentProductService.from_environment()
            bundle = service.plan(COMPONENT_ID)
            receipt = service.install(
                COMPONENT_ID,
                bundle,
                confirmed=True,
                operation_id=OPERATION_ID,
                timeout_seconds=600,
            )
            broker = global_resource_broker_from_environment()
            integrity = broker.broker.integrity_check()
            activities = broker.broker.activity_bindings(active_only=False)
            processes = broker.broker.process_bindings(active_only=False)
            installed = install_root / "components/cli.codex/bin/codex"
            process_logs = sorted((log_root / "components/processes").glob("*.log"))
            expected_output = lock.probe_expected_stdout_utf8.encode("utf-8")
            operation_events = service.operation_log.tail(limit=1_000)
            state = service.state_authority.load()
            qualified = (
                receipt.status == "installed"
                and receipt.qualified_lock_sha256 == lock.lock_sha256
                and installed.is_file()
                and installed.stat().st_size == lock.payloads[0].bytes
                and _sha256(installed) == lock.payloads[0].sha256
                and len(process_logs) == 3
                and all(path.read_bytes() == expected_output for path in process_logs)
                and len(processes) == 3
                and all(item.status == "stopped" for item in processes)
                and len(activities) == 1
                and activities[0].activity_kind == "download_job"
                and activities[0].status == "stopped"
                and integrity["active_count"] == 0
                and integrity["cleanup_required_count"] == 0
                and state["components"][COMPONENT_ID]["installed_version"]
                == lock.target_version
            )
            report: dict[str, object] = {
                "schema_version": 1,
                "qualification": "h6_real_native_component_product_path",
                "qualified": qualified,
                "component_id": COMPONENT_ID,
                "target_version": lock.target_version,
                "target_ref": lock.target_ref,
                "qualified_lock_sha256": lock.lock_sha256,
                "artifact_bytes": lock.artifact_bytes,
                "artifact_sha256": lock.artifact_sha256,
                "payload_bytes": lock.payloads[0].bytes,
                "payload_sha256": lock.payloads[0].sha256,
                "installation_receipt": receipt.as_dict(),
                "resource_integrity": integrity,
                "resource_event_types": [
                    event["event_type"] for event in broker.broker.events(limit=100)
                ],
                "download_activity_count": len(activities),
                "probe_process_count": len(processes),
                "probe_output_sha256": hashlib.sha256(expected_output).hexdigest(),
                "operation_event_types": [
                    event["event_type"] for event in operation_events
                ],
                "python": platform.python_version(),
                "platform": platform.platform(),
                "architecture": platform.machine(),
                "login_performed": False,
                "inference_performed": False,
                "model_loaded": False,
                "gpu_used": False,
                "temporary_product_tree_removed_after_report": True,
            }
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    temporary = output_path.with_name(f".{output_path.name}.tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, output_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = qualify(args.output)
    print(
        json.dumps(
            {
                "qualified": report["qualified"],
                "component_id": report["component_id"],
                "target_version": report["target_version"],
                "probe_process_count": report["probe_process_count"],
            },
            sort_keys=True,
        )
    )
    return 0 if report["qualified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
