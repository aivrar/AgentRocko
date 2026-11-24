"""Current and immutable readers use Python source lines without altering bytes."""
import hashlib

from agent_rocko.application_services import ApplicationPrincipal, ApplicationServiceContext
from . import test_task_workspace_authorization as fixtures


def test_source_line_pages_match_tracebacks_and_preserve_control_characters(tmp_path, monkeypatch):
    separators = '\f\v\x1c\x1d\x1e\x85\u2028\u2029'
    expected = [f"value = '{separators}'\r\n", "raise RuntimeError('fixture')\r", '# tail\n', '# final']
    body = ''.join(expected).encode('utf-8')
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'pyproject.toml').write_bytes(body)
    create_fabric = fixtures._route_execution_fabric

    def isolated_fabric(*args, **kwargs):
        result = create_fabric(*args, **kwargs)
        result[0].source_root = source.resolve()
        return result

    monkeypatch.setattr(fixtures, '_route_execution_fabric', isolated_fabric)
    env = fixtures.setup_task(tmp_path, monkeypatch)
    assert env.fabric.source_root.is_relative_to(tmp_path.resolve())
    try:
        exec(compile(body, 'fixture.py', 'exec'), {})
    except RuntimeError as error:
        assert error.__traceback__.tb_next.tb_lineno == 2
    context = ApplicationServiceContext('lines', ApplicationPrincipal.internal('capsule/reviewer', ('workspaces:read',)))
    for action in ('experiment_file', 'experiment_baseline_file'):
        pages = []
        for line, text in enumerate(expected, 1):
            result = env.services.invoke('workspaces.read', context, {
                'action': action, 'experiment_id': 'copy', 'path': 'pyproject.toml',
                'start_line': line, 'line_count': 1})
            assert result.ok, result
            page = result.result
            assert page['total_lines'] == 4 and page['content'] == text
            assert page['sha256'] == hashlib.sha256(body).hexdigest()
            assert not page['full_content']
            pages.append(page['content'])
        assert ''.join(pages).encode() == body
