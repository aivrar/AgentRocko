"""A source refresh cannot install source for a different native image."""

import hashlib
import json
from pathlib import Path
import runpy

import pytest


ROOT = Path(__file__).resolve().parents[2]
verify_envelope = runpy.run_path(
    str(ROOT / 'packaging/linux/verify_source_refresh.py')
)['verify_envelope']


def fixture(tmp_path):
    stage = tmp_path / 'stage'
    native = stage / 'native/windows_host'
    native.mkdir(parents=True)
    (native / 'main.c').write_bytes(b'qualified native source')
    receipt = {
        'schema_version': 1, 'tests_passed': True,
        'files': [{'path': 'Release/AgentRockoRuntime.exe', 'sha256': 'b' * 64}],
        'source_files': [{'path': 'main.c', 'sha256': hashlib.sha256(
            b'qualified native source').hexdigest()}],
    }
    receipt_path = stage / 'config/product/native-host-build-receipt.json'
    receipt_path.parent.mkdir(parents=True)
    receipt_path.write_text(json.dumps(receipt), encoding='utf-8')
    manifest = {
        'schema_version': '1.0.0', 'product': 'agent-rocko',
        'rootfs_sha256': 'a' * 64,
        'native_host_build_receipt_sha256': hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
        'windows_runtime_host_sha256': 'b' * 64,
    }
    manifest_path = stage / 'artifact-manifest.json'
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    marker = tmp_path / 'agent-rocko-build-id'
    marker.write_text('build-' + 'a' * 64 + '\n', encoding='ascii')
    return stage, marker, manifest_path


def test_exact_installed_envelope_is_accepted(tmp_path):
    stage, marker, _ = fixture(tmp_path)
    assert verify_envelope(stage, marker) == 'build-' + 'a' * 64


def test_stale_envelope_is_rejected_before_marker_changes(tmp_path):
    stage, marker, manifest_path = fixture(tmp_path)
    manifest = json.loads(manifest_path.read_text())
    manifest['rootfs_sha256'] = 'c' * 64
    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
    with pytest.raises(ValueError, match='does not match installed build'):
        verify_envelope(stage, marker)
    assert marker.read_text(encoding='ascii') == 'build-' + 'a' * 64 + '\n'


def test_stale_native_receipt_is_rejected_before_install(tmp_path):
    stage, marker, _ = fixture(tmp_path)
    (stage / 'config/product/native-host-build-receipt.json').write_text(
        '{"stale": true}', encoding='utf-8'
    )
    with pytest.raises(ValueError, match='Native receipt does not match'):
        verify_envelope(stage, marker)
