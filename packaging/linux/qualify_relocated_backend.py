"""Qualify a relocated portable rootfs without starting Agent Rocko's UI.

This harness runs inside a temporary WSL import of the exported rootfs.  It
uses only the installed direct Python, performs no component installation or
network request, and records bounded JSON evidence for the portable backend.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import site
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


EXPECTED_RELEASE = {
    "AGENT_ROCKO_DISTRO_ID": "agent-rocko",
    "AGENT_ROCKO_RELEASE": "0.1.0",
    "AGENT_ROCKO_PYTHON_MODE": "direct-ar-owned-cpython-3.14.7",
    "AGENT_ROCKO_DEPENDENCY_LOCK": "qualified-core-cp314-20260828",
    "AGENT_ROCKO_PUBLIC_INGRESS": "127.0.0.1:10190",
}
NATIVE_MODULES = (
    "_bz2",
    "_ctypes",
    "_curses",
    "_dbm",
    "_gdbm",
    "_lzma",
    "_sqlite3",
    "_ssl",
    "_tkinter",
    "decimal",
    "pyexpat",
    "readline",
    "zlib",
)
# Public name -> the module that defines it.
PUBLIC_EXPORTS = {
    "AgentRockoClient": "agent_rocko.reference_client",
    "ComfyPrivateApiClient": "agent_rocko.comfy_api",
    "ComfyPrivateSupervisor": "agent_rocko.comfy_private_supervisor",
    "ComfySupervisorDirectory": "agent_rocko.comfy_private_supervisor",
    "ComfyWorkflowRuntime": "agent_rocko.comfy_workflow_runtime",
    "FinishedMediaPlan": "agent_rocko.finished_media_contracts",
    "FinishedMediaRuntime": "agent_rocko.finished_media_runtime",
    "MediaAudioRuntime": "agent_rocko.media_audio_application_services",
    "GlobalResourceBootstrap": "agent_rocko.harness_bootstrap",
    "IndependentMediatedSelfBuildPlanCompiler": "agent_rocko.mediated_self_build_qualification",
    "InstalledProductReplacementAuthority": "agent_rocko.installed_product_replacement",
    "NativeComponentProductService": "agent_rocko.native_component_product",
    "NativeComponentReleaser": "agent_rocko.native_component_release",
    "MediatedModelToolTurnRunner": "agent_rocko.mediated_model_tools",
    "MediatedHarnessOperationComposition": "agent_rocko.mediated_harness_composition",
    "MediatedCandidateCommandRunner": "agent_rocko.mediated_candidate_commands",
    "MediatedBackendToolCatalog": "agent_rocko.mediated_backend_tools",
    "MediatedWebRequestRunner": "agent_rocko.mediated_web_requests",
    "DurableScheduleDispatcher": "agent_rocko.durable_schedule_dispatcher",
    "RecursiveOperationSupervisor": "agent_rocko.recursive_operation_supervisor",
    "ScheduleDispatchEvidence": "agent_rocko.durable_schedule_dispatcher",
    "SupervisedWorkloadOutcome": "agent_rocko.recursive_operation_supervisor",
    "MediatedSelfBuildCandidatePreparer": "agent_rocko.mediated_self_build",
    "MediatedToolControlAuthority": "agent_rocko.mediated_tool_control",
    "MediatedToolExecutor": "agent_rocko.mediated_tool_execution",
    "ReviewedCandidateCommandCatalog": "agent_rocko.mediated_candidate_commands",
    "ProductHostCapacity": "agent_rocko.product_resource_policy",
    "QualifiedNativeArtifactAcquirer": "agent_rocko.native_artifact_acquisition",
    "QualifiedNativeComponentInstaller": "agent_rocko.native_component_installation",
    "global_resource_broker_from_environment": "agent_rocko.harness_bootstrap",
    "build_comfy_application_service_bindings": "agent_rocko.comfy_application_services",
    "build_component_application_service_bindings": "agent_rocko.component_application_services",
    "build_finished_media_application_service_bindings": "agent_rocko.finished_media_application_services",
    "build_media_audio_application_service_binding": "agent_rocko.media_audio_application_services",
    "build_harness_application_service_bindings": "agent_rocko.harness_application_services",
    "build_observability_application_service_bindings": "agent_rocko.observability",
    "build_omni_management_application_service_binding": "agent_rocko.omni_application_services",
    "build_tts_application_service_bindings": "agent_rocko.tts_application_services",
    "build_vme_application_service_bindings": "agent_rocko.vme_application_services",
    "build_api_contract_application_service_binding": "agent_rocko.api_contracts",
    "HarnessInferenceOutcome": "agent_rocko.model_harness_runtime",
    "ObservabilityAuthority": "agent_rocko.observability",
    "OmniEngineCatalog": "agent_rocko.omni_engine_catalog",
    "TtsApplicationOperationAuthority": "agent_rocko.tts_application_services",
    "VmeApplicationAuthority": "agent_rocko.vme_application_services",
    "VmeAudioGenerationRuntime": "agent_rocko.vme_audio_generation",
    "SharedPythonGraph": "agent_rocko.shared_dependency_graph",
    "inspect_installed_product_manifest": "agent_rocko.installed_product_replacement",
    "mediated_self_build_plan_definition": "agent_rocko.mediated_self_build",
    "resolve_qualified_native_component_lock": "agent_rocko.qualified_native_component",
}
# Account runtimes offered by the immutable optional-component catalog. cli.antigravity is offered by Runtime
# updates only; a catalog row for it needs a new image.
CATALOG_ACCOUNT_OFFERS = frozenset({"cli.codex", "cli.grok", "cli.claude"})
COMPONENT_LOCK_PATH = Path(
    "/usr/local/agent_rocko_config/product/component-locks/tts.audiocpp-linux-x86_64.json"
)
INSTALLED_DATA = (
    Path(
        "/usr/local/agent_rocko_contracts/product/mediated-model-tool-outcome.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/mediated-tool-approval.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/mediated-tool-definition.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/mediated-tool-invocation.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/mediated-tool-receipt.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/"
        "mediated-backend-tool-binding.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/mediated-web-request.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/"
        "mediated-external-operation.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/native-artifact-acquisition.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/native-component-installation.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/native-component-release-plan.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/native-component-release-journal.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/native-component-release.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/installed-product-replacement.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/windows-guardian-state.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/"
        "reviewed-candidate-command.schema.json"
    ),
    COMPONENT_LOCK_PATH,
    Path("/usr/local/agent_rocko_contracts/product/comfy-api-workflow.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/comfy-launch.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/comfy-workflow-operation.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/omni-engine-catalog.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/"
        "omni-application-operation.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/finished-media-plan.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/finished-media-operation.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/media-audio-operation.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/omni-source-transfer.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/tts-application-operation.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/vme-project-foundation.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/vme-audio-operation.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/shared-python-graph.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/vme-timeline-command.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/observability-event.schema.json"),
    Path(
        "/usr/local/agent_rocko_contracts/product/observability-collector.schema.json"
    ),
    Path(
        "/usr/local/agent_rocko_contracts/product/optional-component-first-run.schema.json"
    ),
    Path("/usr/local/agent_rocko_contracts/product/artifact-range.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/api-examples-v1.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/api-contract-manifest.schema.json"),
    Path("/usr/local/agent_rocko_contracts/product/agent-rocko-openapi-v1.json"),
    Path("/usr/local/agent_rocko_contracts/product/agent-rocko-api-manifest-v1.json"),
    Path("/usr/local/agent_rocko_config/product/api-examples-v1.json"),
    Path("/usr/local/agent_rocko_config/product/omni-source-transfer.json"),
    Path("/usr/local/agent_rocko_config/product/shared-python-graph.json"),
    Path("/usr/local/agent_rocko_requirements/qualified-foundation-cp314.lock"),
    Path("/usr/local/agent_rocko_requirements/qualified-media-core-cp314.lock"),
    Path(
        "/usr/local/agent_rocko_requirements/qualified-accelerated-inference-cp314.lock"
    ),
    Path("/usr/local/lib/python3.14/site-packages/audiogen/__init__.py"),
    Path(
        "/usr/local/lib/python3.14/site-packages/"
        "audiogen/data/thumpr-local-symbolic-model.json"
    ),
    Path("/usr/local/lib/python3.14/site-packages/vme_core/__init__.py"),
    Path(
        "/usr/local/lib/python3.14/site-packages/"
        "vme_core/contracts/render_contract.v2.json"
    ),
    Path("/usr/local/lib/python3.14/site-packages/tts_audio_core/__init__.py"),
    Path("/usr/local/lib/python3.14/site-packages/tts_audio_core/audio_editor.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/config.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/ace_step_loaders.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/audio_lab_loaders.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/omni_worker.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/moss_tts_loaders.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/minimax_music3_loaders.py"),
    Path("/usr/local/share/agent-rocko/source/engines/omni/server/resource_limits.py"),
)
RUNTIME_PACKAGE_PROVIDERS = (
    "ca-certificates",
    "espeak-ng",
    "ffmpeg",
    "gcc",
    "git",
    "libbz2-1.0",
    "libc6-dev",
    "libdb5.3t64",
    "libexpat1",
    "libffi8",
    "libgdbm6t64",
    "liblzma5",
    "libncursesw6",
    "libreadline8t64",
    "libsndfile1",
    "libsqlite3-0",
    "libssl3t64",
    "libzstd1",
    "rubberband-cli",
    "sox",
    "tk8.6",
    "util-linux",
)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError(f"expected JSON object: {path}")
    return value


def _release_marker() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (
        Path("/etc/agent-rocko-release").read_text(encoding="utf-8").splitlines()
    ):
        key, separator, value = line.partition("=")
        if not separator or not key or key in values:
            raise RuntimeError("installed release marker is malformed")
        values[key] = value
    if values != EXPECTED_RELEASE:
        raise RuntimeError(
            "installed release marker differs from the qualified release"
        )
    return values


def _package_installed(package: str) -> bool:
    result = subprocess.run(
        ["/usr/bin/dpkg-query", "--status", package],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=10,
        check=False,
    )
    return result.returncode == 0 and "Status: install ok installed" in result.stdout


def _doctor() -> dict[str, Any]:
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("VIRTUAL_ENV", None)
    environment["PYTHONNOUSERSITE"] = "1"
    result = subprocess.run(
        [
            "/usr/local/bin/agent-rocko",
            "product",
            "doctor",
            "--mode",
            "installed",
            "--format",
            "json",
        ],
        cwd="/",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"installed product doctor failed: {result.stderr.strip()}")
    value = json.loads(result.stdout)
    if not isinstance(value, dict) or value.get("status") != "pass":
        raise RuntimeError("installed product doctor did not pass")
    return value


def _fresh_account_offers(product):
    from agent_rocko.native_cli_startup import ACCOUNT_SOURCES, NativeCliStartupUpdates
    observed = NativeCliStartupUpdates(product).observe()
    if observed["automatic_check_on_startup"] or observed["automatic_installation"]:
        raise RuntimeError("Fresh account runtimes must be installed explicitly")
    catalog = {item["id"]: item for item in product.catalog["components"]}
    offers, runtime_only = {}, set()
    for row in observed["components"]:
        component = row["component_id"]
        roots = [product.install_root / "components" / component,
                 product.state_root / "component-updates/runtimes" / component]
        if component == "cli.codex":
            roots.append(roots[-1].with_name("cli.codex-sdk"))
        if (row["update_phase"] != "not_checked" or row["installed_version"] is not None
                or any(os.path.lexists(root) for root in roots)
                or row["source_url"] != ACCOUNT_SOURCES[component][1]):
            raise RuntimeError(f"Expected a fresh, unpinned install offer for {component}")
        if component not in catalog:
            # Offered by Runtime updates only (cli.antigravity): a catalog row needs a new image.
            runtime_only.add(component)
            continue
        target = catalog[component]["target"]
        if (catalog[component]["default_installed"]
                or target["version"] is not None or target["ref"] != "latest-stable"
                or target["source"] != ACCOUNT_SOURCES[component][1] or target["update_policy"] != "explicit_check"):
            raise RuntimeError(f"Expected a fresh, unpinned install offer for {component}")
        offers[component] = target["source"]
    if set(offers) != CATALOG_ACCOUNT_OFFERS or runtime_only != set(ACCOUNT_SOURCES) - CATALOG_ACCOUNT_OFFERS:
        raise RuntimeError("Missing account runtime offer")
    return offers


def _component_cli_plan() -> dict[str, Any]:
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("VIRTUAL_ENV", None)
    environment["PYTHONNOUSERSITE"] = "1"
    result = subprocess.run(
        [
            "/usr/local/bin/agent-rocko",
            "product",
            "component",
            "plan",
            "tts.audiocpp",
        ],
        cwd="/",
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"installed component-plan CLI failed: {result.stderr.strip()}"
        )
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise RuntimeError("installed component-plan CLI returned a non-object")
    return value


def _write_evidence(path: Path, evidence: dict[str, Any]) -> None:
    path = path.resolve(strict=False)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(evidence, indent=2, sort_keys=True) + "\n"
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".backend-qualification.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _qualify(args: argparse.Namespace) -> dict[str, Any]:
    if os.environ.get("WSL_DISTRO_NAME") != args.expected_distro:
        raise RuntimeError("qualification is running in the wrong WSL distro")
    if sys.version_info[:3] != (3, 14, 7):
        raise RuntimeError(f"unexpected Python version: {sys.version.split()[0]}")
    if sys.executable != "/usr/local/bin/python3.14":
        raise RuntimeError(f"unexpected Python executable: {sys.executable}")
    if sys.prefix != sys.base_prefix or os.environ.get("VIRTUAL_ENV"):
        raise RuntimeError("relocated backend qualification refuses a venv")
    if site.ENABLE_USER_SITE is not False:
        raise RuntimeError("user site must be disabled during installed qualification")

    import agent_rocko
    from agent_rocko.global_resource_configuration import GlobalResourceConfiguration
    from agent_rocko.harness_bootstrap import global_resource_broker_from_environment
    from agent_rocko.native_component_product import NativeComponentProductService
    from agent_rocko.qualified_native_component import (
        resolve_qualified_native_component_lock,
    )

    installed_package = Path(agent_rocko.__file__).resolve()
    if not installed_package.is_relative_to(
        Path("/usr/local/lib/python3.14/site-packages")
    ):
        raise RuntimeError("Agent Rocko was not imported from installed site-packages")
    missing_exports = [
        name
        for name, module in PUBLIC_EXPORTS.items()
        if not hasattr(importlib.import_module(module), name)
    ]
    if missing_exports:
        raise RuntimeError(
            f"installed public API exports are missing: {missing_exports}"
        )
    if agent_rocko.__all__ != ["__version__"]:
        raise RuntimeError("installed package root is not the qualified minimal facade")

    imported_modules = []
    for name in NATIVE_MODULES:
        importlib.import_module(name)
        imported_modules.append(name)
    from xml.parsers import expat  # noqa: F401

    missing_data = [str(path) for path in INSTALLED_DATA if not path.is_file()]
    if missing_data:
        raise RuntimeError(f"installed product data is missing: {missing_data}")

    build_definition = _read_json(
        Path("/usr/local/share/agent-rocko/source/packaging/linux/distro-build.json")
    )
    build_only = tuple(
        build_definition["build_only_system_packages_removed_before_export"]
    )
    retained_build_packages = [name for name in build_only if _package_installed(name)]
    if retained_build_packages:
        raise RuntimeError(
            f"build-only packages remain installed: {retained_build_packages}"
        )
    missing_runtime = [
        name for name in RUNTIME_PACKAGE_PROVIDERS if not _package_installed(name)
    ]
    if missing_runtime:
        raise RuntimeError(f"runtime packages are missing: {missing_runtime}")

    # Triton builds its Python/CUDA launch modules at first inference, not import.
    # Keep the small C runtime compiler in the image and prove it works after
    # the build-only toolchain has been removed.
    from triton.runtime.build import compile_module_from_src

    module_name = "agent_rocko_jit_qualification"
    source = (
        "#include <Python.h>\n"
        f"static PyModuleDef module = {{PyModuleDef_HEAD_INIT, \"{module_name}\", NULL, -1, NULL}};\n"
        f"PyMODINIT_FUNC PyInit_{module_name}(void) {{ return PyModule_Create(&module); }}\n"
    )
    compiled = compile_module_from_src(source, module_name)
    if compiled.__name__ != module_name:
        raise RuntimeError("Triton C compiler produced the wrong module")
    cuda_driver_compiled = False
    if Path("/usr/lib/wsl/lib/libcuda.so.1").is_file():
        from triton.backends.nvidia.driver import CudaUtils

        CudaUtils()
        cuda_driver_compiled = True

    resource_config_path = Path("/var/lib/agent-rocko/resources/config.json")
    configuration = GlobalResourceConfiguration.from_file(resource_config_path)
    required_profiles = {
        "component_download",
        "component_probe",
        "component_release",
    }
    missing_profiles = sorted(
        required_profiles - configuration.activity_resources.keys()
    )
    if missing_profiles:
        raise RuntimeError(f"global resource profiles are missing: {missing_profiles}")
    bootstrap = global_resource_broker_from_environment()
    broker_snapshot = bootstrap.broker.snapshot()
    if (
        broker_snapshot["active_count"] != 0
        or broker_snapshot["cleanup_required_count"] != 0
    ):
        raise RuntimeError("global resource broker is not clean")

    lock_path, lock = resolve_qualified_native_component_lock(
        "config/product/component-locks/cli.codex-linux-x86_64.json"
    )
    if lock_path != COMPONENT_LOCK_PATH:
        raise RuntimeError(
            "qualified component lock did not resolve from installed data"
        )
    product = NativeComponentProductService.from_environment()
    account_offers = _fresh_account_offers(product)
    component_plan = product.plan("tts.audiocpp")
    if component_plan.get("executes_commands") is not False:
        raise RuntimeError("component review plan unexpectedly executes commands")
    if component_plan.get("qualified_lock_sha256") != lock.lock_sha256:
        raise RuntimeError("component review plan did not bind the qualified lock")
    component_cli_plan = _component_cli_plan()
    if component_cli_plan != component_plan:
        raise RuntimeError("installed component-plan CLI differs from product service")

    doctor = _doctor()
    if _fresh_account_offers(product) != account_offers:
        raise RuntimeError("Account runtime offers changed during qualification")
    return {
        "account_runtime_offers": account_offers,
        "schema_version": "1.0.0",
        "qualification": "agent-rocko-relocated-portable-backend",
        "status": "passed",
        "artifact": {
            "bytes": args.artifact_bytes,
            "sha256": args.artifact_sha256.upper(),
        },
        "wsl_distro": os.environ["WSL_DISTRO_NAME"],
        "runtime": {
            "python_version": sys.version.split()[0],
            "python_executable": sys.executable,
            "prefix": sys.prefix,
            "base_prefix": sys.base_prefix,
            "venv": False,
            "user_site_enabled": False,
            "agent_rocko": str(installed_package),
            "native_modules": imported_modules + ["xml.parsers.expat"],
        },
        "release_marker": _release_marker(),
        "installed_data": [str(path) for path in INSTALLED_DATA],
        "packages": {
            "runtime_providers": list(RUNTIME_PACKAGE_PROVIDERS),
            "build_only_absent": list(build_only),
            "build_toolchain_included": False,
            "triton_c_module_compiled": True,
            "triton_cuda_driver_compiled": cuda_driver_compiled,
        },
        "global_resources": {
            "broker_id": configuration.broker_id,
            "owner_instance_id": configuration.owner_instance_id,
            "activity_profiles": sorted(configuration.activity_resources),
            "active_count": broker_snapshot["active_count"],
            "cleanup_required_count": broker_snapshot["cleanup_required_count"],
        },
        "native_component_product": {
            "component_id": lock.component_id,
            "version": lock.target_version,
            "lock_path": str(lock_path),
            "lock_sha256": lock.lock_sha256,
            "artifact_bytes": lock.artifact_bytes,
            "artifact_sha256": lock.artifact_sha256,
            "review_plan_sha256": hashlib.sha256(
                _canonical_json(component_plan)
            ).hexdigest(),
            "executes_commands": False,
            "installed_cli_entry_point": True,
        },
        "doctor": {
            "status": doctor["status"],
            "report_id": doctor["report_id"],
            "report_sha256": doctor["report_sha256"],
            "checks": {
                check["check_id"]: check["status"] for check in doctor["checks"]
            },
        },
        "side_effect_boundaries": {
            "ui_started": False,
            "listener_started": False,
            "network_used": False,
            "gpu_used": False,
            "local_model_loaded": False,
            "component_installed": False,
            "donor_runtime_used": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected-distro", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--artifact-bytes", required=True, type=int)
    parser.add_argument("--evidence", required=True, type=Path)
    args = parser.parse_args()
    started = time.monotonic()
    evidence: dict[str, Any]
    try:
        evidence = _qualify(args)
        return_code = 0
    except Exception as exc:  # evidence must survive any qualification failure
        evidence = {
            "schema_version": "1.0.0",
            "qualification": "agent-rocko-relocated-portable-backend",
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
            "wsl_distro": os.environ.get("WSL_DISTRO_NAME"),
        }
        return_code = 1
    evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
    _write_evidence(args.evidence, evidence)
    print(json.dumps(evidence, indent=2, sort_keys=True))
    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
