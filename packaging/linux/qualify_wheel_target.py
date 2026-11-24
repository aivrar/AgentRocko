"""Qualify an Agent Rocko wheel installed into a plain target directory."""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path


# Public name -> the module that defines it.
PUBLIC_EXPORTS = {
    "ComfyPrivateApiClient": "agent_rocko.comfy_api",
    "ComfyPrivateSupervisor": "agent_rocko.comfy_private_supervisor",
    "ComfySupervisorDirectory": "agent_rocko.comfy_private_supervisor",
    "ComfyWorkflowRuntime": "agent_rocko.comfy_workflow_runtime",
    "FinishedMediaPlan": "agent_rocko.finished_media_contracts",
    "FinishedMediaRuntime": "agent_rocko.finished_media_runtime",
    "MediaAudioRuntime": "agent_rocko.media_audio_application_services",
    "TtsPrivateApiClient": "agent_rocko.tts_private_api",
    "TtsApplicationOperationAuthority": "agent_rocko.tts_application_services",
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
    "OmniEngineCatalog": "agent_rocko.omni_engine_catalog",
    "OmniEngineDefinition": "agent_rocko.omni_engine_catalog",
    "MediatedGitPublicationRunner": "agent_rocko.mediated_git_publication",
    "DurableScheduleDispatcher": "agent_rocko.durable_schedule_dispatcher",
    "RecursiveOperationSupervisor": "agent_rocko.recursive_operation_supervisor",
    "ScheduleDispatchEvidence": "agent_rocko.durable_schedule_dispatcher",
    "SupervisedWorkloadOutcome": "agent_rocko.recursive_operation_supervisor",
    "ReviewedGitPublicationCatalog": "agent_rocko.mediated_git_publication",
    "MediatedSelfBuildCandidatePreparer": "agent_rocko.mediated_self_build",
    "MediatedToolControlAuthority": "agent_rocko.mediated_tool_control",
    "MediatedToolExecutor": "agent_rocko.mediated_tool_execution",
    "ReviewedCandidateCommandCatalog": "agent_rocko.mediated_candidate_commands",
    "ProductHostCapacity": "agent_rocko.product_resource_policy",
    "QualifiedNativeArtifactAcquirer": "agent_rocko.native_artifact_acquisition",
    "QualifiedNativeComponentInstaller": "agent_rocko.native_component_installation",
    "global_resource_broker_from_environment": "agent_rocko.harness_bootstrap",
    "build_comfy_application_service_bindings": "agent_rocko.comfy_application_services",
    "build_finished_media_application_service_bindings": "agent_rocko.finished_media_application_services",
    "build_media_audio_application_service_binding": "agent_rocko.media_audio_application_services",
    "build_omni_management_application_service_binding": "agent_rocko.omni_application_services",
    "build_tts_application_service_bindings": "agent_rocko.tts_application_services",
    "VmeApplicationAuthority": "agent_rocko.vme_application_services",
    "VmeAudioGenerationRuntime": "agent_rocko.vme_audio_generation",
    "SharedPythonGraph": "agent_rocko.shared_dependency_graph",
    "build_vme_application_service_bindings": "agent_rocko.vme_application_services",
    "ObservabilityAuthority": "agent_rocko.observability",
    "ObservabilityEvent": "agent_rocko.observability",
    "build_observability_application_service_bindings": "agent_rocko.observability",
    "build_component_application_service_bindings": "agent_rocko.component_application_services",
    "build_harness_application_service_bindings": "agent_rocko.harness_application_services",
    "build_api_contract_application_service_binding": "agent_rocko.api_contracts",
    "HarnessInferenceOutcome": "agent_rocko.model_harness_runtime",
    "AgentRockoClient": "agent_rocko.reference_client",
    "comfyui_worker_definition": "agent_rocko.private_worker_lifecycle",
    "inspect_installed_product_manifest": "agent_rocko.installed_product_replacement",
    "mediated_self_build_plan_definition": "agent_rocko.mediated_self_build",
    "resolve_qualified_native_component_lock": "agent_rocko.qualified_native_component",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True, type=Path)
    args = parser.parse_args()
    target = args.target.resolve(strict=True)
    if target.is_symlink() or not target.is_dir():
        raise RuntimeError("wheel target must be a real directory")
    sys.path.insert(0, str(target))

    import agent_rocko
    from agent_rocko.qualified_native_component import (
        resolve_qualified_native_component_lock,
    )

    missing_exports = [
        name
        for name, module in PUBLIC_EXPORTS.items()
        if not hasattr(importlib.import_module(module), name)
    ]
    if missing_exports:
        raise RuntimeError(f"wheel is missing public exports: {missing_exports}")
    package_path = Path(agent_rocko.__file__).resolve()
    if not package_path.is_relative_to(target):
        raise RuntimeError(f"source import leaked into wheel test: {package_path}")
    if agent_rocko.__all__ != ["__version__"]:
        raise RuntimeError("package root is not the qualified minimal facade")

    installed_lock_path = (
        target
        / "agent_rocko_config/product/component-locks/cli.codex-linux-x86_64.json"
    )
    required_data = (
        target
        / "agent_rocko_contracts/product/mediated-model-tool-outcome.schema.json",
        target / "agent_rocko_contracts/product/mediated-tool-approval.schema.json",
        target / "agent_rocko_contracts/product/mediated-tool-definition.schema.json",
        target / "agent_rocko_contracts/product/mediated-tool-invocation.schema.json",
        target / "agent_rocko_contracts/product/mediated-tool-receipt.schema.json",
        target
        / "agent_rocko_contracts/product/mediated-backend-tool-binding.schema.json",
        target / "agent_rocko_contracts/product/mediated-web-request.schema.json",
        target
        / "agent_rocko_contracts/product/mediated-external-operation.schema.json",
        target / "agent_rocko_contracts/product/mediated-git-publication.schema.json",
        target
        / "agent_rocko_contracts/product/native-artifact-acquisition.schema.json",
        target
        / "agent_rocko_contracts/product/native-component-installation.schema.json",
        target
        / "agent_rocko_contracts/product/native-component-release-plan.schema.json",
        target
        / "agent_rocko_contracts/product/native-component-release-journal.schema.json",
        target / "agent_rocko_contracts/product/native-component-release.schema.json",
        target
        / "agent_rocko_contracts/product/installed-product-replacement.schema.json",
        target / "agent_rocko_contracts/product/windows-guardian-state.schema.json",
        target / "agent_rocko_contracts/product/reviewed-candidate-command.schema.json",
        installed_lock_path,
        target / "agent_rocko_contracts/product/comfy-api-workflow.schema.json",
        target / "agent_rocko_contracts/product/comfy-launch.schema.json",
        target / "agent_rocko_contracts/product/comfy-workflow-operation.schema.json",
        target / "agent_rocko_contracts/product/omni-engine-catalog.schema.json",
        target / "agent_rocko_contracts/product/omni-application-operation.schema.json",
        target / "agent_rocko_contracts/product/omni-source-transfer.schema.json",
        target / "agent_rocko_contracts/product/finished-media-plan.schema.json",
        target / "agent_rocko_contracts/product/finished-media-operation.schema.json",
        target / "agent_rocko_contracts/product/media-audio-operation.schema.json",
        target / "agent_rocko_contracts/product/tts-application-operation.schema.json",
        target / "agent_rocko_contracts/product/vme-project-foundation.schema.json",
        target / "agent_rocko_contracts/product/vme-audio-operation.schema.json",
        target / "agent_rocko_contracts/product/shared-python-graph.schema.json",
        target / "agent_rocko_contracts/product/vme-timeline-command.schema.json",
        target / "agent_rocko_contracts/product/observability-event.schema.json",
        target / "agent_rocko_contracts/product/observability-collector.schema.json",
        target
        / "agent_rocko_contracts/product/optional-component-first-run.schema.json",
        target / "agent_rocko_contracts/product/artifact-range.schema.json",
        target / "agent_rocko_contracts/product/api-examples-v1.schema.json",
        target / "agent_rocko_contracts/product/api-contract-manifest.schema.json",
        target / "agent_rocko_contracts/product/agent-rocko-openapi-v1.json",
        target / "agent_rocko_contracts/product/agent-rocko-api-manifest-v1.json",
        target / "agent_rocko_config/product/api-examples-v1.json",
        target / "agent_rocko_config/product/omni-source-transfer.json",
        target / "agent_rocko_config/product/shared-python-graph.json",
        target / "agent_rocko_requirements/qualified-foundation-cp314.lock",
        target / "agent_rocko_requirements/qualified-media-core-cp314.lock",
        target / "agent_rocko_requirements/qualified-accelerated-inference-cp314.lock",
        target / "audiogen/__init__.py",
        target / "audiogen/data/thumpr-local-symbolic-model.json",
        target / "vme_core/__init__.py",
        target / "vme_core/contracts/render_contract.v2.json",
        target / "tts_audio_core/__init__.py",
        target / "tts_audio_core/audio_editor.py",
    )
    missing_data = [str(path) for path in required_data if not path.is_file()]
    if missing_data:
        raise RuntimeError(f"wheel is missing installed data: {missing_data}")

    lock_path, lock = resolve_qualified_native_component_lock(
        "config/product/component-locks/cli.codex-linux-x86_64.json"
    )
    if lock_path != installed_lock_path or lock.target_version != "0.150.1":
        raise RuntimeError("installed lock resolution mismatch")
    print(
        json.dumps(
            {
                "installed_data": [str(path) for path in required_data],
                "lock_path": str(lock_path),
                "lock_sha256": lock.lock_sha256,
                "package": str(package_path),
                "public_exports": list(PUBLIC_EXPORTS),
                "target_version": lock.target_version,
                "venv_created": False,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
