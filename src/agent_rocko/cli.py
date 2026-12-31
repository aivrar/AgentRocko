"""Command-line entry point for the AgentRocko foundation bootstrap."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import os
import shutil
import signal
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from .bounded_json import BoundedJsonError, loads_bounded_json, read_bounded_json
from .group_launch import base_interpreter
from .product_registry import (
    AGENT_ROCKO_SERVICE_ID,
    DEFAULT_AGENT_ROCKO_HOST,
    DEFAULT_AGENT_ROCKO_PORT,
    DEFAULT_PRODUCT_MANIFEST_PATH,
    ProductManifestValidationError,
    load_product_manifest,
)
from .operation_debug_log import OperationDebugLog
from .first_party_ui import load_first_party_ui_owner, page_poll_request, set_page_poll_rule

if TYPE_CHECKING:
    # Wave 10 (boot): these names are imported on first use (_LAZY_MODULES below), not when cli is imported, so
    # `import agent_rocko.cli` no longer loads every service module before main() runs. The imports stay here
    # for readers, linters and the startup-wiring tests that read this file.
    from .application_readiness import project_application_readiness
    from .connector_application_services import (
        build_connector_invoke_binding,
        build_connector_manage_binding,
        build_connector_manager,
    )
    from .mediated_backend_tools import MediatedBackendToolCatalog
    from .web_search import WebSearchRunner
    from .web_page_reader import WebPageReader
    from .browser_control import (
        BrowserControlRuntime,
        BrowserControlShutdownParticipant,
        build_browser_control_application_service_binding,
    )
    from .canvas_application_services import build_canvas_application_service_bindings
    from .canvas_preview import CanvasPreviewRuntime, CanvasPreviewShutdownParticipant
    from .canvas_authority import CanvasAuthority, open_canvas_authority
    from .checkpoint_status import (
        CheckpointStatusError,
        create_status_adapter,
    )
    from .checkpoint_status_text import render_status_text
    from .distro_containment import ModelHarnessShutdownParticipant
    from .distro_runtime import DistroRuntimeComposition
    from .comfy_application_services import build_comfy_application_service_bindings
    from .comfy_bridge import ComfyBridge
    from .comfy_model_bindings import ComfyModelBindings
    from .comfy_private_supervisor import (
        ComfySupervisorDirectory,
        ComfySupervisorShutdownParticipant,
    )
    from .comfy_workflow_runtime import (
        ComfyWorkflowRuntime,
        PrivateWorkerComfyInstanceProvider,
    )
    from .comfy_workflow_catalog import ComfyWorkflowCatalog
    from .component_application_services import (
        build_component_application_service_bindings,
    )
    from .component_pack_acquisition import (
        ComponentPackResourceRequestFactory,
        HttpsComponentPackDownloader,
        QualifiedComponentPackAcquirer,
    )
    from .component_packs import (
        QualifiedComponentPackManager,
        QualifiedPackCacheProvider,
        load_component_pack_locks,
    )
    from .creative_resource_leases import (
        CreativeResourceLeaseAuthority,
        CreativeResourceShutdownParticipant,
    )
    from .creative_resource_monitor import (
        CreativeResourceLifecycleMonitor,
        CreativeResourceMonitorShutdownParticipant,
    )
    from .control_application_services import (
        DurableControlReceiptStore,  # noqa: F401 - self_build_tests check cli.py imports this
        application_service_cancel_adapter,
        build_control_application_service_bindings,
        open_control_receipt_store,
    )
    from .api_contracts import build_api_contract_application_service_binding
    from .application_services import load_application_service_catalog
    from .harness_bootstrap import model_harness_enabled, model_harness_from_environment, inference_runtime_from_environment
    from .harness_application_services import (
        build_harness_application_service_bindings,
    )
    from .git_publication_application_services import (
        build_git_publication_application_service_bindings,
    )
    from .git_publication_authority import (
        ReviewedGitPublicationAuthority,  # noqa: F401 - self_build_tests check cli.py imports this
        open_git_publication_authority,
    )
    from .inference_team_adoption import (
        InferenceTeamAdoptionAuthority,  # noqa: F401 - self_build_tests check cli.py imports this
        open_inference_team_adoption_authority,
    )
    from .inference_model_fleet import (
        InferenceModelFleetManager,
        InferenceModelFleetShutdownParticipant,
    )
    from .inference_model_resolution import (
        InferenceModelResolver,
        InferenceRuntimeResolver,
    )
    from .hugging_face_access import HuggingFaceAccess
    from .provider_credentials import ProviderCredentialAuthority, provider_credential_root
    from .model_hub import ModelHubDownloadManager, ModelHubShutdownParticipant
    from .model_hub_application_services import (
        build_model_hub_application_service_bindings,
    )
    from .model_route_execution import build_model_route_execution_resolver
    from .orchestrator_application_services import (
        build_orchestrator_application_service_bindings,
    )
    from .orchestrator_fabric import OrchestratorFabric
    from .finished_media_application_services import (
        build_finished_media_application_service_bindings,
    )
    from .finished_media_runtime import FinishedMediaRuntime
    from .hosted_media_runtime import HostedMediaRuntime
    from .hosted_media_application_services import (
        HostedMediaShutdownParticipant, build_hosted_media_application_service_binding,
    )
    from .job_document_store import DurableJobDocumentStore
    from .media_audio_application_services import (
        MediaAudioRuntime,
        build_media_audio_application_service_binding,
    )
    from .native_component_product import NativeComponentProductService
    from .native_cli_startup import NativeCliStartupUpdates
    from .observability_segments import DEFAULT_SEGMENT_BYTES, DEFAULT_SEGMENT_EVENTS, MAX_SEGMENTS
    from .omni_application_services import (
        MINIMAX_MUSIC3_ENGINE_ID,
        build_omni_generation_application_service_binding,
        build_omni_management_application_service_binding,
    )
    from .omni_private_worker import (
        OmniPrivateWorkerManager,
        OmniPrivateWorkerShutdownParticipant,
    )
    from .product_application_services import build_core_product_application_services
    from .product_artifacts import ProductArtifactStore
    from .product_operation_contracts import ProductOperationProjectionDirectory
    from .product_operation_identity import ProductOperationIdentityRegistry
    from .product_state import (
        ProductArtifactStoreStateProvider,
        ProductOperationDirectoryStateProvider,
        ProductStateProjection,
    )
    from .product_state_domain_providers import (
        GlobalResourceStateProvider,
        ModelRouteStateProvider,
        ObservabilityTelemetryStateProvider,
        OptionalComponentStateProvider,
        OrchestratorGraphStateProvider,
        PrivateWorkerStateProvider,
        SelfBuildStatusStateProvider,
        VmeProjectInventoryStateProvider,
    )
    from .resource_governed_native_process import ResourceGovernedNativeProcessRunner
    from .resource_contracts import ResourceVector
    from .production_self_build import host_self_build_resources
    from .product_operations import (
        DiagnosticBundleBuilder,
        ProductDoctor,
        ProductUpdateProjection,
    )
    from .published_skill_route_application_services import (
        build_published_skill_route_application_service_bindings,
    )
    from .log_application_services import build_log_application_service_binding
    from .observability import (
        APPLICATION_AUDIT_COLLECTOR_ID,
        ObservabilityAuthority,
        build_observability_application_service_bindings,
        open_observability_authority,
        product_observability_collectors,
        record_product_observability_collector_states,
    )
    from .optional_components import OptionalComponentStateAuthority
    from .repository_operation_runner import run_repository_operation
    from .repository_vertical_slice import RepositoryVerticalSliceOperation
    from .portable_qualification_profile import (
        fresh_core_profile_from_environment,
        reconcile_component_startup,
    )
    from .runtime_supervisor import (
        AgentRockoRuntimeSupervisor,
        RuntimeSupervisorShutdownParticipant,
    )
    from .schedule_dispatch_service import (
        BoundedScheduleDispatchService,
        ScheduleDispatchShutdownParticipant,
    )
    from .mailbox_wake_delivery import (
        MailboxWakeDelivery,
        MailboxWakeShutdownParticipant,
    )
    from .orchestration_workflow import OrchestrationWorkflowController
    from .orchestration_workflow_runtime import (
        BoundedWorkflowRuntime,
        workflow_max_active,
        WorkflowRuntimeShutdownParticipant,
    )
    from .system_resource_observer import default_resource_counter_source
    from .tts_application_services import build_tts_application_service_bindings
    from .served_ui import make_server_from_checkpoint
    from .settings_application_services import build_settings_application_service_bindings, first_party_scope_authorizer
    from .settings_authority import SettingsAuthority
    from .shared_dependency_graph import SharedPythonGraph
    from .remote_ingress import (
        RemoteIngressAuthority,
        RemoteIngressBindPolicy,
        RemoteIngressConfiguration,
        RemoteIngressLimits,
        load_remote_ingress_configuration,
    )
    from .vme_project_store import AgentRockoVmeProjectStore
    from .vme_application_services import (
        VmeApplicationAuthority,
        build_vme_application_service_bindings,
        build_vme_render_application_service_binding,
    )
    from .vme_audio_generation import (
        VmeAudioGenerationRuntime,
        build_vme_audio_application_service_binding,
    )
    from .vme_fluidsynth import VmeFluidSynthRenderer
    from .qualified_native_component import resolve_qualified_native_component_lock
    from .vme_beat_analysis import (
        VmeBeatAnalysisRuntime,
        VmeBeatShutdownParticipant,
        build_vme_beat_analysis_application_service_binding,
    )
    from .vme_render_runtime import VmeProjectRenderRuntime, VmeRenderShutdownParticipant
    from .render_completion_delivery import RenderCompletionDelivery
    from .comfy_completion_delivery import ComfyCompletionDelivery
    from .production_stage_delivery import ProductionStageDelivery
    from .vme_speech_runtime import VmeSpeechBatchRuntime, VmeSpeechShutdownParticipant
    from .creator_production import CreatorProductionRuntime, CreatorProductionShutdownParticipant
    from .vme_transcription import (
        build_vme_transcription_application_service_binding,
    )
    from .workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings,
    )
    from .workspace_experiments import WorkspaceExperimentAuthority, open_workspace_experiment_authority  # noqa: F401 - self_build_tests check cli.py imports this


# Wave 10 (boot): module -> names imported lazily. Kept in step with the TYPE_CHECKING imports above (a self-build
# test compares the two). A name is imported the first time something asks for it: an attribute read of the module
# (cli.Name, from-import, patch) through __getattr__, or a _load_lazy() call before a function uses it by name.
_LAZY_MODULES: dict[str, tuple[str, ...]] = {
    ".application_readiness": ("project_application_readiness",),
    ".connector_application_services": (
        "build_connector_invoke_binding",
        "build_connector_manage_binding",
        "build_connector_manager",
    ),
    ".mediated_backend_tools": ("MediatedBackendToolCatalog",),
    ".web_search": ("WebSearchRunner",),
    ".web_page_reader": ("WebPageReader",),
    ".browser_control": (
        "BrowserControlRuntime",
        "BrowserControlShutdownParticipant",
        "build_browser_control_application_service_binding",
    ),
    ".canvas_application_services": ("build_canvas_application_service_bindings",),
    ".canvas_preview": (
        "CanvasPreviewRuntime",
        "CanvasPreviewShutdownParticipant",
    ),
    ".canvas_authority": (
        "CanvasAuthority",
        "open_canvas_authority",
    ),
    ".checkpoint_status": (
        "CheckpointStatusError",
        "create_status_adapter",
    ),
    ".checkpoint_status_text": ("render_status_text",),
    ".distro_containment": ("ModelHarnessShutdownParticipant",),
    ".distro_runtime": ("DistroRuntimeComposition",),
    ".comfy_application_services": ("build_comfy_application_service_bindings",),
    ".comfy_bridge": ("ComfyBridge",),
    ".comfy_model_bindings": ("ComfyModelBindings",),
    ".comfy_private_supervisor": (
        "ComfySupervisorDirectory",
        "ComfySupervisorShutdownParticipant",
    ),
    ".comfy_workflow_runtime": (
        "ComfyWorkflowRuntime",
        "PrivateWorkerComfyInstanceProvider",
    ),
    ".comfy_workflow_catalog": ("ComfyWorkflowCatalog",),
    ".component_application_services": ("build_component_application_service_bindings",),
    ".component_pack_acquisition": (
        "ComponentPackResourceRequestFactory",
        "HttpsComponentPackDownloader",
        "QualifiedComponentPackAcquirer",
    ),
    ".component_packs": (
        "QualifiedComponentPackManager",
        "QualifiedPackCacheProvider",
        "load_component_pack_locks",
    ),
    ".creative_resource_leases": (
        "CreativeResourceLeaseAuthority",
        "CreativeResourceShutdownParticipant",
    ),
    ".creative_resource_monitor": (
        "CreativeResourceLifecycleMonitor",
        "CreativeResourceMonitorShutdownParticipant",
    ),
    ".control_application_services": (
        "DurableControlReceiptStore",
        "application_service_cancel_adapter",
        "build_control_application_service_bindings",
        "open_control_receipt_store",
    ),
    ".api_contracts": ("build_api_contract_application_service_binding",),
    ".application_services": ("load_application_service_catalog",),
    ".harness_bootstrap": (
        "model_harness_enabled",
        "model_harness_from_environment",
        "inference_runtime_from_environment",
    ),
    ".harness_application_services": ("build_harness_application_service_bindings",),
    ".git_publication_application_services": ("build_git_publication_application_service_bindings",),
    ".git_publication_authority": (
        "ReviewedGitPublicationAuthority",
        "open_git_publication_authority",
    ),
    ".inference_team_adoption": (
        "InferenceTeamAdoptionAuthority",
        "open_inference_team_adoption_authority",
    ),
    ".inference_model_fleet": (
        "InferenceModelFleetManager",
        "InferenceModelFleetShutdownParticipant",
    ),
    ".inference_model_resolution": (
        "InferenceModelResolver",
        "InferenceRuntimeResolver",
    ),
    ".hugging_face_access": ("HuggingFaceAccess",),
    ".provider_credentials": (
        "ProviderCredentialAuthority",
        "provider_credential_root",
    ),
    ".model_hub": (
        "ModelHubDownloadManager",
        "ModelHubShutdownParticipant",
    ),
    ".model_hub_application_services": ("build_model_hub_application_service_bindings",),
    ".model_route_execution": ("build_model_route_execution_resolver",),
    ".orchestrator_application_services": ("build_orchestrator_application_service_bindings",),
    ".orchestrator_fabric": ("OrchestratorFabric",),
    ".finished_media_application_services": ("build_finished_media_application_service_bindings",),
    ".finished_media_runtime": ("FinishedMediaRuntime",),
    ".hosted_media_runtime": ("HostedMediaRuntime",),
    ".hosted_media_application_services": (
        "HostedMediaShutdownParticipant",
        "build_hosted_media_application_service_binding",
    ),
    ".job_document_store": ("DurableJobDocumentStore",),
    ".media_audio_application_services": (
        "MediaAudioRuntime",
        "build_media_audio_application_service_binding",
    ),
    ".native_component_product": ("NativeComponentProductService",),
    ".native_cli_startup": ("NativeCliStartupUpdates",),
    ".observability_segments": (
        "DEFAULT_SEGMENT_BYTES",
        "DEFAULT_SEGMENT_EVENTS",
        "MAX_SEGMENTS",
    ),
    ".omni_application_services": (
        "MINIMAX_MUSIC3_ENGINE_ID",
        "build_omni_generation_application_service_binding",
        "build_omni_management_application_service_binding",
    ),
    ".omni_private_worker": (
        "OmniPrivateWorkerManager",
        "OmniPrivateWorkerShutdownParticipant",
    ),
    ".product_application_services": ("build_core_product_application_services",),
    ".product_artifacts": ("ProductArtifactStore",),
    ".product_operation_contracts": ("ProductOperationProjectionDirectory",),
    ".product_operation_identity": ("ProductOperationIdentityRegistry",),
    ".product_state": (
        "ProductArtifactStoreStateProvider",
        "ProductOperationDirectoryStateProvider",
        "ProductStateProjection",
    ),
    ".product_state_domain_providers": (
        "GlobalResourceStateProvider",
        "ModelRouteStateProvider",
        "ObservabilityTelemetryStateProvider",
        "OptionalComponentStateProvider",
        "OrchestratorGraphStateProvider",
        "PrivateWorkerStateProvider",
        "SelfBuildStatusStateProvider",
        "VmeProjectInventoryStateProvider",
    ),
    ".resource_governed_native_process": ("ResourceGovernedNativeProcessRunner",),
    ".resource_contracts": ("ResourceVector",),
    ".production_self_build": ("host_self_build_resources",),
    ".product_operations": (
        "DiagnosticBundleBuilder",
        "ProductDoctor",
        "ProductUpdateProjection",
    ),
    ".published_skill_route_application_services": ("build_published_skill_route_application_service_bindings",),
    ".log_application_services": ("build_log_application_service_binding",),
    ".observability": (
        "APPLICATION_AUDIT_COLLECTOR_ID",
        "ObservabilityAuthority",
        "build_observability_application_service_bindings",
        "open_observability_authority",
        "product_observability_collectors",
        "record_product_observability_collector_states",
    ),
    ".optional_components": ("OptionalComponentStateAuthority",),
    ".repository_operation_runner": ("run_repository_operation",),
    ".repository_vertical_slice": ("RepositoryVerticalSliceOperation",),
    ".portable_qualification_profile": (
        "fresh_core_profile_from_environment",
        "reconcile_component_startup",
    ),
    ".runtime_supervisor": (
        "AgentRockoRuntimeSupervisor",
        "RuntimeSupervisorShutdownParticipant",
    ),
    ".schedule_dispatch_service": (
        "BoundedScheduleDispatchService",
        "ScheduleDispatchShutdownParticipant",
    ),
    ".mailbox_wake_delivery": (
        "MailboxWakeDelivery",
        "MailboxWakeShutdownParticipant",
    ),
    ".orchestration_workflow": ("OrchestrationWorkflowController",),
    ".orchestration_workflow_runtime": (
        "BoundedWorkflowRuntime",
        "workflow_max_active",
        "WorkflowRuntimeShutdownParticipant",
    ),
    ".system_resource_observer": ("default_resource_counter_source",),
    ".tts_application_services": ("build_tts_application_service_bindings",),
    ".served_ui": ("make_server_from_checkpoint",),
    ".settings_application_services": (
        "build_settings_application_service_bindings",
        "first_party_scope_authorizer",
    ),
    ".settings_authority": ("SettingsAuthority",),
    ".shared_dependency_graph": ("SharedPythonGraph",),
    ".remote_ingress": (
        "RemoteIngressAuthority",
        "RemoteIngressBindPolicy",
        "RemoteIngressConfiguration",
        "RemoteIngressLimits",
        "load_remote_ingress_configuration",
    ),
    ".vme_project_store": ("AgentRockoVmeProjectStore",),
    ".vme_application_services": (
        "VmeApplicationAuthority",
        "build_vme_application_service_bindings",
        "build_vme_render_application_service_binding",
    ),
    ".vme_audio_generation": (
        "VmeAudioGenerationRuntime",
        "build_vme_audio_application_service_binding",
    ),
    ".vme_fluidsynth": ("VmeFluidSynthRenderer",),
    ".qualified_native_component": ("resolve_qualified_native_component_lock",),
    ".vme_beat_analysis": (
        "VmeBeatAnalysisRuntime",
        "VmeBeatShutdownParticipant",
        "build_vme_beat_analysis_application_service_binding",
    ),
    ".vme_render_runtime": (
        "VmeProjectRenderRuntime",
        "VmeRenderShutdownParticipant",
    ),
    ".render_completion_delivery": ("RenderCompletionDelivery",),
    ".comfy_completion_delivery": ("ComfyCompletionDelivery",),
    ".production_stage_delivery": ("ProductionStageDelivery",),
    ".vme_speech_runtime": (
        "VmeSpeechBatchRuntime",
        "VmeSpeechShutdownParticipant",
    ),
    ".creator_production": (
        "CreatorProductionRuntime",
        "CreatorProductionShutdownParticipant",
    ),
    ".vme_transcription": ("build_vme_transcription_application_service_binding",),
    ".workspace_experiment_application_services": ("build_workspace_experiment_application_service_bindings",),
    ".workspace_experiments": (
        "WorkspaceExperimentAuthority",
        "open_workspace_experiment_authority",
    ),
}
_LAZY_IMPORTS: dict[str, tuple[str, str]] = {
    name: (module, name) for module, names in _LAZY_MODULES.items() for name in names
}


def _resolve(name: str) -> Any:
    """The value of one lazily imported name, imported on first use. A value this module already holds (an earlier
    resolve, or a test's monkeypatch or patch) wins, exactly as it would over an eager import."""
    namespace = globals()
    try:
        return namespace[name]
    except KeyError:
        pass
    try:
        module_name, attribute = _LAZY_IMPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    value = getattr(importlib.import_module(module_name, __package__), attribute)
    return namespace.setdefault(name, value)


def __getattr__(name: str) -> Any:
    if name in _LAZY_IMPORTS:
        return _resolve(name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_IMPORTS))


def _load_lazy(*names: str) -> None:
    """Bind the named lazy imports (every one when none is named, in the original import order) before a function
    uses them by bare name. A name a test already patched keeps its patched value."""
    for name in names or tuple(_LAZY_IMPORTS):
        _resolve(name)


logger = logging.getLogger(__name__)


def _embedded_engines_enabled() -> bool:
    return os.environ.get("AR_ENABLE_EMBEDDED_ENGINES", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _build_generic_omni_manager(
    composition: DistroRuntimeComposition,
    source_root: Path,
) -> OmniPrivateWorkerManager | None:
    """Join generic Omni workers to the one existing H1/H2 composition."""

    _load_lazy("OmniPrivateWorkerManager")
    if composition.resource_broker is None:
        return None
    default_cache_root = (
        Path("/var/cache/agent-rocko")
        if os.name == "posix"
        else composition.state_root.parent / "cache"
    )
    return OmniPrivateWorkerManager(
        source_root=source_root,
        state_root=composition.state_root,
        cache_root=Path(os.environ.get("AR_CACHE_ROOT", str(default_cache_root))),
        run_root=composition.run_root,
        log_root=composition.log_root,
        containment=composition.containment,
        worker_lifecycle=composition.private_workers,
        resource_broker=composition.resource_broker,
        resource_owner_instance_id=composition.instance_id,
        python_executable=base_interpreter(),
        operation_log=composition.operation_log,
    )


def _build_vme_fluidsynth_renderer(
    composition: DistroRuntimeComposition,
    native_service: NativeComponentProductService,
    pack_service: QualifiedComponentPackManager,
) -> VmeFluidSynthRenderer | None:
    """Bind exact managed assets without loading or installing the synthesizer."""
    _load_lazy(
        "ResourceGovernedNativeProcessRunner",
        "VmeFluidSynthRenderer",
        "resolve_qualified_native_component_lock",
    )
    if composition.resource_broker is None or composition.containment is None:
        return None
    entry = next((item for item in native_service.catalog["components"]
                  if item["id"] == "vme.audio.fluidsynth"), None)
    if (entry is None or entry["install_method"] != "native_archive"
            or entry["target"]["qualification_status"] != "qualified"):
        return None
    _, lock = resolve_qualified_native_component_lock(entry["target"]["source"])
    if (lock.component_id, lock.target_version, lock.target_ref) != (
        entry["id"], entry["target"]["version"], entry["target"]["ref"]
    ):
        raise ValueError("FluidSynth catalog identity differs from its native lock")
    return VmeFluidSynthRenderer(
        process_runner=ResourceGovernedNativeProcessRunner(
            composition.resource_broker, composition.log_root / "vme-midi-native",
            containment=composition.containment,
        ),
        native_lock=lock,
        native_root=native_service.install_root / "components/vme.audio.fluidsynth",
        soundfont_manager=pack_service,
    )


def _pack_payload_home(store_root: Path, operation_log: Any) -> Any:
    from .payload_home import PayloadHome, enabled
    if not enabled():
        return None
    return PayloadHome.from_environment(store_root=store_root, operation_log=operation_log)


def _build_component_pack_service(
    composition: DistroRuntimeComposition,
    optional_component_state: OptionalComponentStateAuthority,
    product_artifacts: ProductArtifactStore,
    hugging_face_access: HuggingFaceAccess | None = None,
) -> QualifiedComponentPackManager:
    """Bind qualified pack cache acquisition to the live product H2 authority."""

    _load_lazy(
        "ComponentPackResourceRequestFactory",
        "HttpsComponentPackDownloader",
        "QualifiedComponentPackAcquirer",
        "QualifiedComponentPackManager",
        "QualifiedPackCacheProvider",
        "load_component_pack_locks",
    )
    default_cache_root = (
        Path("/var/cache/agent-rocko")
        if os.name == "posix"
        else composition.state_root.parent / "cache"
    )
    pack_cache_root = (
        Path(os.environ.get("AR_CACHE_ROOT", str(default_cache_root))).resolve(
            strict=False
        )
        / "component-packs"
    )
    locks = load_component_pack_locks()
    catalog_entry_ids = frozenset(
        item["id"]
        for collection in ("components", "shared_dependency_groups")
        for item in optional_component_state.catalog[collection]
    )
    uncataloged = set(locks) - catalog_entry_ids
    if uncataloged:
        from sysconfig import get_path as _sysconfig_get_path
        from .component_packs import (
            load_component_pack_locks as _load_pack_locks_from_dir,
        )

        source_owned_dir = Path(__file__).with_name("creator_data") / "component-packs"
        base_candidates = (
            Path(__file__).resolve().parents[2] / "config/product/component-packs",
            Path(_sysconfig_get_path("data")) / "agent_rocko_config/product/component-packs",
            Path("/usr/local/share/agent-rocko/source/config/product/component-packs"),
        )
        base_dir = next(
            (item for item in base_candidates if item.exists()), base_candidates[0]
        )
        base_ids = (
            set(_load_pack_locks_from_dir(base_dir))
            if base_dir.is_dir() and not base_dir.is_symlink()
            else set()
        )
        source_owned_only_ids = (
            set(_load_pack_locks_from_dir(source_owned_dir)) - base_ids
            if source_owned_dir.is_dir() and not source_owned_dir.is_symlink()
            else set()
        )
        deferred_source_owned = uncataloged & source_owned_only_ids
        if deferred_source_owned:
            locks = {
                entry_id: lock
                for entry_id, lock in locks.items()
                if entry_id not in deferred_source_owned
            }
    broker = composition.resource_broker
    configuration = composition.resource_configuration
    if (broker is None) != (configuration is None):
        raise RuntimeError(
            "component-pack composition requires matching H2 broker and configuration"
        )

    acquirer = None
    request_factory = None
    reason = "h2_disabled"
    if broker is not None and configuration is not None:
        download_profile = configuration.activity_resources.get("component_download")
        if download_profile is None:
            reason = "component_download_profile_unavailable"
        elif configuration.lease_duration_seconds < 6:
            reason = "component_download_lease_too_short"
        else:
            acquirer = QualifiedComponentPackAcquirer(
                cache_root=pack_cache_root,
                broker=broker,
                operation_log=composition.operation_log,
                downloader_factory=lambda hosts: HttpsComponentPackDownloader(
                    allowed_redirect_hosts=hosts,
                    hugging_face_token=(
                        hugging_face_access.token()
                        if hugging_face_access is not None else None
                    ),
                ),
            )
            request_factory = ComponentPackResourceRequestFactory(
                owner_instance_id=configuration.owner_instance_id,
                requested=download_profile,
                lease_duration_ns=(
                    configuration.lease_duration_seconds * 1_000_000_000
                ),
            )
            reason = "ready" if locks else "ready_no_qualified_locks"

    from .isolated_python_runtime import compose_python_assembler
    from .component_packs import component_pack_artifact_stores
    pack_artifacts, legacy_artifacts = component_pack_artifact_stores(
        composition.state_root, product_store=product_artifacts
    )

    manager = QualifiedComponentPackManager(
        state_authority=optional_component_state,
        artifact_store=pack_artifacts,
        legacy_artifact_store=legacy_artifacts,
        install_root=composition.state_root / "component-pack-views",
        locks=locks,
        artifact_provider=QualifiedPackCacheProvider(
            pack_cache_root,
            bundled_roots=(
                Path(__file__).resolve().parents[2],
                Path("/usr/local/share/agent-rocko/source"),
            ),
            # Baby step 8 (W2): None when AR_PAYLOAD_HOME is 0; its store is the native cache's (<cache>/artifacts).
            payload_home=_pack_payload_home(pack_cache_root.parent / "artifacts", composition.operation_log),
        ),
        operation_log=composition.operation_log,
        acquirer=acquirer,
        acquisition_request_factory=request_factory,
        python_assembler=compose_python_assembler(composition),
    )
    acquisition_available = acquirer is not None
    composition.operation_log.emit(
        level=("INFO" if acquisition_available else "WARNING"),
        event_type="components.pack.acquisition.composed",
        component="component-packs",
        message="Composed the qualified general component-pack acquisition boundary.",
        correlation={"distro_instance_id": composition.instance_id},
        details={
            "acquisition_available": acquisition_available,
            "qualified_pack_count": len(locks),
            "reason": reason,
            "h2_broker_available": broker is not None,
            "component_download_profile_available": (
                configuration is not None
                and "component_download" in configuration.activity_resources
            ),
        },
        outcome="ready" if acquisition_available else "deferred",
        durable=True,
    )
    return manager


def _add_repository_input_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repository-root",
        default=str(Path.cwd()),
        help="repository root recorded when a new checkpoint is created",
    )
    parser.add_argument(
        "--inspection-path",
        action="append",
        dest="inspection_paths",
        help="bounded path owned by the repository assignment; repeat as needed",
    )
    parser.add_argument(
        "--inspection-artifact",
        type=Path,
        help="JSON file path or inline JSON for the external inspection artifact",
    )
    parser.add_argument(
        "--worker-result-artifact",
        type=Path,
        help="JSON file path or inline JSON for the external worker result artifact",
    )
    parser.add_argument(
        "--verification",
        type=Path,
        help="JSON file path or inline JSON for the authoritative verification observation",
    )
    parser.add_argument(
        "--review-verdict",
        type=Path,
        help="JSON file path or inline JSON containing the independent ReviewVerdict",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-rocko")
    subparsers = parser.add_subparsers(dest="command", required=True)
    legacy_validate = subparsers.add_parser(
        "validate", help="validate the Agent Rocko product manifest"
    )
    legacy_validate.add_argument(
        "manifest_path", nargs="?", default=DEFAULT_PRODUCT_MANIFEST_PATH
    )

    product = subparsers.add_parser("product", help="installed product commands")
    product_subparsers = product.add_subparsers(dest="product_command", required=True)
    product_validate = product_subparsers.add_parser(
        "validate", help="validate the Agent Rocko product manifest"
    )
    product_validate.add_argument(
        "manifest_path", nargs="?", default=DEFAULT_PRODUCT_MANIFEST_PATH
    )
    product_doctor = product_subparsers.add_parser(
        "doctor", help="run bounded backend product diagnostics"
    )
    product_doctor.add_argument(
        "--mode", choices=("auto", "source", "installed"), default="auto"
    )
    product_doctor.add_argument("--format", choices=("json", "text"), default="json")
    product_updates = product_subparsers.add_parser(
        "updates", help="plan optional component installs and updates without executing"
    )
    product_updates.add_argument("component_ids", nargs="*")
    product_updates.add_argument("--confirm-expensive", action="store_true")
    product_component = product_subparsers.add_parser(
        "component",
        help="review, install, or release an exact optional native component",
    )
    product_component_subparsers = product_component.add_subparsers(
        dest="component_command", required=True
    )
    component_plan = product_component_subparsers.add_parser(
        "plan", help="print a non-executing exact component plan for review"
    )
    component_plan.add_argument("component_id")
    component_install = product_component_subparsers.add_parser(
        "install", help="execute one saved exact component plan"
    )
    component_install.add_argument("component_id")
    component_install.add_argument("--plan", required=True, type=Path)
    component_install.add_argument("--operation-id", required=True)
    component_install.add_argument("--confirm", action="store_true")
    component_install.add_argument(
        "--timeout-seconds",
        type=int,
        choices=range(1, 1801),
        default=300,
        metavar="1..1800",
    )
    component_release_plan = product_component_subparsers.add_parser(
        "release-plan", help="print a non-executing exact component release plan"
    )
    component_release_plan.add_argument("component_id")
    component_release = product_component_subparsers.add_parser(
        "release", help="execute one saved exact component release plan"
    )
    component_release.add_argument("component_id")
    component_release.add_argument("--plan", required=True, type=Path)
    component_release.add_argument("--operation-id", required=True)
    component_release.add_argument("--confirm", action="store_true")
    product_diagnostics = product_subparsers.add_parser(
        "diagnostics", help="create a bounded redacted diagnostic ZIP"
    )
    product_diagnostics.add_argument("--output", required=True, type=Path)
    product_diagnostics.add_argument(
        "--mode", choices=("auto", "source", "installed"), default="auto"
    )
    product_diagnostics.add_argument(
        "--log-records",
        type=int,
        choices=range(1, 1001),
        default=500,
        metavar="1..1000",
    )

    foundation = subparsers.add_parser("foundation", help="foundation commands")
    foundation_subparsers = foundation.add_subparsers(
        dest="foundation_command", required=True
    )
    foundation_validate = foundation_subparsers.add_parser(
        "validate", help="compatibility alias for product manifest validation"
    )
    foundation_validate.add_argument(
        "manifest_path", nargs="?", default=DEFAULT_PRODUCT_MANIFEST_PATH
    )
    operation = subparsers.add_parser("operation", help="operation commands")
    operation_subparsers = operation.add_subparsers(
        dest="operation_command", required=True
    )
    operation_run = operation_subparsers.add_parser(
        "run", help="run one restartable assignment"
    )
    operation_run.add_argument("--checkpoint", required=True, type=Path)
    operation_run.add_argument(
        "--allow-synthetic-demo",
        action="store_true",
        help="use explicit synthetic evidence for foundation demonstrations only",
    )
    _add_repository_input_arguments(operation_run)
    operation_resume = operation_subparsers.add_parser(
        "resume", help="resume one interrupted assignment checkpoint"
    )
    operation_resume.add_argument("--checkpoint", required=True, type=Path)
    operation_resume.add_argument(
        "--allow-synthetic-demo",
        action="store_true",
        help="resume using explicit synthetic evidence for foundation demonstrations only",
    )
    _add_repository_input_arguments(operation_resume)
    operation_status = operation_subparsers.add_parser(
        "status", help="inspect checkpoint status without advancing lifecycle"
    )
    operation_status.add_argument(
        "--checkpoint", required=True, type=Path, help="path to checkpoint file"
    )
    operation_status.add_argument("--format", choices=("json", "text"), default="json")
    ui = subparsers.add_parser("ui", help="served UI commands")
    ui_subparsers = ui.add_subparsers(dest="ui_command", required=True)
    ui_serve = ui_subparsers.add_parser(
        "serve", help="serve one repository checkpoint projection on loopback"
    )
    ui_serve.add_argument("--checkpoint", required=True, type=Path)
    ui_serve.add_argument(
        "--host", choices=(DEFAULT_AGENT_ROCKO_HOST,), default=DEFAULT_AGENT_ROCKO_HOST
    )
    ui_serve.add_argument("--port", type=int, default=DEFAULT_AGENT_ROCKO_PORT)
    serve = subparsers.add_parser(
        "serve", help="serve the unified Agent Rocko ingress on its stable port"
    )
    serve.add_argument("--checkpoint", required=True, type=Path)
    serve.add_argument("--host", default=DEFAULT_AGENT_ROCKO_HOST)
    serve.add_argument("--port", type=int, default=DEFAULT_AGENT_ROCKO_PORT)
    serve.add_argument("--tls-cert", type=Path)
    serve.add_argument("--tls-key", type=Path)
    serve.add_argument("--trusted-reverse-proxy", action="store_true")
    remote_client = subparsers.add_parser(
        "remote-client", help="manage scoped remote API client credentials"
    )
    remote_client_subparsers = remote_client.add_subparsers(
        dest="remote_client_command", required=True
    )
    client_issue = remote_client_subparsers.add_parser(
        "issue", help="issue a one-time bearer token"
    )
    client_issue.add_argument("--credential-id", required=True)
    client_issue.add_argument("--principal-id", required=True)
    client_issue.add_argument("--scope", dest="scopes", action="append", required=True)
    client_issue.add_argument("--expires-seconds", type=int)
    client_issue.add_argument("--requests-per-minute", type=int)
    client_issue.add_argument("--request-bytes-per-minute", type=int)
    client_issue.add_argument("--max-concurrent", type=int)
    client_revoke = remote_client_subparsers.add_parser(
        "revoke", help="revoke one remote API credential"
    )
    client_revoke.add_argument("credential_id")
    remote_client_subparsers.add_parser(
        "list", help="list secret-free remote API credential metadata"
    )
    distro = subparsers.add_parser(
        "distro", help="whole Agent Rocko distro lifecycle commands"
    )
    distro_subparsers = distro.add_subparsers(dest="distro_command", required=True)
    distro_subparsers.add_parser(
        "shutdown", help="stop every process owned by the exact distro instance"
    )
    return parser


def _diagnostic(exc: Exception, manifest_path: str) -> str:
    if isinstance(exc, ProductManifestValidationError):
        issue = exc.issues[0] if exc.issues else None
        return (
            f"{issue.path}: {issue.message}"
            if issue
            else "product manifest validation failed"
        )
    if isinstance(exc, json.JSONDecodeError):
        return f"invalid JSON: line {exc.lineno} column {exc.colno}"
    if isinstance(exc, FileNotFoundError):
        return f"product manifest not found: {manifest_path}"
    return str(exc) or exc.__class__.__name__


def _load_json_object(path: Path | None, label: str) -> Any:
    if path is None:
        return None
    try:
        value = read_bounded_json(path)
    except OSError as exc:
        try:
            value = loads_bounded_json(str(path))
        except (UnicodeError, json.JSONDecodeError, BoundedJsonError):
            raise ValueError(f"{label} cannot be read: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"invalid {label} JSON: line {exc.lineno} column {exc.colno}"
        ) from exc
    except (UnicodeError, BoundedJsonError) as exc:
        raise ValueError(f"invalid {label} JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} JSON must be an object")
    return value


def _load_review_verdict(path: Path | None) -> Any:
    return _load_json_object(path, "review verdict")


def _product_operations_context(requested_mode: str) -> dict[str, Any]:
    _load_lazy("OptionalComponentStateAuthority")
    marker = Path("/etc/agent-rocko-release")
    mode = (
        "installed"
        if requested_mode == "auto" and marker.is_file()
        else "source"
        if requested_mode == "auto"
        else requested_mode
    )
    source_root = Path(__file__).resolve().parents[2]
    if mode == "installed":
        project_root = Path(
            os.environ.get("AR_INSTALLED_SOURCE", "/usr/local/share/agent-rocko/source")
        )
        state_root = Path(os.environ.get("AR_STATE_ROOT", "/var/lib/agent-rocko"))
        log_root = Path(os.environ.get("AR_LOG_ROOT", "/var/log/agent-rocko"))
    else:
        project_root = source_root
        state_root = Path(os.environ.get("AR_STATE_ROOT", str(source_root / "state")))
        log_root = Path(os.environ.get("AR_LOG_ROOT", str(source_root / "logs")))
    operation_log = (
        OperationDebugLog(log_root)
        if log_root.is_dir() and not log_root.is_symlink()
        else None
    )
    component_path = state_root / "components" / "installed-state.json"
    optional_state = (
        OptionalComponentStateAuthority(
            state_root,
            operation_log=operation_log,
        )
        if component_path.is_file() and not component_path.is_symlink()
        else None
    )
    return {
        "mode": mode,
        "project_root": project_root,
        "state_root": state_root,
        "log_root": log_root,
        "marker": marker,
        "operation_log": operation_log,
        "optional_state": optional_state,
    }


def _default_state_root() -> Path:
    default = (
        Path("/var/lib/agent-rocko") if os.name == "posix" else Path.cwd() / "state"
    )
    return Path(os.environ.get("AR_STATE_ROOT", str(default))).resolve(strict=False)


def _remote_ingress_database() -> Path:
    return _default_state_root() / "ingress" / "remote-clients.sqlite3"


def _configured_remote_ingress_authority(
    database_path: Path,
    *,
    audit_sink=None,
) -> tuple[RemoteIngressAuthority, RemoteIngressConfiguration]:
    _load_lazy("RemoteIngressAuthority", "load_remote_ingress_configuration")
    configuration = load_remote_ingress_configuration()
    authority = RemoteIngressAuthority(
        database_path,
        replay_ttl_ns=configuration.replay_ttl_ns,
        max_clock_skew_ns=configuration.max_clock_skew_ns,
        default_timeout_ms=configuration.default_timeout_ms,
        max_timeout_ms=configuration.max_timeout_ms,
        audit_sink=audit_sink,
    )
    return authority, configuration


def _remote_ingress_audit_sink(operation_log: OperationDebugLog):
    def emit(event: Mapping[str, Any]) -> None:
        rejected = event.get("outcome") in {
            "rejected",
            "authentication_rejected",
            "stale",
            "failed",
        }
        raw_details = dict(event.get("details") or {})
        extra: dict[str, Any] = {}
        if rejected and raw_details.pop("failure_passed_on", False) is True:
            from .log_failure import code_kind, passed_on_fields
            code = _audit_code(event.get("error_code"))
            status = raw_details.get("status") if type(raw_details.get("status")) is int else 0
            kind = code_kind(code) or ("resource" if status == 429 else "internal" if 500 <= status <= 599 else None)
            extra = passed_on_fields(code, kind)
        operation_log.emit(
            level="WARNING" if rejected else "INFO",
            event_type=str(event["event_type"]),
            component="remote.ingress",
            message="Processed one bounded remote ingress authority event.",
            correlation={
                "credential_id": event.get("credential_id"),
                "principal_id": event.get("principal_id"),
                "request_id": event.get("request_id"),
            },
            details={
                "error_code": event.get("error_code"),
                **raw_details,
                **extra,
            },
            outcome=str(event["outcome"]),
            duration_ms=event.get("duration_ms"),
            durable=rejected,
        )

    return emit


# Source338a (B6): what a request declares that makes it read-only. Its rows, when it also succeeded locally with no
# operation of its own, go to the read log; a change (send, Cancel, a settings save, an approval) never does.
READ_ONLY_METHODS = frozenset({"GET", "HEAD"})
READ_LOG_FOLDER = "reads"
_READ_LOGS: dict[str, OperationDebugLog] = {}
# Source338a (L9): the GETs that change state. Their page and service rows stay in the main log whatever the outcome.
# Every other GET route of the service catalog is one that only reads (GET_ONLY_READS, read handler by handler); a test
# walks the page transport's route table and holds that each GET route is in exactly one of the two.
GET_CHANGES_STATE = {
    "implementation.read": ("/api/v1/implementation", "action refresh reconciles the capability graph"),
    "history.read": ("/api/v1/history", "actions refresh and refresh_execution rebuild the history archives"),
    "components.read": ("/api/v1/components", "action runtime_update_check starts an update-check job"),
    "ui.session": ("/api/ui/session", "opening the page's session issues or resumes it and saves the person's time "
                                      "zone (the page transport's own GET, outside the service catalog)"),
}
GET_ONLY_READS = frozenset({
    "apps.read", "artifacts.content", "artifacts.read", "canvases.read", "capabilities.discover", "contracts.read", "logs.read",
    "models.catalog", "observability.read", "operations.read", "orchestrators.read", "product.state",
    "product.state.supplemental", "publications.read", "resources.read", "server.client", "server.read",
    "settings.read", "skills.routes.read", "system.health", "workspaces.read",
})
_GET_CHANGES_STATE_PATHS = frozenset(path for path, _ in GET_CHANGES_STATE.values())
# Source340a: what happens to the rows of the page's own timed reads (marked by the page, first_party_ui's poll
# header; a person's click is never marked). own_log (as before poll1): the read log, now including the
# marked component reads that stayed in the main log. sampled (the default since poll1): the read log, one row per
# kind of poll a minute, with
# how many were left out. off: not written. A poll that fails or is refused is never a poll row: it stays in the main
# log. Settings exports it at start, and a save in this process sets it again (_page_poll_rows_saved).
PAGE_POLL_ROWS_ENV = "AR_LOG_PAGE_POLL_ROWS"
PAGE_POLL_ROWS = ("own_log", "sampled", "off")
PAGE_POLL_SAMPLE_SECONDS = 60.0
_GET_CHANGES_STATE_BY_PATH = {path: capability for capability, (path, _) in GET_CHANGES_STATE.items()}


def _page_poll_allowed(path: str, query: str) -> bool:
    """Source340a (R14): the server decides which marked GETs are page polls, not the header. A GET to one of the
    GETs that change state is a poll only when its query names exactly one action, and that action is in the declared
    routine-read list for that capability (application_services._ROUTINE_AUDIT_READ_ACTIONS: this is how
    /api/v1/components with runtime_updates qualifies). Every other GET path may be a poll."""
    from urllib.parse import parse_qs

    from .application_services import _ROUTINE_AUDIT_READ_ACTIONS
    capability = _GET_CHANGES_STATE_BY_PATH.get(path)
    if capability is None:
        return True
    actions = parse_qs(query or "", keep_blank_values=True).get("action", [])
    return len(actions) == 1 and actions[0] in _ROUTINE_AUDIT_READ_ACTIONS.get(capability, ())


set_page_poll_rule(_page_poll_allowed)


def _log_detail_level() -> str:
    """Source341a: the log detail level in force for this run, as log_detail read it at start."""
    from .log_detail import LEVEL
    return LEVEL


def _page_poll_rows_mode() -> str:
    from .harness_settings_live import live_env  # The saved choice now (a start-up override still wins).
    value = live_env(PAGE_POLL_ROWS_ENV, "page_poll_rows") or ""
    return value if value in PAGE_POLL_ROWS else "sampled"  # poll1: the default; a saved choice wins.


class _PagePollRows:
    """Source340a: the one decision for a page-poll row, shared by the page's and the services' rows. admit() gives
    the details to add to a row that is written, or None for a row left out."""

    def __init__(self, mode: str) -> None:
        self.mode = mode if mode in PAGE_POLL_ROWS else "sampled"  # poll1: the default.
        self._lock = threading.Lock()
        self._last: dict[tuple, float] = {}
        self._skipped: dict[tuple, int] = {}

    def admit(self, key: tuple) -> dict | None:
        if self.mode == "own_log":
            return {}
        if self.mode == "off":
            return None
        now = time.monotonic()
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < PAGE_POLL_SAMPLE_SECONDS:
                self._skipped[key] = self._skipped.get(key, 0) + 1
                return None
            if len(self._last) >= 512 and key not in self._last:
                self._last.clear()  # Bounded: a new minute for every kind of poll.
                self._skipped.clear()
            self._last[key] = now
            skipped = self._skipped.pop(key, 0)
        return {"poll_rows_left_out": skipped} if skipped else {}


_PAGE_POLLS = _PagePollRows(_page_poll_rows_mode())


def _page_poll_rows_saved() -> None:
    """After a save in this process: the page-poll rows follow the saved choice, without a restart."""
    _PAGE_POLLS.mode = _page_poll_rows_mode()


def _follow_page_poll_rows() -> None:
    from .harness_settings_live import on_change
    on_change(_page_poll_rows_saved, ("page_poll_rows",))


_follow_page_poll_rows()


def _ui_poll_row(event: Mapping[str, Any]) -> bool:
    """Source340a: a page row of a GET the server admitted as a page poll, that was admitted or completed below 400."""
    details = event.get("details") or {}
    if details.get("poll") is not True or details.get("method") not in READ_ONLY_METHODS:
        return False
    if event.get("event_type") == "ui.request.admitted":
        return event.get("outcome") == "admitted"
    status = details.get("status")
    return (event.get("event_type") == "ui.request.completed" and event.get("outcome") == "completed"
            and type(status) is int and status < 400)


def _read_log(operation_log: OperationDebugLog | None) -> OperationDebugLog | None:
    """Source338a (B6): the one read log beside the main log (`<log root>/reads/`, the same rotation and limits),
    shared by both sinks below. None without a main log."""
    if operation_log is None:
        return None
    root = os.path.join(str(operation_log.log_root), READ_LOG_FOLDER)
    if root not in _READ_LOGS:
        _READ_LOGS[root] = OperationDebugLog(root)
    return _READ_LOGS[root]


LOG_HELPER_STOP_SECONDS = 2.0


def _start_log_index(operation_log: OperationDebugLog | None, *, post_ready_delay: float = 0.0):
    """Source340a: the retention rule files for the main and read log folders, then the search index over both logs,
    on its own thread. Every row either log writes only wakes it (a flag); it reads the files itself. Its rows
    (started, caught up, trimmed, its failures at most once a minute) go to the main log. The settings in force are
    written once here. None without a main log; a failure to start costs the search only (logs.read then scans, and
    says so)."""
    if operation_log is None:
        return None
    from .operation_debug_log import (RETENTION_RULE_UNREADABLE, log_disk_cap_bytes, log_history_days,
                                      read_retention_rule, write_retention_rule)
    history_days = log_history_days()
    rules = {}
    for share, folder in (("main", operation_log.log_root), ("reads", operation_log.log_root / READ_LOG_FOLDER)):
        try:
            write_retention_rule(folder, history_days, log_disk_cap_bytes(share))
            rules[share] = "age_and_cap"
        except Exception as error:  # Said in the row below: the rule the folder now has, as its writers read it.
            try:
                found = read_retention_rule(folder)
            except Exception:
                found = RETENTION_RULE_UNREADABLE
            if found is None:
                in_force = "count"
            elif found == RETENTION_RULE_UNREADABLE:
                in_force = "unreadable rule file (nothing removed)"
            else:
                in_force = f"older age_and_cap ({found[0]} days, cap {found[1]} bytes)"
            rules[share] = in_force + " (rule file not written: " + type(error).__name__ + ")"
    try:
        operation_log.emit(level="INFO", event_type="operation_log.settings", component="operation-log",
                           message="AR's log settings in force for this run (Settings; a saved change applies at once)",
                           details={"history_days": history_days,
                                    "cap_mb": {share: log_disk_cap_bytes(share) // (1024 * 1024)
                                               for share in ("main", "reads", "index")},
                                    "retention": rules, "page_poll_rows": _PAGE_POLLS.mode,
                                    "log_detail": _log_detail_level()}, outcome="observed")
    except Exception:
        pass
    started_index = []  # The search index once it starts: a saved change sets its part too.
    _follow_log_settings(operation_log, history_days, started_index)
    try:
        from .log_index import LogIndex

        def report(event_type: str, message: str, details: dict) -> None:
            # Source345a: an index query that ran out of time is degraded too (less was found, or the scan answered).
            degraded = event_type in ("log_index.failures", "log_index.query_timed_out")
            operation_log.emit(level="WARNING" if degraded else "INFO",
                               event_type=event_type, component="operation-log.index", message=message,
                               details=details, outcome="degraded" if degraded else "observed")
        index = LogIndex(operation_log.log_root, report=report)
        operation_log.add_record_sink(index.wake)
        read_log = _read_log(operation_log)
        if read_log is not None:
            read_log.add_record_sink(index.wake)
        index.hold(post_ready_delay=post_ready_delay)  # Source342a (X1): hold until AR serves, plus optional cold-boot settle.
        index.start()
        started_index.append(index)
        return index
    except Exception as error:
        try:
            operation_log.emit(level="WARNING", event_type="log_index.start_failed", component="operation-log.index",
                               message="The log search index could not start; log searches scan the files",
                               details={"error": type(error).__name__}, outcome="degraded")
        except Exception:
            pass
        return None


def _follow_log_settings(operation_log: OperationDebugLog, history_days: int, started_index: list) -> None:
    """The owner (2026-11-24): a saved change of the days of log history or the logs' disk cap applies without a
    restart. After a save in this process (harness_settings_live) the rule files every log writer reads at rotation
    are written again with the saved values, and the search index takes its part. The two rule files change together:
    when the second cannot be written, the first gets its old rule back, and the save is answered with the fields not
    applied and which rule each folder has (harness_settings_live.NotApplied)."""
    from .harness_settings_live import NotApplied, on_change
    from .operation_debug_log import (RETENTION_RULE_NAME, log_disk_cap_bytes, log_history_days, read_retention_rule,
                                      write_retention_rule)
    shares = ("main", "reads", "index")
    in_force = [(history_days, {share: log_disk_cap_bytes(share) for share in shares})]

    def saved() -> None:
        days = log_history_days()
        caps = {share: log_disk_cap_bytes(share) for share in shares}
        if (days, caps) == in_force[0]:
            return
        folders = (("main", operation_log.log_root), ("reads", operation_log.log_root / READ_LOG_FOLDER))
        try:
            before = {share: read_retention_rule(folder) for share, folder in folders}
        except Exception as error:
            raise NotApplied("the log rule files could not be read (" + type(error).__name__ + "); both keep the "
                             "rule in force; the change applies at the next start") from error
        written = []
        try:
            for share, folder in folders:
                write_retention_rule(folder, days, caps[share])
                written.append((share, folder))
        except Exception as error:
            state = []
            for share, folder in written:  # Put the old rule back, so both folders keep one rule.
                old = before[share]
                try:
                    if isinstance(old, tuple):
                        write_retention_rule(folder, *old)
                    elif old is None:
                        (folder / RETENTION_RULE_NAME).unlink(missing_ok=True)
                    else:
                        raise ValueError("its old rule file was unreadable")
                except Exception:
                    state.append(f"the {share} log already has the new rule and the other log the old one")
            raise NotApplied("the log rule files could not be written (" + type(error).__name__ + "); "
                             + ("; ".join(state) or "both keep the rule in force")
                             + "; the change applies at the next start") from error
        for index in started_index:
            index.history_ns = days * 86400 * 10**9
            index.cap_bytes = caps["index"]
        in_force[0] = (days, caps)
        try:
            operation_log.emit(level="INFO", event_type="operation_log.settings", component="operation-log",
                               message="AR's log settings changed in Settings; they apply now",
                               details={"history_days": days, "cap_mb": {share: caps[share] // (1024 * 1024)
                                                                         for share in shares}}, outcome="observed")
        except Exception:
            pass  # Applied; only the row about it is missing.

    on_change(saved, ("log_history_days", "log_disk_cap_mb"))


# Wave 5: bounded retention for the global resource database. The first pass
# waits until startup has settled; each pass deletes small batches in short
# write transactions, and a busy database simply waits for the next run.
RESOURCE_RETENTION_FIRST_DELAY_SECONDS = 90.0
RESOURCE_RETENTION_INTERVAL_SECONDS = 3600.0
RESOURCE_RETENTION_BUSY_RETRY_SECONDS = 300.0
RESOURCE_RETENTION_PASSES = 100


def _start_resource_retention(broker: Any, stop: threading.Event) -> threading.Thread | None:
    """Prune old terminal resource history in the background until ``stop``."""
    prune = getattr(broker, "prune_retention", None)
    if not callable(prune):
        return None

    def run() -> None:
        delay = RESOURCE_RETENTION_FIRST_DELAY_SECONDS
        while not stop.wait(delay):
            delay = RESOURCE_RETENTION_INTERVAL_SECONDS
            try:
                result = prune(max_passes=RESOURCE_RETENTION_PASSES, stop=stop)
            except Exception as error:
                try:
                    from .log_failure_note import note_failure
                    note_failure("resources.retention_failed",
                                 "Old resource history could not be pruned; it is retried later.",
                                 component="global_resource_broker", error=error,
                                 code="resources.retention_failed")
                except Exception:
                    pass
                continue
            if isinstance(result, Mapping) and result.get("status") == "busy":
                delay = RESOURCE_RETENTION_BUSY_RETRY_SECONDS

    thread = threading.Thread(target=run, name="ar-resource-retention", daemon=True)
    try:
        thread.start()
    except RuntimeError:
        return None
    return thread


def _stop_log_helpers(sink_queue, index) -> None:
    """Source340a (R15): at the app's ordinary shutdown, drain the observability sink's queue and stop the search
    index, each bounded (LOG_HELPER_STOP_SECONDS) and never able to hold the shutdown longer. Rows still queued at the
    bound are counted in one last row (the queue's own). Safe to call more than once."""
    for stop in (getattr(sink_queue, "close", None), getattr(index, "stop", None)):
        if stop is None:
            continue
        try:
            stop(LOG_HELPER_STOP_SECONDS)
        except Exception:
            pass


def _delivery_ties(workflow_runtime, workflow_id: str) -> list[tuple[str, str]]:
    """Source340a: the IDs a workflow's delivery root ties it to, each with its kind: the request's other workflows
    and its turns' workflows (workflow_id) and the turns' requests (request_id), read from the delivery journal.
    [] when the workflow has no root or the runtime is not up."""
    controller = getattr(workflow_runtime, "controller", None)
    journal = getattr(controller, "delivery_journal", None)
    if controller is None or journal is None:
        return []
    delivery = controller._journal(workflow_id).snapshot()["config"].get("completion_delivery")
    if not isinstance(delivery, Mapping) or not isinstance(delivery.get("root_id"), str):
        return []
    root = journal.root(delivery["root_id"])
    turns = root.get("turns") or {}
    return [*[("workflow_id", value) for value in list(root.get("workflows") or {})[:64]],
            *[("workflow_id", value) for value in list(turns)[:64]],
            *[("request_id", value) for value in list(turns.values())[:64] if isinstance(value, str)]]


def _ui_read_row(event: Mapping[str, Any]) -> bool:
    """A page request row of a read-only request that was admitted, or completed below 400 (L9: never one of the
    GETs that change state)."""
    details = event.get("details") or {}
    if details.get("path") in _GET_CHANGES_STATE_PATHS:
        return False
    if event.get("event_type") == "ui.request.admitted":
        return event.get("outcome") == "admitted" and details.get("method") in READ_ONLY_METHODS
    if event.get("event_type") == "ui.request.completed":
        status = details.get("status")
        return (event.get("outcome") == "completed" and details.get("method") in READ_ONLY_METHODS
                and type(status) is int and status < 400)
    return False


def _first_party_ui_audit_sink(operation_log: OperationDebugLog, read_log: OperationDebugLog | None = None,
                               first_page=None):
    def emit(event: Mapping[str, Any]) -> bool | None:
        if first_page is not None and event["event_type"] in ("ui.session.issued", "ui.session.resumed"):
            first_page.set()
        outcome = str(event["outcome"])
        rejected = outcome in {"rejected", "failed"}
        extra = {}
        if read_log is not None and _ui_poll_row(event):  # Source340a: page-poll rows, as the setting says.
            extra = _PAGE_POLLS.admit(("ui", event.get("event_type"), (event.get("details") or {}).get("path")))
            if extra is None:
                return
            target = read_log
        else:
            target = read_log if read_log is not None and _ui_read_row(event) else operation_log
        target.emit(
            level="WARNING" if rejected else "INFO",
            event_type=str(event["event_type"]),
            component="ui.first_party_session",
            message="Processed one bounded first-party UI session event.",
            correlation={
                "session_id": event.get("session_id"),
                "request_id": event.get("request_id"),
            },
            details={
                "error_code": event.get("error_code"),
                **dict(event.get("details") or {}),
                **extra,
            },
            outcome=outcome,
            duration_ms=event.get("duration_ms"),
            durable=rejected or outcome == "revoked",
        )
        return True  # ui1 (V1): the row is in the log (emit raises when it cannot write it).

    return emit


def _application_service_audit_sink(operation_log: OperationDebugLog):
    def emit(event: Mapping[str, Any], extra: Mapping[str, Any] | None = None) -> bool:
        event_type = str(event["event_type"])
        outcome = (
            "failed"
            if event_type.endswith(".failed")
            else "rejected"
            if event_type.endswith(".rejected")
            else "completed"
            if event_type.endswith(".completed")
            else "started"
        )
        refused_code = _audit_code(event.get("error_code")) if outcome in {"failed", "rejected"} else None
        # STEP1-D (D1, F1): a refusal inside the mediated executor's own call is handed back to the executor, which
        # always writes harness.tool.failed with the service's code and HTTP status: that row counts; this one passes
        # it on. Known from the registry's own audit field (ApplicationServiceContext.mediated_tool_call, set only by
        # the executor's projection), never from the request ID, which an HTTP caller sends itself.
        from_tool = refused_code is not None and event.get("mediated_tool_call") is True
        if from_tool:
            from .log_failure import code_kind, passed_on_fields
            status = event.get("http_status") if type(event.get("http_status")) is int else 0
            # F10: the kind as the executor's own row reads it (mediated_tool_execution._service_failure).
            kind = code_kind(refused_code) or ("resource" if status == 429 else "internal" if 500 <= status <= 599
                                               else None)
            extra = {**dict(extra or {}), **passed_on_fields(refused_code, kind)}
        elif refused_code is not None and event.get("failure_passed_on") is True:
            # chat1 (C3): the registry passed on a failure an inner row already counts (failure_mark).
            from .log_failure import passed_on_fields
            extra = {**dict(extra or {}),
                     **passed_on_fields(_audit_code(event.get("passed_on_code")), event.get("passed_on_kind"))}
        operation_log.emit(
            level="ERROR" if outcome == "failed" else "WARNING" if outcome == "rejected" else "INFO",
            event_type=event_type,
            component="application.services",
            # STEP1-D (D4): a refusal's row says what happened (fixed words and its code), never the caller's text.
            message=(f"An application service refused the request ({refused_code})." if outcome == "rejected"
                     else f"An application service could not do the request ({refused_code})." if outcome == "failed"
                     else "Processed one bounded application-service lifecycle event."),
            correlation={
                "capability_id": event.get("capability_id"),
                "request_id": event.get("request_id"),
                "operation_id": event.get("operation_id"),
                "principal_id": event.get("principal_id"),
            },
            details={
                "transport": event.get("transport"),
                "remote": event.get("remote"),
                # ui1 (U3): a completed row that still names a code is a host-owned stream's quiet end (the page let
                # go, or the person stopped the chat): no failure. Its code is kept under ended_code, a key the log's
                # failure reading (log_failure) does not read; error_code is for failed and rejected rows.
                "error_code": event.get("error_code") if outcome != "completed" else None,
                **({"ended_code": event.get("error_code")}
                   if outcome == "completed" and event.get("error_code") is not None else {}),
                "exception": event.get("exception"),
                **({"receiver_gone": True} if event.get("receiver_gone") is True else {}),  # ui1 (V6)
                **dict(extra or {}),
            },
            outcome=outcome,
            duration_ms=event.get("elapsed_ms"),
            durable=outcome in {"failed", "rejected"},
        )
        return True  # ui1 (V1): the row is in the log (emit raises when it cannot write it).

    return emit


def _audit_code(value) -> str:
    """STEP1-D (D4): a refusal's own fixed code for its row's words, or "unstated" (never free text)."""
    import re
    good = isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127}", value)
    return value if good else "unstated"


def _combined_application_service_audit_sink(
    operation_log: OperationDebugLog,
    observability: ObservabilityAuthority | None,
    writer=None,
    read_log: OperationDebugLog | None = None,
):
    """Keep action/failure evidence durable; routine local polls use rotated logs.

    Only successful lifecycle records for these local read-only projections are
    excluded from permanent telemetry. Remote callers, operation-owned reads,
    model/tool invocations, rejections and failures retain both sinks. The log
    line is written by the caller. With a writer, the telemetry row is written
    off the caller's thread, keeping the time it happened.
    """

    _load_lazy("APPLICATION_AUDIT_COLLECTOR_ID")
    log_sink = _application_service_audit_sink(operation_log)
    read_sink = None if read_log is None else _application_service_audit_sink(read_log)
    # F8 P4: with no observability store (it could not be opened at start), audits still reach the logs.
    observation_sink = None if observability is None else observability.application_service_audit_sink(
        APPLICATION_AUDIT_COLLECTOR_ID
    )
    if writer is not None and observation_sink is not None:
        observation_sink = writer.wrap(observation_sink, stamp=True)

    def emit(event: Mapping[str, Any]) -> bool | None:
        """ui1 (V1): True only when the operation-log row was written; None/False otherwise."""
        routine_poll = (
            (event.get("capability_id") in {
                "product.state", "product.state.supplemental", "orchestrators.read",
                "settings.read",
            } or event.get("routine_read") is True)
            and event.get("event_type") in {
                "capability.invoke.started", "capability.invoke.completed",
                "capability.stream.started", "capability.stream.completed",
            }
            and event.get("transport") == "http"
            and event.get("remote") is False
            and event.get("operation_id") is None
            and event.get("error_code") is None
        )
        # Native catalog and cached job-progress polling need no synchronous
        # audit-store write. Slow telemetry can otherwise consume read deadlines,
        # especially on cold storage. Errors and operation/remote reads retain
        # both sinks. These successful local reads need no disk write, which
        # can otherwise exhaust the browser deadline during build I/O.
        if routine_poll and event.get("capability_id") == "components.read":
            return
        # Source338a (B6): a local, successful read-only request (its declared method), with no operation of its own,
        # is logged in the read log. Its observability write is decided as before; failures stay in the main log.
        read_only = (
            read_sink is not None
            and event.get("request_method") in READ_ONLY_METHODS
            and event.get("capability_id") not in GET_CHANGES_STATE  # L9: a GET that changes state stays.
            and event.get("event_type") in {
                "capability.invoke.started", "capability.invoke.completed",
                "capability.stream.started", "capability.stream.completed",
            }
            and event.get("transport") == "http"
            and event.get("remote") is False
            and event.get("operation_id") is None
            and event.get("error_code") is None
        )
        # Source340a: a read the page's timer made (first_party_ui admitted it as a page poll while it is in flight) is
        # a page-poll row.
        extra = {}
        if (read_sink is not None and event.get("request_method") in READ_ONLY_METHODS
                and event.get("capability_id") not in GET_CHANGES_STATE  # L9 holds for marked reads too.
                and event.get("event_type") in {
                    "capability.invoke.started", "capability.invoke.completed",
                    "capability.stream.started", "capability.stream.completed"}
                and event.get("transport") == "http" and event.get("remote") is False
                and event.get("operation_id") is None and event.get("error_code") is None
                and page_poll_request(event.get("request_id"))):
            extra = _PAGE_POLLS.admit(("service", event.get("event_type"), event.get("capability_id")))
            if extra is None and routine_poll:
                return
            read_only = True
        durations = {}
        log_failed = False
        log_written = False  # ui1 (V1)
        for name, sink in (("operation_log_ms", read_sink if read_only else log_sink),
                           ("observability_ms", observation_sink)):
            if name == "observability_ms" and (sink is None or (routine_poll and not log_failed)):
                continue
            started = time.monotonic_ns()
            try:
                if name == "operation_log_ms" and extra is None:
                    continue  # A page-poll row the setting leaves out.
                if name == "operation_log_ms" and extra:
                    log_written = sink(event, extra) is True
                elif name == "operation_log_ms":
                    log_written = sink(event) is True
                else:
                    sink(event)
            except Exception as exc:
                if name == "operation_log_ms":
                    log_failed = True
                # ApplicationServiceRegistry also fails audit open; keeping the
                # sinks independent ensures one failure cannot suppress the other.
                logger.error(
                    "application-service audit sink failed: %s",
                    type(exc).__name__,
                    exc_info=exc,
                )
            finally:
                durations[name] = (time.monotonic_ns() - started) / 1_000_000
        # Measure only slow deliveries. This diagnostic bypasses the combined
        # sink and matches no observability adapter, so it cannot recurse.
        if sum(durations.values()) >= 250:
            try:
                operation_log.emit(
                    level="INFO",
                    event_type="application.audit.slow",
                    component="application.services",
                    message="Application audit delivery exceeded 250 milliseconds.",
                    correlation={"request_id": event.get("request_id"),
                                 "capability_id": event.get("capability_id")},
                    details={"source_event_type": event.get("event_type"), **durations},
                    outcome="observed",
                    duration_ms=sum(durations.values()),
                )
            except Exception:
                logger.exception("application-service audit timing could not be recorded")
        return log_written

    return emit


def _remote_ingress_transport(args: argparse.Namespace):
    _load_lazy("RemoteIngressBindPolicy")
    if (args.tls_cert is None) != (args.tls_key is None):
        raise ValueError("TLS certificate and key must be provided together")
    if args.trusted_reverse_proxy and args.tls_cert is not None:
        raise ValueError(
            "direct TLS and trusted reverse proxy modes are mutually exclusive"
        )
    if args.tls_cert is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(args.tls_cert, args.tls_key)
        return RemoteIngressBindPolicy("direct_tls"), context
    if args.trusted_reverse_proxy:
        proxy_token = os.environ.get("AR_TRUSTED_PROXY_TOKEN", "")
        if not proxy_token:
            raise ValueError(
                "trusted reverse proxy mode requires AR_TRUSTED_PROXY_TOKEN"
            )
        return RemoteIngressBindPolicy.trusted_reverse_proxy(proxy_token), None
    return RemoteIngressBindPolicy(), None


def _render_doctor_text(report: Mapping[str, Any]) -> str:
    lines = [
        f"Agent Rocko doctor: {str(report['status']).upper()}",
        f"Mode: {report['mode']}",
        f"Report: {report['report_id']} ({report['report_sha256']})",
    ]
    for check in report["checks"]:
        lines.append(
            f"[{str(check['status']).upper()}] {check['check_id']}: {check['summary']}"
        )
    return "\n".join(lines)


def _resume_operation(
    checkpoint: Path,
    *,
    run_inputs: Mapping[str, Any],
) -> dict[str, Any]:
    """Recover and resume only the authoritative repository checkpoint."""
    _load_lazy("RepositoryVerticalSliceOperation", "run_repository_operation")
    operation = RepositoryVerticalSliceOperation.reconstruct(checkpoint)
    state = operation.state
    if state.path.operation_status == "completed":
        raise ValueError("cannot resume completed checkpoint")
    allow_demo = bool(run_inputs.get("allow_synthetic_demo"))
    if not state.path.inspection_paths and not (
        run_inputs.get("inspection_artifact") or allow_demo
    ):
        raise ValueError("external repository inspection artifact is required")
    if (
        state.worker is not None
        and not state.path.evidence.evidence_records
        and not (run_inputs.get("worker_result_artifact") or allow_demo)
    ):
        raise ValueError("external worker result artifact is required")
    if (
        state.path.evidence.evidence_records
        and state.path.verification is None
        and not (run_inputs.get("verification") or allow_demo)
    ):
        raise ValueError("external verification observation is required")
    if state.path.operation_status == "reviewing" and (
        state.path.review_authority.verdict is None
        and not (run_inputs.get("review_verdict") or allow_demo)
    ):
        raise ValueError("independent review verdict is required")
    return run_repository_operation(
        checkpoint,
        resume_after_restart=True,
        **run_inputs,
    )


def _image_worker_routes(cli_routes, comfy):
    """planfix1: the routes list's worker_images, read at each call (cli_job_fabric.image_worker_routes)."""
    from .cli_job_fabric import image_worker_routes
    return image_worker_routes(cli_routes, comfy)


def _mediated_image_routes(rows, comfy, cli_routes=None):
    """imgroute1: of the rows the routes list already read, the routes marked worker_images. markfix1: by the same
    judgement A and B use (cli_job_fabric.judged_picture_routes), so a role default that is a CLI login is judged by
    that login's CLI rule here too, never by the mediated rule alone."""
    from .cli_job_fabric import judged_picture_routes
    return judged_picture_routes(rows, cli_routes, comfy)


def _worker_comfy_starts(cli_routes) -> bool:
    """imgfix4 (A): the worker's ComfyUI start setting for the lead's words, from the same settings root."""
    from .cli_job_fabric import comfy_start_setting
    return cli_routes is not None and comfy_start_setting(cli_routes.root)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the narrow AgentRocko foundation command."""
    args = _parser().parse_args(argv)
    if args.command == "remote-client":
        _load_lazy("RemoteIngressLimits")
        try:
            authority, ingress_configuration = _configured_remote_ingress_authority(
                _remote_ingress_database()
            )
            if args.remote_client_command == "issue":
                now_ns = max(time.time_ns(), 1)
                if (
                    args.expires_seconds is not None
                    and not 1 <= args.expires_seconds <= 31_536_000
                ):
                    raise ValueError("expires-seconds must be between 1 and 31536000")
                issued = authority.issue_credential(
                    args.credential_id,
                    args.principal_id,
                    tuple(sorted(set(args.scopes))),
                    limits=RemoteIngressLimits(
                        window_ns=(ingress_configuration.credential_defaults.window_ns),
                        max_requests_per_window=(
                            ingress_configuration.credential_defaults.max_requests_per_window
                            if args.requests_per_minute is None
                            else args.requests_per_minute
                        ),
                        max_request_bytes_per_window=(
                            ingress_configuration.credential_defaults.max_request_bytes_per_window
                            if args.request_bytes_per_minute is None
                            else args.request_bytes_per_minute
                        ),
                        max_concurrent_requests=(
                            ingress_configuration.credential_defaults.max_concurrent_requests
                            if args.max_concurrent is None
                            else args.max_concurrent
                        ),
                    ),
                    expires_at_ns=(
                        None
                        if args.expires_seconds is None
                        else now_ns + args.expires_seconds * 1_000_000_000
                    ),
                    now_ns=now_ns,
                )
                value = issued.as_dict()
            elif args.remote_client_command == "revoke":
                value = authority.revoke_credential(args.credential_id).as_dict()
            else:
                value = {
                    "schema_version": 1,
                    "credentials": [
                        credential.as_dict()
                        for credential in authority.list_credentials()
                    ],
                }
            print(
                json.dumps(
                    value,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            return 0
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    if args.command == "distro":
        _load_lazy("DistroRuntimeComposition")
        if args.distro_command != "shutdown":  # pragma: no cover
            return 2
        # Source348a: the first act, before anything is stopped, so the guardian never restarts a Shut down.
        from .runtime_state_word import record as record_state_word, write as write_state_word
        stopping = write_state_word("stopping")
        try:
            composition = DistroRuntimeComposition.from_environment()
            record_state_word(composition.operation_log, stopping, composition.instance_id)
            receipt = composition.shutdown()
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        print(
            json.dumps(
                receipt.as_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
        return 0
    if args.command == "product" and args.product_command == "component":
        _load_lazy("NativeComponentProductService")
        try:
            service = NativeComponentProductService.from_environment()
            if args.component_command == "plan":
                value = service.plan(args.component_id)
            elif args.component_command == "install":
                value = service.install(
                    args.component_id,
                    _load_json_object(args.plan, "reviewed component plan"),
                    confirmed=args.confirm,
                    operation_id=args.operation_id,
                    timeout_seconds=args.timeout_seconds,
                ).as_dict()
            elif args.component_command == "release-plan":
                value = service.plan_release(args.component_id)
            else:
                value = service.release(
                    args.component_id,
                    _load_json_object(args.plan, "reviewed component release plan"),
                    confirmed=args.confirm,
                    operation_id=args.operation_id,
                ).as_dict()
            print(
                json.dumps(
                    value,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            return 0
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    if args.command == "product" and args.product_command in {
        "doctor",
        "updates",
        "diagnostics",
    }:
        _load_lazy(
            "OptionalComponentStateAuthority",
            "ProductUpdateProjection",
            "ProductDoctor",
            "DiagnosticBundleBuilder",
        )
        try:
            context = _product_operations_context(getattr(args, "mode", "auto"))
            operation_log = context["operation_log"]
            optional_state = context["optional_state"]
            if args.product_command == "updates":
                if optional_state is None:
                    optional_state = OptionalComponentStateAuthority(
                        context["state_root"], operation_log=operation_log
                    )
                projection = ProductUpdateProjection(
                    optional_state, operation_log=operation_log
                )
                plan = (
                    projection.plan(
                        tuple(args.component_ids),
                        expensive_work_confirmed=args.confirm_expensive,
                    )
                    if args.component_ids
                    else projection.installed_update_status()
                )
                print(
                    json.dumps(
                        plan,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
                return 0
            doctor = ProductDoctor(
                context["project_root"],
                mode=context["mode"],
                state_root=context["state_root"],
                log_root=context["log_root"],
                optional_state=optional_state,
                operation_log=operation_log,
                release_marker_path=context["marker"],
            )
            report = doctor.run()
            if args.product_command == "doctor":
                value = report.as_dict()
                print(
                    _render_doctor_text(value)
                    if args.format == "text"
                    else json.dumps(
                        value,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
                return 1 if report.status == "fail" else 0
            attachments: dict[str, Any] = {}
            if operation_log is not None:
                attachments["operation-log-tail.json"] = list(
                    operation_log.tail(limit=args.log_records)
                )
            if optional_state is not None:
                attachments["optional-component-state.json"] = optional_state.load()
            receipt = DiagnosticBundleBuilder(operation_log=operation_log).build(
                args.output, report, attachments=attachments
            )
            print(
                json.dumps(
                    receipt.as_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            return 0
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
    if args.command in {"ui", "serve"}:
        if args.command == "ui" and args.ui_command != "serve":
            return 2
        if args.port < 0 or args.port > 65535:
            print("error: port must be between 0 and 65535", file=sys.stderr)
            return 1
        # Wave 10 (boot): serve composes every service, so it binds every lazy import here, before its
        # startup clock starts (as before, the milestones measure composition, not imports).
        _load_lazy()
        runtime = None
        harness = None
        vme_runtime = None
        vme_application_authority = None
        vme_audio_runtime = None
        media_audio_runtime = None
        comfy_runtime = None
        comfy_workflow_catalog = None
        comfy_supervisors = None
        finished_media_runtime = None
        hosted_media_runtime = None
        vme_render_runtime = None
        vme_speech_runtime = None
        creator_production_runtime = None
        vme_beat_runtime = None
        optional_component_state = None
        native_component_service = None
        native_cli_updates = None
        account_startup = None
        copy_retirement = None
        first_page = threading.Event()
        runtime_update_jobs = None
        python_environment_follow = None  # Baby step 8 (F13/F14)
        native_cli_auth = None
        gateway_cli_routes = None
        server_access = None
        component_pack_service = None
        component_setup_jobs = None
        observability_authority = None
        telemetry_writer = None
        orchestrator_fabric = None
        product_state_projection = None
        settings_authority = None
        endpoint_configuration_manager = None
        endpoint_pool = None
        canvas_authority: CanvasAuthority | None = None
        canvas_preview_runtime = None
        browser_control_runtime = None
        connector_manager = None
        omni_private_worker_manager = None
        creative_resource_authority = None
        creative_resource_monitor = None
        schedule_dispatch_service = None
        mailbox_wake_delivery = None
        workflow_runtime = None
        log_index = None  # Source340a: the log search index (serve only).
        log_sink_queue = None  # Source340a: the observability sink's queue (serve only).
        creative_resource_vector = None
        inference_model_fleet = None
        inference_runtime = None
        lm_studio_manager = None
        lm_studio_unavailable_reason = None
        model_hub_manager = None
        host_counter_source = None
        workspace_experiments = None
        workspace_native_runner = None
        git_publications = None
        git_publication_native_runner = None
        git_publication_executable = None
        composition = None
        application_services = None
        self_index_monitor = None
        participants = ()
        storage_service = None  # storage-engine rework 3: a shutdown participant once the serve block builds it.
        server_arguments: dict[str, Any] = {
            "host": args.host,
            "port": args.port,
        }
        shutdown_started_at_ns = max(time.time_ns(), 1)
        # Wave 5: serve still holds AGENT_ROCKO_SOURCE_UPDATE_ROOT, so it says
        # "stopping" itself before anything is stopped. A serve loop that died
        # on an unexpected error keeps "serving" so the guardian still restarts,
        # and a failed startup never says "stopping": the guardian must see a
        # crash (rollback/safe mode), not a user stop.
        serve_failed = False
        stopping_word_left = False
        resource_retention_stop = threading.Event()
        resource_retention_thread: threading.Thread | None = None

        def _leave_stopping_word() -> None:
            nonlocal stopping_word_left
            if stopping_word_left or composition is None or serve_failed:
                return
            stopping_word_left = True
            try:
                from .runtime_state_word import record as record_state_word, write as write_state_word
                record_state_word(composition.operation_log,
                                  write_state_word("stopping", composition.instance_id), composition.instance_id)
            except Exception:  # Advisory: a word never stops a shutdown.
                pass

        def _shutdown_components() -> Mapping[str, Any]:
            _leave_stopping_word()
            resource_retention_stop.set()
            if resource_retention_thread is not None:
                # Bounded: a pass mid-transaction on global.sqlite3 ends at its stop check, leaving no hot journal.
                resource_retention_thread.join(timeout=2.0)
            try:
                return _shutdown_components_now()
            finally:
                if telemetry_writer is not None:
                    telemetry_writer.stop()
                _stop_log_helpers(log_sink_queue, log_index)  # Source340a (R15): bounded, about 2 s each.
                from .operation_debug_log import remove_logging_handler
                remove_logging_handler()  # Step 1 slice 2 (review 5d): serve's handler ends with serve.

        def _shutdown_components_now() -> Mapping[str, Any]:
            if composition is not None:
                receipt = composition.shutdown_with_retry(  # Source170: retries an incomplete pass by itself.
                    participants,
                    started_at_ns=shutdown_started_at_ns,
                )
                return receipt.as_dict()
            if harness is not None:
                harness.runtime.stop_active()
            if runtime is not None:
                runtime.stop()
            return {"status": "ready_to_close"}

        startup_started_ns = time.monotonic_ns()
        startup_previous_ns = startup_started_ns

        def _startup_milestone(stage: str) -> None:
            # Sequential intervals, including the previous log write. These
            # measure serve composition only, not launcher/import or UI time.
            nonlocal startup_previous_ns
            if composition is None:
                return
            observed_ns = time.monotonic_ns()
            composition.operation_log.emit(
                level="INFO",
                event_type="distro.startup.milestone",
                component="distro.startup",
                message="Runtime startup reached a measured milestone.",
                correlation={"distro_instance_id": composition.instance_id},
                details={
                    "stage": stage,
                    "elapsed_ms": (observed_ns - startup_started_ns) / 1_000_000,
                },
                duration_ms=(observed_ns - startup_previous_ns) / 1_000_000,
                outcome="observed",
                durable=True,
            )
            startup_previous_ns = observed_ns

        try:
            if args.command == "serve":
                fresh_core_profile = fresh_core_profile_from_environment(os.environ)
                if fresh_core_profile is not None and args.host != "127.0.0.1":
                    raise ValueError("Fresh core qualification requires loopback ingress")
                composition = DistroRuntimeComposition.from_environment()
                # The owner (2026-11-24): a saved setting applies without a restart wherever it can. From here on the
                # readers take the saved settings live (harness_settings_live), by the start-up override rule.
                from .harness_settings_live import use_root as read_saved_settings_live
                read_saved_settings_live(composition.state_root)
                # Step 1 slice 2 (review 5d): AR's own `logging` lines reach the operation log, at the serve start
                # only (a test that builds the harness never gets the handler).
                from .operation_debug_log import install_logging_handler
                install_logging_handler(composition.operation_log)
                _startup_milestone("lifecycle")
                source_root = Path(
                    os.environ.get(
                        "AR_INSTALLED_SOURCE",
                        str(Path(__file__).resolve().parents[2]),
                    )
                )
                vme_runtime = AgentRockoVmeProjectStore.from_environment()
                settings_authority = SettingsAuthority(composition.state_root)
                product_artifacts = ProductArtifactStore(
                    composition.state_root / "artifacts"
                )
                workspace_experiments = open_workspace_experiment_authority(
                    composition.state_root
                    / "workspaces"
                    / "workspace-experiments.sqlite3",
                    workspace_root=source_root,
                    artifact_store=product_artifacts,
                    operation_log=composition.operation_log,
                )
                source_repository_root = source_root
                if workspace_experiments is not None and composition.resource_broker is not None:
                    workspace_native_runner = ResourceGovernedNativeProcessRunner(
                        composition.resource_broker, composition.log_root / 'workspace-commands',
                        max_log_bytes=256*1024, containment=composition.containment)
                source_git_root = source_repository_root / ".git"
                if workspace_experiments is not None and source_git_root.is_dir() and not source_git_root.is_symlink():
                    git_publications = open_git_publication_authority(
                        composition.state_root
                        / "workspaces"
                        / "git-publications.sqlite3",
                        repository_root=source_repository_root,
                        workspace_experiments=workspace_experiments,
                        operation_log=composition.operation_log,
                    )
                    if git_publications is not None:
                        configured_git = os.environ.get("AR_GIT_EXECUTABLE", "").strip()
                        git_publication_executable = configured_git or shutil.which("git")
                        if (
                            composition.resource_broker is not None
                            and git_publication_executable is not None
                        ):
                            git_publication_native_runner = (
                                ResourceGovernedNativeProcessRunner(
                                    composition.resource_broker,
                                    composition.log_root / "publication-native",
                                    containment=composition.containment,
                                )
                            )
                default_cache_root = (
                    Path("/var/cache/agent-rocko")
                    if os.name == "posix"
                    else Path.cwd() / "cache"
                )
                cache_root = Path(
                    os.environ.get("AR_CACHE_ROOT", str(default_cache_root))
                ).resolve(strict=False)
                inference_huggingface_root = (
                    cache_root / "inference" / "vllm" / "huggingface" / "hub"
                )
                credential_root = provider_credential_root(composition.state_root)
                model_hub_manager = ModelHubDownloadManager(
                    inference_huggingface_root,
                    artifact_store=product_artifacts,
                    operation_log=composition.operation_log,
                    hugging_face_access=HuggingFaceAccess(
                        ProviderCredentialAuthority(credential_root)
                    ),
                )
                def _unrestricted_browser_live() -> bool:
                    try:
                        from .harness_settings import HarnessSettingsStore, unrestricted_browser_enabled

                        snap = HarnessSettingsStore(composition.state_root).snapshot()
                        return unrestricted_browser_enabled(snap.get("settings"))
                    except Exception:
                        return False

                browser_control_runtime = BrowserControlRuntime(
                    product_artifacts,
                    operation_log=composition.operation_log,
                    resource_broker=composition.resource_broker,
                    owner_instance_id=composition.instance_id,
                    unrestricted_enabled_reader=_unrestricted_browser_live,
                )
                # TQ account connectors: tokens in AR's encrypted connector
                # vault; OAuth redirects return through this one ingress.
                connector_manager = build_connector_manager(
                    composition.state_root,
                    ingress_origin=f"http://127.0.0.1:{args.port or int(os.environ.get('AR_PORT', '10190'))}",
                )
                operation_directory = ProductOperationProjectionDirectory(
                    identity_registry=ProductOperationIdentityRegistry(
                        composition.state_root
                        / "product"
                        / "operation-identities.sqlite3"
                    )
                )
                if (
                    composition.resource_broker is not None
                    and composition.resource_configuration is not None
                ):
                    creative_resource_values = (
                        composition.resource_configuration.phase_resources[
                            "worker"
                        ].as_dict()
                    )
                    # TTS/Comfy/VME activities execute inside an existing
                    # product or private-worker process.  Their job lease must
                    # not double-reserve a process or an unrelated model-route
                    # provider slot.
                    creative_resource_values["process_slots"] = 0
                    creative_resource_values["provider_slots_by_provider"] = {}
                    creative_resource_vector = ResourceVector.from_dict(
                        creative_resource_values
                    )
                    creative_resource_authority = CreativeResourceLeaseAuthority(
                        composition.state_root
                        / "jobs"
                        / "creative-resource-leases.sqlite3",
                        composition.resource_broker,
                        owner_instance_id=composition.instance_id,
                        operation_log=composition.operation_log,
                    )
                vme_application_authority = VmeApplicationAuthority(
                    vme_runtime,
                    product_artifacts,
                    composition.state_root / "jobs" / "vme-application.sqlite3",
                    operation_log=composition.operation_log,
                )
                media_audio_runtime = MediaAudioRuntime(
                    product_artifacts,
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "media-audio-operations.sqlite3"
                    ),
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                )
                finished_media_runtime = FinishedMediaRuntime(
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "finished-media-operations.sqlite3"
                    ),
                    product_artifacts,
                    process_runner=(
                        None
                        if composition.resource_broker is None
                        else ResourceGovernedNativeProcessRunner(
                            composition.resource_broker,
                            composition.log_root / "media-native",
                            containment=composition.containment,
                        )
                    ),
                    owner_instance_id=composition.instance_id,
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    ffmpeg_executable=os.environ.get("AR_FFMPEG_EXECUTABLE", "ffmpeg"),
                    ffprobe_executable=os.environ.get(
                        "AR_FFPROBE_EXECUTABLE", "ffprobe"
                    ),
                )
                hosted_media_runtime = HostedMediaRuntime(
                    composition.state_root / "hosted-media", product_artifacts,
                    ProviderCredentialAuthority(credential_root),
                    process_runner=finished_media_runtime.process_runner,
                    owner_instance_id=composition.instance_id,
                    ffprobe_executable=os.environ.get("AR_FFPROBE_EXECUTABLE", "ffprobe"),
                    operation_log=composition.operation_log,
                )
                vme_speech_runtime = VmeSpeechBatchRuntime(
                    vme_application_authority,
                    DurableJobDocumentStore(composition.state_root / "jobs" / "vme-speech-batches.sqlite3"),
                    process_runner=finished_media_runtime.process_runner,
                    owner_instance_id=composition.instance_id,
                    ffprobe_executable=os.environ.get("AR_FFPROBE_EXECUTABLE", "ffprobe"),
                )
                vme_render_runtime = VmeProjectRenderRuntime(
                    vme_application_authority.load,
                    product_artifacts,
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "vme-render-operations.sqlite3"
                    ),
                    process_runner=finished_media_runtime.process_runner,
                    owner_instance_id=composition.instance_id,
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    ffmpeg_executable=os.environ.get("AR_FFMPEG_EXECUTABLE", "ffmpeg"),
                    ffprobe_executable=os.environ.get(
                        "AR_FFPROBE_EXECUTABLE", "ffprobe"
                    ),
                )
                creator_production_runtime = CreatorProductionRuntime(
                    vme_application_authority, vme_speech_runtime, vme_render_runtime,
                    DurableJobDocumentStore(composition.state_root / "jobs" / "creator-productions.sqlite3"),
                )
                vme_beat_runtime = VmeBeatAnalysisRuntime(
                    product_artifacts,
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "vme-beat-operations.sqlite3"
                    ),
                    process_runner=finished_media_runtime.process_runner,
                    resource_authority=creative_resource_authority,
                    resource_vector=creative_resource_vector,
                    owner_instance_id=composition.instance_id,
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    ffmpeg_executable=os.environ.get(
                        "AR_FFMPEG_EXECUTABLE", "ffmpeg"
                    ),
                )
                comfy_supervisors = ComfySupervisorDirectory.from_environment(
                    defer_reconcile=True,
                    state_root=composition.state_root,
                    containment=composition.containment,
                    lifecycle=composition.private_workers,
                    resource_broker=composition.resource_broker,
                    operation_log=composition.operation_log,
                )
                from .comfy_extension_jobs import ComfyExtensionJobs
                comfy_supervisors.extension_jobs = ComfyExtensionJobs(
                    comfy_supervisors.state_root / "extension_preparations",
                    process_runner=finished_media_runtime.process_runner,
                    owner_instance_id=composition.instance_id,
                    operation_log=composition.operation_log,
                )
                comfy_runtime = ComfyWorkflowRuntime(
                    DurableJobDocumentStore(
                        composition.state_root / "jobs" / "comfy-operations.sqlite3"
                    ),
                    product_artifacts,
                    PrivateWorkerComfyInstanceProvider(composition.private_workers),
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    resource_authority=creative_resource_authority,
                    resource_vector=creative_resource_vector,
                    input_staging=comfy_supervisors,
                )
                comfy_workflow_catalog = ComfyWorkflowCatalog(
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "comfy-workflow-catalog.sqlite3"
                    ),
                    product_artifacts,
                    operation_log=composition.operation_log,
                )
                optional_component_state = OptionalComponentStateAuthority(
                    composition.state_root,
                    operation_log=composition.operation_log,
                )
                rootfs_component_reconciliation = (
                    reconcile_component_startup(
                        optional_component_state,
                        profile=fresh_core_profile,
                        state_root=composition.state_root,
                        active_build_id=os.environ.get("AR_BUILD_ID", ""),
                    )
                )
                if rootfs_component_reconciliation["status"] == "activation_deferred":
                    composition.operation_log.emit(
                        level="INFO", event_type="components.rootfs.qualification_deferred",
                        component="optional-components",
                        message="Isolated core qualification; component activation is deferred.",
                        details=rootfs_component_reconciliation["qualification_scope"],
                        outcome="observed", durable=True,
                    )
                if rootfs_component_reconciliation["status"] == "reconciled":
                    composition.operation_log.emit(
                        level="INFO",
                        event_type="components.rootfs.startup_reconciled",
                        component="optional-components",
                        message=(
                            "Reconciled optional-component state from the exact "
                            "active immutable rootfs proof."
                        ),
                        correlation={
                            "build_id": rootfs_component_reconciliation["proof"][
                                "active_build_id"
                            ]
                        },
                        details={
                            "transition": rootfs_component_reconciliation[
                                "transition"
                            ],
                            "proof_sha256": rootfs_component_reconciliation["proof"][
                                "proof_sha256"
                            ],
                            "component_state_revision": (
                                rootfs_component_reconciliation["component_state"][
                                    "revision"
                                ]
                            ),
                        },
                        outcome="succeeded",
                        durable=True,
                    )
                native_component_service = (
                    NativeComponentProductService.from_environment()
                )
                native_cli_updates = NativeCliStartupUpdates(composition, optional_component_state)
                from .runtime_update_inventory import RuntimeUpdateInventory
                from .runtime_update_jobs import RuntimeUpdateJobs
                from .native_runtime_update import NativeRuntimeUpdate
                runtime_update_jobs = RuntimeUpdateJobs(
                    composition.state_root / "jobs/runtime-updates",
                    inventory=RuntimeUpdateInventory(composition.state_root, optional_component_state, native_cli_updates),
                    cli_updates=native_cli_updates, native_manager=native_component_service,
                    native_runner=NativeRuntimeUpdate(composition), operation_log=composition.operation_log)
                participants = (*participants, runtime_update_jobs)
                from .optional_release_scopes import OptionalReleaseScopes
                from .optional_native_releases import OptionalNativeReleases
                import platform
                optional_release_scopes = OptionalReleaseScopes(composition.state_root,
                    native_component_service.install_root, catalog=optional_component_state.catalog)
                optional_native_releases = OptionalNativeReleases(store=runtime_update_jobs.store,
                    scopes=optional_release_scopes,
                    architecture={"amd64": "x86_64", "x86_64": "x86_64", "aarch64": "aarch64"}[platform.machine().lower()])
                runtime_update_jobs.latest_releases = optional_native_releases
                # Source350: the superseded-release sweep reads the person's setting live and writes AR's log.
                runtime_update_jobs.settings_root = composition.state_root
                runtime_update_jobs.operation_log = composition.operation_log
                runtime_update_jobs.inventory.optional_releases = optional_release_scopes
                runtime_update_jobs.native_runner.latest_releases = optional_native_releases
                from .native_cli_auth import NativeCliAuth
                native_cli_auth = NativeCliAuth(composition)
                _startup_milestone("core_services")
                component_pack_service = _build_component_pack_service(
                    composition,
                    optional_component_state,
                    product_artifacts,
                    model_hub_manager.hugging_face_access,
                )
                component_pack_service.recover()
                from .optional_pack_releases import ScopedPackReleaseFactory
                optional_release_scopes.pack_manager_factory = ScopedPackReleaseFactory(component_pack_service)
                comfy_supervisors.configure_optional_releases(optional_release_scopes)
                from .component_setup_jobs import ComponentSetupJobs
                component_setup_jobs = ComponentSetupJobs(
                    composition.state_root / "jobs" / "component-setup", pack_manager=component_pack_service,
                    operation_log=composition.operation_log)
                # Baby step 8 (W4/W5): a group install builds and selects the Python environment, and a launch repairs
                # an unusable one once. Nothing happens until the Python set lock is on this installation.
                from . import python_environment_use

                def _ask_restart(jobs=component_setup_jobs):
                    return jobs.delivery.workflow.controller.fabric.application_restart.request()
                python_environment_use.configure(operation_log=composition.operation_log, restart=_ask_restart,
                                                 state=component_pack_service.state_authority.observe)
                component_pack_service.python_environments = python_environment_use.default_activation()
                # Baby step 8 (F13/F14): once after AR serves, the selection follows the installed components and
                # environments nothing uses are removed, in the background; shutdown cancels it.
                python_environment_follow = python_environment_use.StartupFollow()
                python_environment_follow.start()
                participants = (*participants, component_setup_jobs, python_environment_follow)
                vme_audio_runtime = VmeAudioGenerationRuntime(
                    product_artifacts,
                    DurableJobDocumentStore(
                        composition.state_root / "jobs" / "vme-audio-operations.sqlite3"
                    ),
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    resource_authority=creative_resource_authority,
                    resource_vector=creative_resource_vector,
                    fluidsynth_renderer=_build_vme_fluidsynth_renderer(
                        composition, native_component_service, component_pack_service
                    ),
                )
                if composition.resource_broker is not None:
                    component_root = Path(
                        os.environ.get(
                            "AR_COMPONENT_ROOT",
                            str(composition.state_root / "components" / "runtime"),
                        )
                    ).resolve(strict=False)
                    inference_model_fleet = InferenceModelFleetManager(
                        composition.state_root,
                        runtime_resolver=InferenceRuntimeResolver(
                            optional_component_state,
                            shared_python_graph=SharedPythonGraph(),
                            component_root=component_root,
                            python_pack_manager=component_pack_service,
                            optional_releases=optional_release_scopes,
                        ),
                        model_resolver=InferenceModelResolver(
                            artifact_store=product_artifacts,
                            huggingface_hub_root=inference_huggingface_root,
                        ),
                        cache_root=cache_root,
                        run_root=composition.run_root,
                        log_root=composition.log_root,
                        containment=composition.containment,
                        worker_lifecycle=composition.private_workers,
                        resource_broker=composition.resource_broker,
                        resource_owner_instance_id=composition.instance_id,
                        operation_log=composition.operation_log,
                        require_linux=True,
                    )
                    fleet_recovery = inference_model_fleet.reconcile()
                    if fleet_recovery["failed_instance_ids"]:
                        raise RuntimeError(
                            "model-fleet recovery left owned routes: "
                            + ", ".join(fleet_recovery["failed_instance_ids"])
                        )
                    if (
                        fleet_recovery["adopted_instance_ids"]
                        or fleet_recovery["cleaned_instance_ids"]
                    ):
                        composition.operation_log.emit(
                            level="INFO",
                            event_type="inference.fleet.reconciled",
                            component="inference.model_fleet",
                            message="Reconciled durable local model-route ownership.",
                            details=fleet_recovery,
                            outcome="succeeded",
                            durable=True,
                        )
                observability_authority = open_observability_authority(
                    composition.state_root / "observability" / "observability.sqlite3",
                    max_events=DEFAULT_SEGMENT_EVENTS,
                    max_segment_bytes=DEFAULT_SEGMENT_BYTES,
                    max_segments=MAX_SEGMENTS,
                    operation_log=composition.operation_log,
                    collectors=product_observability_collectors(),
                )
                if observability_authority is not None:
                    from .telemetry_writer import TelemetryWriter
                    telemetry_log = composition.operation_log
                    telemetry_writer = TelemetryWriter(report=lambda details: telemetry_log.emit(
                        level="INFO", event_type="telemetry.writer.backlog", component="observability",
                        message="Telemetry rows queued off the caller's thread.", details=details,
                        outcome="observed", durable=False))
                try:
                    candidate_counter_source = default_resource_counter_source()
                    candidate_counter_source.read()
                    host_counter_source = candidate_counter_source
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    composition.operation_log.emit(
                        level="WARNING",
                        event_type="observability.host_resources.unavailable",
                        component="observability",
                        message="Host resource counters are unavailable.",
                        details={"exception_type": type(exc).__name__},
                        outcome="degraded",
                        durable=True,
                    )
                if observability_authority is not None:
                    record_product_observability_collector_states(
                        observability_authority,
                        host_resources_available=host_counter_source is not None,
                        global_broker_available=composition.resource_broker is not None,
                    )
                    # Source340a (finding 2): its SQLite work runs on its own thread; a log write never waits on it.
                    log_sink_queue = observability_authority.queued_operation_log_event_sink(
                        composition.operation_log.emit)
                    composition.operation_log.add_record_sink(log_sink_queue)
                log_index = _start_log_index(composition.operation_log, post_ready_delay=35.0)
                ingress_policy, tls_context = _remote_ingress_transport(args)
                ingress_audit_sink = _remote_ingress_audit_sink(
                    composition.operation_log
                )
                server_arguments["remote_ingress_authority"] = (
                    _configured_remote_ingress_authority(
                        composition.state_root / "ingress" / "remote-clients.sqlite3",
                        audit_sink=ingress_audit_sink,
                    )[0]
                )
                server_arguments["remote_ingress_policy"] = ingress_policy
                if ingress_policy.mode == "loopback_http":
                    server_arguments["ui_owner_principal_id"] = load_first_party_ui_owner(
                        composition.state_root
                    )
                server_arguments["ui_session_audit_sink"] = _first_party_ui_audit_sink(
                    composition.operation_log, _read_log(composition.operation_log), first_page
                )
                server_arguments["tls_context"] = tls_context
            _startup_milestone("recovery_and_observability")
            if args.command == "serve":
                runtime = AgentRockoRuntimeSupervisor.from_environment(
                    debug_log=composition.operation_log,
                    containment=composition.containment,
                    worker_lifecycle=composition.private_workers,
                    resource_broker=composition.resource_broker,
                )
                if _embedded_engines_enabled():
                    runtime.start()
            _startup_milestone("embedded_engines")
            if args.command == "serve":
                # Configuration must remain reachable before the first model is
                # selected, including when a saved pool needs repair.
                from .endpoint_configuration_service import EndpointConfigurationManager
                from .harness_settings import resource_inputs

                try:
                    endpoint_configuration_manager = EndpointConfigurationManager(
                        composition.state_root, ProviderCredentialAuthority(credential_root),
                        provider_limits=(composition.resource_broker.budget.total.provider_slots_by_provider
                            if composition.resource_broker is not None else resource_inputs(os.environ)["pool_provider_slots"]),
                        override_path=os.environ.get("AR_ENDPOINT_MODEL_POOL", "").strip(),
                        resource_broker=composition.resource_broker,
                    )
                    endpoint_pool = endpoint_configuration_manager.load_pool(allow_partial=True)
                except Exception as exc:
                    endpoint_error = f"API route configuration failed ({type(exc).__name__}). Check saved endpoint settings, any startup override, credentials and provider limits."
                    if endpoint_configuration_manager is not None:
                        endpoint_configuration_manager.load_error = endpoint_error
                    composition.operation_log.emit(
                        level="WARNING", event_type="models.endpoints.configuration_failed",
                        component="models.endpoints", message=endpoint_error,
                        details={"error_type": type(exc).__name__}, outcome="degraded", durable=True,
                    )
            primary_route_ref = os.environ.get("AR_HARNESS_PRIMARY_ROUTE_REF", "").strip()
            primary_executor = None
            local_primary_json = os.environ.get("AR_HARNESS_PRIMARY_LOCAL_SETUP", "").strip()
            if args.command == "serve" and model_harness_enabled() and local_primary_json:
                from .local_primary import LocalPrimaryExecutor
                from .bounded_json import loads_bounded_json
                from .inference_model_contracts import InferenceModelLaunchConfiguration
                if primary_route_ref:
                    raise ValueError("Choose one primary: saved endpoint or managed local setup")
                local_configuration = InferenceModelLaunchConfiguration.from_dict(
                    loads_bounded_json(local_primary_json, max_bytes=65536))
                primary_executor = LocalPrimaryExecutor(inference_model_fleet, local_configuration)
            if args.command == "serve" and model_harness_enabled() and primary_route_ref and endpoint_pool is not None:
                try:
                    primary_executor = endpoint_pool.executor(primary_route_ref)
                except LookupError:
                    endpoint_configuration_manager.load_error = "The selected primary endpoint is unavailable. Review Connections and choose a saved route."
            # A portable installation with no selection still composes the shared chat services.
            # An explicit operator disable continues to win.
            empty_primary = (args.command == "serve" and not model_harness_enabled()
                             and "AR_ENABLE_MODEL_HARNESS" not in os.environ
                             and endpoint_configuration_manager is not None and endpoint_pool is not None)
            if (args.command == "serve" and model_harness_enabled() and primary_route_ref and primary_executor is None
                    and endpoint_configuration_manager is not None and endpoint_pool is not None):
                empty_primary = True
            if empty_primary or (args.command == "serve" and model_harness_enabled()
                                 and (not primary_route_ref or primary_executor is not None)):
                harness = model_harness_from_environment(
                    worker_executor=primary_executor,
                    **({"empty_primary": True} if empty_primary else {}),
                    containment=composition.containment,
                    resource_broker=composition.resource_broker,
                    model_observation_sink=(
                        None
                        if observability_authority is None
                        else telemetry_writer.wrap(observability_authority.model_execution_sink())
                    ),
                    context_observation_sink=(
                        None
                        if observability_authority is None
                        else telemetry_writer.wrap(observability_authority.context_projection_sink())
                    ),
                )
            if args.command == "serve":
                _startup_milestone("model_harness")
                from .gateway_cli_routes import GatewayCliRoutes
                from .server_access import ServerAccessManager
                gateway_cli_routes = GatewayCliRoutes(composition.state_root, operation_log=composition.operation_log, broker=composition.resource_broker)
                server_access = ServerAccessManager(composition.state_root, port=args.port)
                participants = (*participants, gateway_cli_routes, server_access)
                inference_runtime = (harness.runtime if harness is not None else
                    inference_runtime_from_environment(state_root=composition.state_root,
                        log_root=composition.log_root, containment=composition.containment,
                        resource_broker=composition.resource_broker,
                        model_observation_sink=(None if observability_authority is None else
                            telemetry_writer.wrap(observability_authority.model_execution_sink()))))
                gateway_cli_routes.bind_harness(inference_runtime)
                if native_cli_auth is not None:
                    native_cli_auth.on_signed_in = gateway_cli_routes.signed_in
                omni_private_worker_manager = _build_generic_omni_manager(
                    composition,
                    source_root,
                )
                _startup_milestone("omni_manager")
                # Service backends: reviewed Git publication plans plus the TQ
                # keyless web search, both approval-gated external effects.
                web_search_runner = (
                    None
                    if composition.resource_broker is None
                    else WebSearchRunner(
                        composition.resource_broker,
                        browser=browser_control_runtime,
                        operation_log=composition.operation_log,
                    )
                )

                def _backend_tool_catalog() -> MediatedBackendToolCatalog | None:
                    bindings = []
                    if (
                        git_publications is not None
                        and git_publication_native_runner is not None
                        and git_publication_executable is not None
                    ):
                        git_catalog = git_publications.backend_catalog(
                            git_publication_native_runner,
                            git_publication_executable,
                        )
                        if git_catalog is not None:
                            bindings.extend(git_catalog.bindings)
                    if web_search_runner is not None:
                        bindings.append(web_search_runner.binding())
                    if browser_control_runtime is not None:
                        bindings.append(WebPageReader(browser_control_runtime).binding())
                    return (
                        MediatedBackendToolCatalog(
                            bindings, operation_log=composition.operation_log
                        )
                        if bindings
                        else None
                    )

                orchestrator_fabric = OrchestratorFabric(
                    state_root=composition.state_root,
                    source_root=source_root,
                    workspace_experiments=workspace_experiments,
                    connection_setup_snapshot=(None if endpoint_configuration_manager is None
                        else endpoint_configuration_manager.setup_authority_snapshot),
                    primary_chat_ready=(None if endpoint_configuration_manager is None
                        else endpoint_configuration_manager.primary_chat_ready),
                    build_id=os.environ.get("AR_BUILD_ID") or "release-0.1.0",
                    instance_id=composition.instance_id,
                    resource_broker=composition.resource_broker,
                    harness=harness,
                    operation_log=composition.operation_log,
                    qualification_resources=(
                        None
                        if composition.resource_configuration is None
                        else host_self_build_resources(
                            composition.resource_configuration.phase_resources["worker"]
                        )
                    ),
                    containment=composition.containment,
                    operation_directory=operation_directory,
                    model_route_execution_resolver=(
                        build_model_route_execution_resolver(
                            harness,
                            inference_model_fleet,
                            allow_empty=True,
                        )
                    ),
                    backend_tool_catalog_provider=_backend_tool_catalog,
                )
                _startup_milestone("orchestrator_fabric")
                schedule_dispatch_service = BoundedScheduleDispatchService(
                    orchestrator_fabric.dispatch_due_schedules,
                    operation_log=composition.operation_log,
                )
                mailbox_wake_delivery = MailboxWakeDelivery(
                    orchestrator_fabric,
                    operation_log=composition.operation_log,
                )
                orchestrator_fabric.mailbox_wake_delivery = mailbox_wake_delivery
                workflow_runtime = BoundedWorkflowRuntime(
                    OrchestrationWorkflowController(orchestrator_fabric),
                    max_active=workflow_max_active(composition.resource_configuration),
                    operation_log=composition.operation_log,
                )

                def _canvas_authorized(
                    principal_id: str,
                    permission: str,
                    owner_capsule_id: str,
                    _session_id: str,
                    operation_id: str | None,
                    project_id: str | None,
                ) -> bool:
                    if principal_id == "system":
                        return True
                    if principal_id in {
                        owner_capsule_id,
                        f"capsule/{owner_capsule_id}",
                    }:
                        return True
                    if principal_id.startswith("first-party-ui:"):
                        grantee_kind, grantee_id = "user", "user"
                    elif principal_id.startswith("capsule/"):
                        grantee_kind, grantee_id = (
                            "capsule",
                            principal_id.removeprefix("capsule/"),
                        )
                    else:
                        grantee_kind, grantee_id = "user", principal_id
                    allowed_scopes = {("capsule", owner_capsule_id)}
                    if operation_id is not None:
                        allowed_scopes.add(("operation", operation_id))
                    if project_id is not None:
                        allowed_scopes.add(("project", project_id))
                    observed_at_ns = max(time.time_ns(), 1)
                    return any(
                        grant.subject_capsule_id == owner_capsule_id
                        and grant.grantee_kind == grantee_kind
                        and grant.grantee_id == grantee_id
                        and (grant.scope_kind, grant.scope_id) in allowed_scopes
                        and grant.allows(permission, observed_at_ns=observed_at_ns)
                        for grant in orchestrator_fabric.agent_graph.snapshot().grants
                    )

                canvas_authority = open_canvas_authority(
                    composition.state_root / "canvases" / "canvases.sqlite3",
                    operation_log=composition.operation_log,
                    artifact_store=product_artifacts,
                    authorization_hook=_canvas_authorized,
                )
                if canvas_authority is not None and browser_control_runtime is not None:
                    canvas_preview_runtime = CanvasPreviewRuntime(canvas_authority, browser_control_runtime, fabric=orchestrator_fabric)
                    orchestrator_fabric.canvas_preview_runtime = canvas_preview_runtime
                orchestrator_fabric.comfy_supervisors = comfy_supervisors  # restartsay1: a restart stops an idle ComfyUI.

                def _product_state_provider_failure(
                    provider_id: str, error: Exception, observed_at_ns: int
                ) -> None:
                    encoded_error = str(error).encode("utf-8", errors="replace")
                    composition.operation_log.emit(
                        level="ERROR",
                        event_type="product_state.provider.failed",
                        component="product-state",
                        message="A product-state provider read failed.",
                        details={
                            "provider_id": provider_id,
                            "exception_type": type(error).__name__,
                            "exception_message_sha256": hashlib.sha256(
                                encoded_error
                            ).hexdigest(),
                            "exception_message_bytes": len(encoded_error),
                            "observed_at_ns": observed_at_ns,
                        },
                        outcome="degraded",
                        durable=True,
                    )

                product_state_projection = ProductStateProjection(
                    ProductOperationDirectoryStateProvider(operation_directory),
                    ProductArtifactStoreStateProvider(product_artifacts),
                    supplemental_providers=(
                        OrchestratorGraphStateProvider(orchestrator_fabric),
                        OptionalComponentStateProvider(optional_component_state),
                        PrivateWorkerStateProvider(composition.private_workers),
                        GlobalResourceStateProvider(composition.resource_broker),
                        VmeProjectInventoryStateProvider(vme_runtime),
                        SelfBuildStatusStateProvider(orchestrator_fabric.self_build),
                        *((ObservabilityTelemetryStateProvider(observability_authority),)
                          if observability_authority is not None else ()),
                        ModelRouteStateProvider(harness, inference_model_fleet),
                    ),
                    provider_failure_sink=_product_state_provider_failure,
                )
            if creative_resource_authority is not None:
                creative_resource_monitor = CreativeResourceLifecycleMonitor(
                    creative_resource_authority,
                    tts_runtime=runtime,
                    comfy_runtime=comfy_runtime,
                    operation_log=composition.operation_log,
                )
            participants = (*participants, *tuple(
                item
                for item in (
                    None
                    if creative_resource_monitor is None
                    else CreativeResourceMonitorShutdownParticipant(
                        creative_resource_monitor
                    ),
                    None
                    if schedule_dispatch_service is None
                    else ScheduleDispatchShutdownParticipant(schedule_dispatch_service),
                    None
                    if mailbox_wake_delivery is None
                    else MailboxWakeShutdownParticipant(mailbox_wake_delivery),
                    None
                    if workflow_runtime is None
                    else WorkflowRuntimeShutdownParticipant(workflow_runtime),
                    None
                    if creator_production_runtime is None
                    else CreatorProductionShutdownParticipant(creator_production_runtime),
                    None
                    if vme_speech_runtime is None
                    else VmeSpeechShutdownParticipant(vme_speech_runtime),
                    None
                    if runtime is None
                    else RuntimeSupervisorShutdownParticipant(runtime),
                    None
                    if inference_model_fleet is None
                    else InferenceModelFleetShutdownParticipant(inference_model_fleet),
                    None
                    if model_hub_manager is None
                    else ModelHubShutdownParticipant(model_hub_manager),
                    None
                    if inference_runtime is None
                    else ModelHarnessShutdownParticipant(inference_runtime),
                    None
                    if endpoint_configuration_manager is None
                    else endpoint_configuration_manager.transports,
                    None
                    if comfy_supervisors is None
                    else ComfySupervisorShutdownParticipant(comfy_supervisors),
                    None
                    if canvas_preview_runtime is None
                    else CanvasPreviewShutdownParticipant(canvas_preview_runtime),
                    None
                    if browser_control_runtime is None
                    else BrowserControlShutdownParticipant(browser_control_runtime),
                    None
                    if omni_private_worker_manager is None
                    else OmniPrivateWorkerShutdownParticipant(
                        omni_private_worker_manager
                    ),
                    None
                    if hosted_media_runtime is None
                    else HostedMediaShutdownParticipant(hosted_media_runtime),
                    None
                    if vme_beat_runtime is None
                    else VmeBeatShutdownParticipant(vme_beat_runtime),
                    None
                    if vme_render_runtime is None
                    else VmeRenderShutdownParticipant(vme_render_runtime),
                    None
                    if creative_resource_authority is None
                    else CreativeResourceShutdownParticipant(
                        creative_resource_authority
                    ),
                )
                if item is not None
            ))
            lm_studio_endpoint = os.environ.get("AR_LM_STUDIO_ENDPOINT", "").strip()
            if lm_studio_endpoint and composition is not None and composition.resource_broker is not None:
                from importlib.metadata import PackageNotFoundError, version
                from .lm_studio import LMStudioManagement, SDK_VERSION
                from .lm_studio_lifecycle import LMStudioLifecycle
                from .lm_studio_js_sdk import LMStudioJavaScriptSDK

                try:
                    sdk_ready = version("lmstudio") == SDK_VERSION
                except PackageNotFoundError:
                    sdk_ready = False
                try:
                    if not sdk_ready:
                        raise RuntimeError(f"The qualified LM Studio SDK {SDK_VERSION} is not installed")
                    lm_transport = None
                    lm_windows_python = os.environ.get("AR_LM_STUDIO_WINDOWS_PYTHON", "").strip()
                    if lm_windows_python:
                        from urllib.parse import urlsplit
                        from .lm_studio_transport import LMStudioWindowsBridge

                        selected = urlsplit(lm_studio_endpoint)
                        if selected.hostname not in {"127.0.0.1", "localhost"}:
                            raise ValueError("The Windows bridge requires an explicit loopback LM Studio endpoint")
                        lm_transport = LMStudioWindowsBridge(lm_windows_python, selected.port or 80)
                    lm_studio_manager = LMStudioLifecycle.from_environment(
                        composition.state_root, LMStudioManagement(lm_studio_endpoint, transport=lm_transport, extended_sdk=LMStudioJavaScriptSDK()),
                        composition.resource_broker, composition.instance_id, environment=os.environ,
                    )
                    participants = (*participants, lm_studio_manager)
                    lm_studio_manager.start()
                except Exception as exc:
                    # Optional model management must not prevent the remaining
                    # application from starting. No remote load occurs here.
                    lm_studio_manager = None
                    lm_studio_unavailable_reason = f"LM Studio configuration failed ({type(exc).__name__}). Check its endpoint, Windows bridge, required SDK/runtime installation and model call timeout settings."
                    composition.operation_log.emit(
                        level="WARNING", event_type="models.lmstudio.configuration_failed",
                        component="models.lmstudio", message=lm_studio_unavailable_reason,
                        details={"required_version": SDK_VERSION, "error_type": type(exc).__name__}, outcome="degraded", durable=True,
                    )
            if creative_resource_monitor is not None:
                creative_resource_monitor.start()
            if orchestrator_fabric is not None:
                if endpoint_configuration_manager is not None:
                    endpoint_configuration_manager.chat_fabric = orchestrator_fabric
                if native_cli_auth is not None:
                    native_cli_auth.chat_fabric = orchestrator_fabric
                route_resolver = orchestrator_fabric.model_route_execution_resolver
                if route_resolver is not None:
                    route_resolver.lm_studio_manager = lm_studio_manager
                    route_resolver.cli_routes = gateway_cli_routes
                    if gateway_cli_routes is not None:
                        gateway_cli_routes.bind_conversations(orchestrator_fabric)
                    route_resolver.endpoint_pool = endpoint_pool
                    from .on_demand_models import open_on_demand_models
                    # None when its saved store cannot be opened: setups unavailable, noted, AR starts.
                    route_resolver.on_demand = open_on_demand_models(composition.state_root,
                        fleet=inference_model_fleet, lmstudio=lm_studio_manager, operation_log=composition.operation_log,
                        operator_capsule_id=orchestrator_fabric.master_capsule_id)
                    if route_resolver.on_demand is not None:
                        route_resolver.on_demand.start()
                        participants = (route_resolver.on_demand, *participants)
                    if endpoint_configuration_manager is not None and endpoint_pool is not None:
                        endpoint_configuration_manager.bind_live_routes(route_resolver)
                        if harness is not None:
                            endpoint_configuration_manager.bind_primary(harness, inference_model_fleet)
                    if endpoint_configuration_manager is not None and endpoint_configuration_manager.load_error:
                        route_resolver.endpoint_pool_error = endpoint_configuration_manager.load_error
            if args.command == "serve":

                _startup_milestone("tools_and_endpoints")

                def _health() -> Mapping[str, Any]:
                    if application_services is None:
                        raise RuntimeError(
                            "application-service readiness was observed before composition"
                        )
                    return project_application_readiness(
                        application_services,
                        listener_ready=True,
                        service_id=AGENT_ROCKO_SERVICE_ID,
                        build_id=(os.environ.get("AR_BUILD_ID") or "release-0.1.0"),
                        instance_id=composition.instance_id,
                        subsystems={
                            "embedded_engines": (
                                "enabled"
                                if runtime is not None and runtime.engines_running
                                else "disabled"
                            ),
                            "harness": (
                                "enabled" if harness is not None and harness.runtime.worker is not None else "disabled"
                            ),
                            "model_hub": (
                                "enabled"
                                if model_hub_manager is not None
                                else "disabled"
                            ),
                            "orchestrator_fabric": (
                                "enabled"
                                if orchestrator_fabric is not None
                                else "disabled"
                            ),
                            "settings": (
                                "enabled"
                                if settings_authority is not None
                                else "disabled"
                            ),
                            "canvas": (
                                "enabled"
                                if canvas_authority is not None
                                else "disabled"
                            ),
                            "browser_control": (
                                "enabled"
                                if browser_control_runtime is not None
                                and browser_control_runtime.availability()["available"]
                                else "blocked"
                            ),
                            "generic_omni_workers": (
                                "enabled"
                                if omni_private_worker_manager is not None
                                else "blocked"
                            ),
                            "schedule_dispatch": (
                                schedule_dispatch_service.snapshot().state
                                if schedule_dispatch_service is not None
                                else "disabled"
                            ),
                            "mailbox_wake_delivery": (
                                mailbox_wake_delivery.snapshot().state
                                if mailbox_wake_delivery is not None
                                else "disabled"
                            ),
                            "creative_resource_ownership": (
                                "enabled"
                                if creative_resource_authority is not None
                                else "disabled"
                            ),
                            "vme_project": (
                                "enabled" if vme_runtime is not None else "disabled"
                            ),
                            "vme_audio": (
                                "enabled"
                                if vme_audio_runtime is not None
                                and vme_audio_runtime.availability()["available"]
                                else "blocked"
                            ),
                            "media_audio": (
                                "enabled"
                                if media_audio_runtime is not None
                                and media_audio_runtime.availability()["available"]
                                else "blocked"
                            ),
                            "finished_media": (
                                "enabled"
                                if finished_media_runtime is not None
                                and finished_media_runtime.availability()["available"]
                                else "blocked"
                            ),
                            "vme_render": (
                                "enabled"
                                if vme_render_runtime is not None
                                and vme_render_runtime.availability()["available"]
                                else "blocked"
                            ),
                            "vme_beats": (
                                "enabled"
                                if vme_beat_runtime is not None
                                and vme_beat_runtime.availability()["available"]
                                else "blocked"
                            ),
                        },
                    )

                comfy_completion = None
                if workflow_runtime is not None:
                    comfy_completion = ComfyCompletionDelivery(workflow_runtime, comfy_runtime)
                    workflow_runtime.delivery.bind_comfy_completion(comfy_completion)
                    from .runtime_update_delivery import RuntimeUpdateDelivery
                    runtime_delivery = RuntimeUpdateDelivery(workflow_runtime, runtime_update_jobs, component_setup_jobs)
                    workflow_runtime.delivery.bind_runtime_updates(runtime_delivery)
                    runtime_update_jobs.delivery = runtime_delivery
                    component_setup_jobs.delivery = runtime_delivery
                from .model_hub_removal import HubModelRemoval
                comfy_bindings = (ComfyModelBindings(comfy_supervisors.state_root, model_hub_manager)
                                 if comfy_supervisors is not None and model_hub_manager is not None else None)
                comfy_application_bindings = build_comfy_application_service_bindings(
                    comfy_runtime,
                    fabric=orchestrator_fabric,
                    completion_delivery=comfy_completion,
                    browser=browser_control_runtime,
                    supervisors=comfy_supervisors,
                    catalog=comfy_workflow_catalog,
                    model_bindings=comfy_bindings,
                )
                omni_generation_binding = (
                    build_omni_generation_application_service_binding(
                        runtime,
                        product_artifacts,
                        DurableJobDocumentStore(
                            composition.state_root
                            / "jobs"
                            / "omni-application-operations.sqlite3"
                        ),
                        generic_manager=omni_private_worker_manager,
                        operation_directory=operation_directory,
                        operation_log=composition.operation_log,
                    )
                )
                if ingress_policy.mode == "loopback_http" and args.port:
                    comfy_bridge = ComfyBridge(
                        ingress=server_arguments["remote_ingress_authority"],
                        lifecycle=composition.private_workers,
                        operations=comfy_runtime.operation_store,
                        artifacts=product_artifacts,
                        omni=omni_generation_binding,
                        callback_url=f"http://127.0.0.1:{args.port}/api/v1/comfy/bridge",
                    )
                    comfy_supervisors.configure_bridge(comfy_bridge)
                    comfy_application_bindings = (
                        *comfy_application_bindings, comfy_bridge.binding(),
                    )
                finished_media_bindings = (
                    build_finished_media_application_service_bindings(
                        finished_media_runtime,
                        include_vme_compatibility_alias=False,
                    )
                )
                render_completion = None
                if workflow_runtime is not None:
                    render_completion = RenderCompletionDelivery(workflow_runtime, vme_render_runtime)
                    workflow_runtime.delivery.bind_render_completion(render_completion)
                vme_render_binding = build_vme_render_application_service_binding(
                    vme_render_runtime, fabric=orchestrator_fabric, completion_delivery=render_completion
                )
                vme_beat_binding = (
                    build_vme_beat_analysis_application_service_binding(
                        vme_beat_runtime
                    )
                )
                tts_application_bindings = build_tts_application_service_bindings(
                    runtime,
                    product_artifacts,
                    DurableJobDocumentStore(
                        composition.state_root
                        / "jobs"
                        / "tts-application-operations.sqlite3"
                    ),
                    operation_directory=operation_directory,
                    operation_log=composition.operation_log,
                    resource_authority=creative_resource_authority,
                    resource_vector=creative_resource_vector,
                    runtime_starter=(
                        None
                        if runtime is None
                        else lambda context: runtime.start(
                            cancelled=context.cancelled,
                            deadline_monotonic_ns=context.deadline_monotonic_ns,
                        )
                    ),
                    runtime_stopper=(  # sw23: ends only the speech gateway
                        None
                        if runtime is None
                        else lambda before_stop: runtime.stop_speech(before_stop=before_stop)
                    ),
                )

                def _binding(capability_id: str, bindings: Sequence[Any]) -> Any:
                    matches = tuple(
                        item
                        for item in bindings
                        if getattr(item, "capability_id", None) == capability_id
                    )
                    if len(matches) != 1:
                        raise RuntimeError(
                            f"expected one {capability_id} application binding"
                        )
                    return matches[0]

                vme_application_bindings = build_vme_application_service_bindings(
                    vme_application_authority
                )
                vme_speech_runtime.bind(
                    _binding("tts.synthesize", tts_application_bindings),
                    _binding("vme.timeline", vme_application_bindings),
                )
                vme_speech_binding = vme_speech_runtime.binding()
                creator_production_runtime.bind(_binding("tts.manage", tts_application_bindings), completion_delivery=render_completion)
                if workflow_runtime is not None:
                    production_stage = ProductionStageDelivery(workflow_runtime, creator_production_runtime)
                    creator_production_runtime.stage_delivery = production_stage
                    workflow_runtime.delivery.bind_production_stage(production_stage)
                vme_transcription_binding = (
                    build_vme_transcription_application_service_binding(
                        product_artifacts,
                        _binding("tts.transcribe", tts_application_bindings),
                        _binding("vme.timeline", vme_application_bindings),
                        optional_component_state,
                    )
                )

                control_bindings = build_control_application_service_bindings(
                    operation_directory,
                    (
                        application_service_cancel_adapter(
                            "comfy.workflow",
                            _binding("comfy.workflows", comfy_application_bindings),
                        ),
                        application_service_cancel_adapter(
                            "media.finish",
                            _binding("media.finish", finished_media_bindings),
                        ),
                        application_service_cancel_adapter(
                            "vme.render", vme_render_binding
                        ),
                        application_service_cancel_adapter(
                            "vme.beats", vme_beat_binding
                        ),
                        application_service_cancel_adapter(
                            "omni.application_operation",
                            omni_generation_binding,
                            fixed_payload={"engine_id": MINIMAX_MUSIC3_ENGINE_ID},
                        ),
                        application_service_cancel_adapter(
                            "tts.application_operation",
                            _binding("tts.synthesize", tts_application_bindings),
                        ),
                    ),
                    composition.resource_broker,
                    owner_instance_id=composition.instance_id,
                    receipt_store=open_control_receipt_store(
                        composition.state_root / "controls" / "control-receipts.sqlite3",
                        operation_log=composition.operation_log,
                    ),
                )
                inference_team_adoptions = open_inference_team_adoption_authority(
                    composition.state_root / "inference-fleet",
                    fabric=orchestrator_fabric,
                    operation_log=composition.operation_log,
                    routing_policy=(
                        None if harness is None else harness.runtime.routing_policy
                    ),
                )
                application_services = None

                def _capability_status_evidence(
                    capability_ids: Sequence[str],
                ) -> Mapping[str, Mapping[str, Any]]:
                    if application_services is None:
                        raise RuntimeError(
                            "application-service registry is not published"
                        )
                    catalog = application_services.catalog(include_unavailable=True)
                    statuses = {
                        item["capability_id"]: item["status"]
                        for item in catalog["capabilities"]
                    }
                    missing = sorted(set(capability_ids) - set(statuses))
                    if missing:
                        raise RuntimeError(
                            "required application capability is not declared: "
                            + missing[0]
                        )
                    return {
                        capability_id: statuses[capability_id]
                        for capability_id in capability_ids
                    }

                from .server_application_services import build_server_application_bindings
                # storage-engine part 2: storage.manage, built once; nothing scans or plans at start. A failure to
                # build it never stops the start: the capability then says unavailable and why.
                try:
                    from . import storage_cleanup
                    from .storage_application_services import build_storage_application_service_bindings
                    storage_bindings, storage_service = build_storage_application_service_bindings(
                        composition.state_root, artifact_store=product_artifacts,
                        operation_directory=operation_directory, hosted_media=hosted_media_runtime,
                        other_owners=(storage_cleanup.creator_production_owner_state(creator_production_runtime),
                                      storage_cleanup.speech_batch_owner_state(vme_speech_runtime)))
                except Exception:  # noqa: BLE001 - left unbound: the registry answers capability.unavailable
                    storage_bindings, storage_service = (), None
                from .role_packs import RolePacksHost
                from .rocko_apps_host import (
                    build_connector_github_publisher, build_connector_github_searcher, build_connector_role_pack_fetcher,
                )

                role_packs_host = RolePacksHost(
                    composition.state_root / "role_packs",
                    github_publisher=(build_connector_github_publisher(connector_manager)
                                      if connector_manager is not None else None),
                    github_searcher=(build_connector_github_searcher(connector_manager)
                                     if connector_manager is not None else None),
                    github_private_fetcher=(build_connector_role_pack_fetcher(connector_manager)
                                            if connector_manager is not None else None),
                )
                try:
                    from .rocko_apps_host import (
                        RockoAppsHost,
                        build_resource_broker_gpu_hooks,
                    )
                    from .rocko_apps_application_services import build_rocko_apps_application_service_bindings
                    _apps_root_env = os.environ.get("AR_APPS_ROOT", "").strip()
                    _gpu_acq, _gpu_rel = build_resource_broker_gpu_hooks(
                        composition.resource_broker
                    )
                    rocko_apps_host = RockoAppsHost(
                        Path(_apps_root_env) if _apps_root_env else (composition.state_root / "apps"),
                        state_root=composition.state_root,
                        component_state=optional_component_state,
                        github_publisher=(
                            build_connector_github_publisher(connector_manager)
                            if connector_manager is not None
                            else None
                        ),
                        github_searcher=(
                            build_connector_github_searcher(connector_manager)
                            if connector_manager is not None
                            else None
                        ),
                        gpu_lease_acquire=_gpu_acq,
                        gpu_lease_release=_gpu_rel,
                        artifact_store=product_artifacts,
                        auto_seed_manager=True,
                    )
                    rocko_apps_bindings = build_rocko_apps_application_service_bindings(rocko_apps_host)
                    participants = (rocko_apps_host, *participants)
                except Exception:  # noqa: BLE001 - left unbound: the registry answers capability.unavailable
                    rocko_apps_host, rocko_apps_bindings = None, ()
                application_services = build_core_product_application_services(
                    _health,
                    shutdown_provider=_shutdown_components,
                    operation_directory=operation_directory,
                    artifact_store=product_artifacts,
                    product_state_projection=product_state_projection,
                    additional_bindings=(
                        *build_server_application_bindings(server_access, server_arguments["remote_ingress_authority"], gateway_cli_routes,
                            scope_provider=lambda: {s for d in load_application_service_catalog() for s in d.required_scopes}),
                        *build_settings_application_service_bindings(
                            settings_authority,
                            scope_authorizer=first_party_scope_authorizer,  # parity-1
                        ),
                        *storage_bindings,
                        *rocko_apps_bindings,
                        *build_canvas_application_service_bindings(canvas_authority, workspace=workspace_experiments, fabric=orchestrator_fabric, previews=canvas_preview_runtime),
                        *comfy_application_bindings,
                        build_omni_management_application_service_binding(
                            lifecycle=composition.private_workers,
                            component_state=optional_component_state,
                            runtime=runtime,
                            generic_manager=omni_private_worker_manager,
                            model_hub=model_hub_manager,
                        ),
                        omni_generation_binding,
                        *finished_media_bindings,
                        build_hosted_media_application_service_binding(hosted_media_runtime),
                        vme_render_binding,
                        vme_beat_binding,
                        build_media_audio_application_service_binding(
                            media_audio_runtime
                        ),
                        *tts_application_bindings,
                        *vme_application_bindings,
                        vme_transcription_binding,
                        vme_speech_binding,
                        creator_production_runtime.binding(fabric=orchestrator_fabric),
                        build_vme_audio_application_service_binding(vme_audio_runtime),
                        *build_observability_application_service_bindings(
                            observability_authority,
                            operation_log=composition.operation_log,
                            resource_provider=composition.resource_broker,
                            host_counter_source=host_counter_source,
                            state_directory=composition.state_root / "observability",
                        ),
                        build_log_application_service_binding(
                            composition.operation_log,
                            read_log=_read_log(composition.operation_log),
                            index=log_index,
                            event_store_of=lambda: getattr(orchestrator_fabric, "event_store", None),
                            jobs_root_of=lambda: (composition.state_root / "cli-jobs"),
                            artifacts_database_of=lambda: product_artifacts.database_path,
                            delivery_ties=lambda workflow_id: _delivery_ties(workflow_runtime, workflow_id),
                            page_poll_sample_seconds=PAGE_POLL_SAMPLE_SECONDS,  # cut1 (K5)
                        ),
                        *build_component_application_service_bindings(
                            optional_component_state,
                            native_manager=native_component_service,
                            upstream_update_provider=native_cli_updates,
                            native_cli_auth=native_cli_auth,
                            pack_manager=component_pack_service,
                            component_setup_jobs=component_setup_jobs,
                            runtime_updates=runtime_update_jobs,
                            model_harness=harness,
                            resource_provider=composition.resource_broker,
                            private_worker_provider=composition.private_workers,
                            model_fleet_manager=inference_model_fleet,
                            lm_studio_manager=lm_studio_manager,
                            lm_studio_unavailable_reason=lm_studio_unavailable_reason,
                            model_route_resolver=(None if orchestrator_fabric is None else orchestrator_fabric.model_route_execution_resolver),
                            endpoint_configuration_manager=endpoint_configuration_manager,
                            team_adoption_authority=inference_team_adoptions,
                            capability_status_provider=(_capability_status_evidence),
                            operation_directory=operation_directory,
                            image_worker_routes=lambda: _image_worker_routes(gateway_cli_routes, comfy_supervisors),  # planfix1
                            mediated_image_routes=lambda rows: _mediated_image_routes(rows, comfy_supervisors,  # imgroute1
                                                                                         gateway_cli_routes),  # markfix1
                            worker_comfy_starts=lambda: _worker_comfy_starts(gateway_cli_routes),  # imgfix4 (A)
                        ),
                        *build_model_hub_application_service_bindings(
                            model_hub_manager, removal=HubModelRemoval(model_hub_manager,
                                state_root=composition.state_root, fleet=inference_model_fleet,
                                on_demand=getattr(getattr(orchestrator_fabric, "model_route_execution_resolver", None),
                                                  "on_demand", None),
                                endpoints=endpoint_configuration_manager, comfy=comfy_bindings,
                                supervisors=comfy_supervisors),
                        ),
                        *(
                            ()
                            if harness is None and inference_model_fleet is None and inference_runtime is None
                            else build_harness_application_service_bindings(
                                harness,
                                build_id=os.environ.get("AR_BUILD_ID")
                                or "release-0.1.0",
                                instance_id=composition.instance_id,
                                model_fleet_manager=inference_model_fleet,
                                inference_runtime=inference_runtime,
                                model_route_resolver=(None if orchestrator_fabric is None else orchestrator_fabric.model_route_execution_resolver),
                            )
                        ),
                        *(
                            ()
                            if harness is None
                            or harness.skill_route_authority is None
                            else build_published_skill_route_application_service_bindings(
                                harness.skill_route_authority
                            )
                        ),
                        *build_orchestrator_application_service_bindings(
                            orchestrator_fabric,
                            workflow_runtime=workflow_runtime,
                            role_packs_host=role_packs_host,
                        ),
                        *control_bindings,
                        build_browser_control_application_service_binding(
                            browser_control_runtime, model_fleet=inference_model_fleet,
                            finished_media=finished_media_runtime,  # Source215: own frames are readable.
                        ),
                        *(
                            ()
                            if connector_manager is None
                            else (
                                build_connector_invoke_binding(connector_manager),
                                build_connector_manage_binding(connector_manager),
                            )
                        ),
                        build_api_contract_application_service_binding(),
                        *build_workspace_experiment_application_service_bindings(
                            workspace_experiments, fabric=orchestrator_fabric, native_runner=workspace_native_runner
                        ),
                        *build_git_publication_application_service_bindings(
                            git_publications,
                            unavailable_reason=(
                                None if git_publications is not None
                                else "Reviewed Git publication needs the workspace experiment store, which could "
                                     "not be opened at start"
                                if workspace_experiments is None
                                else "The saved Git publication store could not be opened at start; reviewed Git "
                                     "publication is unavailable until the store is repaired or removed"
                                if source_git_root.is_dir() and not source_git_root.is_symlink()
                                else "This installation's source is not a Git repository, so there is nothing to "
                                     "publish from"
                            ),
                        ),
                    ),
                    audit_sink=_combined_application_service_audit_sink(
                        composition.operation_log,
                        observability_authority,
                        writer=telemetry_writer,
                        read_log=_read_log(composition.operation_log),  # Source338a (B6)
                    ),
                )
                _startup_milestone("application_bindings")
                self_index_monitor = orchestrator_fabric.prepare_self_index(application_services)
                # Wave 10: hold the first schedule clock tick until AR serves (serving() below the listener),
                # then wait briefly so initial chat loads get uncontested SQLite access.
                schedule_dispatch_service.hold()
                schedule_dispatch_service.start(startup_delay_seconds=20.0)
                # Wave 20: hold the first mailbox-wake recovery scan until AR serves (serving() below the listener).
                mailbox_wake_delivery.hold()
                mailbox_wake_delivery.start()
                # The historical workflow scan waits until AR serves (serving() below the listener); new
                # submissions still launch at once. Stagger historical delivery scanning slightly on cold boot.
                workflow_runtime.delivery._startup_scan_delay = 12.0
                workflow_runtime.hold(post_serve_delay=25.0)
                workflow_runtime.start()
                _startup_milestone("capability_recovery_and_schedulers")
                server_arguments["application_services"] = application_services
                server_arguments["artifact_store"] = product_artifacts
                if rocko_apps_host is not None:
                    server_arguments["rocko_apps_host"] = rocko_apps_host
                if connector_manager is not None:
                    server_arguments["connector_oauth_callback"] = connector_manager.oauth_callback
            if args.command == "serve" or runtime is not None or harness is not None:
                server_arguments["shutdown_callback"] = _shutdown_components
            if runtime is not None:
                server_arguments["tts_runtime"] = runtime
                server_arguments["omni_runtime"] = runtime
            if vme_runtime is not None:
                server_arguments["vme_runtime"] = vme_runtime
            if harness is not None:
                server_arguments["harness_runtime"] = harness.runtime
                server_arguments["harness_repository_root"] = harness.repository_root
            installed_build_id = os.environ.get("AR_BUILD_ID")
            if args.command == "serve" and installed_build_id:
                server_arguments["build_id"] = installed_build_id
                server_arguments["instance_id"] = composition.instance_id
            server = make_server_from_checkpoint(args.checkpoint, **server_arguments)
            if server_access is not None:
                server_access.port = server.server_address[1]
                server_access.local_url = f"http://127.0.0.1:{server.server_address[1]}"
                def _network_listener(host, port, tls):
                    network_arguments = dict(server_arguments, host=host, port=port,
                        tls_context=tls, remote_ingress_policy=RemoteIngressBindPolicy("direct_tls"),
                        remote_ingress_authority=_configured_remote_ingress_authority(
                            composition.state_root / "ingress" / "remote-clients.sqlite3",
                            audit_sink=ingress_audit_sink)[0])
                    return make_server_from_checkpoint(args.checkpoint, **network_arguments)
                if server_arguments.get("tls_context") is None and server_arguments.get("host", "127.0.0.1") == "127.0.0.1":
                    server_access.attach(_network_listener)
            if native_cli_auth is not None:
                participants = (native_cli_auth, *participants)
            if native_cli_updates is not None:
                participants = (native_cli_updates, *participants)
                if runtime_update_jobs is not None:
                    runtime_update_jobs.start()
            if gateway_cli_routes is not None and orchestrator_fabric is not None:
                from .account_tool_startup import AccountToolStartup
                account_startup = AccountToolStartup(composition.state_root, gateway_cli_routes, orchestrator_fabric,
                                                     composition.operation_log, first_page)
                orchestrator_fabric.account_tool_startup = account_startup
                participants = (account_startup, *participants)
            if orchestrator_fabric is not None:
                # Source214: move idle chat agents to a routing update off the chat path, once the listener is up.
                if self_index_monitor is not None:
                    # No index open (and its database check) until AR serves, then stagger past initial chat reads.
                    self_index_monitor.post_serve_delay = 45.0
                    self_index_monitor.hold()
                    participants = (self_index_monitor.start(), *participants)
                orchestrator_fabric.start_idle_routing_rebind(delay_seconds=15.0)
                # A1 (2026-11-16): AR clears the project copies of conversations unused past the setting by itself,
                # in the background, and makes room at the copy limit before a creation is refused.
                # A1 fix 7: a shutdown participant, as the Python follow is, so a pass ends at a safe point.
                from .workspace_copy_retirement import start_copy_retirement
                # c2fix: with the host test runner, as the remove action has it, so a copy with test runs is removed.
                copy_retirement = start_copy_retirement(
                    orchestrator_fabric,
                    native_runner=workspace_native_runner,
                    hold=True,
                    post_serve_delay=60.0,
                )
                if copy_retirement is not None:
                    participants = (copy_retirement, *participants)
            # storage-engine rework 3: a running storage check, preview or cleanup ends at a safe point at shutdown
            # (a cleanup between items) and writes its account first.
            if storage_service is not None:
                participants = (storage_service, *participants)
                # storage-engine part 3: the automatic keeper, a thread that first looks ten minutes from now and then
                # cleans by the keep settings once a day while AR is idle; stopped first at shutdown. Never raises.
                from .storage_keeper import start_storage_keeper
                storage_keeper = start_storage_keeper(storage_service, orchestrator_fabric)
                if storage_keeper is not None:
                    participants = (storage_keeper, *participants)
            _startup_milestone("listener")
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            serve_failed = True  # A startup failure is a crash to the guardian, never "stopping".
            try:
                _shutdown_components()
            except (OSError, RuntimeError, TypeError, ValueError) as shutdown_error:
                if hasattr(exc, "add_note"):
                    exc.add_note(f"distro cleanup also failed: {shutdown_error}")
            print(f"error: {exc}", file=sys.stderr)
            return 1
        previous_sigterm = None
        result = 0
        try:
            if args.command == "serve" or runtime is not None or harness is not None:
                previous_sigterm = signal.getsignal(signal.SIGTERM)

                def _terminate_runtime(_signum: int, _frame: Any) -> None:
                    # No file or log I/O in the signal handler: the finally below says "stopping" on the unwind.
                    raise KeyboardInterrupt

                signal.signal(signal.SIGTERM, _terminate_runtime)
            host, port = server.server_address[:2]
            scheme = (
                "https" if server_arguments.get("tls_context") is not None else "http"
            )
            print(f"Agent Rocko ingress: {scheme}://{host}:{port}", flush=True)
            if log_index is not None:
                log_index.ready()  # Source342a (X1): AR serves from here; the log index may begin its passes.
            if self_index_monitor is not None:
                self_index_monitor.serving()  # The same point; the implementation index opens after its settle.
            if copy_retirement is not None:
                copy_retirement.serving()  # Stagger idle project-copy scan past cold-boot reads.
            if workflow_runtime is not None:
                workflow_runtime.serving()  # The same point; the historical workflow scan may begin.
            if schedule_dispatch_service is not None:
                schedule_dispatch_service.serving()  # Wave 10: the same point; the schedule clock may begin.
            if mailbox_wake_delivery is not None:
                mailbox_wake_delivery.serving()  # Wave 20: the same point; mailbox wake recovery may begin.
            if composition is not None and composition.resource_broker is not None:
                resource_retention_thread = _start_resource_retention(
                    composition.resource_broker, resource_retention_stop
                )
            if runtime_update_jobs is not None:
                runtime_update_jobs.serving()  # Source350a F2: the same point; its one start-up sweep may begin.
            if python_environment_follow is not None:
                python_environment_follow.serving()  # Baby step 8 (F13): the same point; its one follow-up may begin.
            if composition is not None:
                # Source348a: tell the Windows guardian this launch now serves; advisory, never stops the serve.
                from .runtime_state_word import record as record_state_word, write as write_state_word
                record_state_word(composition.operation_log,
                                  write_state_word("serving", composition.instance_id), composition.instance_id)
            if account_startup is not None:
                account_startup.thread.start()
            server.serve_forever()
        except KeyboardInterrupt:
            result = 0
        except BaseException:
            serve_failed = True
            raise
        finally:
            _leave_stopping_word()
            server.server_close()
            try:
                _shutdown_components()
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                print(f"error: {exc}", file=sys.stderr)
                result = 1
            if previous_sigterm is not None:
                signal.signal(signal.SIGTERM, previous_sigterm)
        return result
    if args.command == "operation":
        _load_lazy("run_repository_operation", "CheckpointStatusError", "create_status_adapter", "render_status_text")
        if args.operation_command in {"run", "resume"}:
            try:
                run_inputs = {
                    "repository_root": args.repository_root,
                    "inspection_paths": tuple(args.inspection_paths or ("src",)),
                    "inspection_artifact": _load_json_object(
                        args.inspection_artifact, "inspection artifact"
                    ),
                    "worker_result_artifact": _load_json_object(
                        args.worker_result_artifact, "worker result artifact"
                    ),
                    "verification": _load_json_object(
                        args.verification, "verification observation"
                    ),
                    "review_verdict": _load_review_verdict(args.review_verdict),
                    "allow_synthetic_demo": args.allow_synthetic_demo,
                }
                result = (
                    _resume_operation(
                        args.checkpoint,
                        run_inputs=run_inputs,
                    )
                    if args.operation_command == "resume"
                    else run_repository_operation(
                        args.checkpoint,
                        **run_inputs,
                    )
                )
                print(
                    json.dumps(
                        result,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    )
                )
            except (
                CheckpointStatusError,
                OSError,
                ValueError,
                InterruptedError,
            ) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            return 0
        if args.operation_command == "status":
            try:
                adapter = create_status_adapter(args.checkpoint)
                status = adapter.to_json_serializable()
                if args.format == "text":
                    print(render_status_text(status))
                else:
                    print(
                        json.dumps(
                            status,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                    )
            # Keep checkpoint failures on the CLI's normal error path. The
            # adapter reports malformed content with CheckpointStatusError,
            # while filesystem and serialization failures can still surface
            # as their underlying built-in exceptions.
            except (
                CheckpointStatusError,
                OSError,
                UnicodeError,
                ValueError,
                TypeError,
            ) as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            return 0
        return 2
    if args.command == "foundation" and args.foundation_command != "validate":
        return 2
    if args.command == "product" and args.product_command != "validate":
        return 2
    if args.command not in {"validate", "foundation", "product"}:  # pragma: no cover
        return 2
    manifest_path = args.manifest_path
    try:
        load_product_manifest(manifest_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {_diagnostic(exc, manifest_path)}", file=sys.stderr)
        return 1
    print(f"Agent Rocko product manifest valid: {Path(manifest_path)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
