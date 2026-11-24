"""Source staging must stay bounded, portable, non-executing and recoverable."""
import hashlib
from io import BytesIO
import json
import stat
import zipfile

import pytest

from agent_rocko import comfy_extension_acquisition as acquisition
from agent_rocko.comfy_extensions import ComfyExtensionError
from agent_rocko.comfy_extension_worker import execute


def archive(entries=None):
    data = BytesIO()
    with zipfile.ZipFile(data, 'w', zipfile.ZIP_DEFLATED) as output:
        for name, value in (entries or {'repo/__init__.py': 'raise RuntimeError("must never import")',
                                       'repo/requirements.txt': 'packaging>=20\n'}).items():
            # ZipInfo normalizes Windows separators on construction. Set the
            # stored name explicitly to exercise an actual malicious ZIP.
            info = zipfile.ZipInfo(name)
            info.filename = name
            output.writestr(info, value)
    return data.getvalue()


class Response(BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {'Content-Length': str(len(data) if length is None else length)}


def test_pinned_source_resolves_branch_once_and_never_executes_it(tmp_path):
    content, calls, responses, phases = archive(), [], [], []
    commit = 'a'*40
    def opener(url, **options):
        calls.append(url)
        assert options.get('accept') == ('application/vnd.github+json' if '/commits/' in url else None)
        response = Response(json.dumps({'sha': commit}).encode() if '/commits/' in url else content)
        responses.append(response)
        return response, url
    result = acquisition.acquire_source('https://github.com/example/nodes.git', 'release/one', tmp_path,
        opener=opener, progress=lambda **value: phases.append(value['phase']))
    assert calls == ['https://api.github.com/repos/example/nodes/commits/release%2Fone',
                     f'https://codeload.github.com/example/nodes/zip/{commit}']
    assert result['archive_sha256'] == hashlib.sha256(content).hexdigest()
    assert result['dependencies']['declared_requirements_satisfied']
    assert not result['installed'] and not result['executes_extension_code']
    assert (tmp_path/'source/__init__.py').read_text().startswith('raise RuntimeError')
    assert not (tmp_path/'source.zip').exists() and all(row.closed for row in responses)
    assert {'resolving', 'downloading', 'extracting', 'checking_requirements'} <= set(phases)
    with pytest.raises(ComfyExtensionError, match='already has files'):
        acquisition.acquire_source('https://github.com/example/nodes', commit, tmp_path, opener=opener)
    assert len(calls) == 2


@pytest.mark.parametrize('bad', ['repo/../escape', 'repo/C:/evil', 'repo/CON.txt', 'repo/x\\evil',
                                'repo/other.', '/absolute', 'different/file'])
def test_unsafe_paths_rejected_before_staging(tmp_path, bad):
    path = tmp_path/'archive.zip'
    path.write_bytes(archive({'repo/__init__.py': '', bad: 'bad'}))
    with pytest.raises(ComfyExtensionError):
        acquisition.extract_archive(path, tmp_path/'source')
    assert not (tmp_path/'source').exists()


@pytest.mark.parametrize('entries', [
    {'repo/__init__.py': '', 'repo/Foo/a': '', 'repo/foo/b': ''},
    {'repo/__init__.py': '', 'repo/a': '', 'repo/a/b': ''},
    {'repo/a.py': ''},
])
def test_collisions_and_invalid_packages_are_not_published(tmp_path, entries):
    path = tmp_path/'archive.zip'
    path.write_bytes(archive(entries))
    with pytest.raises(ComfyExtensionError):
        acquisition.extract_archive(path, tmp_path/'source')
    assert not (tmp_path/'source').exists()


def test_links_and_expansion_bounds_refused(tmp_path, monkeypatch):
    path = tmp_path/'archive.zip'
    with zipfile.ZipFile(path, 'w') as output:
        output.writestr('repo/__init__.py', '')
        link = zipfile.ZipInfo('repo/link')
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        output.writestr(link, '../outside')
    with pytest.raises(ComfyExtensionError, match='links'):
        acquisition.extract_archive(path, tmp_path/'source')
    path.write_bytes(archive({'repo/__init__.py': 'x'*100}))
    monkeypatch.setattr(acquisition, 'MAX_TREE_BYTES', 90)
    with pytest.raises(ComfyExtensionError, match='expanded byte'):
        acquisition.extract_archive(path, tmp_path/'source')
    assert not (tmp_path/'source').exists()


def test_cancelled_extraction_cleans_only_its_new_tree(tmp_path):
    path, destination = tmp_path/'archive.zip', tmp_path/'source'
    path.write_bytes(archive())
    def cancel():
        if destination.exists():
            raise InterruptedError('cancelled')
    with pytest.raises(InterruptedError):
        acquisition.extract_archive(path, destination, check_active=cancel)
    assert not destination.exists()
    destination.mkdir()
    (destination/'keep').write_text('existing')
    with pytest.raises(ComfyExtensionError, match='already exists'):
        acquisition.extract_archive(path, destination)
    assert (destination/'keep').read_text() == 'existing'


def test_incomplete_download_and_worker_receipt_never_claim_installation(tmp_path):
    response = Response(archive(), length=99999)
    with pytest.raises(ComfyExtensionError, match='incomplete'):
        acquisition.acquire_source('https://github.com/example/nodes', 'a'*40, tmp_path,
                                   opener=lambda url, **_: (response, url))
    assert response.closed and list(tmp_path.iterdir()) == []
    def acquire(*args, **kwargs):
        kwargs['progress'](phase='resolving', bytes_done=0, total_bytes=None)
        return {'installed': False, 'executes_extension_code': False, 'commit': 'a'*40}
    execute(tmp_path, {'operation_id': 'test', 'repository': 'https://github.com/example/nodes',
                       'ref': None, 'extras': []}, acquire=acquire)
    result = json.loads((tmp_path/'result.json').read_text())
    assert result['operation_id'] == 'test' and not result['installed']
