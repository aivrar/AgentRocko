"""Existing installation verification must be read-only and fail on corruption."""
import base64
import csv
import hashlib
import os

import pytest

from agent_rocko.installed_runtime import verify_record


def _row(name, content):
    digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip('=')
    return [name, 'sha256=' + digest, str(len(content))]


@pytest.fixture
def installation(tmp_path):
    prefix = tmp_path / 'runtime'
    base = prefix / 'lib/python3.14/site-packages'
    record = base / 'agent_rocko-0.1.0.dist-info/RECORD'
    contents = {
        'agent_rocko/__init__.py': b'value = 1\n',
        '../../../agent_rocko_config/product/manifest.json': b'{"version":1}\n',
        '../../../bin/agent-rocko': b'#!/usr/local/bin/python3.14\n',
    }
    rows = []
    for name, content in contents.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        rows.append(_row(name, content))
    rows.append(['agent_rocko/__pycache__/__init__.cpython-314.pyc', '', ''])
    rows.append(['agent_rocko-0.1.0.dist-info/RECORD', '', ''])
    record.parent.mkdir(parents=True)
    _write(record, rows)
    return prefix, base, record, rows, contents


def _write(record, rows):
    with record.open('w', encoding='utf-8', newline='') as stream:
        csv.writer(stream).writerows(rows)


def test_valid_package_data_and_entrypoints_are_checked_without_mutation(installation):
    prefix, base, record, rows, contents = installation
    files = [record, *(base / name for name in contents)]
    before = {str(path): (path.read_bytes(), path.stat().st_mtime_ns) for path in files}
    result = verify_record(record, prefix)
    assert result == {'verified_files': 3, 'verified_bytes': sum(map(len, contents.values())),
                      'optional_bytecode_entries': 1}
    assert {str(path): (path.read_bytes(), path.stat().st_mtime_ns) for path in files} == before
    assert not (base / rows[-2][0]).exists()


@pytest.mark.parametrize('name', ['agent_rocko/__init__.py', '../../../agent_rocko_config/product/manifest.json', '../../../bin/agent-rocko'])
def test_same_size_corruption_in_code_data_or_entrypoint_is_rejected(installation, name):
    prefix, base, record, _, contents = installation
    path = base / name
    path.write_bytes(b'!' + contents[name][1:])
    with pytest.raises(ValueError, match='checksum differs'):
        verify_record(record, prefix)


def test_missing_installed_file_is_not_repaired(installation):
    prefix, base, record, _, _ = installation
    path = base / 'agent_rocko/__init__.py'
    path.unlink()
    with pytest.raises(FileNotFoundError):
        verify_record(record, prefix)
    assert not path.exists()


@pytest.mark.parametrize('row', [
    ['../../../../outside.py', '', ''],
    ['/outside.py', '', ''],
    ['agent_rocko\\invalid.py', '', ''],
    ['agent_rocko/__init__.py', '', ''],
    ['agent_rocko/__init__.py', 'sha256=' + 'a' * 43, '-1'],
    ['agent_rocko/__init__.py', 'md5=' + 'a' * 32, '10'],
    ['agent_rocko/__init__.py', 'sha256=' + 'a' * 43, str(512 * 1024 * 1024 + 1)],
    ['agent_rocko/__init__.py', 'extra', 'fields', 'invalid'],
])
def test_invalid_records_fail_before_reading_untrusted_targets(installation, row):
    prefix, _, record, rows, _ = installation
    _write(record, [row, *rows[1:]])
    with pytest.raises(ValueError):
        verify_record(record, prefix)


def test_duplicate_paths_and_missing_record_self_entry_are_rejected(installation):
    prefix, _, record, rows, _ = installation
    _write(record, [*rows, rows[0]])
    with pytest.raises(ValueError, match='repeats'):
        verify_record(record, prefix)
    _write(record, rows[:-1])
    with pytest.raises(ValueError, match='incomplete'):
        verify_record(record, prefix)


@pytest.mark.skipif(os.name == 'nt', reason='Real symlink rejection is qualified on Linux')
def test_symlink_inside_prefix_does_not_substitute_an_installed_file(installation):
    prefix, base, record, rows, contents = installation
    (base / 'agent_rocko/alias.py').symlink_to(base / 'agent_rocko/__init__.py')
    _write(record, [_row('agent_rocko/alias.py', contents['agent_rocko/__init__.py']), *rows])
    with pytest.raises(ValueError, match='symlink'):
        verify_record(record, prefix)


@pytest.mark.parametrize('directory', ['native-artifacts', 'python-wheels', 'component-pack-assets'])
def test_startup_defers_only_component_archives_but_checks_code_and_payload_size(installation, directory, monkeypatch):
    from pathlib import Path
    prefix, base, record, rows, contents = installation
    name = '../../../agent_rocko_config/product/' + directory + '/optional.blob'
    payload = base / name
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_bytes(b'large archive stand-in')
    _write(record, [*rows, _row(name, payload.read_bytes())])
    original_open = Path.open
    def no_archive_read(path, *args, **kwargs):
        if path.resolve() == payload.resolve():
            raise AssertionError('Startup must not read inactive installation archives')
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', no_archive_read)
    result = verify_record(record, prefix, defer_component_payloads=True)
    assert result['verified_files'] == 3
    assert result['deferred_component_files'] == 1
    assert result['deferred_component_bytes'] == payload.stat().st_size
    code = base / 'agent_rocko/__init__.py'
    code.write_bytes(b'!' + contents['agent_rocko/__init__.py'][1:])
    with pytest.raises(ValueError, match='checksum differs'):
        verify_record(record, prefix, defer_component_payloads=True)
    code.write_bytes(contents['agent_rocko/__init__.py'])
    monkeypatch.setattr(Path, 'open', original_open)
    payload.write_bytes(b'wrong length')
    with pytest.raises(ValueError, match='component payload size differs'):
        verify_record(record, prefix, defer_component_payloads=True)


def test_explicit_full_verification_still_rejects_same_size_archive_corruption(installation):
    prefix, base, record, rows, _ = installation
    name = '../../../agent_rocko_config/product/native-artifacts/optional.tar.gz'
    payload = base / name
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_bytes(b'original')
    _write(record, [*rows, _row(name, payload.read_bytes())])
    payload.write_bytes(b'tampered')
    with pytest.raises(ValueError, match='checksum differs'):
        verify_record(record, prefix)
