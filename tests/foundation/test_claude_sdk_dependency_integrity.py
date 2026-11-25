"""The startup SDK dependency tree is frozen and hash-enforced per attempt."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from agent_rocko import claude_sdk_upgrade_worker as worker
from tests.foundation.test_claude_sdk_update_staging import LeaseStore, installed


def report(version='0.2.161', *, direct=False):
    items = []
    for name, chosen in [('claude-agent-sdk', version), ('some-dependency', '1.2.3')]:
        filename = f"{name.replace('-', '_')}-{chosen}-py3-none-any.whl"
        items.append({'metadata': {'name': name, 'version': chosen},
                      'requested': direct or name == 'claude-agent-sdk',
                      'is_direct': direct, 'is_yanked': False,
                      'download_info': {'url': 'https://files.pythonhosted.org/packages/ab/cd/' + filename,
                                        'archive_info': {'hashes': {'sha256': hashlib.sha256(filename.encode()).hexdigest()}}}})
    return {'version': '1', 'pip_version': '25.3',
            'environment': {'python_version': '3.14', 'sys_platform': 'linux'}, 'install': items}


def write_report(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def is_pip(command):
    return str(Path(worker.__file__).with_name("sdk_pip.py")) in command


def fake_commands(monkeypatch, *, resolution=None, actual=None):
    commands = []
    def metadata(url):
        for item in report()["install"]:
            name, version = item["metadata"].values()
            if url == f"https://pypi.org/pypi/{name}/{version}/json":
                info = item["metadata"]
                data = item["download_info"]
                return {"info": info, "urls": [{"url": data["url"], "filename": data["url"].rsplit("/", 1)[1],
                         "packagetype": "bdist_wheel", "digests": data["archive_info"]["hashes"]}]}
        raise ValueError("Unknown dependency release")
    monkeypatch.setattr(worker, "pypi_json", metadata)
    check_storage = worker.check_storage
    # Linux permits fsync on read-only descriptors; Windows does not. Preserve
    # storage/path validation here and leave actual fsync to Linux qualification.
    monkeypatch.setattr(worker, 'check_storage',
                        lambda tree, *, sync=False: check_storage(tree, sync=sync and os.name == 'posix'))

    def run(command, tree, environment, *, timeout=90):
        commands.append((command, timeout))
        if 'venv' in command:
            return b''
        if is_pip(command):
            if '--dry-run' in command:
                value = copy.deepcopy(report() if resolution is None else resolution)
            else:
                value = copy.deepcopy(report(direct=True) if actual is None else actual)
            write_report(Path(command[command.index('--report') + 1]), value)
            return b''
        if '-c' in command:
            entry = installed(tree, '0.2.161')
            return json.dumps({'sdk_version': '0.2.161', 'cli_version': entry['cli_version'],
                               'cli_path': str(tree / entry['cli_path'])}).encode()
        if '--version' in command:
            return b'2.1.283 (Claude Code)\n'
        pytest.fail('unexpected command')

    monkeypatch.setattr(worker, 'run', run)
    return commands


def test_install_enforces_a_complete_fresh_exact_hash_plan(tmp_path, monkeypatch):
    commands = fake_commands(monkeypatch)
    entry = worker.install(tmp_path, '0.2.161')
    pip = [command for command, timeout in commands if is_pip(command)]
    assert len(pip) == 2
    assert '--dry-run' in pip[0] and '--ignore-installed' in pip[0]
    assert pip[0][-1] == 'claude-agent-sdk'
    assert {'--require-hashes', '--no-index', '--ignore-installed'} <= set(pip[1])
    assert '--no-deps' not in pip[1]
    assert '--index-url' not in pip[1]
    lock = (tmp_path / 'requirements.lock').read_text()
    for item in report()['install']:
        assert item['download_info']['url'] in lock
        assert '--hash=sha256:' + item['download_info']['archive_info']['hashes']['sha256'] in lock
    plan = json.loads((tmp_path / 'dependency-plan.json').read_text())
    assert [wheel['name'] for wheel in plan['wheels']] == ['claude-agent-sdk', 'some-dependency']
    assert plan['requirements_sha256'] == hashlib.sha256(lock.encode()).hexdigest()
    assert plan['resolve_report_sha256'] == hashlib.sha256((tmp_path / 'resolve-report.json').read_bytes()).hexdigest()
    assert plan['install_report_sha256'] == hashlib.sha256((tmp_path / 'install-report.json').read_bytes()).hexdigest()
    assert entry['sdk_version'] == '0.2.161'


@pytest.mark.parametrize('missing', ['sha256', 'sdk', 'version'])
def test_install_refuses_incomplete_resolution_before_any_install(tmp_path, monkeypatch, missing):
    value = report()
    if missing == 'sha256':
        value['install'][1]['download_info']['archive_info']['hashes'].pop('sha256')
    elif missing == 'sdk':
        value['install'].pop(0)
    else:
        value['install'][0]['metadata']['version'] = '0.2.160'
    commands = fake_commands(monkeypatch, resolution=value)
    with pytest.raises(ValueError):
        worker.install(tmp_path, '0.2.161')
    assert not [cmd for cmd, _ in commands if is_pip(cmd) and '--dry-run' not in cmd]


@pytest.mark.parametrize('change', ['hash', 'version', 'url', 'missing_dependency', 'extra_dependency'])
def test_actual_install_must_match_exact_resolved_plan(tmp_path, monkeypatch, change):
    value = report(direct=True)
    item = value['install'][1]
    if change == 'hash':
        item['download_info']['archive_info']['hashes']['sha256'] = 'f' * 64
    elif change == 'version':
        item['metadata']['version'] = '1.2.4'
    elif change == 'url':
        item['download_info']['url'] = item['download_info']['url'].replace('/ab/', '/ff/')
    elif change == 'missing_dependency':
        value['install'].pop()
    else:
        extra = copy.deepcopy(item)
        extra['metadata']['name'] = 'unplanned'
        extra['download_info']['url'] = extra['download_info']['url'].replace('some_dependency-', 'unplanned-')
        value['install'].append(extra)
    commands = fake_commands(monkeypatch, actual=value)
    with pytest.raises(ValueError, match='dependency'):
        worker.install(tmp_path, '0.2.161')
    assert not [cmd for cmd, _ in commands if '-c' in cmd]


@pytest.mark.parametrize('change', [
    'schema', 'not_list', 'too_many', 'duplicate_name', 'name_injection', 'version_injection',
    'missing_hash', 'invalid_hash', 'http', 'userinfo', 'foreign_host', 'fragment', 'query',
    'source_archive', 'encoded_newline', 'parent_path', 'wheel_name', 'direct_resolution', 'yanked',
    'invalid_environment', 'wrong_requested', 'oversized_name', 'oversized_url', 'oversized_version',
])
def test_dependency_report_rejects_unsafe_or_unbounded_metadata(tmp_path, change):
    value = report()
    item = value['install'][1]
    download = item['download_info']
    if change == 'schema':
        value['version'] = '2'
    elif change == 'not_list':
        value['install'] = {}
    elif change == 'too_many':
        value['install'] *= 33
    elif change == 'duplicate_name':
        duplicate = copy.deepcopy(item)
        duplicate['metadata']['name'] = 'Some_Dependency'
        value['install'].append(duplicate)
    elif change == 'name_injection':
        item['metadata']['name'] = 'dep\n--extra-index-url=https://evil.invalid'
    elif change == 'version_injection':
        item['metadata']['version'] = '1.2.3 ; python_version > "0"'
    elif change == 'missing_hash':
        download['archive_info'] = {}
    elif change == 'invalid_hash':
        download['archive_info']['hashes']['sha256'] = 'x' * 64
    elif change == 'http':
        download['url'] = download['url'].replace('https:', 'http:')
    elif change == 'userinfo':
        download['url'] = download['url'].replace('https://', 'https://user@')
    elif change == 'foreign_host':
        download['url'] = download['url'].replace('files.pythonhosted.org', 'files.pythonhosted.org.evil.invalid')
    elif change in {'fragment', 'query'}:
        download['url'] += '#sha256=other' if change == 'fragment' else '?token=private'
    elif change == 'source_archive':
        download['url'] = download['url'].replace('.whl', '.tar.gz')
    elif change == 'encoded_newline':
        download['url'] = download['url'].replace('/ab/', '/%0a/')
    elif change == 'parent_path':
        download['url'] = download['url'].replace('/ab/', '/%2e%2e/')
    elif change == 'wheel_name':
        download['url'] = download['url'].replace('some_dependency-', 'other-')
    elif change == 'direct_resolution':
        item['is_direct'] = True
    elif change == 'yanked':
        item['is_yanked'] = True
    elif change == 'invalid_environment':
        value['environment'] = {'python_version': ['3.14']}
    elif change == 'oversized_name':
        item['metadata']['name'] = 'a' * 129
    elif change == 'oversized_version':
        item['metadata']['version'] = '1' * 129
    elif change == 'oversized_url':
        download['url'] = download['url'].replace('/ab/', '/' + 'a' * 2048 + '/')
    else:
        item['requested'] = True
    path = tmp_path / 'resolve-report.json'
    write_report(path, value)
    with pytest.raises(ValueError):
        worker.dependency_plan(path, '0.2.161')


@pytest.mark.parametrize('change', ['oversized', 'duplicate_json_key', 'symlink'])
def test_dependency_report_requires_bounded_unambiguous_regular_file(tmp_path, change):
    path = tmp_path / 'resolve-report.json'
    if change == 'oversized':
        path.write_bytes(b' ' * (worker.MAX_REPORT_BYTES + 1))
    elif change == 'duplicate_json_key':
        path.write_bytes(b'{"version":"1","version":"1"}')
    else:
        source = tmp_path / 'source.json'
        write_report(source, report())
        try:
            path.symlink_to(source)
        except OSError:
            pytest.skip('symlink unavailable')
    with pytest.raises((ValueError, OSError)):
        worker.dependency_plan(path, '0.2.161')


def test_resolve_and_install_share_existing_pip_deadline(tmp_path, monkeypatch):
    commands = fake_commands(monkeypatch)
    times = iter([100.0, 100.0, 157.0])
    monkeypatch.setattr(worker.time, 'monotonic', lambda: next(times))
    worker.install(tmp_path, '0.2.161')
    assert [timeout for command, timeout in commands if is_pip(command)] == [90.0, 33.0]


def test_exhausted_resolution_budget_never_starts_installation(tmp_path, monkeypatch):
    commands = fake_commands(monkeypatch)
    times = iter([100.0, 100.0, 191.0])
    monkeypatch.setattr(worker.time, 'monotonic', lambda: next(times))
    with pytest.raises(RuntimeError, match='exceeded its bound'):
        worker.install(tmp_path, '0.2.161')
    assert len([command for command, _ in commands if is_pip(command)]) == 1


def test_rejected_dependency_update_preserves_active_runtime(tmp_path, monkeypatch):
    store = LeaseStore(tmp_path)
    tree = store.directory() / ('release-' + 'a' * 32)
    with store.lock(update=True, writer=True), store.lock(writer=True):
        store.activate(installed(tree, '0.2.160'))
    before = store.record()
    value = report()
    value['install'][1]['download_info']['archive_info']['hashes'] = {}
    fake_commands(monkeypatch, resolution=value)
    monkeypatch.setattr(worker, 'latest_version', lambda: '0.2.161')
    with store.execution() as paths:
        with pytest.raises(ValueError):
            worker.update(store)
        assert all(path.is_file() for path in paths)
    assert store.record() == before
    assert {path.name for path in store.root.glob('release-*')} == {tree.name}
    assert json.loads((store.root / 'status.json').read_text())['phase'] == 'failed'


def tiny_wheel(tmp_path, *, dependency=False):
    name = 'ar_hash_fixture'
    wheel = tmp_path / (name + '-1.0-py3-none-any.whl')
    metadata = 'Metadata-Version: 2.1\nName: ar-hash-fixture\nVersion: 1.0\n'
    if dependency:
        metadata += 'Requires-Dist: ar-absent-fixture==1.0\n'
    with zipfile.ZipFile(wheel, 'w') as archive:
        archive.writestr(name + '-1.0.dist-info/METADATA', metadata)
        archive.writestr(name + '-1.0.dist-info/WHEEL',
                         'Wheel-Version: 1.0\nGenerator: fixture\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
        archive.writestr(name + '-1.0.dist-info/RECORD', '')
    return wheel


@pytest.mark.parametrize('case', ['valid', 'tampered', 'missing_hash', 'missing_dependency'])
def test_real_pip_offline_dry_run_enforces_hashes_and_dependency_closure(tmp_path, case):
    wheel = tiny_wheel(tmp_path, dependency=case == 'missing_dependency')
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if case == 'tampered':
        wheel.write_bytes(wheel.read_bytes() + b'tampered')
    lock = tmp_path / 'requirements.lock'
    line = f'ar-hash-fixture @ {wheel.as_uri()}'
    if case != 'missing_hash':
        line += ' --hash=sha256:' + digest
    lock.write_text(line + '\n', encoding='utf-8')
    result = subprocess.run([
        sys.executable, '-I', '-B', '-m', 'pip', '--isolated', '--disable-pip-version-check',
        'install', '--dry-run', '--ignore-installed', '--no-index', '--no-cache-dir',
        '--only-binary=:all:', '--require-hashes', '--report', str(tmp_path / 'pip-report.json'),
        '-r', str(lock),
    ], cwd=tmp_path, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
       stderr=subprocess.STDOUT, timeout=90, check=False)
    output = result.stdout.decode(errors='replace')
    if case == 'valid':
        assert result.returncode == 0, output
        assert 'Would install ar-hash-fixture-1.0' in output
        actual = json.loads((tmp_path / 'pip-report.json').read_text())
        assert actual['version'] == '1'
        assert len(actual['install']) == 1
        item = actual['install'][0]
        assert item['is_direct'] is True and item['requested'] is True
        assert item['is_yanked'] is False
        assert item['download_info']['archive_info']['hashes']['sha256'] == digest
        assert item['metadata']['name'] == 'ar-hash-fixture'
        assert item['metadata']['version'] == '1.0'
    else:
        assert result.returncode != 0, output
        assert {'tampered': 'DO NOT MATCH THE HASHES', 'missing_hash': 'Hashes are required',
                'missing_dependency': 'No matching distribution found'}[case] in output


@pytest.mark.parametrize("foreign", ["https://example.invalid/x", "http://pypi.org/x",
                                     "https://pypi.org:444/x", "https://user@files.pythonhosted.org/x"])
def test_release_pip_checks_each_redirect_before_transport(monkeypatch, foreign):
    from agent_rocko import sdk_pip
    from pip._internal.cli import main as cli
    from pip._internal.network.session import PipSession
    from pip._internal.operations.prepare import RequirementPreparer
    from pip._vendor.requests import Response
    calls = []
    def reply(request, **_):
        calls.append(request.url)
        response = Response()
        response.url = request.url
        response.request = request
        response.status_code = 302
        response.headers["location"] = foreign
        response._content = b""
        return response
    with PipSession() as session:
        adapter = session.get_adapter("https://pypi.org/")
        monkeypatch.setattr(adapter, "send", reply)
        monkeypatch.setattr(cli, "main", lambda _: session.get("https://pypi.org/simple/"))
        monkeypatch.setattr(PipSession, "get_adapter", PipSession.get_adapter)
        monkeypatch.setattr(RequirementPreparer, "prepare_linked_requirement", RequirementPreparer.prepare_linked_requirement)
        with pytest.raises(ValueError, match="official PyPI"):
            sdk_pip.main([])
    assert calls == ["https://pypi.org/simple/"]


@pytest.mark.parametrize("digest", [None, "0" * 64])
def test_pip_computed_or_substituted_hash_cannot_authorize_a_wheel(tmp_path, monkeypatch, digest):
    commands = fake_commands(monkeypatch)
    metadata = worker.pypi_json
    def substituted(url):
        release = metadata(url)
        release["urls"][0]["digests"] = {"sha256": digest}
        return release
    monkeypatch.setattr(worker, "pypi_json", substituted)
    with pytest.raises(ValueError, match="PyPI release hash"):
        worker.install(tmp_path, "0.2.161")
    assert not any("--require-hashes" in cmd for cmd, _ in commands)


def test_selection_skips_prerelease_incompatible_tags_and_python_and_records_resolver_choice(tmp_path, monkeypatch):
    from agent_rocko.claude_sdk_runtime import latest_compatible_version
    releases = {v: [{"filename": f"sdk-{v}-{tag}.whl", "packagetype": "bdist_wheel", "requires_python": python}]
                for v, tag, python in (("5.0rc1", "py3-none-any", ""), ("4.0", "py3-none-any", ">=99"),
                                       ("3.0", "cp39-cp39-fakearch", ""), ("2.0", "py3-none-any", ""))}
    assert latest_compatible_version({"releases": releases}) == "2.0"
    fake_commands(monkeypatch)
    assert worker.install(tmp_path, "2.0")["sdk_version"] == "0.2.161"
    assert json.loads((tmp_path / "dependency-plan.json").read_text())["sdk_version"] == "0.2.161"
