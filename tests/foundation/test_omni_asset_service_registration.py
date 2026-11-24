"""Custom model registration must survive the real immutable service envelope."""
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.omni_application_services import build_omni_management_application_service_binding
from .test_omni_model_assets import assets  # noqa: F401
from .test_omni_private_worker import _manager
from .test_omni_application_services import _manage_context


def test_review_register_and_repeat_through_service_registry(tmp_path, request):
    manager, *_ = _manager(tmp_path)
    store, files, original = request.getfixturevalue("assets")
    binding = build_omni_management_application_service_binding(
        generic_manager=manager, model_hub=store.hub,
        device_provider=lambda: [], memory_provider=lambda: 65536,
    )
    registry = build_application_service_registry((binding,))
    context = _manage_context()
    request = {"action": "asset_register", "engine_id": "ace_step", "kind": "model", "name": "example",
               "files": files, "subfolder": "dit", "estimated_vram_mb": 9216}
    review = registry.invoke("omni.manage", context, request)
    assert review.ok, review.error_message
    assert review.result["status"] == "planned"
    commit = {**request, "dry_run": False, "confirmation": "register-asset:ace_step:model:example"}
    registered = registry.invoke("omni.manage", context, commit)
    assert registered.ok, registered.error_message
    repeated = registry.invoke("omni.manage", context, commit)
    assert repeated.ok and repeated.result == registered.result
    target = manager.model_assets.models / "ace_step/custom/model/example/model.safetensors"
    assert target.samefile(original[1])
    empty = registry.invoke("omni.manage", context, {**request, "files": []})
    assert not empty.ok and "between 1 and 512" in empty.error_message
