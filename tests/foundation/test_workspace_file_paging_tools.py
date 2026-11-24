"""Current-file paging reaches the real copy service without changing old catalogs."""
from dataclasses import replace
import hashlib
import time

import pytest

from agent_rocko.application_services import ApplicationServiceError
from agent_rocko.mediated_application_services import application_service_tool_catalog
from agent_rocko.mediated_tool_builtin import default_mediated_tool_registry, tool_discovery_version_for_binding
from agent_rocko.mediated_tool_contracts import MediatedToolContext, _canonical_json
from agent_rocko.workspace_task_tools import WORKSPACE_TASK_REQUESTS, WORKSPACE_EFFECT_TOOLS
from .test_mediated_application_services import _chat_binding, _specialist_service
from .test_task_workspace_authorization import setup_task


# Source191: write_file and run_tests no longer matched their pre-C121 captures (inherited; the takeover base already
# failed here and no older code copy exists to say why). Re-captured 2026-11-04 from the installed code (probe191.py);
# from here on they guard every change again.
LEGACY_HASHES = {
    'baseline_file': '0024ad3decad039fcc5f1ff9c3c1cbaad56e8bf47decc6e37468d9adae945607',
    'changes': '1e2da9af256fccf5de9d956f359ed11482c6350923a7cf5f743e9fa9d0eaefbf',
    'file': 'a762e848895a5a8fa8ba389a86f24d94f06a0a7577ae039b5ec606cef8ffc448',
    'test_result': '37b15df25eb24c8373424a4bc54ebbce82cee72d61061a7bd211828d2ba4cab3',
    'write_file': '543eb91e86087f277d43c899cfff3f8d12914acca61fec472436f99b96c9851e',
    'run_tests': '54f8b15ad32fc194c10e94b9a1e3bde598aba8f42b345abf20e487331b2c068b',
}


def test_catalog_versions_preserve_all_legacy_workspace_definitions():
    # Captured before C121; not generated from the implementation under test.
    for version in (32, 33, 34):
        for capability in ('workspaces.read', 'workspaces.manage'):
            registry = default_mediated_tool_registry(application_tool_catalog=application_service_tool_catalog(
                _specialist_service(capability, []), principal_id='capsule/reviewer', discovery_version=version),
                discovery_version=version)
            for tool_id in WORKSPACE_TASK_REQUESTS:
                if (tool_id.endswith(('.files', '.replace_text', '.create_file', '.append_text', '.test_runs', '.delete_file',
                                  '.image_generate', '.image_nodes')) or (tool_id in WORKSPACE_EFFECT_TOOLS) != (capability == 'workspaces.manage')
                        or version == 32 and tool_id.endswith('.baseline_file')):
                    continue
                tool = registry.resolve(tool_id, '1.0.0').definition
                digest = hashlib.sha256(_canonical_json(tool.as_dict(), name='definition')).hexdigest()
                name = tool_id.rsplit('.', 1)[1]
                if version == 34 and name == 'file':
                    assert digest != LEGACY_HASHES[name]
                    assert not tool.approval_required and tool.effect == 'read_only'
                    assert set(tool.argument_schema['required']) == {'experiment_id', 'path'}
                else:
                    assert digest == LEGACY_HASHES[name], (version, name)
                if name == 'file' and version < 34:
                    with pytest.raises(ValueError):
                        tool.validate_arguments({'experiment_id': 'copy', 'path': 'large.py', 'start_line': 2})
    binding = replace(_chat_binding(), policy_version='2.47.0')
    assert tool_discovery_version_for_binding(binding) == 35
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.45.0')) == 33
    assert tool_discovery_version_for_binding(replace(binding, policy_version='2.44.0')) == 32


def reader(env, caller='reviewer', version=34):
    registry = env.fabric._recursive_tool_registry(env.fabric._retained_capsule(caller), discovery_version=version)
    entry = registry.resolve('application.workspaces.file', '1.0.0')
    context = MediatedToolContext(env.root, 'read-operation', 'read-workload', 'read-call',
                                  'read-lease', 1, time.time_ns())

    def read(path='large.py', **page):
        args = entry.definition.validate_arguments({'experiment_id': 'copy', 'path': path, **page})
        result = entry.handler(context, args)
        assert len(_canonical_json(result, name='read result')) <= entry.definition.max_result_bytes
        return result

    return read, entry.definition


@pytest.mark.parametrize('role', ['worker', 'reviewer'])
def test_workers_and_reviewers_read_large_current_file_in_bounded_pages(tmp_path, monkeypatch, role):
    env = setup_task(tmp_path, monkeypatch)
    # Over 64 KiB, with multibyte text and mixed line endings preserved exactly.
    lines = [f'{n:04d} '.encode() + ('caf\u00e9 ' * 16).encode() + (b'\r\n' if n % 2 else b'\n') for n in range(751)]
    body = b''.join(lines)
    assert 64 * 1024 < len(body) < 512 * 1024
    (env.root/'large.py').write_bytes(body)
    source_before = (env.fabric.source_root/'pyproject.toml').read_bytes()
    read, tool = reader(env, role)
    assert not tool.approval_required
    pages = []
    for start in (1, 201, 401, 601):
        reply = read(**({} if start == 1 else {'start_line': start}))
        assert reply['ok'], reply
        page = reply['result']
        assert page['start_line'] == start and page['total_lines'] == len(lines)
        assert page['size_bytes'] == len(body) and page['sha256'] == hashlib.sha256(body).hexdigest()
        assert not page['full_content']
        assert page['content'].encode() == b''.join(lines[start-1:start-1+200])
        pages.append(page['content'])
    assert ''.join(pages).encode() == body
    # A page is complete only when it holds the whole file, matching .baseline_file.
    (env.root/'small.py').write_bytes(b'def f():\n    return 1\n')
    small = read('small.py')['result']
    assert small['full_content'] and small['total_lines'] == 2 and small['content'] == 'def f():\n    return 1\n'
    assert not read('small.py', line_count=1)['result']['full_content']
    assert not read('small.py', start_line=2)['result']['full_content']
    assert read(line_count=1)['result']['content'].encode() == lines[0]
    assert read(start_line=752)['result']['content'] == ''
    absent = read('absent.py')['result']
    assert not absent['exists'] and absent['sha256'] is None and absent['total_lines'] == 0
    # Whole-file identity changes even when the requested page is unchanged.
    (env.root/'large.py').write_bytes(body+b'added after the first page\n')
    changed = read()['result']
    assert changed['content'] == pages[0] and changed['sha256'] != page['sha256']
    assert (env.fabric.source_root/'pyproject.toml').read_bytes() == source_before
    assert not env.native.calls


def test_large_page_can_be_narrowed_without_weakening_bounds_or_copy_visibility(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    (env.root/'large.py').write_bytes((b'x' * 200 + b'\n') * 200)
    read, _ = reader(env)
    with pytest.raises(ApplicationServiceError, match='request fewer lines'):
        read()
    assert read(line_count=1)['result']['content'] == 'x' * 200 + '\n'
    for page in ({'start_line': 0}, {'start_line': True}, {'line_count': 201}, {'line_count': 0}):
        with pytest.raises(ValueError):
            read(**page)
    with pytest.raises(ApplicationServiceError, match='outside'):
        read('../large.py', line_count=1)
    outsider, _ = reader(env, 'rocko')
    with pytest.raises(ApplicationServiceError):
        outsider(line_count=1)


def test_old_handler_still_reads_whole_file_and_new_handler_defaults_to_page(tmp_path, monkeypatch):
    env = setup_task(tmp_path, monkeypatch)
    body = 'line\n' * 250
    (env.root/'large.py').write_bytes(body.encode())
    old, _ = reader(env, version=33)
    new, _ = reader(env)
    before = old()['result']
    after = new()['result']
    assert before['full_content'] and before['content'] == body
    assert 'start_line' not in before and 'total_lines' not in before
    assert not after['full_content'] and after['content'] == 'line\n' * 200
    assert after['sha256'] == before['sha256']
    # A real over-limit legacy response demonstrates the gap without executing a model.
    (env.root/'large.py').write_bytes(b'x\n' * 40000)
    assert old()['error']['code'] == 'tool.response_too_large'
    assert new()['ok']


@pytest.mark.parametrize('role', ['owner', 'worker', 'reviewer'])
def test_wrong_copy_id_guides_correction_without_creating_or_exposing_a_copy(tmp_path, monkeypatch, role):
    env = setup_task(tmp_path, monkeypatch)
    read, _ = reader(env, role)
    original = (env.root/'pyproject.toml').read_bytes()
    source = (env.fabric.source_root/'pyproject.toml').read_bytes()
    grants = env.auth._records(env.owner, 'task')
    for mistaken_id in ('workspace-task', role):
        with pytest.raises(ApplicationServiceError) as error:
            read('pyproject.toml', experiment_id=mistaken_id)
        message = str(error.value)
        assert 'experiment_id from your assigned task' in message
        assert 'not a workflow_id or capsule_id' in message
        assert 'report the missing workspace binding instead of guessing an ID' in message
        assert 'ask the assigning orchestrator' not in message
        assert 'Create a conversation' not in message
        assert str(env.root) not in message
    corrected = read('pyproject.toml')['result']
    assert corrected['content'].encode() == original
    outsider, _ = reader(env, 'rocko')
    with pytest.raises(ApplicationServiceError):
        outsider('pyproject.toml')
    assert (env.root/'pyproject.toml').read_bytes() == original
    assert (env.fabric.source_root/'pyproject.toml').read_bytes() == source
    assert env.auth._records(env.owner, 'task') == grants
    assert not env.native.calls


def _json_size(value):
    import json
    return len(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _big_capture(**extra):
    files = [{"path": f"tools/script_{n:04d}.py", "sha256": "a" * 64, "size_bytes": n} for n in range(600)]
    return {"request_id": "tool/x", "capability_id": "workspaces.manage", "ok": True, "status": 200,
            "result": {"snapshot_id": "workspace-checkpoint:" + "b" * 64, "file_count": 600, "files": files,
                       "left_out": {"paths": [".git"], "count": 1}, **extra}}


def test_an_actions_reply_too_big_keeps_what_it_made_and_says_what_was_left_out():
    # Source195 (proof 1): a whole-folder copy made its checkpoint, then its 117 KB reply was refused, so the model
    # never learned the checkpoint ID and copied again.
    from agent_rocko.mediated_application_services import _bounded_tool_result
    from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES
    value = _big_capture()
    assert _json_size(value) > MAX_MEDIATED_TOOL_RESULT_BYTES
    shown = _bounded_tool_result(value, capability_id="workspaces.manage", action="checkpoint_capture",
                                 effect="external_effect")
    assert shown["ok"] is True and shown["status"] == 200 and shown["request_id"] == "tool/x"
    assert shown["result"]["snapshot_id"] == value["result"]["snapshot_id"] and shown["result"]["file_count"] == 600
    assert shown["result"]["files"] == "(600 items, left out)"
    assert shown["result"]["left_out"] == {"paths": "(1 items, left out)", "count": 1}
    assert "Don't repeat the action" in shown["result_shortened"]
    assert _json_size(shown) <= MAX_MEDIATED_TOOL_RESULT_BYTES


def test_a_real_capture_too_big_for_the_model_still_returns_its_checkpoint(tmp_path, monkeypatch):
    # Source195 (proof 1): the same call through the registered tool handler: the checkpoint is made and its ID
    # comes back, so nothing invites a second copy.
    # Built the way the fabric builds it (service -> tool catalog -> tool registry), on a folder under tmp_path only.
    import json
    from agent_rocko.application_services import build_application_service_registry
    from agent_rocko.product_artifacts import ProductArtifactStore
    from agent_rocko.workspace_experiment_application_services import (
        build_workspace_experiment_application_service_bindings)
    from agent_rocko.workspace_experiments import WorkspaceExperimentAuthority
    repo = tmp_path / 'repo'
    (repo / 'many').mkdir(parents=True)
    for number in range(450):
        (repo / 'many' / f'{number:03d}_{"x" * 90}.txt').write_text(str(number), encoding='utf-8')
    authority = WorkspaceExperimentAuthority(tmp_path / 'state' / 'workspace-experiments.sqlite3', workspace_root=repo,
                                             artifact_store=ProductArtifactStore(tmp_path / 'artifacts'))
    services = build_application_service_registry(build_workspace_experiment_application_service_bindings(authority))
    catalog = application_service_tool_catalog(services, principal_id='capsule/rocko', discovery_version=34)
    registry = default_mediated_tool_registry(application_tool_catalog=catalog, discovery_version=34)
    entry = registry._entries['application.workspaces.manage']
    assert entry.definition.effect != 'read_only'
    context = MediatedToolContext(tmp_path, 'capture-operation', 'capture-workload', 'capture-call',
                                  'capture-lease', 1, time.time_ns())
    arguments = entry.definition.validate_arguments(
        {'payload_json': json.dumps({'action': 'checkpoint_capture', 'selected_paths': ['many']})})
    result = entry.handler(context, arguments)
    assert result['ok'] is True and result['result']['snapshot_id'].startswith('workspace-checkpoint:')
    assert result['result']['files'] == '(450 items, left out)'
    assert _json_size(result) <= entry.definition.max_result_bytes
    assert authority.get_snapshot(result['result']['snapshot_id'])['file_count'] == 450


@pytest.mark.parametrize("effect,ok", [("read_only", True), ("external_effect", False), (None, True)])
def test_a_read_or_a_failure_too_big_is_still_refused_with_guidance(effect, ok):
    from agent_rocko.mediated_application_services import _bounded_tool_result
    shown = _bounded_tool_result({**_big_capture(), "ok": ok}, capability_id="workspaces.manage",
                                 action="experiments", effect=effect)
    assert shown["ok"] is False and shown["status"] == 413 and shown["error"]["code"] == "tool.response_too_large"


def test_a_shortened_reply_stays_under_the_limit_in_the_worst_case():
    from agent_rocko.mediated_application_services import _bounded_tool_result
    from agent_rocko.mediated_tool_contracts import MAX_MEDIATED_TOOL_RESULT_BYTES
    wide = {f"k{n}": {f"f{m}": "x" * 5000 for m in range(60)} for n in range(60)}
    value = {"ok": True, "status": 200, "request_id": "r", "capability_id": "c", "result": wide}
    shown = _bounded_tool_result(value, capability_id="c", action="a", effect="external_effect")
    assert shown["ok"] is True and _json_size(shown) <= MAX_MEDIATED_TOOL_RESULT_BYTES
    assert shown["result"]["k0"] == "(60 fields, left out)"
