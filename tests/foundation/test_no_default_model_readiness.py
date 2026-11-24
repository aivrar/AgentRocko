"""Fresh installs remain inspectable before choosing an inherited model."""
from agent_rocko.application_services import build_application_service_registry
from agent_rocko.harness_application_services import build_harness_application_service_bindings
from .test_harness_application_services import _context
from .test_orchestrator_fabric import _ToolExecutor, _mediated_chat_fabric


def test_no_default_self_model_and_public_model_reads(tmp_path):
    fabric, broker, _ = _mediated_chat_fabric(tmp_path, _ToolExecutor((('Unused', ()),)))
    fabric.harness.runtime.worker = None
    model = fabric.self_model()
    assert model['durable_state']['harness_routing']['worker_route'] is None
    registry = build_application_service_registry(build_harness_application_service_bindings(
        fabric.harness, build_id='test-build', instance_id='test-instance'))
    status = registry.invoke('models.manage', _context(), {})
    catalog = registry.invoke('models.catalog', _context(), {})
    assert status.ok and status.result['provider'] is None
    assert catalog.ok and all(row['id'] != 'agent-rocko.default' for row in catalog.result['models'])
    assert broker.snapshot()['active_count'] == 0
