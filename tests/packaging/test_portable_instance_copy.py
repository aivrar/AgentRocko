"""Independent copies preserve the envelope and exclude all runtime state."""
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(os.name != 'nt', reason='Windows portable copy helper')


def package(path):
    names = ['AgentRocko.exe', 'AgentRockoRuntime.exe', 'app.json', 'linux/rootfs.tar.gz',
             'rootfs-component-first-use.json', 'guardian-state/active.guard',
             'guardian-state/wsl-distro.guard', 'instance.ini', 'release-info/distribution.json']
    rows = []
    for name in names:
        data = (json.dumps({'instance_settings_version': 1}).encode()
                if name.endswith('distribution.json') else (name + ' qualified sentinel').encode())
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        rows.append({'path': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (path / 'release-info/package-files.json').write_text(json.dumps(rows))
    (path / 'state').mkdir()
    (path / 'state/private.json').write_text('DO NOT COPY')
    (path / 'guardian-state/runtime.log').write_text('DO NOT COPY')
    return rows


def run(source, destination, port):
    return subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-File',
        str(ROOT / 'packaging/windows/copy_portable_instance.ps1'), '-SourceRoot', str(source),
        '-Destination', str(destination), '-Name', 'Test copy', '-Port', str(port),
        '-InstanceId', 'Fixture_' + destination.parent.name.replace('-', '_')[-20:]],
        capture_output=True, text=True, timeout=45)


def test_copy_preserves_qualified_files_and_excludes_state(tmp_path):
    source = tmp_path / 'source'; rows = package(source)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    destination = tmp_path / 'independent'
    result = run(source, destination, port)
    assert result.returncode == 0, result.stderr
    assert f'port={port}' in (destination / 'instance.ini').read_text()
    assert not (destination / 'state').exists()
    assert not (destination / 'guardian-state/runtime.log').exists()
    assert not (destination / 'PREPARING.txt').exists()
    for row in rows:
        if row['path'] not in ('instance.ini', 'guardian-state/wsl-distro.guard'):
            assert (source / row['path']).read_bytes() == (destination / row['path']).read_bytes()
    index = json.loads((destination / 'release-info/package-files.json').read_text())
    for row in index:
        data = (destination / row['path']).read_bytes()
        assert len(data) == row['bytes'] and hashlib.sha256(data).hexdigest() == row['sha256']


@pytest.mark.parametrize('problem', ['tamper', 'traversal', 'private_entry', 'nested_destination', 'occupied_port', 'incomplete_source'])
def test_bad_copy_cannot_be_published(tmp_path, problem):
    source = tmp_path / 'source'; rows = package(source)
    destination = tmp_path / 'independent'
    with socket.socket() as sock:
        sock.bind(('0.0.0.0', 0)); port = sock.getsockname()[1]
        if problem != 'occupied_port':
            sock.close()
        if problem == 'incomplete_source':
            (source / 'PREPARING.txt').write_text('not yet qualified')
        elif problem == 'tamper':
            (source / 'AgentRocko.exe').write_bytes(b'x' * rows[0]['bytes'])
        elif problem in ('traversal', 'private_entry'):
            rows[0]['path'] = '../outside' if problem == 'traversal' else 'state/private.json'
            (source / 'release-info/package-files.json').write_text(json.dumps(rows))
        elif problem == 'nested_destination':
            destination = source / 'nested'
        result = run(source, destination, port)
    assert result.returncode != 0
    assert not destination.exists() or (destination / 'PREPARING.txt').exists()
    assert (source / 'state/private.json').read_text() == 'DO NOT COPY'
