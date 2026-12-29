"""Discovery-140 dynamic upstream engine review and install mediated tools."""

from __future__ import annotations

from dataclasses import replace
import time
from types import SimpleNamespace
from typing import Any

import pytest

from agent_rocko.application_services import (
    ApplicationPrincipal,
    ApplicationServiceContext,
    ApplicationServiceDefinition,
    ApplicationServiceError,
    ApplicationServiceRegistry,
)
from agent_rocko.component_application_services import (
    build_component_application_service_bindings,
)
from agent_rocko.harness_routing import default_harness_routing_policy
from agent_rocko.mediated_application_services import (
    application_service_tool_catalog,
)
from agent_rocko.mediated_tool_builtin import (
    default_mediated_tool_registry,
    tool_discovery_version_for_binding,
)
from agent_rocko.mediated_tool_contracts import (
    TOOL_DISCOVERY_SCHEMA_VERSIONS,
    MediatedToolContext,
)
from agent_rocko.model_provider import ModelRoute
from agent_rocko.optional_components import OptionalComponentStateAuthority


class _FakeNativeManager:
    qualified_component_ids = ("inference.llama-cpp.expert-cache",)

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def plan(self, component_id: str, *, confirm_expensive: bool = False) -> dict[str, Any]:
        self.calls.append(("plan", component_id, confirm_expensive))
        return {
            "component_id": component_id,
            "bundled": True,
            "executes_commands": False,
        }

    def install(
        self,
        component_id: str,
        reviewed_bundle: dict[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        self.calls.append(("install", component_id, reviewed_bundle, confirmed, operation_id, timeout_seconds))
        return {"component_id": component_id, "status": "installed"}

    def plan_release(self, component_id: str) -> dict[str, Any]:
        return {"component_id": component_id}

    def release(
        self,
        component_id: str,
        reviewed_plan: dict[str, Any],
        *,
        confirmed: bool,
        operation_id: str,
    ) -> dict[str, Any]:
        return {"component_id": component_id, "status": "released"}


class _FakeLatestReleases:
    def __init__(self, *, supported: set[str], preparations: dict[str, dict[str, Any]]) -> None:
        self.supported = set(supported)
        self.preparations = dict(preparations)
        self.saved: dict[str, dict[str, Any]] = {}
        self.review_calls: list[dict[str, Any]] = []
        self.check_install_calls: list[dict[str, Any]] = []
        self.scopes = SimpleNamespace(
            read_view=lambda authority: (authority.catalog, authority.observe()),
            selected=lambda _component_id: None,
            plan_native_release=lambda component_id, *, base_manager: base_manager.plan_release(component_id),
            release_native=lambda component_id, plan, *, base_manager, **kwargs: base_manager.release(
                component_id, plan, **kwargs
            ),
        )

    def supports(self, component_id: str) -> bool:
        return component_id in self.supported

    def check_bundled_install(self, component_id: str) -> None:
        return None

    def review(
        self,
        *,
        owner_id: str,
        operation_id: str,
        component_id: str,
        ref: str | None = None,
        cancelled: Any = None,
    ) -> dict[str, Any]:
        self.review_calls.append(
            {
                "owner_id": owner_id,
                "operation_id": operation_id,
                "component_id": component_id,
                "ref": ref,
            }
        )
        reference = f"optional-release-review-{len(self.saved) + 1:064x}"[:88]
        preparation = dict(self.preparations[component_id])
        body = {
            "schema_version": 1,
            "owner_id": owner_id,
            "operation_id": operation_id,
            "component_id": component_id,
            "requested_ref": ref,
            "preparation": preparation,
        }
        self.saved[reference] = body
        return self._view(reference, body)

    def _view(self, reference: str, body: dict[str, Any]) -> dict[str, Any]:
        return {
            "review_reference": reference,
            "component_id": body["component_id"],
            "requested_ref": body["requested_ref"],
            "preparation": dict(body["preparation"]),
        }

    def bundle(self, review: dict[str, Any]) -> dict[str, Any]:
        return {
            "schema_version": 3,
            "component_id": review["component_id"],
            "upstream_review": review,
            "executes_commands": False,
        }

    def check_install(self, reference: str, *, owner_id: str) -> dict[str, Any]:
        self.check_install_calls.append({"reference": reference, "owner_id": owner_id})
        if reference not in self.saved:
            raise KeyError(reference)
        body = self.saved[reference]
        if owner_id not in {body["owner_id"], "user"}:
            raise PermissionError("Optional release review belongs to another request owner")
        return body


def _build_registry(
    tmp_path,
    *,
    latest_releases: _FakeLatestReleases | None,
) -> tuple[ApplicationServiceRegistry, dict[str, Any], list[tuple[str, dict[str, Any]]], _FakeNativeManager]:
    authority = OptionalComponentStateAuthority(tmp_path / "state")
    native = _FakeNativeManager()
    submit_calls: list[tuple[str, dict[str, Any]]] = []
    runtime_updates = SimpleNamespace(
        delivery=None,
        latest_releases=latest_releases,
        submit=lambda action, **kwargs: submit_calls.append((action, kwargs))
        or {"job_id": f"runtime-update-{len(submit_calls)}", "state": "queued", "action": action},
    )
    bindings = {
        binding.capability_id: binding
        for binding in build_component_application_service_bindings(
            authority,
            native_manager=native,
            runtime_updates=runtime_updates,
        )
    }
    registry = ApplicationServiceRegistry()
    for capability_id, scope in (("components.read", "components:read"), ("components.manage", "components:manage")):
        registry.declare(
            ApplicationServiceDefinition(
                capability_id,
                f"Test {capability_id}",
                required_scopes=(scope,),
            )
        )
        registry.bind(
            capability_id,
            bindings[capability_id].handler,
            bindings[capability_id].status_provider,
        )
    registry.freeze()
    return registry, bindings, submit_calls, native


def _tool_context(tmp_path, *, operation_id: str = "op-review-1") -> MediatedToolContext:
    return MediatedToolContext(
        workspace_root=tmp_path,
        operation_id=operation_id,
        workload_id="work-1",
        invocation_id="inv-1",
        lease_id="lease-1",
        fencing_token=1,
        started_at_ns=time.time_ns(),
    )


def _service_context(principal_id: str = "capsule/rocko", *, operation_id: str = "op-1") -> ApplicationServiceContext:
    return ApplicationServiceContext(
        request_id="req-1",
        principal=ApplicationPrincipal.internal(principal_id, ("components:read", "components:manage")),
        operation_id=operation_id,
    )


def test_discovery_140_exposes_engine_release_tools_and_139_stays_replay_preserved(tmp_path):
    policy = default_harness_routing_policy()
    assert policy.version == "2.170.0"
    assert 140 in TOOL_DISCOVERY_SCHEMA_VERSIONS
    binding = policy.bind("chat", ModelRoute("fixture", "http://127.0.0.1:1234", "fixture"), core_system_prompt="C")
    assert tool_discovery_version_for_binding(binding) == 145
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.169.0")) == 144
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.168.0")) == 143
    assert tool_discovery_version_for_binding(replace(binding, policy_version="2.164.0")) == 139

    services, _bindings, _calls, _native = _build_registry(tmp_path, latest_releases=None)

    cat_139 = application_service_tool_catalog(services, principal_id="capsule/rocko", discovery_version=139)
    reg_139 = default_mediated_tool_registry(application_tool_catalog=cat_139, discovery_version=139)
    with pytest.raises(Exception):
        reg_139.resolve("application.components.review_engine_release", "1.0.0")
    with pytest.raises(Exception):
        reg_139.resolve("application.components.install_engine_release", "1.0.0")
    review_139 = reg_139.resolve("application.components.review_installation", "1.1.0")
    assert "review_engine_release" not in review_139.definition.description

    cat_140 = application_service_tool_catalog(services, principal_id="capsule/rocko", discovery_version=140)
    reg_140 = default_mediated_tool_registry(application_tool_catalog=cat_140, discovery_version=140)
    review_engine = reg_140.resolve("application.components.review_engine_release", "1.0.0")
    install_engine = reg_140.resolve("application.components.install_engine_release", "1.0.0")
    review_140 = reg_140.resolve("application.components.review_installation", "1.2.0")

    assert review_engine.definition.effect == "read_only"
    assert review_engine.definition.approval_required is False
    review_schema = review_engine.definition.as_dict()["argument_schema"]
    assert review_schema["required"] == ["component_id"]
    assert set(review_schema["properties"]) == {
        "component_id",
        "release_target",
        "release_ref",
        "confirm_expensive",
    }
    assert review_schema["properties"]["release_target"]["enum"] == ["latest", "bundled"]

    assert install_engine.definition.effect == "external_effect"
    assert install_engine.definition.approval_required is True
    install_schema = install_engine.definition.as_dict()["argument_schema"]
    assert install_schema["required"] == ["component_id", "confirmed", "operation_id", "review_reference"]
    assert set(install_schema["properties"]) == {
        "component_id",
        "review_reference",
        "confirmed",
        "operation_id",
        "timeout_seconds",
        "prepared_review_sha256",
        "license_acceptances",
    }
    assert install_schema["properties"]["timeout_seconds"]["maximum"] == 7200

    assert "application.components.review_engine_release" in review_140.definition.description
    assert "application.components.install_engine_release" in review_140.definition.description
    assert review_140.definition.description.startswith(review_139.definition.description)


def test_mediated_review_and_install_engine_release_end_to_end(tmp_path):
    preparations = {
        "inference.vllm": {"recipe": "isolated-python-wheels", "may_compile": False, "asset": None},
        "inference.llama-cpp.stock": {"recipe": "llama-cmake", "may_compile": True, "asset": None},
        "inference.llama-cpp.fast": {"recipe": "llama-linux-cuda-asset", "may_compile": False, "asset": {"sha256": "1" * 64}},
    }
    latest = _FakeLatestReleases(
        supported={"inference.vllm", "inference.llama-cpp.stock", "inference.llama-cpp.fast"},
        preparations=preparations,
    )
    services, _bindings, submit_calls, native = _build_registry(tmp_path, latest_releases=latest)
    catalog = application_service_tool_catalog(services, principal_id="capsule/rocko", discovery_version=140)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=140)
    review_tool = registry.resolve("application.components.review_engine_release", "1.0.0")
    install_tool = registry.resolve("application.components.install_engine_release", "1.0.0")

    # 1. Review dynamic Python engine (omitting release_target uses smart "latest" default).
    ctx = _tool_context(tmp_path, operation_id="op-vllm-review")
    review_out = review_tool.handler(
        ctx,
        review_tool.definition.validate_arguments(
            {"component_id": "inference.vllm", "confirm_expensive": True, "release_ref": "0.10.0"}
        ),
    )
    assert review_out["ok"] is True
    bundle = review_out["result"]
    assert bundle["schema_version"] == 3
    ref = bundle["upstream_review"]["review_reference"]
    assert latest.review_calls[-1] == {
        "owner_id": "capsule/rocko",
        "operation_id": "op-vllm-review",
        "component_id": "inference.vllm",
        "ref": "0.10.0",
    }

    # 2. Stage-1 install via review_reference: omits timeout_seconds -> defaults to 1800 for PACK_PREPARATION_RECIPES.
    stage1_out = install_tool.handler(
        ctx,
        install_tool.definition.validate_arguments(
            {
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "install-vllm-s1",
            }
        ),
    )
    assert stage1_out["ok"] is True
    assert stage1_out["result"]["job_id"] == "runtime-update-1"
    action, kwargs = submit_calls[-1]
    assert action == "native_install"
    assert kwargs["component_id"] == "inference.vllm"
    assert kwargs["timeout_seconds"] == 1800
    assert kwargs["reviewed_bundle"] == bundle
    assert kwargs["prepared_review_sha256"] is None
    assert kwargs["accepted_license_sha256"] is None

    # 3. Stage-2 install via review_reference + prepared_review_sha256 + license_acceptances.
    prep_sha = "a" * 64
    lic_sha = "b" * 64
    stage2_out = install_tool.handler(
        ctx,
        install_tool.definition.validate_arguments(
            {
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "install-vllm-s2",
                "prepared_review_sha256": prep_sha,
                "license_acceptances": [{"license_id": "apache-2.0", "sha256": lic_sha}],
            }
        ),
    )
    assert stage2_out["ok"] is True
    action2, kwargs2 = submit_calls[-1]
    assert action2 == "native_install"
    assert kwargs2["prepared_review_sha256"] == prep_sha
    assert kwargs2["accepted_license_sha256"] == {"apache-2.0": lic_sha}

    # 4. Duplicate license_id rejected by mediated tool before reaching service.
    with pytest.raises(ValueError, match="repeat"):
        install_tool.handler(
            ctx,
            install_tool.definition.validate_arguments(
                {
                    "component_id": "inference.vllm",
                    "review_reference": ref,
                    "confirmed": True,
                    "operation_id": "install-vllm-dup",
                    "prepared_review_sha256": prep_sha,
                    "license_acceptances": [
                        {"license_id": "apache-2.0", "sha256": lic_sha},
                        {"license_id": "apache-2.0", "sha256": lic_sha},
                    ],
                }
            ),
        )

    # 5. Compiling native engine (may_compile=True, non-pack recipe) defaults omitted timeout_seconds to 1800.
    llama_review = review_tool.handler(
        _tool_context(tmp_path, operation_id="op-llama-review"),
        review_tool.definition.validate_arguments(
            {"component_id": "inference.llama-cpp.stock", "confirm_expensive": True}
        ),
    )["result"]
    llama_ref = llama_review["upstream_review"]["review_reference"]
    install_tool.handler(
        ctx,
        install_tool.definition.validate_arguments(
            {
                "component_id": "inference.llama-cpp.stock",
                "review_reference": llama_ref,
                "confirmed": True,
                "operation_id": "install-llama-compile",
            }
        ),
    )
    assert submit_calls[-1][1]["timeout_seconds"] == 1800

    # 6. Non-compiling native asset keeps 300s default when timeout_seconds is omitted.
    # Add an entry for a catalog component with may_compile=False, non-pack recipe.
    latest.supported.add("inference.llama-cpp.buun")
    latest.preparations["inference.llama-cpp.buun"] = {
        "recipe": "llama-linux-cuda-asset",
        "may_compile": False,
        "asset": {"sha256": "1" * 64},
    }
    asset_review = review_tool.handler(
        _tool_context(tmp_path, operation_id="op-buun-review"),
        review_tool.definition.validate_arguments(
            {"component_id": "inference.llama-cpp.buun", "confirm_expensive": True}
        ),
    )["result"]
    asset_ref = asset_review["upstream_review"]["review_reference"]
    install_tool.handler(
        ctx,
        install_tool.definition.validate_arguments(
            {
                "component_id": "inference.llama-cpp.buun",
                "review_reference": asset_ref,
                "confirmed": True,
                "operation_id": "install-buun-asset",
            }
        ),
    )
    assert submit_calls[-1][1]["timeout_seconds"] == 300

    # 7. Pinned-only component (not in latest.supported) omits release_target -> smart default "bundled".
    bundled_out = review_tool.handler(
        _tool_context(tmp_path, operation_id="op-expert-review"),
        review_tool.definition.validate_arguments(
            {"component_id": "inference.llama-cpp.expert-cache", "confirm_expensive": True}
        ),
    )
    assert bundled_out["ok"] is True
    assert bundled_out["result"]["bundled"] is True
    assert native.calls[-1] == ("plan", "inference.llama-cpp.expert-cache", True)


def test_native_install_service_validation_and_edge_cases(tmp_path):
    latest = _FakeLatestReleases(
        supported={"inference.vllm"},
        preparations={"inference.vllm": {"recipe": "isolated-python-wheels", "may_compile": False, "asset": None}},
    )
    _services, bindings, submit_calls, _native = _build_registry(tmp_path, latest_releases=latest)
    manage = bindings["components.manage"].handler
    ui_ctx = _service_context("first-party-ui:session-1", operation_id="op-ui-review")

    # release_ref=None is ignored cleanly on native_review.
    bundle = manage(
        ui_ctx,
        {
            "action": "native_review",
            "component_id": "inference.vllm",
            "confirm_expensive": True,
            "release_ref": None,
        },
    )
    ref = bundle["upstream_review"]["review_reference"]
    assert latest.review_calls[-1]["owner_id"] == "user"

    # Direct native_install with review_reference + license_acceptances (array -> dict conversion).
    prep_sha = "c" * 64
    lic_sha = "d" * 64
    result = manage(
        ui_ctx,
        {
            "action": "native_install",
            "component_id": "inference.vllm",
            "review_reference": ref,
            "confirmed": True,
            "operation_id": "ui-stage2",
            "prepared_review_sha256": prep_sha,
            "license_acceptances": [{"license_id": "mit", "sha256": lic_sha}],
        },
    )
    assert result["state"] == "queued"
    assert latest.check_install_calls[-1]["owner_id"] == "user"
    assert submit_calls[-1][1]["accepted_license_sha256"] == {"mit": lic_sha}

    # Passing both reviewed_bundle and review_reference -> 400 components.invalid_request.
    with pytest.raises(ApplicationServiceError) as both_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "reviewed_bundle": bundle,
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "both-err",
            },
        )
    assert both_err.value.status == 400 and both_err.value.code == "components.invalid_request"

    # Passing neither reviewed_bundle nor review_reference -> 400 components.invalid_request.
    with pytest.raises(ApplicationServiceError) as neither_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "confirmed": True,
                "operation_id": "neither-err",
            },
        )
    assert neither_err.value.status == 400 and neither_err.value.code == "components.invalid_request"

    # Mismatched component_id vs review_reference -> 409 components.request_rejected.
    with pytest.raises(ApplicationServiceError) as mismatch_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.sglang",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "mismatch-err",
            },
        )
    assert mismatch_err.value.status == 409 and mismatch_err.value.code == "components.request_rejected"

    # Unknown review_reference -> 409 components.request_rejected (not 503).
    with pytest.raises(ApplicationServiceError) as missing_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": "optional-release-review-" + "0" * 64,
                "confirmed": True,
                "operation_id": "missing-err",
            },
        )
    assert missing_err.value.status == 409 and missing_err.value.code == "components.request_rejected"

    # Duplicate license_id in license_acceptances -> 400 components.invalid_request.
    with pytest.raises(ApplicationServiceError) as dup_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "dup-err",
                "prepared_review_sha256": prep_sha,
                "license_acceptances": [
                    {"license_id": "mit", "sha256": lic_sha},
                    {"license_id": "mit", "sha256": lic_sha},
                ],
            },
        )
    assert dup_err.value.status == 400 and dup_err.value.code == "components.invalid_request"

    # Invalid sha256 in license_acceptances -> 400 components.invalid_request.
    with pytest.raises(ApplicationServiceError) as bad_sha_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "bad-sha-err",
                "prepared_review_sha256": prep_sha,
                "license_acceptances": [{"license_id": "mit", "sha256": "not-hex"}],
            },
        )
    assert bad_sha_err.value.status == 400 and bad_sha_err.value.code == "components.invalid_request"

    # Mutually exclusive license_acceptances and accepted_license_sha256 -> 400.
    with pytest.raises(ApplicationServiceError) as both_lic_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "both-lic-err",
                "prepared_review_sha256": prep_sha,
                "accepted_license_sha256": {"mit": lic_sha},
                "license_acceptances": [{"license_id": "mit", "sha256": lic_sha}],
            },
        )
    assert both_lic_err.value.status == 400 and both_lic_err.value.code == "components.invalid_request"

    # prepared_review_sha256 without licenses -> 400.
    with pytest.raises(ApplicationServiceError) as no_lic_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "no-lic-err",
                "prepared_review_sha256": prep_sha,
            },
        )
    assert no_lic_err.value.status == 400 and no_lic_err.value.code == "components.invalid_request"

    # licenses without prepared_review_sha256 -> 400.
    with pytest.raises(ApplicationServiceError) as no_prep_err:
        manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "no-prep-err",
                "license_acceptances": [{"license_id": "mit", "sha256": lic_sha}],
            },
        )
    assert no_prep_err.value.status == 400 and no_prep_err.value.code == "components.invalid_request"

    # Backward-compatible reviewed_bundle + accepted_license_sha256 still works.
    legacy = manage(
        ui_ctx,
        {
            "action": "native_install",
            "component_id": "inference.vllm",
            "reviewed_bundle": bundle,
            "confirmed": True,
            "operation_id": "legacy-stage2",
            "prepared_review_sha256": prep_sha,
            "accepted_license_sha256": {"mit": lic_sha},
        },
    )
    assert legacy["state"] == "queued"

    # review_reference when latest_releases is unavailable -> 503 components.latest_unavailable.
    _no_latest_services, no_latest_bindings, _c, _n = _build_registry(tmp_path / "no-latest", latest_releases=None)
    no_latest_manage = no_latest_bindings["components.manage"].handler
    with pytest.raises(ApplicationServiceError) as unavailable_err:
        no_latest_manage(
            ui_ctx,
            {
                "action": "native_install",
                "component_id": "inference.vllm",
                "review_reference": ref,
                "confirmed": True,
                "operation_id": "no-latest-err",
            },
        )
    assert unavailable_err.value.status == 503 and unavailable_err.value.code == "components.latest_unavailable"
