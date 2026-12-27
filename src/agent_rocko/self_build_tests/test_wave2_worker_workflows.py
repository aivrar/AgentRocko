from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from types import SimpleNamespace as Namespace
from unittest.mock import Mock, patch

from agent_rocko import cli_job_fabric as jobs
from agent_rocko.cli_job_sandbox import JobSandbox
from agent_rocko.harness_event_store import HarnessEventStore
from agent_rocko.model_context_budget import usage_observation
from agent_rocko.orchestration_workflow_runtime import BoundedWorkflowRuntime


def test_writable_environment():
    job = Namespace(program_paths=(), login_variable=None, provider="codex",
                    read_only_copy=False, extra_environment={})
    node = "/usr/local/lib/agent-rocko/javascript/v24.21.0"
    for present in (False, True):
        with patch.object(Path, "is_dir", return_value=present):
            env = JobSandbox.environment(job, {})
        assert env.get("PYTHONDONTWRITEBYTECODE") == "1"
        assert env["PYTHONPYCACHEPREFIX"] == "/tmp/pycache"
        assert (node in env["PATH"].split(":")) == present


def test_native_worker_handoff_and_capture():
    from agent_rocko import workspace_file_edits as edits

    paths = [f"content/level{i}.js" for i in range(8)]
    prompt = jobs._worker_prompt("content_qa_upgrade: Use replace_text on all eight files",
                                 editable=paths, deletable=[], open_task=False, test=None,
                                 base="abc", last=None, files={})
    assert "native editor or shell" in prompt.split("Use replace_text")[-1]
    assert "granted files" in prompt and "git status --short" in prompt

    with TemporaryDirectory() as tmp:
        copy = Path(tmp) / "copy"
        project = Path(tmp) / "project"
        for root in (copy, project):
            (root / "content").mkdir(parents=True)
            for name in paths:
                (root / name).write_text("old", encoding="utf-8")
        # Stand in for the native CLI with no mediated editing tools.
        for name in paths:
            (copy / name).write_text("updated", encoding="utf-8")
        changes = [("M", name) for name in paths]
        for name in ("tests/__pycache__/verify.cpython-314.pyc", "x.pyo",
                     ".pytest_cache/v/cache/nodeids", "src/.ruff_cache/data"):
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            (copy / name).write_bytes(b"\xff")
            changes.append(("A", name))

        def publish(authority, fabric, experiment, path, *, principal_id, expected_sha256, content):
            assert expected_sha256 == "old-hash"
            (project / path).write_text(content, encoding="utf-8")
            return {"sha256": "new-hash"}

        fabric = Mock()

        def capture():
            return jobs.capture(fabric, experiment_id="gelatin-arena", principal_id="capsule/worker",
                                copy=copy, records=Path(tmp), original_request="content_qa_upgrade",
                                workspace_task={"options": {"editable_paths": paths, "max_writes": 8}})

        with (patch.object(jobs, "_changed_names", return_value=changes),
              patch.object(jobs, "_capture_lock", return_value=nullcontext()),
              patch.object(jobs, "_clash_record", return_value=Path(tmp) / "clashes"),
              patch.object(jobs, "note_clashes"),
              patch.object(jobs, "_base_of", return_value=("equal", None)),
              patch.object(edits, "read_file", return_value=dict(exists=True, content="old", sha256="old-hash")),
              patch.object(edits, "write_file", side_effect=publish),
              patch("agent_rocko.cli_job_runner.read_job_base", return_value=None),
              patch("agent_rocko.cli_job_runner.read_project_record", return_value=None)):
            for change in [("A", "outside.py"), ("M", "tracked.pyc"), ("D", "tracked.pyo")]:
                changes.append(change)
                try:
                    capture()
                except ValueError as error:
                    assert change[1] in str(error) and "verify.cpython" not in str(error)
                else:
                    raise AssertionError("out-of-grant change accepted")
                changes.pop()
            fabric.task_workspace_authority.reserve_capture.assert_not_called()
            assert all((project / path).read_text() == "old" for path in paths)
            captured = capture()
            assert [row["path"] for row in captured["written"]] == paths
            assert fabric.task_workspace_authority.reserve_capture.call_args.args[-1] == paths
            assert all((project / path).read_text() == "updated" for path in paths)


def test_legacy_usage_observation_in_session_status():
    from agent_rocko import session_context_status as status

    legacy = dict(schema_version=1, scope="one_model_call", request_id="r", provider_id="p",
                  model="m", prompt_tokens=8, cached_prompt_tokens=3)
    events = {"model.usage.observed": legacy,
              "model.execution.completed": {"result": {"usage": {"prompt_tokens": 8}}}}

    def read(stream, kind, **options):
        return [Namespace(payload=events[kind], correlation_id="r", occurred_at_ns=1)] if kind in events else []

    fabric = Mock()
    fabric.event_store.read_stream_events_by_type.side_effect = read
    capsule = Namespace(capsule_id="worker", capsule_kind="worker", model_route_ref=None, session=None)
    selection = dict(routes=[dict(route_ref="model-route:worker", context_tokens=32768)], existing_requests=[])
    with patch.object(status, "selection_status", return_value=selection), patch.object(status, "session_stream_id"):
        result = status.session_context_status(fabric, capsule)["last_chat_result"]
    assert result["cache_fraction"] == 3 / 8 and result["completion_tokens"] is None


def test_usage_counts_are_additive():
    result = Namespace(request_id="r", provider_id="p", observed_model="m", cached_prompt_tokens=3,
                       usage=Namespace(prompt_tokens=8, completion_tokens=5, total_tokens=13))
    record = usage_observation(result)
    assert record.pop("completion_tokens", None) == 5
    assert record.pop("total_tokens", None) == 13
    assert record == dict(schema_version=1, scope="one_model_call", request_id="r",
                          provider_id="p", model="m", prompt_tokens=8, cached_prompt_tokens=3)


def test_owner_pages_include_core_and_shared_branch_only():
    assert "owner_capsule_id" in BoundedWorkflowRuntime.newest_page.__code__.co_varnames
    core = object.__new__(HarnessEventStore)
    core._is_branch = False
    core._sync_branch_routes = Mock()
    core._branch_lock = RLock()
    core._branch_routes = {"a": "shared", "b": "other"}
    core._purged_branches = set()
    core._branch_root = Mock(return_value=Path("."))
    shared = Mock()
    core._branch_stores = {"shared": shared, "other": Mock()}
    core._open_branch = Mock(side_effect=core._branch_stores.__getitem__)

    def rows(*values):
        def page(*, session, before, limit):
            return tuple((Namespace(stream_id=stream), stamp) for stamp, stream in values
                         if before is None or (stamp, stream) < before)[:limit]
        return page

    core._enumerate_workflow_creations_here = rows((10, "operation/" + "a" * 32))
    shared._enumerate_workflow_creations_here = rows(
        (30, "operation/" + "c" * 32), (20, "operation/" + "b" * 32))
    fabric = Mock()
    fabric._branch_id_for_capsule.return_value = "shared"
    runtime = Namespace(store=core, controller=Namespace(session=None, fabric=fabric))

    def project(descriptor):
        return dict(owner_capsule_id="sibling" if descriptor.stream_id.endswith("b") else "child",
                    workflow_id=descriptor.stream_id)

    runtime._directory_item = project
    first = BoundedWorkflowRuntime.newest_page(runtime, limit=2, owner_capsule_id="child")
    assert first["has_more"] and first["scanned_count"] == 2
    assert len(first["items"]) == 1 and first["items"][0]["workflow_id"].endswith("c")
    second = BoundedWorkflowRuntime.newest_page(runtime, cursor=first["next_cursor"],
                                               limit=2, owner_capsule_id="child")
    assert not second["has_more"] and second["items"][0]["workflow_id"].endswith("a")
    assert [call.args for call in core._open_branch.call_args_list] == [("shared",), ("shared",)]


def test_workflows_action_sqlite_owner_scope():
    from agent_rocko import orchestrator_application_services as services
    from agent_rocko.harness_event_store import HarnessEventSpec, operation_stream_id
    from agent_rocko.operation_debug_log import OperationDebugLog
    from agent_rocko.orchestrator_fabric import OrchestratorFabric

    assert hasattr(services, "_owner_workflows")
    source = Path(__file__).resolve().parents[3]
    installed = Path("/usr/local/share/agent-rocko/source")
    if not (source / "config").is_dir() and (installed / "config").is_dir():
        source = installed
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        fabric = OrchestratorFabric(state_root=root / "state", source_root=source, build_id="test",
                                    instance_id="test", resource_broker=None, harness=None,
                                    operation_log=OperationDebugLog(root / "logs"))
        store = fabric.event_store
        try:
            for name, parent, depth in (("wave-parent", "rocko", 1), ("wave-child", "wave-parent", 0)):
                fabric.create_capsule(
                    capsule_id=name, parent_capsule_id=parent, capsule_kind="sub_orchestrator",
                    origin="delegated", name=name, objective="Workflow scope fixture.", isolation_level="logical",
                    project_ids=(), capability_ids=("orchestrators.manage", "orchestrators.read"),
                    can_create_children=bool(depth), max_descendant_depth=depth, command_id="create-" + name)
            graph = fabric.agent_graph.snapshot()
            session = next(c.session for c in graph.capsules if c.capsule_id == "rocko")
            child = fabric._branch_id_for_capsule(graph, "wave-child", register=True)
            parent = fabric._branch_id_for_capsule(graph, "wave-parent", register=True)
            assert child and parent and child != parent
            owners = {}

            def create(db, name, owner):
                stream = operation_stream_id(session, name)
                owners[stream] = owner
                db.append_command(
                    command_id="create-" + name, command={"op": name}, stream_id=stream,
                    stream_kind="operation", session=session, operation_id=name, correlation_id=name,
                    events=(HarnessEventSpec("workflow.created", {"workflow_id": name}),))
                return stream

            old = create(store, "legacy-workflow", "wave-child")
            other = store._open_branch(parent)
            create(other, "parent-workflow", "wave-parent")
            target = store._open_branch(child)
            bad = create(target, "unreadable-workflow", "wave-child")
            create(target, "shared-workflow", "sibling")
            latest = create(target, "new-workflow", "wave-child")

            def project(descriptor):
                if descriptor.stream_id == bad:
                    raise ValueError("invalid workflow artifact")
                return dict(workflow_id=descriptor.stream_id, owner_capsule_id=owners[descriptor.stream_id])

            runtime = Namespace(store=store, controller=Namespace(fabric=fabric, session=session),
                                _directory_item=project)
            runtime.newest_page = BoundedWorkflowRuntime.newest_page.__get__(runtime)
            context = Namespace(principal=Namespace(principal_id="capsule/wave-child"))

            def page(cursor=None):
                payload = dict(action="workflows", capsule_id="wave-child", limit=1, cursor=cursor)
                return services._owner_workflows(payload, context, fabric, runtime, lambda ctx: None)

            with (patch.object(fabric, "require_capsule_permission"),
                  patch.object(store, "_open_branch", wraps=store._open_branch) as opened,
                  patch.object(other, "_connect", side_effect=AssertionError("unrelated DB opened")) as unrelated):
                first = page()
                assert first["has_more"] and not first["incomplete"]
                assert [w["workflow_id"] for w in first["workflows"]] == [latest]
                second = page(first["next_cursor"])
                assert [w["workflow_id"] for w in second["workflows"]] == [old]
                assert second["incomplete"] and second["failed_count"] == 1
                assert second["scanned_count"] == 3 and not second["has_more"]
                assert {call.args[0] for call in opened.call_args_list} == {child}
                unrelated.assert_not_called()
        finally:
            store.close()
