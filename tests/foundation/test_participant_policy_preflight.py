"""Preview and creation refuse every stale participant before any admission."""
import pytest

from agent_rocko.model_harness_runtime import ModelHarnessRuntimeError
from .test_orchestration_workflow import _Scenario
from .test_workflow_policy_preflight import _append, _sessions, _stale_policy, _no_calls


@pytest.mark.parametrize('entry', ['allocation', 'context', 'operation', 'workflow'])
def test_all_stale_participants_report_exact_rebind_without_side_effects(tmp_path, entry, monkeypatch):
    monkeypatch.setenv('AR_HARNESS_MANUAL_ROUTING_UPDATES', '1')  # The saved setting that keeps the press.
    scenario = _Scenario(tmp_path, mode='approved')
    fabric = scenario.fabric
    runtime = fabric.harness.runtime
    sessions = _sessions(scenario)
    for capsule_id in ('workflow-wa', 'workflow-ra'):
        runtime._ensure_session(sessions[capsule_id])
        _append(runtime, sessions[capsule_id], 'routing.policy.bound', _stale_policy(runtime))
    # Source214 triage: SQLite rewrites its -shm read index on plain reads (red on the unchanged tree too). It is
    # not saved state, so "nothing written" compares every other file.
    before = {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()
              and not path.name.endswith('-shm')}
    broker = scenario.broker.snapshot()
    kwargs = dict(owner_capsule_id='rocko', workloads=scenario.workloads)
    with pytest.raises(ModelHarnessRuntimeError) as caught:
        if entry == 'allocation':
            fabric.preview_operation_allocation(preview_id='stale', max_workers=2, **kwargs)
        elif entry == 'context':
            scenario.controller.preview_context(**kwargs)
        elif entry == 'operation':
            fabric.create_operation(operation_id='stale', command_id='stale', attached_client_ids=(), **kwargs)
        else:
            scenario.create()
    message = str(caught.value)
    assert 'Capsule workflow-wa' in message and 'Capsule workflow-ra' in message
    assert 'routing_rebind' in message and 'exact user approval' in message
    assert 'application.orchestrators.update_session_instructions' in message
    assert 'persisted_policy_sha256 into expected_previous_policy_sha256' in message
    assert 'observed_at_ns' in message and 'command_id' in message
    assert 'Update model routing' not in message
    assert 'status=rebind_ready' in message
    assert 'persisted_policy_sha256=' + _stale_policy(runtime)['policy_sha256'] in message
    assert 'current_policy_sha256=' + runtime.routing_policy.policy_sha256 in message
    assert 'Capsule workflow-wb' not in message and 'Capsule workflow-rb' not in message
    assert scenario.broker.snapshot() == broker
    assert {path: path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()
            and not path.name.endswith('-shm')} == before
    _no_calls(scenario)



def test_idle_stale_participants_move_to_the_installed_policy_and_the_workflow_runs(tmp_path):
    scenario = _Scenario(tmp_path, mode='approved')
    runtime = scenario.fabric.harness.runtime
    sessions = _sessions(scenario)
    for capsule_id in ('workflow-wa', 'workflow-ra'):
        runtime._ensure_session(sessions[capsule_id])
        _append(runtime, sessions[capsule_id], 'routing.policy.bound', _stale_policy(runtime))
    scenario.create()
    for capsule_id in ('workflow-wa', 'workflow-ra'):
        runtime.validate_session_policy_compatibility(sessions[capsule_id])  # Moved, with no press.
    result = scenario.run()
    assert result['status'] == 'accepted', result['reason']
    assert scenario.fabric._rebind_routing_when_idle(scenario.fabric._retained_capsule('workflow-wa')) is False


def test_private_routing_control_metadata_uses_existing_manager_branch_only(tmp_path, monkeypatch):
    from agent_rocko.application_services import (build_application_service_registry,
        ApplicationPrincipal, ApplicationServiceContext)
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    scenario = _Scenario(tmp_path, mode="approved")
    fabric = scenario.fabric
    for cid, parent, kind, caps, children, depth in [
        ("control-owner", "rocko", "sub_orchestrator", ("orchestrators.manage", "orchestrators.read"), True, 1),
        ("control-private", "control-owner", "worker", (), False, 0),
        ("control-outsider", "rocko", "sub_orchestrator", ("orchestrators.manage", "orchestrators.read"), True, 1),
        ("control-reader", "rocko", "sub_orchestrator", ("orchestrators.read",), False, 0),
    ]:
        fabric.create_capsule(capsule_id=cid, parent_capsule_id=parent, capsule_kind=kind,
            origin="delegated", name=cid, objective="Control metadata only.",
            isolation_level="logical", project_ids=(), capability_ids=caps,
            can_create_children=children, max_descendant_depth=depth, command_id="create-"+cid)
    fabric.grant_visibility(grant_id="control-owner-summary", subject_capsule_id="control-private",
        grantee_kind="capsule", grantee_id="control-owner", scope_kind="capsule", scope_id="control-private",
        permissions=("receive_summary",), expires_at_ns=None, command_id="grant-control-owner-summary")
    status = {"session_id":"private-session-id", "status":"blocked", "persisted_policy_sha256":"a"*64,
        "current_policy_sha256":"b"*64, "exact_policy_match":False,
        "rebind_required":True, "rebind_allowed":False, "snapshot_only":True,
        "observed_at_ns":"123456789", "blockers":[{"stream_id":"private-stream", "kind":"private-attempt"}]}
    monkeypatch.setattr(fabric, "capsule_routing_policy_status", lambda **kwargs: dict(status))
    registry = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    def read(principal):
        context=ApplicationServiceContext(request_id="read-"+principal.replace("/","-"),
            principal=ApplicationPrincipal.internal(principal,registry.definition("orchestrators.read").required_scopes))
        return registry.invoke("orchestrators.read",context,{"action":"routing","capsule_id":"control-private"})
    before = {path:path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()}
    root = read("capsule/rocko")
    assert root.ok and root.result["management_projection"] is True
    assert root.result["capsule_id"] == "control-private" and root.result["blocker_count"] == 1
    assert root.result["persisted_policy_sha256"] == "a"*64
    assert root.result["content_included"] is False
    assert "blockers" not in root.result and "session_id" not in root.result
    assert "private-stream" not in str(root.result) and "private-attempt" not in str(root.result)
    owner = read("capsule/control-owner")
    assert owner.ok and owner.as_dict()["result"] == status  # Existing summary access is unchanged.
    for principal in ("capsule/control-outsider", "capsule/control-reader", "user/reader", "capsule/missing"):
        refused = read(principal)
        assert not refused.ok and refused.status == 403
    status.update(status="rebind_ready", rebind_allowed=True, blockers=[],
        rebind_arguments={"capsule_id":"control-private", "expected_previous_policy_sha256":"a"*64,
                          "observed_at_ns":"123456789"})
    assert read("capsule/rocko").result["rebind_arguments"] == status["rebind_arguments"]
    assert {path:path.read_bytes() for path in tmp_path.rglob('*') if path.is_file()} == before
    _no_calls(scenario)


def test_recursive_instruction_update_uses_existing_branch_and_cas_guards(tmp_path,monkeypatch):
    import time
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.orchestrator_application_services import build_orchestrator_application_service_bindings
    from agent_rocko.harness_routing import HarnessRoutingPolicy
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    from agent_rocko.application_services import ApplicationServiceError
    scenario = _Scenario(tmp_path, mode="approved"); fabric = scenario.fabric
    # This legacy resolver fixture predates the status model catalog. The test
    # exercises instruction CAS/branch guards, using its fixed default routes.
    monkeypatch.setattr(fabric.model_route_execution_resolver,'configured_model_routes',lambda:[],raising=False)
    for cid, parent, kind, caps, children, depth in [
        ("upgrade-owner", "rocko", "sub_orchestrator", ("orchestrators.manage",), True, 1),
        ("upgrade-child", "upgrade-owner", "worker", (), False, 0),
    ]:
        fabric.create_capsule(capsule_id=cid, parent_capsule_id=parent, capsule_kind=kind,
            origin="delegated", name=cid, objective="Bounded instruction update fixture.",
            isolation_level="logical", project_ids=(), capability_ids=caps,
            can_create_children=children, max_descendant_depth=depth, command_id="create-"+cid)
    runtime = fabric.harness.runtime
    target = fabric._retained_capsule("upgrade-child")
    outside = fabric._retained_capsule("workflow-wa")
    for item in [target, outside]: runtime._ensure_session(item.session)
    old = runtime.routing_policy; previous = old.policy_sha256
    runtime.routing_policy = HarnessRoutingPolicy(old.policy_id,"99.0.0",old.roles,old.skills,old.phase_routes)
    services = build_application_service_registry(build_orchestrator_application_service_bindings(fabric))
    catalog = application_service_tool_catalog(services, principal_id="capsule/upgrade-owner",
        recursive_coordination=True, discovery_version=80)
    tools = default_mediated_tool_registry(application_tool_catalog=catalog,discovery_version=80)
    tool = tools.resolve("application.orchestrators.update_session_instructions","1.1.0")
    assert tool.definition.approval_required  # Handler calls below isolate the existing service boundary.
    status = fabric.capsule_routing_policy_status(capsule_id=target.capsule_id)
    assert isinstance(status["observed_at_ns"],str) and int(status["observed_at_ns"]) > 0
    assert status["rebind_arguments"] == {"capsule_id":target.capsule_id,
        "expected_previous_policy_sha256":previous,"observed_at_ns":status["observed_at_ns"]}
    assert "rebind_arguments" not in fabric.capsule_routing_policy_status(capsule_id="rocko")
    args = {"capsule_id":target.capsule_id,"expected_previous_policy_sha256":previous,
        "observed_at_ns":status["observed_at_ns"],"command_id":"exact-child-update"}
    context = MediatedToolContext(workspace_root=tmp_path,operation_id="update-op",workload_id="update",
        invocation_id="update-call",lease_id="lease",fencing_token=1,started_at_ns=time.time_ns())
    before = fabric.agent_graph.snapshot()
    with pytest.raises(ApplicationServiceError) as refused:
        tool.handler(context,{**args,"capsule_id":outside.capsule_id})
    assert refused.value.status == 403
    with pytest.raises(ApplicationServiceError) as stale:
        tool.handler(context,{**args,"expected_previous_policy_sha256":"0"*64})
    assert stale.value.status == 409
    for malformed in ({"observed_at_ns":"-1"}, {"expected_previous_policy_sha256":"g"*64}):
        with pytest.raises(ApplicationServiceError) as invalid:
            tool.handler(context,{**args, **malformed})
        assert invalid.value.status == 400
    result = tool.handler(context,args)["result"]
    assert result["changed"] and fabric.capsule_routing_policy_status(capsule_id=target.capsule_id)["exact_policy_match"]
    assert tool.handler(context,args)["result"]["replayed"]
    assert fabric.agent_graph.snapshot() == before  # No role/capability/route/visibility edits.
    assert fabric.capsule_routing_policy_status(capsule_id=outside.capsule_id)["persisted_policy_sha256"] == previous
    _no_calls(scenario)
