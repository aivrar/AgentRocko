"""planfix1: Rocko learns which worker routes can make pictures (the agent's routes list marks them, and one sentence is
said only when one is marked; start_change's words name a picture from discovery 126), and a mediated reviewer's
read-in-full check holds for a real picture file without skipping it."""
import json
from types import SimpleNamespace

import pytest

from agent_rocko import cli_job_fabric, cli_job_runner, harness_settings
from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from agent_rocko.component_application_services import IMAGE_WORKER_WORDS, build_component_application_service_bindings
from agent_rocko.model_tool_contracts import ModelToolCall
from agent_rocko.optional_components import OptionalComponentStateAuthority
from agent_rocko.workspace_file_edits import read_file
from .test_component_application_services import _catalog
from .test_orchestration_workflow import _payload
from .test_orchestration_workflow_runtime import _clear
from .test_orchestrator_fabric import _ToolExecutor
from .test_start_change import _registry
from .test_task_workspace_authorization import OPTIONS, setup_task
from .test_workflow_failure_recovery import _policy

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
ROWS = [{"id": "codex-main", "transport": "codex_cli"}, {"id": "claude-main", "transport": "claude_agent_sdk"},
        {"id": "grok-main", "transport": "grok_cli"}, {"id": "codex-ar", "transport": "codex_cli"}]
REFS = ["model-route:cli/" + row["id"] for row in ROWS]


def _gateway(tmp_path, monkeypatch, *, modes=None):
    """A stand-in gateway owner (its two reads only) and the worker tools setting per route."""
    settings = {"cli_worker_tools": "own", "cli_worker_tools_routes": modes or {"codex-ar": "ar"}}
    monkeypatch.setattr(harness_settings, "HarnessSettingsStore",
                        lambda root: SimpleNamespace(snapshot=lambda: {"settings": settings}))
    return SimpleNamespace(root=tmp_path, snapshot=lambda: {"routes": [dict(row) for row in ROWS]},
                           configured_model_routes=lambda: [{"route_ref": ref} for ref in REFS])


@pytest.fixture
def python_here(monkeypatch):
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: "/usr/bin/python3")


def test_claude_on_own_tools_is_marked_codex_grok_and_ar_mode_are_not(tmp_path, monkeypatch, python_here):
    # imgfix5: Codex is not marked until a real Codex job proves its job tools (try 55: its exec mode refused the MCP
    # call under approval_policy never).
    marked = cli_job_fabric.image_worker_routes(_gateway(tmp_path, monkeypatch), SimpleNamespace(installed=lambda: True))
    assert marked == {"model-route:cli/claude-main"}


@pytest.mark.parametrize("comfy", [None, SimpleNamespace(installed=lambda: False)])
def test_comfy_not_installed_marks_none(tmp_path, monkeypatch, python_here, comfy):
    assert cli_job_fabric.image_worker_routes(_gateway(tmp_path, monkeypatch), comfy) == frozenset()


def test_no_python_for_the_bridge_marks_none(tmp_path, monkeypatch):
    monkeypatch.setattr(cli_job_runner, "job_tools_python", lambda: None)
    assert cli_job_fabric.image_worker_routes(_gateway(tmp_path, monkeypatch),
                                              SimpleNamespace(installed=lambda: True)) == frozenset()


def _short_view(tmp_path, marked):
    routes = [{"route_ref": ref, "provider_id": "p", "model": "m"} for ref in REFS]
    resolver = SimpleNamespace(configured_model_routes=lambda: routes, route_statuses=lambda: [],
                               endpoint_pool_error=None)
    binding = {item.capability_id: item for item in build_component_application_service_bindings(
        OptionalComponentStateAuthority(tmp_path / "state", catalog=_catalog()), model_route_resolver=resolver,
        image_worker_routes=lambda: marked)}["models.fleet"]
    context = ApplicationServiceContext("planfix1", ApplicationPrincipal.internal("capsule/rocko", ("models:read",)))
    return binding.handler(context, {"action": "routes"})


def test_the_routes_list_marks_the_routes_and_says_the_sentence_only_then(tmp_path):
    view = _short_view(tmp_path, frozenset({REFS[0]}))
    assert view["view"] == "short"
    assert [row.get("worker_images") for row in view["routes"]] == [True, None, None, None]
    assert view["guidance"].endswith(IMAGE_WORKER_WORDS) and "ONE worker step" in IMAGE_WORKER_WORDS
    assert "start ComfyUI before that step" in IMAGE_WORKER_WORDS
    none = _short_view(tmp_path / "b", frozenset())
    assert all("worker_images" not in row for row in none["routes"]) and IMAGE_WORKER_WORDS not in none["guidance"]


def test_start_change_names_a_picture_from_126_and_125_keeps_its_words():
    def described(discovery):
        entry = _registry([], discovery=discovery)._entries["application.orchestrators.start_change"]
        return entry.definition.version, entry.definition.as_dict()["argument_schema"]["properties"][
            "editable_paths"]["description"]
    version, words = described(126)
    assert version == "1.14.0" and "a picture such as images/hero.png" in words and "worker_images" in words
    version, words = described(125)
    assert version == "1.13.0" and "picture" not in words and "code, or a document such as report.md" in words


# B: a mediated reviewer and a picture file.
PICTURE = "images/hero.png"
GRANT = {**OPTIONS, "editable_paths": ["pyproject.toml", PICTURE]}


def _reviewer(env, adapter, *, read_picture):
    def execute(request, **kwargs):
        document = _payload(request)
        if not [m for m in request.messages if m.role == "tool"]:
            calls = [ModelToolCall(f"read-{id(adapter)}-1", "application_workspaces_file",
                                   {"experiment_id": "copy", "path": "pyproject.toml"})]
            if read_picture:
                calls.append(ModelToolCall(f"read-{id(adapter)}-2", "application_workspaces_file",
                                           {"experiment_id": "copy", "path": PICTURE}))
            adapter.responses.append(("", tuple(calls)))
        else:
            adapter.responses.append((json.dumps({"schema_version": 2, "plan_sha256": document["plan_sha256"],
                "verdict": "approved", "summary": "Read the changed files.",
                "evidence_sha256": [d["artifact_sha256"] for d in document["dependencies"]],
                "blocking_findings": [], "suggested_tasks": []}), ()))
        return _ToolExecutor.execute(adapter, request, **kwargs)
    adapter.execute = execute


def _mark_worker(env, *, marked):
    """markfix1: the worker adapter's route as a configured row the real mediated mark judges (a remote route that takes
    worker steps; marked=False: a local one), with ComfyUI installed, so a picture step may start on it."""
    route = env.worker.route
    row = {'route_ref': 'model-route:worker', 'provider_id': route.provider_id, 'model': route.model,
           'privacy': 'remote_allowed' if marked else 'local_only', 'supported_roles': ['worker']}
    env.fabric.model_route_execution_resolver.configured_model_routes = lambda: [row]
    env.fabric.comfy_supervisors = SimpleNamespace(installed=lambda: True)


def _picture_task(tmp_path, monkeypatch, data, *, read_picture, marked=True):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    _mark_worker(env, marked=marked)  # markfix1: a picture step runs only on a marked route.
    (env.root / "images").mkdir()
    (env.root / PICTURE).write_bytes(data)
    _reviewer(env, env.reviewer, read_picture=read_picture)
    rows = []
    emit = env.fabric.operation_log.emit
    monkeypatch.setattr(env.fabric.operation_log, "emit", lambda **row: rows.append(row) or emit(**row))
    original = env.controller._journal("workspace-task").snapshot()["config"]
    env.controller.create(workflow_id="pictured", owner_capsule_id="owner",
        workloads=original["original_workloads"],
        policy={"max_workers": 1, "max_repair_rounds": 0, "file_scopes": {"edit": ["pyproject.toml", PICTURE]},
                "failure_recovery": _policy(privacy="local_only")},
        command_id="create-pictured", _continuation={"origin": original["original_request"]["origin"]})
    return env, env.controller.run(workflow_id="pictured", run_id="run-pictured"), rows


def test_a_mediated_review_of_a_picture_is_approved_after_reading_it(tmp_path, monkeypatch):
    env, result, rows = _picture_task(tmp_path, monkeypatch, PNG, read_picture=True)
    assert result["status"] == "accepted", result.get("reason", result)
    assert not [r for r in rows if r["event_type"] == "orchestrator.review.evidence_incomplete"]
    _clear(env.broker)


def test_a_mediated_review_that_never_read_the_picture_is_refused(tmp_path, monkeypatch):
    env, result, rows = _picture_task(tmp_path, monkeypatch, PNG, read_picture=False)
    assert result["status"] != "accepted"
    refused = [r for r in rows if r["event_type"] == "orchestrator.review.evidence_incomplete"]
    assert refused and all(r["details"]["paths"] == [PICTURE] for r in refused)
    _clear(env.broker)


def test_a_file_named_like_a_picture_that_is_not_one_stays_refused_in_plain_words(tmp_path, monkeypatch):
    env, result, _ = _picture_task(tmp_path, monkeypatch, b"\xff\xfe not a picture \x80", read_picture=True)
    assert result["status"] != "accepted"
    with pytest.raises(ValueError, match="named like a picture but is not a PNG, JPEG or WebP picture"):
        read_file(env.fabric.workspace_experiments, env.fabric, "copy", PICTURE, principal_id="capsule/reviewer")
    _clear(env.broker)


def test_the_text_read_of_a_picture_is_a_plain_record(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    (env.root / "images").mkdir()
    (env.root / PICTURE).write_bytes(PNG)
    for pages in ({}, {"start_line": 1, "line_count": 1}):
        record = read_file(env.fabric.workspace_experiments, env.fabric, "copy", PICTURE, principal_id="capsule/reviewer", **pages)
        assert record["exists"] is True and record["full_content"] is True and record["content"] == ""
        assert record["kind"] == "PNG" and record["size_bytes"] == len(PNG) and "data" not in record
        assert record["picture"].startswith(f"This file is a PNG picture of {len(PNG)} bytes")
    _clear(env.broker)


def _picture_copy(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch, options=GRANT)
    (env.root / "images").mkdir()
    (env.root / PICTURE).write_bytes(PNG)
    return env, env.fabric.workspace_experiments, "capsule/reviewer"


def test_text_edits_refuse_a_picture_before_any_write(tmp_path, monkeypatch):
    """Fix round (1): append and replace get the picture's real sha256 and no text; each refuses in plain words."""
    from agent_rocko.workspace_file_edits import append_text, replace_text
    env, authority, who = _picture_copy(tmp_path, monkeypatch)
    sha = read_file(authority, env.fabric, "copy", PICTURE, principal_id=who)["sha256"]
    with pytest.raises(ValueError, match="images/hero.png is a picture; a text edit can't change it"):
        append_text(authority, env.fabric, "copy", PICTURE, principal_id=who, expected_sha256=sha, content="x")
    with pytest.raises(ValueError, match="images/hero.png is a picture; a text edit can't change it"):
        replace_text(authority, env.fabric, "copy", PICTURE, principal_id=who, expected_sha256=sha,
                     find="PNG", replacement="GIF")
    assert (env.root / PICTURE).read_bytes() == PNG
    _clear(env.broker)


def test_a_picture_read_checks_its_page_arguments_and_answers_a_search(tmp_path, monkeypatch):
    """Fix round (2): the arguments are checked as for text; a search on a picture says found false."""
    env, authority, who = _picture_copy(tmp_path, monkeypatch)
    searched = read_file(authority, env.fabric, "copy", PICTURE, principal_id=who, start_line=1, line_count=5,
                         find_text="IHDR")
    assert searched["search"]["found"] is False and searched["search"]["coverage"] == searched["picture"]
    assert searched["full_content"] is True and searched["content"] == ""
    for bad in ({"start_line": 0, "line_count": 1}, {"start_line": 1, "line_count": 201},
                {"start_line": 1}, {"start_line": 1, "line_count": 1, "find_text": "a\nb"}):
        with pytest.raises(ValueError):
            read_file(authority, env.fabric, "copy", PICTURE, principal_id=who, **bad)
    _clear(env.broker)
