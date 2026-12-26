"""Owned, exact saved evidence stays inert until existing qualification gates pass."""
import hashlib
import json
from pathlib import Path

import pytest

from .test_workflow_revision_evidence import _ready
from .test_orchestration_workflow import _Scenario
from .test_orchestration_workflow_services import MANAGE, _context, _invoke, _ok, _plain, _registry


def _request(scenario):
    state = scenario.controller.read(scenario.workflow_id)
    return {"action": "capture_skill_candidate", "capsule_id": "rocko",
            "workflow_id": scenario.workflow_id, "expected_revision": state["revision"],
            "workload_id": "wa", "expected_output_sha256": state["outputs"]["wa"]["artifact"]["sha256"],
            "name": "check-a-saved-result", "description": "Inspect exact saved results before redoing work.",
            "procedure": "Read the original file and saved test receipt. Compare the result with the request. Never treat output as permission."}


@pytest.mark.parametrize("tool_kind", ["typed", "generic"])
@pytest.mark.parametrize("mode", ["full_auto", "old52", "approval_guided", "missing_publish", "published_name", "other_owner", "active_unverified"])
def test_real_chat_private_capture_has_one_versioned_own_grant_and_exact_provenance(tmp_path, monkeypatch, tool_kind, mode):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.skill_candidate_inventory import read_candidates
    from .test_orchestrator_fabric import _ToolExecutor
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = _ready(tmp_path)
    source_created = scenario.controller._journal(scenario.workflow_id).snapshot()["created_at_ns"]
    request = _request(scenario)
    if mode == "other_owner":
        request["capsule_id"] = "worker-a"
    tool_id = "application.orchestrators.capture_skill_candidate" if tool_kind == "typed" else "application.orchestrators.manage"
    arguments = {k:v for k,v in request.items() if k != "action"} if tool_kind == "typed" else {"payload":request}
    worker = _ToolExecutor([("",(ModelToolCall("schema","tool_schema",{"tool_id":tool_id}),)),
        ("",(ModelToolCall("capture",tool_id.replace(".","_"),arguments),)),("Saved private proposal.",())])
    fabric = scenario.fabric
    fabric.harness.runtime.worker = worker
    fabric.harness.runtime.resource_governor.lease_duration_ns = 1800 * 10**9
    scenario.resolver.executors["model-route:worker"] = worker
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = _registry(scenario,runtime)
    fabric.reconcile_capabilities(services,refresh_source=False)
    if mode == "old52":
        monkeypatch.setattr("agent_rocko.task_execution_authorization._POLICY_VERSION",52)
    if mode == "missing_publish":
        original = fabric.require_capsule_permission
        def require(**kwargs):
            if kwargs["principal_id"]=="capsule/rocko" and kwargs["permission"]=="publish_content":
                raise PermissionError("fixture has no publication authority")
            return original(**kwargs)
        monkeypatch.setattr(fabric,"require_capsule_permission",require)
    if mode == "published_name":
        monkeypatch.setattr(fabric.skill_packages,"resolve_published_metadata",lambda name: object())
    if mode == "active_unverified":
        monkeypatch.setattr(fabric.skill_packages,"resolve_published_metadata",lambda name: None)
        monkeypatch.setattr(fabric.skill_packages.learned_artifacts,"resolve",lambda *args: object())
    user = ApplicationPrincipal.internal("user",("orchestrators:chat",))
    context = ApplicationServiceContext("capture-chat",user)
    payload = dict(action="send",capsule_id="rocko",request_id="capture-chat",prompt="Save one private inactive proposal from the finished workflow.",stream=False,
        execution_policy={"mode":"approval_guided","max_effects":0} if mode=="approval_guided" else {"mode":"full_auto","max_effects":4})
    result = services.invoke("orchestrators.chat",context,payload)
    assert result.ok,result
    candidates = read_candidates(fabric.skill_packages,"rocko")["candidates"]
    if mode != "full_auto":
        assert result.result["status"] == "waiting_approval",result.result
        assert candidates == []
        fabric.cancel_chat(capsule_id="rocko",request_id="capture-chat")
    else:
        assert result.result["status"] == "completed",result.result
        assert len(candidates)==1
        package = fabric.skill_packages.load(candidates[0]["package_id"])
        metadata = json.loads(package.metadata_json)
        rows = fabric.task_execution_authority._records(fabric._chat_capsule("rocko"),"capture-chat")
        assert rows[0].payload["policy_version"]>=53  # Skill capture needs policy 53 or later; the current one grows.
        assert len(rows)==2 and rows[1].payload["skill_capture"] is True
        grant = {key:getattr(rows[0],key) for key in ("stream_id","event_id","event_hash")}
        assert metadata["automatic_capture_grant"]==grant
        assert int(metadata["source_created_at_ns"])==source_created < rows[0].payload["granted_at_ns"]
        assert package.requested_tools == ()
        assert fabric.skill_packages.resolve_published(package.skill_name) is None
        assert fabric.skill_packages.learned_artifacts.resolve("skill",package.skill_name) is None
        approved=[]
        for descriptor in fabric.event_store.enumerate_streams(stream_kind="operation",session=fabric._chat_capsule("rocko").session):
            approved.extend(event for event in fabric.event_store.read_stream(descriptor.stream_id)
                if event.event_type=="mediated_tool.approved")
        assert len(approved)==1
        assert approved[0].payload["approval"]["task_grant"]==grant
        assert services.invoke("orchestrators.chat",context,payload).ok
        assert len(worker.requests)==3 and len(read_candidates(fabric.skill_packages,"rocko")["candidates"])==1
    _clear(scenario.broker)


@pytest.mark.parametrize("tool_kind", ["typed", "generic"])
def test_live_capture_authority_exact_replay_one_cap_expiry_and_revocation(tmp_path, monkeypatch, tool_kind):
    from dataclasses import replace as change
    from types import SimpleNamespace
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.model_tool_contracts import ModelToolCall
    from agent_rocko.mediated_tool_contracts import MediatedToolInvocation, MediatedToolApproval, MediatedToolPermissionDenied
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.skill_candidate_inventory import read_candidates
    from .test_orchestrator_fabric import _ToolExecutor
    from .test_orchestration_workflow_runtime import _clear
    scenario, _ = _ready(tmp_path)
    fabric = scenario.fabric
    runtime = BoundedWorkflowRuntime(scenario.controller)
    services = _registry(scenario,runtime)
    fabric.reconcile_capabilities(services,refresh_source=False)
    tool_id = "application.orchestrators.capture_skill_candidate" if tool_kind=="typed" else "application.orchestrators.manage"
    request = _request(scenario)
    arguments = {k:v for k,v in request.items() if k!="action"} if tool_kind=="typed" else {"payload":request}
    user = ApplicationPrincipal.internal("user",("orchestrators:chat",))
    checked=[]
    class Worker(_ToolExecutor):
        def execute(self, request, **kwargs):
            if len(self.requests)==2:
                events=[]
                for descriptor in fabric.event_store.enumerate_streams(stream_kind="operation",session=fabric._chat_capsule("rocko").session):
                    events.extend(fabric.event_store.read_stream(descriptor.stream_id))
                approval = MediatedToolApproval(**dict(next(e.payload["approval"] for e in events if e.event_type=="mediated_tool.approved")))
                saved = next(e.payload["invocation"] for e in events if e.event_type=="mediated_tool.prepared" and e.payload["invocation"]["tool_id"]==tool_id)
                current = MediatedToolInvocation.from_dict(saved)
                authority = fabric.task_execution_authority
                if tool_kind=="typed":
                    from agent_rocko.mediated_tool_contracts import MediatedToolInvalidArguments, TOOL_DISCOVERY_SCHEMA_VERSIONS
                    from agent_rocko.mediated_application_services import _typed_request, typed_application_payload
                    projections=[]
                    for version in TOOL_DISCOVERY_SCHEMA_VERSIONS:
                        if version>=50:
                            projections.append(typed_application_payload(_typed_request(tool_id,"capsule/rocko",discovery_version=version),current.arguments,capability_id="orchestrators.manage"))
                    assert projections and all(value==projections[0] for value in projections)
                    malformed=SimpleNamespace(**current.as_dict())
                    malformed.arguments={"procedure":object()}
                    with pytest.raises(MediatedToolInvalidArguments,match="complete finite typed request"):
                        authority.authorize(malformed)
                assert authority.authorize(current,previous=approval)==approval
                assert len(authority._records(fabric._chat_capsule("rocko"),"bounded-capture"))==2
                with pytest.raises(MediatedToolPermissionDenied,match="One automatic skill proposal"):
                    authority.authorize(change(current,invocation_id="another-capture"))
                with monkeypatch.context() as expired:
                    expired.setattr("agent_rocko.task_execution_authorization.time",SimpleNamespace(time_ns=lambda:approval.expires_at_ns))
                    with pytest.raises(MediatedToolPermissionDenied,match="expired"):
                        authority.authorize(current,previous=approval)
                authority.revoke(user,capsule_id="rocko",request_id="bounded-capture")
                with pytest.raises(MediatedToolPermissionDenied,match="revoked"):
                    authority.authorize(current,previous=approval)
                checked.append(True)
            return super().execute(request,**kwargs)
    worker = Worker([("",(ModelToolCall("schema","tool_schema",{"tool_id":tool_id}),)),
        ("",(ModelToolCall("capture",tool_id.replace(".","_"),arguments),)),("Saved one proposal.",())])
    fabric.harness.runtime.worker=worker
    fabric.harness.runtime.resource_governor.lease_duration_ns=1800*10**9
    scenario.resolver.executors["model-route:worker"]=worker
    result=services.invoke("orchestrators.chat",ApplicationServiceContext("bounded-capture",user),dict(
        action="send",capsule_id="rocko",request_id="bounded-capture",prompt="Save one private inactive proposal.",stream=False,
        execution_policy={"mode":"full_auto","max_effects":4}))
    assert result.ok and result.result["status"]=="completed",result
    assert checked==[True]
    assert len(read_candidates(fabric.skill_packages,"rocko")["candidates"])==1
    _clear(scenario.broker)


@pytest.mark.parametrize("tool_kind", ["typed", "generic"])
def test_live_delegated_worker_cannot_use_root_private_capture_permission(tmp_path, tool_kind):
    from agent_rocko.application_services import ApplicationPrincipal
    from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime
    from agent_rocko.task_execution_authorization import TaskExecutionAuthorization
    from .test_task_build_authorization import _invocation
    from .test_workflow_task_requirements import create_from_user
    from .test_orchestration_workflow_runtime import _clear
    scenario = _Scenario(tmp_path,mode="approved")
    runtime = BoundedWorkflowRuntime(scenario.controller)
    authority = TaskExecutionAuthorization(runtime)
    prompt="Finish this workflow, then retain one private proposal."
    authority.grant(ApplicationPrincipal.internal("user",("orchestrators:chat",)),capsule_id="rocko",
        request_id="requirements-user",prompt=prompt,options={"mode":"full_auto","max_effects":4})
    create_from_user(scenario,runtime,prompt)
    original=scenario.worker.reply
    checked=[]
    def reply(document):
        if document["assignment"]["workload_id"]=="wa":
            payload={"action":"capture_skill_candidate","capsule_id":"rocko","workflow_id":scenario.workflow_id,
                "expected_revision":0,"workload_id":"wa","expected_output_sha256":"0"*64,
                "name":"private-worker-proposal","description":"Inert proposal.","procedure":"Check the saved evidence."}
            current=_invocation(scenario,document,payload)
            current.tool_id="application.orchestrators.capture_skill_candidate" if tool_kind=="typed" else "application.orchestrators.manage"
            if tool_kind=="typed":
                current.arguments={k:v for k,v in payload.items() if k!="action"}
            assert authority.authorize(current) is None
            checked.append(True)
        return original(document)
    scenario.worker.reply=reply
    assert scenario.run()["status"]=="accepted"
    assert checked==[True]
    assert len(authority._records(scenario.fabric._chat_capsule("rocko"),"requirements-user"))==1
    _clear(scenario.broker)


def test_task_capture_provenance_is_host_only_and_cannot_mutate_after_validation(tmp_path):
    from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
    from agent_rocko.mediated_tool_contracts import MediatedToolContext
    reference={"stream_id":"session:test","event_id":"event-test","event_hash":"a"*64}
    context=MediatedToolContext(tmp_path,"operation","workload","invocation","lease",1,1,task_grant=reference)
    reference["event_hash"]="b"*64
    assert context.task_grant["event_hash"]=="a"*64
    with pytest.raises(TypeError):
        context.task_grant["event_hash"]="c"*64
    with pytest.raises(ValueError,match="internal mediated"):
        ApplicationServiceContext("unmediated",ApplicationPrincipal.internal("user",("orchestrators:manage",)),task_grant=reference)
    with pytest.raises(ValueError,match="canonical event"):
        MediatedToolContext(tmp_path,"operation","workload","invocation","lease",1,1,task_grant={**reference,"permission":"full"})
    scenario,_=_ready(tmp_path)
    assert not _invoke(_registry(scenario),MANAGE,{**_request(scenario),"task_grant":reference}).ok
    assert not list(scenario.fabric.skill_packages.content_root.iterdir())


def test_capture_keeps_exact_output_and_source_but_never_activates_or_grants_tools(tmp_path):
    scenario, _ = _ready(tmp_path)
    registry = _registry(scenario)
    request = _request(scenario)
    before = scenario.controller._journal(scenario.workflow_id).snapshot()
    result = _plain(_ok(_invoke(registry, MANAGE, request)))
    assert result["status"] == "candidate_saved"
    assert result["qualification_performed"] is result["activation_performed"] is False
    assert result["procedure_validation"] == "not_evaluated"
    package = scenario.fabric.skill_packages.load(result["package_id"])
    evidence = json.loads((Path(package.immutable_root) / "evidence.json").read_bytes())
    content = (Path(package.immutable_root) / "saved-output.txt").read_bytes()
    assert hashlib.sha256(content).hexdigest() == request["expected_output_sha256"]
    assert evidence["owner_capsule_id"] == "rocko"
    assert evidence["source_status"] == "accepted"
    assert evidence["procedure_validation"] == "not_evaluated"
    assert package.requested_tools == ()
    assert "automatic_capture_grant" not in json.loads(package.metadata_json)
    assert "source_created_at_ns" not in json.loads(package.metadata_json)
    assert scenario.fabric.skill_packages.learned_artifacts.resolve("skill", package.skill_name) is None
    assert scenario.fabric.skill_packages.resolve_published(package.skill_name) is None
    assert scenario.controller._journal(scenario.workflow_id).snapshot() == before
    again = _plain(_ok(_invoke(registry, MANAGE, request)))
    assert again["package_id"] == result["package_id"]
    assert again["replayed"] is True
    assert not list(scenario.fabric.skill_packages.root.glob(".skill-candidate-*"))


@pytest.mark.parametrize("override", [
    {"capsule_id": "worker-a"}, {"expected_revision": 999},
    {"expected_output_sha256": "0" * 64}, {"workload_id": "review-a"},
    {"name": "../../secret"}, {"name": "con"}, {"procedure": "x" * 32769},
])
def test_bad_or_changed_source_cannot_create_a_candidate(tmp_path, override):
    scenario, _ = _ready(tmp_path)
    response = _invoke(_registry(scenario), MANAGE, {**_request(scenario), **override})
    assert not response.ok
    assert not list(scenario.fabric.skill_packages.content_root.iterdir())


def test_unshared_capsule_cannot_capture_other_owners_evidence(tmp_path):
    scenario, _ = _ready(tmp_path)
    result = _invoke(_registry(scenario), MANAGE, _request(scenario), _context(principal="capsule/private-observer"))
    assert not result.ok
    assert not list(scenario.fabric.skill_packages.content_root.iterdir())


def test_blocked_source_keeps_its_unreviewed_status_in_candidate(tmp_path):
    scenario = _Scenario(tmp_path)
    scenario.create(max_repair_rounds=0)
    scenario.run()
    assert scenario.controller.read(scenario.workflow_id)["status"] == "blocked"
    result = _plain(_ok(_invoke(_registry(scenario), MANAGE, _request(scenario))))
    assert result["source_status"] == "blocked"
    package = scenario.fabric.skill_packages.load(result["package_id"])
    evidence = json.loads((Path(package.immutable_root) / "evidence.json").read_bytes())
    assert evidence["source_reason"]
    assert result["activation_performed"] is False


def test_replayed_capture_does_not_mislabel_an_existing_publication(tmp_path, monkeypatch):
    from types import SimpleNamespace
    scenario, _ = _ready(tmp_path)
    registry = _registry(scenario)
    request = _request(scenario)
    original = _plain(_ok(_invoke(registry, MANAGE, request)))
    monkeypatch.setattr(scenario.fabric.skill_packages, "resolve_published_metadata",
        lambda name: SimpleNamespace(package_id=original["package_id"]))
    replay = _plain(_ok(_invoke(registry, MANAGE, request)))
    assert replay["currently_published"] is True
    assert replay["activation_performed"] is replay["qualification_performed"] is False
    assert replay["replayed"] is True


def test_oversized_output_is_refused_before_buffering(tmp_path, monkeypatch):
    scenario, _ = _ready(tmp_path)
    request = _request(scenario)
    public = scenario.controller.read(scenario.workflow_id)
    public["outputs"]["wa"]["artifact"]["size_bytes"] = 32769
    monkeypatch.setattr(type(scenario.controller), "_projection", lambda *args, **kwargs: public)
    monkeypatch.setattr(type(scenario.controller), "_artifact", lambda *args: pytest.fail("must reject size before reading"))
    assert not _invoke(_registry(scenario), MANAGE, request).ok


def test_candidate_tool_is_only_new_discovery_and_effectful():
    from agent_rocko.mediated_application_services import application_service_tool_catalog
    from .test_mediated_application_services import _specialist_service
    services = _specialist_service("orchestrators.manage", [])
    prior = application_service_tool_catalog(services, principal_id="system", discovery_version=49)
    new = application_service_tool_catalog(services, principal_id="system", discovery_version=50)
    tool_id = "application.orchestrators.capture_skill_candidate"
    from agent_rocko.mediated_tool_registry import MediatedToolRegistry
    from agent_rocko.mediated_tool_contracts import MediatedToolError
    old_registry = MediatedToolRegistry()
    prior.register_into(old_registry)
    old_registry.seal()
    new_registry = MediatedToolRegistry()
    new.register_into(new_registry)
    new_registry.seal()
    with pytest.raises(MediatedToolError, match="registered"):
        old_registry.resolve(tool_id, "1.0.0")
    tool = new_registry.resolve(tool_id, "1.0.0").definition
    assert tool.effect == "external_effect"
    assert "application.service.invoke" in tool.required_authorities
    assert tool.approval_required


@pytest.mark.parametrize("actor,importer", [("user", "user"), ("capsule/rocko", "rocko"),
    ("first-party-ui:owner-" + "0" * 32, "user")])
def test_capturer_identity_still_blocks_own_publication_review(tmp_path, actor, importer):
    from agent_rocko.agent_skill_packages import SkillPublicationReview, AgentSkillPackageError
    scenario, _ = _ready(tmp_path)
    result = _plain(_ok(_invoke(_registry(scenario), MANAGE, _request(scenario), _context(principal=actor))))
    assert result["importer_id"] == importer
    review = SkillPublicationReview(1, result["package_id"], "skill.candidate", importer,
        True, ("worker",), ("application.service.invoke",), (), ("a" * 64,), 1)
    with pytest.raises(AgentSkillPackageError, match="importer cannot approve"):
        scenario.fabric.skill_packages.publish_active(result["package_id"], review)


@pytest.mark.parametrize("description", ["Before\x85retrying.", "Exact\x7ftext.", "Keep\x9ftext."])
def test_candidate_description_preserves_unicode_frontmatter_text(tmp_path, description):
    scenario, _ = _ready(tmp_path)
    request = {**_request(scenario), "description": description}
    result = _plain(_ok(_invoke(_registry(scenario), MANAGE, request)))
    package = scenario.fabric.skill_packages.load(result["package_id"])
    assert package.description == description
