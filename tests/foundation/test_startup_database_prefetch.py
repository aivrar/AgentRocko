"""Startup warming preserves validity checks and respects small-memory hosts."""
import importlib.metadata
import io
import json
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from agent_rocko import installed_runtime
from agent_rocko import startup_database_prefetch as warm


@pytest.mark.parametrize('budget,available,expected', [
    (8 * 1024**3, 4 * 1024**3, 256 * 1024**2),
    (32 * 1024**3, 32 * 1024**3, 256 * 1024**2),
    (512 * 1024**2, 256 * 1024**2, 16 * 1024**2),
    (32 * 1024**2, 16 * 1024**2, 1024**2),
    (8 * 1024**3, None, 0), (True, 1024**3, 0), (1024**3, -1, 0),
])
def test_prefetch_bound_is_small_and_uses_both_budget_and_fresh_headroom(budget, available, expected):
    assert warm.startup_prefetch_limit(budget, available) == expected


def test_prefetch_is_readonly_chunked_and_leaves_the_file_exact(tmp_path, monkeypatch):
    path = tmp_path / 'database'
    content = b'x' * (2 * warm.PREFETCH_CHUNK_BYTES + 19)
    path.write_bytes(content)
    original = path.stat()
    calls = []
    read = warm.os.read
    def observe(descriptor, amount):
        calls.append(amount)
        return read(descriptor, amount)
    monkeypatch.setattr(warm.os, 'read', observe)
    result = warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)
    assert result['status'] == 'prefetched' and result['bytes_read'] == len(content)
    assert len(calls) == 3 and max(calls) <= warm.PREFETCH_CHUNK_BYTES
    assert path.read_bytes() == content and path.stat().st_mtime_ns == original.st_mtime_ns


@pytest.mark.parametrize('available', [None, 0])
def test_zero_headroom_skips_before_open(tmp_path, monkeypatch, available):
    path = tmp_path / 'database'
    path.write_bytes(b'x' * (1024**2 + 1))
    monkeypatch.setattr(warm.os, 'open', lambda *args: pytest.fail('zero headroom must not open the file'))
    result = warm.prefetch_database(path, ram_budget_bytes=32 * 1024**2, available_bytes=available)
    assert result['status'] == 'skipped' and result['bytes_read'] == 0


def test_small_host_headroom_limits_prefix(tmp_path):
    path = tmp_path / 'database'; content = b'x' * (1024**2 + 1); path.write_bytes(content)
    original_mtime = path.stat().st_mtime_ns
    result = warm.prefetch_database(path, ram_budget_bytes=32 * 1024**2, available_bytes=16 * 1024**2)
    assert result['limit_bytes'] == 1024**2 and result['bytes_read'] == 1024**2
    assert result['status'] == 'partial' and result['capped_by'] == 'size'
    assert path.read_bytes() == content and path.stat().st_mtime_ns == original_mtime


@pytest.mark.parametrize('length,expected_status,expected_bytes', [
    (31, 'prefetched', 31), (32, 'prefetched', 32),
    (33, 'partial', 32), (320, 'partial', 32),
])
def test_prefetch_reads_only_bounded_prefix(tmp_path, monkeypatch, length, expected_status, expected_bytes):
    path = tmp_path / 'database'; path.write_bytes(b'x' * length)
    original = path.read_bytes(), path.stat().st_mtime_ns
    monkeypatch.setattr(warm, 'MAX_PREFETCH_BYTES', 32)
    result = warm.prefetch_database(path, ram_budget_bytes=1024, available_bytes=1024)
    assert result['status'] == expected_status and result['bytes_read'] == expected_bytes
    assert result['limit_bytes'] == 32
    assert result.get('capped_by') == ('size' if length > 32 else None)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == original


def test_prefetch_rejects_changed_file_identity(tmp_path, monkeypatch):
    path = tmp_path / 'database'; path.write_bytes(b'contents')
    fstat = warm.os.fstat
    def altered(fd):
        actual = fstat(fd)
        return SimpleNamespace(st_mode=actual.st_mode, st_size=actual.st_size,
                               st_dev=actual.st_dev, st_ino=actual.st_ino + 1)
    monkeypatch.setattr(warm.os, 'fstat', altered)
    result = warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)
    assert result['status'] == 'skipped' and result['bytes_read'] == 0


def test_short_read_is_reported_without_claiming_a_full_prefetch(tmp_path, monkeypatch):
    path = tmp_path / 'database'; path.write_bytes(b'fixture')
    monkeypatch.setattr(warm.os, 'read', lambda *_args: b'')
    result = warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)
    assert result['status'] == 'partial' and result['bytes_read'] == 0
    assert result['capped_by'] == 'short_read'
    assert path.read_bytes() == b'fixture'


def test_prefetch_cooperatively_stops_between_reads(tmp_path, monkeypatch):
    path = tmp_path / 'database';path.write_bytes(b'x' * (2 * warm.PREFETCH_CHUNK_BYTES))
    clock = iter([0.0, 0.0, warm.PREFETCH_SECONDS + 1])
    monkeypatch.setattr(warm.time, 'monotonic', lambda: next(clock))
    result = warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)
    assert result['status'] == 'partial' and result['bytes_read'] == warm.PREFETCH_CHUNK_BYTES
    assert result['capped_by'] == 'deadline'


def test_slow_sequential_read_can_finish_before_the_cold_start_budget(tmp_path, monkeypatch):
    path = tmp_path / "database"
    path.write_bytes(b"x" * (2 * warm.PREFETCH_CHUNK_BYTES))
    # A five-second cutoff abandoned native startup after only half the DB.
    clock = iter([0.0, 0.0, 6.0])
    monkeypatch.setattr(warm.time, "monotonic", lambda: next(clock))
    result = warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)
    assert result["status"] == "prefetched"
    assert result["bytes_read"] == 2 * warm.PREFETCH_CHUNK_BYTES


def test_unreadable_or_symlink_database_is_not_a_validity_decision(tmp_path, monkeypatch):
    path = tmp_path / 'database';path.write_bytes(b'x')
    monkeypatch.setattr(warm.os, 'read', lambda *args: (_ for _ in ()).throw(OSError('private disk failure')))
    assert warm.prefetch_database(path, ram_budget_bytes=1024**3, available_bytes=1024**3)['status'] == 'unavailable'
    link = tmp_path / 'link';link.symlink_to(path)
    assert warm.prefetch_database(link, ram_budget_bytes=1024**3, available_bytes=1024**3)['bytes_read'] == 0


def test_verified_resource_wrapper_uses_only_fixed_owned_paths_and_changes_no_bytes(tmp_path, monkeypatch):
    from agent_rocko.product_resource_policy import ProductHostCapacity, build_default_product_resource_configuration
    resource = tmp_path / 'resources';resource.mkdir()
    config = build_default_product_resource_configuration(ProductHostCapacity(4000, 8 * 1024**3, 64))
    config_path = resource / 'config.json';config_path.write_bytes(config.to_json())
    database = resource / 'global.sqlite3';database.write_bytes(b'fixture-not-interpreted-as-database')
    before = {p:(p.read_bytes(),p.stat().st_mtime_ns) for p in (config_path,database)}
    monkeypatch.setattr(warm, '_available_memory_bytes', lambda: 8 * 1024**3)
    result = warm.prefetch_verified_startup_resources(tmp_path)
    assert result['status'] == 'prefetched' and result['bytes_read'] == database.stat().st_size
    assert {p:(p.read_bytes(),p.stat().st_mtime_ns) for p in before} == before


@pytest.mark.parametrize('raw', [b'[]', b'{"wrong":"shape"}', b'not-json'])
def test_invalid_configuration_does_not_replace_the_later_authoritative_check(tmp_path, raw):
    resource = tmp_path / 'resources';resource.mkdir()
    (resource / 'config.json').write_bytes(raw)
    assert warm.prefetch_verified_startup_resources(tmp_path)['status'] == 'unavailable'


@pytest.mark.parametrize('text,expected', [('MemAvailable: 2048 kB\n', 2097152),
    ('MemAvailable: unknown kB\n', None), ('MemAvailable: 100 bytes\n', None), ('MemTotal: 2000 kB\n',None)])
def test_available_memory_requires_a_current_typed_kernel_value(monkeypatch, text, expected):
    monkeypatch.setattr(Path, 'open', lambda *args, **kwargs: io.StringIO(text))
    assert warm._available_memory_bytes() == expected


@pytest.mark.parametrize('failure', [None, 'record', 'update', 'warm'])
def test_verified_startup_warms_only_after_both_verifiers_succeed(tmp_path, monkeypatch, capsys, failure):
    build = 'build-' + 'a' * 64
    marker = tmp_path / 'marker';marker.write_text(build + '\n')
    actual_path = Path
    def selected_path(value):
        if str(value) == '/etc/agent-rocko-build-id':return marker
        if str(value) == '/var/lib/agent-rocko/application-updates':return tmp_path / 'updates'
        return actual_path(value)
    class Distribution:
        version = 'fixture'
        files = [PurePosixPath('fixture.dist-info/RECORD')]
        def locate_file(self, value):return tmp_path / value
    monkeypatch.setattr(installed_runtime, 'Path', selected_path)
    monkeypatch.setattr(installed_runtime, 'sys', SimpleNamespace(platform='linux',
        flags=SimpleNamespace(isolated=True, dont_write_bytecode=True), prefix=str(tmp_path), stderr=io.StringIO()))
    monkeypatch.setenv('AGENT_ROCKO_EXPECTED_BUILD_ID', build)
    monkeypatch.setattr(importlib.metadata, 'distribution', lambda name: Distribution())
    calls = []
    def verify_record(*args, **kwargs):
        calls.append('record')
        if failure == 'record':raise ValueError('invalid record')
        return {'verified_files': 1, 'verified_bytes': 1, 'optional_bytecode_entries': 0}
    def verify_update(*args):
        calls.append('update')
        if failure == 'update':raise ValueError('invalid receipt')
    def prefetch():
        calls.append('prefetch')
        if failure == 'warm':raise OSError('unavailable warmup must not claim a corrupt installation')
        return {'status':'prefetched', 'bytes_read':1, 'limit_bytes':1}
    monkeypatch.setattr(installed_runtime, 'verify_record', verify_record)
    monkeypatch.setattr(installed_runtime, 'verify_source_update', verify_update)
    monkeypatch.setattr(warm, 'prefetch_verified_startup_resources', prefetch)
    if failure in {None, 'warm'}:
        assert installed_runtime.main() == 0
        assert calls == ['record', 'update', 'prefetch']
        assert capsys.readouterr().out == json.dumps({'status':'verified_existing','build_id':build,
            'version':'fixture','source_revision':None,'verified_files':1,'verified_bytes':1,'optional_bytecode_entries':0}) + '\n'
        if failure == 'warm':assert installed_runtime.sys.stderr.getvalue() == ''
        else:assert '"record_ms"' in installed_runtime.sys.stderr.getvalue()
    else:
        with pytest.raises(ValueError):installed_runtime.main()
        assert calls == (['record'] if failure == 'record' else ['record', 'update'])
